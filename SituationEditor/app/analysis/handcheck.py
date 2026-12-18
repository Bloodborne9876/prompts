# -*- coding: utf-8 -*-
"""HandChecker / HANDCHECK: 手の崩れの点数化 (Issue #2)

画像から手を検出し (ultralytics の YOLO、Impact Pack と同じ hand_yolov8s.pt)、手の周りを切り抜いて
WD14 タガー (TagChecker と同じモデルを共有) にかけ、崩れを表すタグ (bad_hands / fewer_digits など) の確率を読む。
どちらも CPU で動かすので GPU_GATE は使わない。
実体は output/.image_hands.json: キー → {"m": mtime_ns, "h": [[x1, y1, x2, y2, 検出の確信度, {タグ: 確率}], ...]}。
崩れ度 (0〜1) = 手ごとの「見るタグの確率 × 重み」の最大 (手の中でも最大) × scale。しきい値を変えても計算し直さない。
タガーはこの種のタグをほとんど付けない (確率は高くても 0.02 程度) ので、確率そのものではなく並べ替えの目安として使う。
実画像 300 枚 (手 381 個) で scale 50 のとき: 中央値 0.05 / 上位 10% 0.25 / 上位 3% 0.4 / 最大 0.9。
上位には指の形がおかしい手が多いが、指を広げたきれいな手も混じる (精度は半分くらい)"""
import json
import os
from pathlib import Path

import requests
from PIL import Image

from app.config import OUTPUT_DIR, load_settings
from app.analysis.base import BackgroundAnalyzer
from app.analysis.tagcheck import TAGCHECK, TagChecker, tagger_cfg

HAND_CHECK_FILE = OUTPUT_DIR / ".image_hands.json"
HANDCHECK_DEFAULTS = {
    "detector": "",              # 手の検出モデル (.pt) のパス。空なら ComfyUI の ultralytics_bbox フォルダの detectorName
    "detectorName": "hand_yolov8s.pt",
    "detectConf": 0.35,          # 手とみなす検出の確信度
    "crop": 1.5,                 # 切り抜く範囲 (検出枠の長辺の倍率。指の先まで入るように広めに取る)
    "minSize": 48,               # これより小さい手 (検出枠の長辺 px) は見ない (遠くの手は読み取れない)
    "maxHands": 6,
    # 見るタグと重み (確率 × 重み の最大 × scale が崩れ度)。タガーの語彙にあるものだけ使う。
    # fewer_digits は握った手 (指が見えない) にも付くので軽くする
    "tags": {"bad_hands": 1.0, "fewer_digits": 0.5, "bad_anatomy": 0.5, "extra_arms": 0.5},
    "scale": 50,
    "threshold": 0.35,           # これ以上を「崩れ」とする目安 (上位 5% 前後。GUI 側で変えられる)
    "auto": False,               # true: 生成した画像をすぐ確かめる
    "batchSize": 4,
    "idleUnloadSec": 300,
}


def handcheck_cfg(settings: dict = None) -> dict:
    settings = settings if settings is not None else load_settings()
    cfg = {**HANDCHECK_DEFAULTS, **(settings.get("handcheck") or {})}
    cfg["_comfyUrl"] = (settings.get("comfy") or {}).get("comfyUrl", "http://127.0.0.1:8188")
    cfg["_tagger"] = tagger_cfg(settings)
    return cfg


def hand_score(hands: list, weights: dict, scale: float = 1.0) -> float:
    """手の配列 (キャッシュの h) → 崩れ度 0〜1 (手が無ければ 0)"""
    best = 0.0
    for h in hands:
        p = h[5]
        best = max([best] + [p.get(t, 0.0) * float(w) for t, w in weights.items()])
    return min(1.0, best * float(scale))


class HandChecker(BackgroundAnalyzer):
    label = "handcheck"

    def __init__(self):
        super().__init__()
        self._detector_path = ""

    def _cfg(self, settings: dict = None) -> dict:
        return handcheck_cfg(settings)

    def _load_file(self, cfg: dict):
        raw = json.loads(HAND_CHECK_FILE.read_text(encoding="utf-8"))
        self._data.update(raw.get("data") or {})

    def _save_file(self):
        tmp = HAND_CHECK_FILE.with_name(HAND_CHECK_FILE.name + ".tmp")
        tmp.write_text(json.dumps({"data": self._data}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, HAND_CHECK_FILE)

    # ---- モデル: 手の検出 (YOLO, CPU) とタガー (TAGCHECK のものを借りる)
    def _detector_file(self, cfg: dict) -> str:
        if cfg.get("detector"):
            p = Path(cfg["detector"])
            if not p.exists():
                raise RuntimeError(f"handcheck.detector のファイルがありません: {p}")
            return str(p)
        try:
            r = requests.get(cfg["_comfyUrl"].rstrip("/") + "/internal/folder_paths", timeout=10)
            r.raise_for_status()
            dirs = r.json().get("ultralytics_bbox") or []
        except Exception as e:
            raise RuntimeError(f"手の検出モデルの場所を ComfyUI から引けません ({e})。"
                               "settings.handcheck.detector に .pt のパスを書いてください")
        for d in dirs:
            p = Path(d) / cfg["detectorName"]
            if p.exists():
                return str(p)
        raise RuntimeError(f"{cfg['detectorName']} が ComfyUI の ultralytics/bbox にありません")

    def _ensure_model(self, cfg: dict):
        path = self._detector_file(cfg)
        if self._model is None or self._detector_path != path:
            try:
                from ultralytics import YOLO
            except ImportError:
                raise RuntimeError("ultralytics が入っていません (pip install ultralytics)")
            self.state["current"] = f"手の検出モデル読み込み中: {Path(path).name}"
            self._model = YOLO(path)
            self._detector_path = path
        tagger = TAGCHECK._ensure_model(cfg["_tagger"])
        self.state.update(modelLoaded=True, device="cpu")
        return self._model, tagger

    def _unload(self):
        super()._unload()
        self._detector_path = ""
        # 借りたタガーは、TagChecker の計算スレッドが動いていなければ (=そちらが降ろす機会が無い) ここで降ろす
        with TAGCHECK._lock:
            if not TAGCHECK.state["running"] and not (TAGCHECK._thread and TAGCHECK._thread.is_alive()):
                TAGCHECK._unload()

    # ---- 解析
    @staticmethod
    def crop_boxes(boxes, size, cfg):
        """検出枠 [(x1, y1, x2, y2, conf)] → 切り抜き範囲 (正方形、画像の外は詰める)"""
        W, H = size
        out = []
        for x1, y1, x2, y2, conf in boxes:
            side = max(x2 - x1, y2 - y1)
            if side < float(cfg["minSize"]):
                continue
            s = side * float(cfg["crop"]) / 2
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            out.append(((int(max(0, cx - s)), int(max(0, cy - s)), int(min(W, cx + s)), int(min(H, cy + s))),
                        (x1, y1, x2, y2, conf)))
        return out

    def _process(self, chunk: list, cfg: dict):
        import numpy as np
        yolo, (sess, names, size, _) = self._ensure_model(cfg)
        watch = [(t, names.index(t)) for t in cfg["tags"] if t in names]
        items = self._read_images(chunk, lambda im: im.convert("RGB"))
        results = {}
        for key, m, im, _ in items:
            det = yolo.predict(im, conf=float(cfg["detectConf"]), device="cpu", verbose=False)[0]
            boxes = sorted(((*map(float, b.xyxy[0].tolist()), float(b.conf)) for b in det.boxes),
                           key=lambda b: -b[4])[:int(cfg["maxHands"])]
            crops = self.crop_boxes(boxes, im.size, cfg)
            hands = []
            if crops:
                x = np.ascontiguousarray(np.stack([TagChecker._prep(im.crop(c), size) for c, _ in crops]))
                probs = sess.run(None, {sess.get_inputs()[0].name: x})[0]
                for (_, b), p in zip(crops, probs):
                    hands.append([round(b[0]), round(b[1]), round(b[2]), round(b[3]), round(b[4], 3),
                                  {t: round(float(p[i]), 3) for t, i in watch}])
            results[key] = {"m": m, "h": hands}
        with self._lock:
            self._data.update(results)
            self._dirty = True

    # ---- 結果
    def lookup(self, settings: dict = None) -> dict:
        """{key: (mtime_ns, 崩れ度, 手の数)}"""
        cfg = self._cfg(settings)
        with self._lock:
            self._load(cfg)
            return {k: (e["m"], hand_score(e["h"], cfg["tags"], cfg["scale"]), len(e["h"]))
                    for k, e in self._data.items()}

    def hands(self, key: str, settings: dict = None) -> list:
        """1枚の手 [{box, conf, score, p}] (崩れ度の高い順)"""
        cfg = self._cfg(settings)
        with self._lock:
            self._load(cfg)
            e = self._data.get(key)
            if not e:
                return []
            rows = [{"box": h[:4], "conf": h[4], "score": round(hand_score([h], cfg["tags"], cfg["scale"]), 3), "p": h[5]}
                    for h in e["h"]]
        return sorted(rows, key=lambda r: -r["score"])


HANDCHECK = HandChecker()
