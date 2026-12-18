# -*- coding: utf-8 -*-
"""ComfyUI テンプレの顔・手 Detailer の切り替え (comfy_apply_detailers) と infotext"""
import json

import pytest

from conftest import S


def _wf():
    """VAEDecode → Face Detailer → Hand Detailer → 保存 の最小テンプレ"""
    def det(image, detector, denoise, title):
        return {"class_type": "FaceDetailer", "_meta": {"title": title},
                "inputs": {"image": image, "bbox_detector": [detector, 0], "denoise": denoise}}
    return {
        "6": {"class_type": "UltralyticsDetectorProvider", "_meta": {"title": "Face Detector"},
              "inputs": {"model_name": "bbox/face_yolov8m.pt"}},
        "80": {"class_type": "UltralyticsDetectorProvider", "_meta": {"title": "Hand Detector"},
               "inputs": {"model_name": "bbox/hand_yolov8s.pt"}},
        "48": {"class_type": "VAEDecode", "_meta": {"title": "VAE"}, "inputs": {"samples": ["5", 0]}},
        "81": det(["48", 0], "6", 0.4, "Face Detailer"),
        "82": det(["81", 0], "80", 0.35, "Hand Detailer"),
        "12": {"class_type": "SaveImage", "_meta": {"title": "保存"}, "inputs": {"images": ["82", 0]}},
    }


ROLES = {"faceDetailer": "Face Detailer", "handDetailer": "Hand Detailer"}


@pytest.mark.parametrize("detail, keep, src", [
    ({"face": True, "hand": True}, {"81", "82"}, "82"),
    ({"face": True}, {"81"}, "81"),
    ({"hand": True}, {"82"}, "82"),
    ({}, set(), "48"),
])
def test_toggle(detail, keep, src):
    wf = _wf()
    used = S("comfy_apply_detailers")(wf, ROLES, detail)
    assert {k for k in ("81", "82") if k in wf} == keep
    assert wf["12"]["inputs"]["images"] == [src, 0]
    if "82" in wf:
        assert wf["82"]["inputs"]["image"] == (["81", 0] if "81" in wf else ["48", 0])
    assert [m for m, _ in used] == [m for k, m in (("face", "face_yolov8m.pt"), ("hand", "hand_yolov8s.pt"))
                                    if detail.get(k)]


def test_roles_unset_keeps_template():
    wf = _wf()
    assert S("comfy_apply_detailers")(wf, {}, {}) == []
    assert wf == _wf()


def test_missing_node_when_enabled():
    wf = _wf()
    del wf["81"]
    with pytest.raises(S("ComfyError")):
        S("comfy_apply_detailers")(wf, ROLES, {"face": True})


def test_infotext_adetailer_keys():
    meta = {"prompt": "1girl", "negative": "lowres", "loras": [], "steps": 16, "sampler": "er_sde",
            "scheduler": "beta", "cfg": 1.5, "seed": 1, "width": 832, "height": 1216, "model": "",
            "hires_upscaler": "", "batch": 1,
            "detailers": [("face_yolov8m.pt", 0.4), ("hand_yolov8s.pt", 0.35)]}
    text = S("build_infotext")(meta)
    assert ("ADetailer model: face_yolov8m.pt, ADetailer denoising strength: 0.4, "
            "ADetailer model 2nd: hand_yolov8s.pt, ADetailer denoising strength 2nd: 0.35") in text


def test_real_templates_have_roles():
    """同梱テンプレートに settings の役割名のノードがあり、保存ノードまでつながっている"""
    from conftest import ROOT
    roles = json.loads((ROOT / "data" / "settings.json").read_text(encoding="utf-8"))["comfy"]["nodes"]
    for name in ("txt2img.json", "txt2img_hires.json"):
        wf = json.loads((ROOT / "data" / "workflows" / name).read_text(encoding="utf-8"))
        for role in ("faceDetailer", "handDetailer"):
            assert S("comfy_find_node")(wf, roles[role])[1] is not None, (name, role)
        out = S("comfy_find_node")(wf, roles["output"])[1]
        before = out["inputs"]["images"]
        S("comfy_apply_detailers")(wf, roles, {})
        assert out["inputs"]["images"] != before   # 両方オフなら Detailer の前 (VAEDecode) に直結
        assert wf[out["inputs"]["images"][0]]["class_type"] == "VAEDecode"
