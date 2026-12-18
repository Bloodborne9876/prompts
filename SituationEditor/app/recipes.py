# -*- coding: utf-8 -*-
"""レシピ → ジョブ一覧 (resolve_jobs)。static/js の composePrompt() と同一仕様を保つこと"""
import time

from fastapi import HTTPException

from app.config import join_tags, make_file_stem


def resolve_jobs(recipe, settings, characters, situations, faces, mode="full",
                 step_index=None, variation_index=None, count_override=None,
                 tag_prompts=None, tag_negatives=None):
    """レシピ → ジョブ一覧 (PS版と同一の合成・seed・命名)
    mode='variation': step_index の step を variation_index の1行だけで count_override 枚生成
    tag_prompts/tag_negatives: situations.json の tagPrompts/tagNegatives ({タグ名: 共通プロンプト})。
    situ.tags[] に一致するタグがあれば、その共通プロンプトを base の前 (positive) / negativeExtra に合流 (negative) する"""
    tag_prompts = tag_prompts or {}
    tag_negatives = tag_negatives or {}
    char = next((c for c in characters if c["id"] == recipe.get("character")), None)
    if not char:
        raise HTTPException(400, f"キャラ '{recipe.get('character')}' が characters.json に見つかりません")
    face_map = {f["id"]: f.get("tags", "") for f in faces}

    neg_name = recipe.get("negative") or settings.get("defaultNegative", "")
    negative = settings.get("negativePresets", {}).get(neg_name, neg_name)

    situ_map = {s["id"]: s for s in situations}
    seed_val = int(recipe.get("seed", -1) if recipe.get("seed") is not None else -1)
    seed_mode = recipe.get("seedMode") or ("increment" if seed_val >= 0 else "random")

    jobs = []
    for idx, step in enumerate(recipe.get("steps", []), start=1):
        if mode in ("step", "variation") and (step_index is None or idx != step_index + 1):
            continue
        situ = situ_map.get(step.get("situation"))
        if not situ:
            raise HTTPException(400, f"シチュエーション '{step.get('situation')}' が見つかりません (step {idx})")

        outfit_key = step.get("outfit") or situ.get("defaultOutfit", "normal")
        outfit = char.get("outfits", {}).get(outfit_key)
        if outfit is None:
            raise HTTPException(400, f"キャラ '{char['id']}' に服装 '{outfit_key}' がありません (step {idx})")

        # 破れ/はだけ: settings.clothesStateTags のキーを自由に追加できる (例: torn/torn_bra/open/open_bra)
        # { キー: { "label": "ComboBox表示名", "tag": "追加する実タグ" } } 形式 (値が文字列だけの旧形式は tag として扱う)
        # variationClothes[行番号] (行ごと上書き。'none'=タグなしに強制／それ以外はキー名) > step.clothesState (step既定キー) > なし
        # 服装ブロック（キャラbase+服装の直後）に追加。選択肢の中身は settings.json の clothesStateTags で編集可能（設定タブから編集）
        step_clothes_state = step.get("clothesState")
        variation_clothes = step.get("variationClothes") or {}
        clothes_state_tags = settings.get("clothesStateTags") or {}

        def clothes_tag_for_key(key):
            if not key:
                return ""
            raw = clothes_state_tags.get(key)
            if raw is None:
                return ""
            if isinstance(raw, str):
                return raw
            return raw.get("tag", "")

        def resolve_clothes_tag(var_idx):
            override = variation_clothes.get(str(var_idx))
            state = "" if override == "none" else (override or step_clothes_state or "")
            return clothes_tag_for_key(state)

        size_key = step.get("size") or situ.get("defaultSize", "portrait")
        size = settings["sizes"].get(size_key)
        if not size:
            raise HTTPException(400, f"サイズプリセット '{size_key}' がありません (step {idx})")

        # 表情: variationFaces[行番号] (行ごと上書き) > step.face ('inherit'/未指定=シチュエーション既定, 'none'=なし) > situ.defaultFace
        step_face_raw = step.get("face") or "inherit"
        step_face_forced = step_face_raw if step_face_raw != "inherit" else None
        variation_faces = step.get("variationFaces") or {}

        def resolve_face_tags(var_idx):
            face_key = variation_faces.get(str(var_idx)) or step_face_forced or situ.get("defaultFace") or "none"
            if face_key == "none":
                return ""
            if face_key not in face_map:
                raise HTTPException(400, f"表情 '{face_key}' が faces.json にありません (step {idx}, variation {var_idx + 1})")
            return face_map[face_key]

        variations = situ.get("variations") or [""]
        var_mode = step.get("variationMode", "cycle")
        if mode == "test":
            count = 1
        elif mode == "variation":
            count = max(1, int(count_override or 1))
        else:
            count = max(1, int(step.get("count", 1)))

        situ_tags = situ.get("tags", [])
        tag_common = join_tags(*[tag_prompts.get(t, "") for t in situ_tags])
        tag_neg_common = join_tags(*[tag_negatives.get(t, "") for t in situ_tags])
        neg_extra = join_tags(situ.get("negativeExtra", ""), tag_neg_common)
        job_negative = f"{negative}, {neg_extra}" if neg_extra else negative

        nn = f"{idx:02d}"
        for i in range(count):
            if mode == "variation" and variation_index is not None:
                var_idx = variation_index % len(variations)
            elif var_mode == "random":
                import random
                var_idx = random.randrange(len(variations))
            else:
                var_idx = i % len(variations)
            variation = variations[var_idx]
            face_tags = resolve_face_tags(var_idx)
            clothes_tag = resolve_clothes_tag(var_idx)
            # useBreak=false (既定) は WebUI と同じ「ただの改行」区切り。
            # BREAK はCLIP系チャンク分割用で、Qwenエンコーダのモデルでは挙動が変わるため任意化
            blocks = [
                settings.get("qualityHeader", ""),
                join_tags(char.get("base", ""), outfit, clothes_tag),
                join_tags(face_tags, tag_common, situ.get("base", ""), variation, settings.get("commonTail", "")),
            ]
            sep = "\nBREAK\n" if settings.get("useBreak") else "\n"
            prompt = sep.join(b for b in blocks if b.strip())

            step_own = bool(step.get("seedMode") and step["seedMode"] != "inherit")
            m = step["seedMode"] if step_own else seed_mode
            base = int(step["seed"]) if (step_own and step.get("seed") is not None) else seed_val
            seed = -1
            if base >= 0:
                if m == "fixed":
                    seed = base
                elif m == "increment":
                    seed = base + (i if step_own else len(jobs))

            date_str = time.strftime("%Y%m%d")
            plan_file = (f"{make_file_stem(date_str, time.strftime('%H%M%S'), seed)}.png"
                         if seed >= 0 else f"{date_str}_random.png")
            jobs.append({
                "step": idx, "nn": nn, "situId": situ["id"], "seq": i + 1,
                "width": size["width"], "height": size["height"], "sizeKey": size_key,
                "prompt": prompt, "negative": job_negative, "seed": seed,
                "file": plan_file,
                "folder": f"{nn}_{situ['id']}",
            })
    return jobs
