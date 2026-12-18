# テスト / 検証

## 自動テスト (pytest)

```
pip install pytest httpx
python -m pytest
```

`tests/` に最低限のテストがある: 起動できる・主要 API が 200・`/static` が no-store・`resolve_jobs` の合成・タグの正規化・`BackgroundAnalyzer` のキュー。書き込みをする API は呼ばない (data/ は実データ)。

- テストは `S("resolve_jobs")` のように名前で引く (`tests/conftest.py`)。モジュールを移してもテストは直さなくてよい
- モジュールの状態を差し替えるときは `patch_global(monkeypatch, 関数, "名前", 値)` (その関数の持ち主のモジュールで差し替える)

## 画面の確認

自動テストは画面を見ないので、js・index.html を直したら次を確かめる:

1. 検証用サーバーを起動する (`.claude/launch.json` の `editor-verify`、:8871。タグ辞書も読む)
2. 全タブを順に開き、ブラウザのコンソールにエラーが無いこと。例 (開発者ツールのコンソールで):
   ```js
   for (const b of document.querySelectorAll('.tabs button')) { b.click(); await new Promise(r => setTimeout(r, 1200)); }
   ```
3. 触った機能を動かす (例: ギャラリーの 📊 スコア・🎯 狙いタグ確認、LLM作成タブ、フリーのキュー表示)

読み込み時の参照エラー (後ろのファイルの関数をトップレベルで使った) はこの手順で出る。

## 手動スクリプト・ほか

- `scripts/verify_*.py` — API 接続・パラメータ確認用の手動スクリプト
- `scripts/extract_png_prompts.py` — 既存PNG群の infotext からプロンプトを抽出しJSON化 (situations.json への取り込み判断の下調べ用、取り込み自体は別途手動)
- `scripts/migrate_*.py` — data/*.json のスキーマ移行用ワンショットスクリプト (過去のスキーマ変更時に一度だけ実行するもの。現行スキーマとの対応は都度要確認)
- GUI のテスト生成ボタン (🧪) — 1行分を生成して `output/<作品名>/_test/` に出力
- DryRun (📄) — 全プロンプトとシードをプレビュー表示
- フリータブでの構図・タグ試行 → 「📝 シチュエーション化」で直接ライブラリに取り込み
