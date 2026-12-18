# CLAUDE.md — SituationEditor

画像生成バックエンド (ComfyUI か SD WebUI Forge Neo。`settings.json` の `backend`) で、キャラ × 服装 × シチュエーションの組み合わせ (レシピ) からイラストを一括生成するツール。ローカル LLM (Strata) / OpenRouter で下書きも作れる。FastAPI (`server.py` + `app/`) + 素の JS の画面 (`index.html` + `static/`)。

## 起動

- `start_editor.bat` (= `python server.py` → http://127.0.0.1:8861)。終了コード 3 で抜けると同じコンソールで起動し直す (GUI の 🔄 再起動)
- `backend: "webui"` は Forge Neo (`:7860`)、`"comfyui"` は ComfyUI (`:8188`) + comfy-api-proxy (`:8189`) が起動済みであること
- 確認用は `.claude/launch.json` の `editor-verify` (:8871)

## 構成

```
server.py            起動だけ (app を作ってルーターを登録・再起動ループ)
app/config.py        パス・settings・read_data / write_json
app/gpu.py           GPU_GATE (LLM と画像生成の排他)
app/jobstate.py      生成キューの状態 (JOB / GEN_QUEUE / JOB_RESULTS)
app/tags.py          タグ辞書 (TAGS)・正規化・候補・tag_fixes
app/gallery.py       ギャラリー索引
app/analysis/        BackgroundAnalyzer (base) / CLIP スコア (score) / WD14 タグ確認 (tagcheck)
app/backends/        comfy (Comfy API v2) / webui / common (PNG 保存)
app/globallora.py    常時 LoRA (settings.globalLoras を全生成のプロンプトに足す)
app/recipes.py       resolve_jobs (レシピ → ジョブ)
app/jobs.py          run_generation / comfy_render / queue_worker
app/loras.py         LoRA 補完の一覧
app/llm/             client (LlmClient) / kinds (LLM_KINDS・履歴)
app/routers/*.py     API (機能ごとの APIRouter)
index.html           画面の骨組み
static/editor.css, static/js/<機能>.js, static/js/main.js (起動、最後に読む)
mcp_server.py        MCP サーバー (HTTP API を呼ぶだけ)
tests/               pytest
```

依存は一方向: config → gpu → jobstate → tags → gallery → analysis → backends → globallora → recipes → jobs → loras → llm → routers → server。循環 import を作らない。

## 詳しい説明 (必要なときだけ読む)

| 文書 | 内容 |
|---|---|
| [docs/gui.md](docs/gui.md) | 画面の構成・js ファイルの分け方・各タブ |
| [docs/data.md](docs/data.md) | data/*.json・recipes・output の中身 |
| [docs/generation.md](docs/generation.md) | 生成キュー・GPU 排他・WebUI の注意点・出力名・再起動 |
| [docs/comfyui.md](docs/comfyui.md) | ComfyUI バックエンド・モデル選択・顔・手の修正 (Detailer)・バッチ・LoRA |
| [docs/llm.md](docs/llm.md) | 🤖 LLM作成タブ・タグの正規化・チャット |
| [docs/scoring.md](docs/scoring.md) | 📊 画像スコア・似た画像 (Issue #1) |
| [docs/tagcheck.md](docs/tagcheck.md) | 🎯 狙いタグ確認 (Issue #3) |
| [docs/handcheck.md](docs/handcheck.md) | 🖐 手の崩れの点数化と作り直し (Issue #2) |
| [docs/mcp.md](docs/mcp.md) | MCP サーバー (説明書は MCP_GUIDE.md) |
| [docs/testing.md](docs/testing.md) | pytest・画面の確認手順・手動スクリプト |

## 開発ルール (Issue #6)

- 新しい機能は新しいモジュール (+ router + js) として足す。既存の大きなファイルに継ぎ足さない。1 ファイルが 600〜800 行を超えたら分割を検討する。バンドラーは使わない
- ロジックを変える変更と、移すだけの変更はコミットを分ける
- 生成ロジックは `scripts/Invoke-Generate.ps1` と出力互換を維持する
- `data/*.json` のスキーマを変える場合は GUI 側のロード/セーブも直す。`output/` はコミットしない
- 機能を変えたら該当する `docs/*.md` も直す。MCP のツールを変えたら `MCP_GUIDE.md` も直す
- 確認: `python -m pytest`。画面を触ったら docs/testing.md の手順で全タブを開いてコンソールエラーが無いこと

## 壊すと困る約束

- `static/js/core.js` の `composePrompt()` / `tagCommonPrompt()` / `resolveFaceKey()` は `app/recipes.py` の `resolve_jobs()` と**同一仕様**。片方だけ変えるとプレビューと実生成がズレる
- `static/js/llm.js` の `LLM_INSTR_FIELDS` は `app/llm/kinds.py` の `LLM_KINDS[kind]["instr"]` と同じにする
- 起動後に差し替わるグローバル (`TAGS`、`GEN_SEQ`) は持ち主のモジュール経由で読む (`tagdb.TAGS` / `jobstate.GEN_SEQ`)。`from ... import TAGS` は古いまま
- js はファイルごとのクラシックスクリプト。読み込み時に即実行するコードは前のファイルの名前だけを使い、起動処理は `main.js` に置く
- LLM と画像生成は `GPU_GATE` を通す (同時に走ると両方桁違いに遅くなる)
- `data/*.json` は `DATA_FILES` にあるものだけ `/api/data/{name}` で読み書きできる

## 規約

- Python: UTF-8、インデント4スペース。JSON は `ensure_ascii=False`, `indent=2`
- HTML/JS/CSS: インデント2スペース、フレームワークなし
- コミットメッセージ・コメント: 日本語可
