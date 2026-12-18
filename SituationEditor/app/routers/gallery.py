# -*- coding: utf-8 -*-
"""API: ギャラリー一覧・画像の配信・削除・PNG 情報"""
from PIL import Image
from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse

from app.config import load_settings
from app.gallery import _GAL_INDEX, _GAL_INDEX_LOCK, _resolve_gallery_path, ensure_gallery_index, gallery_roots
from app.analysis.score import SCORER
from app.analysis.tagcheck import TAGCHECK
from app.analysis.handcheck import HANDCHECK

router = APIRouter()


@router.get("/api/gallery")
def api_gallery(rebuild: int = 0):
    settings = load_settings()
    roots = gallery_roots(settings)
    ensure_gallery_index(bool(rebuild), settings)
    with _GAL_INDEX_LOCK:
        gidx = {k: (v.get("tags") or [], v.get("m")) for k, v in _GAL_INDEX.items()}
    SCORER.prune(set(gidx))
    TAGCHECK.prune(set(gidx))
    HANDCHECK.prune(set(gidx))
    scores = SCORER.lookup(settings)
    hscores = HANDCHECK.lookup(settings)
    tcheck = TAGCHECK.check_all({k: v[0] for k, v in gidx.items()}, {k: v[1] for k, v in gidx.items()}, settings)
    result = {}
    for root in roots:
        root_dir = root["dir"]
        # 既定の output/ はフォルダ名をそのまま使う（既存のギャラリー選択と互換）。
        # 追加フォルダはラベルを前置してキー衝突を避ける
        prefix = "" if root["src"] == "output" else f"[{root['label']}] "
        for folder in sorted(root_dir.iterdir()):
            if not folder.is_dir():
                continue
            entries = []
            for p in sorted(folder.rglob("*.png")):
                key = p.relative_to(root_dir).as_posix()
                idx_key = root["src"] + ":" + key
                e = _GAL_INDEX.get(idx_key, {})
                item = {
                    "src": root["src"],
                    "path": key,
                    "mtime": int(p.stat().st_mtime),
                    "hires": e.get("hires", False),
                    "tags": e.get("tags", []),
                }
                sc = scores.get(idx_key)
                if sc and sc[0] == e.get("m"):     # 画像が書き換わった後の古いスコアは出さない
                    item["aes"] = round(sc[1], 2)
                    if sc[2] is not None:
                        item["fid"] = round(sc[2], 1)
                tc = tcheck.get(idx_key)
                if tc:                              # [確かめたタグ数, [[出なかったタグ, 確率], ...]]
                    item["tc"] = tc
                hc = hscores.get(idx_key)
                if hc and hc[0] == e.get("m"):     # [手の崩れ度 0〜1, 見つかった手の数]
                    item["hc"] = [round(hc[1], 3), hc[2]]
                entries.append(item)
            if entries:
                result[prefix + folder.name] = entries
    return result


@router.post("/api/delete-images")
def api_delete_images(body: dict = Body(...)):
    # items: [{"src": "output"|"ext0"..., "path": "..."}, ...]。
    # 旧形式の paths (output/ 直下の相対パスのみ) も後方互換で受け付ける
    items = body.get("items")
    if items is None:
        items = [{"src": "output", "path": p} for p in body.get("paths", [])]
    deleted, errors = [], []
    for it in items:
        src, rel = it.get("src", "output"), it.get("path")
        try:
            target = _resolve_gallery_path(src, rel)
            if target.exists():
                target.unlink()
            deleted.append(rel)
        except Exception as e:
            errors.append({"path": rel, "error": str(e)})
    return {"deleted": deleted, "errors": errors}


@router.get("/api/imageinfo")
def api_imageinfo(path: str, src: str = "output"):
    # path はルート (output/ または galleryExtraDirs) 以下の相対パス
    # (例: "_free/20260621_081251/free_001.png")
    target = _resolve_gallery_path(src, path)
    if not target.exists():
        raise HTTPException(404, "ファイルが見つかりません")
    img = Image.open(target)
    info = img.info  # PNG テキストチャンク
    return {
        "parameters": info.get("parameters", ""),
        "comment": info.get("comment", ""),
    }


@router.get("/api/gallery-file")
def api_gallery_file(src: str, path: str):
    """追加フォルダ (galleryExtraDirs) 用の画像配信。output/ は従来通り /output/ の
    静的マウントを使うが、追加フォルダは設定変更を再起動なしで反映するため都度解決する"""
    target = _resolve_gallery_path(src, path)
    if not target.exists():
        raise HTTPException(404, "ファイルが見つかりません")
    return FileResponse(target)
