# CLAUDE.md — SituationEditor

## プロジェクト概要

SD WebUI (Forge Neo) の txt2img API を使い、キャラ × 服装 × シチュエーションの組み合わせ（レシピ）からイラストを一括生成するツール。
FastAPI サーバー (`server.py`) + シングルページ GUI (`editor.html`) の構成。

## 起動

```
start_editor.bat          # = python server.py → http://127.0.0.1:8861
```

前提は `settings.json` の `backend` で決まる:

- `"webui"`: SD WebUI Forge Neo が `:7860` で起動済み
- `"comfyui"`: ComfyUI (`:8188`) と **comfy-api-proxy** (`:8189`, `start_comfy_proxy.bat`) が起動済み

### ComfyUI バックエンド (Comfy API v2)

- 生成は `POST /api/v2/jobs` (API形式ワークフロー) → `GET /api/v2/jobs/{id}` ポーリング → 出力画像取得。停止は `POST .../cancel`。API 依存は `server.py` の `ComfyV2Client` に隔離
- ワークフローは `data/workflows/<settings.comfy.workflow>` (ComfyUI で「Save (API Format)」した JSON)。UI 形式は不可
- `settings.comfy.nodes` で「役割 → ノードの `_meta.title` (または ID)」を対応付け、`build_comfy_workflow()` が値だけ差し替える。必須: positive / negative / seed / width / height。任意: steps (フリータブの steps 指定時のみ上書き) / cfg / lora / output / batch (バッチサイズ。未指定ならバッチ生成不可) / hires / hiresSteps / hiresDenoise / hiresCfg (Hires テンプレの infotext 用、読むだけ)
- steps・cfg・sampler・Spectrum・Hires などは**テンプレ側の値が正** (`settings.generation` は WebUI 専用)。GUI の Spectrum チェックは comfyui では無視される。HiresFix チェックは `settings.comfy.workflowHires` のテンプレへの切替として働く。`txt2img_hires.json` は A1111 と同じ2パス構成: VAEDecode → アップスケーラ (`UpscaleModelLoader`, title `HiresFix`) → `Hires Scale` 倍まで縮小 (倍率はモデルの拡大率から自動計算、4x/2x どちらのモデルでも可) → VAEEncode → 2つ目の KSampler (`Hires Steps` / `Hires Denoise` / `Hires CFG`、モデルは Spectrum パッチ前の LoRA 出力) → VAEDecode。値は ComfyUI でテンプレを編集して変える。infotext には `comfy.nodes.hires` のアップスケーラ名、出力サイズから逆算した倍率 (`Hires upscale:`)、`hiresSteps` / `hiresDenoise` / `hiresCfg` ロールの値 (`Hires steps` / `Denoising strength` / `Hires CFG Scale`) を入れる
- `{a|b}` / `__wildcard__` は ImpactWildcardProcessor がサーバー側で展開する。`{2-5$$a|b}` は `to_impact_wildcard()` で `{2-5$$, $$a|b}` に変換 (WebUI と同じ ", " 区切りにするため)
- `<lora:名前:重み>` は `extract_loras()` で抜き出して Power Lora Loader (rgthree) の `lora_N` に差し込む。名前は ComfyUI の LoRA 一覧 (`/object_info/LoraLoader`) から stem で解決
- 結果の PNG に `build_infotext()` で A1111 形式 infotext を合成して `parameters` チャンクに書く (ギャラリー/PNG情報が依存)。ComfyUI の `prompt` チャンクも残す
- `previewOnly: true` で SaveImage を PreviewImage に差し替え、ComfyUI 側 output との二重保存を避ける
- `seed < 0` は送信前にサーバーで確定する (ComfyUI はシードを返さないため)
- バッチ生成: `recipe.batchSize` (フリータブの「同時生成」) > 1 なら、`run_generation()` がプロンプト/サイズ/steps/folder が同じで seed がランダム (<0) の連続ジョブをまとめ (seed 指定ジョブはまとめず1枚ずつ)、1ジョブで `batch` ノードに枚数を入れて生成する。バッチ内は先頭ジョブの seed を共有し、infotext に `Batch size` / `Batch pos` を入れる (2枚目以降は seed 単独で再現不可)。ワイルドカード展開もバッチ内で共通。WebUI バックエンドでは無視
- モデル共有は `ComfyUI/extra_model_paths.yaml` で WebUI の `models` を参照
- `scripts/Invoke-Generate.ps1` / `verify_shift.py` は WebUI 専用

## 技術スタック

- **サーバー**: Python 3 / FastAPI / uvicorn
- **フロントエンド**: バニラ HTML + JS (editor.html 1ファイル、フレームワークなし)
- **画像処理**: Pillow (PNG infotext 埋め込み)
- **外部API**: SD WebUI Forge Neo `/sdapi/v1/txt2img`

## ディレクトリ構成

```
server.py              サーバー本体 (配信 / ファイルIO / タグ補完 / 生成エンジン)
editor.html            GUI (サーバーから配信)
start_editor.bat       起動ランチャー
data/
  settings.json        API URL / サイズプリセット / 生成パラメータ / ポート
  characters.json      キャラ定義 (base + 服装パターン)
  situations.json      シチュエーションライブラリ (フェーズ分類済み、tags[] でタグ絞り込み可)
  faces.json           表情プリセット (ワイルドカード記法 `__face/xxx__` や `2-5$${a,b,c}` も可)
  styles.json           フリータブ用のスタイル (よく使うポジ+ネガのプリセット) 保存先
recipes/*.json         レシピ = 1作品の設計図
output/                生成結果 (NN_シチュID/YYYYMMDD_HHMMSS_シード_ハッシュ8桁.png)
                        フリータブ生成は output/_free/YYYYMMDD/ 配下
scripts/               CLI版生成・取り込み・検証・PNGプロンプト抽出スクリプト
library/               situations.json の可読エクスポート (自動生成)
```

`data/*.json` は `DATA_FILES = {settings, characters, situations, faces, styles}` (server.py) で列挙されたものだけが `/api/data/{name}` 経由で読み書き可能。

## GUI タブ構成 (editor.html)

- **レシピ** — キャラ×シチュエーションの組み合わせで本生成 / ステップ単位生成 / テスト生成 (🧪) / DryRun (📄) / 再開 (⏩)
- **シチュエーション** — シチュエーションライブラリの編集。名前/id/タグ検索 + タグ絞り込みセレクトあり
- **表情** — faces.json の編集
- **キャラ** — characters.json の編集 (base + 服装パターン)
- **フリー** — レシピを使わずプロンプト直打ちで生成する WebUI 的モード。スタイル(よく使う)プリセットの保存/適用、「📝 シチュエーション化」(直接プロンプトをシチュエーションとして登録。2回目以降は前回との差分タグのみ自動採用) に対応
- **ギャラリー** — output/ 配下の生成画像を folder/日付/ファイル名で絞り込み表示、選択削除、PNG infotext 表示
- **設定** — settings.json の直接編集 (品質ヘッダ / ネガティブプリセット / サイズ / 生成パラメータ)

### 生成キュー

`/api/generate`（レシピ）と `/api/generate-free`（フリー）は同じ `GEN_QUEUE` に積む共通キュー方式 (`server.py` の `queue_worker`)。
実行中でも追加投入でき、レシピとフリーのジョブを混在させて積める。`/api/queue/{id}` で待機中の項目を個別取消可能。
フリータブにはキュー表示 UI (`renderFrQueue`) がある。停止処理中 (`JOB["stop"]`) の間だけ追加投入は 409 で弾かれる。

## 開発ルール

- `editor.html` は1ファイル完結。JS/CSS の分離やバンドラーは使わない
- `server.py` も1ファイル完結。生成ロジックは `scripts/Invoke-Generate.ps1` と出力互換を維持する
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
