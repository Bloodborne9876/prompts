# -*- coding: utf-8 -*-
"""LoRA 名の補完用の一覧 (/api/loras)。backend に合わせて ComfyUI / WebUI から取る"""
import json
import re
import time
from pathlib import Path

import requests

from app.config import load_settings
from app.backends.comfy import comfy_cfg, comfy_lora_names, lora_stem


# --- LoRA 名の補完 (/api/loras)。一覧は backend に合わせて ComfyUI / WebUI から取る
_LORA_CATALOG = {"t": 0.0, "key": None, "items": []}
LORA_CATALOG_TTL = 300   # 秒。LoRA を足したら次の取り直しで候補に出る (refresh=1 で即時)


def lora_sidecar(path) -> dict:
    """LoRA と同じフォルダの 同名.json (WebUI の LoRA 編集画面 / Civitai Helper の形式) から
    activation text / preferred weight / notes を読む → {activation, weight, notes} (無いものは入れない)"""
    if not path:
        return {}
    js = Path(path).with_suffix(".json")
    if not js.is_file():
        return {}
    try:
        d = json.loads(js.read_text(encoding="utf-8-sig", errors="replace"))
    except Exception:
        return {}
    if not isinstance(d, dict):
        return {}
    out = {}
    act = str(d.get("activation text") or "").strip().strip(",").strip()
    if act:
        out["activation"] = act
    try:
        w = float(d.get("preferred weight") or 0)
        if w:
            out["weight"] = w
    except (TypeError, ValueError):
        pass
    if str(d.get("notes") or "").strip():
        out["notes"] = str(d["notes"]).strip()
    return out


def lora_catalog(refresh=False) -> list:
    """[{name, folder, file, activation?, weight?, notes?}] (name = <lora:名前> に書く stem。後ろ3つは lora_sidecar())。同じ stem はひとつにまとめる
    ComfyUI は comfy_resolve_lora() と同じく Anima 系フォルダを優先するので、残す方もそれに合わせる"""
    settings = load_settings()
    backend = settings.get("backend", "webui")
    key = (backend, settings.get("apiUrl") if backend == "webui" else (settings.get("comfy") or {}).get("comfyUrl"))
    if not refresh and _LORA_CATALOG["key"] == key and time.time() - _LORA_CATALOG["t"] < LORA_CATALOG_TTL:
        return _LORA_CATALOG["items"]
    items = []
    if backend == "comfyui":
        cfg = comfy_cfg(settings)
        try:   # LoRA の実フォルダ (extra_model_paths.yaml の分も入る)。json を読むためだけなので取れなくても続ける
            r = requests.get(cfg.get("comfyUrl", "http://127.0.0.1:8188").rstrip("/") + "/internal/folder_paths", timeout=10)
            roots = [Path(p) for p in (r.json().get("loras") or [])] if r.ok else []
        except Exception:
            roots = []
        for f in comfy_lora_names(cfg, refresh=True):
            parts = re.split(r"[\\/]", f)
            path = next((p / f for p in roots if (p / f).is_file()), None)
            items.append({"name": lora_stem(f), "folder": "/".join(parts[:-1]), "file": f,
                          **lora_sidecar(path)})
        items.sort(key=lambda it: ("anima" not in it["file"].lower(), it["file"]))
    else:
        r = requests.get(settings["apiUrl"].rstrip("/") + "/sdapi/v1/loras", timeout=20)
        r.raise_for_status()
        for x in r.json():
            parts = re.split(r"[\\/]", x.get("path") or x["name"])
            low = [p.lower() for p in parts]
            base = max((i for i, p in enumerate(low) if p in ("lora", "loras")), default=len(parts) - 2)
            items.append({"name": x["name"], "folder": "/".join(parts[base + 1:-1]), "file": x.get("path") or x["name"],
                          **lora_sidecar(Path(x["path"]) if x.get("path") else None)})
    seen, uniq = set(), []
    for it in items:
        if it["name"].lower() not in seen:
            seen.add(it["name"].lower())
            uniq.append(it)
    _LORA_CATALOG.update(t=time.time(), key=key, items=uniq)
    return uniq
