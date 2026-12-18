# -*- coding: utf-8 -*-
"""パス・settings / data/*.json の読み書き・小さな共通関数"""
import hashlib
import json
import re
from pathlib import Path

from fastapi import HTTPException


ROOT = Path(__file__).parent.parent   # SituationEditor/ (app/ の1つ上)
DATA_DIR = ROOT / "data"
RECIPES_DIR = ROOT / "recipes"
OUTPUT_DIR = ROOT / "output"
TAGS_DIR = Path(r"C:\sd-webui-forge-neo\extensions\a1111-sd-webui-tagcomplete\tags")

DATA_FILES = {"settings", "characters", "situations", "faces", "styles", "llm_requests", "llm_prompts", "llm_history",
              "llm_chats", "tag_fixes"}
# ファイルが無いときに返す空の骨組み (データを消した直後でも GUI が起動できるように)
DATA_DEFAULTS = {
    "characters": {"characters": []},
    "situations": {"situations": [], "tagPrompts": {}, "tagNegatives": {}},
    "faces": {"faces": []},
    "styles": {"styles": []},
    "llm_requests": {"requests": []},
    "llm_prompts": {"systems": [], "instructions": []},   # LLM作成タブ: 登録したシステムプロンプト / 指示 (GUI が書く)
    "llm_history": {"history": []},                       # LLM作成タブ: 送信した指示の履歴 (サーバーが追記)
    "llm_chats": {"chats": []},                           # LLM作成タブ: 💬 チャットの会話 (GUI が書く)
    "tag_fixes": {"fixes": {}},                           # 辞書に無いタグを人が直した記録 (サーバーが書く。下記 tag_fixes)
}
BAD_NAME = re.compile(r'[\\/:*?"<>|]|^\.|^$')


# ---------------------------------------------------------------- ユーティリティ
def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def load_settings():
    return read_json(DATA_DIR / "settings.json")


def read_data(name: str):
    """data/{name}.json を読む。無ければ DATA_DEFAULTS の空の骨組みを返す"""
    path = DATA_DIR / f"{name}.json"
    if not path.exists() and name in DATA_DEFAULTS:
        return json.loads(json.dumps(DATA_DEFAULTS[name]))
    return read_json(path)


def check_name(name: str) -> str:
    if BAD_NAME.search(name):
        raise HTTPException(400, f"不正な名前: {name}")
    return name


def seed_hash(date_str: str, seed: int) -> str:
    """date_str+seed から決定論的な短いハッシュ (時刻を含まないので同一seedなら常に同じ値)"""
    return hashlib.sha1(f"{date_str}_{seed}".encode()).hexdigest()[:8]


def make_file_stem(date_str: str, time_str: str, seed: int) -> str:
    return f"{date_str}_{time_str}_{seed}_{seed_hash(date_str, seed)}"


def join_tags(*parts):
    return ", ".join(p.strip() for p in parts if p and p.strip())
