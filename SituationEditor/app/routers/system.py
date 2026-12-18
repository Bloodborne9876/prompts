# -*- coding: utf-8 -*-
"""API: ping・GUI からの再起動"""
import os
import threading
import time

from fastapi import APIRouter, Body, HTTPException

from app.gpu import GPU_GATE
from app.jobstate import GEN_QUEUE, JOB, JOB_LOCK

router = APIRouter()


# ---------------------------------------------------------------- 再起動 (GUI のボタン)
# start_editor.bat が「終了コード 3 なら python server.py をやり直す」ループで起動しているときだけ使える。
# uvicorn を止めて (処理中のリクエストは最大 3 秒待つ) 終了コード 3 で抜け、バッチが同じコンソールで起動し直す
RESTART_EXIT_CODE = 3
SERVER_STATE = {"uvicorn": None, "restart": False, "startedAt": time.time()}


@router.get("/api/ping")
def api_ping():
    return {"pid": os.getpid(), "startedAt": SERVER_STATE["startedAt"],
            "canRestart": os.environ.get("SITUATION_EDITOR_LAUNCHER") == "1"}


@router.post("/api/restart")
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
