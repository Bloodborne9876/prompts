# -*- coding: utf-8 -*-
"""SD WebUI Forge Neo の txt2img (payload 組み立て)"""
import requests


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
