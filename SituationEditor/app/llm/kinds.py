# -*- coding: utf-8 -*-
"""LLM_KINDS: 作る種類 (character / outfit / situation) ごとのスキーマ・テンプレート変数・正規化、送信履歴"""
import json
import re
import threading
import time

from fastapi import HTTPException

from app.config import DATA_DIR, read_data, write_json
from app.tags import normalize_tag_text


# テンプレートに関係なく system の末尾に必ず付ける規則
LLM_FIXED_RULES = (
    "Output exactly one JSON object that matches the given schema, with no extra text.\n"
    "Every string value must start and end with a double quote, e.g. \"note\": \"text\". Do not use backslashes.\n"
)


def llm_load_template(settings: dict, kind: str) -> dict:
    """data/<promptDir>/<kind>.md を "## 節名" で分割して {節名: 本文} を返す"""
    d = DATA_DIR / ((settings.get("llm") or {}).get("promptDir") or "llm")
    path = d / f"{kind}.md"
    if not path.exists():
        raise HTTPException(400, f"プロンプトテンプレートがありません: {path}")
    sections, cur = {}, None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        m = re.match(r"^##\s+(\w+)\s*$", line)
        if m:
            cur = m.group(1).lower()
            sections[cur] = []
        elif cur:
            sections[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def llm_template_help(settings: dict, kind: str) -> str:
    """テンプレート先頭の "# ..." コメント行 (使える変数の説明) を返す"""
    d = DATA_DIR / ((settings.get("llm") or {}).get("promptDir") or "llm")
    path = d / f"{kind}.md"
    out = []
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("## "):
                break
            if line.startswith("#"):
                out.append(line.lstrip("#").strip())
    return "\n".join(out)


def llm_render(template: str, vars: dict) -> str:
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(vars.get(m.group(1), "")), template)


def slugify_id(s: str, fallback: str) -> str:
    v = re.sub(r"[^a-z0-9_]+", "_", str(s or "").lower()).strip("_")
    return v or fallback


def unique_id(base: str, taken) -> str:
    if base not in taken:
        return base
    n = 2
    while f"{base}_{n}" in taken:
        n += 1
    return f"{base}_{n}"


def _str_props(*names):
    return {n: {"type": "string"} for n in names}


def _obj_schema(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def llm_context():
    return {
        "characters": read_data("characters")["characters"],
        "situations": read_data("situations")["situations"],
        "faces": read_data("faces")["faces"],
    }


def _find_char(ctx, char_id):
    return next((c for c in ctx["characters"] if c.get("id") == char_id), None) if char_id else None


def _char_summary(c) -> str:
    if not c:
        return "(指定なし)"
    return "\n".join(x for x in [
        f"name: {c.get('name', '')}", f"series: {c.get('series', '')}",
        f"description: {c.get('description', '')}", f"appearance tags: {c.get('base', '')}",
    ] if x.split(": ", 1)[1])


# --- character
def _character_schema(ctx, settings):
    outfit = _obj_schema(_str_props("key", "tags", "note"))
    props = _str_props("id", "name", "series", "base", "description")
    props["outfits"] = {"type": "array", "items": outfit}
    return _obj_schema(props)


def _character_vars(inp, existing, ctx, settings):
    return {"series": inp.get("series", ""), "name": inp.get("name", ""), "text": inp.get("text", ""),
            "existing": json.dumps(existing or {}, ensure_ascii=False, indent=2)}


def _character_normalize(obj, inp, ctx, settings, warnings):
    taken = {c.get("id") for c in ctx["characters"]}
    name = str(obj.get("name") or inp.get("name") or "").strip()
    outfits, notes = {}, {}
    for o in obj.get("outfits") or []:
        if not isinstance(o, dict):
            continue
        key = slugify_id(o.get("key"), f"outfit{len(outfits) + 1}")
        key = unique_id(key, outfits)
        outfits[key] = normalize_tag_text(o.get("tags", ""), f"outfits.{key}", warnings)
        notes[key] = str(o.get("note") or "").strip()
    if outfits and "normal" not in outfits:   # 先頭を既定服装 normal にそろえる
        first = next(iter(outfits))
        outfits = {("normal" if k == first else k): v for k, v in outfits.items()}
        notes = {("normal" if k == first else k): v for k, v in notes.items()}
    outfits.setdefault("normal", "")
    return {
        "id": unique_id(slugify_id(obj.get("id") or name, "char"), taken),
        "name": name,
        "series": str(obj.get("series") or inp.get("series") or "").strip(),
        "base": normalize_tag_text(obj.get("base", ""), "base", warnings),
        "description": str(obj.get("description") or "").strip(),
        "outfits": outfits, "outfitNotes": notes,
    }


# --- outfit
def _outfit_schema(ctx, settings):
    return _obj_schema(_str_props("key", "tags", "note"))


def _outfit_vars(inp, existing, ctx, settings):
    c = _find_char(ctx, inp.get("characterId"))
    if not c:
        raise HTTPException(400, "服装の依頼には対象キャラ (characterId) が必要です")
    return {"character": _char_summary(c), "text": inp.get("text", ""),
            "existingKeys": ", ".join((c.get("outfits") or {}).keys()) or "(なし)",
            "existing": json.dumps(existing or {}, ensure_ascii=False, indent=2)}


def _outfit_normalize(obj, inp, ctx, settings, warnings):
    c = _find_char(ctx, inp.get("characterId")) or {}
    key = slugify_id(obj.get("key"), "outfit")
    if key in (c.get("outfits") or {}):
        warnings.append({"level": "info", "field": "key", "tag": key,
                         "text": f"服装キー「{key}」は既にあります (登録時に上書きするか確認します)"})
    return {"key": key, "tags": normalize_tag_text(obj.get("tags", ""), "tags", warnings),
            "note": str(obj.get("note") or "").strip()}


# --- situation
def _situation_categories(settings):
    return settings.get("situationCategories") or ["その他"]


def _situation_schema(ctx, settings):
    props = _str_props("id", "name", "base", "negativeExtra", "notes")
    props["category"] = {"type": "string", "enum": _situation_categories(settings)}
    props["variations"] = {"type": "array", "items": {"type": "string"}}
    props["defaultFace"] = {"type": "string", "enum": ["none"] + [f["id"] for f in ctx["faces"]]}
    props["defaultSize"] = {"type": "string", "enum": list((settings.get("sizes") or {"portrait_v": {}}).keys())}
    return _obj_schema(props)


LLM_MAX_FRAMES = 12


def _situation_frames(inp) -> int:
    """コマ数 (0 = 指定なし。LLM に variationCount 前後で任せる)"""
    try:
        return max(0, min(int(inp.get("frames") or 0), LLM_MAX_FRAMES))
    except (TypeError, ValueError):
        return 0


def _situation_vars(inp, existing, ctx, settings):
    frames = _situation_frames(inp)
    vcount = (settings.get("llm") or {}).get("variationCount", 4)
    if frames:
        rule = (f"ちょうど {frames} 件 (1件 = 1コマ)。状況に書かれた動作を、書かれた順番どおりに1コマずつ割り当てる。"
                "場所・時間帯・光・カメラの距離など全コマで変えないものは base に入れ、"
                "各コマにはそのコマの動作・ポーズ・手の動き・視線・アングル・小物のタグだけを 3〜8 個書く。")
    else:
        rule = (f"差分ごとに追加するタグ列。{vcount} 件前後、1件あたり 3〜8 タグ。"
                "ポーズ・視線・手の動き・小物・アングルなどを変えて、絵として違いが出るようにする。")
    c = _find_char(ctx, inp.get("characterId"))
    outfit_key = inp.get("outfit") or "normal"
    outfit_tags = ((c or {}).get("outfits") or {}).get(outfit_key) \
        or (settings.get("outfitTemplates") or {}).get(outfit_key, "")
    outfit_note = ((c or {}).get("outfitNotes") or {}).get(outfit_key, "")
    sizes = settings.get("sizes") or {}
    return {
        "character": _char_summary(c),
        "outfit": f"{outfit_key}: {outfit_tags}" + (f" ({outfit_note})" if outfit_note else ""),
        "text": inp.get("text", ""),
        "category": inp.get("category") or "(LLM に任せる)",
        "categories": ", ".join(_situation_categories(settings)),
        "faces": "\n".join([f"- none: 指定なし"] + [f"- {f['id']}: {f.get('name', '')}" for f in ctx["faces"]]),
        "sizes": "\n".join(f"- {k}: {v.get('width')}x{v.get('height')}" for k, v in sizes.items()),
        "variationCount": vcount,
        "frames": f"{frames} コマ (variations をちょうど {frames} 件、動作の順番どおりに)" if frames else "(LLM に任せる)",
        "variationRule": rule,
        "existing": json.dumps(existing or {}, ensure_ascii=False, indent=2),
    }


def _situation_normalize(obj, inp, ctx, settings, warnings):
    taken = {s.get("id") for s in ctx["situations"]}
    cats = _situation_categories(settings)
    face_ids = {f["id"] for f in ctx["faces"]}
    sizes = list((settings.get("sizes") or {}).keys()) or ["portrait_v"]
    name = str(obj.get("name") or "").strip() or "LLMシチュエーション"
    category = inp.get("category") or obj.get("category")
    if category not in cats:
        category = cats[-1]
    face = obj.get("defaultFace")
    size = obj.get("defaultSize")
    frames = _situation_frames(inp)
    variations = []
    for i, v in enumerate(obj.get("variations") or []):
        t = normalize_tag_text(v, f"variations[{i + 1}]", warnings)
        # コマ指定時は同じポーズのコマもあり得るので重複を残す (順番 = コマ番号)
        if t and (frames or t not in variations):
            variations.append(t)
    if frames and len(variations) != frames:
        warnings.append({"level": "info", "field": "variations", "tag": "",
                         "text": f"コマ数 {frames} に対して {len(variations)} 件返りました (variations 欄で調整してください)"})
    return {
        "id": unique_id(slugify_id(obj.get("id") or name, f"situ_{int(time.time()) % 100000}"), taken),
        "name": name, "category": category, "tags": [],
        "base": normalize_tag_text(obj.get("base", ""), "base", warnings),
        "variations": variations,
        "negativeExtra": normalize_tag_text(obj.get("negativeExtra", ""), "negativeExtra", []),
        "defaultOutfit": inp.get("outfit") or "normal",
        "defaultFace": face if face in face_ids else "none",
        "defaultSize": size if size in sizes else sizes[0],
        "notes": str(obj.get("notes") or "").strip(),
        "frames": frames,   # GUI 表示用。登録時 (situFromLlm) には持ち込まない
    }


# instr = 「指示」として履歴・登録に残す入力欄 (キャラ・服装の選択は含めない)。static/js/llm.js の LLM_INSTR_FIELDS と同じにする
LLM_KINDS = {
    "character": {"schema": _character_schema, "vars": _character_vars, "normalize": _character_normalize,
                  "instr": ("series", "name", "text")},
    "outfit": {"schema": _outfit_schema, "vars": _outfit_vars, "normalize": _outfit_normalize,
               "instr": ("text",)},
    "situation": {"schema": _situation_schema, "vars": _situation_vars, "normalize": _situation_normalize,
                  "instr": ("text", "frames", "category")},
}

LLM_HISTORY_MAX = 300   # 送信履歴の上限 (全種類合計。古いものから捨てる)
_LLM_HISTORY_LOCK = threading.Lock()


def llm_record_history(kind: str, mode: str, inp: dict, system: dict, provider: str, model: str):
    """送信した指示を data/llm_history.json の先頭に追記する。同じ種類・同じ指示の古い履歴は消す (最新の1件だけ残す)"""
    instr = {k: inp.get(k) for k in LLM_KINDS[kind]["instr"]}
    if not any(str(v or "").strip() for v in instr.values()):
        return
    entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": kind, "mode": mode, "input": instr,
             "characterId": inp.get("characterId") or "", "outfit": inp.get("outfit") or "",
             "systemId": system.get("id") or "", "systemName": system.get("name") or "",
             "provider": provider, "model": model or ""}
    with _LLM_HISTORY_LOCK:
        try:
            hist = read_data("llm_history").get("history") or []
        except (OSError, ValueError):
            hist = []
        hist = [h for h in hist if not (h.get("kind") == kind and h.get("input") == instr)]
        write_json(DATA_DIR / "llm_history.json", {"history": ([entry] + hist)[:LLM_HISTORY_MAX]})
