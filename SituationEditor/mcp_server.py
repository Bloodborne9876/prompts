"""SituationEditor の MCP サーバー (muse などのエージェントから操作するための窓口)

server.py (http://127.0.0.1:8861) の HTTP API を呼ぶだけの薄いラッパー。生成キュー・GPU の排他は
server.py のプロセスにあるので、ここから import して直接呼ばないこと (GUI と状態が二重になる)。

起動: python mcp_server.py            (stdio。MCP クライアントの設定から起動させる)
      python mcp_server.py --http      (Streamable HTTP, http://127.0.0.1:8862/mcp)
接続先: 環境変数 SITUATION_EDITOR_URL > data/settings.json の editorPort
前提: server.py が起動済み (start_editor.bat)

入れていないもの: 画像の削除・settings の書き換え・data/*.json の丸ごと書き込み (誤操作の影響が大きい)。
LLM の結果は llm_requests.json に依頼行として足すだけで、ライブラリへの登録は GUI で人が行う。
"""
import io
import json
import logging
import os
import random
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote

import anyio
import httpx
from PIL import Image as PILImage
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

ROOT = Path(__file__).parent
KINDS = ("character", "outfit", "situation")
LLM_INPUT_KEYS = ("text", "series", "name", "characterId", "outfit", "category", "frames")


def editor_url() -> str:
    url = os.environ.get("SITUATION_EDITOR_URL")
    if url:
        return url.rstrip("/")
    port = 7861
    try:
        port = int(json.loads((ROOT / "data" / "settings.json").read_text(encoding="utf-8")).get("editorPort", port))
    except Exception:
        pass
    return f"http://127.0.0.1:{port}"


BASE = editor_url()
logging.getLogger("httpx").setLevel(logging.WARNING)   # 1リクエストごとの INFO ログは stderr がうるさいだけ

mcp = MCPServer(
    name="situation-editor",
    instructions=(
        "SituationEditor (SD WebUI / ComfyUI でキャラ×服装×シチュのイラストを生成するツール) の操作。"
        "server.py が起動している必要がある。最初に read_guide で説明書 (MCP_GUIDE.md) を読むこと。\n"
        "よく使う流れ:\n"
        "- LLM でシチュを作って試す: llm_generate(kind='situation', ...) → check_tags で辞書確認 → "
        "compose_prompt(request_id=...) でプロンプト確認 → generate_situation(request_id=...) → wait_job で画像を見る。"
        "登録は GUI (🤖 LLM作成タブ) で人が行う\n"
        "- プロンプトを直接試す: generate_free(prompt) → wait_job(ids)\n"
        "- 既存のキャラ・シチュの最終プロンプト: list_library → compose_prompt(character, situation)\n"
        "- 画像の検証: recent_images / wait_job で path を得て get_image (縮小画像と infotext)\n"
        "生成は時間がかかるので、まず積んで id を受け取り wait_job で待つ (timeout を過ぎても生成は続く)。"
    ),
)


# ---------------------------------------------------------------- HTTP
class EditorError(ToolError):
    """想定内の失敗。文言がそのままクライアントに返る (それ以外の例外は「Error executing tool」だけになる)"""


async def call(method: str, path: str, *, json_body=None, params=None, timeout=60.0, raw=False):
    try:
        async with httpx.AsyncClient(base_url=BASE, timeout=timeout) as c:
            r = await c.request(method, path, json=json_body, params=params)
    except httpx.ConnectError:
        raise EditorError(f"SituationEditor ({BASE}) に接続できません。start_editor.bat で server.py を起動してください")
    except httpx.TimeoutException:
        raise EditorError(f"{path} が {timeout:.0f} 秒以内に応答しませんでした")
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise EditorError(f"{method} {path} → {r.status_code}: {detail}")
    if raw:
        return r
    ctype = r.headers.get("content-type", "")
    return r.json() if "json" in ctype else r.text


async def get_data(name: str) -> dict:
    return await call("GET", f"/api/data/{name}")


def image_url(path: str, src: str = "output") -> str:
    if src == "output":
        return "/output/" + quote(path)
    return f"/api/gallery-file?src={quote(src)}&path={quote(path)}"


async def thumbnail(path: str, src: str = "output", size: int = 512) -> Image:
    r = await call("GET", image_url(path, src), raw=True, timeout=60)
    im = PILImage.open(io.BytesIO(r.content)).convert("RGB")
    im.thumbnail((size, size))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return Image(data=buf.getvalue(), format="jpeg")


def short(text: str, n: int = 160) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[:n] + "…"


def join_tags(*parts) -> str:
    return ", ".join(p.strip() for p in parts if p and str(p).strip())


def tool(**kw):
    # 戻り値は JSON テキスト (または画像を混ぜたリスト) で返す
    return mcp.tool(structured_output=False, **kw)


# ---------------------------------------------------------------- 説明書
@tool()
async def read_guide() -> str:
    """エージェント向けの説明書 (MCP_GUIDE.md)。用語・プロンプトの組み立て・よく使う流れ・注意事項。最初に読む"""
    return (ROOT / "MCP_GUIDE.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- ライブラリ・タグ
@tool()
async def list_library(kind: str, query: str = "", limit: int = 100) -> dict:
    """ライブラリの一覧 (id と名前などの軽い形)。
    kind: characters (服装キー込み) / situations / faces / sizes / negatives / styles / recipes。
    query で id・名前・カテゴリ・タグを部分一致で絞る"""
    q = query.strip().lower()

    def hit(*fields):
        return not q or any(q in str(f).lower() for f in fields if f)

    if kind == "characters":
        rows = [{"id": c["id"], "name": c.get("name", ""), "series": c.get("series", ""),
                 "outfits": list((c.get("outfits") or {}).keys())}
                for c in (await get_data("characters"))["characters"]
                if hit(c.get("id"), c.get("name"), c.get("series"))]
    elif kind == "situations":
        rows = [{"id": s["id"], "name": s.get("name", ""), "category": s.get("category") or s.get("phase", ""),
                 "tags": s.get("tags", []), "variations": len(s.get("variations") or []),
                 "defaultOutfit": s.get("defaultOutfit", ""), "defaultFace": s.get("defaultFace", ""),
                 "defaultSize": s.get("defaultSize", "")}
                for s in (await get_data("situations"))["situations"]
                if hit(s.get("id"), s.get("name"), s.get("category"), *(s.get("tags") or []))]
    elif kind == "faces":
        rows = [{"id": f["id"], "name": f.get("name", ""), "tags": f.get("tags", "")}
                for f in (await get_data("faces"))["faces"] if hit(f.get("id"), f.get("name"))]
    elif kind in ("sizes", "negatives"):
        st = await get_data("settings")
        if kind == "sizes":
            rows = [{"key": k, "width": v.get("width"), "height": v.get("height")}
                    for k, v in (st.get("sizes") or {}).items() if hit(k)]
        else:
            rows = [{"name": k, "default": k == st.get("defaultNegative"), "text": short(v, 300)}
                    for k, v in (st.get("negativePresets") or {}).items() if hit(k)]
    elif kind == "styles":
        rows = [s for s in (await get_data("styles")).get("styles", []) if hit(s.get("name"))]
    elif kind == "recipes":
        rows = [{"name": n, "title": r.get("title", ""), "character": r.get("character", ""),
                 "steps": [s.get("situation") for s in r.get("steps", [])]}
                for n, r in (await call("GET", "/api/recipes")).items() if hit(n, r.get("title"), r.get("character"))]
    else:
        raise EditorError("kind は characters / situations / faces / sizes / negatives / styles / recipes のどれか")
    return {"count": len(rows), "items": rows[:max(1, limit)]}


@tool()
async def get_library_item(kind: str, id: str) -> dict:
    """キャラ (character) / シチュ (situation) / 表情 (face) 1件の中身をそのまま返す"""
    name, key = {"character": ("characters", "characters"), "situation": ("situations", "situations"),
                 "face": ("faces", "faces")}.get(kind, (None, None))
    if not name:
        raise EditorError("kind は character / situation / face")
    item = next((x for x in (await get_data(name))[key] if x.get("id") == id), None)
    if not item:
        raise EditorError(f"{kind} '{id}' がありません")
    return item


@tool()
async def search_tags(q: str, limit: int = 10) -> dict:
    """タグ辞書 (danbooru) の補完検索。英語は前方一致→部分一致→別名、日本語は訳語で引く"""
    return {"items": await call("GET", "/api/tags", params={"q": q, "limit": limit})}


@tool()
async def check_tags(prompt: str, suggest: bool = True) -> dict:
    """プロンプトのタグを辞書と照合する (LLM 作成タブと同じ判定)。
    unknown = 辞書に無いタグと近い候補、replaced = 別名を正式名に直したもの、blocked = 除外対象。
    (tag:1.2) の重みは外して見る。LoRA・ワイルドカード・{a|b} は対象外"""
    return await call("POST", "/api/tags/check", json_body={"prompt": prompt, "suggest": suggest})


# ---------------------------------------------------------------- プロンプト取得
async def llm_request(request_id: str) -> dict:
    reqs = (await get_data("llm_requests")).get("requests") or []
    req = next((r for r in reqs if r.get("id") == request_id), None)
    if not req:
        raise EditorError(f"LLM の依頼 '{request_id}' がありません")
    if not req.get("result"):
        raise EditorError(f"依頼 '{request_id}' にはまだ結果がありません (status={req.get('status')})")
    return req


async def compose_jobs(character="", situation="", request_id="", outfit="", face="", size="") -> list:
    """[{variation, prompt, negative, width, height, sizeKey}]。シチュは resolve_jobs (実生成と同じ) を通す"""
    inline = []
    if request_id:
        req = await llm_request(request_id)
        r = req["result"]
        if req["kind"] != "situation":
            # キャラ・服装の下書きは GUI の llmFreePayload と同じ: 品質ヘッダ + base + 服装
            st = await get_data("settings")
            if req["kind"] == "character":
                body = join_tags(r.get("base", ""), (r.get("outfits") or {}).get(outfit or "normal", ""))
            else:
                ch = await get_library_item("character", req["input"].get("characterId", ""))
                body = join_tags(ch.get("base", ""), r.get("tags", ""))
            sep = "\nBREAK\n" if st.get("useBreak") else "\n"
            prompt = sep.join(b for b in [st.get("qualityHeader", ""), body] if b and b.strip())
            neg_name = st.get("defaultNegative", "")
            key = size if size in st.get("sizes", {}) else next(iter(st["sizes"]))
            return [{"variation": 0, "prompt": prompt,
                     "negative": st.get("negativePresets", {}).get(neg_name, neg_name),
                     "width": st["sizes"][key]["width"], "height": st["sizes"][key]["height"], "sizeKey": key}]
        inline = [r]
        situation = r.get("id")
        character = character or req["input"].get("characterId", "")
        outfit = outfit or req["input"].get("outfit", "")
        variations = r.get("variations") or [""]
    else:
        situ = await get_library_item("situation", situation)
        variations = situ.get("variations") or [""]
    if not character:
        raise EditorError("character (キャラ id) が必要です")
    step = {"situation": situation, "count": len(variations), "variationMode": "cycle"}
    if outfit:
        step["outfit"] = outfit
    if face:
        step["face"] = face
    if size:
        step["size"] = size
    recipe = {"title": "_mcp", "character": character, "steps": [step]}
    jobs = (await call("POST", "/api/plan", json_body={"recipe": recipe, "format": "json",
                                                      "situations": inline}))["jobs"]
    return [{"variation": i, "prompt": j["prompt"], "negative": j["negative"],
             "width": j["width"], "height": j["height"], "sizeKey": j.get("sizeKey", "")}
            for i, j in enumerate(jobs)]


@tool()
async def compose_prompt(character: str = "", situation: str = "", request_id: str = "", outfit: str = "",
                         face: str = "", size: str = "", variation: int = -1) -> dict:
    """キャラ × 服装 × シチュの最終プロンプト (ポジ・ネガ・サイズ) を variations ごとに返す。実生成と同じ合成。
    situation = 登録済みシチュの id。request_id = LLM 依頼の id (未登録の下書きを使う。キャラ・服装は依頼の入力が既定)。
    outfit / face / size は省略でシチュの既定。face='none' で表情なし。variation >= 0 でその1コマだけ"""
    if not situation and not request_id:
        raise EditorError("situation か request_id のどちらかが必要です")
    jobs = await compose_jobs(character, situation, request_id, outfit, face, size)
    if variation >= 0:
        if variation >= len(jobs):
            raise EditorError(f"variation は 0〜{len(jobs) - 1}")
        jobs = [jobs[variation]]
    return {"count": len(jobs), "jobs": jobs}


@tool()
async def plan_recipe(name: str, from_step: int = 1) -> dict:
    """レシピ (recipes/<name>.json) の全ジョブのプロンプトと seed (DryRun と同じ)"""
    recipes = await call("GET", "/api/recipes")
    if name not in recipes:
        raise EditorError(f"レシピ '{name}' がありません: {', '.join(recipes)}")
    jobs = (await call("POST", "/api/plan", json_body={"recipe": recipes[name], "format": "json"}))["jobs"]
    jobs = [j for j in jobs if j["step"] >= from_step]
    return {"count": len(jobs), "jobs": [{k: j[k] for k in ("step", "situId", "seq", "folder", "seed", "width",
                                                          "height", "prompt", "negative")} for j in jobs]}


@tool()
async def get_image_prompt(path: str, src: str = "output") -> dict:
    """生成済み PNG の infotext (A1111 形式の parameters)。path は output/ からの相対パス"""
    return await call("GET", "/api/imageinfo", params={"path": path, "src": src})


# ---------------------------------------------------------------- LLM
@tool()
async def llm_status(provider: str = "") -> dict:
    """LLM の接続確認 (接続先・モデル一覧。OpenRouter なら残高も)。provider: local / openrouter / 空 = settings の既定"""
    return await call("GET", "/api/llm/models", params={"provider": provider} if provider else None, timeout=30)


@tool()
async def llm_rules(kind: str = "") -> dict:
    """登録済みのルール (システムプロンプト) と指示の一覧。kind で character / outfit / situation に絞る"""
    p = await get_data("llm_prompts")
    pick = (lambda xs: [x for x in xs if not kind or x.get("kind") == kind])
    return {"rules": [{"id": s.get("id"), "kind": s.get("kind"), "name": s.get("name"), "text": short(s.get("text"), 400)}
                      for s in pick(p.get("systems") or [])],
            "instructions": pick(p.get("instructions") or [])}


@tool()
async def llm_requests(kind: str = "", status: str = "", limit: int = 20) -> dict:
    """LLM 作成タブの依頼一覧 (新しい順)。status: idle / done (未登録) / registered / error など"""
    reqs = (await get_data("llm_requests")).get("requests") or []
    rows = [{"id": r.get("id"), "kind": r.get("kind"), "status": r.get("status"),
             "text": short((r.get("input") or {}).get("text") or (r.get("input") or {}).get("name"), 80),
             "resultId": (r.get("result") or {}).get("id") or (r.get("result") or {}).get("key"),
             "createdAt": r.get("createdAt", "")}
            for r in reqs if (not kind or r.get("kind") == kind) and (not status or r.get("status") == status)]
    return {"count": len(rows), "items": rows[:max(1, limit)]}


@tool()
async def llm_get_request(request_id: str) -> dict:
    """LLM 依頼1件 (入力・結果・警告)。raw は省く"""
    reqs = (await get_data("llm_requests")).get("requests") or []
    req = next((r for r in reqs if r.get("id") == request_id), None)
    if not req:
        raise EditorError(f"LLM の依頼 '{request_id}' がありません")
    return {k: v for k, v in req.items() if k != "raw"}


@tool()
async def llm_generate(kind: str, text: str, character_id: str = "", outfit: str = "normal", series: str = "",
                       name: str = "", category: str = "", frames: int = 0, rule: str = "",
                       provider: str = "", model: str = "", save_request: bool = True) -> dict:
    """LLM (ローカル Strata / OpenRouter) に下書きを作らせる。GUI の 🤖 LLM作成タブ ① と同じ。
    kind: situation (状況から base / variations / 既定の表情・サイズ) / character (作品名・キャラ名から外見と服装) /
          outfit (character_id のキャラの服装1つ)。
    text = 依頼文。situation は character_id と outfit (服装キー) の指定を推奨。frames = コマ数 (1〜12、0 = 任せる)。
    rule = 登録ルールの id か名前 (空 = 標準テンプレート)。save_request=True なら依頼行として GUI の一覧に残す
    (返る request_id を compose_prompt / generate_situation に渡せる。登録は GUI で人が行う)。
    ローカル LLM は画像生成が終わるまで待つので時間がかかることがある"""
    if kind not in KINDS:
        raise EditorError("kind は character / outfit / situation")
    if kind == "outfit" and not character_id:
        raise EditorError("outfit には character_id が必要です")
    inp = {"text": text, "series": series, "name": name,
           "characterId": "" if kind == "character" else character_id,
           "outfit": outfit or "normal", "category": category, "frames": max(0, min(int(frames or 0), 12))}
    system = {}
    if rule:
        systems = (await get_data("llm_prompts")).get("systems") or []
        s = next((x for x in systems if x.get("id") == rule or x.get("name") == rule), None)
        if not s:
            raise EditorError(f"ルール '{rule}' がありません (llm_rules で確認)")
        system = {"id": s.get("id"), "name": s.get("name"), "text": s.get("text", "")}
    body = {"kind": kind, "mode": "create", "input": inp, "system": system}
    if provider:
        body["provider"] = provider
    if model:
        body["model"] = model
    res = await call("POST", "/api/llm/generate", json_body=body, timeout=1800)
    out = {"draft": res["draft"], "warnings": res["warnings"], "model": res.get("model", "")}
    if save_request:
        req = {"id": "r_" + format(int(time.time() * 1000), "x") + format(random.randrange(16 ** 4), "04x"),
               "kind": kind, "mode": "create", "input": inp, "status": "done", "result": res["draft"],
               "warnings": res["warnings"], "raw": res.get("raw", ""), "model": res.get("model", ""),
               "error": "", "registeredId": "", "systemId": system.get("id", ""),
               "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S"), "via": "mcp"}
        out["request_id"] = (await call("POST", "/api/llm/requests", json_body={"request": req}))["id"]
    return out


# ---------------------------------------------------------------- 生成
async def queue_free(prompt, negative="", size="", count=1, seed=-1, steps=0, hires=False, spectrum=True,
                     batch_size=1, face_fix=False, hand_fix=False) -> dict:
    body = {"prompt": prompt, "count": count, "seed": seed, "hiresFix": hires, "spectrum": spectrum,
            "batchSize": batch_size, "faceFix": face_fix, "handFix": hand_fix}
    if negative:
        body["negative"] = negative
    if size:
        body["size"] = size
    if steps and steps > 0:
        body["steps"] = steps
    return await call("POST", "/api/generate-free", json_body=body)


@tool()
async def generate_free(prompt: str, negative: str = "", size: str = "", count: int = 1, seed: int = -1,
                        steps: int = 0, hires: bool = False, spectrum: bool = True, batch_size: int = 1,
                        face_fix: bool = False, hand_fix: bool = False,
                        wait: bool = False, timeout_sec: int = 300) -> list:
    """フリー生成 (プロンプト直打ち) をキューに積む。出力は output/_free/YYYYMMDD/。
    negative = ネガティブプリセット名か本文 (空 = 既定プリセット)。size = サイズプリセット名 (list_library sizes)。
    seed >= 0 なら i 枚目が seed+i。steps 0 = 既定。batch_size = 同時生成 (comfyui・seed ランダム時のみ)。
    face_fix / hand_fix = 顔・手の Detailer (ADetailer 相当、comfyui のみ。少し時間が増える)。
    wait=True なら終わるまで待って画像も返す (wait_job と同じ)。普段は id を受け取って wait_job で待つ"""
    res = await queue_free(prompt, negative, size, count, seed, steps, hires, spectrum, batch_size,
                           face_fix, hand_fix)
    if not wait:
        return [{"queued": [res["id"]], "waiting": res["queued"], "total": res["total"]}]
    return await wait_job([res["id"]], timeout_sec)


@tool()
async def generate_situation(character: str = "", situation: str = "", request_id: str = "", outfit: str = "",
                             face: str = "", size: str = "", count: int = 1, seed_shared: bool = False,
                             steps: int = 0, hires: bool = False, spectrum: bool = True,
                             face_fix: bool = False, hand_fix: bool = False,
                             wait: bool = False, timeout_sec: int = 600) -> list:
    """キャラ × シチュ (登録済み situation か LLM 依頼 request_id) の全コマを、各コマ count 枚ずつフリー生成に積む。
    GUI の LLM作成タブ ③「🎨 画像を生成」と同じ。seed_shared=True なら全コマで i 枚目の seed をそろえる。
    face_fix / hand_fix = 顔・手の Detailer (comfyui のみ)"""
    if not situation and not request_id:
        raise EditorError("situation か request_id のどちらかが必要です")
    jobs = await compose_jobs(character, situation, request_id, outfit, face, size)
    seed = random.randrange(2 ** 32) if seed_shared else -1
    ids = []
    for j in jobs:
        if not j["prompt"].strip():
            continue
        res = await queue_free(j["prompt"], j["negative"], j["sizeKey"], count, seed, steps, hires, spectrum,
                               face_fix=face_fix, hand_fix=hand_fix)
        ids.append(res["id"])
    if not wait:
        return [{"queued": ids, "frames": len(jobs), "images": len(ids) * count,
                 "seed": seed if seed >= 0 else "random"}]
    return await wait_job(ids, timeout_sec)


@tool()
async def run_recipe(name: str, mode: str = "test", step: int = 0, from_step: int = 1, wait: bool = False,
                     timeout_sec: int = 600) -> list:
    """レシピを生成キューに積む。mode: test (各 step 1枚、_test に出力) / step (step 番目 (1始まり) だけ、_test) /
    full (本番、output/<作品名>/)。full は枚数が多いことがあるので plan_recipe で確認してから"""
    recipes = await call("GET", "/api/recipes")
    if name not in recipes:
        raise EditorError(f"レシピ '{name}' がありません")
    if mode not in ("test", "step", "full"):
        raise EditorError("mode は test / step / full")
    body = {"recipe": recipes[name], "mode": mode, "from": from_step}
    if mode == "step":
        if step < 1:
            raise EditorError("mode=step には step (1始まり) が必要です")
        body["stepIndex"] = step - 1
    res = await call("POST", "/api/generate", json_body=body)
    if not wait:
        return [{"queued": [res["id"]], "waiting": res["queued"], "total": res["total"]}]
    return await wait_job([res["id"]], timeout_sec)


@tool()
async def wait_job(ids: list[int], timeout_sec: int = 300, show_images: bool = True, max_images: int = 4,
                   thumb_size: int = 512) -> list:
    """積んだジョブ (generate_* が返す queued の id) が終わるまで待ち、状態と画像の path・seed を返す。
    show_images=True なら縮小画像を最大 max_images 枚つける (見た目の検証用)。
    timeout_sec を過ぎたら途中経過を返す (生成は続くので、もう一度 wait_job で待てる)"""
    deadline = time.time() + max(1, timeout_sec)
    while True:
        results = [await call("GET", f"/api/queue/{i}") for i in ids]
        pending = [r for r in results if r["status"] in ("queued", "running")]
        if not pending or time.time() >= deadline:
            break
        await anyio.sleep(2)
    summary = {"finished": not pending, "jobs": [
        {"id": r["id"], "status": r["status"], "label": r["label"], "done": len(r["images"]), "total": r["total"],
         "error": r["error"], "images": [{"path": im["path"], "seed": im["seed"]} for im in r["images"]]}
        for r in results]}
    if pending:
        prog = await call("GET", "/api/progress")
        summary["progress"] = {k: prog.get(k) for k in ("done", "total", "current", "eta_sec")}
    out = [summary]
    if show_images:
        imgs = [im for r in results for im in r["images"]][:max(0, max_images)]
        for im in imgs:
            out.append(f"{im['path']} (seed {im['seed']})")
            out.append(await thumbnail(im["path"], "output", thumb_size))
    return out


@tool()
async def progress() -> dict:
    """生成キューの状態 (実行中の項目・待機中の項目・進捗・ETA・エラー)"""
    p = await call("GET", "/api/progress")
    p["images"] = len(p.get("images") or [])
    return p


@tool()
async def cancel_job(id: int) -> dict:
    """待機中のキュー項目を1件取り消す (実行中のものは止まらない。全部止めるなら stop_all)"""
    return await call("DELETE", f"/api/queue/{id}")


@tool()
async def stop_all() -> dict:
    """生成を全停止する (実行中の1枚を中断し、待機中のキューも全部捨てる。GUI から積んだ分も消える)"""
    return await call("POST", "/api/stop", timeout=30)


# ---------------------------------------------------------------- 画像の確認
@tool()
async def recent_images(folder: str = "", limit: int = 12, tag: str = "") -> dict:
    """生成済み画像を新しい順に返す (path・mtime・hires)。folder でフォルダ名 (例 '_free'、作品名) を部分一致、
    tag でプロンプトのタグを部分一致で絞る。画像そのものは get_image で見る"""
    gal = await call("GET", "/api/gallery", timeout=120)
    rows = []
    for fname, entries in gal.items():
        if folder and folder.lower() not in fname.lower():
            continue
        for e in entries:
            if tag and not any(tag.lower() in t for t in e.get("tags", [])):
                continue
            rows.append({"folder": fname, "src": e["src"], "path": e["path"], "mtime": e["mtime"],
                         "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["mtime"])),
                         "hires": e.get("hires", False)})
    rows.sort(key=lambda r: -r["mtime"])
    return {"count": len(rows), "items": rows[:max(1, limit)]}


@tool()
async def get_image(path: str, src: str = "output", size: int = 768, with_prompt: bool = True) -> list:
    """生成済み画像1枚を縮小して見る (size = 長辺 px)。with_prompt なら infotext も返す"""
    out = []
    if with_prompt:
        info = await call("GET", "/api/imageinfo", params={"path": path, "src": src})
        out.append(info.get("parameters") or "(infotext なし)")
    out.append(await thumbnail(path, src, max(64, min(size, 2048))))
    return out


def main():
    if "--http" in sys.argv:
        port = int(os.environ.get("SITUATION_EDITOR_MCP_PORT", "8862"))
        mcp.run("streamable-http", host="127.0.0.1", port=port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
