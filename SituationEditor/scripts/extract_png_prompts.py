# -*- coding: utf-8 -*-
"""
補助ツール: PNG群の infotext (parameters チャンク) からプロンプトを抽出し、
分析用に1つのJSONへまとめる。situations.json への取り込み判断はこの出力を見て別途行う。

使い方:
    python scripts/extract_png_prompts.py "D:\\path\\to\\folder" -o out.json
"""
import argparse
import json
import re
from pathlib import Path

from PIL import Image


def parse_parameters(text: str) -> dict:
    """A1111/Forge 形式の parameters テキストを prompt / negative / options に分解する"""
    if not text:
        return {"prompt": "", "negative": "", "options": ""}

    neg_match = re.search(r"\nNegative prompt:\s*", text)
    if neg_match:
        prompt = text[:neg_match.start()]
        rest = text[neg_match.end():]
    else:
        prompt = text
        rest = ""

    # 末尾の "Steps: ..." 以降のオプション行を negative から切り離す
    opt_match = re.search(r"\nSteps:\s*", rest)
    if opt_match:
        negative = rest[:opt_match.start()]
        options = rest[opt_match.start() + 1:]
    else:
        negative = rest
        options = ""

    return {
        "prompt": prompt.strip(),
        "negative": negative.strip(),
        "options": options.strip(),
    }


def extract_folder(folder: Path) -> list[dict]:
    results = []
    files = sorted(folder.rglob("*.png"))
    for f in files:
        try:
            with Image.open(f) as img:
                raw = img.info.get("parameters", "")
        except Exception as e:
            results.append({"file": str(f.relative_to(folder)), "error": str(e)})
            continue
        parsed = parse_parameters(raw)
        results.append({
            "file": str(f.relative_to(folder)),
            "mtime": f.stat().st_mtime,
            **parsed,
        })
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("-o", "--output", type=Path, default=Path("png_prompts.json"))
    args = ap.parse_args()

    data = extract_folder(args.folder)
    args.output.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    n_ok = sum(1 for d in data if d.get("prompt"))
    print(f"抽出完了: {len(data)}件 (prompt取得成功 {n_ok}件) -> {args.output}")


if __name__ == "__main__":
    main()
