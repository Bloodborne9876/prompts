# -*- coding: utf-8 -*-
"""テスト共通: server.py (と、分割後は app/ 配下) から名前で関数・状態を引く。

分割の前後で同じテストを通すため、テストは「どのモジュールにあるか」を書かずに S("resolve_jobs") のように引く。
状態を差し替えるときは、その名前を使う関数の __globals__ (= 持ち主のモジュール) を書き換える (patch_global)。
"""
import importlib
import pkgutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server  # noqa: E402


def _modules():
    mods = [server]
    try:
        import app as pkg
    except ImportError:
        return mods
    if not hasattr(pkg, "__path__"):
        return mods
    for info in pkgutil.walk_packages(pkg.__path__, "app."):
        mods.append(importlib.import_module(info.name))
    return mods


def S(name):
    """名前を定義しているモジュールから引く (関数・クラスは定義元、それ以外は最初に見つかったもの)"""
    found = []
    for m in _modules():
        if hasattr(m, name):
            v = getattr(m, name)
            owner = getattr(v, "__module__", None)
            if owner == m.__name__:
                return v
            found.append(v)
    if found:
        return found[0]
    raise AttributeError(name)


def patch_global(monkeypatch, fn, name, value):
    """fn が参照するモジュール変数 name を差し替える (fn の持ち主のモジュールで)"""
    monkeypatch.setitem(fn.__globals__, name, value)


@pytest.fixture(scope="session")
def app():
    return server.app


@pytest.fixture(scope="session")
def client(app):
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        yield c
