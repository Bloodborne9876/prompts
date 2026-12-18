# -*- coding: utf-8 -*-
"""
シチュエーションエディター ローカルサーバー
  - 画面 (index.html + static/) の配信・データ/レシピのファイルIO
  - タグ補完API (a1111-sd-webui-tagcomplete の辞書を流用、日本語検索対応)
  - 生成エンジン (scripts/Invoke-Generate.ps1 と同一ロジック・出力互換)

起動: python server.py  (または start_editor.bat)
"""
import base64
import csv
import hashlib
import io
import json
import os
import random
import re
import sys
import threading
import time
import webbrowser
from contextlib import contextmanager, nullcontext
from pathlib import Path

import requests
import uvicorn
from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from PIL import Image
from PIL.PngImagePlugin import PngInfo

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
RECIPES_DIR = ROOT / "recipes"
OUTPUT_DIR = ROOT / "output"
TAGS_DIR = Path(r"C:\sd-webui-forge-neo\extensions\a1111-sd-webui-tagcomplete\tags")

DATA_FILES = {"settings", "characters", "situations", "faces", "styles", "llm_requests", "llm_prompts", "llm_history",
              "llm_chats", "tag_fixes"}
# ファイルが無いときに返す空の骨組み (データを消した直後でも GUI が起動できるように)
DATA_DEFAULTS = {
    "characters": {"characters": []},
    "situations": {"situations": [], "tagPrompts": {}, "tagNegatives": {}},
    "faces": {"faces": []},
    "styles": {"styles": []},
    "llm_requests": {"requests": []},
    "llm_prompts": {"systems": [], "instructions": []},   # LLM作成タブ: 登録したシステムプロンプト / 指示 (GUI が書く)
    "llm_history": {"history": []},                       # LLM作成タブ: 送信した指示の履歴 (サーバーが追記)
    "llm_chats": {"chats": []},                           # LLM作成タブ: 💬 チャットの会話 (GUI が書く)
    "tag_fixes": {"fixes": {}},                           # 辞書に無いタグを人が直した記録 (サーバーが書く。下記 tag_fixes)
}
BAD_NAME = re.compile(r'[\\/:*?"<>|]|^\.|^$')

app = FastAPI(title="SituationEditor")


@app.middleware("http")
async def no_cache(request, call_next):
    # テスト生成は同名ファイルに上書きするため、/output と画面 (index.html・/static) はキャッシュさせない
    resp = await call_next(request)
    if (request.url.path.startswith("/output/") or request.url.path == "/"
            or request.url.path.startswith("/static/") or request.url.path == "/api/gallery-file"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------------------------------------------------------------- ユーティリティ
def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def load_settings():
    return read_json(DATA_DIR / "settings.json")


def read_data(name: str):
    """data/{name}.json を読む。無ければ DATA_DEFAULTS の空の骨組みを返す"""
    path = DATA_DIR / f"{name}.json"
    if not path.exists() and name in DATA_DEFAULTS:
        return json.loads(json.dumps(DATA_DEFAULTS[name]))
    return read_json(path)


def check_name(name: str) -> str:
    if BAD_NAME.search(name):
        raise HTTPException(400, f"不正な名前: {name}")
    return name


def seed_hash(date_str: str, seed: int) -> str:
    """date_str+seed から決定論的な短いハッシュ (時刻を含まないので同一seedなら常に同じ値)"""
    return hashlib.sha1(f"{date_str}_{seed}".encode()).hexdigest()[:8]


def make_file_stem(date_str: str, time_str: str, seed: int) -> str:
    return f"{date_str}_{time_str}_{seed}_{seed_hash(date_str, seed)}"


def join_tags(*parts):
    return ", ".join(p.strip() for p in parts if p and p.strip())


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


@app.post("/api/tags/add")
def api_tags_add(body: dict = Body(...)):
    """タグを自前の追加辞書 (data/user_tags.csv) に足し、起動中の辞書 (TAGS) にもすぐ入れる {tags: [...]} → {added, skipped}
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
                TAGS.append((key, 0, [], ""))   # 件数 0 なので末尾で count 降順のまま。索引は件数が変わると作り直される
    return {"added": added, "skipped": skipped}


@app.post("/api/tags/exact")
def api_tags_exact(body: dict = Body(...)):
    """タグ名の完全一致で件数だけをまとめて引く (キャラタブでの人気度バッジ表示用)"""
    names = body.get("names") or []
    tag_count = {name: count for name, count, _aliases, _jp in TAGS}
    return {n: tag_count.get(n, 0) for n in names}


@app.get("/api/tags")
def api_tags(q: str = "", limit: int = 10):
    q = q.strip().lower()
    if not q:
        return []
    is_jp = any(ord(c) > 0x7F for c in q)
    qn = q.replace(" ", "_")
    pref, sub, alias, jp_hits = [], [], [], []
    for name, count, aliases, jp in TAGS:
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


@app.get("/api/loras")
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


@app.get("/api/models")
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


@app.post("/api/tags/suggest")
def api_tags_suggest(body: dict = Body(...)):
    """辞書に無いタグに近い辞書タグを返す {tags: [...], limit} → {タグ: [{tag, count, jp}]} (LLM作成タブの ⚠ 用)"""
    limit = max(1, min(int(body.get("limit") or 6), 20))
    tags = [str(t) for t in (body.get("tags") or []) if str(t).strip()][:50]
    return {t: suggest_tags(t, limit) for t in tags}


# ---------------------------------------------------------------- ファイルIO API
@app.get("/api/data/{name}")
def get_data(name: str):
    if name not in DATA_FILES:
        raise HTTPException(404)
    return read_data(name)


@app.put("/api/data/{name}")
def put_data(name: str, body: dict = Body(...)):
    if name not in DATA_FILES:
        raise HTTPException(404)
    write_json(DATA_DIR / f"{name}.json", body)
    return {"ok": True}


@app.get("/api/recipes")
def list_recipes():
    out = {}
    for p in sorted(RECIPES_DIR.glob("*.json")):
        try:
            out[p.stem] = read_json(p)
        except Exception:
            pass
    return out


@app.put("/api/recipes/{name}")
def put_recipe(name: str, body: dict = Body(...)):
    check_name(name)
    RECIPES_DIR.mkdir(exist_ok=True)   # 最後のレシピを消すと git がフォルダごと消すため
    write_json(RECIPES_DIR / f"{name}.json", body)
    return {"ok": True}


@app.delete("/api/recipes/{name}")
def delete_recipe(name: str):
    check_name(name)
    p = RECIPES_DIR / f"{name}.json"
    if p.exists():
        p.unlink()
    return {"ok": True}


# ---------------------------------------------------------------- 生成エンジン (Invoke-Generate.ps1 移植)
JOB = {
    "running": False, "mode": "", "title": "", "done": 0, "total": 0,
    "current": "", "eta_sec": None, "error": "", "images": [], "stop": False, "toTest": False,
    # queue=待機中の表示用メタ、label=実行中の項目名（レシピ/フリー共通のキュー）
    "queue": [], "label": "", "stopped": False,
    "comfy_job": "",   # comfyui バックエンドで実行中の v2 ジョブID (停止時の cancel 用)
}
JOB_LOCK = threading.Lock()

# レシピ・フリー共通の実行待ちキュー (メモリのみ。サーバー再起動で消える)
# 各要素: {"id", "label", "recipe", "settings", "jobs", "mode", "resume", "to_test"}
GEN_QUEUE = []
GEN_SEQ = 0

# キュー項目ごとの結果 (メモリのみ。MCP の wait_job が「自分が積んだジョブ」の画像を拾うため)
# id → {"id", "label", "mode", "status", "total", "images": [{path, src, url, seed, label}], "error"}
# status: queued → running → done / error / stopped、待機中に取り消されたら cancelled
JOB_RESULTS = {}
JOB_RESULTS_MAX = 200


def job_result_new(entry):
    JOB_RESULTS[entry["id"]] = {"id": entry["id"], "label": entry["label"], "mode": entry["mode"],
                                "status": "queued", "total": len(entry["jobs"]), "images": [], "error": ""}
    while len(JOB_RESULTS) > JOB_RESULTS_MAX:
        JOB_RESULTS.pop(next(iter(JOB_RESULTS)))


def job_result_set(item_id, **kw):
    r = JOB_RESULTS.get(item_id)
    if r:
        r.update(kw)


def job_results_cancel(entries):
    for e in entries:
        job_result_set(e["id"], status="cancelled")

# LLM が終わってから画像生成を再開するまでの猶予 (秒)。シチュの「件数」N は1件ずつ続けて送られてくるので、
# その合間に画像ジョブが割り込むと毎回 LLM と画像モデルの両方が載せ替えになる
LLM_GRACE_SEC = 5.0


class GpuGate:
    """LLM (Strata) と画像生成 (ComfyUI / WebUI) が同じ GPU を同時に使わないようにする。
    同時に走ると VRAM が溢れて共有メモリに逃げ、両方とも桁違いに遅くなる (LLM 90 tok/s → 10 tok/s 台、
    画像もほぼ止まる)。画像生成は1ジョブ (1枚 / 1バッチ) 単位で区切り、LLM を優先する:
    - LLM は実行中の画像ジョブが終わるのを待ってから問い合わせる
    - 画像ジョブは LLM の実行中・開始待ちの間と、終了後 LLM_GRACE_SEC 秒は始めない
    画像スコアの計算 (ImageScorer) も画像ジョブと同じ扱いで begin_image / end_image を使う (数で持つ)"""

    def __init__(self):
        self._cv = threading.Condition()
        self._image_busy = 0     # 実行中の画像ジョブ + 画像スコア計算 (ImageScorer) の数
        self._llm = 0            # 実行中 + 開始待ちの LLM 要求数
        self._llm_until = 0.0    # この時刻までは画像ジョブを始めない
        self._vram_hooks = []    # free_vram() で呼ぶ「VRAM を空けて」の関数 (ImageScorer.offload_gpu)

    def add_vram_hook(self, fn):
        self._vram_hooks.append(fn)

    def free_vram(self):
        """LLM・画像生成が GPU を使い始める直前に呼ぶ。待機中のモデル (CLIP など) を GPU から降ろさせる"""
        for fn in list(self._vram_hooks):
            try:
                fn()
            except Exception as e:
                print(f"[gpu] VRAM を空けられません: {e}")

    def _llm_holds(self) -> bool:
        return self._llm > 0 or time.time() < self._llm_until

    def llm_holds(self) -> bool:
        with self._cv:
            return self._llm_holds()

    def image_busy(self) -> bool:
        with self._cv:
            return self._image_busy > 0

    def begin_image(self, should_abort) -> bool:
        """画像ジョブの直前に呼ぶ。LLM が使っている間は待つ。待機中に should_abort() が真になったら False"""
        with self._cv:
            while self._llm_holds():
                if should_abort():
                    return False
                self._cv.wait(timeout=0.5)
            self._image_busy += 1
            return True

    def end_image(self):
        with self._cv:
            self._image_busy = max(0, self._image_busy - 1)
            self._cv.notify_all()

    @contextmanager
    def llm(self):
        with self._cv:
            self._llm += 1
        try:
            self.free_vram()
            with self._cv:
                while self._image_busy:
                    self._cv.wait()
            yield
        finally:
            with self._cv:
                self._llm -= 1
                self._llm_until = time.time() + LLM_GRACE_SEC
                self._cv.notify_all()


GPU_GATE = GpuGate()

# 直近にAPIへ送った生リクエスト (デバッグ用)。全リクエストは output\<title>\api_log.jsonl にも残す
LAST_REQUEST = {"time": None, "file": "", "payload": None, "infotext": ""}

# sd-webui-forge-spectrum 拡張のスクリプト名キャッシュ (拡張作者が頻繁に改名するため決め打ちにしない)
_SPECTRUM_SCRIPT_NAME = None


def resolve_spectrum_script_name(api_url: str) -> str:
    """scripts一覧から 'calibrated spectrum' を含む名前を探す (拡張の改名に追従するため)"""
    global _SPECTRUM_SCRIPT_NAME
    if _SPECTRUM_SCRIPT_NAME:
        return _SPECTRUM_SCRIPT_NAME
    r = requests.get(api_url.rstrip("/") + "/sdapi/v1/scripts", timeout=10)
    r.raise_for_status()
    names = r.json().get("txt2img", [])
    hit = next((n for n in names if "calibrated spectrum" in n.lower()), None)
    if not hit:
        raise RuntimeError(
            "Calibrated Spectrum スクリプトが見つかりません。sd-webui-forge-spectrum 拡張が有効か確認してください"
        )
    _SPECTRUM_SCRIPT_NAME = hit
    return hit


def resolve_jobs(recipe, settings, characters, situations, faces, mode="full",
                 step_index=None, variation_index=None, count_override=None,
                 tag_prompts=None, tag_negatives=None):
    """レシピ → ジョブ一覧 (PS版と同一の合成・seed・命名)
    mode='variation': step_index の step を variation_index の1行だけで count_override 枚生成
    tag_prompts/tag_negatives: situations.json の tagPrompts/tagNegatives ({タグ名: 共通プロンプト})。
    situ.tags[] に一致するタグがあれば、その共通プロンプトを base の前 (positive) / negativeExtra に合流 (negative) する"""
    tag_prompts = tag_prompts or {}
    tag_negatives = tag_negatives or {}
    char = next((c for c in characters if c["id"] == recipe.get("character")), None)
    if not char:
        raise HTTPException(400, f"キャラ '{recipe.get('character')}' が characters.json に見つかりません")
    face_map = {f["id"]: f.get("tags", "") for f in faces}

    neg_name = recipe.get("negative") or settings.get("defaultNegative", "")
    negative = settings.get("negativePresets", {}).get(neg_name, neg_name)

    situ_map = {s["id"]: s for s in situations}
    seed_val = int(recipe.get("seed", -1) if recipe.get("seed") is not None else -1)
    seed_mode = recipe.get("seedMode") or ("increment" if seed_val >= 0 else "random")

    jobs = []
    for idx, step in enumerate(recipe.get("steps", []), start=1):
        if mode in ("step", "variation") and (step_index is None or idx != step_index + 1):
            continue
        situ = situ_map.get(step.get("situation"))
        if not situ:
            raise HTTPException(400, f"シチュエーション '{step.get('situation')}' が見つかりません (step {idx})")

        outfit_key = step.get("outfit") or situ.get("defaultOutfit", "normal")
        outfit = char.get("outfits", {}).get(outfit_key)
        if outfit is None:
            raise HTTPException(400, f"キャラ '{char['id']}' に服装 '{outfit_key}' がありません (step {idx})")

        # 破れ/はだけ: settings.clothesStateTags のキーを自由に追加できる (例: torn/torn_bra/open/open_bra)
        # { キー: { "label": "ComboBox表示名", "tag": "追加する実タグ" } } 形式 (値が文字列だけの旧形式は tag として扱う)
        # variationClothes[行番号] (行ごと上書き。'none'=タグなしに強制／それ以外はキー名) > step.clothesState (step既定キー) > なし
        # 服装ブロック（キャラbase+服装の直後）に追加。選択肢の中身は settings.json の clothesStateTags で編集可能（設定タブから編集）
        step_clothes_state = step.get("clothesState")
        variation_clothes = step.get("variationClothes") or {}
        clothes_state_tags = settings.get("clothesStateTags") or {}

        def clothes_tag_for_key(key):
            if not key:
                return ""
            raw = clothes_state_tags.get(key)
            if raw is None:
                return ""
            if isinstance(raw, str):
                return raw
            return raw.get("tag", "")

        def resolve_clothes_tag(var_idx):
            override = variation_clothes.get(str(var_idx))
            state = "" if override == "none" else (override or step_clothes_state or "")
            return clothes_tag_for_key(state)

        size_key = step.get("size") or situ.get("defaultSize", "portrait")
        size = settings["sizes"].get(size_key)
        if not size:
            raise HTTPException(400, f"サイズプリセット '{size_key}' がありません (step {idx})")

        # 表情: variationFaces[行番号] (行ごと上書き) > step.face ('inherit'/未指定=シチュエーション既定, 'none'=なし) > situ.defaultFace
        step_face_raw = step.get("face") or "inherit"
        step_face_forced = step_face_raw if step_face_raw != "inherit" else None
        variation_faces = step.get("variationFaces") or {}

        def resolve_face_tags(var_idx):
            face_key = variation_faces.get(str(var_idx)) or step_face_forced or situ.get("defaultFace") or "none"
            if face_key == "none":
                return ""
            if face_key not in face_map:
                raise HTTPException(400, f"表情 '{face_key}' が faces.json にありません (step {idx}, variation {var_idx + 1})")
            return face_map[face_key]

        variations = situ.get("variations") or [""]
        var_mode = step.get("variationMode", "cycle")
        if mode == "test":
            count = 1
        elif mode == "variation":
            count = max(1, int(count_override or 1))
        else:
            count = max(1, int(step.get("count", 1)))

        situ_tags = situ.get("tags", [])
        tag_common = join_tags(*[tag_prompts.get(t, "") for t in situ_tags])
        tag_neg_common = join_tags(*[tag_negatives.get(t, "") for t in situ_tags])
        neg_extra = join_tags(situ.get("negativeExtra", ""), tag_neg_common)
        job_negative = f"{negative}, {neg_extra}" if neg_extra else negative

        nn = f"{idx:02d}"
        for i in range(count):
            if mode == "variation" and variation_index is not None:
                var_idx = variation_index % len(variations)
            elif var_mode == "random":
                import random
                var_idx = random.randrange(len(variations))
            else:
                var_idx = i % len(variations)
            variation = variations[var_idx]
            face_tags = resolve_face_tags(var_idx)
            clothes_tag = resolve_clothes_tag(var_idx)
            # useBreak=false (既定) は WebUI と同じ「ただの改行」区切り。
            # BREAK はCLIP系チャンク分割用で、Qwenエンコーダのモデルでは挙動が変わるため任意化
            blocks = [
                settings.get("qualityHeader", ""),
                join_tags(char.get("base", ""), outfit, clothes_tag),
                join_tags(face_tags, tag_common, situ.get("base", ""), variation, settings.get("commonTail", "")),
            ]
            sep = "\nBREAK\n" if settings.get("useBreak") else "\n"
            prompt = sep.join(b for b in blocks if b.strip())

            step_own = bool(step.get("seedMode") and step["seedMode"] != "inherit")
            m = step["seedMode"] if step_own else seed_mode
            base = int(step["seed"]) if (step_own and step.get("seed") is not None) else seed_val
            seed = -1
            if base >= 0:
                if m == "fixed":
                    seed = base
                elif m == "increment":
                    seed = base + (i if step_own else len(jobs))

            date_str = time.strftime("%Y%m%d")
            plan_file = (f"{make_file_stem(date_str, time.strftime('%H%M%S'), seed)}.png"
                         if seed >= 0 else f"{date_str}_random.png")
            jobs.append({
                "step": idx, "nn": nn, "situId": situ["id"], "seq": i + 1,
                "width": size["width"], "height": size["height"], "sizeKey": size_key,
                "prompt": prompt, "negative": job_negative, "seed": seed,
                "file": plan_file,
                "folder": f"{nn}_{situ['id']}",
            })
    return jobs


def build_payload(job, recipe, settings):
    gen = settings["generation"]
    spec = gen.get("spectrum") or {
        "w": 0.25, "m": 6, "lam": 0.5, "window_size": 2, "flex_window": 0.0,
        "warmup_steps": 6, "stop_caching_step": 0.9, "enable_calibration": True,
        "calibration_strength": 0.5,
    }
    spec_enabled = bool(recipe.get("spectrum", True))   # 未指定は有効
    enable_hr = bool(recipe.get("hiresFix", gen.get("enable_hr", False)))
    return {
        "prompt": job["prompt"],
        "negative_prompt": job["negative"],
        "width": job["width"], "height": job["height"],
        # job["steps"] があればそれを優先 (フリータブの構図確認用 step 上書き)
        "steps": int(job.get("steps") or gen["steps"]), "cfg_scale": gen["cfg_scale"],
        # Forge Neo: distilled_cfg_scale = UIの「Shift」。未指定だとAPI既定3.5になりWebUIと絵が変わる
        "distilled_cfg_scale": gen.get("shift", 3.5),
        # Hires側は base と別値になりうる (WebUIの「Hires Shift」「Hires CFG Scale」)。
        # hr_cfg は未指定だとAPI既定が1になり base の cfg_scale を継承しないので必ず明示送信する
        "hr_distilled_cfg": gen.get("hr_shift", gen.get("shift", 3.5)),
        "hr_cfg": gen.get("hr_cfg", gen["cfg_scale"]),
        "sampler_name": gen["sampler_name"], "scheduler": gen["scheduler"],
        "seed": job["seed"], "batch_size": 1, "n_iter": 1,
        "enable_hr": enable_hr, "hr_scale": gen["hr_scale"], "hr_upscaler": gen["hr_upscaler"],
        "hr_second_pass_steps": gen.get("hr_second_pass_steps", 0),
        # Forge Neo: 未指定だと500、空配列だとVAE等のモジュールが外れる
        "hr_additional_modules": ["Use same choices"],
        "denoising_strength": gen["denoising_strength"],
        "override_settings": {"CLIP_stop_at_last_layers": gen["clip_skip"]},
        "override_settings_restore_afterwards": True,
        # Calibrated Spectrum: alwayson_scripts で明示しないとUI既定 (無効) になる
        # スクリプト名は sd-webui-forge-spectrum 拡張の改名に追従するため実行時に解決する
        "alwayson_scripts": {resolve_spectrum_script_name(settings["apiUrl"]): {"args": [
            spec_enabled, spec["w"], spec["m"], spec["lam"], spec["window_size"],
            spec["flex_window"], spec["warmup_steps"], spec["stop_caching_step"],
            bool(spec["enable_calibration"]), spec["calibration_strength"],
        ]}},
        "save_images": False, "send_images": True,
    }


def save_png(path: Path, b64: str, infotext: str):
    save_png_bytes(path, base64.b64decode(b64), infotext)


def save_png_bytes(path: Path, raw: bytes, infotext: str):
    """PNGバイト列を保存し infotext を `parameters` チャンクに埋める。
    ComfyUI が埋めた text チャンク (prompt / workflow) はそのまま引き継ぐ (ComfyUIへドラッグして再現できる)"""
    img = Image.open(io.BytesIO(raw))
    meta = PngInfo()
    for k, v in (img.info or {}).items():
        if isinstance(v, str) and k != "parameters":
            meta.add_text(k, v)
    if infotext:
        meta.add_text("parameters", infotext)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG", pnginfo=meta)


# ---------------------------------------------------------------- ComfyUI バックエンド (Comfy API v2)
# settings.backend == "comfyui" のとき、WebUI の txt2img の代わりに comfy-api-proxy (:8189) の
# /api/v2/jobs へ API形式ワークフローを投げる。ワークフローは data/workflows/ のテンプレートを使い、
# settings.comfy.nodes の「役割 → ノードタイトル(またはID)」対応で値だけ差し替える。
# steps / cfg / sampler / Spectrum / Hires などはテンプレ側の値が正 (job["steps"] 指定時のみ steps 上書き)。
LORA_TAG = re.compile(r"<lora:([^:>]+?)(?::(-?[\d.]+))?(?::[^>]*)?>", re.IGNORECASE)
_LORA_NAMES = {"list": None}


class ComfyError(RuntimeError):
    def __init__(self, message, code=""):
        super().__init__(message)
        self.code = code


class ComfyV2Client:
    """Comfy API v2 の薄いクライアント (v2 仕様変更時はここだけ直す)"""

    def __init__(self, cfg: dict):
        self.base = cfg.get("baseUrl", "http://127.0.0.1:8189").rstrip("/") + "/api/v2"
        self.headers = {"Authorization": f"Bearer {cfg['token']}"} if cfg.get("token") else {}

    def _check(self, r):
        if r.status_code < 400:
            return r
        try:
            err = r.json().get("error") or {}
        except Exception:
            err = {}
        msg = err.get("message") or r.text[:300]
        details = err.get("details")
        if details:
            msg += " " + json.dumps(details, ensure_ascii=False)[:600]
        raise ComfyError(f"ComfyUI {r.status_code} {err.get('code', '')}: {msg}", err.get("code", ""))

    def health(self):
        return self._check(requests.get(self.base + "/health", headers=self.headers, timeout=5)).json()

    def submit(self, workflow: dict) -> dict:
        r = requests.post(self.base + "/jobs", json={"workflow": workflow},
                          headers=self.headers, timeout=60)
        return self._check(r).json()

    def get(self, job_id: str) -> dict:
        return self._check(requests.get(f"{self.base}/jobs/{job_id}", headers=self.headers, timeout=30)).json()

    def cancel(self, job_id: str):
        return self._check(requests.post(f"{self.base}/jobs/{job_id}/cancel",
                                         headers=self.headers, timeout=10))

    def fetch(self, output: dict) -> bytes:
        return self._check(requests.get(output["url"], headers=self.headers, timeout=120)).content


def comfy_cfg(settings: dict) -> dict:
    cfg = settings.get("comfy")
    if not cfg:
        raise ComfyError("settings.json に comfy 設定がありません")
    return cfg


def comfy_load_template(cfg: dict, hires: bool = False) -> dict:
    name = cfg.get("workflowHires") if hires else cfg.get("workflow", "txt2img.json")
    if not name:
        raise ComfyError("HiresFix 用テンプレートが未設定です。settings.comfy.workflowHires を設定してください")
    path = DATA_DIR / "workflows" / name
    if not path.exists():
        raise ComfyError(f"ワークフローテンプレートがありません: {path}")
    wf = read_json(path)
    if "nodes" in wf and "links" in wf:
        raise ComfyError("テンプレートが UI 形式です。ComfyUI で「Save (API Format)」で保存し直してください")
    return wf


def comfy_find_node(wf: dict, key: str):
    """役割に割り当てたキー (ノードの _meta.title、無ければノードID) で探す"""
    for nid, n in wf.items():
        if n.get("_meta", {}).get("title") == key:
            return nid, n
    if key in wf:
        return key, wf[key]
    return None, None


MODEL_LOADERS = {"UNETLoader": "unet_name", "CheckpointLoaderSimple": "ckpt_name"}


def comfy_model_node(wf: dict, cfg: dict):
    """テンプレートのモデル読み込みノード → (ノード, 入力名)。settings.comfy.nodes.model (任意) で指定、
    無ければ最初の UNETLoader / CheckpointLoaderSimple。見つからなければ (None, None)"""
    key = (cfg.get("nodes") or {}).get("model")
    _, n = comfy_find_node(wf, key) if key else (None, None)
    if n is None:
        n = next((x for x in wf.values() if x.get("class_type") in MODEL_LOADERS), None)
    if n is None:
        return None, None
    field = MODEL_LOADERS.get(n.get("class_type")) or next((f for f in MODEL_LOADERS.values() if f in n["inputs"]), None)
    return (n, field) if field else (None, None)


def comfy_model_names(cfg: dict, class_type: str) -> list:
    """ComfyUI が持っているモデル名の一覧 (ローダーの選択肢そのもの)"""
    url = cfg.get("comfyUrl", "http://127.0.0.1:8188").rstrip("/") + f"/object_info/{class_type}"
    r = requests.get(url, timeout=20)
    r.raise_for_status()
    return r.json()[class_type]["input"]["required"][MODEL_LOADERS[class_type]][0]


def settings_with_model(settings: dict, body: dict) -> dict:
    """生成 API の body.model (レシピ/フリータブで選んだモデル。無い・空ならテンプレのまま) を
    settings.comfy.model に入れた settings を返す。settings.json 側の comfy.model は使わない (タブの表示と食い違うため)。
    キューの項目は積んだ時点の settings を持つので、あとでモデルを変えても積み済みの分は変わらない"""
    if not isinstance(settings.get("comfy"), dict):
        return settings
    return {**settings, "comfy": {**settings["comfy"], "model": str(body.get("model") or "")}}


def comfy_lora_names(cfg: dict, refresh=False) -> list:
    if _LORA_NAMES["list"] is None or refresh:
        url = cfg.get("comfyUrl", "http://127.0.0.1:8188").rstrip("/") + "/object_info/LoraLoader"
        r = requests.get(url, timeout=20)
        r.raise_for_status()
        _LORA_NAMES["list"] = r.json()["LoraLoader"]["input"]["required"]["lora_name"][0]
    return _LORA_NAMES["list"]


LORA_EXTS = re.compile(r"\.(safetensors|ckpt|pt|pth|bin)$", re.I)


def lora_stem(s: str) -> str:
    """LoRA のファイル名 (フォルダ・拡張子付きでも可) → 名前。外すのは LoRA の拡張子だけ
    ("xxx-v1.2" の ".2" を拡張子として落とさないため)"""
    return LORA_EXTS.sub("", re.split(r"[\\/]", s)[-1])


def comfy_resolve_lora(cfg: dict, name: str) -> str:
    """<lora:xxx:1> の xxx → ComfyUI の LoRA 名 (サブフォルダ込み)。拡張子・フォルダ違いは無視して照合"""
    def stem(s):
        return lora_stem(s).lower()
    want = stem(name)
    for attempt in range(2):
        hits = [n for n in comfy_lora_names(cfg, refresh=bool(attempt)) if stem(n) == want]
        if hits:
            hits.sort(key=lambda n: ("anima" not in n.lower(), n))   # Anima 系フォルダ優先
            return hits[0]
    raise ComfyError(f"LoRA '{name}' が ComfyUI の loras に見つかりません")


def extract_loras(prompt: str):
    """プロンプトから <lora:名前:重み> を抜き出す → (タグを除いたプロンプト, [(名前, 重み)])"""
    loras = [(m.group(1).strip(), float(m.group(2)) if m.group(2) else 1.0) for m in LORA_TAG.finditer(prompt)]
    clean = LORA_TAG.sub("", prompt)
    clean = re.sub(r"(,\s*){2,}", ", ", clean)
    clean = re.sub(r"[ \t]+\n", "\n", clean)
    clean = re.sub(r",\s*\n", ",\n", clean)
    return clean.strip(" ,\n") if loras else prompt, loras


_DYN_MULTI = re.compile(r"\{(\d*-?\d*)\$\$([^{}$]*)\}")


def to_impact_wildcard(text: str) -> str:
    """WebUI(Dynamic Prompts) の {2-5$$a|b|c} は ", " 区切りで展開されるが、Impact は既定が空白区切り。
    Impact の区切り指定形式 {2-5$$, $$a|b|c} に変換して同じ見た目にする"""
    return _DYN_MULTI.sub(lambda m: "{%s$$, $$%s}" % (m.group(1), m.group(2)), text)


def build_comfy_workflow(job: dict, settings: dict, hires: bool = False, batch: int = 1):
    """テンプレートに job の値を差し込む → (workflow, meta)。meta は infotext 合成用
    hires=True は settings.comfy.workflowHires のテンプレートを使う (HiresFix ノードはテンプレ側で有効にしておく)
    batch>1 は settings.comfy.nodes.batch のノード (EmptyLatentImage の batch_size) に入れて1ジョブで複数枚生成する。
    ワイルドカードはジョブ単位で1回だけ展開されるので、バッチ内の画像は同じプロンプトになる"""
    cfg = comfy_cfg(settings)
    roles = cfg.get("nodes") or {}
    wf = json.loads(json.dumps(comfy_load_template(cfg, hires)))

    def node(role, required=True):
        key = roles.get(role)
        nid, n = comfy_find_node(wf, key) if key else (None, None)
        if n is None and required:
            raise ComfyError(f"テンプレートに役割 '{role}' のノード ({key!r}) が見つかりません。settings.comfy.nodes を確認してください")
        return nid, n

    def put(role, fields, value, required=True):
        nid, n = node(role, required)
        if n is None:
            return None
        for f in fields:
            if f in n["inputs"]:
                if isinstance(n["inputs"][f], list):
                    raise ComfyError(f"役割 '{role}' のノード {nid} の '{f}' が他ノードへの接続になっています")
                n["inputs"][f] = value
                return nid
        raise ComfyError(f"役割 '{role}' のノード {nid} ({n['class_type']}) に {fields} のどれも入力がありません")

    if cfg.get("model"):   # レシピ/フリータブで選んだモデル (settings_with_model() で入る。空ならテンプレのまま)
        mn, field = comfy_model_node(wf, cfg)
        if mn is None:
            raise ComfyError("モデルを差し替えるノード (UNETLoader / CheckpointLoaderSimple) がテンプレートにありません。"
                             "settings.comfy.nodes.model を設定してください")
        if isinstance(mn["inputs"].get(field), list):
            raise ComfyError(f"モデル読み込みノードの '{field}' が他ノードへの接続になっています")
        mn["inputs"][field] = cfg["model"]

    seed = job["seed"] if job["seed"] >= 0 else random.randrange(2 ** 32)
    prompt, loras = extract_loras(job["prompt"])
    prompt = to_impact_wildcard(prompt)
    job = {**job, "negative": to_impact_wildcard(job["negative"])}
    put("positive", ["wildcard_text", "text"], prompt)
    nid, n = node("positive")
    if "populated_text" in n["inputs"]:
        n["inputs"]["populated_text"] = prompt      # populate モードでもサーバー側で再展開される。古い値を残さない
    put("negative", ["wildcard_text", "text"], job["negative"])
    nid, n = node("negative")
    if "populated_text" in n["inputs"]:
        n["inputs"]["populated_text"] = job["negative"]
    put("seed", ["seed", "noise_seed", "value"], seed)
    put("width", ["value", "width"], int(job["width"]))
    put("height", ["value", "height"], int(job["height"]))
    if job.get("steps"):
        put("steps", ["value", "steps"], int(job["steps"]), required=False)
    if batch > 1:
        if not roles.get("batch"):
            raise ComfyError("バッチ生成には settings.comfy.nodes.batch (バッチサイズのノード) の設定が必要です")
        put("batch", ["value", "batch_size"], int(batch))
    else:
        put("batch", ["value", "batch_size"], 1, required=False)   # テンプレ側の値が 1 以外でも 1 枚に揃える

    if loras:
        nid, n = node("lora", required=False)
        if n is None:
            raise ComfyError("プロンプトに <lora:> がありますが、settings.comfy.nodes.lora のノードがテンプレートにありません")
        for k in [k for k in n["inputs"] if re.match(r"lora_\d+$", k)]:
            del n["inputs"][k]
        for i, (name, w) in enumerate(loras, start=1):
            n["inputs"][f"lora_{i}"] = {"on": True, "lora": comfy_resolve_lora(cfg, name),
                                        "strength": w, "strengthTwo": None}

    out_id, out_node = node("output", required=False)
    if out_node is None:
        out_id = next((i for i, x in wf.items() if x["class_type"] in ("SaveImage", "PreviewImage")), None)
        out_node = wf.get(out_id)
    if out_node and cfg.get("previewOnly", True) and out_node["class_type"] == "SaveImage":
        # ComfyUI 側の output フォルダに二重保存しない (結果は API で受け取り output/ に保存する)
        out_node["class_type"] = "PreviewImage"
        out_node["inputs"].pop("filename_prefix", None)

    def val(role, default=""):
        nid, n = node(role, required=False)
        if n is None:
            return default
        v = next((n["inputs"][f] for f in ("value", "steps", "cfg") if f in n["inputs"]), default)
        return default if isinstance(v, list) else v

    ks = next((x for x in wf.values() if x["class_type"] == "KSampler"), {"inputs": {}})
    unet = comfy_model_node(wf, cfg)[0] or {"inputs": {}}
    meta = {
        "seed": seed, "loras": loras, "output_id": out_id, "positive_id": node("positive")[0],
        "prompt": prompt, "negative": job["negative"],
        "steps": val("steps", ks["inputs"].get("steps")), "cfg": val("cfg", ks["inputs"].get("cfg")),
        "sampler": ks["inputs"].get("sampler_name", ""), "scheduler": ks["inputs"].get("scheduler", ""),
        "model": unet["inputs"].get("unet_name") or unet["inputs"].get("ckpt_name") or "",
        "width": int(job["width"]), "height": int(job["height"]),
        "hires_upscaler": "",
        "batch": int(batch),
    }
    if hires:
        _, hn = node("hires", required=False)
        if hn is not None:
            meta["hires_upscaler"] = Path(str(hn["inputs"].get("model_name", ""))).stem
        else:
            meta["hires_upscaler"] = "HiresFix"
        # 2パス目 (KSampler) の設定。任意ロール。infotext に A1111 と同じキーで入れる
        meta["hires_steps"] = val("hiresSteps")
        meta["hires_denoise"] = val("hiresDenoise")
        meta["hires_cfg"] = val("hiresCfg")
    return wf, meta


def build_infotext(meta: dict, populated: str = "", hires_scale: float = 0, batch_pos: int = 0) -> str:
    """A1111 形式の infotext を合成 (ギャラリー/PNG情報/「Freeへ送る」が依存する形式)
    バッチ生成時は "Batch size" / "Batch pos" (0始まり、A1111 と同じ) を入れる。
    ComfyUI のバッチは1つの seed で全枚数のノイズを作るため、2枚目以降は seed 単独では再現できない"""
    prompt = populated or meta["prompt"]
    if meta["loras"]:
        prompt += ", " + ", ".join(f"<lora:{n}:{w:g}>" for n, w in meta["loras"])
    parts = [f"Steps: {meta['steps']}", f"Sampler: {meta['sampler']}", f"Schedule type: {meta['scheduler']}",
             f"CFG scale: {meta['cfg']}", f"Seed: {meta['seed']}", f"Size: {meta['width']}x{meta['height']}"]
    if meta["model"]:
        parts.append(f"Model: {Path(meta['model']).stem}")
    if meta.get("batch", 1) > 1:
        parts += [f"Batch size: {meta['batch']}", f"Batch pos: {batch_pos}"]
    if hires_scale:
        # ギャラリーの Hires 判定 ("Hires upscale:") が依存する。倍率は出力画像サイズから逆算
        parts += [f"Hires upscale: {hires_scale:g}", f"Hires upscaler: {meta['hires_upscaler']}"]
        for key, label in (("hires_steps", "Hires steps"), ("hires_cfg", "Hires CFG Scale"),
                           ("hires_denoise", "Denoising strength")):
            if meta.get(key) not in ("", None):
                parts.append(f"{label}: {meta[key]:g}" if isinstance(meta[key], (int, float)) else f"{label}: {meta[key]}")
    parts.append("Version: ComfyUI")
    return f"{prompt}\nNegative prompt: {meta['negative']}\n" + ", ".join(parts)


def comfy_render(j: dict, settings: dict, work_dir: Path, folder: str, hires: bool = False, batch: int = 1):
    """batch 枚を1ジョブで生成 → ([(PNGバイト列, infotext), ...], 実seed)。停止要求されたら (None, seed)"""
    cfg = comfy_cfg(settings)
    wf, meta = build_comfy_workflow(j, settings, hires, batch)
    LAST_REQUEST.update(time=time.strftime("%H:%M:%S"), file=folder, payload=wf, infotext="")
    with open(work_dir / "api_log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"file": folder, "payload": wf}, ensure_ascii=False) + "\n")

    client = ComfyV2Client(cfg)
    created = None
    for attempt in range(3):
        try:
            created = client.submit(wf)
            break
        except requests.ReadTimeout as e:
            # 送信後の応答待ちタイムアウトはプロキシ側でジョブが作られている可能性があるので再送しない (二重生成防止)
            raise ComfyError(f"ComfyUI API ({client.base}) へのジョブ投入が応答待ちでタイムアウトしました。"
                             f"ジョブが実行されている可能性があるので ComfyUI 側を確認してください: {e}")
        except (requests.ConnectionError, requests.Timeout) as e:
            # 接続できていない (ConnectTimeout 含む) のでジョブは作られていない → 再試行してよい
            if attempt == 2 or JOB["stop"]:
                raise ComfyError(f"ComfyUI API ({client.base}) に接続できません。comfy-api-proxy を起動してください: {e}")
            time.sleep(10 * (attempt + 1))
        except ComfyError as e:
            if e.code != "queue_full" or attempt == 2 or JOB["stop"]:
                raise
            time.sleep(10 * (attempt + 1))
    job_id = created["id"]
    JOB["comfy_job"] = job_id
    terminal = False   # ComfyUI 側でジョブが終わった (成功/失敗/取消/期限切れ) か。終わっていないまま抜けたら cancel する
    try:
        deadline = time.time() + float(cfg.get("timeoutSec", 900))
        poll = float(cfg.get("pollSec", 1.0))
        cancel_sent = False
        while True:
            if JOB["stop"] and not cancel_sent:
                try:
                    client.cancel(job_id)
                except Exception:
                    pass
                cancel_sent = True
            g = client.get(job_id)
            st = g["status"]
            terminal = st in ("succeeded", "failed", "canceled", "expired")
            if st == "succeeded":
                break
            if st in ("canceled", "expired"):
                return None, meta["seed"]
            if st == "failed":
                e = g.get("error") or {}
                raise ComfyError(f"ComfyUI 実行失敗: {e.get('message', '')} (node {e.get('node_id')} {e.get('class_type', '')})")
            if time.time() > deadline:
                raise ComfyError("ComfyUI の生成がタイムアウトしました")
            time.sleep(poll)
        outs = [o for o in g["outputs"] if o.get("type") == "image"]
        if not outs:
            raise ComfyError("ComfyUI の結果に画像がありません (出力ノードを確認してください)")
        # 出力ノードの画像を全部 (バッチ順)。指定ノードが無ければ最初に画像を出したノードのもの
        node_id = meta["output_id"] if any(o["node_id"] == meta["output_id"] for o in outs) else outs[0]["node_id"]
        raws = [client.fetch(o) for o in outs if o["node_id"] == node_id]
    finally:
        if not terminal:
            # タイムアウト / ポーリング失敗などで見捨てるジョブは GPU を使い続けないよう取り消す
            try:
                client.cancel(job_id)
            except Exception:
                pass
        JOB["comfy_job"] = ""

    populated = ""
    hires_scale = 0
    try:
        im = Image.open(io.BytesIO(raws[0]))
        pinfo = json.loads(im.info.get("prompt", "{}"))
        populated = pinfo.get(meta["positive_id"], {}).get("inputs", {}).get("populated_text", "")
        if hires:
            hires_scale = round(im.width / meta["width"], 2)
    except Exception:
        pass
    results = [(raw, build_infotext(meta, populated, hires_scale, k)) for k, raw in enumerate(raws)]
    LAST_REQUEST["infotext"] = results[0][1]
    return results, meta["seed"]


def run_generation(recipe, settings, jobs, mode, resume, to_test=False, finalize=True):
    """finalize=False: 終了時に JOB["running"] を落とさない (キューワーカーが管理する)"""
    title = recipe.get("title", "untitled")
    work_dir = OUTPUT_DIR / title
    if to_test:
        work_dir = work_dir / "_test"
    work_dir.mkdir(parents=True, exist_ok=True)
    log_path = work_dir / "generation_log.jsonl"
    backend = settings.get("backend", "webui")
    api = settings.get("apiUrl", "").rstrip("/") + "/sdapi/v1/txt2img"

    def make_out_file(folder: str, seed: int) -> Path:
        """YYYYMMDD_HHMMSS_<seed>_<hash>.png、同名が存在する場合は末尾に _N"""
        date_str = time.strftime("%Y%m%d")
        base = make_file_stem(date_str, time.strftime("%H%M%S"), seed)
        p = work_dir / folder / f"{base}.png"
        n = 2
        while p.exists():
            p = work_dir / folder / f"{base}_{n}.png"
            n += 1
        return p

    def find_existing(folder: str, seed: int) -> bool:
        """resume用: 時刻部分は問わず、同じ日付+seed(=同じhash)の生成済みファイルがあるか"""
        date_str = time.strftime("%Y%m%d")
        h = seed_hash(date_str, seed)
        return any((work_dir / folder).glob(f"{date_str}_*_{seed}_{h}.png"))

    # バッチ生成 (comfyui のみ): プロンプト/サイズ等が同じ連続ジョブを最大 batchSize 件まとめて1回で生成する。
    # バッチ内は先頭の seed を共有するため、まとめるのは seed がランダム (<0) のジョブだけ。
    # seed 指定のジョブはそれぞれの seed で1枚ずつ生成する (seed が失われず、resume の既存判定も効く)
    batch_max = max(1, int(recipe.get("batchSize") or 1)) if backend == "comfyui" else 1
    batch_keys = ("prompt", "negative", "width", "height", "steps", "folder")

    def batchable(a, b):
        return a["seed"] < 0 and b["seed"] < 0 and all(a.get(k) == b.get(k) for k in batch_keys)

    def render(j, folder, n):
        """1ジョブ (n 枚) を生成して保存 → [(out_file, 実seed)]。停止されたら None"""
        saved = []
        if backend == "comfyui":
            use_hires = bool(recipe.get("hiresFix", settings.get("generation", {}).get("enable_hr", False)))
            results, actual_seed = comfy_render(j, settings, work_dir, folder, use_hires, n)
            if JOB["stop"] or results is None:
                return None
            for raw, infotext in results[:n]:
                out_file = make_out_file(folder, actual_seed)
                save_png_bytes(out_file, raw, infotext)
                saved.append((out_file, actual_seed))
            return saved

        payload = build_payload(j, recipe, settings)
        LAST_REQUEST.update(time=time.strftime("%H:%M:%S"), file=folder,
                            payload=payload, infotext="")
        with open(work_dir / "api_log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"file": folder, "payload": payload},
                               ensure_ascii=False) + "\n")
        resp = None
        for attempt in range(3):
            try:
                r = requests.post(api, json=payload, timeout=900)
                r.raise_for_status()
                resp = r.json()
                break
            except Exception as e:
                if attempt == 2 or JOB["stop"]:
                    raise
                time.sleep(10 * (attempt + 1))

        # 中断された場合は途中結果 (黒画像やノイズ) が返るので保存せず終了
        if JOB["stop"]:
            return None

        info = json.loads(resp.get("info") or "{}")
        actual_seed = info.get("seed") if info.get("seed") is not None else j["seed"]
        infotext = (info.get("infotexts") or [""])[0]
        LAST_REQUEST["infotext"] = infotext

        out_file = make_out_file(folder, actual_seed)
        save_png(out_file, resp["images"][0], infotext)
        saved.append((out_file, actual_seed))
        return saved

    t0 = time.time()
    generated = 0
    try:
        i = 0
        while i < len(jobs):
            if JOB["stop"]:
                break
            j = jobs[i]
            folder = j["folder"]
            JOB["current"] = folder

            # resume: seed が既知の場合のみ事前スキップ可能 (時刻はファイル名に含むためhashで照合)
            if resume and j["seed"] >= 0:
                if find_existing(folder, j["seed"]):
                    JOB["done"] += 1
                    i += 1
                    continue

            group = [j]
            while (len(group) < batch_max and i + len(group) < len(jobs)
                   and batchable(j, jobs[i + len(group)])):
                group.append(jobs[i + len(group)])
            i += len(group)

            # LLM が GPU を使っている間は待つ (GpuGate)。待ち時間は ETA の計算から除く
            if GPU_GATE.llm_holds():
                JOB["current"] = "LLM の応答待ち (GPU を空けて待機中)"
            wait_from = time.time()
            GPU_GATE.free_vram()   # 画像スコアの CLIP が載っていれば降ろす
            if not GPU_GATE.begin_image(lambda: JOB["stop"]):
                break
            t0 += time.time() - wait_from
            JOB["current"] = folder
            try:
                saved = render(j, folder, len(group))   # [(out_file, actual_seed)]
            finally:
                GPU_GATE.end_image()
            if saved is None:
                break

            for gj, (out_file, actual_seed) in zip(group, saved):
                fname = out_file.name
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({
                        "file": f"{folder}/{fname}", "seed": actual_seed,
                        "prompt": gj["prompt"],
                    }, ensure_ascii=False) + "\n")

                generated += 1
                JOB["done"] += 1
                rel = out_file.relative_to(OUTPUT_DIR).as_posix()
                JOB["current"] = f"{folder}/{fname}"
                img = {"url": f"/output/{rel}", "seed": actual_seed,
                       "label": f"{gj['nn']}-{gj['seq']} {gj['situId']}", "queueId": JOB.get("entry_id")}
                JOB["images"].append(img)
                r = JOB_RESULTS.get(JOB.get("entry_id"))
                if r:
                    r["images"].append({**img, "src": "output", "path": rel})
            if saved:
                saved_keys = ["output:" + f.relative_to(OUTPUT_DIR).as_posix() for f, _ in saved]
                if scoring_cfg(settings).get("auto"):
                    SCORER.enqueue(saved_keys)
                if tagger_cfg(settings).get("auto"):
                    TAGCHECK.enqueue(saved_keys)
            JOB["done"] += len(group) - len(saved)   # 返ってきた画像がバッチ数より少ない場合も進捗は進める
            if generated:
                avg = (time.time() - t0) / generated
                JOB["eta_sec"] = int(avg * (JOB["total"] - JOB["done"]))
    except Exception as e:
        if not JOB["stop"]:
            JOB["error"] = str(e)
            job_result_set(JOB.get("entry_id"), error=str(e))
    finally:
        JOB["current"] = ""
        JOB["eta_sec"] = None
        if finalize:
            JOB["running"] = False


MODE_LABEL = {"full": "本番生成", "step": "step テスト", "test": "テスト", "variation": "variation"}


@app.post("/api/generate")
def api_generate(body: dict = Body(...)):
    with JOB_LOCK:
        # 実行中でも積める（下の queue_worker が順に消化する）。停止処理中だけは弾く
        if JOB["running"] and JOB["stop"]:
            raise HTTPException(409, "停止処理中です。少し待ってからもう一度追加してください")
        recipe = body.get("recipe")
        if not isinstance(recipe, dict):
            raise HTTPException(400, "recipe (レシピ本体) が必要です")
        mode = body.get("mode", "full")
        # モデル: body.model > recipe.model (レシピタブで選んで保存した値)。どちらも無ければテンプレのまま
        settings = settings_with_model(load_settings(), {"model": body.get("model", recipe.get("model"))})
        characters = read_data("characters")["characters"]
        situ_data = read_data("situations")
        situations = situ_data["situations"]
        faces = read_data("faces")["faces"]
        jobs = resolve_jobs(recipe, settings, characters, situations, faces, mode,
                            body.get("stepIndex"), body.get("variationIndex"), body.get("count"),
                            situ_data.get("tagPrompts"), situ_data.get("tagNegatives"))
        from_step = int(body.get("from", 1))
        jobs = [j for j in jobs if j["step"] >= from_step]
        if not jobs:
            raise HTTPException(400, "対象ジョブがありません")
        # 出力先: 既定は test/step は _test、それ以外は本番。body.toTest があれば明示優先
        to_test = bool(body["toTest"]) if "toTest" in body else (mode in ("test", "step"))
        title = recipe.get("title", "")
        label = f"{title or '(無題)'} / {MODE_LABEL.get(mode, mode)}"

        global GEN_SEQ
        GEN_SEQ += 1
        entry = {"id": GEN_SEQ, "label": label, "recipe": recipe, "settings": settings,
                 "jobs": jobs, "mode": mode, "resume": bool(body.get("resume")), "to_test": to_test}

        job_result_new(entry)
        start_worker = not JOB["running"]
        if start_worker:
            # アイドルからの開始。ここで進捗をリセットしワーカーを起動する
            JOB.update(running=True, mode=mode, title=title, done=0, total=0,
                       current="", eta_sec=None, error="", images=[],
                       stop=False, stopped=False, toTest=to_test, queue=[], label="")
        GEN_QUEUE.append(entry)
        JOB["queue"].append({"id": entry["id"], "label": label, "count": len(jobs)})
        JOB["total"] += len(jobs)
        if start_worker:
            threading.Thread(target=queue_worker, daemon=True).start()
        return {"ok": True, "id": entry["id"], "queued": len(JOB["queue"]), "total": JOB["total"]}


@app.get("/api/progress")
def api_progress():
    return {k: v for k, v in JOB.items() if k != "stop"}


@app.post("/api/stop")
def api_stop():
    JOB["stop"] = True
    JOB["stopped"] = True
    # 全停止: 待機中のキューも破棄する (個別取り消しは DELETE /api/queue/{id})
    with JOB_LOCK:
        job_results_cancel(GEN_QUEUE)
        GEN_QUEUE.clear()
        JOB["queue"] = []
    # フラグだけでは実行中の1枚が終わるまで止まらないので生成エンジン側も中断させる
    try:
        settings = load_settings()
        if settings.get("backend", "webui") == "comfyui":
            job_id = JOB.get("comfy_job")
            if job_id:
                ComfyV2Client(comfy_cfg(settings)).cancel(job_id)
            return {"ok": True, "interrupt": bool(job_id)}
        url = settings["apiUrl"].rstrip("/") + "/sdapi/v1/interrupt"
        requests.post(url, timeout=10)
    except Exception as e:
        return {"ok": True, "interrupt": False, "error": str(e)}
    return {"ok": True, "interrupt": True}


@app.get("/api/last_request")
def api_last_request():
    return LAST_REQUEST


# ---------------------------------------------------------------- ギャラリー タグインデックス
# PNG の parameters (ポジティブプロンプト) から hires 判定とタグ配列を抽出してキャッシュする。
# 実体は output/.gallery_index.json。mtime 差分の画像だけ PNG を開き直すので、
# 大量の生成物があってもギャラリー表示は軽い（毎回全PNGをopenしていた旧実装からの改善）。
GALLERY_INDEX_FILE = OUTPUT_DIR / ".gallery_index.json"
_GAL_INDEX: dict = {}          # "src:相対パス" -> {"m": mtime_ns, "hires": bool, "tags": [...]}
_GAL_INDEX_LOADED = False
_GAL_INDEX_LOCK = threading.Lock()


def gallery_roots(settings: dict = None) -> list:
    """ギャラリーが走査するルート一覧を返す。既定の output/ に加え、
    settings.json の galleryExtraDirs (`[{"name": ..., "path": ...}, ...]`) で
    追加フォルダを設定できる。src はエントリ識別用の一意キー"""
    settings = settings if settings is not None else load_settings()
    roots = [{"src": "output", "label": "output", "dir": OUTPUT_DIR}]
    for i, extra in enumerate(settings.get("galleryExtraDirs", []) or []):
        path = (extra or {}).get("path")
        if not path:
            continue
        d = Path(path)
        if not d.is_dir():
            continue
        label = (extra or {}).get("name") or d.name
        roots.append({"src": f"ext{i}", "label": label, "dir": d})
    return roots


def gallery_root_by_src(src: str, settings: dict = None):
    for r in gallery_roots(settings):
        if r["src"] == src:
            return r
    return None

_TAG_WEIGHT_RE = re.compile(r":\s*-?\d+(?:\.\d+)?\s*$")


def _read_png_meta(p: Path) -> tuple:
    """PNG を1回だけ開き、(ポジティブプロンプト, hires かどうか) を返す"""
    try:
        with Image.open(p) as img:
            params = img.info.get("parameters", "")
    except Exception:
        return None, False
    if not params:
        return None, False
    pos = re.split(r"\n\s*Negative prompt\s*:", params, maxsplit=1)[0]
    return pos, "Hires upscale:" in params


def gallery_tag(raw: str) -> str:
    """`(spread pussy:1.2)` `spread_pussy` `[a|b]` の表記ゆれを吸収して素のタグ名にする (ギャラリー索引用)。
    LLM 作成の正規化 (重み・括弧を残し name (series) をエスケープ) は normalize_tag() で別物"""
    t = raw.strip()
    if not t or t.startswith("<"):        # <lora:foo:0.8> はタグではない
        return ""
    t = re.sub(r"[()\[\]{}\\|]", " ", t.replace("_", " "))
    t = _TAG_WEIGHT_RE.sub("", t.strip())
    return re.sub(r"\s+", " ", t).strip().lower()


def extract_tags(prompt: str) -> list:
    """プロンプト文字列 -> 正規化済みタグ配列（重複は落とし、出現順は保つ）"""
    out, seen = [], set()
    for part in re.split(r"[,\n]+|\bBREAK\b", prompt):
        t = gallery_tag(part)
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _load_gallery_index():
    global _GAL_INDEX_LOADED
    if _GAL_INDEX_LOADED:
        return
    _GAL_INDEX_LOADED = True
    try:
        _GAL_INDEX.update(json.loads(GALLERY_INDEX_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass                              # 壊れていても作り直せるだけなので黙って捨てる


def _save_gallery_index():
    try:
        GALLERY_INDEX_FILE.write_text(json.dumps(_GAL_INDEX, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def ensure_gallery_index(rebuild: bool = False, settings: dict = None) -> None:
    """output/ + 追加フォルダ配下を走査してタグインデックスを最新化する（差分が無ければ stat() だけ）"""
    roots = gallery_roots(settings)
    with _GAL_INDEX_LOCK:
        _load_gallery_index()
        if rebuild:
            _GAL_INDEX.clear()
        seen, changed = set(), False
        for root in roots:
            root_dir = root["dir"]
            for folder in root_dir.iterdir():
                if not folder.is_dir():
                    continue
                for p in folder.rglob("*.png"):
                    key = root["src"] + ":" + p.relative_to(root_dir).as_posix()
                    seen.add(key)
                    try:
                        m = p.stat().st_mtime_ns
                    except OSError:
                        continue
                    e = _GAL_INDEX.get(key)
                    if e and e.get("m") == m:
                        continue
                    pos, hires = _read_png_meta(p)
                    _GAL_INDEX[key] = {"m": m, "hires": hires, "tags": extract_tags(pos) if pos else []}
                    changed = True
        stale = [k for k in _GAL_INDEX if k not in seen]
        for k in stale:
            del _GAL_INDEX[k]
        if changed or stale:
            _save_gallery_index()


@app.get("/api/gallery")
def api_gallery(rebuild: int = 0):
    settings = load_settings()
    roots = gallery_roots(settings)
    ensure_gallery_index(bool(rebuild), settings)
    with _GAL_INDEX_LOCK:
        gidx = {k: (v.get("tags") or [], v.get("m")) for k, v in _GAL_INDEX.items()}
    SCORER.prune(set(gidx))
    TAGCHECK.prune(set(gidx))
    scores = SCORER.lookup(settings)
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
                entries.append(item)
            if entries:
                result[prefix + folder.name] = entries
    return result


def _resolve_gallery_path(src: str, rel: str) -> Path:
    """src ("output" または "ext0" 等) + 相対パスから、ルート配下に収まっていることを
    確認した上で絶対パスを返す。範囲外や未知の src は例外を投げる"""
    root = gallery_root_by_src(src or "output")
    if root is None:
        raise HTTPException(400, f"不正な src: {src}")
    root_dir = root["dir"].resolve()
    target = (root["dir"] / Path(rel)).resolve()
    if not target.is_relative_to(root_dir):   # 前方一致だと隣の output_x なども通ってしまう
        raise HTTPException(403, "アクセス禁止")
    return target


@app.post("/api/delete-images")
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


@app.get("/api/imageinfo")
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


@app.get("/api/gallery-file")
def api_gallery_file(src: str, path: str):
    """追加フォルダ (galleryExtraDirs) 用の画像配信。output/ は従来通り /output/ の
    静的マウントを使うが、追加フォルダは設定変更を再起動なしで反映するため都度解決する"""
    target = _resolve_gallery_path(src, path)
    if not target.exists():
        raise HTTPException(404, "ファイルが見つかりません")
    return FileResponse(target)


# ---------------------------------------------------------------- 画像スコア / 似た画像まとめ (Issue #1)
# 生成画像の CLIP 埋め込みを計算してキャッシュし、ギャラリーの「スコア順」「似た画像をまとめる」に使う。
# - aes (見栄え): 「良い絵」「悪い絵」を表す固定文との類似度の差 ×100。簡易な目安で、手や顔の崩れは分からない
# - fid (プロンプト一致): 画像とプロンプト (タグ) の類似度 ×100
# - 似た画像: 埋め込みの cosine 類似度が similarThreshold 以上なら同じグループ (代表 = aes 最大)
# 並び替え・絞り込みの補助で、自動では消さない。実体は output/.image_scores.npz (キー → mtime / aes / fid / 埋め込み)。
# GPU で計算するときは GPU_GATE を画像ジョブと同じ扱いで握る (LLM の実行中は待つ)。
SCORE_FILE = OUTPUT_DIR / ".image_scores.npz"
SCORING_DEFAULTS = {
    "model": "openai/clip-vit-large-patch14",   # Hugging Face の CLIP (初回はダウンロード、約 1.7GB)
    "device": "auto",            # auto (CUDA があれば GPU) / cuda / cpu
    "auto": False,               # true: 生成した画像をすぐ計算する
    "similarThreshold": 0.96,    # 似た画像とみなす cosine 類似度 (実画像で 0.96 以上 ≒ ほぼ同じ構図、0.92 前後 = 同じ場面の別ポーズ)
    "batchSize": 16,
    "idleUnloadSec": 120,        # この秒数使わなければモデルを VRAM から降ろす
    "aestheticPositive": [
        "a beautiful high quality anime illustration",
        "masterpiece, best quality, detailed anime artwork, clean lines",
    ],
    "aestheticNegative": [
        "a low quality blurry image",
        "worst quality, bad anatomy, deformed, distorted drawing",
        "messy sketch, jpeg artifacts, glitch",
    ],
}


def scoring_cfg(settings: dict = None) -> dict:
    settings = settings if settings is not None else load_settings()
    return {**SCORING_DEFAULTS, **(settings.get("scoring") or {})}


def _score_text_key(cfg: dict) -> str:
    """aes の計算に使う文の組み合わせ。変わったら aes だけ埋め込みから計算し直す"""
    raw = json.dumps([cfg["aestheticPositive"], cfg["aestheticNegative"]], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _score_key_path(key: str, roots: dict = None):
    """"src:相対パス" → 実ファイル (ルート外・未知の src は None)。
    roots ({src: dir}) を渡すと settings を読み直さない (まとめて解決するとき用)"""
    src, _, rel = key.partition(":")
    if roots is None:
        roots = {r["src"]: r["dir"] for r in gallery_roots()}
    root = roots.get(src or "output")
    if root is None:
        return None
    target = (root / Path(rel)).resolve()
    if not target.is_relative_to(root.resolve()):
        return None
    return target


def _letterbox(img, size: int = 224):
    """CLIP の中央切り抜きだと縦長の絵の上下 (顔・足) が切れるので、正方形に余白を付けて全体を見せる"""
    img = img.convert("RGB")
    w, h = img.size
    side = max(w, h)
    canvas = Image.new("RGB", (side, side), (127, 127, 127))
    canvas.paste(img, ((side - w) // 2, (side - h) // 2))
    return canvas.resize((size, size), Image.BICUBIC)


class BackgroundAnalyzer:
    """生成画像を1枚ずつ解析してキャッシュする仕組みの共通部分 (計算キュー・専用スレッド1本・状態・キャッシュの出し入れ)。
    ImageScorer (CLIP スコア) と TagChecker (WD14 タグ) が使う。サブクラスが決めるもの:
    - _cfg(): 設定 / _load_file(cfg): キャッシュを self._data に読む / _save_file(): 書く
    - _process(chunk, cfg): 1チャンク解析して self._data に入れる (例外はキュー全体の中止として扱う)
    - _wait_reason(): 今は始めないときの理由 (None なら始める) / _unload(): モデルを降ろす
    self._data は key ("src:相対パス") -> {"m": mtime_ns, ...}"""

    label = "解析"

    def __init__(self):
        self._lock = threading.RLock()       # キャッシュ (_data) と状態
        self._cv = threading.Condition(self._lock)
        self._data: dict = {}
        self._loaded = False
        self._dirty = False
        self._pending: list = []
        self._pending_set: set = set()
        self._thread = None
        self._model = None
        self._last_used = 0.0
        self.state = {"running": False, "done": 0, "total": 0, "current": "", "error": "",
                      "modelLoaded": False, "device": ""}

    # ---- サブクラスが決めるもの
    def _cfg(self, settings: dict = None) -> dict:
        raise NotImplementedError

    def _load_file(self, cfg: dict):
        raise NotImplementedError

    def _save_file(self):
        raise NotImplementedError

    def _process(self, chunk: list, cfg: dict):
        raise NotImplementedError

    def _wait_reason(self):
        return None

    def _unload(self):
        self._model = None
        self.state.update(modelLoaded=False, device="")

    # ---- キャッシュ
    def _load(self, cfg: dict = None):
        if self._loaded:
            return
        self._loaded = True
        try:
            self._load_file(cfg or self._cfg())
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[{self.label}] キャッシュを読めないので作り直します: {e}")

    def _save(self):
        """失敗しても (Windows でウイルス対策ソフトが掴んでいるなど) 落とさず、dirty のまま次回に回す"""
        if not self._dirty:
            return
        try:
            self._save_file()
            self._dirty = False
        except Exception as e:
            print(f"[{self.label}] キャッシュを保存できません (次回また保存します): {e}")

    def prune(self, alive: set):
        """消えた画像のキャッシュを落とす (ギャラリー索引の更新時に呼ぶ)"""
        with self._lock:
            self._load()
            dead = [k for k in self._data if k not in alive]
            for k in dead:
                del self._data[k]
            if dead:
                self._dirty = True
                if not self.state["running"]:
                    self._save()

    # ---- 計算キュー
    def enqueue(self, keys, force: bool = False) -> int:
        """未計算・画像が書き換わった分を積む (force なら計算済みも)。積んだ数を返す"""
        n = 0
        with self._cv:
            self._load()
            roots = {r["src"]: r["dir"] for r in gallery_roots()}
            for key in keys:
                if key in self._pending_set:
                    continue
                if not force:
                    p = _score_key_path(key, roots)
                    try:
                        m = p.stat().st_mtime_ns if p else None
                    except OSError:
                        m = None
                    if m is None:
                        continue
                    e = self._data.get(key)
                    if e and e["m"] == m:
                        continue
                self._pending.append(key)
                self._pending_set.add(key)
                n += 1
            if n:
                if not self.state["running"]:
                    self.state.update(done=0, total=0, error="")
                self.state["total"] += n
                self.state["running"] = True
                if not self._thread or not self._thread.is_alive():
                    self._thread = threading.Thread(target=self._worker, daemon=True)
                    self._thread.start()
                self._cv.notify_all()
        return n

    def cancel(self) -> int:
        with self._cv:
            n = len(self._pending)
            self._pending.clear()
            self._pending_set.clear()
            self.state["total"] -= n
            return n

    def status(self) -> dict:
        with self._lock:
            return {**self.state, "pending": len(self._pending), "cached": len(self._data)}

    def _read_images(self, chunk, prep):
        """画像を開いて (key, mtime_ns, prep(画像), ポジティブのタグ文字列) の配列にする"""
        items = []
        roots = {r["src"]: r["dir"] for r in gallery_roots()}
        for key in chunk:
            p = _score_key_path(key, roots)
            if not p or not p.exists():
                continue
            try:
                m = p.stat().st_mtime_ns
                with Image.open(p) as im:
                    params = im.info.get("parameters", "")
                    pic = prep(im)
            except Exception as e:
                print(f"[{self.label}] 読めない画像: {p}: {e}")
                continue
            pos = re.split(r"\n\s*Negative prompt\s*:", params, maxsplit=1)[0] if params else ""
            items.append((key, m, pic, ", ".join(extract_tags(pos))))
        return items

    def _worker(self):
        last_save = time.time()
        while True:
            with self._cv:
                while not self._pending:
                    self.state.update(running=False, current="")
                    self._save()
                    idle = self._cfg().get("idleUnloadSec", 120)
                    if self._model and time.time() - self._last_used >= idle:
                        self._unload()
                    if not self._model:
                        self._thread = None
                        return
                    self._cv.wait(timeout=max(1.0, idle - (time.time() - self._last_used)))
                self.state["running"] = True
                reason = self._wait_reason()
                if reason:
                    self.state["current"] = reason
                    self._cv.wait(timeout=2.0)
                    continue
                cfg = self._cfg()
                chunk = self._pending[:max(1, int(cfg.get("batchSize") or 16))]
                del self._pending[:len(chunk)]
                self._pending_set.difference_update(chunk)
            try:
                self.state["current"] = chunk[-1].partition(":")[2]
                self._process(chunk, cfg)
                self._last_used = time.time()
            except Exception as e:
                print(f"[{self.label}] 計算エラー: {e}")
                with self._cv:
                    self.state["error"] = str(e)
                    # モデルが読めないなど続けても同じなので残りは捨てる
                    self.state["total"] -= len(self._pending)
                    self._pending.clear()
                    self._pending_set.clear()
            with self._lock:
                self.state["done"] += len(chunk)
                if time.time() - last_save > 10:
                    self._save()
                    last_save = time.time()


class ImageScorer(BackgroundAnalyzer):
    """CLIP 埋め込みから見栄え (aes)・プロンプト一致 (fid) を出し、似た画像をまとめる。
    self._data の値は {"m", "aes", "fid", "emb"(np.float16)}"""

    label = "score"

    def __init__(self):
        super().__init__()
        self._model_name = ""
        self._text_key = ""
        self._aes_vec = None
        self._model = None                   # (model, processor, 計算に使う device, torch, モデル名)
        self._model_lock = threading.Lock()
        self._on_gpu = False

    def _cfg(self, settings: dict = None) -> dict:
        return scoring_cfg(settings)

    def _wait_reason(self):
        # 画像生成の実行中は待つ (ComfyUI と GPU を取り合わない。終わってからまとめて計算する)
        return "画像生成の終了待ち" if JOB["running"] else None

    # ---- キャッシュ (output/.image_scores.npz)
    def _load_file(self, cfg: dict):
        import numpy as np
        self._model_name = cfg["model"]
        self._text_key = _score_text_key(cfg)
        with np.load(SCORE_FILE, allow_pickle=False) as z:
            if str(z["model"]) != cfg["model"]:
                return                   # 別モデルの埋め込みは比べられないので捨てる
            self._text_key = str(z["textKey"])
            for k, m, a, f, e in zip(z["keys"], z["m"], z["aes"], z["fid"], z["emb"]):
                self._data[str(k)] = {"m": int(m), "aes": float(a),
                                      "fid": None if f != f else float(f), "emb": e}

    def _save_file(self):
        import numpy as np
        keys = list(self._data)
        dim = next((len(v["emb"]) for v in self._data.values()), 0)
        tmp = SCORE_FILE.with_name(SCORE_FILE.name + ".tmp.npz")
        np.savez(tmp,
                 model=np.array(self._model_name), textKey=np.array(self._text_key),
                 keys=np.array(keys, dtype=str),
                 m=np.array([self._data[k]["m"] for k in keys], dtype=np.int64),
                 aes=np.array([self._data[k]["aes"] for k in keys], dtype=np.float32),
                 fid=np.array([np.nan if self._data[k]["fid"] is None else self._data[k]["fid"]
                               for k in keys], dtype=np.float32),
                 emb=(np.stack([self._data[k]["emb"] for k in keys]).astype(np.float16)
                      if keys else np.zeros((0, dim), dtype=np.float16)))
        os.replace(tmp, SCORE_FILE)

    def lookup(self, settings: dict = None) -> dict:
        """key -> (mtime_ns, aes, fid)。ギャラリー一覧で今のファイルのものか mtime で確かめて使う"""
        with self._lock:
            self._load(self._cfg(settings))
            return {k: (e["m"], e["aes"], e["fid"]) for k, e in self._data.items()}

    # ---- モデル
    # モデルは CPU に読み込んでおき (初回のダウンロードもここ)、計算するときだけ GPU_GATE を握って GPU に載せる。
    # LLM や画像生成が始まるときは GPU_GATE.free_vram() から offload_gpu() が呼ばれ、CPU に戻して VRAM を空ける。
    # _model_lock は「GPU に載せる/計算/降ろす」の間だけ握る (ダウンロード中は握らない)。順序は _model_lock → _lock
    def _ensure_model(self, cfg: dict):
        if self._model and self._model[4] == cfg["model"]:
            return self._model
        self._unload()
        import torch
        from transformers import CLIPModel, CLIPProcessor
        dev = cfg.get("device") or "auto"
        if dev == "auto":
            dev = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = torch.float16 if dev == "cuda" else torch.float32
        self.state["current"] = f"モデル読み込み中: {cfg['model']}"
        model = CLIPModel.from_pretrained(cfg["model"], torch_dtype=dtype).eval()   # まだ CPU
        proc = CLIPProcessor.from_pretrained(cfg["model"])
        with self._model_lock:
            self._model = (model, proc, dev, torch, cfg["model"])
            self._on_gpu = False
        self.state.update(modelLoaded=True, device=dev)
        return self._model

    def _to_device(self):
        """_model_lock を握った中で呼ぶ"""
        model, _, dev, _, _ = self._model
        if dev != "cpu" and not self._on_gpu:
            model.to(dev)
            self._on_gpu = True

    def offload_gpu(self):
        """GPU_GATE.free_vram() から呼ばれる。計算中ならその1チャンクが終わるのを待ってから CPU に戻す"""
        with self._model_lock:
            if self._model and self._on_gpu:
                model, _, _, torch, _ = self._model
                model.to("cpu")
                self._on_gpu = False
                try:
                    torch.cuda.empty_cache()
                except Exception:
                    pass

    def _unload(self):
        with self._model_lock:
            if not self._model:
                return
            torch = self._model[3]
            self._model = None
            self._on_gpu = False
            self.state.update(modelLoaded=False, device="")
            try:
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

    def _text_emb(self, texts):
        model, proc, dev, torch, _ = self._model
        with torch.no_grad():
            t = proc.tokenizer(texts, padding=True, truncation=True, max_length=77, return_tensors="pt").to(model.device)
            f = model.get_text_features(**t).float()
            return torch.nn.functional.normalize(f, dim=-1).cpu().numpy()

    def _make_aes_vec(self, cfg):
        import numpy as np
        pos = self._text_emb(cfg["aestheticPositive"])
        neg = self._text_emb(cfg["aestheticNegative"])
        return np.concatenate([pos, neg]), len(pos)

    @staticmethod
    def _aes(embs, aes_vec):
        sims = embs.astype("float32") @ aes_vec[0].T
        k = aes_vec[1]
        return (sims[:, :k].mean(axis=1) - sims[:, k:].mean(axis=1)) * 100

    def _process(self, chunk: list, cfg: dict):
        import numpy as np
        self._ensure_model(cfg)            # 初回のダウンロード・読み込みは GPU を握らずに行う
        items = self._read_images(chunk, _letterbox)
        gated = False
        if self._model[2] != "cpu":
            if GPU_GATE.llm_holds():
                self.state["current"] = "LLM の応答待ち (GPU を空けて待機中)"
            GPU_GATE.begin_image(lambda: False)
            gated = True
        try:
            with self._model_lock:
                self._to_device()
                model, proc, dev, torch, _ = self._model
                text_key = _score_text_key(cfg)
                with self._lock:
                    if self._model_name != cfg["model"]:
                        self._data.clear()     # 別モデルの埋め込みとは比べられない
                        self._model_name = cfg["model"]
                        self._dirty = True
                    if self._aes_vec is None or self._text_key != text_key:
                        self._aes_vec = self._make_aes_vec(cfg)
                    if self._text_key != text_key and self._data:
                        # 判定の文が変わった: 埋め込みはそのままで aes だけ計算し直す
                        keys = list(self._data)
                        embs = np.stack([self._data[k]["emb"] for k in keys])
                        for k, a in zip(keys, self._aes(embs, self._aes_vec)):
                            self._data[k]["aes"] = float(a)
                        self._dirty = True
                    self._text_key = text_key
                if items:
                    with torch.no_grad():
                        px = proc(images=[x[2] for x in items], return_tensors="pt")["pixel_values"]
                        f = model.get_image_features(pixel_values=px.to(model.device, dtype=model.dtype)).float()
                        embs = torch.nn.functional.normalize(f, dim=-1).cpu().numpy()
                    prompts = [x[3] for x in items]
                    fids = [None] * len(items)
                    idx = [i for i, t in enumerate(prompts) if t]
                    if idx:
                        temb = self._text_emb([prompts[i] for i in idx])
                        for j, i in enumerate(idx):
                            fids[i] = float(embs[i] @ temb[j]) * 100
                    aes = self._aes(embs, self._aes_vec)
                    with self._lock:
                        for (key, m, _, _), e, a, fd in zip(items, embs, aes, fids):
                            self._data[key] = {"m": m, "aes": float(a), "fid": fd,
                                               "emb": e.astype(np.float16)}
                        self._dirty = True
        finally:
            if gated:
                GPU_GATE.end_image()
        # LLM が待っていれば、次のチャンクまでの間に VRAM を空ける (llm() 側の free_vram でも降ろす)
        if GPU_GATE.llm_holds():
            self.offload_gpu()

    # ---- 似た画像のまとめ
    def groups(self, keys: list, threshold: float) -> dict:
        """keys (表示中の画像) を似たものどうしでまとめる。aes の高い順に見て、既存の代表と
        threshold 以上似ていればそのグループに入れ、どれとも似ていなければ新しい代表にする"""
        import numpy as np
        with self._lock:
            self._load()
            have = [k for k in keys if k in self._data]
            missing = [k for k in keys if k not in self._data]
            have.sort(key=lambda k: -self._data[k]["aes"])
            embs = (np.stack([self._data[k]["emb"] for k in have]).astype(np.float32)
                    if have else np.zeros((0, 1), dtype=np.float32))
        reps, members = [], []
        rep_mat = np.empty_like(embs)          # 代表の埋め込みを上から詰めていく (毎回 stack し直さない)
        for i, k in enumerate(have):
            if reps:
                sims = rep_mat[:len(reps)] @ embs[i]
                j = int(sims.argmax())
                if sims[j] >= threshold:
                    members[j].append(k)
                    continue
            rep_mat[len(reps)] = embs[i]
            reps.append(k)
            members.append([k])
        groups = [{"rep": r, "members": ms} for r, ms in zip(reps, members)]
        groups += [{"rep": k, "members": [k], "unscored": True} for k in missing]
        return {"groups": groups, "missing": len(missing)}


SCORER = ImageScorer()
GPU_GATE.add_vram_hook(SCORER.offload_gpu)


def _gallery_keys(items) -> list:
    return [f"{it.get('src') or 'output'}:{it['path']}" for it in (items or []) if it.get("path")]


@app.post("/api/scores/analyze")
def api_scores_analyze(body: dict = Body(default={})):
    """{items: [{src, path}]} の画像 (省略時はギャラリーの全画像) のうち、未計算・更新された分を計算キューに積む。
    force: true なら計算済みも計算し直す"""
    if body.get("items") is not None:
        keys = _gallery_keys(body["items"])
    else:
        ensure_gallery_index()
        keys = list(_GAL_INDEX)
    n = SCORER.enqueue(keys, bool(body.get("force")))
    return {"queued": n, "status": SCORER.status()}


@app.get("/api/scores/status")
def api_scores_status():
    return SCORER.status()


@app.post("/api/scores/cancel")
def api_scores_cancel():
    return {"cancelled": SCORER.cancel(), "status": SCORER.status()}


@app.post("/api/scores/groups")
def api_scores_groups(body: dict = Body(...)):
    """{items: [{src, path}], threshold?} → {groups: [{rep, members[]}], missing}。キーは "src:path"。
    未計算の画像はそれぞれ1枚のグループ (unscored) にする"""
    cfg = scoring_cfg()
    th = float(body.get("threshold") or cfg["similarThreshold"])
    return SCORER.groups(_gallery_keys(body.get("items")), max(0.5, min(th, 0.999)))


# ---------------------------------------------------------------- 狙ったタグが出たかの確認 (Issue #3)
# 生成画像を WD14 タガー (ONNX、CPU で動かすので GPU を取り合わない) にかけ、プロンプトに書いたタグが絵に出ているかを確かめる。
# 確かめられるのはタガーの語彙 (selected_tags.csv) にある一般タグ・キャラタグだけ (品質タグ・レーティング・語彙に無いものは数えない)。
# 実体は output/.image_tags.json (キー → mtime / 推定確率 >= TAGCHECK_KEEP_PROB のタグ)。しきい値を変えても計算し直さずに済む
TAG_CHECK_FILE = OUTPUT_DIR / ".image_tags.json"
TAGCHECK_KEEP_PROB = 0.1
TAGGER_DEFAULTS = {
    "repo": "SmilingWolf/wd-eva02-large-tagger-v3",   # modelDir が空ならこれを HF キャッシュから使う (無ければダウンロード、約 1.2GB)
    "modelDir": "",              # model.onnx と selected_tags.csv があるフォルダ (WebUI の tagger 拡張が落としたものなど)
    "threshold": 0.35,           # 一般タグを「出た」とみなす確率
    "characterThreshold": 0.85,  # キャラタグ
    "ignore": [],                # 確かめないタグ (絵に出なくてよいもの)
    "auto": False,               # true: 生成した画像をすぐ確かめる
    "batchSize": 8,
    "threads": 0,                # CPU スレッド数 (0 = コア数の半分。画像生成やサーバーの応答を邪魔しないため)
    "idleUnloadSec": 300,
}


def tagger_cfg(settings: dict = None) -> dict:
    settings = settings if settings is not None else load_settings()
    return {**TAGGER_DEFAULTS, **(settings.get("tagger") or {})}


class TagChecker(BackgroundAnalyzer):
    """self._data の値は {"m": mtime_ns, "p": {語彙のタグ名: 確率}}。self._vocab は語彙のタグ名 -> カテゴリ (0 一般 / 4 キャラ / 9 レーティング)"""

    label = "tagcheck"

    def __init__(self):
        super().__init__()
        self._vocab: dict = {}
        self._vocab_loose: dict = {}
        self._model_name = ""

    def _cfg(self, settings: dict = None) -> dict:
        return tagger_cfg(settings)

    # ---- キャッシュ (output/.image_tags.json)。語彙も入れておき、モデルを読まずに照合できるようにする
    def _load_file(self, cfg: dict):
        raw = json.loads(TAG_CHECK_FILE.read_text(encoding="utf-8"))
        self._model_name = raw.get("model", "")
        self._set_vocab(raw.get("vocab") or {})
        self._data.update(raw.get("data") or {})

    def _save_file(self):
        tmp = TAG_CHECK_FILE.with_name(TAG_CHECK_FILE.name + ".tmp")
        tmp.write_text(json.dumps({"model": self._model_name, "vocab": self._vocab, "data": self._data},
                                  ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, TAG_CHECK_FILE)

    def _set_vocab(self, vocab: dict):
        self._vocab = vocab
        self._vocab_loose = {tag_loose_key(n): n for n in vocab}

    # ---- モデル (onnxruntime、CPU)
    def _model_files(self, cfg: dict):
        d = (cfg.get("modelDir") or "").strip()
        if d:
            onnx, tags = Path(d) / "model.onnx", Path(d) / "selected_tags.csv"
            if not onnx.exists() or not tags.exists():
                raise RuntimeError(f"tagger.modelDir に model.onnx / selected_tags.csv がありません: {d}")
            return onnx, tags, d
        from huggingface_hub import hf_hub_download
        self.state["current"] = f"モデルを用意しています: {cfg['repo']} (初回はダウンロード)"
        return (Path(hf_hub_download(cfg["repo"], "model.onnx")),
                Path(hf_hub_download(cfg["repo"], "selected_tags.csv")), cfg["repo"])

    def _ensure_model(self, cfg: dict):
        onnx, tags, name = self._model_files(cfg)
        if self._model and self._model[3] == name:
            return self._model
        import onnxruntime as ort
        self.state["current"] = f"モデル読み込み中: {name}"
        so = ort.SessionOptions()
        so.intra_op_num_threads = int(cfg.get("threads") or 0) or max(1, (os.cpu_count() or 2) // 2)
        sess = ort.InferenceSession(str(onnx), so, providers=["CPUExecutionProvider"])
        with open(tags, encoding="utf-8", newline="") as f:
            rows = [(r["name"], int(r["category"])) for r in csv.DictReader(f)]
        size = int(sess.get_inputs()[0].shape[1])
        with self._lock:
            if self._model_name and self._model_name != name:
                self._data.clear()           # 別モデルの確率は混ぜない
                self._dirty = True
            self._model_name = name
            self._set_vocab(dict(rows))
        self._model = (sess, [r[0] for r in rows], size, name)
        self.state.update(modelLoaded=True, device="cpu")
        return self._model

    @staticmethod
    def _prep(img, size: int):
        """WD14 の入力: 白で正方形に余白付け → size×size、BGR、0-255 の float32 (NHWC)"""
        import numpy as np
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        bg.alpha_composite(img)
        img = bg.convert("RGB")
        side = max(img.size)
        sq = Image.new("RGB", (side, side), (255, 255, 255))
        sq.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
        return np.asarray(sq.resize((size, size), Image.BICUBIC), dtype=np.float32)[:, :, ::-1]

    def _process(self, chunk: list, cfg: dict):
        import numpy as np
        sess, names, size, _ = self._ensure_model(cfg)
        items = self._read_images(chunk, lambda im: self._prep(im, size))
        if not items:
            return
        x = np.ascontiguousarray(np.stack([it[2] for it in items]))
        probs = sess.run(None, {sess.get_inputs()[0].name: x})[0]
        with self._lock:
            for (key, m, _, _), p in zip(items, probs):
                idx = np.nonzero(p >= TAGCHECK_KEEP_PROB)[0]
                self._data[key] = {"m": m, "p": {names[i]: round(float(p[i]), 3) for i in idx}}
            self._dirty = True

    # ---- 照合
    def _vocab_name(self, tag: str, index: dict):
        """プロンプトのタグ (extract_tags の形: 空白区切り・小文字) → 語彙のタグ名 (無ければ None)。
        辞書の別名・表記ゆれは正式名に寄せてから引く (例: white hair flower は語彙に無いので数えない)"""
        k = tag_loose_key(tag)
        canon = index["loose"].get(k) if index else None
        for cand in ((tag_loose_key(canon),) if canon else ()) + (k,):
            name = self._vocab_loose.get(cand)
            if name:
                return name
        return None

    def check_all(self, tags_by_key: dict, mtimes: dict, settings: dict = None) -> dict:
        """{key: プロンプトのタグ配列} → {key: [確かめた数, [[出なかったタグ, 確率], ...]]} (未計算・古いものは入れない)"""
        cfg = self._cfg(settings)
        th, th_char = float(cfg["threshold"]), float(cfg["characterThreshold"])
        ignore = {tag_loose_key(t.replace(" ", "_").lower()) for t in cfg.get("ignore") or []}
        index = tag_index() if TAGS else None
        out, cache = {}, {}
        with self._lock:
            self._load(cfg)
            for key, tags in tags_by_key.items():
                e = self._data.get(key)
                if not e or e["m"] != mtimes.get(key):
                    continue
                p = e["p"]
                checked, missed = 0, []
                for t in tags:
                    if t not in cache:
                        cache[t] = self._vocab_name(t.replace(" ", "_"), index)
                    name = cache[t]
                    if not name or tag_loose_key(name) in ignore:
                        continue
                    cat = self._vocab.get(name, 0)
                    if cat == 9:                       # general / sensitive / questionable / explicit
                        continue
                    checked += 1
                    prob = p.get(name, 0.0)
                    if prob < (th_char if cat == 4 else th):
                        missed.append([name.replace("_", " "), prob])
                out[key] = [checked, missed]
        return out

    def detected(self, key: str, settings: dict = None) -> list:
        """1枚の推定タグ (しきい値以上、確率の高い順) [[タグ, 確率, カテゴリ], ...]"""
        cfg = self._cfg(settings)
        with self._lock:
            self._load(cfg)
            e = self._data.get(key)
            if not e:
                return []
            rows = []
            for name, prob in e["p"].items():
                cat = self._vocab.get(name, 0)
                if cat != 9 and prob >= (cfg["characterThreshold"] if cat == 4 else cfg["threshold"]):
                    rows.append([name.replace("_", " "), prob, cat])
            return sorted(rows, key=lambda r: -r[1])


TAGCHECK = TagChecker()


@app.post("/api/tagcheck/analyze")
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


@app.get("/api/tagcheck/status")
def api_tagcheck_status():
    return TAGCHECK.status()


@app.post("/api/tagcheck/cancel")
def api_tagcheck_cancel():
    return {"cancelled": TAGCHECK.cancel(), "status": TAGCHECK.status()}


@app.get("/api/tagcheck/image")
def api_tagcheck_image(path: str, src: str = "output"):
    """1枚の推定タグ (🔍 の画面用)。{detected: [[タグ, 確率, カテゴリ]], check: [確かめた数, 出なかったタグ]}"""
    key = f"{src or 'output'}:{path}"
    with _GAL_INDEX_LOCK:
        e = dict(_GAL_INDEX.get(key) or {})
    chk = TAGCHECK.check_all({key: e.get("tags", [])}, {key: e.get("m")}).get(key)
    return {"detected": TAGCHECK.detected(key), "check": chk}


@app.post("/api/plan")
def api_plan(body: dict = Body(...)):
    recipe = body.get("recipe")
    if not isinstance(recipe, dict):
        raise HTTPException(400, "recipe が必要です")
    settings = load_settings()
    characters = read_data("characters")["characters"]
    situ_data = read_data("situations")
    situations = situ_data["situations"]
    # 未登録のシチュ (LLM の下書きなど) を body.situations で渡すと、同じ id の登録済みより優先して使う
    extra = [s for s in (body.get("situations") or []) if isinstance(s, dict) and s.get("id")]
    if extra:
        ids = {s["id"] for s in extra}
        situations = extra + [s for s in situations if s.get("id") not in ids]
    faces = read_data("faces")["faces"]
    jobs = resolve_jobs(recipe, settings, characters, situations, faces, "full", None,
                        tag_prompts=situ_data.get("tagPrompts"), tag_negatives=situ_data.get("tagNegatives"))
    if body.get("format") == "json":
        return {"jobs": jobs}
    lines = []
    for j in jobs:
        seed = j["seed"] if j["seed"] >= 0 else "random"
        lines.append(f"===== {j['folder']}\\{j['file']}  [{j['width']}x{j['height']}]  seed={seed}")
        lines.append(j["prompt"])
        lines.append("")
    return PlainTextResponse("\n".join(lines))


@app.post("/api/generate-free")
def api_generate_free(body: dict = Body(...)):
    with JOB_LOCK:
        # レシピ側と共通のキューに積む。停止要求後〜ワーカー終了までの間に積むと
        # 破棄されてしまうのでその間だけは待ってもらう
        if JOB["running"] and JOB["stop"]:
            raise HTTPException(409, "停止処理中です。少し待ってからもう一度追加してください")
        prompt = (body.get("prompt") or "").strip()
        if not prompt:
            raise HTTPException(400, "prompt が必要です")
        settings = settings_with_model(load_settings(), body)
        neg_name = body.get("negative") or settings.get("defaultNegative", "")
        negative = settings.get("negativePresets", {}).get(neg_name, neg_name)
        default_size = next(iter(settings["sizes"].values()))
        size_key = body.get("size") or next(iter(settings["sizes"]))
        size = settings["sizes"].get(size_key, default_size)
        if body.get("width") and body.get("height"):
            # 「Hires で作り直す」など、元画像のサイズをプリセットに無くてもそのまま使う
            size = {"width": max(64, min(int(body["width"]), 4096)),
                    "height": max(64, min(int(body["height"]), 4096))}
            size_key = f"{size['width']}x{size['height']}"
        seed_val = int(body.get("seed", -1) if body.get("seed") is not None else -1)
        count = max(1, min(int(body.get("count", 1)), 50))
        steps_override = None
        if body.get("steps") is not None:
            steps_override = max(1, min(int(body["steps"]), 150))
        date_str = time.strftime("%Y%m%d")
        jobs = []
        # situId は結果カードのラベルにしか使わないので、キューのどの項目由来か分かるようにする
        card_id = prompt.replace("\n", " ")[:24] or "free"
        for i in range(count):
            seed = seed_val + i if seed_val >= 0 else -1
            plan_file = (f"{make_file_stem(date_str, time.strftime('%H%M%S'), seed)}.png"
                         if seed >= 0 else f"{date_str}_random.png")
            jobs.append({
                "step": 1, "nn": "01", "situId": card_id, "seq": i + 1,
                "width": size["width"], "height": size["height"],
                "prompt": prompt, "negative": negative,
                "seed": seed, "steps": steps_override,
                "file": plan_file,
                "folder": date_str,
            })
        recipe = {
            "title": "_free",
            "spectrum": bool(body.get("spectrum", True)),
            "hiresFix": bool(body.get("hiresFix", False)),
            # 同時生成枚数 (comfyui のみ有効)。枚数を超える値は意味がないので丸める
            "batchSize": max(1, min(int(body.get("batchSize") or 1), count, 8)),
        }

        global GEN_SEQ
        GEN_SEQ += 1
        head = prompt.replace("\n", " ")[:40]
        seed_txt = str(seed_val) if seed_val >= 0 else "random"
        # seed 指定時はバッチにまとめない (run_generation の batchable 参照) ので表示もしない
        batch_txt = (f" batch{recipe['batchSize']}"
                     if recipe["batchSize"] > 1 and seed_val < 0 and settings.get("backend") == "comfyui" else "")
        label = f"{head} [{size_key} x{count}{batch_txt} seed={seed_txt}]"
        entry = {"id": GEN_SEQ, "label": label, "recipe": recipe,
                 "settings": settings, "jobs": jobs, "mode": "free", "resume": False, "to_test": False}
        job_result_new(entry)

        if not JOB["running"]:
            # アイドルからの開始。ここで進捗をリセットしワーカーを起動する
            JOB.update(running=True, mode="free", title="_free", done=0, total=0,
                       current="", label="", eta_sec=None, error="", images=[],
                       stop=False, stopped=False, toTest=False, queue=[])
            GEN_QUEUE.append(entry)
            JOB["queue"].append({"id": entry["id"], "label": label, "count": len(jobs)})
            JOB["total"] += len(jobs)
            threading.Thread(target=queue_worker, daemon=True).start()
        else:
            GEN_QUEUE.append(entry)
            JOB["queue"].append({"id": entry["id"], "label": label, "count": len(jobs)})
            JOB["total"] += len(jobs)
        return {"ok": True, "id": entry["id"], "queued": len(JOB["queue"]),
                "total": JOB["total"]}


def queue_worker():
    """GEN_QUEUE を先頭から順に消化する（レシピ/フリー共通）。JOB["running"] の管理はこちらが持つ"""
    while True:
        with JOB_LOCK:
            if JOB["stop"] or not GEN_QUEUE:
                job_results_cancel(GEN_QUEUE)
                GEN_QUEUE.clear()
                JOB.update(running=False, current="", label="", eta_sec=None, queue=[], entry_id=None)
                return
            entry = GEN_QUEUE.pop(0)
            JOB["entry_id"] = entry["id"]
            job_result_set(entry["id"], status="running")
            JOB["queue"] = [q for q in JOB["queue"] if q["id"] != entry["id"]]
            JOB["label"] = entry["label"]
            JOB["mode"] = entry["mode"]
            JOB["title"] = entry["recipe"].get("title", "")
            JOB["toTest"] = entry["to_test"]
        run_generation(entry["recipe"], entry["settings"], entry["jobs"],
                       entry["mode"], entry["resume"], entry["to_test"], finalize=False)
        r = JOB_RESULTS.get(entry["id"]) or {}
        job_result_set(entry["id"], status="stopped" if JOB["stop"] else ("error" if r.get("error") else "done"))


@app.get("/api/queue/{item_id}")
def api_queue_get(item_id: int):
    """キュー項目1件の状態と生成済み画像 (JOB_RESULTS。サーバー再起動で消える)"""
    r = JOB_RESULTS.get(item_id)
    if not r:
        raise HTTPException(404, f"キュー項目 {item_id} の記録がありません (サーバー再起動で消えます)")
    return r


@app.delete("/api/queue/{item_id}")
def api_queue_delete(item_id: int):
    """待機中のキュー項目を1件取り消す (実行中の項目は対象外)"""
    with JOB_LOCK:
        hit = next((e for e in GEN_QUEUE if e["id"] == item_id), None)
        if not hit:
            return {"ok": False}
        GEN_QUEUE.remove(hit)
        job_results_cancel([hit])
        JOB["queue"] = [q for q in JOB["queue"] if q["id"] != item_id]
        JOB["total"] = max(JOB["done"], JOB["total"] - len(hit["jobs"]))
        return {"ok": True, "queued": len(JOB["queue"]), "total": JOB["total"]}


# ---------------------------------------------------------------- ローカルLLM (Strata 等の OpenAI 互換 API)
# 自然文の依頼 → LLM → JSON の下書き → 正規化して GUI に返す。登録 (data/*.json への保存) は GUI 側で人が確認してから行う。
# 種類 (character / outfit / situation) ごとの差分は LLM_KINDS に集約。refine (既存の改良) もここに足せば増やせる。
# プロンプト本文は data/<settings.llm.promptDir>/<kind>.md の "## system" / "## create" / "## refine" 節 ({{変数}} を置換)。
class LlmError(RuntimeError):
    pass


# テンプレートに関係なく system の末尾に必ず付ける規則
LLM_FIXED_RULES = (
    "Output exactly one JSON object that matches the given schema, with no extra text.\n"
    "Every string value must start and end with a double quote, e.g. \"note\": \"text\". Do not use backslashes.\n"
)

# 正規化時に除外するタグ (語単位で判定)。LLM 出力専用で、ネガティブプロンプトとは無関係
LLM_BLOCKED_WORDS = {
}


SECRETS_FILE = DATA_DIR / "secrets.json"   # API キー置き場 (git 管理外、/api/data からは読めない)
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
LLM_PROVIDERS = ("local", "openrouter")


def read_secrets() -> dict:
    try:
        return json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def llm_effective_cfg(settings: dict, provider: str = None) -> dict:
    """settings.llm からプロバイダ別の接続設定を組み立てる。
    local = settings.llm 直下 (Strata など)。openrouter = settings.llm.openrouter で上書き
    (temperature / maxTokens / timeoutSec は未指定なら直下の値を引き継ぐ)。
    OpenRouter の API キーは llm.openrouter.apiKey > 環境変数 OPENROUTER_API_KEY > data/secrets.json の openrouterApiKey"""
    llm = settings.get("llm") or {}
    prov = provider or llm.get("provider") or "local"
    if prov not in LLM_PROVIDERS:
        raise LlmError(f"不明な LLM プロバイダ: {prov}")
    if prov == "local":
        cfg = {k: v for k, v in llm.items() if k != "openrouter"}
    else:
        orc = llm.get("openrouter") or {}
        cfg = {k: llm[k] for k in ("temperature", "maxTokens", "timeoutSec") if k in llm}
        cfg.update({k: v for k, v in orc.items() if v not in (None, "")})
        cfg.setdefault("baseUrl", OPENROUTER_BASE_URL)
        cfg["apiKey"] = (orc.get("apiKey") or os.environ.get("OPENROUTER_API_KEY")
                         or read_secrets().get("openrouterApiKey") or "")
    cfg["provider"] = prov
    return cfg


class LlmClient:
    """OpenAI 互換 chat/completions の薄いクライアント (API 仕様差はここだけ直す)"""

    def __init__(self, cfg: dict):
        self.provider = cfg.get("provider") or "local"
        self.remote = self.provider != "local"
        self.base = (cfg.get("baseUrl") or "http://127.0.0.1:8080/v1").rstrip("/")
        self.model = cfg.get("model") or ""
        self.headers = {"Authorization": f"Bearer {cfg['apiKey']}"} if cfg.get("apiKey") else {}
        if self.provider == "openrouter":
            self.headers["X-Title"] = "SituationEditor"
        self.timeout = float(cfg.get("timeoutSec", 300))
        self.temperature = cfg.get("temperature", 0.7)
        self.max_tokens = int(cfg.get("maxTokens", 1500))
        # 推論モデルの思考量 (Strata: none / low / medium / high / xhigh)。空なら送らずサーバー既定。
        # OpenRouter はモデルによって知らない引数で 400 になるのでローカルだけ
        eff = str(cfg.get("reasoningEffort") or "").strip()
        self.reasoning_effort = eff if eff and not self.remote else ""
        # 思考トークンの上限 (Strata の reasoning_budget_tokens)。effort はプロンプトに「短く考えて」と足すだけで
        # 長い依頼では守られないため、上限で確実に打ち切る。未指定なら Strata は max_tokens の 3/4 まで考える
        try:
            budget = int(cfg.get("reasoningBudget") or 0)
        except (TypeError, ValueError):
            budget = 0
        self.reasoning_budget = budget if budget > 0 and not self.remote else 0

    def _gen_params(self) -> dict:
        p = {"temperature": self.temperature, "max_tokens": self.max_tokens}
        if self.reasoning_effort:
            p["reasoning_effort"] = self.reasoning_effort
        if self.reasoning_budget and self.reasoning_effort not in ("none", "off"):
            p["reasoning_budget_tokens"] = self.reasoning_budget
        return p

    def _request(self, method, path, timeout, **kw):
        try:
            return requests.request(method, self.base + path, headers=self.headers, timeout=timeout, **kw)
        except requests.ConnectionError:
            hint = "ネットワークを確認してください" if self.remote else "Strata が起動しているか確認してください"
            raise LlmError(f"LLM サーバーに接続できません ({self.base})。{hint}")
        except requests.Timeout:
            raise LlmError(f"LLM の応答がタイムアウトしました ({timeout:.0f}秒)")

    @staticmethod
    def _error_text(r):
        try:
            err = r.json().get("error")
            if isinstance(err, dict):
                return err.get("message") or json.dumps(err, ensure_ascii=False)
            if err:
                return str(err)
        except Exception:
            pass
        return r.text[:300]

    def models(self) -> list:
        r = self._request("GET", "/models", 10)
        if r.status_code >= 400:
            raise LlmError(f"LLM {r.status_code}: {self._error_text(r)}")
        return [m.get("id") for m in (r.json().get("data") or []) if m.get("id")]

    def check_key(self) -> dict:
        """OpenRouter の API キーを確かめる (/models はキー無しでも通るため)。戻り値は /key の data"""
        if not self.headers.get("Authorization"):
            raise LlmError("OpenRouter の API キーがありません (data/secrets.json の openrouterApiKey か環境変数 OPENROUTER_API_KEY)")
        r = self._request("GET", "/key", 10)
        if r.status_code >= 400:
            raise LlmError(f"OpenRouter {r.status_code}: {self._error_text(r)}")
        return r.json().get("data") or {}

    def resolve_model(self) -> str:
        """送信に使うモデル名。ローカルで未指定なら読み込まれている先頭のモデル"""
        if self.model:
            return self.model
        if self.remote:
            raise LlmError("OpenRouter のモデルが未指定です (設定タブの llm.openrouter.model か、LLM作成タブのモデル選択)")
        ids = self.models()
        if not ids:
            raise LlmError("LLM にモデルが読み込まれていません")
        self.model = ids[0]
        return self.model

    def chat_stream(self, messages: list, model: str):
        """自由会話を stream で問い合わせる。("text" | "think", 断片) を順に返し、最後に ("finish", 終了理由)。
        think は reasoning_content / reasoning で返す推論モデルの思考 (本文中の <think> は GUI 側で分ける)"""
        body = {"model": model, "messages": messages, "stream": True, **self._gen_params()}
        try:
            r = requests.post(self.base + "/chat/completions", headers=self.headers, json=body,
                              stream=True, timeout=(10, self.timeout))
        except requests.ConnectionError:
            hint = "ネットワークを確認してください" if self.remote else "Strata が起動しているか確認してください"
            raise LlmError(f"LLM サーバーに接続できません ({self.base})。{hint}")
        except requests.Timeout:
            raise LlmError(f"LLM の応答がタイムアウトしました ({self.timeout:.0f}秒)")
        with r:
            if r.status_code >= 400:
                raise LlmError(f"LLM {r.status_code}: {self._error_text(r)}")
            finish = ""
            try:
                for line in r.iter_lines(decode_unicode=False):
                    line = line.decode("utf-8", "replace").strip() if line else ""
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except ValueError:
                        continue
                    if obj.get("error"):
                        err = obj["error"]
                        raise LlmError("LLM: " + (err.get("message") if isinstance(err, dict) else str(err)))
                    ch = (obj.get("choices") or [{}])[0]
                    delta = ch.get("delta") or {}
                    think = delta.get("reasoning_content") or delta.get("reasoning")
                    if think:
                        yield "think", think
                    if delta.get("content"):
                        yield "text", delta["content"]
                    finish = ch.get("finish_reason") or finish
            except requests.RequestException as e:
                raise LlmError(f"LLM の応答が途中で切れました: {e}")
            yield "finish", finish

    def chat_json(self, messages: list, name: str, schema: dict):
        """JSON Schema で形を固定して1回問い合わせる。戻り値は (dict, 生の返答文字列, モデル名)"""
        model = self.resolve_model()
        body = {
            "model": model, "messages": messages, "stream": False, **self._gen_params(),
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": name, "schema": schema, "strict": True}},
        }
        r = self._request("POST", "/chat/completions", self.timeout, json=body)
        if r.status_code == 400 and ("response_format" in r.text or self.remote):
            # json_schema 非対応のサーバー向け: json_object で再試行 (形はプロンプトと正規化で担保)
            body["response_format"] = {"type": "json_object"}
            r = self._request("POST", "/chat/completions", self.timeout, json=body)
        if r.status_code >= 400 and ("valid JSON" in r.text or (self.remote and r.status_code == 400)):
            # Strata は生成を文法で縛らず事後に検証するだけなので、モデルが値の開き引用符を落とす
            # ("note":説明文") と 502 になり生の返答も返らない。検証なしで取り直して parse_llm_json で修復する
            print(f"[llm] {self._error_text(r)} → 検証なしで再試行", flush=True)
            body.pop("response_format", None)
            body["messages"] = _with_schema_directive(messages, schema)
            r = self._request("POST", "/chat/completions", self.timeout, json=body)
        if r.status_code >= 400:
            raise LlmError(f"LLM {r.status_code}: {self._error_text(r)}")
        data = r.json()
        try:
            content = data["choices"][0]["message"].get("content") or ""
        except (KeyError, IndexError, TypeError):
            raise LlmError("LLM の返答に choices[0].message がありません")
        return parse_llm_json(content), content, data.get("model") or model


def _with_schema_directive(messages: list, schema: dict) -> list:
    """response_format を使わないとき、スキーマを system に書き足す"""
    directive = ("Return exactly one JSON object matching the JSON Schema below. "
                 "No Markdown, code fences or text outside the JSON.\nJSON Schema:\n"
                 + json.dumps(schema, ensure_ascii=False, separators=(",", ":")))
    out = [dict(m) for m in messages]
    if out and out[0].get("role") == "system":
        out[0]["content"] = (out[0].get("content") or "") + "\n\n" + directive
    else:
        out.insert(0, {"role": "system", "content": directive})
    return out


def repair_llm_json(s: str) -> str:
    """ローカルLLMがよく出す崩れを直す: 値の開き引用符の欠落 ("note":説明") と不正なエスケープ (\\( など)"""
    # "key": の直後が JSON の値の始まりでない (日本語などの文字) なら開き引用符を補う
    s = re.sub(r'("(?:[^"\\\n]|\\.)*"[ \t]*:[ \t]*)(?=[^\s"\[\{\-0-9tfn])', r'\1"', s)
    # JSON のエスケープにならないバックスラッシュは文字として残す (\\ の組は消費して保持)
    return re.sub(r'\\\\|\\(?!["\\/bfnrtu])', lambda m: m.group(0) if m.group(0) == "\\\\" else "\\\\", s)


def parse_llm_json(text: str) -> dict:
    """返答から JSON オブジェクトを取り出す (思考タグ・コードフェンス・前後の文は無視、軽い崩れは修復)"""
    s = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s).strip()
    cands = [s, s[s.find("{"):s.rfind("}") + 1] if "{" in s else ""]
    for cand in cands + [repair_llm_json(c) for c in cands if c]:
        if not cand:
            continue
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    raise LlmError("LLM の返答を JSON として読めませんでした: " + (text or "")[:200])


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


@app.get("/api/tags/fixes")
def api_tags_fixes():
    return {"fixes": read_tag_fixes()}


@app.post("/api/tags/fixes")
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


@app.get("/api/llm/template/{kind}")
def api_llm_template(kind: str):
    """data/llm/<kind>.md の節と変数の説明 (システムプロンプトを登録するときの下敷き)"""
    if kind not in LLM_KINDS:
        raise HTTPException(400, f"不明な kind: {kind}")
    settings = load_settings()
    return {"sections": llm_load_template(settings, kind), "help": llm_template_help(settings, kind)}


@app.get("/api/llm/models")
def api_llm_models(provider: str = None):
    try:
        cfg = llm_effective_cfg(load_settings(), provider)
        client = LlmClient(cfg)
        key = client.check_key() if cfg["provider"] == "openrouter" else None
        ids = sorted(client.models()) if client.remote else client.models()
    except LlmError as e:
        raise HTTPException(502, str(e))
    out = {"ok": True, "provider": cfg["provider"], "baseUrl": client.base, "model": cfg.get("model", ""), "models": ids}
    if key is not None:
        out["usage"] = key.get("usage")
        out["limitRemaining"] = key.get("limit_remaining")
    return out


@app.post("/api/llm/generate")
def api_llm_generate(body: dict = Body(...)):
    kind = body.get("kind")
    spec = LLM_KINDS.get(kind)
    if not spec:
        raise HTTPException(400, f"不明な kind: {kind}")
    mode = body.get("mode") or "create"
    settings = load_settings()
    try:
        cfg = llm_effective_cfg(settings, body.get("provider"))
    except LlmError as e:
        raise HTTPException(400, str(e))
    if body.get("model"):
        cfg["model"] = body["model"]
    inp = body.get("input") or {}
    ctx = llm_context()
    tmpl = llm_load_template(settings, kind)
    if mode not in tmpl or "system" not in tmpl:
        raise HTTPException(400, f"{kind}.md に「## system」と「## {mode}」の節が必要です")
    vars = spec["vars"](inp, body.get("existing"), ctx, settings)
    # 登録したシステムプロンプト (GUI が本文ごと送る)。空ならテンプレートの "## system"
    system = body.get("system") if isinstance(body.get("system"), dict) else {}
    system_text = str(system.get("text") or "").strip() or tmpl["system"]
    messages = [
        {"role": "system", "content": llm_render(system_text, vars) + "\n\n" + LLM_FIXED_RULES + llm_tag_fix_rules()},
        {"role": "user", "content": llm_render(tmpl[mode], vars)},
    ]
    try:
        llm_record_history(kind, mode, inp, system, cfg.get("provider", ""), cfg.get("model", ""))
    except OSError as e:
        print(f"[llm] 履歴を保存できません: {e}", flush=True)
    try:
        client = LlmClient(cfg)
        schema = spec["schema"](ctx, settings)
        if client.remote:
            # OpenRouter などリモートは GPU を使わないので画像生成と並行してよい
            obj, raw, model = client.chat_json(messages, kind, schema)
        else:
            # 画像生成と GPU を取り合うと両方が極端に遅くなるので、実行中の画像ジョブが終わるのを待ってから投げる
            with GPU_GATE.llm():
                obj, raw, model = client.chat_json(messages, kind, schema)
    except LlmError as e:
        raise HTTPException(502, str(e))
    warnings = []
    draft = spec["normalize"](obj, inp, ctx, settings, warnings)
    return {"draft": draft, "warnings": warnings, "raw": raw, "model": model}


class ClosingStreamingResponse(StreamingResponse):
    """クライアントが切断したら body_iterator を必ず閉じる StreamingResponse。
    Starlette は切断で送信タスクを止めるだけで、yield で止まったジェネレーターは GC まで閉じない
    (チャットの ■ 停止のあとも GPU_GATE を握ったままになり、画像生成が再開しない)"""

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            aclose = getattr(self.body_iterator, "aclose", None)
            if aclose:
                await aclose()


@app.post("/api/llm/chat")
def api_llm_chat(body: dict = Body(...)):
    """💬 チャット (自由会話)。{messages: [{role, content}], system?, provider?, model?}
    → NDJSON のストリーム: {"wait": 文} (GPU 待ち) / {"model": 名} / {"text": 断片} / {"think": 断片}
    / 最後に {"done": true, "finish": 終了理由} か {"error": 文}。
    温度・最大トークン・思考量は settings.llm.chat の temperature / maxTokens / reasoningEffort / reasoningBudget で上書きできる (無ければ llm と同じ)"""
    settings = load_settings()
    try:
        cfg = llm_effective_cfg(settings, body.get("provider"))
    except LlmError as e:
        raise HTTPException(400, str(e))
    if body.get("model"):
        cfg["model"] = body["model"]
    cfg.update({k: v for k, v in ((settings.get("llm") or {}).get("chat") or {}).items()
                if k in ("temperature", "maxTokens", "timeoutSec", "reasoningEffort", "reasoningBudget") and v not in (None, "")})
    msgs = [{"role": m["role"], "content": str(m.get("content") or "")}
            for m in (body.get("messages") or [])
            if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
    if not msgs or msgs[-1]["role"] != "user":
        raise HTTPException(400, "messages の最後はユーザーの発言にしてください")
    system = str(body.get("system") or "").strip()
    if system:
        msgs.insert(0, {"role": "system", "content": system})
    client = LlmClient(cfg)

    def line(obj):
        return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")

    def stream():
        try:
            model = client.resolve_model()
            if client.remote:
                gate = nullcontext()
            else:
                # 画像生成と GPU を取り合うと両方が極端に遅くなるので、実行中の画像ジョブが終わるのを待つ
                if GPU_GATE.image_busy():
                    yield line({"wait": "画像生成の1ジョブが終わるのを待っています…"})
                gate = GPU_GATE.llm()
            with gate:
                yield line({"model": model})
                for kind, part in client.chat_stream(msgs, model):
                    if kind == "finish":
                        yield line({"done": True, "finish": part})
                    else:
                        yield line({kind: part})
        except LlmError as e:
            yield line({"error": str(e)})

    async def astream():
        # 同期ジェネレーターは Starlette に任せると切断時に閉じられない。ClosingStreamingResponse が
        # aclose したときに close して、LLM への接続と GPU_GATE を解放する
        it = stream()
        try:
            while True:
                chunk = await run_in_threadpool(next, it, None)
                if chunk is None:
                    break
                yield chunk
        finally:
            it.close()

    return ClosingStreamingResponse(astream(), media_type="application/x-ndjson")


_LLM_REQ_LOCK = threading.Lock()


@app.post("/api/llm/requests")
def api_llm_add_request(body: dict = Body(...)):
    """依頼行を llm_requests.json の先頭に1件足す (MCP から。GUI は保存前・タブ表示時にサーバー側で増えた行を取り込む)"""
    req = body.get("request")
    if not isinstance(req, dict) or req.get("kind") not in LLM_KINDS:
        raise HTTPException(400, "request {kind, input, ...} が必要です")
    with _LLM_REQ_LOCK:
        data = read_data("llm_requests")
        reqs = data.get("requests") or []
        req.setdefault("id", "r_" + hashlib.md5(f"{time.time()}{random.random()}".encode()).hexdigest()[:12])
        if any(r.get("id") == req["id"] for r in reqs):
            raise HTTPException(409, f"依頼 id {req['id']} は既にあります")
        reqs.insert(0, req)
        data["requests"] = reqs
        write_json(DATA_DIR / "llm_requests.json", data)
    return {"ok": True, "id": req["id"]}


@app.post("/api/tags/check")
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


# ---------------------------------------------------------------- 再起動 (GUI のボタン)
# start_editor.bat が「終了コード 3 なら python server.py をやり直す」ループで起動しているときだけ使える。
# uvicorn を止めて (処理中のリクエストは最大 3 秒待つ) 終了コード 3 で抜け、バッチが同じコンソールで起動し直す
RESTART_EXIT_CODE = 3
SERVER_STATE = {"uvicorn": None, "restart": False, "startedAt": time.time()}


@app.get("/api/ping")
def api_ping():
    return {"pid": os.getpid(), "startedAt": SERVER_STATE["startedAt"],
            "canRestart": os.environ.get("SITUATION_EDITOR_LAUNCHER") == "1"}


@app.post("/api/restart")
def api_restart(body: dict = Body(default={})):
    """{force?} → {ok}。生成の実行中・待機中、LLM の実行中は force が無ければ 409 (キューはメモリのみで消えるため)"""
    if os.environ.get("SITUATION_EDITOR_LAUNCHER") != "1" or SERVER_STATE["uvicorn"] is None:
        raise HTTPException(400, "start_editor.bat から起動したときだけ再起動できます")
    busy = []
    if JOB["running"]:
        busy.append(f"画像生成の実行中 ({JOB.get('label') or JOB.get('title') or ''})")
    if GEN_QUEUE:
        busy.append(f"生成キューの待機 {len(GEN_QUEUE)} 件")
    if GPU_GATE._llm > 0:
        busy.append("LLM の実行中")
    if busy and not body.get("force"):
        raise HTTPException(409, "、".join(busy))
    with JOB_LOCK:
        JOB["stop"] = True
        GEN_QUEUE.clear()
    SERVER_STATE["restart"] = True
    threading.Timer(0.3, lambda: setattr(SERVER_STATE["uvicorn"], "should_exit", True)).start()
    print("GUI から再起動を受け付けました")
    return {"ok": True}


# ---------------------------------------------------------------- 静的配信
@app.get("/")
def index():
    return FileResponse(ROOT / "index.html")


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


OUTPUT_DIR.mkdir(exist_ok=True)
app.mount("/output", StaticFiles(directory=OUTPUT_DIR), name="output")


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
    global TAGS
    restarted = "--restarted" in sys.argv
    print("タグ辞書を読み込み中...")
    TAGS = load_tags()
    print(f"  タグ {len(TAGS)} 件")
    try:
        base_port = int(load_settings().get("editorPort", 7861))
    except Exception:
        base_port = 7861
    if restarted:
        # 再起動では開いている画面がそのまま再接続するので、同じポートが空くのを少し待つ (ブラウザも開かない)
        for _ in range(20):
            try:
                port = find_free_port(base_port, 1)
                break
            except RuntimeError:
                time.sleep(0.5)
        else:
            port = find_free_port(base_port)
    else:
        port = find_free_port(base_port)
    if port != base_port:
        print(f"  ポート {base_port} は使用中のため {port} で起動します")
    if not restarted:
        threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{port}/")).start()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           timeout_graceful_shutdown=3))
    SERVER_STATE["uvicorn"] = server
    server.run()
    if SERVER_STATE["restart"]:
        print("再起動します...")
        sys.stdout.flush()
        os._exit(RESTART_EXIT_CODE)   # 生成・LLM のスレッドを待たずに抜ける (バッチが起動し直す)


if __name__ == "__main__":
    main()
