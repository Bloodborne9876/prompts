# -*- coding: utf-8 -*-
"""生成キューの状態 (GEN_QUEUE / JOB / JOB_RESULTS / LAST_REQUEST)。解析 (analysis) からも見るので jobs.py と分けている"""
import threading


# ---------------------------------------------------------------- 生成キューの状態 (実行は jobs.py。Invoke-Generate.ps1 の移植)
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

# 直近にAPIへ送った生リクエスト (デバッグ用)。全リクエストは output\<title>\api_log.jsonl にも残す
LAST_REQUEST = {"time": None, "file": "", "payload": None, "infotext": ""}
