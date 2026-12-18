# -*- coding: utf-8 -*-
"""生成した PNG の保存 (infotext を parameters チャンクに書く)"""
import base64
import io
from pathlib import Path

from PIL import Image
from PIL.PngImagePlugin import PngInfo


def save_png(path: Path, b64: str, infotext: str):
    save_png_bytes(path, base64.b64decode(b64), infotext)


def save_png_bytes(path: Path, raw: bytes, infotext: str):
    """PNGバイト列を保存し infotext を `parameters` チャンクに埋める。
    ComfyUI が埋めた text チャンク (prompt / workflow) はそのまま引き継ぐ (ComfyUIへドラッグして再現できる)"""
    img = Image.open(io.BytesIO(raw))
    meta = PngInfo()
    for k, v in (img.info or {}).items():
        if isinstance(v, str) and k != "parameters":
            meta.add_text(k, v)
    if infotext:
        meta.add_text("parameters", infotext)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG", pnginfo=meta)
