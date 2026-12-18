# 手の崩れの点数化と作り直し (Issue #2)

- `app/analysis/handcheck.py` の `HandChecker` / `HANDCHECK`。画像から手を検出し (ultralytics の YOLO、Impact Pack と同じ `hand_yolov8s.pt`、CPU)、検出枠の長辺 ×`crop` (1.5) の正方形で切り抜いて WD14 タガー (`TAGCHECK._ensure_model()` で 🎯 と同じモデルを借りる) にかけ、崩れを表すタグの確率を読む。GPU_GATE は使わない。1枚 2〜3 秒
- 依存: `pip install ultralytics`。検出モデルは `settings.handcheck.detector` (.pt のパス) か、空なら ComfyUI の `/internal/folder_paths` の `ultralytics_bbox` から `detectorName` を探す
- キャッシュは `output/.image_hands.json`: キー → `{m, h: [[x1, y1, x2, y2, 検出の確信度, {タグ: 確率}], ...]}`。崩れ度は読むときに計算するので、重み・scale・しきい値を変えても計算し直さない
- 崩れ度 (0〜1) = 手ごとの「タグの確率 × 重み」の最大 (手の中でも最大) × `scale`。既定の重みは bad_hands 1 / fewer_digits 0.5 (握った手にも付く) / bad_anatomy 0.5 / extra_arms 0.5、scale 50
- 当てになる度合い: タガーはこの種のタグをほとんど付けない (確率は最大でも 0.02 程度) ので、並べ替えの目安として使う。実画像 300 枚 (手 381 個) で中央値 0.05 / 上位 10% 0.25 / 上位 3% 0.4 / 最大 0.9。上位には指の形がおかしい手が多いが、指を広げたきれいな手も混じる (精度は半分くらい)。小さい手 (`minSize` 48px 未満) と隠れて検出されない手は見ない
- 設定 `settings.handcheck`: `detector` / `detectorName` / `detectConf` (0.35) / `crop` / `minSize` / `maxHands` / `tags` (重み) / `scale` / `threshold` (0.35、GUI の既定) / `auto` (生成直後に確かめる、既定 false) / `batchSize` / `idleUnloadSec`。手の検出モデルを降ろすとき、🎯 の計算スレッドが動いていなければ借りたタガーも降ろす
- API (`app/routers/handcheck.py`): `POST /api/handcheck/analyze` `{items?, force?}` / `GET /api/handcheck/status` / `POST /api/handcheck/cancel` / `GET /api/handcheck/image?src=&path=` → `{hands: [{box, conf, score, p}]}`。`/api/gallery` の画像に `hc: [崩れ度, 手の数]` が付く
- GUI は `static/js/gallery_handcheck.js` の「🖐 手の崩れ」パネル: 表示 (崩れ / 手あり・崩れなし / 手なし / 未確認)・しきい値・崩れの大きい順・🖐 表示中を確認。カードに「手の崩れ 0.42 (2)」。設定は localStorage `situGalHc`
- 🔁 作り直す: チェックした画像 (無ければ表示中で崩れの画像) を、`freeRegenBody()` (`static/js/free.js`、infotext から同じ条件の `/api/generate-free` の body を作る。「Hires で作り直す」と共用) に手の修正 (`handFix: true`、docs/comfyui.md) を足してフリー生成に積む。「同じ seed」は構図をそのままに手だけ描き直す (Hires 済みなら Hires も)。すでに手の修正がかかった画像 (infotext の `ADetailer model` に hand) と同時生成の2枚目以降は同じ seed では同じ絵にならないので別の seed にする
- まだ無いもの: 作り直した画像の自動の再確認と、崩れが残ったときの自動の繰り返し。顔の崩れの点数化
