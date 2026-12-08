# -*- coding: utf-8 -*-
"""
シチュエーションエディター ローカルサーバー
  - editor.html の配信・データ/レシピのファイルIO
  - タグ補完API (a1111-sd-webui-tagcomplete の辞書を流用、日本語検索対応)
  - 生成エンジン (scripts/Invoke-Generate.ps1 と同一ロジック・出力互換)

起動: python server.py  (または start_editor.bat)
"""
import base64
import csv
import hashlib
import io
import json
import random
import re
import threading
import time
import webbrowser
from pathlib import Path

import requests
import uvicorn
from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from PIL.PngImagePlugin import PngInfo

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
RECIPES_DIR = ROOT / "recipes"
OUTPUT_DIR = ROOT / "output"
TAGS_DIR = Path(r"C:\sd-webui-forge-neo\extensions\a1111-sd-webui-tagcomplete\tags")

DATA_FILES = {"settings", "characters", "situations", "faces", "styles"}
BAD_NAME = re.compile(r'[\\/:*?"<>|]|^\.|^$')

app = FastAPI(title="SituationEditor")


@app.middleware("http")
async def no_cache(request, call_next):
    # テスト生成は同名ファイルに上書きするため、/output と editor.html はキャッシュさせない
    resp = await call_next(request)
    if (request.url.path.startswith("/output/") or request.url.path == "/"
            or request.url.path == "/api/gallery-file"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------------------------------------------------------------- ユーティリティ
def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def load_settings():
    return read_json(DATA_DIR / "settings.json")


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
                    entries.append((row[0], int(row[2]), aliases, jp_map.get(row[0], "")))
    entries.sort(key=lambda e: -e[1])
    return entries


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


# ---------------------------------------------------------------- ファイルIO API
@app.get("/api/data/{name}")
def get_data(name: str):
    if name not in DATA_FILES:
        raise HTTPException(404)
    return read_json(DATA_DIR / f"{name}.json")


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
                "width": size["width"], "height": size["height"],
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


def comfy_lora_names(cfg: dict, refresh=False) -> list:
    if _LORA_NAMES["list"] is None or refresh:
        url = cfg.get("comfyUrl", "http://127.0.0.1:8188").rstrip("/") + "/object_info/LoraLoader"
        r = requests.get(url, timeout=20)
        r.raise_for_status()
        _LORA_NAMES["list"] = r.json()["LoraLoader"]["input"]["required"]["lora_name"][0]
    return _LORA_NAMES["list"]


def comfy_resolve_lora(cfg: dict, name: str) -> str:
    """<lora:xxx:1> の xxx → ComfyUI の LoRA 名 (サブフォルダ込み)。拡張子・フォルダ違いは無視して照合"""
    def stem(s):
        return re.split(r"[\\/]", s)[-1].rsplit(".", 1)[0].lower()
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
    unet = next((x for x in wf.values() if x["class_type"] in ("UNETLoader", "CheckpointLoaderSimple")), {"inputs": {}})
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

            saved = []   # [(out_file, actual_seed)]
            if backend == "comfyui":
                use_hires = bool(recipe.get("hiresFix", settings.get("generation", {}).get("enable_hr", False)))
                results, actual_seed = comfy_render(j, settings, work_dir, folder, use_hires, len(group))
                if JOB["stop"] or results is None:
                    break
                for raw, infotext in results[:len(group)]:
                    out_file = make_out_file(folder, actual_seed)
                    save_png_bytes(out_file, raw, infotext)
                    saved.append((out_file, actual_seed))
            else:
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
                    break

                info = json.loads(resp.get("info") or "{}")
                actual_seed = info.get("seed") if info.get("seed") is not None else j["seed"]
                infotext = (info.get("infotexts") or [""])[0]
                LAST_REQUEST["infotext"] = infotext

                out_file = make_out_file(folder, actual_seed)
                save_png(out_file, resp["images"][0], infotext)
                saved.append((out_file, actual_seed))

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
                JOB["images"].append({"url": f"/output/{rel}", "seed": actual_seed,
                                      "label": f"{gj['nn']}-{gj['seq']} {gj['situId']}"})
            JOB["done"] += len(group) - len(saved)   # 返ってきた画像がバッチ数より少ない場合も進捗は進める
            if generated:
                avg = (time.time() - t0) / generated
                JOB["eta_sec"] = int(avg * (JOB["total"] - JOB["done"]))
    except Exception as e:
        if not JOB["stop"]:
            JOB["error"] = str(e)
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
        settings = load_settings()
        characters = read_json(DATA_DIR / "characters.json")["characters"]
        situ_data = read_json(DATA_DIR / "situations.json")
        situations = situ_data["situations"]
        faces = read_json(DATA_DIR / "faces.json")["faces"]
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


def normalize_tag(raw: str) -> str:
    """`(spread pussy:1.2)` `spread_pussy` `[a|b]` の表記ゆれを吸収して素のタグ名にする"""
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
        t = normalize_tag(part)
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
                entries.append({
                    "src": root["src"],
                    "path": key,
                    "mtime": int(p.stat().st_mtime),
                    "hires": e.get("hires", False),
                    "tags": e.get("tags", []),
                })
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
    if not str(target).startswith(str(root_dir)):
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


@app.post("/api/plan")
def api_plan(body: dict = Body(...)):
    recipe = body.get("recipe")
    if not isinstance(recipe, dict):
        raise HTTPException(400, "recipe が必要です")
    settings = load_settings()
    characters = read_json(DATA_DIR / "characters.json")["characters"]
    situ_data = read_json(DATA_DIR / "situations.json")
    situations = situ_data["situations"]
    faces = read_json(DATA_DIR / "faces.json")["faces"]
    jobs = resolve_jobs(recipe, settings, characters, situations, faces, "full", None,
                        tag_prompts=situ_data.get("tagPrompts"), tag_negatives=situ_data.get("tagNegatives"))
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
        settings = load_settings()
        neg_name = body.get("negative") or settings.get("defaultNegative", "")
        negative = settings.get("negativePresets", {}).get(neg_name, neg_name)
        default_size = next(iter(settings["sizes"].values()))
        size_key = body.get("size") or next(iter(settings["sizes"]))
        size = settings["sizes"].get(size_key, default_size)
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
                GEN_QUEUE.clear()
                JOB.update(running=False, current="", label="", eta_sec=None, queue=[])
                return
            entry = GEN_QUEUE.pop(0)
            JOB["queue"] = [q for q in JOB["queue"] if q["id"] != entry["id"]]
            JOB["label"] = entry["label"]
            JOB["mode"] = entry["mode"]
            JOB["title"] = entry["recipe"].get("title", "")
            JOB["toTest"] = entry["to_test"]
        run_generation(entry["recipe"], entry["settings"], entry["jobs"],
                       entry["mode"], entry["resume"], entry["to_test"], finalize=False)


@app.delete("/api/queue/{item_id}")
def api_queue_delete(item_id: int):
    """待機中のキュー項目を1件取り消す (実行中の項目は対象外)"""
    with JOB_LOCK:
        hit = next((e for e in GEN_QUEUE if e["id"] == item_id), None)
        if not hit:
            return {"ok": False}
        GEN_QUEUE.remove(hit)
        JOB["queue"] = [q for q in JOB["queue"] if q["id"] != item_id]
        JOB["total"] = max(JOB["done"], JOB["total"] - len(hit["jobs"]))
        return {"ok": True, "queued": len(JOB["queue"]), "total": JOB["total"]}


# ---------------------------------------------------------------- 静的配信
@app.get("/")
def index():
    return FileResponse(ROOT / "editor.html")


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
    print("タグ辞書を読み込み中...")
    TAGS = load_tags()
    print(f"  タグ {len(TAGS)} 件")
    try:
        base_port = int(load_settings().get("editorPort", 7861))
    except Exception:
        base_port = 7861
    port = find_free_port(base_port)
    if port != base_port:
        print(f"  ポート {base_port} は使用中のため {port} で起動します")
    threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{port}/")).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
