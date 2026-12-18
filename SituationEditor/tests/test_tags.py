# -*- coding: utf-8 -*-
"""タグの正規化 (LLM の結果に掛けるもの)。タグ辞書・tag_fixes はテスト用に差し替える"""
import pytest

from conftest import S, patch_global

# (name, count, aliases, jp) を件数の多い順に
FAKE_TAGS = [
    ("1girl", 1000, ["1girls"], "女の子1人"),
    ("smile", 900, ["smiling"], "笑顔"),
    ("braid", 800, ["braided_hair"], "三つ編み"),
    ("half-closed_eyes", 700, [], "半目"),
    ("long_hair", 600, [], "ロングヘア"),
    ("hatsune_miku", 500, [], ""),
    ("vocaloid", 400, [], ""),
]


@pytest.fixture
def fake_dict(monkeypatch):
    tag_index = S("tag_index")
    normalize_tag_text = S("normalize_tag_text")
    patch_global(monkeypatch, tag_index, "TAGS", list(FAKE_TAGS))
    idx = tag_index.__globals__["_TAG_INDEX"]
    monkeypatch.setitem(tag_index.__globals__, "_TAG_INDEX", {"names": None, "aliases": None, "loose": None})
    patch_global(monkeypatch, normalize_tag_text, "read_tag_fixes",
                 lambda: {"bad tag": {"to": ["smile", "long hair"], "n": 1}, "junk": {"to": [], "n": 1}})
    yield
    assert idx is not None


@pytest.mark.parametrize("raw, expected", [
    ("Long_Hair", "long hair"),
    ("  smile  ", "smile"),
    ("hatsune miku (vocaloid)", "hatsune miku \\(vocaloid\\)"),
    ("<lora:Foo_Bar:0.8>", "<lora:Foo_Bar:0.8>"),
    ("__face/happy__", "__face/happy__"),
    ("{a|b}", "{a|b}"),
    ("^_^", "^_^"),
])
def test_normalize_tag(raw, expected):
    assert S("normalize_tag")(raw) == expected


def test_split_prompt_tags():
    assert S("split_prompt_tags")("a, {b, c|d}, (e:1.2), <lora:x:1>, , f") == \
        ["a", "{b, c|d}", "(e:1.2)", "<lora:x:1>", "f"]


def test_normalize_tag_text(fake_dict):
    warnings = []
    out = S("normalize_tag_text")(
        "1girl, Smiling, braided_hair, half closed eyes, smile, unknownthing, bad tag, junk, long_hair", "base",
        warnings)
    assert out == "1girl, smile, braid, half-closed eyes, unknownthing, long hair"
    levels = [(w["level"], w["tag"]) for w in warnings]
    assert ("info", "smile") in levels          # 別名 → 正式名
    assert ("info", "braid") in levels
    assert ("info", "half-closed eyes") in levels   # 表記ゆれ
    assert ("unknown", "unknownthing") in levels
    assert ("info", "bad tag") in levels         # 覚えた直し方
    assert ("info", "junk") in levels


def test_tag_loose_key():
    assert S("tag_loose_key")("half closed-eyes") == S("tag_loose_key")("half_closed_eyes") == "half_closed_eyes"


def test_slugify_and_unique_id():
    assert S("unique_id")("walk", {"walk", "walk_2"}) == "walk_3"
