# -*- coding: utf-8 -*-
"""
シチュエーションエディター ローカルサーバー (起動だけ。中身は app/ 配下)
  - 画面 (index.html + static/) の配信
  - API は app/routers/*.py (機能ごとの APIRouter) をここで登録する
  - 生成エンジンは app/jobs.py (scripts/Invoke-Generate.ps1 と同一ロジック・出力互換)

起動: python server.py  (または start_editor.bat。終了コード 3 で抜けるとバッチが起動し直す)
"""
import os
import sys
import threading
import time
import webbrowser

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import tags as tagdb
from app.config import OUTPUT_DIR, ROOT, load_settings
from app.tags import load_tags
from app.routers import data, gallery, generate, handcheck, llm, models, scores, system, tagcheck, tags
from app.routers.system import RESTART_EXIT_CODE, SERVER_STATE


app = FastAPI(title="SituationEditor")


@app.middleware("http")
async def no_cache(request, call_next):
    # テスト生成は同名ファイルに上書きするため、/output と画面 (index.html・/static) はキャッシュさせない
    resp = await call_next(request)
    if (request.url.path.startswith("/output/") or request.url.path == "/"
            or request.url.path.startswith("/static/") or request.url.path == "/api/gallery-file"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


for _r in (tags, models, data, generate, gallery, scores, tagcheck, handcheck, llm, system):
    app.include_router(_r.router)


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
    restarted = "--restarted" in sys.argv
    print("タグ辞書を読み込み中...")
    tagdb.TAGS = load_tags()
    print(f"  タグ {len(tagdb.TAGS)} 件")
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
