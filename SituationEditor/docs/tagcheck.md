# 狙ったタグが出たかの確認 (Issue #3)

- `app/analysis/tagcheck.py` の `TagChecker` / `TAGCHECK`。WD14 タガー (ONNX、`onnxruntime` の CPU で動かすので GPU_GATE は使わない。1枚 1〜2 秒) で画像のタグ確率を出し、`output/.image_tags.json` に「キー → mtime / 確率 0.1 以上のタグ」と語彙 (selected_tags.csv のカテゴリ) をキャッシュする。しきい値を変えても計算し直さない
- モデルは `settings.tagger.modelDir` (model.onnx と selected_tags.csv のフォルダ。このマシンでは reForge の tagger 拡張が落とした `wd-eva02-large-tagger-v3`) か、空なら `tagger.repo` を HF キャッシュから (無ければダウンロード)。ほかに `threshold` (一般 0.35) / `characterThreshold` (0.85) / `ignore` / `auto` / `threads` (0 = コア数の半分)
- 照合 (`check_all`): ギャラリー索引のプロンプトのタグを辞書の別名・表記ゆれで正式名に寄せ (`tag_index()["loose"]`)、タガーの語彙にあるもの (レーティング以外) だけ確かめる。`/api/gallery` の画像に `tc: [確かめた数, [[出なかったタグ, 確率], ...]]` が付く
- API (`app/routers/tagcheck.py`): `POST /api/tagcheck/analyze` / `GET /api/tagcheck/status` / `POST /api/tagcheck/cancel` / `GET /api/tagcheck/image?src=&path=`
- 土台は `BackgroundAnalyzer` (`app/analysis/base.py`、docs/scoring.md)
- GUI は `static/js/gallery_tagcheck.js` の「🎯 狙いタグ確認」(`galTcFilterEntries` / `renderGalTcCloud`)。表示中の画像で出なかった回数の多いタグを雲に出し、クリックで絞り込む
