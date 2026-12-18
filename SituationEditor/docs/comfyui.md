# ComfyUI バックエンド (Comfy API v2)

`settings.json` の `backend: "comfyui"` のとき。ComfyUI (`:8188`) と **comfy-api-proxy** (`:8189`, `start_comfy_proxy.bat`) が起動済みであること。

- 生成は `POST /api/v2/jobs` (API形式ワークフロー) → `GET /api/v2/jobs/{id}` ポーリング → 出力画像取得。停止は `POST .../cancel`。API 依存は `app/backends/comfy.py` の `ComfyV2Client` に隔離。生成の実行 (`comfy_render`) は JOB を触るので `app/jobs.py`
- ワークフローは `data/workflows/<settings.comfy.workflow>` (ComfyUI で「Save (API Format)」した JSON)。UI 形式は不可
- `settings.comfy.nodes` で「役割 → ノードの `_meta.title` (または ID)」を対応付け、`build_comfy_workflow()` が値だけ差し替える。必須: positive / negative / seed / width / height。任意: steps (フリータブの steps 指定時のみ上書き) / cfg / lora / output / batch (バッチサイズ。未指定ならバッチ生成不可) / hires / hiresSteps / hiresDenoise / hiresCfg (Hires テンプレの infotext 用、読むだけ)
- steps・cfg・sampler・Spectrum・Hires などは**テンプレ側の値が正** (`settings.generation` は WebUI 専用)。GUI の Spectrum チェックは comfyui では無視される。HiresFix チェックは `settings.comfy.workflowHires` のテンプレへの切替として働く。`txt2img_hires.json` は A1111 と同じ2パス構成: VAEDecode → アップスケーラ (`UpscaleModelLoader`, title `HiresFix`) → `Hires Scale` 倍まで縮小 (倍率はモデルの拡大率から自動計算、4x/2x どちらのモデルでも可) → VAEEncode → 2つ目の KSampler (`Hires Steps` / `Hires Denoise` / `Hires CFG`、モデルは Spectrum パッチ前の LoRA 出力) → VAEDecode。値は ComfyUI でテンプレを編集して変える。infotext には `comfy.nodes.hires` のアップスケーラ名、出力サイズから逆算した倍率 (`Hires upscale:`)、`hiresSteps` / `hiresDenoise` / `hiresCfg` ロールの値 (`Hires steps` / `Denoising strength` / `Hires CFG Scale`) を入れる
- `{a|b}` / `__wildcard__` は ImpactWildcardProcessor がサーバー側で展開する。`{2-5$$a|b}` は `to_impact_wildcard()` で `{2-5$$, $$a|b}` に変換 (WebUI と同じ ", " 区切りにするため)
- 結果の PNG に `build_infotext()` で A1111 形式 infotext を合成して `parameters` チャンクに書く (ギャラリー/PNG情報が依存)。ComfyUI の `prompt` チャンクも残す
- `previewOnly: true` で SaveImage を PreviewImage に差し替え、ComfyUI 側 output との二重保存を避ける
- `seed < 0` は送信前にサーバーで確定する (ComfyUI はシードを返さないため)
- モデル共有は `ComfyUI/extra_model_paths.yaml` で WebUI の `models` を参照
- `scripts/Invoke-Generate.ps1` / `verify_shift.py` は WebUI 専用

## モデルの選択

- 生成するタブごとに選ぶ。レシピタブの「モデル」(`rModel`) は `recipe.model` に保存、フリータブの「モデル」(`frModel`) は localStorage に記憶し、LLM作成の画像生成もフリータブの値を使う。空 = テンプレのまま
- GUI は `/api/generate-free` に `body.model` を送り、`/api/generate` は `body.model` > `recipe.model` を使う。`settings_with_model()` が積む時点の settings の `comfy.model` に入れ (キューの項目は積んだ時点の settings を持つので、積み済みの分はあとで変えても変わらない)、`build_comfy_workflow()` がモデル読み込みノード (`settings.comfy.nodes.model`、未指定なら最初の UNETLoader / CheckpointLoaderSimple、`comfy_model_node()`) の `unet_name` / `ckpt_name` を差し替える。通常・Hires の両テンプレに効き、infotext の `Model:` も差し替え後の名前
- model を送らない呼び出し (MCP など) はテンプレのまま (settings.json に `comfy.model` があっても使わない。タブの「テンプレのまま」と食い違わないように)
- 選択肢は `GET /api/models` (ローダーの `/object_info` の一覧)。WebUI バックエンドでは欄を出さない。画面側は `static/js/generate.js` の `loadModels()`

## 顔・手の修正 (ADetailer 相当)

- 両テンプレの最後に Impact Pack の `FaceDetailer` を2つ置いている: VAEDecode (Hires 版は `Hires VAE Decode`) → `Face Detailer` → `Hand Detailer` → `画像を保存`。役割は `settings.comfy.nodes.faceDetailer` / `handDetailer`
- 切り替え: レシピタブ (`rFaceFix` / `rHandFix` → `recipe.faceFix` / `handFix`)、フリータブ (`frFaceFix` / `frHandFix`。LLM作成の画像生成と「Hires で作り直す」もこれを使う)。`/api/generate-free` は `body.faceFix` / `handFix`、MCP は `face_fix` / `hand_fix`。既定はオフ
- `comfy_apply_detailers()` (`app/backends/comfy.py`) がオフの Detailer をバイパスする (出力 0 の接続先を `image` 入力の接続元につなぎ替えてノードを消す = ComfyUI のバイパスと同じ)。役割が settings に無ければテンプレのまま
- 検出は `Face Detector` (bbox/face_yolov8m + SAM) と `Hand Detector` (bbox/hand_yolov8s、SAM なし)。denoise は顔 0.4・手 0.35 (テンプレ側で変える)。steps / cfg / seed / Guide Size / Max Size / BBOX Crop Factor は本体と同じノードにつなぐ。モデルは `差分拡散` (Hires 2パス目と同じく Spectrum パッチ前の LoRA 出力)
- infotext には A1111 と同じ `ADetailer model: …, ADetailer denoising strength: …` (2つ目は ` 2nd` 付き) を入れる
- 手は形が根本から崩れているものまでは直らない (描き直す範囲は検出した手の周りだけ。Issue #2)。WebUI バックエンドでは欄を出さない (`/api/models` の supported)

## バッチ生成

`recipe.batchSize` (フリータブの「同時生成」) > 1 なら、`run_generation()` (`app/jobs.py`) がプロンプト/サイズ/steps/folder が同じで seed がランダム (<0) の連続ジョブをまとめ (seed 指定ジョブはまとめず1枚ずつ)、1ジョブで `batch` ノードに枚数を入れて生成する。バッチ内は先頭ジョブの seed を共有し、infotext に `Batch size` / `Batch pos` を入れる (2枚目以降は seed 単独で再現不可)。ワイルドカード展開もバッチ内で共通。WebUI バックエンドでは無視

## LoRA

- `<lora:名前:重み>` は `extract_loras()` で抜き出して Power Lora Loader (rgthree) の `lora_N` に差し込む。名前は ComfyUI の LoRA 一覧 (`/object_info/LoraLoader`) から stem で解決
- LoRA 名の補完: `class="tagcomp"` の欄でキャレットの前が `<名前` / `<lora:名前` のとき (`static/js/tagcomplete.js` の `tcLoraToken`)、タグの代わりに `GET /api/loras?q=&limit=&refresh=` の候補を出し、`<lora:名前:1>, ` を差し込む (既存タグの途中で選び直すと閉じ `>` まで置き換えて重みは残す)
- 一覧は `app/loras.py` の `lora_catalog()` が backend に合わせて ComfyUI (`comfy_lora_names()`) か WebUI (`/sdapi/v1/loras`) から取り、`LORA_CATALOG_TTL` (300秒) キャッシュ。同じ stem は1件にまとめ、ComfyUI では `comfy_resolve_lora()` と同じく Anima 系フォルダの方を残す。並びは名前の前方一致 → 部分一致 → フォルダ名一致 → activation text 一致。LoRA 名は括弧をエスケープしない
- LoRA と同じフォルダの `同名.json` (WebUI の LoRA 編集 / Civitai Helper 形式) があれば `lora_sidecar()` が `activation text` / `preferred weight` / `notes` を読み、候補に表示して、確定時に重み (無ければ 1) とタグ直後の activation text に使う (同じ文が欄にあれば入れない。`||` 区切りは区切りごとに別候補)。ComfyUI の実フォルダは `/internal/folder_paths` の `loras` から引く
