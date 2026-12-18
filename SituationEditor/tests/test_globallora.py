# -*- coding: utf-8 -*-
"""常時 LoRA (settings.globalLoras) をプロンプトに足す"""
from conftest import S

SET = {"globalLoras": "<lora:turbo_v2:1>, <lora:style/flat:0.6>, ここは無視"}


def test_tags_parsed():
    assert S("global_lora_tags")(SET) == ["<lora:turbo_v2:1>", "<lora:style/flat:0.6>"]
    assert S("global_lora_tags")({}) == []
    assert S("global_lora_tags")({"globalLoras": None}) == []


def test_appended_to_end():
    out = S("add_global_loras")("best quality\n1girl, smile, ", SET)
    assert out == "best quality\n1girl, smile, <lora:turbo_v2:1>, <lora:style/flat:0.6>"


def test_no_duplicate_when_prompt_has_same_lora():
    # infotext からの作り直し: すでに入っている LoRA は足さず、プロンプト側の重みを残す
    out = S("add_global_loras")("1girl, <lora:TURBO_V2.safetensors:0.8>", SET)
    assert out == "1girl, <lora:TURBO_V2.safetensors:0.8>, <lora:style/flat:0.6>"
    again = S("add_global_loras")(out, SET)
    assert again == out


def test_empty_setting_keeps_jobs():
    jobs = [{"prompt": "a"}]
    assert S("apply_global_loras")(jobs, {"globalLoras": ""}) is jobs
    new = S("apply_global_loras")(jobs, SET)
    assert jobs[0]["prompt"] == "a" and new[0]["prompt"].startswith("a, <lora:turbo_v2:1>")


def test_comfy_extracts_added_loras():
    prompt = S("add_global_loras")("1girl, smile", SET)
    clean, loras = S("extract_loras")(prompt)
    assert clean == "1girl, smile"
    assert loras == [("turbo_v2", 1.0), ("style/flat", 0.6)]
