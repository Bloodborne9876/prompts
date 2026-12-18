# -*- coding: utf-8 -*-
"""API: 画像スコア・似た画像のまとめ (/api/scores/*)"""
from fastapi import APIRouter, Body

from app.gallery import _GAL_INDEX, _gallery_keys, ensure_gallery_index
from app.analysis.score import SCORER, scoring_cfg

router = APIRouter()


@router.post("/api/scores/analyze")
def api_scores_analyze(body: dict = Body(default={})):
    """{items: [{src, path}]} の画像 (省略時はギャラリーの全画像) のうち、未計算・更新された分を計算キューに積む。
    force: true なら計算済みも計算し直す"""
    if body.get("items") is not None:
        keys = _gallery_keys(body["items"])
    else:
        ensure_gallery_index()
        keys = list(_GAL_INDEX)
    n = SCORER.enqueue(keys, bool(body.get("force")))
    return {"queued": n, "status": SCORER.status()}


@router.get("/api/scores/status")
def api_scores_status():
    return SCORER.status()


@router.post("/api/scores/cancel")
def api_scores_cancel():
    return {"cancelled": SCORER.cancel(), "status": SCORER.status()}


@router.post("/api/scores/groups")
def api_scores_groups(body: dict = Body(...)):
    """{items: [{src, path}], threshold?} → {groups: [{rep, members[]}], missing}。キーは "src:path"。
    未計算の画像はそれぞれ1枚のグループ (unscored) にする"""
    cfg = scoring_cfg()
    th = float(body.get("threshold") or cfg["similarThreshold"])
    return SCORER.groups(_gallery_keys(body.get("items")), max(0.5, min(th, 0.999)))
