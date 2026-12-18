# -*- coding: utf-8 -*-
"""GpuGate / GPU_GATE: LLM と画像生成 (と画像スコア) が同じ GPU を同時に使わないようにする"""
import threading
import time
from contextlib import contextmanager


# LLM が終わってから画像生成を再開するまでの猶予 (秒)。シチュの「件数」N は1件ずつ続けて送られてくるので、
# その合間に画像ジョブが割り込むと毎回 LLM と画像モデルの両方が載せ替えになる
LLM_GRACE_SEC = 5.0


class GpuGate:
    """LLM (Strata) と画像生成 (ComfyUI / WebUI) が同じ GPU を同時に使わないようにする。
    同時に走ると VRAM が溢れて共有メモリに逃げ、両方とも桁違いに遅くなる (LLM 90 tok/s → 10 tok/s 台、
    画像もほぼ止まる)。画像生成は1ジョブ (1枚 / 1バッチ) 単位で区切り、LLM を優先する:
    - LLM は実行中の画像ジョブが終わるのを待ってから問い合わせる
    - 画像ジョブは LLM の実行中・開始待ちの間と、終了後 LLM_GRACE_SEC 秒は始めない
    画像スコアの計算 (ImageScorer) も画像ジョブと同じ扱いで begin_image / end_image を使う (数で持つ)"""

    def __init__(self):
        self._cv = threading.Condition()
        self._image_busy = 0     # 実行中の画像ジョブ + 画像スコア計算 (ImageScorer) の数
        self._llm = 0            # 実行中 + 開始待ちの LLM 要求数
        self._llm_until = 0.0    # この時刻までは画像ジョブを始めない
        self._vram_hooks = []    # free_vram() で呼ぶ「VRAM を空けて」の関数 (ImageScorer.offload_gpu)

    def add_vram_hook(self, fn):
        self._vram_hooks.append(fn)

    def free_vram(self):
        """LLM・画像生成が GPU を使い始める直前に呼ぶ。待機中のモデル (CLIP など) を GPU から降ろさせる"""
        for fn in list(self._vram_hooks):
            try:
                fn()
            except Exception as e:
                print(f"[gpu] VRAM を空けられません: {e}")

    def _llm_holds(self) -> bool:
        return self._llm > 0 or time.time() < self._llm_until

    def llm_holds(self) -> bool:
        with self._cv:
            return self._llm_holds()

    def image_busy(self) -> bool:
        with self._cv:
            return self._image_busy > 0

    def begin_image(self, should_abort) -> bool:
        """画像ジョブの直前に呼ぶ。LLM が使っている間は待つ。待機中に should_abort() が真になったら False"""
        with self._cv:
            while self._llm_holds():
                if should_abort():
                    return False
                self._cv.wait(timeout=0.5)
            self._image_busy += 1
            return True

    def end_image(self):
        with self._cv:
            self._image_busy = max(0, self._image_busy - 1)
            self._cv.notify_all()

    @contextmanager
    def llm(self):
        with self._cv:
            self._llm += 1
        try:
            self.free_vram()
            with self._cv:
                while self._image_busy:
                    self._cv.wait()
            yield
        finally:
            with self._cv:
                self._llm -= 1
                self._llm_until = time.time() + LLM_GRACE_SEC
                self._cv.notify_all()


GPU_GATE = GpuGate()
