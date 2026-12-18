# -*- coding: utf-8 -*-
"""API: 狙ったタグが出たかの確認 (/api/tagcheck/*)"""
from fastapi import APIRouter, Body

from app.gallery import _GAL_INDEX, _GAL_INDEX_LOCK, _gallery_keys, ensure_gallery_index
from app.analysis.tagcheck import TAGCHECK

router = APIRouter()


@router.post("/api/tagcheck/analyze")
def api_tagcheck_analyze(body: dict = Body(default={})):
    """{items: [{src, path}]} (省略時はギャラリーの全画像) のうち、未確認・更新された分を確認キューに積む"""
    if body.get("items") is not None:
        keys = _gallery_keys(body["items"])
    else:
        ensure_gallery_index()
        with _GAL_INDEX_LOCK:
            keys = list(_GAL_INDEX)
    n = TAGCHECK.enqueue(keys, bool(body.get("force")))
    return {"queued": n, "status": TAGCHECK.status()}


@router.get("/api/tagcheck/status")
def api_tagcheck_status():
    return TAGCHECK.status()


@router.post("/api/tagcheck/cancel")
def api_tagcheck_cancel():
    return {"cancelled": TAGCHECK.cancel(), "status": TAGCHECK.status()}


@router.get("/api/tagcheck/image")
def api_tagcheck_image(path: str, src: str = "output"):
    """1枚の推定タグ (🔍 の画面用)。{detected: [[タグ, 確率, カテゴリ]], check: [確かめた数, 出なかったタグ]}"""
    key = f"{src or 'output'}:{path}"
    with _GAL_INDEX_LOCK:
        e = dict(_GAL_INDEX.get(key) or {})
    chk = TAGCHECK.check_all({key: e.get("tags", [])}, {key: e.get("m")}).get(key)
    return {"detected": TAGCHECK.detected(key), "check": chk}
