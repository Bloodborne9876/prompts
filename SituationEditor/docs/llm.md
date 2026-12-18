# ローカルLLM (🤖 LLM作成タブ)

サーバー側: 接続は `app/llm/client.py`、種類ごとの差分・履歴は `app/llm/kinds.py`、タグの正規化は `app/tags.py`、API は `app/routers/llm.py` / `app/routers/tags.py`。
画面側: `static/js/llm.js` (状態・接続・ルール/指示・一覧)、`llm_chat.js` (💬 チャット)、`llm_detail.js` (① 依頼 → ② 結果 → ③ 使う)。

## 接続

- 接続先は `settings.llm` (`baseUrl` 既定 `http://127.0.0.1:8080/v1` = Strata / `model` / `apiKey` / `temperature` / `maxTokens` / `timeoutSec` / `variationCount` / `promptDir` / `reasoningEffort`)。`reasoningEffort` は推論モデルの思考量で、Strata には `reasoning_effort` として送る (none / low / medium / high / xhigh。空ならサーバー既定 = 思考予算いっぱいまで考える。OpenRouter には送らない。チャットは `llm.chat.reasoningEffort` で上書き可)。effort はプロンプトに指示を足すだけで長い依頼では守られないので、思考の上限は `reasoningBudget` (トークン数、Strata の `reasoning_budget_tokens`) で打ち切る。未指定だと Strata は `max_tokens` の 3/4 まで考える (none のときは送らない)。OpenAI 互換 `POST /chat/completions` と `GET /models` を使う。API 依存は `LlmClient` に隔離
- OpenRouter 切替: `settings.llm.provider` (`"local"` / `"openrouter"`、GUI の「☁ OpenRouter」チェックで書き換え) と `settings.llm.openrouter` (`baseUrl` / `model`、temperature 等は未指定なら `llm` 直下を継承)。`llm_effective_cfg()` が接続設定を組み立てる。API キーは git 管理外の `data/secrets.json` の `openrouterApiKey` (または環境変数 `OPENROUTER_API_KEY` / `llm.openrouter.apiKey`) で、settings.json には書かない。リモートなので `GPU_GATE` を通さず画像生成と並行する。接続確認は `/key` でキーも検証し残高を返す
- `POST /api/llm/generate` `{kind, mode, input, provider?, model?, existing?}` → `{draft, warnings, raw, model}`。`GET /api/llm/models` は接続確認

## 種類・テンプレート・返答の読み取り

- 種類ごとの差分 (出力 JSON Schema / テンプレート変数 / 正規化) は `LLM_KINDS` に集約。kind は character / outfit / situation、mode は create / refine (refine は API とテンプレートのみで UI 未実装)。新しい種類はここに足す
- `response_format: json_schema` で形を固定 (400 で拒否されたら json_object で再試行)。返答は `parse_llm_json()` で思考タグ・コードフェンスを除いて読む
- Strata は文法で縛らず事後検証するだけなので、モデルが値の開き引用符を落とす (`"note":説明文"`、キャラの outfits で頻発) と 502 `model did not return valid JSON` になる。その場合は response_format なしでスキーマを system に書き足して取り直し、`repair_llm_json()` (引用符補完・不正エスケープの二重化) で読む
- テンプレート (`data/llm/*.md`) では括弧をエスケープさせない (`\(` は JSON の不正エスケープになる)。`name (series)` のエスケープは正規化側で付ける。system 節の末尾に `LLM_FIXED_RULES` が必ず付く

## タグの正規化 (`app/tags.py`)

- タグは `_`→空白・小文字化・`name (series)` の括弧エスケープ・重複除去。`LLM_BLOCKED_WORDS` に当たるタグは除外して warning (level `blocked`)、タグ辞書に無いものは削除せず warning (`unknown`)。その前に、辞書の別名は正式名に、ハイフン・空白・`_` の違いだけのもの (`half closed eyes`) は `tag_loose_key()` で辞書の表記に直す (level `info`)。id は slug 化して既存と重ならないようにする
- 辞書に無いタグ (`unknown`) は ② にタグごとの行を出し (`llmUnknownHtml` / `llmBindUnknown`)、近い辞書タグの候補ボタン・「辞書で探す」入力 (タグ補完付き)・✕ 消す・このまま (警告だけ消す)・📖 辞書に追加 で直せる。書き換えは結果のタグ欄にある同じタグ全部 (`llmTagSlots`)
- 候補・打ち直し・✕ 消すで直すと GUI が `POST /api/tags/fixes` `{tag, to}` (to = 差し替え先の配列、空 = 消す、null = 記録を消す) で `data/tag_fixes.json` に「元のタグ → 直し方」を覚え、以後の正規化 (`normalize_tag_text`、辞書に無いタグだけ) で自動で同じように直し (level `info`)、LLM の system にも `llm_tag_fix_rules()` で一覧を付ける (回数の多い順に `LLM_TAG_FIX_RULES_MAX` 件)。一覧と削除は「⚙」画面の「🔁 覚えたタグの直し方」
- 「辞書に追加」は `POST /api/tags/add` `{tags}` で自前の追加辞書 `data/user_tags.csv` (danbooru.csv と同じ列、件数 0) に追記し、起動中の `TAGS` にも足すので再起動なしで ⚠ 判定・タグ補完・`/api/tags/check` に効く (GUI はほかの依頼の同じ ⚠ も消す)。`load_tags()` は tagcomplete の CSV の後にこれを読む。tagcomplete 側の CSV は書き換えない
- `TAGS` は起動時に差し替わるので、ほかのモジュールからは `from app import tags as tagdb` → `tagdb.TAGS` で読む
- 候補は `POST /api/tags/suggest` `{tags, limit}` → `suggest_tags()`: 綴りの近いもの (difflib) を先に、次に単語の重なり (正式名・別名の単語。複数形の s をそろえ、辞書に無い単語は頭に当たる単語で半分) − 余計な単語数 の大きい順。絵師・メタのカテゴリ (`TAG_CATEGORY`、`load_tags()` が danbooru.csv の2列目から作る) は候補にしない

## 画面

- 上 = 作る種類 (`llmKind`) の切替、左 = その種類の依頼一覧 (`renderLlmList`、新しい順 = `llm_requests.json` の先頭が最新、登録済みは既定で隠す)、右 = 選択中の依頼 (`renderLlmDetail`) を「① 依頼する (ルール・指示の呼び出し・入力・作成/案の数) → ② 結果を直す → ③ 使う (登録・画像生成の枚数/seed共通/自動生成・フリーで試す)」の順に並べる。LLM 側の設定は ①、画像生成の設定は ③ にだけ置く。ルール・登録した指示・送信履歴・接続先は「⚙ ルール・指示・接続」の別画面 (`toggleLlmSettings`)。依頼の状態が変わったら `llmRefresh(req)` (一覧を更新し、表示中なら右側も描き直す)
- ルール (= 登録システムプロンプト。画面上の呼び名は「ルール」): `data/llm_prompts.json` の `systems [{id, kind, name, text}]` (GUI が書く)。① の「📜 ルール」で選ぶと GUI が本文ごと `system: {id, name, text}` で送り、サーバーはテンプレートの `## system` の代わりに使う (`{{変数}}` 置換と `LLM_FIXED_RULES` 付加は同じ)。空・未選択なら標準 (テンプレート)。「⚙」画面の「新規」は `GET /api/llm/template/{kind}` の system 節を下敷きにする
- 指示の登録/履歴: 「指示」= 入力のうち `LLM_KINDS[kind]["instr"]` の欄 (`static/js/llm.js` の `LLM_INSTR_FIELDS` と同じにする。キャラ・服装の選択は含めない)。`llm_prompts.json` の `instructions` に名前付きで登録でき、送信時にサーバーが `llm_record_history()` で `data/llm_history.json` の先頭に追記する (同じ種類・同じ指示は最新1件に集約、最大 `LLM_HISTORY_MAX` 件)。① の「📚 前の指示を呼び出す」で入力欄に読み込む
- 登録 (data/*.json への追加) は GUI 側。結果欄はすべて手で編集でき、シチュのプレビューは `composePrompt()` を使う
- 右側のテキストボックス (状況・base・説明・タグ・variations) は最初 10 行 (`LLM_TA_ROWS`)。手で変えた高さは欄ごと (`data-in` / `data-r`) に localStorage `llmTextareaHeights` へ覚え、描き直し (🔁 作り直す・作成完了・依頼の切替) の後も当て直す

## 画像生成・コマ数・案の数

- ③ の「🎨 画像を生成 ×N枚」で結果のプロンプトを `/api/generate-free` に積む (`llmQueueGen()`。サイズは結果の既定、steps/同時生成/Hires/Spectrum はフリータブの値。フリータブの入力欄は書き換えない)。シチュは variations を上から順に全コマ積む (各コマ N 枚)。「seed 共通」ON なら行ごとにランダムな seed S を全コマに送り、各コマの i 枚目が S+i でそろう (seed 指定なので同時生成のまとめは効かない)。OFF ならランダム
- シチュの「コマ数」(`input.frames`、0〜12、0 = 任せる): 指定すると1回の LLM 呼び出しで、状況に書いた動作 (例「立つ → 座る → おじぎ」) を順番どおり、ちょうど N 件の variations で返させる (`_situation_vars()` がテンプレ変数 `{{frames}}` / `{{variationRule}}` を切り替える)。コマ指定時は variations の重複除去をせず、件数が違えば warning を出す (切り詰めない)。結果の `frames` は表示用で、登録時には保存しない
- GPU の排他は docs/generation.md。`/api/llm/generate` は実行中の画像ジョブの終了を待ってから Strata に投げる
- シチュの「案の数」N (`req.batchN`): 同じ依頼を N 回順に LLM へ送り、2案目以降は一覧の直下に新しい依頼 (status `queued`) を作る。③ の「作成したら自動で生成」(`req.autoGen`) なら全案作り終えてからまとめてキューに積む (LLM と画像生成を交互にするとモデル載せ替えが毎回起きるため)。未登録下書き同士の id 重複は `uniqLlmSituId()` で `_2` などを付けて避ける。一覧下の「🎨 未登録の結果をまとめて生成」は status `done` の依頼を一括投入
- 依頼行はサーバー側でも増える (`POST /api/llm/requests` が `llm_requests.json` の先頭に足す。MCP の `llm_generate` が使う)。GUI は依頼を丸ごと保存するので、`persistLlmRequests()` は保存前に `pullLlmRequests()` でサーバーにだけある行を取り込む (GUI で消した行は `llmDeletedIds` で除く)。タブ表示時も取り込む

## 💬 チャット (自由会話)

- 上部の「💬 チャット」で依頼とは別の画面 (`#llmChatView`、`llmChatMode`) に切り替わる。会話は `data/llm_chats.json` の `chats [{id, title, system, messages[{role, content, think?, model?, error?, stopped?, finish?}], updatedAt}]` (GUI が丸ごと書く、最近使った順)
- `POST /api/llm/chat` `{messages, system?, provider?, model?}` は NDJSON のストリーム (`{wait}` GPU 待ち / `{model}` / `{text}` / `{think}` = reasoning_content / 最後に `{done, finish}` か `{error}`)。API 依存は `LlmClient.chat_stream()`。接続先・モデルは依頼と同じ (⚙)、温度・最大トークンは `settings.llm.chat` の `temperature` / `maxTokens` で上書き可。ローカルなら `GPU_GATE.llm()` を握る
- ■ 停止 (fetch の abort) で切断されたとき Starlette は yield で止まったジェネレーターを閉じないので、`ClosingStreamingResponse` (`app/routers/llm.py`) が `aclose()` して LLM 接続と `GPU_GATE` を確実に解放する (これが無いと停止後に画像生成が再開しない)
- 本文中の `<think>` は GUI (`lcSplitThink`) で思考に分け、送り返すときは外す
