# -*- coding: utf-8 -*-
"""生成の実行 (run_generation / comfy_render) とキューの消化 (queue_worker)。状態は jobstate.py"""
import io
import json
import time
from pathlib import Path

import requests
from PIL import Image

from app.config import OUTPUT_DIR, make_file_stem, seed_hash
from app.gpu import GPU_GATE
from app.jobstate import GEN_QUEUE, JOB, JOB_LOCK, JOB_RESULTS, LAST_REQUEST, job_result_set, job_results_cancel
from app.analysis.score import SCORER, scoring_cfg
from app.analysis.tagcheck import TAGCHECK, tagger_cfg
from app.analysis.handcheck import HANDCHECK, handcheck_cfg
from app.backends.common import save_png, save_png_bytes
from app.backends.webui import build_payload
from app.backends.comfy import ComfyError, ComfyV2Client, build_comfy_workflow, build_infotext, comfy_cfg
from app.globallora import apply_global_loras


def comfy_render(j: dict, settings: dict, work_dir: Path, folder: str, hires: bool = False, batch: int = 1,
                 detail: dict = None):
    """batch 枚を1ジョブで生成 → ([(PNGバイト列, infotext), ...], 実seed)。停止要求されたら (None, seed)
    detail {"face": bool, "hand": bool} は顔・手の Detailer の有無"""
    cfg = comfy_cfg(settings)
    wf, meta = build_comfy_workflow(j, settings, hires, batch, detail)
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
    jobs = apply_global_loras(jobs, settings)   # 常時 LoRA (settings.globalLoras)。どの経路の生成にも足す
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
            detail = {"face": bool(recipe.get("faceFix")), "hand": bool(recipe.get("handFix"))}
            results, actual_seed = comfy_render(j, settings, work_dir, folder, use_hires, n, detail)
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
                if handcheck_cfg(settings).get("auto"):
                    HANDCHECK.enqueue(saved_keys)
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
