# 画面 (index.html + static/)

バンドラーは使わず、`index.html` の末尾で `static/js/*.js` を `<script src>` で順に読む (ビルド不要)。各ファイルは `'use strict'` のクラシックスクリプトで、トップレベルの関数・`let`/`const` はファイルをまたいで共有される。

- 関数の巻き上げはファイルの中だけ。読み込み時に即実行するコード (イベント登録の右辺に関数を渡す、即時呼び出し) は、同じファイルか前のファイルの名前だけを参照する
- 起動時に動かす処理 (`loadAll()`、最初のタブを開く、進捗・ping の確認、`loadModels()`) は `main.js` に置き、最後に読む
- `/static` と `/` はキャッシュさせない (no-store) ので、js を直したら再読込だけで効く
- `composePrompt()` / `tagCommonPrompt()` / `resolveFaceKey()` (`core.js`) は `app/recipes.py` の `resolve_jobs()` と同一仕様を保つ

| ファイル | 中身 |
|---|---|
| `core.js` | 状態・`api`・`loadAll`・タブ切り替え・共通ヘルパ・服装状態・`composePrompt` |
| `situations.js` / `faces.js` / `characters.js` | シチュエーション / 表情 / キャラタブ |
| `recipes.js` | レシピタブ |
| `lightbox.js` / `help.js` | 画像の拡大表示 / ❓ ヘルプ |
| `generate.js` | 結果カード・PNG 情報・生成と進捗・🔄 再起動・モデル選択 |
| `tagcomplete.js` | タグ補完・LoRA 補完 (`class="tagcomp"`) |
| `llm.js` / `llm_chat.js` / `llm_detail.js` | 🤖 LLM作成タブ (docs/llm.md) |
| `free.js` / `situ_wizard.js` | フリータブ / 📝 シチュエーション化 |
| `gallery.js` / `gallery_score.js` / `gallery_tagcheck.js` | ギャラリー / 📊 スコア / 🎯 狙いタグ確認 |
| `settings.js` | 設定タブ |
| `globallora.js` | ヘッダーの「常時LoRA」バッジ (settings.globalLoras が空でないときだけ出る) |
| `main.js` | 起動 (最後に読む) |

## タブ

- **レシピ** — キャラ×シチュエーションの組み合わせで本生成 / ステップ単位生成 / テスト生成 (🧪) / DryRun (📄) / 再開 (⏩)
- **シチュエーション** — シチュエーションライブラリの編集。名前/id/タグ検索 + タグ絞り込みセレクトあり。一覧はカテゴリ (`settings.situationCategories` の順、末尾が受け皿) でグループ分け。旧データの `phase` は読み込み時に category として扱い、保存時に category へ移す
- **表情** — faces.json の編集
- **キャラ** — characters.json の編集 (base + 服装パターン + 説明)
- **🤖 LLM作成** — 自然文の依頼をローカルLLMに送り、返った下書きを編集して登録する (docs/llm.md)。「💬 チャット」で自由会話もできる
- **フリー** — レシピを使わずプロンプト直打ちで生成する WebUI 的モード。ネガティブプリセットの上書き/新規保存/既定化/削除 (`updateSettingsOnDisk()` でディスクの最新 settings に適用して保存)、スタイル(よく使う)プリセットの保存/適用、「📝 シチュエーション化」(直接プロンプトをシチュエーションとして登録。2回目以降は前回との差分タグのみ自動採用)。キュー表示 (`renderFrQueue`)
- **ギャラリー** — output/ 配下の生成画像を folder/日付/ファイル名で絞り込み表示、選択削除、PNG infotext 表示。「📊 スコア・似た画像」(docs/scoring.md)、「🎯 狙いタグ確認」(docs/tagcheck.md)
- **設定** — settings.json の直接編集 (品質ヘッダ / ネガティブプリセット / サイズ / 生成パラメータ / 常時 LoRA `globalLoras`)
