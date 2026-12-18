# -*- coding: utf-8 -*-
"""API: LoRA・モデルの一覧"""
import re

from fastapi import APIRouter, HTTPException

from app.config import load_settings
from app.backends.comfy import ComfyError, comfy_cfg, comfy_load_template, comfy_model_names, comfy_model_node
from app.loras import lora_catalog

router = APIRouter()


@router.get("/api/loras")
def api_loras(q: str = "", limit: int = 20, refresh: int = 0):
    """LoRA 名の候補。名前の前方一致 → 名前の部分一致 → フォルダ名の部分一致 → activation text の部分一致 の順。空白と _ は同じに扱う"""
    try:
        items = lora_catalog(bool(refresh))
    except Exception as e:
        raise HTTPException(502, f"LoRA 一覧を取得できません: {e}")
    norm = lambda s: re.sub(r"[\s_]+", "_", s.lower())
    qn = norm(q.strip())
    if not qn:
        return items[:limit]
    pref, sub, folder, act = [], [], [], []
    for it in items:
        n = norm(it["name"])
        if n.startswith(qn):
            pref.append(it)
        elif qn in n:
            sub.append(it)
        elif qn in norm(it["folder"]):
            folder.append(it)
        elif qn in norm(it.get("activation", "")):
            act.append(it)
    return (pref + sub + folder + act)[:limit]


@router.get("/api/models")
def api_models():
    """レシピ・フリータブのモデル選択欄用 → {supported, models, templateDefault, templateHiresDefault}
    今は comfyui バックエンドだけ対応"""
    settings = load_settings()
    if settings.get("backend") != "comfyui":
        return {"supported": False, "models": [], "templateDefault": ""}
    cfg = comfy_cfg(settings)

    def default_of(hires):
        try:
            n, field = comfy_model_node(comfy_load_template(cfg, hires), cfg)
            return (n["class_type"], n["inputs"].get(field)) if n else (None, "")
        except ComfyError:
            return None, ""
    cls, tpl = default_of(False)
    _, tpl_hr = default_of(True) if cfg.get("workflowHires") else (None, "")
    if not cls:
        return {"supported": False, "models": [], "templateDefault": "",
                "error": "テンプレートにモデル読み込みノード (UNETLoader / CheckpointLoaderSimple) がありません"}
    try:
        models = comfy_model_names(cfg, cls)
    except Exception as e:
        raise HTTPException(502, f"ComfyUI からモデル一覧を取得できません: {e}")
    return {"supported": True, "models": models,
            "templateDefault": tpl if isinstance(tpl, str) else "",
            "templateHiresDefault": tpl_hr if isinstance(tpl_hr, str) else ""}
