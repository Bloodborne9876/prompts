# -*- coding: utf-8 -*-
"""手の崩れの点数化 (app/analysis/handcheck.py) のうちモデルを使わない部分"""
from conftest import S

W = {"bad_hands": 1.0, "bad_anatomy": 0.5}


def _hand(p):
    return [0, 0, 100, 100, 0.9, p]


def test_score_max_over_hands_and_tags():
    hs = S("hand_score")
    assert hs([], W) == 0
    assert hs([_hand({"bad_hands": 0.2})], W) == 0.2
    # 重みを掛けてから最大 (bad_anatomy 0.8 × 0.5 = 0.4)
    assert hs([_hand({"bad_hands": 0.2, "bad_anatomy": 0.8})], W) == 0.4
    assert hs([_hand({"bad_hands": 0.1}), _hand({"bad_hands": 0.7})], W) == 0.7
    assert hs([_hand({"deformed": 0.9})], W) == 0   # 見ないタグは数えない
    assert hs([_hand({"bad_hands": 0.01})], W, 50) == 0.5   # scale を掛けて 1 で頭打ち
    assert hs([_hand({"bad_hands": 0.05})], W, 50) == 1.0


def test_crop_boxes():
    cb = S("HandChecker").crop_boxes
    cfg = {"minSize": 48, "crop": 1.5}
    # 中央の 100px の手 → 150px の正方形
    (box, raw), = cb([(450, 450, 550, 550, 0.9)], (1000, 1000), cfg)
    assert box == (425, 425, 575, 575) and raw[4] == 0.9
    # 端は画像の内側に詰める
    (box, _), = cb([(0, 0, 100, 80, 0.9)], (1000, 1000), cfg)
    assert box[0] == 0 and box[1] == 0
    # 小さい手は見ない
    assert cb([(0, 0, 30, 30, 0.9)], (1000, 1000), cfg) == []
