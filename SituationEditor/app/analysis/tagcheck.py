# -*- coding: utf-8 -*-
"""TagChecker / TAGCHECK: WD14 タガーで狙ったタグが出たかの確認 (Issue #3)"""
import csv
import json
import os
from pathlib import Path

from PIL import Image

from app import tags as tagdb
from app.config import OUTPUT_DIR, load_settings
from app.tags import tag_index, tag_loose_key
from app.analysis.base import BackgroundAnalyzer


# ---------------------------------------------------------------- 狙ったタグが出たかの確認 (Issue #3)
# 生成画像を WD14 タガー (ONNX、CPU で動かすので GPU を取り合わない) にかけ、プロンプトに書いたタグが絵に出ているかを確かめる。
# 確かめられるのはタガーの語彙 (selected_tags.csv) にある一般タグ・キャラタグだけ (品質タグ・レーティング・語彙に無いものは数えない)。
# 実体は output/.image_tags.json (キー → mtime / 推定確率 >= TAGCHECK_KEEP_PROB のタグ)。しきい値を変えても計算し直さずに済む
TAG_CHECK_FILE = OUTPUT_DIR / ".image_tags.json"
TAGCHECK_KEEP_PROB = 0.1
TAGGER_DEFAULTS = {
    "repo": "SmilingWolf/wd-eva02-large-tagger-v3",   # modelDir が空ならこれを HF キャッシュから使う (無ければダウンロード、約 1.2GB)
    "modelDir": "",              # model.onnx と selected_tags.csv があるフォルダ (WebUI の tagger 拡張が落としたものなど)
    "threshold": 0.35,           # 一般タグを「出た」とみなす確率
    "characterThreshold": 0.85,  # キャラタグ
    "ignore": [],                # 確かめないタグ (絵に出なくてよいもの)
    "auto": False,               # true: 生成した画像をすぐ確かめる
    "batchSize": 8,
    "threads": 0,                # CPU スレッド数 (0 = コア数の半分。画像生成やサーバーの応答を邪魔しないため)
    "idleUnloadSec": 300,
}


def tagger_cfg(settings: dict = None) -> dict:
    settings = settings if settings is not None else load_settings()
    return {**TAGGER_DEFAULTS, **(settings.get("tagger") or {})}


class TagChecker(BackgroundAnalyzer):
    """self._data の値は {"m": mtime_ns, "p": {語彙のタグ名: 確率}}。self._vocab は語彙のタグ名 -> カテゴリ (0 一般 / 4 キャラ / 9 レーティング)"""

    label = "tagcheck"

    def __init__(self):
        super().__init__()
        self._vocab: dict = {}
        self._vocab_loose: dict = {}
        self._model_name = ""

    def _cfg(self, settings: dict = None) -> dict:
        return tagger_cfg(settings)

    # ---- キャッシュ (output/.image_tags.json)。語彙も入れておき、モデルを読まずに照合できるようにする
    def _load_file(self, cfg: dict):
        raw = json.loads(TAG_CHECK_FILE.read_text(encoding="utf-8"))
        self._model_name = raw.get("model", "")
        self._set_vocab(raw.get("vocab") or {})
        self._data.update(raw.get("data") or {})

    def _save_file(self):
        tmp = TAG_CHECK_FILE.with_name(TAG_CHECK_FILE.name + ".tmp")
        tmp.write_text(json.dumps({"model": self._model_name, "vocab": self._vocab, "data": self._data},
                                  ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, TAG_CHECK_FILE)

    def _set_vocab(self, vocab: dict):
        self._vocab = vocab
        self._vocab_loose = {tag_loose_key(n): n for n in vocab}

    # ---- モデル (onnxruntime、CPU)
    def _model_files(self, cfg: dict):
        d = (cfg.get("modelDir") or "").strip()
        if d:
            onnx, tags = Path(d) / "model.onnx", Path(d) / "selected_tags.csv"
            if not onnx.exists() or not tags.exists():
                raise RuntimeError(f"tagger.modelDir に model.onnx / selected_tags.csv がありません: {d}")
            return onnx, tags, d
        from huggingface_hub import hf_hub_download
        self.state["current"] = f"モデルを用意しています: {cfg['repo']} (初回はダウンロード)"
        return (Path(hf_hub_download(cfg["repo"], "model.onnx")),
                Path(hf_hub_download(cfg["repo"], "selected_tags.csv")), cfg["repo"])

    def _ensure_model(self, cfg: dict):
        onnx, tags, name = self._model_files(cfg)
        if self._model and self._model[3] == name:
            return self._model
        import onnxruntime as ort
        self.state["current"] = f"モデル読み込み中: {name}"
        so = ort.SessionOptions()
        so.intra_op_num_threads = int(cfg.get("threads") or 0) or max(1, (os.cpu_count() or 2) // 2)
        sess = ort.InferenceSession(str(onnx), so, providers=["CPUExecutionProvider"])
        with open(tags, encoding="utf-8", newline="") as f:
            rows = [(r["name"], int(r["category"])) for r in csv.DictReader(f)]
        size = int(sess.get_inputs()[0].shape[1])
        with self._lock:
            if self._model_name and self._model_name != name:
                self._data.clear()           # 別モデルの確率は混ぜない
                self._dirty = True
            self._model_name = name
            self._set_vocab(dict(rows))
        self._model = (sess, [r[0] for r in rows], size, name)
        self.state.update(modelLoaded=True, device="cpu")
        return self._model

    @staticmethod
    def _prep(img, size: int):
        """WD14 の入力: 白で正方形に余白付け → size×size、BGR、0-255 の float32 (NHWC)"""
        import numpy as np
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        bg.alpha_composite(img)
        img = bg.convert("RGB")
        side = max(img.size)
        sq = Image.new("RGB", (side, side), (255, 255, 255))
        sq.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
        return np.asarray(sq.resize((size, size), Image.BICUBIC), dtype=np.float32)[:, :, ::-1]

    def _process(self, chunk: list, cfg: dict):
        import numpy as np
        sess, names, size, _ = self._ensure_model(cfg)
        items = self._read_images(chunk, lambda im: self._prep(im, size))
        if not items:
            return
        x = np.ascontiguousarray(np.stack([it[2] for it in items]))
        probs = sess.run(None, {sess.get_inputs()[0].name: x})[0]
        with self._lock:
            for (key, m, _, _), p in zip(items, probs):
                idx = np.nonzero(p >= TAGCHECK_KEEP_PROB)[0]
                self._data[key] = {"m": m, "p": {names[i]: round(float(p[i]), 3) for i in idx}}
            self._dirty = True

    # ---- 照合
    def _vocab_name(self, tag: str, index: dict):
        """プロンプトのタグ (extract_tags の形: 空白区切り・小文字) → 語彙のタグ名 (無ければ None)。
        辞書の別名・表記ゆれは正式名に寄せてから引く (例: white hair flower は語彙に無いので数えない)"""
        k = tag_loose_key(tag)
        canon = index["loose"].get(k) if index else None
        for cand in ((tag_loose_key(canon),) if canon else ()) + (k,):
            name = self._vocab_loose.get(cand)
            if name:
                return name
        return None

    def check_all(self, tags_by_key: dict, mtimes: dict, settings: dict = None) -> dict:
        """{key: プロンプトのタグ配列} → {key: [確かめた数, [[出なかったタグ, 確率], ...]]} (未計算・古いものは入れない)"""
        cfg = self._cfg(settings)
        th, th_char = float(cfg["threshold"]), float(cfg["characterThreshold"])
        ignore = {tag_loose_key(t.replace(" ", "_").lower()) for t in cfg.get("ignore") or []}
        index = tag_index() if tagdb.TAGS else None
        out, cache = {}, {}
        with self._lock:
            self._load(cfg)
            for key, tags in tags_by_key.items():
                e = self._data.get(key)
                if not e or e["m"] != mtimes.get(key):
                    continue
                p = e["p"]
                checked, missed = 0, []
                for t in tags:
                    if t not in cache:
                        cache[t] = self._vocab_name(t.replace(" ", "_"), index)
                    name = cache[t]
                    if not name or tag_loose_key(name) in ignore:
                        continue
                    cat = self._vocab.get(name, 0)
                    if cat == 9:                       # general / sensitive / questionable / explicit
                        continue
                    checked += 1
                    prob = p.get(name, 0.0)
                    if prob < (th_char if cat == 4 else th):
                        missed.append([name.replace("_", " "), prob])
                out[key] = [checked, missed]
        return out

    def detected(self, key: str, settings: dict = None) -> list:
        """1枚の推定タグ (しきい値以上、確率の高い順) [[タグ, 確率, カテゴリ], ...]"""
        cfg = self._cfg(settings)
        with self._lock:
            self._load(cfg)
            e = self._data.get(key)
            if not e:
                return []
            rows = []
            for name, prob in e["p"].items():
                cat = self._vocab.get(name, 0)
                if cat != 9 and prob >= (cfg["characterThreshold"] if cat == 4 else cfg["threshold"]):
                    rows.append([name.replace("_", " "), prob, cat])
            return sorted(rows, key=lambda r: -r[1])


TAGCHECK = TagChecker()
