# -*- coding: utf-8 -*-
"""ComfyUI (Comfy API v2) のクライアント・ワークフローの組み立て・infotext"""
import json
import random
import re
from pathlib import Path

import requests

from app.config import DATA_DIR, read_json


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


DETAILER_ROLES = (("faceDetailer", "face"), ("handDetailer", "hand"))


def comfy_bypass_node(wf: dict, nid: str, through: str = "image"):
    """ノード nid を外し、その出力 0 につながっていた入力を nid の入力 through の接続元につなぎ替える
    (ComfyUI の「バイパス」と同じ)。出力 0 以外を使っているノードがあればそのまま残す"""
    src = wf[nid]["inputs"].get(through)
    if not isinstance(src, list):
        raise ComfyError(f"ノード {nid} の '{through}' が接続になっていないのでバイパスできません")
    other = False
    for x in wf.values():
        for k, v in x["inputs"].items():
            if isinstance(v, list) and len(v) == 2 and str(v[0]) == nid:
                if v[1] == 0:
                    x["inputs"][k] = list(src)
                else:
                    other = True
    if not other:
        del wf[nid]


def comfy_apply_detailers(wf: dict, roles: dict, detail: dict) -> list:
    """顔・手の Detailer (settings.comfy.nodes.faceDetailer / handDetailer、FaceDetailer 系ノード) を
    detail {"face": bool, "hand": bool} で切り替える。オフはバイパス、役割が未設定ならテンプレのまま。
    → 有効にした Detailer の [(検出モデル名, denoise)] (infotext 用)"""
    used = []
    for role, key in DETAILER_ROLES:
        if not roles.get(role):
            continue
        nid, n = comfy_find_node(wf, roles[role])
        if not detail.get(key):
            if n is not None:
                comfy_bypass_node(wf, nid)
            continue
        if n is None:
            raise ComfyError(f"テンプレートに役割 '{role}' のノード ({roles[role]!r}) が見つかりません。"
                             "settings.comfy.nodes を確認してください")
        det = n["inputs"].get("bbox_detector")
        dn = wf.get(str(det[0])) if isinstance(det, list) else None
        model = Path(str((dn or {}).get("inputs", {}).get("model_name", ""))).name
        denoise = n["inputs"].get("denoise")
        used.append((model or role, denoise if not isinstance(denoise, list) else ""))
    return used


def build_comfy_workflow(job: dict, settings: dict, hires: bool = False, batch: int = 1, detail: dict = None):
    """テンプレートに job の値を差し込む → (workflow, meta)。meta は infotext 合成用
    hires=True は settings.comfy.workflowHires のテンプレートを使う (HiresFix ノードはテンプレ側で有効にしておく)
    detail {"face": bool, "hand": bool} は顔・手の Detailer の有無 (comfy_apply_detailers。None = どちらも外す)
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
    detailers = comfy_apply_detailers(wf, roles, detail or {})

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
        "detailers": detailers,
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
    # 顔・手の Detailer。A1111 の ADetailer と同じキー (2つ目以降は " 2nd" などの接尾辞)
    for i, (model, denoise) in enumerate(meta.get("detailers") or []):
        sfx = ["", " 2nd", " 3rd"][i] if i < 3 else f" {i + 1}th"
        parts.append(f"ADetailer model{sfx}: {model}")
        if isinstance(denoise, (int, float)):
            parts.append(f"ADetailer denoising strength{sfx}: {denoise:g}")
    parts.append("Version: ComfyUI")
    return f"{prompt}\nNegative prompt: {meta['negative']}\n" + ", ".join(parts)
