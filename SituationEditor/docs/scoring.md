# 画像スコア・似た画像のまとめ (Issue #1)

- `app/analysis/score.py` の `ImageScorer` / `SCORER`。生成画像の CLIP 埋め込み (transformers の `CLIPModel`、`settings.scoring.model` 既定 `openai/clip-vit-large-patch14`) を計算し、`output/.image_scores.npz` に「キー (`src:相対パス`) → mtime_ns / aes / fid / 埋め込み (float16)」でキャッシュする。mtime が変わった画像は計算し直し、消えた画像は `/api/gallery` のときに落とす。モデルが変わったら埋め込みは捨てる
- 実画像 (2296 枚、CLIP-L、RTX 4090 で約3分) での目安: aes は中央値 7.5 前後。真っ黒・暗く濁った失敗画像が下位に来るが、白背景のシンプルな絵も低めに出る。似ている度 0.96 以上 ≒ ほぼ同じ構図 (既定)、0.92 前後 = 同じ場面の別ポーズ、0.88 = 同じキャラ・シチュ全体
- aes (見栄え) = `aestheticPositive` の文との類似度平均 − `aestheticNegative` との平均 ×100。文を変えると埋め込みから aes だけ計算し直す。fid (一致) = 画像とプロンプトのタグ (`extract_tags`) の類似度 ×100。どちらも目安で、手・顔の崩れは分からない (手は docs/handcheck.md)
- 画像は CLIP の中央切り抜きで上下が切れないよう、正方形に余白を付けてから入れる (`_letterbox`)
- 計算は専用スレッド1本 (`BackgroundAnalyzer._worker`、`app/analysis/base.py`)。画像生成の実行中 (`JOB["running"]`) は待ち、終わってからまとめて計算する。モデルは CPU に読み込み (初回ダウンロードも GPU を握らずに行う)、計算の間だけ `GPU_GATE.begin_image()` を握って GPU に載せる (`_image_busy` は数で持つ)。LLM (`GPU_GATE.llm()`) と画像生成 (`run_generation`) は始める前に `GPU_GATE.free_vram()` を呼び、`ImageScorer.offload_gpu()` が CLIP を CPU に戻して VRAM を空ける。`idleUnloadSec` 使わなければモデルを降ろす。キャッシュの保存失敗は落とさず次回に回す
- API (`app/routers/scores.py`): `POST /api/scores/analyze` `{items?, force?}` (items 省略でギャラリー全件) / `GET /api/scores/status` / `POST /api/scores/cancel` / `POST /api/scores/groups` `{items, threshold?}` → `{groups: [{rep, members[]}], missing}`。まとめは aes の高い順に見て、既存の代表と cosine ≥ threshold ならそのグループ、無ければ新しい代表 (貪欲法)。`/api/gallery` の各画像に `aes` / `fid` が付く
- `settings.scoring.auto: true` なら `run_generation()` が保存した画像をすぐ計算キューに積む (既定 false)
- GUI は `static/js/gallery_score.js` の `galScoredEntries()` (見栄え下限・並び替え・まとめ)。まとめは表示中の画像のキー列 + しきい値が変わったときだけ `/api/scores/groups` を呼ぶ。似た画像が半分を超えると件数欄に ⚠ (seed 固定や構図指定が強すぎるサイン、Issue #5)。設定は localStorage `situGalScore`
- ImageScorer と TagChecker は共通の土台 `BackgroundAnalyzer` (計算キュー・専用スレッド・状態・キャッシュの出し入れ・prune) を使う。新しい解析を足すときもこれを継承する
