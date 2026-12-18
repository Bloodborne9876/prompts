# -*- coding: utf-8 -*-
"""ImageScorer / SCORER: CLIP の見栄え・一致スコアと似た画像のまとめ (Issue #1)"""
import hashlib
import json
import os
import threading

from PIL import Image

from app.config import OUTPUT_DIR, load_settings
from app.gpu import GPU_GATE
from app.jobstate import JOB
from app.analysis.base import BackgroundAnalyzer


# ---------------------------------------------------------------- 画像スコア / 似た画像まとめ (Issue #1)
# 生成画像の CLIP 埋め込みを計算してキャッシュし、ギャラリーの「スコア順」「似た画像をまとめる」に使う。
# - aes (見栄え): 「良い絵」「悪い絵」を表す固定文との類似度の差 ×100。簡易な目安で、手や顔の崩れは分からない
# - fid (プロンプト一致): 画像とプロンプト (タグ) の類似度 ×100
# - 似た画像: 埋め込みの cosine 類似度が similarThreshold 以上なら同じグループ (代表 = aes 最大)
# 並び替え・絞り込みの補助で、自動では消さない。実体は output/.image_scores.npz (キー → mtime / aes / fid / 埋め込み)。
# GPU で計算するときは GPU_GATE を画像ジョブと同じ扱いで握る (LLM の実行中は待つ)。
SCORE_FILE = OUTPUT_DIR / ".image_scores.npz"
SCORING_DEFAULTS = {
    "model": "openai/clip-vit-large-patch14",   # Hugging Face の CLIP (初回はダウンロード、約 1.7GB)
    "device": "auto",            # auto (CUDA があれば GPU) / cuda / cpu
    "auto": False,               # true: 生成した画像をすぐ計算する
    "similarThreshold": 0.96,    # 似た画像とみなす cosine 類似度 (実画像で 0.96 以上 ≒ ほぼ同じ構図、0.92 前後 = 同じ場面の別ポーズ)
    "batchSize": 16,
    "idleUnloadSec": 120,        # この秒数使わなければモデルを VRAM から降ろす
    "aestheticPositive": [
        "a beautiful high quality anime illustration",
        "masterpiece, best quality, detailed anime artwork, clean lines",
    ],
    "aestheticNegative": [
        "a low quality blurry image",
        "worst quality, bad anatomy, deformed, distorted drawing",
        "messy sketch, jpeg artifacts, glitch",
    ],
}


def scoring_cfg(settings: dict = None) -> dict:
    settings = settings if settings is not None else load_settings()
    return {**SCORING_DEFAULTS, **(settings.get("scoring") or {})}


def _score_text_key(cfg: dict) -> str:
    """aes の計算に使う文の組み合わせ。変わったら aes だけ埋め込みから計算し直す"""
    raw = json.dumps([cfg["aestheticPositive"], cfg["aestheticNegative"]], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _letterbox(img, size: int = 224):
    """CLIP の中央切り抜きだと縦長の絵の上下 (顔・足) が切れるので、正方形に余白を付けて全体を見せる"""
    img = img.convert("RGB")
    w, h = img.size
    side = max(w, h)
    canvas = Image.new("RGB", (side, side), (127, 127, 127))
    canvas.paste(img, ((side - w) // 2, (side - h) // 2))
    return canvas.resize((size, size), Image.BICUBIC)


class ImageScorer(BackgroundAnalyzer):
    """CLIP 埋め込みから見栄え (aes)・プロンプト一致 (fid) を出し、似た画像をまとめる。
    self._data の値は {"m", "aes", "fid", "emb"(np.float16)}"""

    label = "score"

    def __init__(self):
        super().__init__()
        self._model_name = ""
        self._text_key = ""
        self._aes_vec = None
        self._model = None                   # (model, processor, 計算に使う device, torch, モデル名)
        self._model_lock = threading.Lock()
        self._on_gpu = False

    def _cfg(self, settings: dict = None) -> dict:
        return scoring_cfg(settings)

    def _wait_reason(self):
        # 画像生成の実行中は待つ (ComfyUI と GPU を取り合わない。終わってからまとめて計算する)
        return "画像生成の終了待ち" if JOB["running"] else None

    # ---- キャッシュ (output/.image_scores.npz)
    def _load_file(self, cfg: dict):
        import numpy as np
        self._model_name = cfg["model"]
        self._text_key = _score_text_key(cfg)
        with np.load(SCORE_FILE, allow_pickle=False) as z:
            if str(z["model"]) != cfg["model"]:
                return                   # 別モデルの埋め込みは比べられないので捨てる
            self._text_key = str(z["textKey"])
            for k, m, a, f, e in zip(z["keys"], z["m"], z["aes"], z["fid"], z["emb"]):
                self._data[str(k)] = {"m": int(m), "aes": float(a),
                                      "fid": None if f != f else float(f), "emb": e}

    def _save_file(self):
        import numpy as np
        keys = list(self._data)
        dim = next((len(v["emb"]) for v in self._data.values()), 0)
        tmp = SCORE_FILE.with_name(SCORE_FILE.name + ".tmp.npz")
        np.savez(tmp,
                 model=np.array(self._model_name), textKey=np.array(self._text_key),
                 keys=np.array(keys, dtype=str),
                 m=np.array([self._data[k]["m"] for k in keys], dtype=np.int64),
                 aes=np.array([self._data[k]["aes"] for k in keys], dtype=np.float32),
                 fid=np.array([np.nan if self._data[k]["fid"] is None else self._data[k]["fid"]
                               for k in keys], dtype=np.float32),
                 emb=(np.stack([self._data[k]["emb"] for k in keys]).astype(np.float16)
                      if keys else np.zeros((0, dim), dtype=np.float16)))
        os.replace(tmp, SCORE_FILE)

    def lookup(self, settings: dict = None) -> dict:
        """key -> (mtime_ns, aes, fid)。ギャラリー一覧で今のファイルのものか mtime で確かめて使う"""
        with self._lock:
            self._load(self._cfg(settings))
            return {k: (e["m"], e["aes"], e["fid"]) for k, e in self._data.items()}

    # ---- モデル
    # モデルは CPU に読み込んでおき (初回のダウンロードもここ)、計算するときだけ GPU_GATE を握って GPU に載せる。
    # LLM や画像生成が始まるときは GPU_GATE.free_vram() から offload_gpu() が呼ばれ、CPU に戻して VRAM を空ける。
    # _model_lock は「GPU に載せる/計算/降ろす」の間だけ握る (ダウンロード中は握らない)。順序は _model_lock → _lock
    def _ensure_model(self, cfg: dict):
        if self._model and self._model[4] == cfg["model"]:
            return self._model
        self._unload()
        import torch
        from transformers import CLIPModel, CLIPProcessor
        dev = cfg.get("device") or "auto"
        if dev == "auto":
            dev = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = torch.float16 if dev == "cuda" else torch.float32
        self.state["current"] = f"モデル読み込み中: {cfg['model']}"
        model = CLIPModel.from_pretrained(cfg["model"], torch_dtype=dtype).eval()   # まだ CPU
        proc = CLIPProcessor.from_pretrained(cfg["model"])
        with self._model_lock:
            self._model = (model, proc, dev, torch, cfg["model"])
            self._on_gpu = False
        self.state.update(modelLoaded=True, device=dev)
        return self._model

    def _to_device(self):
        """_model_lock を握った中で呼ぶ"""
        model, _, dev, _, _ = self._model
        if dev != "cpu" and not self._on_gpu:
            model.to(dev)
            self._on_gpu = True

    def offload_gpu(self):
        """GPU_GATE.free_vram() から呼ばれる。計算中ならその1チャンクが終わるのを待ってから CPU に戻す"""
        with self._model_lock:
            if self._model and self._on_gpu:
                model, _, _, torch, _ = self._model
                model.to("cpu")
                self._on_gpu = False
                try:
                    torch.cuda.empty_cache()
                except Exception:
                    pass

    def _unload(self):
        with self._model_lock:
            if not self._model:
                return
            torch = self._model[3]
            self._model = None
            self._on_gpu = False
            self.state.update(modelLoaded=False, device="")
            try:
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

    def _text_emb(self, texts):
        model, proc, dev, torch, _ = self._model
        with torch.no_grad():
            t = proc.tokenizer(texts, padding=True, truncation=True, max_length=77, return_tensors="pt").to(model.device)
            f = model.get_text_features(**t).float()
            return torch.nn.functional.normalize(f, dim=-1).cpu().numpy()

    def _make_aes_vec(self, cfg):
        import numpy as np
        pos = self._text_emb(cfg["aestheticPositive"])
        neg = self._text_emb(cfg["aestheticNegative"])
        return np.concatenate([pos, neg]), len(pos)

    @staticmethod
    def _aes(embs, aes_vec):
        sims = embs.astype("float32") @ aes_vec[0].T
        k = aes_vec[1]
        return (sims[:, :k].mean(axis=1) - sims[:, k:].mean(axis=1)) * 100

    def _process(self, chunk: list, cfg: dict):
        import numpy as np
        self._ensure_model(cfg)            # 初回のダウンロード・読み込みは GPU を握らずに行う
        items = self._read_images(chunk, _letterbox)
        gated = False
        if self._model[2] != "cpu":
            if GPU_GATE.llm_holds():
                self.state["current"] = "LLM の応答待ち (GPU を空けて待機中)"
            GPU_GATE.begin_image(lambda: False)
            gated = True
        try:
            with self._model_lock:
                self._to_device()
                model, proc, dev, torch, _ = self._model
                text_key = _score_text_key(cfg)
                with self._lock:
                    if self._model_name != cfg["model"]:
                        self._data.clear()     # 別モデルの埋め込みとは比べられない
                        self._model_name = cfg["model"]
                        self._dirty = True
                    if self._aes_vec is None or self._text_key != text_key:
                        self._aes_vec = self._make_aes_vec(cfg)
                    if self._text_key != text_key and self._data:
                        # 判定の文が変わった: 埋め込みはそのままで aes だけ計算し直す
                        keys = list(self._data)
                        embs = np.stack([self._data[k]["emb"] for k in keys])
                        for k, a in zip(keys, self._aes(embs, self._aes_vec)):
                            self._data[k]["aes"] = float(a)
                        self._dirty = True
                    self._text_key = text_key
                if items:
                    with torch.no_grad():
                        px = proc(images=[x[2] for x in items], return_tensors="pt")["pixel_values"]
                        f = model.get_image_features(pixel_values=px.to(model.device, dtype=model.dtype)).float()
                        embs = torch.nn.functional.normalize(f, dim=-1).cpu().numpy()
                    prompts = [x[3] for x in items]
                    fids = [None] * len(items)
                    idx = [i for i, t in enumerate(prompts) if t]
                    if idx:
                        temb = self._text_emb([prompts[i] for i in idx])
                        for j, i in enumerate(idx):
                            fids[i] = float(embs[i] @ temb[j]) * 100
                    aes = self._aes(embs, self._aes_vec)
                    with self._lock:
                        for (key, m, _, _), e, a, fd in zip(items, embs, aes, fids):
                            self._data[key] = {"m": m, "aes": float(a), "fid": fd,
                                               "emb": e.astype(np.float16)}
                        self._dirty = True
        finally:
            if gated:
                GPU_GATE.end_image()
        # LLM が待っていれば、次のチャンクまでの間に VRAM を空ける (llm() 側の free_vram でも降ろす)
        if GPU_GATE.llm_holds():
            self.offload_gpu()

    # ---- 似た画像のまとめ
    def groups(self, keys: list, threshold: float) -> dict:
        """keys (表示中の画像) を似たものどうしでまとめる。aes の高い順に見て、既存の代表と
        threshold 以上似ていればそのグループに入れ、どれとも似ていなければ新しい代表にする"""
        import numpy as np
        with self._lock:
            self._load()
            have = [k for k in keys if k in self._data]
            missing = [k for k in keys if k not in self._data]
            have.sort(key=lambda k: -self._data[k]["aes"])
            embs = (np.stack([self._data[k]["emb"] for k in have]).astype(np.float32)
                    if have else np.zeros((0, 1), dtype=np.float32))
        reps, members = [], []
        rep_mat = np.empty_like(embs)          # 代表の埋め込みを上から詰めていく (毎回 stack し直さない)
        for i, k in enumerate(have):
            if reps:
                sims = rep_mat[:len(reps)] @ embs[i]
                j = int(sims.argmax())
                if sims[j] >= threshold:
                    members[j].append(k)
                    continue
            rep_mat[len(reps)] = embs[i]
            reps.append(k)
            members.append([k])
        groups = [{"rep": r, "members": ms} for r, ms in zip(reps, members)]
        groups += [{"rep": k, "members": [k], "unscored": True} for k in missing]
        return {"groups": groups, "missing": len(missing)}


SCORER = ImageScorer()
GPU_GATE.add_vram_hook(SCORER.offload_gpu)
