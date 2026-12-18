# -*- coding: utf-8 -*-
"""API: data/*.json とレシピの読み書き"""
from fastapi import APIRouter, Body, HTTPException

from app.config import DATA_DIR, DATA_FILES, RECIPES_DIR, check_name, read_data, read_json, write_json

router = APIRouter()


# ---------------------------------------------------------------- ファイルIO API
@router.get("/api/data/{name}")
def get_data(name: str):
    if name not in DATA_FILES:
        raise HTTPException(404)
    return read_data(name)


@router.put("/api/data/{name}")
def put_data(name: str, body: dict = Body(...)):
    if name not in DATA_FILES:
        raise HTTPException(404)
    write_json(DATA_DIR / f"{name}.json", body)
    return {"ok": True}


@router.get("/api/recipes")
def list_recipes():
    out = {}
    for p in sorted(RECIPES_DIR.glob("*.json")):
        try:
            out[p.stem] = read_json(p)
        except Exception:
            pass
    return out


@router.put("/api/recipes/{name}")
def put_recipe(name: str, body: dict = Body(...)):
    check_name(name)
    RECIPES_DIR.mkdir(exist_ok=True)   # 最後のレシピを消すと git がフォルダごと消すため
    write_json(RECIPES_DIR / f"{name}.json", body)
    return {"ok": True}


@router.delete("/api/recipes/{name}")
def delete_recipe(name: str):
    check_name(name)
    p = RECIPES_DIR / f"{name}.json"
    if p.exists():
        p.unlink()
    return {"ok": True}
