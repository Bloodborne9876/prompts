# -*- coding: utf-8 -*-
"""BackgroundAnalyzer のキュー (積む・重複を除く・計算済みを飛ばす・取り消す・失敗で残りを捨てる)"""
import threading
import time

from conftest import S


def make_analyzer(fail=False, gate=None):
    base = S("BackgroundAnalyzer")

    class Fake(base):
        label = "テスト"

        def __init__(self):
            super().__init__()
            self.processed = []
            self.saved = 0

        def _cfg(self, settings=None):
            return {"batchSize": 2, "idleUnloadSec": 0}

        def _load_file(self, cfg):
            self._data = {}

        def _save_file(self):
            self.saved += 1

        def _process(self, chunk, cfg):
            if gate is not None:
                gate.wait(5)
            if fail:
                raise RuntimeError("壊れた")
            for k in chunk:
                self.processed.append(k)
                self._data[k] = {"m": 1}
            self._dirty = True

    return Fake()


def wait_idle(a, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        st = a.status()
        if not st["running"] and st["pending"] == 0:
            return st
        time.sleep(0.02)
    raise AssertionError(f"終わらない: {a.status()}")


def test_enqueue_runs_all_and_dedups():
    a = make_analyzer()
    keys = [f"output:x/{i}.png" for i in range(5)]
    assert a.enqueue(keys + keys[:2], force=True) == 5
    st = wait_idle(a)
    assert sorted(a.processed) == sorted(keys)
    assert st["done"] == st["total"] == 5
    assert st["cached"] == 5 and st["error"] == ""
    assert a.saved >= 1


def test_missing_files_are_skipped_without_force():
    a = make_analyzer()
    assert a.enqueue(["output:__no_such_dir__/a.png"]) == 0
    assert a.status()["running"] is False


def test_cancel_drops_pending():
    gate = threading.Event()
    a = make_analyzer(gate=gate)
    a.enqueue([f"output:x/{i}.png" for i in range(6)], force=True)
    time.sleep(0.1)
    n = a.cancel()
    gate.set()
    st = wait_idle(a)
    assert n >= 2
    assert len(a.processed) == 6 - n
    assert st["done"] == st["total"]


def test_error_drops_rest():
    a = make_analyzer(fail=True)
    a.enqueue([f"output:x/{i}.png" for i in range(5)], force=True)
    st = wait_idle(a)
    assert "壊れた" in st["error"]
    assert a.processed == []


def test_prune():
    a = make_analyzer()
    a.enqueue(["output:a.png", "output:b.png"], force=True)
    wait_idle(a)
    a.prune({"output:a.png"})
    assert a.status()["cached"] == 1
