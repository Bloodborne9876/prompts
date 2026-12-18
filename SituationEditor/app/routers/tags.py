# -*- coding: utf-8 -*-
"""API: タグ補完・辞書への追加・候補・直し方・確認"""
import csv
import re
import time

from fastapi import APIRouter, Body, HTTPException

from app import tags as tagdb
from app.config import DATA_DIR, write_json
from app.tags import TAG_CATEGORY, USER_TAGS_FILE, _TAG_FIXES_LOCK, _USER_TAGS_LOCK, normalize_tag, normalize_tag_text, read_tag_fixes, suggest_tags, tag_dict_key, tag_index

router = APIRouter()


@router.post("/api/tags/add")
def api_tags_add(body: dict = Body(...)):
    """タグを自前の追加辞書 (data/user_tags.csv) に足し、起動中の辞書 (tagdb.TAGS) にもすぐ入れる {tags: [...]} → {added, skipped}
    以後は ⚠ 辞書に無いタグ の判定・タグ補完・/api/tags/check に効く。LoRA・ワイルドカード・重み付きなどは足さない"""
    added, skipped = [], []
    with _USER_TAGS_LOCK:
        names = tag_index()["names"]
        new_rows = []
        for raw in body.get("tags") or []:
            t = normalize_tag(str(raw))
            key = tag_dict_key(t)
            if not t or t[0] in "<{_(" or any(c in t for c in ",:$|{}<>\n") or "__" in t:
                skipped.append({"tag": str(raw), "reason": "タグとして足せない形"})
            elif key in names or key in {r[0] for r in new_rows}:
                skipped.append({"tag": t, "reason": "辞書にある"})
            else:
                new_rows.append([key, "0", "0", ""])
                added.append(t)
        if new_rows:
            USER_TAGS_FILE.parent.mkdir(exist_ok=True)
            with open(USER_TAGS_FILE, "a", encoding="utf-8", newline="") as f:
                csv.writer(f).writerows(new_rows)
            for key, *_rest in new_rows:
                TAG_CATEGORY[key] = 0
                tagdb.TAGS.append((key, 0, [], ""))   # 件数 0 なので末尾で count 降順のまま。索引は件数が変わると作り直される
    return {"added": added, "skipped": skipped}


@router.post("/api/tags/exact")
def api_tags_exact(body: dict = Body(...)):
    """タグ名の完全一致で件数だけをまとめて引く (キャラタブでの人気度バッジ表示用)"""
    names = body.get("names") or []
    tag_count = {name: count for name, count, _aliases, _jp in tagdb.TAGS}
    return {n: tag_count.get(n, 0) for n in names}


@router.get("/api/tags")
def api_tags(q: str = "", limit: int = 10):
    q = q.strip().lower()
    if not q:
        return []
    is_jp = any(ord(c) > 0x7F for c in q)
    qn = q.replace(" ", "_")
    pref, sub, alias, jp_hits = [], [], [], []
    for name, count, aliases, jp in tagdb.TAGS:
        if is_jp:
            if jp and q in jp:
                jp_hits.append((name, count, jp))
        elif name.startswith(qn):
            pref.append((name, count, jp))
        elif qn in name:
            sub.append((name, count, jp))
        elif any(a.startswith(qn) for a in aliases):
            alias.append((name, count, jp))
        if len(pref) >= limit and len(jp_hits) >= limit:
            break
    hits = (jp_hits if is_jp else pref + sub + alias)[:limit]
    return [{"tag": t, "count": c, "jp": j} for t, c, j in hits]


@router.post("/api/tags/suggest")
def api_tags_suggest(body: dict = Body(...)):
    """辞書に無いタグに近い辞書タグを返す {tags: [...], limit} → {タグ: [{tag, count, jp}]} (LLM作成タブの ⚠ 用)"""
    limit = max(1, min(int(body.get("limit") or 6), 20))
    tags = [str(t) for t in (body.get("tags") or []) if str(t).strip()][:50]
    return {t: suggest_tags(t, limit) for t in tags}


@router.get("/api/tags/fixes")
def api_tags_fixes():
    return {"fixes": read_tag_fixes()}


@router.post("/api/tags/fixes")
def api_tags_fixes_add(body: dict = Body(...)):
    """直した記録を足す {tag, to: [タグ…] (空 = 消す) | null (記録を消す)} → {tag, fix}"""
    tag = normalize_tag(str(body.get("tag") or ""))
    if not tag:
        raise HTTPException(400, "tag が空です")
    to = body.get("to")
    with _TAG_FIXES_LOCK:
        fixes = read_tag_fixes()
        if to is None:
            fixes.pop(tag, None)
            fix = None
        else:
            if not isinstance(to, list):
                raise HTTPException(400, "to はタグの配列か null にしてください")
            out = []
            for x in to:
                t = normalize_tag(str(x))
                if t and t != tag and t not in out:
                    out.append(t)
            old = fixes.get(tag) or {}
            fix = {"to": out, "count": int(old.get("count") or 0) + 1 if old.get("to") == out else 1,
                   "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            fixes[tag] = fix
        write_json(DATA_DIR / "tag_fixes.json", {"fixes": fixes})
    return {"tag": tag, "fix": fix}


@router.post("/api/tags/check")
def api_tags_check(body: dict = Body(...)):
    """プロンプトのタグを辞書と照らす {prompt, suggest?, limit?} → {normalized, unknown[{tag, suggestions}], replaced, blocked}
    LLM の正規化 (normalize_tag_text) と同じ判定。(tag:1.2) の重みは外して見る。LoRA・ワイルドカード等は対象外"""
    text = str(body.get("prompt") or "")
    text = re.sub(r"\bBREAK\b|\n", ",", text)
    text = re.sub(r"(?<!\\)\(([^()]+?):-?[\d.]+\)", r"\1", text)
    warnings = []
    normalized = normalize_tag_text(text, "prompt", warnings)
    limit = max(1, min(int(body.get("limit") or 5), 20))
    unknown = []
    for w in warnings:
        if w["level"] == "unknown":
            unknown.append({"tag": w["tag"],
                            "suggestions": suggest_tags(w["tag"], limit) if body.get("suggest", True) else []})
    return {"normalized": normalized, "unknown": unknown,
            "replaced": [w["text"] for w in warnings if w["level"] == "info"],
            "blocked": [w["tag"] for w in warnings if w["level"] == "blocked"]}
