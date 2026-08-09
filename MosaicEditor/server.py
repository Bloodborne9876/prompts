# -*- coding: utf-8 -*-
"""
モザイクエディター ローカルサーバー
  - editor.html の配信・設定のファイルIO
  - フォルダ閲覧 / サムネイル生成 (キャッシュ付き)
  - プロンプトのタグインデックス (トリアージ / タグ検索の共通土台)
  - 修正処理エンジン (モザイク / 白ベタ / 黒ベタ を Pillow で合成)

起動: python server.py  (または start_editor.bat)
"""
import hashlib
import io
import json
import re
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from PIL import Image, ImageDraw, ImageFilter
from PIL.PngImagePlugin import PngInfo

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
SETTINGS_FILE = DATA_DIR / "settings.json"
THUMB_DIR = ROOT / ".thumbcache"

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
EFFECT_ORDER = ("mosaic", "white", "black")

app = FastAPI(title="MosaicEditor")


@app.middleware("http")
async def no_cache(request, call_next):
    # 原画・レンダ結果は保存のたびに中身が変わるためキャッシュさせない
    resp = await call_next(request)
    if request.url.path in ("/", "/api/image", "/api/render"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------------------------------------------------------------- 設定
def load_settings() -> dict:
    return json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))


def write_json(path: Path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


@app.get("/api/settings")
def get_settings():
    # 毎回ディスクから読む = GUI の「再読込」はこれを叩くだけで済む
    return load_settings()


@app.put("/api/settings")
def put_settings(body: dict = Body(...)):
    write_json(SETTINGS_FILE, body)
    return {"ok": True}


# ---------------------------------------------------------------- パス解決
def root_dir(idx: int) -> Path:
    roots = load_settings().get("roots", [])
    if not 0 <= idx < len(roots):
        raise HTTPException(400, f"root インデックス {idx} が不正です")
    base = Path(roots[idx]["path"])
    if not base.exists():
        raise HTTPException(404, f"root フォルダが存在しません: {base}")
    return base.resolve()


def safe_path(root: int, rel: str) -> Path:
    """root 配下に閉じ込めた絶対パスを返す。
    文字列の startswith 比較は /a/bc が /a/b に誤マッチするので is_relative_to を使う"""
    base = root_dir(root)
    p = (base / (rel or "")).resolve()
    if p != base and not p.is_relative_to(base):
        raise HTTPException(403, f"root の外にはアクセスできません: {rel}")
    return p


# ---------------------------------------------------------------- 出力先の決定
def output_path(src: Path, out_cfg: dict) -> Path:
    """原画は絶対に上書きしないので、必ず suffix 付きの別名を返す"""
    suffix = out_cfg.get("suffix", "_mosaic")
    parent = src.parent
    if out_cfg.get("mode") == "subDir":
        parent = parent / (out_cfg.get("subDir") or "_mosaic")
    return parent / f"{src.stem}{suffix}.png"


def unique_output_path(src: Path, out_cfg: dict) -> Path:
    p = output_path(src, out_cfg)
    if out_cfg.get("overwrite"):
        return p
    n = 2
    while p.exists():
        p = p.parent / f"{src.stem}{out_cfg.get('suffix', '_mosaic')}_{n}.png"
        n += 1
    return p


def is_output_name(name: str, out_cfg: dict) -> bool:
    """`foo_mosaic.png` / `foo_mosaic_2.png` を一覧から除くための判定"""
    suffix = re.escape(out_cfg.get("suffix", "_mosaic"))
    return bool(re.search(rf"{suffix}(_\d+)?$", Path(name).stem))


# ---------------------------------------------------------------- 走査
def walk_images(cur: Path, out_cfg: dict, recursive: bool):
    """原画だけを列挙する。出力先サブフォルダと隠しフォルダは辿らない"""
    skip = (out_cfg.get("subDir") or "_mosaic") if out_cfg.get("mode") == "subDir" else None
    stack = [cur]
    while stack:
        d = stack.pop()
        try:
            entries = sorted(d.iterdir(), key=lambda x: x.name.lower())
        except OSError:
            continue
        for p in entries:
            if p.is_dir():
                if recursive and p.name != skip and not p.name.startswith("."):
                    stack.append(p)
            elif p.suffix.lower() in IMAGE_EXT and not is_output_name(p.name, out_cfg):
                yield p


def file_entry(p: Path, base: Path, out_cfg: dict) -> dict:
    st = p.stat()
    return {
        "name": p.name,
        "path": p.relative_to(base).as_posix(),
        "dir": p.parent.relative_to(base).as_posix() if p.parent != base else "",
        "mtime": int(st.st_mtime),
        "size": st.st_size,
        "hasOutput": output_path(p, out_cfg).exists(),
    }


# ---------------------------------------------------------------- 修正処理エンジン
def compute_block(size, effects: dict) -> int:
    """モザイクの1マスの目安px。auto は「長辺 / ratio、ただし minPx 以上」"""
    m = effects.get("mosaic", {})
    if m.get("mode") == "manual":
        return max(1, int(m.get("manualPx", 8)))
    ratio = max(1, int(m.get("ratio", 100)))
    return max(int(m.get("minPx", 4)), max(size) // ratio)


def build_mask(size, regions) -> Image.Image:
    mask = Image.new("L", size, 0)
    d = ImageDraw.Draw(mask)
    for r in regions:
        shape = r.get("shape")
        if shape == "stroke":
            # 筆ペン: 半径 rad の丸ペンで通った軌跡。
            # Pillow の line は丸キャップを持たないので、頂点に円を重ねて端と角を丸める
            # (canvas の lineCap/lineJoin='round' と同じ見た目になる)
            rad = max(1, int(round(r.get("r", 8))))
            pts = [(int(round(p[0])), int(round(p[1]))) for p in (r.get("pts") or [])]
            if not pts:
                continue
            if len(pts) >= 2:
                d.line(pts, fill=255, width=rad * 2, joint="curve")
            for px, py in pts:
                d.ellipse([px - rad, py - rad, px + rad, py + rad], fill=255)
            continue
        x0, y0 = int(round(r["x"])), int(round(r["y"]))
        x1, y1 = x0 + int(round(r["w"])) - 1, y0 + int(round(r["h"])) - 1
        if x1 < x0 or y1 < y0:
            continue
        if shape == "ellipse":
            d.ellipse([x0, y0, x1, y1], fill=255)
        else:
            d.rectangle([x0, y0, x1, y1], fill=255)
    return mask


def render_image(src_path: Path, regions, effects: dict):
    """領域ごとに crop/paste せず、画像全体で層を作ってマスク合成する。
    領域単位で処理するとモザイクのタイル格子が領域座標に依存してズレるため。"""
    src = Image.open(src_path)
    src = src.convert("RGB")
    w, h = src.size
    blk = compute_block(src.size, effects)
    feather = float(effects.get("feather", 0) or 0)
    blur_cfg = effects.get("blur", {})
    radius = float(blur_cfg.get("radius", 0) or 0) if blur_cfg.get("enabled", True) else 0.0

    groups = {}
    for r in regions:
        groups.setdefault(r.get("effect") or "mosaic", []).append(r)

    out = src
    for kind in EFFECT_ORDER:
        rs = groups.get(kind)
        if not rs:
            continue
        if kind == "mosaic":
            layer = src.filter(ImageFilter.GaussianBlur(radius)) if radius > 0 else src
            # 縮小 → NEAREST 拡大。実タイル幅は w/(w//blk) となり必ず blk 以上になる (安全側)
            layer = layer.resize((max(1, w // blk), max(1, h // blk)), Image.Resampling.BOX)
            layer = layer.resize((w, h), Image.Resampling.NEAREST)
        else:
            layer = Image.new("RGB", src.size, effects.get(kind, {}).get("color") or
                              ("#ffffff" if kind == "white" else "#000000"))
        mask = build_mask(src.size, rs)
        if feather > 0:
            mask = mask.filter(ImageFilter.GaussianBlur(feather))
        out = Image.composite(layer, out, mask)
    return out, blk


def to_png_bytes(img: Image.Image, meta: PngInfo | None = None) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", pnginfo=meta)
    return buf.getvalue()


# ---------------------------------------------------------------- フォルダ閲覧
@app.get("/api/roots")
def api_roots():
    out = []
    for i, r in enumerate(load_settings().get("roots", [])):
        p = Path(r["path"])
        out.append({"index": i, "label": r.get("label") or p.name,
                    "path": str(p), "exists": p.exists()})
    return out


@app.get("/api/tree")
def api_tree(root: int = 0, path: str = "", recursive: int = 0):
    """recursive=1 でサブフォルダも畳み込んで返す (一覧タブ用)。dirs は直下のぶんだけ"""
    st = load_settings()
    out_cfg = st.get("output", {})
    base = root_dir(root)
    cur = safe_path(root, path)
    if not cur.is_dir():
        raise HTTPException(404, "フォルダが見つかりません")

    sub_dir_name = (out_cfg.get("subDir") or "_mosaic") if out_cfg.get("mode") == "subDir" else None
    dirs = [p.name for p in sorted(cur.iterdir(), key=lambda x: x.name.lower())
            if p.is_dir() and p.name != sub_dir_name and not p.name.startswith(".")]
    files = [file_entry(p, base, out_cfg) for p in walk_images(cur, out_cfg, bool(recursive))]
    files.sort(key=lambda f: f["path"].lower())
    return {"root": root, "path": Path(path).as_posix() if path else "",
            "dirs": dirs, "files": files}


@app.get("/api/thumb")
def api_thumb(root: int = 0, path: str = "", size: int = 180):
    src = safe_path(root, path)
    if not src.is_file():
        raise HTTPException(404, "ファイルが見つかりません")
    size = max(48, min(size, 512))
    key = hashlib.sha1(f"{src}|{src.stat().st_mtime_ns}|{size}".encode()).hexdigest()
    THUMB_DIR.mkdir(exist_ok=True)
    cache = THUMB_DIR / f"{key}.jpg"
    if not cache.exists():
        img = Image.open(src)
        img.draft("RGB", (size * 2, size * 2))   # JPEG は縮小読みでさらに速くなる
        img = img.convert("RGB")
        img.thumbnail((size, size), Image.Resampling.LANCZOS)
        img.save(cache, format="JPEG", quality=82)
    return FileResponse(cache, media_type="image/jpeg",
                        headers={"Cache-Control": "max-age=86400"})


@app.get("/api/image")
def api_image(root: int = 0, path: str = ""):
    src = safe_path(root, path)
    if not src.is_file():
        raise HTTPException(404, "ファイルが見つかりません")
    return FileResponse(src)


# ---------------------------------------------------------------- タグインデックス
# SituationEditor が PNG に埋めた生成プロンプト (parameters チャンク) を読み、タグ配列にして持つ。
# トリアージ (⚠ の判定) とタグ検索はどちらもこのインデックス1本の上に乗る。
# 実体は .thumbcache/index.json で、プロセスを落としても残る。更新は mtime 差分のみ。
INDEX_FILE = THUMB_DIR / "index.json"
_INDEX: dict[str, dict] = {}          # 絶対パス -> {"m": mtime_ns, "t": [tags], "p": プロンプト有無}
_INDEX_LOADED = False
_INDEX_LOCK = threading.Lock()

_WEIGHT_RE = re.compile(r":\s*-?\d+(?:\.\d+)?\s*$")


def read_prompt(path: Path) -> str | None:
    """PNG の parameters チャンクから **ポジティブプロンプトだけ** を返す。
    ネガティブ側を含めると `nipples` 等の除外指定で誤ヒットする"""
    try:
        with Image.open(path) as im:
            raw = im.info.get("parameters")
    except Exception:
        return None
    if not raw:
        return None
    return re.split(r"\n\s*Negative prompt\s*:", raw, maxsplit=1)[0]


def normalize_tag(raw: str) -> str:
    """`(spread pussy:1.2)` `spread_pussy` `[a|b]` の表記ゆれを吸収して素のタグ名にする"""
    t = raw.strip()
    if not t or t.startswith("<"):        # <lora:foo:0.8> はタグではない
        return ""
    t = re.sub(r"[()\[\]{}\\|]", " ", t.replace("_", " "))
    t = _WEIGHT_RE.sub("", t.strip())
    return re.sub(r"\s+", " ", t).strip().lower()


def extract_tags(prompt: str) -> list[str]:
    """プロンプト文字列 -> 正規化済みタグ配列 (重複は落とし、出現順は保つ)"""
    out, seen = [], set()
    for part in re.split(r"[,\n]+|\bBREAK\b", prompt):
        t = normalize_tag(part)
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def has_tag(norm_text: str, term: str) -> bool:
    """完全一致 (`sex` は `sexy` に当たらない)。語の区切りは空白ゆれを許す"""
    term = normalize_tag(term)
    if not term:
        return False
    pat = r"\s+".join(re.escape(w) for w in term.split())
    return bool(re.search(rf"(?<![a-z0-9]){pat}(?![a-z0-9])", norm_text))


def match_tags(prompt: str, tags) -> list[str]:
    """プロンプト中に含まれるタグを返す (トリアージ判定用)"""
    norm = re.sub(r"\s+", " ", prompt.replace("_", " ").lower())
    return [str(t).strip().lower() for t in tags
            if str(t).strip() and has_tag(norm, str(t))]


def _load_index():
    global _INDEX_LOADED
    if _INDEX_LOADED:
        return
    _INDEX_LOADED = True
    try:
        _INDEX.update(json.loads(INDEX_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass                              # 壊れていても作り直せるだけなので黙って捨てる


def _save_index():
    THUMB_DIR.mkdir(exist_ok=True)
    INDEX_FILE.write_text(json.dumps(_INDEX, ensure_ascii=False), encoding="utf-8")


def ensure_index(root: int, rebuild: bool = False) -> dict:
    """root 配下を再帰走査してインデックスを最新化する。
    差分が無ければ stat() だけで済むので、フォルダ移動のたびに呼んでも問題ない"""
    t0 = time.time()
    base = root_dir(root)
    out_cfg = load_settings().get("output", {})
    with _INDEX_LOCK:
        _load_index()
        if rebuild:
            for k in [k for k in _INDEX if Path(k).is_relative_to(base)]:
                del _INDEX[k]
        seen, added = set(), 0
        for p in walk_images(base, out_cfg, True):
            key = str(p)
            seen.add(key)
            try:
                m = p.stat().st_mtime_ns
            except OSError:
                continue
            e = _INDEX.get(key)
            if e and e.get("m") == m:
                continue
            prompt = read_prompt(p)
            _INDEX[key] = {"m": m, "p": prompt is not None,
                           "t": extract_tags(prompt) if prompt else []}
            added += 1
        # 消えたファイルの残骸を落とす (この root の配下だけ触る)
        stale = [k for k in _INDEX if k not in seen and Path(k).is_relative_to(base)]
        for k in stale:
            del _INDEX[k]
        if added or stale:
            _save_index()
    return {"count": len(seen), "updated": added, "removed": len(stale),
            "ms": int((time.time() - t0) * 1000)}


def index_entry(p: Path) -> dict:
    return _INDEX.get(str(p)) or {"p": False, "t": []}


def triage_state(entry: dict, tags) -> dict:
    """-> {"state": "hit" | "clean" | "none", "tags": [...]}
    none = プロンプトが埋まっていない画像 (外部由来など)。判定できないので無印にする"""
    if not entry.get("p"):
        return {"state": "none", "tags": []}
    hits = match_tags(", ".join(entry.get("t") or []), tags)
    return {"state": "hit" if hits else "clean", "tags": hits}


@app.get("/api/index")
def api_index(root: int = 0, rebuild: int = 0):
    """インデックスの作成・更新。tags は出現数つきの一覧 (タグクラウド用)"""
    stat = ensure_index(root, bool(rebuild))
    base = root_dir(root)
    counts: dict[str, int] = {}
    for k, e in _INDEX.items():
        if not Path(k).is_relative_to(base):
            continue
        for t in e.get("t") or []:
            counts[t] = counts.get(t, 0) + 1
    top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return {**stat, "tags": [{"tag": t, "n": n} for t, n in top]}


@app.get("/api/triage")
def api_triage(root: int = 0, path: str = "", recursive: int = 0):
    """フォルダ内の画像をまとめて判定する。
    グリッド描画をブロックしないよう /api/tree とは分け、表示後にクライアントから叩く"""
    st = load_settings()
    cfg = st.get("triage", {})
    if not cfg.get("enabled", True):
        return {"enabled": False, "files": {}}
    tags = cfg.get("tags") or []
    base = root_dir(root)
    cur = safe_path(root, path)
    if not cur.is_dir():
        raise HTTPException(404, "フォルダが見つかりません")
    ensure_index(root)
    out_cfg = st.get("output", {})
    files = {}
    for p in walk_images(cur, out_cfg, bool(recursive)):
        try:
            files[p.relative_to(base).as_posix()] = triage_state(index_entry(p), tags)
        except OSError:
            continue
    return {"enabled": True, "files": files}


def parse_query(q: str) -> tuple[list[str], list[str]]:
    """`a, b -c` -> (含む=[a,b], 除く=[c])。`-` `!` のどちらでも除外にできる"""
    inc, exc = [], []
    for part in re.split(r"[,\n]+", q or ""):
        part = part.strip()
        if not part:
            continue
        (exc if part[0] in "-!" else inc).append(part.lstrip("-!").strip())
    return [t for t in inc if t], [t for t in exc if t]


@app.get("/api/search")
def api_search(root: int = 0, q: str = "", path: str = "", limit: int = 2000):
    """タグ検索。含むタグは AND、`-tag` は除外。インデックス済みなので走査は stat() だけ"""
    inc, exc = parse_query(q)
    st = load_settings()
    out_cfg = st.get("output", {})
    tri_tags = (st.get("triage", {}) or {}).get("tags") or []
    base = root_dir(root)
    cur = safe_path(root, path)
    if not cur.is_dir():
        raise HTTPException(404, "フォルダが見つかりません")
    ensure_index(root)
    files, total = [], 0
    for p in walk_images(cur, out_cfg, True):
        e = index_entry(p)
        text = ", ".join(e.get("t") or [])
        if inc and not all(has_tag(text, t) for t in inc):
            continue
        if exc and any(has_tag(text, t) for t in exc):
            continue
        total += 1
        if len(files) < limit:
            try:
                files.append({**file_entry(p, base, out_cfg),
                              "tags": e.get("t") or [],
                              "triage": triage_state(e, tri_tags)})
            except OSError:
                continue
    files.sort(key=lambda f: f["path"].lower())
    return {"include": inc, "exclude": exc, "total": total, "files": files}


# ---------------------------------------------------------------- レンダ / 保存
@app.post("/api/render")
def api_render(body: dict = Body(...)):
    """サーバー側 Pillow での実出力を返す (canvas プレビューとの差の確認用)"""
    src = safe_path(int(body.get("root", 0)), body.get("path", ""))
    if not src.is_file():
        raise HTTPException(404, "ファイルが見つかりません")
    img, blk = render_image(src, body.get("regions") or [], body.get("effects") or {})
    return Response(content=to_png_bytes(img), media_type="image/png",
                    headers={"X-Block-Size": str(blk)})


@app.post("/api/save")
def api_save(body: dict = Body(...)):
    st = load_settings()
    out_cfg = {**st.get("output", {}), **(body.get("output") or {})}
    root = int(body.get("root", 0))
    src = safe_path(root, body.get("path", ""))
    if not src.is_file():
        raise HTTPException(404, "ファイルが見つかりません")
    regions = body.get("regions") or []
    if not regions:
        raise HTTPException(400, "範囲が1つもありません")
    effects = body.get("effects") or st.get("effects", {})

    img, blk = render_image(src, regions, effects)

    meta = PngInfo()
    # 範囲データを埋めておくと、後日この _mosaic.png を開くだけで再編集できる
    meta.add_text("mosaic", json.dumps(
        {"source": src.name, "block": blk, "regions": regions, "effects": effects},
        ensure_ascii=False))
    if out_cfg.get("keepPngInfo"):
        params = Image.open(src).info.get("parameters")
        if params:
            meta.add_text("parameters", params)

    dst = unique_output_path(src, out_cfg)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst, format="PNG", pnginfo=meta)
    return {"ok": True, "saved": dst.name, "block": blk,
            "path": dst.relative_to(root_dir(root)).as_posix()}


@app.post("/api/open-folder")
def api_open_folder(body: dict = Body(...)):
    """保存済みファイルをエクスプローラーで選択状態にして開く（ローカル実行前提）"""
    root = int(body.get("root", 0))
    p = safe_path(root, body.get("path", ""))
    if not p.is_file():
        raise HTTPException(404, "ファイルが見つかりません")
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(p)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p.parent)])
    return {"ok": True}


@app.get("/api/regions")
def api_regions(root: int = 0, path: str = ""):
    """既存の _mosaic.png に埋めた範囲データを取り出す (無ければ空)"""
    st = load_settings()
    src = safe_path(root, path)
    target = src if is_output_name(src.name, st.get("output", {})) \
        else output_path(src, st.get("output", {}))
    if not target.exists():
        return {"found": False, "regions": []}
    raw = Image.open(target).info.get("mosaic")
    if not raw:
        return {"found": False, "regions": []}
    try:
        data = json.loads(raw)
    except Exception:
        return {"found": False, "regions": []}
    return {"found": True, "from": target.name,
            "regions": data.get("regions") or [], "effects": data.get("effects") or {}}


# ---------------------------------------------------------------- 静的配信
@app.get("/")
def index():
    return FileResponse(ROOT / "editor.html")


# ---------------------------------------------------------------- 起動
def find_free_port(start: int, max_try: int = 20) -> int:
    import socket
    for p in range(start, start + max_try):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise RuntimeError(f"ポート {start}〜{start + max_try - 1} がすべて使用中です")


def main():
    import os
    import sys
    try:
        base_port = int(load_settings().get("port", 8110))
    except Exception:
        base_port = 8110
    # 2つ目のインスタンスを別ポートで立てたいとき用 (--port / PORT 環境変数)
    if "--port" in sys.argv:
        base_port = int(sys.argv[sys.argv.index("--port") + 1])
    elif os.environ.get("PORT"):
        base_port = int(os.environ["PORT"])
    port = find_free_port(base_port)
    if port != base_port:
        print(f"  ポート {base_port} は使用中のため {port} で起動します")
    print(f"MosaicEditor  http://127.0.0.1:{port}/")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{port}/")).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
