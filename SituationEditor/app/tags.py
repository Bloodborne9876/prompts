# -*- coding: utf-8 -*-
"""タグ辞書 (TAGS)・タグの正規化・辞書に無いタグの候補・覚えたタグの直し方 (tag_fixes)"""
import csv
import re
import threading
from pathlib import Path

from app.config import DATA_DIR, TAGS_DIR, load_settings, read_data


# ---------------------------------------------------------------- タグ辞書
TAGS = []  # [(name, count, aliases(list), jp(str))] count降順
TAG_CATEGORY = {}  # name → Danbooru のカテゴリ (0 一般 / 1 絵師 / 3 作品 / 4 キャラ / 5 メタ)。候補探し用


def load_tags():
    # 辞書フォルダは settings.json の tagsDir で変更可能 (既定: forge-neo の tagcomplete)
    tags_dir = TAGS_DIR
    try:
        tags_dir = Path(load_settings().get("tagsDir", str(TAGS_DIR)))
    except Exception:
        pass
    jp_map = {}
    jp_file = tags_dir / "danbooru_translations_jp.csv"
    if jp_file.exists():
        with open(jp_file, encoding="utf-8", errors="replace", newline="") as f:
            for row in csv.reader(f):
                if len(row) >= 2:
                    jp_map[row[0]] = row[1]
    entries = []
    tag_file = tags_dir / "danbooru.csv"
    if tag_file.exists():
        with open(tag_file, encoding="utf-8", errors="replace", newline="") as f:
            for row in csv.reader(f):
                if len(row) >= 3 and row[2].isdigit():
                    aliases = [a for a in row[3].split(",") if a] if len(row) >= 4 and row[3] else []
                    if row[1].isdigit():
                        TAG_CATEGORY[row[0]] = int(row[1])
                    entries.append((row[0], int(row[2]), aliases, jp_map.get(row[0], "")))
    entries.sort(key=lambda e: -e[1])
    # 自前の追加辞書 (LLM作成タブの「📖 辞書に追加」で書く)。tagcomplete 側の CSV は更新で上書きされるので触らない
    known = {e[0] for e in entries}
    for name in read_user_tags():
        if name not in known:
            known.add(name)
            entries.append((name, 0, [], ""))
    return entries


USER_TAGS_FILE = DATA_DIR / "user_tags.csv"  # danbooru.csv と同じ列 (name,category,count,aliases)。count は 0
_USER_TAGS_LOCK = threading.Lock()


def read_user_tags() -> list:
    if not USER_TAGS_FILE.exists():
        return []
    with open(USER_TAGS_FILE, encoding="utf-8", errors="replace", newline="") as f:
        return [row[0].strip() for row in csv.reader(f) if row and row[0].strip()]

# 正規化時に除外するタグ (語単位で判定)。LLM 出力専用で、ネガティブプロンプトとは無関係
LLM_BLOCKED_WORDS = {
}


# ----- タグの正規化
def split_prompt_tags(text: str) -> list:
    """カンマ区切りで分割 ({a|b} や (tag:1.2) の内側のカンマでは切らない)"""
    out, buf, depth = [], [], 0
    for ch in str(text or ""):
        if ch in "{(<[":
            depth += 1
        elif ch in "})>]":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf))
    return [t.strip() for t in out if t.strip()]


def normalize_tag(tag: str) -> str:
    t = re.sub(r"\s+", " ", tag.strip())
    if not t or t[0] in "<{_" or "$$" in t:
        return t   # LoRA / ワイルドカード / 動的プロンプトはそのまま
    if re.search(r"[a-zA-Z]", t):
        t = t.replace("_", " ").lower()   # ^_^ のような顔文字は触らない
    # "name (series)" のような括弧は SD では強調記法になるのでエスケープ
    m = re.fullmatch(r"([^()\\]+?) \(([^():\\]+)\)", t)
    if m:
        t = f"{m.group(1)} \\({m.group(2)}\\)"
    return t


def tag_dict_key(tag: str) -> str:
    return tag.replace("\\(", "(").replace("\\)", ")").replace(" ", "_").lower()


_TAG_INDEX = {"names": None, "aliases": None, "loose": None}


def tag_loose_key(key: str) -> str:
    """表記ゆれを無視した比較用キー (ハイフン・空白・_ を同じに扱う。例: half closed eyes = half-closed eyes)"""
    return re.sub(r"[-_\s]+", "_", key).strip("_")


def tag_index():
    if _TAG_INDEX["names"] is None or len(_TAG_INDEX["names"]) != len(TAGS):
        _TAG_INDEX["names"] = {name for name, _c, _a, _j in TAGS}
        _TAG_INDEX["aliases"] = {a: name for name, _c, aliases, _j in TAGS for a in aliases}
        # 正式名を先に、件数の多い順 (TAGS の並び) で入れるので、ゆれが重なったら件数の多い正式名が勝つ
        loose = {}
        for name, _c, _a, _j in TAGS:
            loose.setdefault(tag_loose_key(name), name)
        for name, _c, aliases, _j in TAGS:
            for a in aliases:
                loose.setdefault(tag_loose_key(a), name)
        _TAG_INDEX["loose"] = loose
    return _TAG_INDEX


# --- 辞書に無いタグを人が直した記録 (data/tag_fixes.json)
# {"fixes": {元のタグ: {"to": [差し替えたタグ…] (空 = 消した), "count": 回数, "at": 最終日時}}}
# LLM作成タブの ⚠ で候補を選ぶ・打ち直す・消すと GUI が POST /api/tags/fixes で記録する。
# 以後の正規化 (normalize_tag_text) で自動で同じように直し、LLM の system にも一覧を渡す (llm_tag_fix_rules)
_TAG_FIXES_LOCK = threading.Lock()
LLM_TAG_FIX_RULES_MAX = 120   # LLM に渡す件数の上限 (回数の多い順 → 新しい順)


def read_tag_fixes() -> dict:
    try:
        fixes = read_data("tag_fixes").get("fixes") or {}
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in fixes.items() if isinstance(v, dict) and isinstance(v.get("to"), list)}


def llm_tag_fix_rules() -> str:
    """覚えた直し方を LLM の system に付ける一文 (無ければ空)"""
    fixes = read_tag_fixes()
    if not fixes:
        return ""
    items = sorted(fixes.items(), key=lambda kv: kv[1].get("at") or "", reverse=True)   # 新しい順に並べてから
    items = sorted(items, key=lambda kv: -(kv[1].get("count") or 0))[:LLM_TAG_FIX_RULES_MAX]   # 回数の多い順 (安定ソート)
    lines = [f"- {src} -> {', '.join(v['to'])}" if v["to"] else f"- {src} -> (do not use)" for src, v in items]
    return ("Tag corrections (these tags are not in the tag dictionary; write the right-hand tags instead):\n"
            + "\n".join(lines) + "\n")


# --- 辞書に無いタグの候補探し (/api/tags/suggest)
# LLM が作ったタグっぽい英語 (例: holding umbrella over head) に対し、
# 綴りの近い辞書タグ (twin tail → twintails) と、単語の重なりが多く余計な単語が少ない辞書タグ (holding umbrella) を返す。
# 単語は正式名だけでなく別名でも見る (flushed face → blush の別名 flushed)。
# 絵師 (カテゴリ 1)・メタ (5) は候補にしない。同点なら一般タグ (0) を先、次に使用数の多い順
_SUGGEST_STOP = {"a", "an", "the", "of", "on", "in", "with", "at", "to", "and", "or", "her", "his", "its",
                 "their", "own", "from", "for", "by", "is", "while", "into", "over", "under"}
_SUGGEST_SKIP_CAT = {1, 5}
_TAG_WORDS = {"n": -1}


def _suggest_word(w: str) -> str:
    # 複数形の s だけそろえる (flowers ↔ flower)。両側に同じ処理をするので glasses → glasse でも一致する
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def _suggest_words(key: str) -> set:
    return {_suggest_word(w) for w in re.split(r"[_\s\-()]+", key.lower()) if w}


def _tag_words_index():
    """正式名・別名ごとの単語集合 (variants) と 単語 → variant の索引を作る (辞書が変わったら作り直す)"""
    if _TAG_WORDS["n"] != len(TAGS):
        variants, index, by_head = [], {}, {}
        for i, (name, _c, aliases, _j) in enumerate(TAGS):
            if TAG_CATEGORY.get(name, 0) in _SUGGEST_SKIP_CAT:
                continue
            by_head.setdefault(name[:1], []).append(name)
            for v in [name] + aliases:
                vid = len(variants)
                ws = _suggest_words(v)
                variants.append((i, ws))
                for w in ws - _SUGGEST_STOP:
                    index.setdefault(w, []).append(vid)
        _TAG_WORDS.update(n=len(TAGS), variants=variants, index=index, by_head=by_head,
                          pos={name: i for i, (name, _c, _a, _j) in enumerate(TAGS)})
    return _TAG_WORDS


def suggest_tags(tag: str, limit: int = 6) -> list:
    if not TAGS:
        return []
    import difflib
    tw = _tag_words_index()
    key = tag_dict_key(tag)
    qset = _suggest_words(key)
    content = qset - _SUGGEST_STOP or qset
    # 単語の重なり。辞書に無い単語は、その頭に当たる辞書の単語で半分だけ数える (daytime → day)
    weight = {}
    for w in content:
        if w in tw["index"]:
            weight[w] = 1.0
        elif len(w) >= 4:
            for x in tw["index"]:
                if len(x) >= 3 and w.startswith(x):
                    weight[x] = max(weight.get(x, 0), 0.5)
    hit = {}
    for w, wt in weight.items():
        for vid in tw["index"][w]:
            hit[vid] = hit.get(vid, 0) + wt
    # variant ごとに 重なり - 余計な単語数、タグはその最大
    score = {}
    for vid, ov in hit.items():
        i, ws = tw["variants"][vid]
        sc = ov - len(ws - qset - _SUGGEST_STOP - set(weight))
        if sc > score.get(i, -99):
            score[i] = sc
    ranked = sorted(score, key=lambda i: (-score[i], TAG_CATEGORY.get(TAGS[i][0], 0) != 0, -TAGS[i][1]))
    # 綴りの近いもの (打ち間違い・空白やハイフンの違い) を先に
    close = [tw["pos"][n] for n in difflib.get_close_matches(key, tw["by_head"].get(key[:1], []), n=3, cutoff=0.85)]
    out, seen = [], {key}
    for i in close + ranked:
        if len(out) >= limit:
            break
        name, c, _a, j = TAGS[i]
        if name in seen:
            continue
        seen.add(name)
        out.append({"tag": normalize_tag(name), "count": c, "jp": j})
    return out


def is_blocked_tag(tag: str) -> bool:
    t = re.sub(r"[\\(){}\[\]:0-9.]", " ", tag.lower())
    return any(w in LLM_BLOCKED_WORDS for w in re.split(r"[\s_\-]+", t) if w)


def normalize_tag_text(text, field: str, warnings: list) -> str:
    """タグ列を正規化し、除外タグを落とし、辞書に無いタグを警告に積む"""
    idx = tag_index()
    fixes = read_tag_fixes()
    out, seen, fixed = [], set(), set()
    queue = list(split_prompt_tags(text))
    while queue:
        t = normalize_tag(queue.pop(0))
        if not t or t in seen:
            continue
        if is_blocked_tag(t):
            warnings.append({"level": "blocked", "field": field, "tag": t,
                             "text": f"{field}: 除外したタグ「{t}」"})
            continue
        plain = t[0] not in "<{_(" and "$$" not in t and ":" not in t
        if plain and idx["names"]:
            key = tag_dict_key(t)
            fix = fixes.get(t) if key not in idx["names"] and t not in fixed else None
            if fix is not None:
                # 前に人が直したのと同じように直す (差し替え先も同じ正規化を通す)
                fixed.add(t)
                to = fix["to"]
                warnings.append({"level": "info", "field": field, "tag": t,
                                 "text": f"{field}: 「{t}」を前に直したとおり"
                                         + (f"「{', '.join(to)}」にしました" if to else "消しました")})
                queue[0:0] = to
                continue
            if key in idx["aliases"] and key not in idx["names"]:
                # 別名は辞書の正式名に置き換える (例: braided hair → braid)
                canon = normalize_tag(idx["aliases"][key])
                warnings.append({"level": "info", "field": field, "tag": canon,
                                 "text": f"{field}: 「{t}」を正式名「{canon}」に置き換えました"})
                t = canon
            elif key not in idx["names"] and (idx["loose"] or {}).get(tag_loose_key(key)):
                # ハイフン・空白の違いだけ (例: half closed eyes → half-closed eyes)
                canon = normalize_tag(idx["loose"][tag_loose_key(key)])
                warnings.append({"level": "info", "field": field, "tag": canon,
                                 "text": f"{field}: 「{t}」を辞書の表記「{canon}」に直しました"})
                t = canon
            elif key not in idx["names"]:
                warnings.append({"level": "unknown", "field": field, "tag": t,
                                 "text": f"{field}: タグ辞書に無い「{t}」"})
        if t in seen:
            continue
        seen.add(t)
        out.append(t)
    return ", ".join(out)
