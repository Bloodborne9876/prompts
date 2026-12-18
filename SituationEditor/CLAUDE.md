# CLAUDE.md — SituationEditor

## プロジェクト概要

画像生成バックエンド (ComfyUI か SD WebUI Forge Neo。`settings.json` の `backend` で切り替え) を使い、キャラ × 服装 × シチュエーションの組み合わせ（レシピ）からイラストを一括生成するツール。
ローカル LLM (Strata) / OpenRouter でキャラ・服装・シチュエーションの下書きも作れる。
FastAPI サーバー (`server.py`) + シングルページ GUI (`editor.html`) の構成。

## 起動

```
start_editor.bat          # = python server.py → http://127.0.0.1:8861
```

ヘッダーの「🔄 再起動」(`POST /api/restart`) で同じコンソールのまま server.py を起動し直せる。`start_editor.bat` が環境変数 `SITUATION_EDITOR_LAUNCHER=1` を立て、終了コード 3 (`RESTART_EXIT_CODE`) なら `python server.py --restarted` をやり直すループで動かしているときだけ有効 (`GET /api/ping` の `canRestart` でボタンを出す)。`--restarted` ではブラウザを開かず、同じポートが空くのを待つ。生成の実行中・待機中・LLM の実行中は 409 で確認してから `force` で止める (キューはメモリのみで消える)。GUI は `/api/ping` の `startedAt` が変わったら画面を読み直す。start_editor.bat は Shift-JIS + CRLF

前提は `settings.json` の `backend` で決まる:

- `"webui"`: SD WebUI Forge Neo が `:7860` で起動済み
- `"comfyui"`: ComfyUI (`:8188`) と **comfy-api-proxy** (`:8189`, `start_comfy_proxy.bat`) が起動済み

### ComfyUI バックエンド (Comfy API v2)

- 生成は `POST /api/v2/jobs` (API形式ワークフロー) → `GET /api/v2/jobs/{id}` ポーリング → 出力画像取得。停止は `POST .../cancel`。API 依存は `server.py` の `ComfyV2Client` に隔離
- ワークフローは `data/workflows/<settings.comfy.workflow>` (ComfyUI で「Save (API Format)」した JSON)。UI 形式は不可
- `settings.comfy.nodes` で「役割 → ノードの `_meta.title` (または ID)」を対応付け、`build_comfy_workflow()` が値だけ差し替える。必須: positive / negative / seed / width / height。任意: steps (フリータブの steps 指定時のみ上書き) / cfg / lora / output / batch (バッチサイズ。未指定ならバッチ生成不可) / hires / hiresSteps / hiresDenoise / hiresCfg (Hires テンプレの infotext 用、読むだけ)
- モデル: 生成するタブごとに選ぶ。レシピタブの「モデル」(`rModel`) は `recipe.model` に保存、フリータブの「モデル」(`frModel`) は localStorage に記憶し、LLM作成の画像生成もフリータブの値を使う。空 = テンプレのまま。GUI は `/api/generate-free` に `body.model` を送り、`/api/generate` は `body.model` > `recipe.model` を使う。`settings_with_model()` が積む時点の settings の `comfy.model` に入れ (キューの項目は積んだ時点の settings を持つので、積み済みの分はあとで変えても変わらない)、`build_comfy_workflow()` がモデル読み込みノード (`settings.comfy.nodes.model`、未指定なら最初の UNETLoader / CheckpointLoaderSimple、`comfy_model_node()`) の `unet_name` / `ckpt_name` を差し替える。通常・Hires の両テンプレに効き、infotext の `Model:` も差し替え後の名前。model を送らない呼び出し (MCP など) はテンプレのまま (settings.json に `comfy.model` があっても使わない。タブの「テンプレのまま」と食い違わないように)。選択肢は `GET /api/models` (ローダーの `/object_info` の一覧)。WebUI バックエンドでは欄を出さない
- steps・cfg・sampler・Spectrum・Hires などは**テンプレ側の値が正** (`settings.generation` は WebUI 専用)。GUI の Spectrum チェックは comfyui では無視される。HiresFix チェックは `settings.comfy.workflowHires` のテンプレへの切替として働く。`txt2img_hires.json` は A1111 と同じ2パス構成: VAEDecode → アップスケーラ (`UpscaleModelLoader`, title `HiresFix`) → `Hires Scale` 倍まで縮小 (倍率はモデルの拡大率から自動計算、4x/2x どちらのモデルでも可) → VAEEncode → 2つ目の KSampler (`Hires Steps` / `Hires Denoise` / `Hires CFG`、モデルは Spectrum パッチ前の LoRA 出力) → VAEDecode。値は ComfyUI でテンプレを編集して変える。infotext には `comfy.nodes.hires` のアップスケーラ名、出力サイズから逆算した倍率 (`Hires upscale:`)、`hiresSteps` / `hiresDenoise` / `hiresCfg` ロールの値 (`Hires steps` / `Denoising strength` / `Hires CFG Scale`) を入れる
- `{a|b}` / `__wildcard__` は ImpactWildcardProcessor がサーバー側で展開する。`{2-5$$a|b}` は `to_impact_wildcard()` で `{2-5$$, $$a|b}` に変換 (WebUI と同じ ", " 区切りにするため)
- `<lora:名前:重み>` は `extract_loras()` で抜き出して Power Lora Loader (rgthree) の `lora_N` に差し込む。名前は ComfyUI の LoRA 一覧 (`/object_info/LoraLoader`) から stem で解決
- LoRA 名の補完: `class="tagcomp"` の欄でキャレットの前が `<名前` / `<lora:名前` のとき (`tcLoraToken`)、タグの代わりに `GET /api/loras?q=&limit=&refresh=` の候補を出し、`<lora:名前:1>, ` を差し込む (既存タグの途中で選び直すと閉じ `>` まで置き換えて重みは残す)。一覧は `lora_catalog()` が backend に合わせて ComfyUI (`comfy_lora_names()`) か WebUI (`/sdapi/v1/loras`) から取り、`LORA_CATALOG_TTL` (300秒) キャッシュ。同じ stem は1件にまとめ、ComfyUI では `comfy_resolve_lora()` と同じく Anima 系フォルダの方を残す。並びは名前の前方一致 → 部分一致 → フォルダ名一致 → activation text 一致。LoRA 名は括弧をエスケープしない。LoRA と同じフォルダの `同名.json` (WebUI の LoRA 編集 / Civitai Helper 形式) があれば `lora_sidecar()` が `activation text` / `preferred weight` / `notes` を読み、候補に表示して、確定時に重み (無ければ 1) とタグ直後の activation text に使う (同じ文が欄にあれば入れない。`||` 区切りは区切りごとに別候補)。ComfyUI の実フォルダは `/internal/folder_paths` の `loras` から引く
- 結果の PNG に `build_infotext()` で A1111 形式 infotext を合成して `parameters` チャンクに書く (ギャラリー/PNG情報が依存)。ComfyUI の `prompt` チャンクも残す
- `previewOnly: true` で SaveImage を PreviewImage に差し替え、ComfyUI 側 output との二重保存を避ける
- `seed < 0` は送信前にサーバーで確定する (ComfyUI はシードを返さないため)
- バッチ生成: `recipe.batchSize` (フリータブの「同時生成」) > 1 なら、`run_generation()` がプロンプト/サイズ/steps/folder が同じで seed がランダム (<0) の連続ジョブをまとめ (seed 指定ジョブはまとめず1枚ずつ)、1ジョブで `batch` ノードに枚数を入れて生成する。バッチ内は先頭ジョブの seed を共有し、infotext に `Batch size` / `Batch pos` を入れる (2枚目以降は seed 単独で再現不可)。ワイルドカード展開もバッチ内で共通。WebUI バックエンドでは無視
- モデル共有は `ComfyUI/extra_model_paths.yaml` で WebUI の `models` を参照
- `scripts/Invoke-Generate.ps1` / `verify_shift.py` は WebUI 専用

### ローカルLLM (🤖 LLM作成タブ)

- 接続先は `settings.llm` (`baseUrl` 既定 `http://127.0.0.1:8080/v1` = Strata / `model` / `apiKey` / `temperature` / `maxTokens` / `timeoutSec` / `variationCount` / `promptDir` / `reasoningEffort`)。`reasoningEffort` は推論モデルの思考量で、Strata には `reasoning_effort` として送る (none / low / medium / high / xhigh。空ならサーバー既定 = 思考予算いっぱいまで考える。OpenRouter には送らない。チャットは `llm.chat.reasoningEffort` で上書き可)。effort はプロンプトに指示を足すだけで長い依頼では守られないので、思考の上限は `reasoningBudget` (トークン数、Strata の `reasoning_budget_tokens`) で打ち切る。未指定だと Strata は `max_tokens` の 3/4 まで考える (none のときは送らない)。OpenAI 互換 `POST /chat/completions` と `GET /models` を使う。API 依存は `server.py` の `LlmClient` に隔離
- OpenRouter 切替: `settings.llm.provider` (`"local"` / `"openrouter"`、GUI の「☁ OpenRouter」チェックで書き換え) と `settings.llm.openrouter` (`baseUrl` / `model`、temperature 等は未指定なら `llm` 直下を継承)。`llm_effective_cfg()` が接続設定を組み立てる。API キーは git 管理外の `data/secrets.json` の `openrouterApiKey` (または環境変数 `OPENROUTER_API_KEY` / `llm.openrouter.apiKey`) で、settings.json には書かない。リモートなので `GPU_GATE` を通さず画像生成と並行する。接続確認は `/key` でキーも検証し残高を返す
- `POST /api/llm/generate` `{kind, mode, input, provider?, model?, existing?}` → `{draft, warnings, raw, model}`。`GET /api/llm/models` は接続確認
- 種類ごとの差分 (出力 JSON Schema / テンプレート変数 / 正規化) は `LLM_KINDS` に集約。kind は character / outfit / situation、mode は create / refine (refine は API とテンプレートのみで UI 未実装)。新しい種類はここに足す
- `response_format: json_schema` で形を固定 (400 で拒否されたら json_object で再試行)。返答は `parse_llm_json()` で思考タグ・コードフェンスを除いて読む
- Strata は文法で縛らず事後検証するだけなので、モデルが値の開き引用符を落とす (`"note":説明文"`、キャラの outfits で頻発) と 502 `model did not return valid JSON` になる。その場合は response_format なしでスキーマを system に書き足して取り直し、`repair_llm_json()` (引用符補完・不正エスケープの二重化) で読む
- テンプレートでは括弧をエスケープさせない (`\(` は JSON の不正エスケープになる)。`name (series)` のエスケープは正規化側で付ける
- 正規化: タグは `_`→空白・小文字化・`name (series)` の括弧エスケープ・重複除去。`LLM_BLOCKED_WORDS` に当たるタグは除外して warning (level `blocked`)、タグ辞書に無いものは削除せず warning (`unknown`)。その前に、辞書の別名は正式名に、ハイフン・空白・`_` の違いだけのもの (`half closed eyes`) は `tag_loose_key()` で辞書の表記に直す (level `info`)。id は slug 化して既存と重ならないようにする
- 辞書に無いタグ (`unknown`) は ② にタグごとの行を出し (`llmUnknownHtml` / `llmBindUnknown`)、近い辞書タグの候補ボタン・「辞書で探す」入力 (タグ補完付き)・✕ 消す・このまま (警告だけ消す)・📖 辞書に追加 で直せる。候補・打ち直し・✕ 消すで直すと GUI が `POST /api/tags/fixes` `{tag, to}` (to = 差し替え先の配列、空 = 消す、null = 記録を消す) で `data/tag_fixes.json` に「元のタグ → 直し方」を覚え、以後の正規化 (`normalize_tag_text`、辞書に無いタグだけ) で自動で同じように直し (level `info`)、LLM の system にも `llm_tag_fix_rules()` で一覧を付ける (回数の多い順に `LLM_TAG_FIX_RULES_MAX` 件)。一覧と削除は「⚙」画面の「🔁 覚えたタグの直し方」。「辞書に追加」は `POST /api/tags/add` `{tags}` で自前の追加辞書 `data/user_tags.csv` (danbooru.csv と同じ列、件数 0) に追記し、起動中の `TAGS` にも足すので再起動なしで ⚠ 判定・タグ補完・`/api/tags/check` に効く (GUI はほかの依頼の同じ ⚠ も消す)。`load_tags()` は tagcomplete の CSV の後にこれを読む。tagcomplete 側の CSV は書き換えない。書き換えは結果のタグ欄にある同じタグ全部 (`llmTagSlots`)。候補は `POST /api/tags/suggest` `{tags, limit}` → `suggest_tags()`: 綴りの近いもの (difflib) を先に、次に単語の重なり (正式名・別名の単語。複数形の s をそろえ、辞書に無い単語は頭に当たる単語で半分) − 余計な単語数 の大きい順。絵師・メタのカテゴリ (`TAG_CATEGORY`、`load_tags()` が danbooru.csv の2列目から作る) は候補にしない
- テンプレート (`data/llm/*.md`) は system 節の末尾に `LLM_FIXED_RULES` が必ず付く
- 画面構成: 上 = 作る種類 (`llmKind`) の切替、左 = その種類の依頼一覧 (`renderLlmList`、新しい順 = `llm_requests.json` の先頭が最新、登録済みは既定で隠す)、右 = 選択中の依頼 (`renderLlmDetail`) を「① 依頼する (ルール・指示の呼び出し・入力・作成/案の数) → ② 結果を直す → ③ 使う (登録・画像生成の枚数/seed共通/自動生成・フリーで試す)」の順に並べる。LLM 側の設定は ①、画像生成の設定は ③ にだけ置く。ルール・登録した指示・送信履歴・接続先は「⚙ ルール・指示・接続」の別画面 (`toggleLlmSettings`)。依頼の状態が変わったら `llmRefresh(req)` (一覧を更新し、表示中なら右側も描き直す)
- ルール (= 登録システムプロンプト。画面上の呼び名は「ルール」): `data/llm_prompts.json` の `systems [{id, kind, name, text}]` (GUI が書く)。① の「📜 ルール」で選ぶと GUI が本文ごと `system: {id, name, text}` で送り、サーバーはテンプレートの `## system` の代わりに使う (`{{変数}}` 置換と `LLM_FIXED_RULES` 付加は同じ)。空・未選択なら標準 (テンプレート)。「⚙」画面の「新規」は `GET /api/llm/template/{kind}` の system 節を下敷きにする
- 指示の登録/履歴: 「指示」= 入力のうち `LLM_KINDS[kind]["instr"]` の欄 (editor.html の `LLM_INSTR_FIELDS` と同じにする。キャラ・服装の選択は含めない)。`llm_prompts.json` の `instructions` に名前付きで登録でき、送信時にサーバーが `llm_record_history()` で `data/llm_history.json` の先頭に追記する (同じ種類・同じ指示は最新1件に集約、最大 `LLM_HISTORY_MAX` 件)。① の「📚 前の指示を呼び出す」で入力欄に読み込む
- 登録 (data/*.json への追加) は GUI 側。結果欄はすべて手で編集でき、シチュのプレビューは `composePrompt()` を使う
- 画像生成: ③ の「🎨 画像を生成 ×N枚」で結果のプロンプトを `/api/generate-free` に積む (`llmQueueGen()`。サイズは結果の既定、steps/同時生成/Hires/Spectrum はフリータブの値。フリータブの入力欄は書き換えない)。シチュは variations を上から順に全コマ積む (各コマ N 枚)。「seed 共通」ON なら行ごとにランダムな seed S を全コマに送り、各コマの i 枚目が S+i でそろう (seed 指定なので同時生成のまとめは効かない)。OFF ならランダム
- シチュの「コマ数」(`input.frames`、0〜12、0 = 任せる): 指定すると1回の LLM 呼び出しで、状況に書いた動作 (例「立つ → 座る → おじぎ」) を順番どおり、ちょうど N 件の variations で返させる (`_situation_vars()` がテンプレ変数 `{{frames}}` / `{{variationRule}}` を切り替える)。コマ指定時は variations の重複除去をせず、件数が違えば warning を出す (切り詰めない)。結果の `frames` は表示用で、登録時には保存しない
- GPU の排他 (`server.py` の `GpuGate` / `GPU_GATE`): LLM と画像生成を同じ GPU で同時に走らせると VRAM が溢れて両方とも桁違いに遅くなる (Strata 90 tok/s → 10 tok/s 台、画像もほぼ停止) ため、`/api/llm/generate` は実行中の画像ジョブ (1枚/1バッチ) の終了を待ってから Strata に投げ、`run_generation()` は LLM の実行中・開始待ちの間と終了後 `LLM_GRACE_SEC` (5秒、件数 N の連続送信の合間に割り込ませないため) は次のジョブを始めない。待機中は進捗の current に「LLM の応答待ち」と出る
- シチュの「案の数」N (`req.batchN`): 同じ依頼を N 回順に LLM へ送り、2案目以降は一覧の直下に新しい依頼 (status `queued`) を作る。③ の「作成したら自動で生成」(`req.autoGen`) なら全案作り終えてからまとめてキューに積む (LLM と画像生成を交互にするとモデル載せ替えが毎回起きるため)。未登録下書き同士の id 重複は `uniqLlmSituId()` で `_2` などを付けて避ける。一覧下の「🎨 未登録の結果をまとめて生成」は status `done` の依頼を一括投入
- 依頼行はサーバー側でも増える (`POST /api/llm/requests` が `llm_requests.json` の先頭に足す。MCP の `llm_generate` が使う)。GUI は依頼を丸ごと保存するので、`persistLlmRequests()` は保存前に `pullLlmRequests()` でサーバーにだけある行を取り込む (GUI で消した行は `llmDeletedIds` で除く)。タブ表示時も取り込む
- 💬 チャット (自由会話): 上部の「💬 チャット」で依頼とは別の画面 (`#llmChatView`、`llmChatMode`) に切り替わる。会話は `data/llm_chats.json` の `chats [{id, title, system, messages[{role, content, think?, model?, error?, stopped?, finish?}], updatedAt}]` (GUI が丸ごと書く、最近使った順)。`POST /api/llm/chat` `{messages, system?, provider?, model?}` は NDJSON のストリーム (`{wait}` GPU 待ち / `{model}` / `{text}` / `{think}` = reasoning_content / 最後に `{done, finish}` か `{error}`)。API 依存は `LlmClient.chat_stream()`。接続先・モデルは依頼と同じ (⚙)、温度・最大トークンは `settings.llm.chat` の `temperature` / `maxTokens` で上書き可。ローカルなら `GPU_GATE.llm()` を握る。■ 停止 (fetch の abort) で切断されたとき Starlette は yield で止まったジェネレーターを閉じないので、`ClosingStreamingResponse` が `aclose()` して LLM 接続と `GPU_GATE` を確実に解放する (これが無いと停止後に画像生成が再開しない)。本文中の `<think>` は GUI (`lcSplitThink`) で思考に分け、送り返すときは外す

## MCP サーバー (mcp_server.py)

muse などのエージェントから操作するための MCP サーバー。`server.py` の HTTP API を呼ぶだけの薄いラッパーで、生成キュー・GPU 排他は `server.py` 側にある (import して直接呼ばない)。`pip install "mcp>=2.3,<3"` (2.x の `MCPServer` を使う。1.x の FastMCP ではない)

- 起動: クライアントの設定から `python C:\temp\sell\SituationEditor\mcp_server.py` (stdio)。`--http` で Streamable HTTP (`http://127.0.0.1:8862/mcp`、ポートは `SITUATION_EDITOR_MCP_PORT`)。接続先は `SITUATION_EDITOR_URL` > `settings.editorPort`。server.py が起動済みであること
- エージェント向けの説明書は `MCP_GUIDE.md` (`read_guide` ツールで返す)。ツールを増やしたり変えたりしたら説明書も直す
- ツール: ライブラリ (`list_library` / `get_library_item` / `search_tags` / `check_tags`)、プロンプト (`compose_prompt` / `plan_recipe` / `get_image_prompt`)、LLM (`llm_status` / `llm_rules` / `llm_requests` / `llm_get_request` / `llm_generate`)、生成 (`generate_free` / `generate_situation` / `run_recipe` / `wait_job` / `progress` / `cancel_job` / `stop_all`)、画像 (`recent_images` / `get_image`)
- 想定内の失敗は `EditorError` (= `ToolError`) で投げる。それ以外の例外は文言がクライアントに届かない
- `compose_prompt` / `generate_situation` は一時レシピを `POST /api/plan` (`format: "json"`) に通すので実生成と同じ合成になる。LLM の未登録下書きは `situations` に入れて渡す (同じ id の登録済みより優先)。キャラ・服装の下書きは GUI の `llmFreePayload()` と同じ組み立て
- `wait_job` は `GET /api/queue/{id}` (`JOB_RESULTS`) をポーリングし、画像は JPEG に縮小して返す
- 入れていないもの: 画像削除・settings の書き換え・`/api/data` への丸ごと書き込み。LLM の結果のライブラリ登録は GUI で人が行う

## 技術スタック

- **サーバー**: Python 3 / FastAPI / uvicorn
- **フロントエンド**: バニラ HTML + JS (今は editor.html 1ファイル、フレームワークなし。分割予定: Issue #6)
- **画像処理**: Pillow (PNG infotext 埋め込み)
- **外部API**: 画像生成は ComfyUI (comfy-api-proxy 経由の Comfy API v2) か SD WebUI Forge Neo `/sdapi/v1/txt2img`
  LLM は OpenAI 互換の `/chat/completions` / `/models` (ローカル Strata / OpenRouter)

## ディレクトリ構成

```
server.py              サーバー本体 (配信 / ファイルIO / タグ補完 / 生成エンジン)
editor.html            GUI (サーバーから配信)
mcp_server.py          MCP サーバー (server.py の API を呼ぶラッパー。下記「MCP サーバー」)
start_editor.bat       起動ランチャー
data/
  settings.json        API URL / サイズプリセット / 生成パラメータ / ポート
  characters.json      キャラ定義 (base + 服装パターン outfits + 服装メモ outfitNotes + LLM に渡す説明 description + 任意の source)
  situations.json      シチュエーションライブラリ (category で分類、tags[] でタグ絞り込み可、LLM 由来は source 付き)
  llm_requests.json    LLM作成タブの依頼行 (kind / input / systemId / status / result / warnings)
  llm_prompts.json     LLM作成タブで登録したシステムプロンプト (systems) と指示 (instructions)
  llm_history.json     LLM作成タブの送信履歴 (サーバーが追記)
  llm_chats.json       LLM作成タブの 💬 チャットの会話 (GUI が書く)
  tag_fixes.json       辞書に無いタグを人が直した記録 (サーバーが書く。次から自動で直し、LLM にも渡す)
  user_tags.csv        自前の追加タグ辞書 (LLM作成タブの「📖 辞書に追加」で追記。tagcomplete の辞書に足して読む)
  llm/*.md             LLM への指示文テンプレート (character / outfit / situation。"## system" / "## create" / "## refine" 節)
  faces.json           表情プリセット (ワイルドカード記法 `__face/xxx__` や `2-5$${a,b,c}` も可)
  styles.json           フリータブ用のスタイル (よく使うポジ+ネガのプリセット) 保存先
recipes/*.json         レシピ = 1作品の設計図
output/                生成結果 (NN_シチュID/YYYYMMDD_HHMMSS_シード_ハッシュ8桁.png)
                        .gallery_index.json (タグ索引) / .image_scores.npz (画像スコア・埋め込み) / .image_tags.json (WD14 のタグ確率) もここ
                        フリータブ生成は output/_free/YYYYMMDD/ 配下
scripts/               CLI版生成・取り込み・検証・PNGプロンプト抽出スクリプト
library/               situations.json の可読エクスポート (自動生成)
```

`data/*.json` は `DATA_FILES = {settings, characters, situations, faces, styles, llm_requests, llm_prompts, llm_history, llm_chats, tag_fixes}` (server.py) で列挙されたものだけが `/api/data/{name}` 経由で読み書き可能。
settings 以外はファイルが無ければ `DATA_DEFAULTS` の空の骨組みを返す (`read_data()`)。サーバー内でも data を読むときは `read_data()` を使う。

## GUI タブ構成 (editor.html)

- **レシピ** — キャラ×シチュエーションの組み合わせで本生成 / ステップ単位生成 / テスト生成 (🧪) / DryRun (📄) / 再開 (⏩)
- **シチュエーション** — シチュエーションライブラリの編集。名前/id/タグ検索 + タグ絞り込みセレクトあり。一覧はカテゴリ (`settings.situationCategories` の順、末尾が受け皿) でグループ分け。旧データの `phase` は読み込み時に category として扱い、保存時に category へ移す
- **表情** — faces.json の編集
- **キャラ** — characters.json の編集 (base + 服装パターン + 説明)
- **🤖 LLM作成** — 自然文の依頼をローカルLLMに送り、返った下書きを編集して登録する。左に依頼一覧、右に ① 依頼 → ② 結果 → ③ 使う (下記「ローカルLLM」)。「💬 チャット」で自由会話もできる
- **フリー** — レシピを使わずプロンプト直打ちで生成する WebUI 的モード。ネガティブプリセットの上書き/新規保存/既定化/削除 (`updateSettingsOnDisk()` でディスクの最新 settings に適用して保存)、スタイル(よく使う)プリセットの保存/適用、「📝 シチュエーション化」(直接プロンプトをシチュエーションとして登録。2回目以降は前回との差分タグのみ自動採用) に対応
- **ギャラリー** — output/ 配下の生成画像を folder/日付/ファイル名で絞り込み表示、選択削除、PNG infotext 表示。「📊 スコア・似た画像」で CLIP スコア順・似た画像のまとめ (下記「画像スコア」)
- **設定** — settings.json の直接編集 (品質ヘッダ / ネガティブプリセット / サイズ / 生成パラメータ)

### 画像スコア・似た画像のまとめ (Issue #1)

- `server.py` の `ImageScorer` / `SCORER`。生成画像の CLIP 埋め込み (transformers の `CLIPModel`、`settings.scoring.model` 既定 `openai/clip-vit-large-patch14`) を計算し、`output/.image_scores.npz` に「キー (`src:相対パス`) → mtime_ns / aes / fid / 埋め込み (float16)」でキャッシュする。mtime が変わった画像は計算し直し、消えた画像は `/api/gallery` のときに落とす。モデルが変わったら埋め込みは捨てる
- 実画像 (2296 枚、CLIP-L、RTX 4090 で約3分) での目安: aes は中央値 7.5 前後。真っ黒・暗く濁った失敗画像が下位に来るが、白背景のシンプルな絵も低めに出る。似ている度 0.96 以上 ≒ ほぼ同じ構図 (既定)、0.92 前後 = 同じ場面の別ポーズ、0.88 = 同じキャラ・シチュ全体
- aes (見栄え) = `aestheticPositive` の文との類似度平均 − `aestheticNegative` との平均 ×100。文を変えると埋め込みから aes だけ計算し直す。fid (一致) = 画像とプロンプトのタグ (`extract_tags`) の類似度 ×100。どちらも目安で、手・顔の崩れは分からない
- 画像は CLIP の中央切り抜きで上下が切れないよう、正方形に余白を付けてから入れる (`_letterbox`)
- 計算は専用スレッド1本 (`_worker`)。画像生成の実行中 (`JOB["running"]`) は待ち、終わってからまとめて計算する。モデルは CPU に読み込み (初回ダウンロードも GPU を握らずに行う)、計算の間だけ `GPU_GATE.begin_image()` を握って GPU に載せる (`_image_busy` は数で持つ)。LLM (`GPU_GATE.llm()`) と画像生成 (`run_generation`) は始める前に `GPU_GATE.free_vram()` を呼び、`ImageScorer.offload_gpu()` が CLIP を CPU に戻して VRAM を空ける。`idleUnloadSec` 使わなければモデルを降ろす。キャッシュの保存失敗は落とさず次回に回す
- API: `POST /api/scores/analyze` `{items?, force?}` (items 省略でギャラリー全件) / `GET /api/scores/status` / `POST /api/scores/cancel` / `POST /api/scores/groups` `{items, threshold?}` → `{groups: [{rep, members[]}], missing}`。まとめは aes の高い順に見て、既存の代表と cosine ≥ threshold ならそのグループ、無ければ新しい代表 (貪欲法)。`/api/gallery` の各画像に `aes` / `fid` が付く
- `settings.scoring.auto: true` なら `run_generation()` が保存した画像をすぐ計算キューに積む (既定 false)
- GUI はギャラリーの `galScoredEntries()` (見栄え下限・並び替え・まとめ)。まとめは表示中の画像のキー列 + しきい値が変わったときだけ `/api/scores/groups` を呼ぶ。似た画像が半分を超えると件数欄に ⚠ (seed 固定や構図指定が強すぎるサイン、Issue #5)。設定は localStorage `situGalScore`

### 狙ったタグが出たかの確認 (Issue #3)

- `server.py` の `TagChecker` / `TAGCHECK`。WD14 タガー (ONNX、`onnxruntime` の CPU で動かすので GPU_GATE は使わない。1枚 1〜2 秒) で画像のタグ確率を出し、`output/.image_tags.json` に「キー → mtime / 確率 0.1 以上のタグ」と語彙 (selected_tags.csv のカテゴリ) をキャッシュする。しきい値を変えても計算し直さない
- モデルは `settings.tagger.modelDir` (model.onnx と selected_tags.csv のフォルダ。このマシンでは reForge の tagger 拡張が落とした `wd-eva02-large-tagger-v3`) か、空なら `tagger.repo` を HF キャッシュから (無ければダウンロード)。ほかに `threshold` (一般 0.35) / `characterThreshold` (0.85) / `ignore` / `auto` / `threads` (0 = コア数の半分)
- 照合 (`check_all`): ギャラリー索引のプロンプトのタグを辞書の別名・表記ゆれで正式名に寄せ (`tag_index()["loose"]`)、タガーの語彙にあるもの (レーティング以外) だけ確かめる。`/api/gallery` の画像に `tc: [確かめた数, [[出なかったタグ, 確率], ...]]` が付く
- API: `POST /api/tagcheck/analyze` / `GET /api/tagcheck/status` / `POST /api/tagcheck/cancel` / `GET /api/tagcheck/image?src=&path=`
- ImageScorer と TagChecker は共通の土台 `BackgroundAnalyzer` (計算キュー・専用スレッド・状態・キャッシュの出し入れ・prune) を使う。新しい解析を足すときもこれを継承する
- GUI はギャラリーの「🎯 狙いタグ確認」(`galTcFilterEntries` / `renderGalTcCloud`)。表示中の画像で出なかった回数の多いタグを雲に出し、クリックで絞り込む

### 生成キュー

`/api/generate`（レシピ）と `/api/generate-free`（フリー）は同じ `GEN_QUEUE` に積む共通キュー方式 (`server.py` の `queue_worker`)。
実行中でも追加投入でき、レシピとフリーのジョブを混在させて積める。`DELETE /api/queue/{id}` で待機中の項目を個別取消可能。
項目ごとの状態 (queued / running / done / error / stopped / cancelled) と生成した画像は `JOB_RESULTS` (メモリのみ、最新 200 件) に残り、`GET /api/queue/{id}` で引ける (実行中の項目 id は `JOB["entry_id"]`)。
フリータブにはキュー表示 UI (`renderFrQueue`) がある。停止処理中 (`JOB["stop"]`) の間だけ追加投入は 409 で弾かれる。

## 開発ルール

- 構成の方針は Issue #6 (https://github.com/Bloodborne9876/prompts/issues/6): server.py はモジュール + APIRouter、editor.html は index.html + static/css・js に分ける予定。新しい機能は大きなファイルに継ぎ足さず、別のファイル (モジュール / js) として足す。1 ファイルが 600〜800 行を超えたら分割を検討する。バンドラーは使わない
- ロジックを変える変更と、移すだけの変更はコミットを分ける
- 生成ロジックは `scripts/Invoke-Generate.ps1` と出力互換を維持する
- データファイル (`data/*.json`) のスキーマを変える場合は GUI 側のロード/セーブも合わせて修正する
- `output/` 配下は生成物なのでコミットしない
- タグ辞書は `settings.json` の `tagsDir` が指すローカルパス (SD WebUI の tagcomplete 拡張) に依存

## コーディング規約

- Python: UTF-8、インデント4スペース
- HTML/JS/CSS: editor.html 内にインライン、インデント2スペース
- コミットメッセージ・コメント: 日本語可
- JSON ファイル: `ensure_ascii=False`, `indent=2`

## 生成エンジンの重要ポイント

- `distilled_cfg_scale` (Forge Neo の Shift) を明示送信しないと API 既定 3.5 になり WebUI と絵柄がズレる
- Hires側 (`hr_distilled_cfg` / `hr_cfg`) は base の shift/cfg_scale と別値になりうるため、`settings.generation` の `hr_shift` / `hr_cfg` / `hr_second_pass_steps` を個別に設定できる。未指定だと `hr_cfg` は API 既定1 (base の cfg_scale を継承しない) になるため必ず明示送信する
- Calibrated Spectrum は `alwayson_scripts` で明示しないと UI 既定 (無効) になる
- `hr_additional_modules: ["Use same choices"]` を送らないと hires 時に VAE 等が外れる
- `useBreak` は既定 false。Qwen エンコーダ系モデル (hakushiMixAnima) では BREAK を入れない
- 出力ファイル名は `YYYYMMDD_HHMMSS_シード値_ハッシュ8桁.png` (ハッシュは日付+シードから決定論的に算出、時刻を含まないため resume 時に同一シードの既存ファイルを検出できる)
- `editor.html` の `composePrompt()` / `tagCommonPrompt()` / `resolveFaceKey()` は `server.py` の `resolve_jobs()` と**同一仕様を保つこと**（コード側にも明記）。片方だけ変えるとプレビューと実生成のプロンプトがズレる

## テスト / 検証

自動テストスイートはない。検証は以下で行う:

- `scripts/verify_*.py` — API 接続・パラメータ確認用の手動スクリプト
- `scripts/extract_png_prompts.py` — 既存PNG群の infotext からプロンプトを抽出しJSON化 (situations.json への取り込み判断の下調べ用、取り込み自体は別途手動)
- `scripts/migrate_*.py` — data/*.json のスキーマ移行用ワンショットスクリプト (過去のスキーマ変更時に一度だけ実行するもの。現行スキーマとの対応は都度要確認)
- GUI のテスト生成ボタン (🧪) — 1行分を生成して `output/<作品名>/_test/` に出力
- DryRun (📄) — 全プロンプトとシードをプレビュー表示
- フリータブでの構図・タグ試行 → 「📝 シチュエーション化」で直接ライブラリに取り込み
