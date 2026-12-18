# -*- coding: utf-8 -*-
"""API: 生成 (レシピ / フリー)・キュー・進捗・停止・合成プレビュー"""
import threading
import time

import requests
from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import PlainTextResponse

from app import jobstate
from app.config import load_settings, make_file_stem, read_data
from app.jobstate import GEN_QUEUE, JOB, JOB_LOCK, JOB_RESULTS, LAST_REQUEST, job_result_new, job_results_cancel
from app.backends.comfy import ComfyV2Client, comfy_cfg, settings_with_model
from app.recipes import resolve_jobs
from app.jobs import queue_worker

router = APIRouter()


MODE_LABEL = {"full": "本番生成", "step": "step テスト", "test": "テスト", "variation": "variation"}


@router.post("/api/generate")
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

        jobstate.GEN_SEQ += 1
        entry = {"id": jobstate.GEN_SEQ, "label": label, "recipe": recipe, "settings": settings,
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


@router.get("/api/progress")
def api_progress():
    return {k: v for k, v in JOB.items() if k != "stop"}


@router.post("/api/stop")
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


@router.get("/api/last_request")
def api_last_request():
    return LAST_REQUEST


@router.post("/api/plan")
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


@router.post("/api/generate-free")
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
            # 顔・手の Detailer (comfyui のみ。テンプレの faceDetailer / handDetailer ロール)
            "faceFix": bool(body.get("faceFix", False)),
            "handFix": bool(body.get("handFix", False)),
            # 同時生成枚数 (comfyui のみ有効)。枚数を超える値は意味がないので丸める
            "batchSize": max(1, min(int(body.get("batchSize") or 1), count, 8)),
        }

        jobstate.GEN_SEQ += 1
        head = prompt.replace("\n", " ")[:40]
        seed_txt = str(seed_val) if seed_val >= 0 else "random"
        # seed 指定時はバッチにまとめない (run_generation の batchable 参照) ので表示もしない
        batch_txt = (f" batch{recipe['batchSize']}"
                     if recipe["batchSize"] > 1 and seed_val < 0 and settings.get("backend") == "comfyui" else "")
        label = f"{head} [{size_key} x{count}{batch_txt} seed={seed_txt}]"
        entry = {"id": jobstate.GEN_SEQ, "label": label, "recipe": recipe,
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


@router.get("/api/queue/{item_id}")
def api_queue_get(item_id: int):
    """キュー項目1件の状態と生成済み画像 (JOB_RESULTS。サーバー再起動で消える)"""
    r = JOB_RESULTS.get(item_id)
    if not r:
        raise HTTPException(404, f"キュー項目 {item_id} の記録がありません (サーバー再起動で消えます)")
    return r


@router.delete("/api/queue/{item_id}")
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
