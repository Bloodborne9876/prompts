# -*- coding: utf-8 -*-
"""API: LLM作成タブ (下書きの生成・チャット・依頼行・テンプレート)"""
import hashlib
import json
import random
import threading
import time
from contextlib import nullcontext

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.config import DATA_DIR, load_settings, read_data, write_json
from app.gpu import GPU_GATE
from app.tags import llm_tag_fix_rules
from app.llm.client import LlmClient, LlmError, llm_effective_cfg
from app.llm.kinds import LLM_FIXED_RULES, LLM_KINDS, llm_context, llm_load_template, llm_record_history, llm_render, llm_template_help

router = APIRouter()


@router.get("/api/llm/template/{kind}")
def api_llm_template(kind: str):
    """data/llm/<kind>.md の節と変数の説明 (システムプロンプトを登録するときの下敷き)"""
    if kind not in LLM_KINDS:
        raise HTTPException(400, f"不明な kind: {kind}")
    settings = load_settings()
    return {"sections": llm_load_template(settings, kind), "help": llm_template_help(settings, kind)}


@router.get("/api/llm/models")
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


@router.post("/api/llm/generate")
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


@router.post("/api/llm/chat")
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


@router.post("/api/llm/requests")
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
