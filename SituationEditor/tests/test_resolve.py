# -*- coding: utf-8 -*-
"""resolve_jobs の合成結果 (editor.html の composePrompt() と同一仕様。変えるときは両方を直す)"""
import re

import pytest
from fastapi import HTTPException

from conftest import S

SETTINGS = {
    "qualityHeader": "masterpiece, best quality",
    "commonTail": "simple background",
    "defaultNegative": "std",
    "negativePresets": {"std": "lowres, bad anatomy", "soft": "lowres"},
    "sizes": {"portrait": {"width": 832, "height": 1216}, "landscape": {"width": 1216, "height": 832}},
    "clothesStateTags": {"torn": {"label": "破れ", "tag": "torn clothes"}, "open": "open clothes"},
}
CHARACTERS = [{"id": "alice", "base": "1girl, alice, blonde hair",
               "outfits": {"normal": "blue dress", "swim": "white bikini"}}]
FACES = [{"id": "smile", "tags": "smile, open mouth"}, {"id": "angry", "tags": "angry, frown"}]
SITUATIONS = [
    {"id": "walk", "base": "walking, outdoors", "variations": ["from side", "from behind", "from front"],
     "defaultOutfit": "normal", "defaultSize": "portrait", "defaultFace": "smile", "tags": ["day"]},
    {"id": "beach", "base": "beach", "variations": ["sitting"], "defaultOutfit": "swim",
     "defaultSize": "landscape", "negativeExtra": "sand on body"},
]
TAG_PROMPTS = {"day": "daylight"}
TAG_NEGATIVES = {"day": "night"}


def run(recipe, mode="full", settings=None, **kw):
    return S("resolve_jobs")(recipe, settings or SETTINGS, CHARACTERS, SITUATIONS, FACES, mode,
                             tag_prompts=TAG_PROMPTS, tag_negatives=TAG_NEGATIVES, **kw)


def strip_file(jobs):
    out = []
    for j in jobs:
        j = dict(j)
        f = j.pop("file")
        assert f.endswith(".png")
        if j["seed"] >= 0:
            assert re.fullmatch(rf"\d{{8}}_\d{{6}}_{j['seed']}_[0-9a-f]{{8}}\.png", f), f
        else:
            assert f.endswith("_random.png")
        out.append(j)
    return out


RECIPE = {
    "character": "alice", "seed": 1000, "seedMode": "increment",
    "steps": [
        {"situation": "walk", "count": 4, "clothesState": "torn",
         "variationFaces": {"1": "angry"}, "variationClothes": {"2": "none"}},
        {"situation": "beach", "count": 2, "seedMode": "fixed", "seed": 7, "face": "none",
         "outfit": "normal", "size": "portrait"},
    ],
}

EXPECTED_FULL = [
    {"step": 1, "nn": "01", "situId": "walk", "seq": 1, "width": 832, "height": 1216, "sizeKey": "portrait",
     "prompt": "masterpiece, best quality\n1girl, alice, blonde hair, blue dress, torn clothes\n"
               "smile, open mouth, daylight, walking, outdoors, from side, simple background",
     "negative": "lowres, bad anatomy, night", "seed": 1000, "folder": "01_walk"},
    {"step": 1, "nn": "01", "situId": "walk", "seq": 2, "width": 832, "height": 1216, "sizeKey": "portrait",
     "prompt": "masterpiece, best quality\n1girl, alice, blonde hair, blue dress, torn clothes\n"
               "angry, frown, daylight, walking, outdoors, from behind, simple background",
     "negative": "lowres, bad anatomy, night", "seed": 1001, "folder": "01_walk"},
    {"step": 1, "nn": "01", "situId": "walk", "seq": 3, "width": 832, "height": 1216, "sizeKey": "portrait",
     "prompt": "masterpiece, best quality\n1girl, alice, blonde hair, blue dress\n"
               "smile, open mouth, daylight, walking, outdoors, from front, simple background",
     "negative": "lowres, bad anatomy, night", "seed": 1002, "folder": "01_walk"},
    {"step": 1, "nn": "01", "situId": "walk", "seq": 4, "width": 832, "height": 1216, "sizeKey": "portrait",
     "prompt": "masterpiece, best quality\n1girl, alice, blonde hair, blue dress, torn clothes\n"
               "smile, open mouth, daylight, walking, outdoors, from side, simple background",
     "negative": "lowres, bad anatomy, night", "seed": 1003, "folder": "01_walk"},
    {"step": 2, "nn": "02", "situId": "beach", "seq": 1, "width": 832, "height": 1216, "sizeKey": "portrait",
     "prompt": "masterpiece, best quality\n1girl, alice, blonde hair, blue dress\nbeach, sitting, simple background",
     "negative": "lowres, bad anatomy, sand on body", "seed": 7, "folder": "02_beach"},
    {"step": 2, "nn": "02", "situId": "beach", "seq": 2, "width": 832, "height": 1216, "sizeKey": "portrait",
     "prompt": "masterpiece, best quality\n1girl, alice, blonde hair, blue dress\nbeach, sitting, simple background",
     "negative": "lowres, bad anatomy, sand on body", "seed": 7, "folder": "02_beach"},
]


def test_full():
    assert strip_file(run(RECIPE)) == EXPECTED_FULL


def test_break_and_negative_preset():
    recipe = {**RECIPE, "negative": "soft"}
    jobs = run(recipe, settings={**SETTINGS, "useBreak": True})
    assert jobs[0]["prompt"].count("\nBREAK\n") == 2
    assert jobs[0]["negative"] == "lowres, night"


def test_test_mode_one_per_step():
    jobs = strip_file(run(RECIPE, mode="test"))
    assert [(j["step"], j["seq"], j["seed"]) for j in jobs] == [(1, 1, 1000), (2, 1, 7)]


def test_step_and_variation_mode():
    jobs = run(RECIPE, mode="step", step_index=1)
    assert [j["situId"] for j in jobs] == ["beach", "beach"]
    jobs = run(RECIPE, mode="variation", step_index=0, variation_index=1, count_override=3)
    assert len(jobs) == 3
    assert all("from behind" in j["prompt"] and "angry" in j["prompt"] for j in jobs)


def test_random_seed():
    jobs = strip_file(run({**RECIPE, "seed": -1, "seedMode": None}))
    assert [j["seed"] for j in jobs] == [-1, -1, -1, -1, 7, 7]


@pytest.mark.parametrize("recipe", [
    {"character": "nobody", "steps": []},
    {"character": "alice", "steps": [{"situation": "nowhere"}]},
    {"character": "alice", "steps": [{"situation": "walk", "outfit": "nothing"}]},
    {"character": "alice", "steps": [{"situation": "walk", "size": "huge"}]},
    {"character": "alice", "steps": [{"situation": "walk", "face": "unknown_face"}]},
])
def test_errors(recipe):
    with pytest.raises(HTTPException) as e:
        run(recipe)
    assert e.value.status_code == 400
