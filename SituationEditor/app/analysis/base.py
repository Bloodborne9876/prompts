# -*- coding: utf-8 -*-
"""BackgroundAnalyzer: 生成画像を1枚ずつ解析してキャッシュする仕組みの共通部分"""
import re
import threading
import time
from pathlib import Path

from PIL import Image

from app.gallery import extract_tags, gallery_roots


def _score_key_path(key: str, roots: dict = None):
    """"src:相対パス" → 実ファイル (ルート外・未知の src は None)。
    roots ({src: dir}) を渡すと settings を読み直さない (まとめて解決するとき用)"""
    src, _, rel = key.partition(":")
    if roots is None:
        roots = {r["src"]: r["dir"] for r in gallery_roots()}
    root = roots.get(src or "output")
    if root is None:
        return None
    target = (root / Path(rel)).resolve()
    if not target.is_relative_to(root.resolve()):
        return None
    return target


class BackgroundAnalyzer:
    """生成画像を1枚ずつ解析してキャッシュする仕組みの共通部分 (計算キュー・専用スレッド1本・状態・キャッシュの出し入れ)。
    ImageScorer (CLIP スコア) と TagChecker (WD14 タグ) が使う。サブクラスが決めるもの:
    - _cfg(): 設定 / _load_file(cfg): キャッシュを self._data に読む / _save_file(): 書く
    - _process(chunk, cfg): 1チャンク解析して self._data に入れる (例外はキュー全体の中止として扱う)
    - _wait_reason(): 今は始めないときの理由 (None なら始める) / _unload(): モデルを降ろす
    self._data は key ("src:相対パス") -> {"m": mtime_ns, ...}"""

    label = "解析"

    def __init__(self):
        self._lock = threading.RLock()       # キャッシュ (_data) と状態
        self._cv = threading.Condition(self._lock)
        self._data: dict = {}
        self._loaded = False
        self._dirty = False
        self._pending: list = []
        self._pending_set: set = set()
        self._thread = None
        self._model = None
        self._last_used = 0.0
        self.state = {"running": False, "done": 0, "total": 0, "current": "", "error": "",
                      "modelLoaded": False, "device": ""}

    # ---- サブクラスが決めるもの
    def _cfg(self, settings: dict = None) -> dict:
        raise NotImplementedError

    def _load_file(self, cfg: dict):
        raise NotImplementedError

    def _save_file(self):
        raise NotImplementedError

    def _process(self, chunk: list, cfg: dict):
        raise NotImplementedError

    def _wait_reason(self):
        return None

    def _unload(self):
        self._model = None
        self.state.update(modelLoaded=False, device="")

    # ---- キャッシュ
    def _load(self, cfg: dict = None):
        if self._loaded:
            return
        self._loaded = True
        try:
            self._load_file(cfg or self._cfg())
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[{self.label}] キャッシュを読めないので作り直します: {e}")

    def _save(self):
        """失敗しても (Windows でウイルス対策ソフトが掴んでいるなど) 落とさず、dirty のまま次回に回す"""
        if not self._dirty:
            return
        try:
            self._save_file()
            self._dirty = False
        except Exception as e:
            print(f"[{self.label}] キャッシュを保存できません (次回また保存します): {e}")

    def prune(self, alive: set):
        """消えた画像のキャッシュを落とす (ギャラリー索引の更新時に呼ぶ)"""
        with self._lock:
            self._load()
            dead = [k for k in self._data if k not in alive]
            for k in dead:
                del self._data[k]
            if dead:
                self._dirty = True
                if not self.state["running"]:
                    self._save()

    # ---- 計算キュー
    def enqueue(self, keys, force: bool = False) -> int:
        """未計算・画像が書き換わった分を積む (force なら計算済みも)。積んだ数を返す"""
        n = 0
        with self._cv:
            self._load()
            roots = {r["src"]: r["dir"] for r in gallery_roots()}
            for key in keys:
                if key in self._pending_set:
                    continue
                if not force:
                    p = _score_key_path(key, roots)
                    try:
                        m = p.stat().st_mtime_ns if p else None
                    except OSError:
                        m = None
                    if m is None:
                        continue
                    e = self._data.get(key)
                    if e and e["m"] == m:
                        continue
                self._pending.append(key)
                self._pending_set.add(key)
                n += 1
            if n:
                if not self.state["running"]:
                    self.state.update(done=0, total=0, error="")
                self.state["total"] += n
                self.state["running"] = True
                if not self._thread or not self._thread.is_alive():
                    self._thread = threading.Thread(target=self._worker, daemon=True)
                    self._thread.start()
                self._cv.notify_all()
        return n

    def cancel(self) -> int:
        with self._cv:
            n = len(self._pending)
            self._pending.clear()
            self._pending_set.clear()
            self.state["total"] -= n
            return n

    def status(self) -> dict:
        with self._lock:
            return {**self.state, "pending": len(self._pending), "cached": len(self._data)}

    def _read_images(self, chunk, prep):
        """画像を開いて (key, mtime_ns, prep(画像), ポジティブのタグ文字列) の配列にする"""
        items = []
        roots = {r["src"]: r["dir"] for r in gallery_roots()}
        for key in chunk:
            p = _score_key_path(key, roots)
            if not p or not p.exists():
                continue
            try:
                m = p.stat().st_mtime_ns
                with Image.open(p) as im:
                    params = im.info.get("parameters", "")
                    pic = prep(im)
            except Exception as e:
                print(f"[{self.label}] 読めない画像: {p}: {e}")
                continue
            pos = re.split(r"\n\s*Negative prompt\s*:", params, maxsplit=1)[0] if params else ""
            items.append((key, m, pic, ", ".join(extract_tags(pos))))
        return items

    def _worker(self):
        last_save = time.time()
        while True:
            with self._cv:
                while not self._pending:
                    self.state.update(running=False, current="")
                    self._save()
                    idle = self._cfg().get("idleUnloadSec", 120)
                    if self._model and time.time() - self._last_used >= idle:
                        self._unload()
                    if not self._model:
                        self._thread = None
                        return
                    self._cv.wait(timeout=max(1.0, idle - (time.time() - self._last_used)))
                self.state["running"] = True
                reason = self._wait_reason()
                if reason:
                    self.state["current"] = reason
                    self._cv.wait(timeout=2.0)
                    continue
                cfg = self._cfg()
                chunk = self._pending[:max(1, int(cfg.get("batchSize") or 16))]
                del self._pending[:len(chunk)]
                self._pending_set.difference_update(chunk)
            try:
                self.state["current"] = chunk[-1].partition(":")[2]
                self._process(chunk, cfg)
                self._last_used = time.time()
            except Exception as e:
                print(f"[{self.label}] 計算エラー: {e}")
                with self._cv:
                    self.state["error"] = str(e)
                    # モデルが読めないなど続けても同じなので残りは捨てる
                    self.state["total"] -= len(self._pending)
                    self._pending.clear()
                    self._pending_set.clear()
            with self._lock:
                self.state["done"] += len(chunk)
                if time.time() - last_save > 10:
                    self._save()
                    last_save = time.time()
