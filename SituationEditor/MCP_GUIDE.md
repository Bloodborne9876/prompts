# SituationEditor MCP 説明書 (エージェント向け)

この MCP サーバー (`situation-editor`) を使うと、SituationEditor を操作してアニメ調イラストを生成できる。SituationEditor はキャラ × 服装 × シチュエーションの組み合わせから、Stable Diffusion 系 (ComfyUI / SD WebUI) でイラストを作るツール。
この説明書は `read_guide` ツールでも読める。

---

## 1. 前提

- SituationEditor のサーバー (`server.py`, 既定 `http://127.0.0.1:8861`) が起動していること。どのツールでも「接続できません」と返ったら、起動していない。**自分で起動しようとせず、人に起動を頼む**。
- 画像生成とローカル LLM は**同じ GPU を順番に使う**。LLM の依頼は実行中の画像を1枚 (1バッチ) 待ってから送られ、画像生成は LLM が終わるまで止まる。待たされるのは正常な動き。
- 人も同じ時間に GUI (ブラウザ) を操作していることがある。生成キューは GUI と共通。

## 2. 用語とデータ

| 用語 | 意味 | 一覧を見るツール |
|---|---|---|
| キャラ (character) | `base` (外見タグ) と服装パターン `outfits` (`normal` / `casual` など、キー → タグ列) | `list_library("characters")` / `get_library_item("character", id)` |
| シチュ (situation) | 場面。`base` (全コマ共通のタグ) と `variations` (コマ = 差分ごとのタグ列。1要素で画像1枚)、既定の表情・サイズ・服装、`negativeExtra` | `list_library("situations")` / `get_library_item("situation", id)` |
| 表情 (face) | 表情タグのプリセット。`__face/xxx__` や `{2-5$$a\|b\|c}` のようなランダム記法を含むことがある | `list_library("faces")` |
| サイズ (size) | 解像度プリセットのキー (`portrait_v` など) | `list_library("sizes")` |
| ネガティブ (negative) | ネガティブプロンプトのプリセット名。`default: true` が既定 | `list_library("negatives")` |
| レシピ (recipe) | 1作品の設計図。キャラ1人とシチュの並び (step) | `list_library("recipes")` |
| 依頼 (LLM request) | LLM作成タブの1行。入力・LLM が作った下書き (`result`)・警告を持つ。id は `r_...` | `llm_requests` / `llm_get_request` |

### 最終プロンプトの組み立て (実生成と同じ)

```
<品質ヘッダ>
<キャラ base>, <服装タグ>
<表情タグ>, <シチュのタグ別共通プロンプト>, <シチュ base>, <variation のタグ>
```

ネガティブは「既定のネガティブプリセット + シチュの `negativeExtra`」。自分で組み立てずに `compose_prompt` を使うこと。

### タグの書き方

- Danbooru タグを英語・小文字・**空白区切り**で書き、`, ` でつなぐ (`long hair, school uniform`)。`_` は空白に直される。
- `name (series)` の括弧は `name \(series\)` とエスケープする。素の `( )` は強調記法になる。
- 強調は `(tag:1.2)`。LoRA は `<lora:名前:重み>`。ワイルドカードは `__name__`、ランダムは `{a|b}` / `{2-5$$a|b|c}`。
- `BREAK` は使わない (このモデルでは逆効果)。
- 辞書に無いタグは効きが弱い。生成の前に `check_tags` で確かめ、`unknown` は `suggestions` の候補に置き換えるのがよい。

## 3. よく使う流れ

### A. LLM でシチュを作って試す (一番よく使う)

1. `list_library("characters")` でキャラの id と服装キーを確認する。
2. `llm_generate(kind="situation", text="放課後の教室で窓際に立つ → 振り返って微笑む", character_id="...", outfit="normal", frames=2)`
   - `frames` = コマ数。`→` でつないだ動作を、その順番どおりに1コマずつ作らせる。0 なら LLM に任せる (4件前後)。
   - 返り値は `draft` (base / variations / defaultFace / defaultSize など)、`warnings`、`request_id`。
3. `warnings` の `level: "unknown"` は辞書に無いタグ。気になるものは `check_tags` で候補を見る。
4. `compose_prompt(request_id="r_...")` で最終プロンプトを確認する (任意)。
5. `generate_situation(request_id="r_...", count=1, seed_shared=true)` で全コマを生成キューに積む。返り値は `queued` (キュー id のリスト)。
6. `wait_job(ids=[...])` で待つ。画像の縮小版が返るので、見て判断する。
7. よい結果なら、**人に GUI の「🤖 LLM作成」タブで登録してもらう** (MCP から登録はできない)。依頼は一覧の先頭に入っている。

### B. 登録済みのキャラ × シチュで生成する

1. `list_library("situations", query="神社")` などでシチュを探す。
2. `compose_prompt(character="kei_blue_archive", situation="shrine_after_rain_wagasa")` で全コマのプロンプトを確認する。`outfit` / `face` / `size` を指定すると上書きできる。`face="none"` で表情なし。`variation=0` なら1コマだけ。
3. `generate_situation(character=..., situation=..., count=1)` → `wait_job`。

### C. プロンプトを直接試す (フリー生成)

1. `check_tags(prompt)` でタグを確かめる (任意)。
2. `generate_free(prompt="best quality, score_7\n1girl, solo, ...", size="portrait_v", count=2)` → `wait_job(ids)`。
   - `negative` を空にすると既定のプリセットを使う。プリセット名か本文を渡す。
   - `seed` を指定すると i 枚目が `seed + i` になる (再現用)。`-1` ならランダム。
   - 品質ヘッダは自動では付かない。`compose_prompt` の出力をまねて自分で先頭に書く。

### D. できた画像を調べる (検証)

- `recent_images(folder="_free", limit=10)` → `get_image(path)` で縮小画像と infotext (実際に使ったプロンプト・seed・steps など) を見る。
- `get_image_prompt(path)` は infotext だけを返す (画像なしで軽い)。
- 同じ構図で直すときは、infotext の seed を `generate_free(seed=...)` に渡し、プロンプトを少しだけ変える。

### E. レシピを動かす

- `plan_recipe(name)` で全ジョブのプロンプトと枚数を確認する (DryRun)。
- `run_recipe(name, mode="test")` は各 step 1枚ずつ (`_test` に出力)。`mode="step", step=3` なら3番目の step だけ。
- `mode="full"` (本番) は枚数が多いことがある。**plan_recipe で枚数を人に伝え、了承をもらってから**積む。

## 4. ツール早見表

| ツール | 主な引数 | 返り値・用途 |
|---|---|---|
| `read_guide` | なし | この説明書 |
| `list_library` | `kind`, `query`, `limit` | 一覧 (kind: characters / situations / faces / sizes / negatives / styles / recipes) |
| `get_library_item` | `kind` (character / situation / face), `id` | 1件の中身 |
| `search_tags` | `q`, `limit` | タグ辞書の検索。日本語でも引ける (「笑顔」→ smile) |
| `check_tags` | `prompt` | `unknown` (辞書に無い + 候補) / `replaced` (別名を正式名に直したもの) / `blocked` |
| `compose_prompt` | `character`, `situation` または `request_id`, `outfit`, `face`, `size`, `variation` | コマごとの prompt / negative / width / height / sizeKey |
| `plan_recipe` | `name`, `from_step` | レシピの全ジョブ |
| `get_image_prompt` | `path` | PNG の infotext |
| `llm_status` | `provider` | LLM の接続確認 |
| `llm_rules` | `kind` | 登録済みのルール (システムプロンプト) と指示 |
| `llm_generate` | `kind`, `text`, `character_id`, `outfit`, `frames`, `series`, `name`, `category`, `rule`, `provider` | `draft`, `warnings`, `request_id` |
| `llm_requests` | `kind`, `status`, `limit` | 依頼の一覧 (新しい順) |
| `llm_get_request` | `request_id` | 依頼1件 |
| `generate_free` | `prompt`, `negative`, `size`, `count`, `seed`, `steps`, `hires`, `face_fix`, `hand_fix`, `batch_size`, `wait` | `queued` (キュー id) |
| `generate_situation` | `character`, `situation` / `request_id`, `outfit`, `face`, `size`, `count`, `seed_shared`, `hires`, `face_fix`, `hand_fix`, `wait` | `queued` (コマ数ぶんの id) |
| `run_recipe` | `name`, `mode` (test / step / full), `step` | `queued` |
| `wait_job` | `ids`, `timeout_sec`, `show_images`, `max_images`, `thumb_size` | 状態・画像 path・seed・縮小画像 |
| `progress` | なし | キュー全体の進捗・ETA |
| `cancel_job` | `id` | 待機中の1件を取り消す |
| `stop_all` | なし | 全停止 (GUI から積んだ分も消える) |
| `recent_images` | `folder`, `tag`, `limit` | 新しい順の画像一覧 |
| `get_image` | `path`, `size`, `with_prompt` | 縮小画像 + infotext |

### llm_generate の kind ごとの使い方

- `situation`: `text` に場面と動作を書く。`character_id` と `outfit` を渡すと、その服装を前提にしたタグになる。`category` は空なら LLM が選ぶ。
- `character`: `series` (作品名) と `name` (キャラ名) と、外見のメモを `text` に書く。外見タグと服装パターンが返る。
- `outfit`: `character_id` が必須。`text` に服装の説明を書く。服装キーとタグが返る。
- `rule` には `llm_rules` で見たルールの id か名前を渡す。空なら標準のテンプレート。

## 5. 時間と待ち方

- 画像1枚は数秒〜数十秒。Hires (`hires=true`) を使うと数倍かかる。`face_fix` / `hand_fix` (顔・手の描き直し、ADetailer 相当、comfyui のみ) は見つかった顔・手ごとに少し増える。
- `generate_*` はジョブを積んですぐ返る。続けて `wait_job` を呼ぶ。`timeout_sec` を過ぎると、その時点の途中経過を返す。**生成は続いているので、もう一度 `wait_job` を呼べば続きを待てる**。同じ生成を積み直さないこと。
- 多めに積むときは `progress` の `eta_sec` を見て、人に目安の時間を伝える。
- `wait_job` の縮小画像は `max_images` 枚まで (既定 4)。全部見たいときは `images` の path を `get_image` で1枚ずつ見る。

## 6. してはいけないこと・人に確認すること

- `stop_all` は GUI から人が積んだ生成も全部捨てる。**自分が積んだものだけ止めたいときは `cancel_job`** を使う (待機中のものだけ取り消せる)。`stop_all` は人の了承をもらってから使う。
- `run_recipe(mode="full")` や、`count` × コマ数が多い生成 (目安 20 枚超) は、枚数を伝えて了承をもらってから。
- ライブラリ (キャラ・シチュ・表情) の登録・編集・削除、画像の削除、設定の変更は MCP ではできない。必要なら人に GUI での作業を頼む。
- 依頼文 (`text`) の内容や生成の方針は、人の指示に沿って決める。

## 7. エラーのとき

| 症状 | 対処 |
|---|---|
| 「接続できません」 | server.py が起動していない。人に `start_editor.bat` の起動を頼む |
| 「キャラ 'x' が見つかりません」「シチュエーション 'x' が見つかりません」 | `list_library` で正しい id を確かめる |
| 「服装 'x' がありません」 | `list_library("characters")` の `outfits` にあるキーを使う |
| 「停止処理中です」(409) | 少し待ってから積み直す |
| LLM の 502「valid JSON」系 | もう一度 `llm_generate` を呼ぶ。続くなら `text` を短くする |
| `wait_job` で `status: "error"` | `error` の文言を人に伝える (生成サーバー側の問題のことが多い) |
| `キュー項目 N の記録がありません` | サーバーが再起動された。`recent_images` で画像を探す |
