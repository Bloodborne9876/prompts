# -*- coding: utf-8 -*-
"""API: 手の崩れの点数化 (/api/handcheck/*、Issue #2)"""
from fastapi import APIRouter, Body

from app.gallery import _GAL_INDEX, _GAL_INDEX_LOCK, _gallery_keys, ensure_gallery_index
from app.analysis.handcheck import HANDCHECK, handcheck_cfg

router = APIRouter()


@router.post("/api/handcheck/analyze")
def api_handcheck_analyze(body: dict = Body(default={})):
    """{items: [{src, path}]} (省略時はギャラリーの全画像) のうち、未確認・更新された分を確認キューに積む"""
    if body.get("items") is not None:
        keys = _gallery_keys(body["items"])
    else:
        ensure_gallery_index()
        with _GAL_INDEX_LOCK:
            keys = list(_GAL_INDEX)
    n = HANDCHECK.enqueue(keys, bool(body.get("force")))
    return {"queued": n, "status": HANDCHECK.status()}


@router.get("/api/handcheck/status")
def api_handcheck_status():
    return {**HANDCHECK.status(), "threshold": handcheck_cfg()["threshold"]}


@router.post("/api/handcheck/cancel")
def api_handcheck_cancel():
    return {"cancelled": HANDCHECK.cancel(), "status": HANDCHECK.status()}


@router.get("/api/handcheck/image")
def api_handcheck_image(path: str, src: str = "output"):
    """1枚の手 {hands: [{box, conf, score, p}]} (崩れ度の高い順)"""
    return {"hands": HANDCHECK.hands(f"{src or 'output'}:{path}")}
