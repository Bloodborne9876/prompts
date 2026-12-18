# 生成エンジン・生成キュー・再起動

## 生成キュー

- `/api/generate`（レシピ）と `/api/generate-free`（フリー）は同じ `GEN_QUEUE` に積む共通キュー方式。状態は `app/jobstate.py`、消化は `app/jobs.py` の `queue_worker`、API は `app/routers/generate.py`
- 実行中でも追加投入でき、レシピとフリーのジョブを混在させて積める。`DELETE /api/queue/{id}` で待機中の項目を個別取消可能
- 項目ごとの状態 (queued / running / done / error / stopped / cancelled) と生成した画像は `JOB_RESULTS` (メモリのみ、最新 200 件) に残り、`GET /api/queue/{id}` で引ける (実行中の項目 id は `JOB["entry_id"]`)
- フリータブにはキュー表示 UI (`static/js/free.js` の `renderFrQueue`) がある。停止処理中 (`JOB["stop"]`) の間だけ追加投入は 409 で弾かれる
- 項目の番号 `GEN_SEQ` は起動後に書き換わるので、ほかのモジュールからは `jobstate.GEN_SEQ` で読む (`from app.jobstate import GEN_SEQ` は古い値のまま)

## 常時 LoRA (`settings.globalLoras`、`app/globallora.py`)

- ターボ・絵柄調整など、すべての生成にかけたい LoRA を `"globalLoras": "<lora:turbo:1>, <lora:style:0.6>"` のように書く (`<lora:>` 以外の文字は無視)。空なら無効
- `run_generation()` の入口で `apply_global_loras()` が各ジョブの prompt 末尾に ", " 区切りで足すので、レシピ・フリー・作り直し・MCP のどの経路にも効く。ComfyUI ではそのまま `extract_loras()` で Power Lora Loader に入り、infotext・generation_log にも載る
- プロンプトに同じ名前の LoRA がすでにあれば足さない (infotext からの作り直しで二重にならない。重みはプロンプト側が勝つ)
- `resolve_jobs()` / `composePrompt()` には入れないので、DryRun やプレビューには出ない。代わりに設定中はヘッダーに「常時LoRA: 名前:重み」のバッジが出る (`static/js/globallora.js`、クリックで設定タブ)
- `scripts/Invoke-Generate.ps1` はこのキーを知らない。空のときだけ出力互換

## GPU の排他 (`app/gpu.py` の `GpuGate` / `GPU_GATE`)

LLM と画像生成を同じ GPU で同時に走らせると VRAM が溢れて両方とも桁違いに遅くなる (Strata 90 tok/s → 10 tok/s 台、画像もほぼ停止) ため、`/api/llm/generate` は実行中の画像ジョブ (1枚/1バッチ) の終了を待ってから Strata に投げ、`run_generation()` は LLM の実行中・開始待ちの間と終了後 `LLM_GRACE_SEC` (5秒、件数 N の連続送信の合間に割り込ませないため) は次のジョブを始めない。待機中は進捗の current に「LLM の応答待ち」と出る。画像スコア (ImageScorer) も画像ジョブと同じ扱い (docs/scoring.md)

## WebUI (SD WebUI Forge Neo) の重要ポイント (`app/backends/webui.py`)

- `distilled_cfg_scale` (Forge Neo の Shift) を明示送信しないと API 既定 3.5 になり WebUI と絵柄がズレる
- Hires側 (`hr_distilled_cfg` / `hr_cfg`) は base の shift/cfg_scale と別値になりうるため、`settings.generation` の `hr_shift` / `hr_cfg` / `hr_second_pass_steps` を個別に設定できる。未指定だと `hr_cfg` は API 既定1 (base の cfg_scale を継承しない) になるため必ず明示送信する
- Calibrated Spectrum は `alwayson_scripts` で明示しないと UI 既定 (無効) になる
- `hr_additional_modules: ["Use same choices"]` を送らないと hires 時に VAE 等が外れる
- `useBreak` は既定 false。Qwen エンコーダ系モデル (hakushiMixAnima) では BREAK を入れない

## 出力

- 出力ファイル名は `YYYYMMDD_HHMMSS_シード値_ハッシュ8桁.png` (ハッシュは日付+シードから決定論的に算出、時刻を含まないため resume 時に同一シードの既存ファイルを検出できる)。`app/config.py` の `make_file_stem` / `seed_hash`
- 生成ロジックは `scripts/Invoke-Generate.ps1` と出力互換を維持する

## 再起動 (ヘッダーの「🔄 再起動」)

`POST /api/restart` (`app/routers/system.py`) で同じコンソールのまま server.py を起動し直せる。`start_editor.bat` が環境変数 `SITUATION_EDITOR_LAUNCHER=1` を立て、終了コード 3 (`RESTART_EXIT_CODE`) なら `python server.py --restarted` をやり直すループで動かしているときだけ有効 (`GET /api/ping` の `canRestart` でボタンを出す)。`--restarted` ではブラウザを開かず、同じポートが空くのを待つ。生成の実行中・待機中・LLM の実行中は 409 で確認してから `force` で止める (キューはメモリのみで消える)。GUI は `/api/ping` の `startedAt` が変わったら画面を読み直す。start_editor.bat は Shift-JIS + CRLF
