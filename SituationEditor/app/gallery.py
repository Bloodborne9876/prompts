# -*- coding: utf-8 -*-
"""ギャラリーのタグ索引・画像の場所"""
import json
import re
import threading
from pathlib import Path

from PIL import Image
from fastapi import HTTPException

from app.config import OUTPUT_DIR, load_settings


# ---------------------------------------------------------------- ギャラリー タグインデックス
# PNG の parameters (ポジティブプロンプト) から hires 判定とタグ配列を抽出してキャッシュする。
# 実体は output/.gallery_index.json。mtime 差分の画像だけ PNG を開き直すので、
# 大量の生成物があってもギャラリー表示は軽い（毎回全PNGをopenしていた旧実装からの改善）。
GALLERY_INDEX_FILE = OUTPUT_DIR / ".gallery_index.json"
_GAL_INDEX: dict = {}          # "src:相対パス" -> {"m": mtime_ns, "hires": bool, "tags": [...]}
_GAL_INDEX_LOADED = False
_GAL_INDEX_LOCK = threading.Lock()


def gallery_roots(settings: dict = None) -> list:
    """ギャラリーが走査するルート一覧を返す。既定の output/ に加え、
    settings.json の galleryExtraDirs (`[{"name": ..., "path": ...}, ...]`) で
    追加フォルダを設定できる。src はエントリ識別用の一意キー"""
    settings = settings if settings is not None else load_settings()
    roots = [{"src": "output", "label": "output", "dir": OUTPUT_DIR}]
    for i, extra in enumerate(settings.get("galleryExtraDirs", []) or []):
        path = (extra or {}).get("path")
        if not path:
            continue
        d = Path(path)
        if not d.is_dir():
            continue
        label = (extra or {}).get("name") or d.name
        roots.append({"src": f"ext{i}", "label": label, "dir": d})
    return roots


def gallery_root_by_src(src: str, settings: dict = None):
    for r in gallery_roots(settings):
        if r["src"] == src:
            return r
    return None

_TAG_WEIGHT_RE = re.compile(r":\s*-?\d+(?:\.\d+)?\s*$")


def _read_png_meta(p: Path) -> tuple:
    """PNG を1回だけ開き、(ポジティブプロンプト, hires かどうか) を返す"""
    try:
        with Image.open(p) as img:
            params = img.info.get("parameters", "")
    except Exception:
        return None, False
    if not params:
        return None, False
    pos = re.split(r"\n\s*Negative prompt\s*:", params, maxsplit=1)[0]
    return pos, "Hires upscale:" in params


def gallery_tag(raw: str) -> str:
    """`(spread pussy:1.2)` `spread_pussy` `[a|b]` の表記ゆれを吸収して素のタグ名にする (ギャラリー索引用)。
    LLM 作成の正規化 (重み・括弧を残し name (series) をエスケープ) は normalize_tag() で別物"""
    t = raw.strip()
    if not t or t.startswith("<"):        # <lora:foo:0.8> はタグではない
        return ""
    t = re.sub(r"[()\[\]{}\\|]", " ", t.replace("_", " "))
    t = _TAG_WEIGHT_RE.sub("", t.strip())
    return re.sub(r"\s+", " ", t).strip().lower()


def extract_tags(prompt: str) -> list:
    """プロンプト文字列 -> 正規化済みタグ配列（重複は落とし、出現順は保つ）"""
    out, seen = [], set()
    for part in re.split(r"[,\n]+|\bBREAK\b", prompt):
        t = gallery_tag(part)
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _load_gallery_index():
    global _GAL_INDEX_LOADED
    if _GAL_INDEX_LOADED:
        return
    _GAL_INDEX_LOADED = True
    try:
        _GAL_INDEX.update(json.loads(GALLERY_INDEX_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass                              # 壊れていても作り直せるだけなので黙って捨てる


def _save_gallery_index():
    try:
        GALLERY_INDEX_FILE.write_text(json.dumps(_GAL_INDEX, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def ensure_gallery_index(rebuild: bool = False, settings: dict = None) -> None:
    """output/ + 追加フォルダ配下を走査してタグインデックスを最新化する（差分が無ければ stat() だけ）"""
    roots = gallery_roots(settings)
    with _GAL_INDEX_LOCK:
        _load_gallery_index()
        if rebuild:
            _GAL_INDEX.clear()
        seen, changed = set(), False
        for root in roots:
            root_dir = root["dir"]
            for folder in root_dir.iterdir():
                if not folder.is_dir():
                    continue
                for p in folder.rglob("*.png"):
                    key = root["src"] + ":" + p.relative_to(root_dir).as_posix()
                    seen.add(key)
                    try:
                        m = p.stat().st_mtime_ns
                    except OSError:
                        continue
                    e = _GAL_INDEX.get(key)
                    if e and e.get("m") == m:
                        continue
                    pos, hires = _read_png_meta(p)
                    _GAL_INDEX[key] = {"m": m, "hires": hires, "tags": extract_tags(pos) if pos else []}
                    changed = True
        stale = [k for k in _GAL_INDEX if k not in seen]
        for k in stale:
            del _GAL_INDEX[k]
        if changed or stale:
            _save_gallery_index()


def _resolve_gallery_path(src: str, rel: str) -> Path:
    """src ("output" または "ext0" 等) + 相対パスから、ルート配下に収まっていることを
    確認した上で絶対パスを返す。範囲外や未知の src は例外を投げる"""
    root = gallery_root_by_src(src or "output")
    if root is None:
        raise HTTPException(400, f"不正な src: {src}")
    root_dir = root["dir"].resolve()
    target = (root["dir"] / Path(rel)).resolve()
    if not target.is_relative_to(root_dir):   # 前方一致だと隣の output_x なども通ってしまう
        raise HTTPException(403, "アクセス禁止")
    return target


def _gallery_keys(items) -> list:
    return [f"{it.get('src') or 'output'}:{it['path']}" for it in (items or []) if it.get("path")]
