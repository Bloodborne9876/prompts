# -*- coding: utf-8 -*-
"""常時 LoRA (settings.globalLoras): ターボ・絵柄調整などの LoRA をすべての生成のプロンプト末尾に足す。

レシピ・フリー・作り直し・MCP のどの経路でも run_generation() の入口で足す。
resolve_jobs() / composePrompt() (プレビュー) には入れない (GUI はヘッダーのバッジで設定中だと分かる)。
プロンプトに同じ名前の LoRA がすでにある (infotext からの作り直しなど) ときは足さず、プロンプト側の重みを使う。
"""
from app.backends.comfy import LORA_TAG, lora_stem


def global_lora_tags(settings: dict) -> list:
    """settings.globalLoras ("<lora:a:1>, <lora:b:0.6>") → ["<lora:a:1>", "<lora:b:0.6>"]。<lora:> 以外の文字は無視"""
    text = (settings or {}).get("globalLoras") or ""
    if not isinstance(text, str):
        return []
    return [m.group(0) for m in LORA_TAG.finditer(text)]


def _key(name: str) -> str:
    return lora_stem(name.strip()).lower()


def add_global_loras(prompt: str, settings: dict) -> str:
    """プロンプトに無い常時 LoRA を ", " 区切りで末尾に足す"""
    tags = global_lora_tags(settings)
    if not tags:
        return prompt
    have = {_key(m.group(1)) for m in LORA_TAG.finditer(prompt)}
    add = []
    for t in tags:
        k = _key(LORA_TAG.match(t).group(1))
        if k not in have:
            add.append(t)
            have.add(k)
    if not add:
        return prompt
    head = prompt.rstrip(" ,\n")
    return (head + ", " if head else "") + ", ".join(add)


def apply_global_loras(jobs: list, settings: dict) -> list:
    """ジョブ列の prompt に常時 LoRA を足した新しいジョブ列 (元の dict は変えない)"""
    if not global_lora_tags(settings):
        return jobs
    return [{**j, "prompt": add_global_loras(j.get("prompt", ""), settings)} for j in jobs]
