# データファイル (data/ ・ recipes/ ・ output/)

```
data/
  settings.json        API URL / サイズプリセット / 生成パラメータ / ポート / backend / comfy / llm / scoring / tagger / handcheck / globalLoras (常時 LoRA、docs/generation.md)
  characters.json      キャラ定義 (base + 服装パターン outfits + 服装メモ outfitNotes + LLM に渡す説明 description + 任意の source)
  situations.json      シチュエーションライブラリ (category で分類、tags[] でタグ絞り込み可、LLM 由来は source 付き)
  faces.json           表情プリセット (ワイルドカード記法 `__face/xxx__` や `2-5$${a,b,c}` も可)
  styles.json          フリータブ用のスタイル (よく使うポジ+ネガのプリセット)
  llm_requests.json    LLM作成タブの依頼行 (kind / input / systemId / status / result / warnings)
  llm_prompts.json     LLM作成タブで登録したシステムプロンプト (systems) と指示 (instructions)
  llm_history.json     LLM作成タブの送信履歴 (サーバーが追記)
  llm_chats.json       LLM作成タブの 💬 チャットの会話 (GUI が書く)
  tag_fixes.json       辞書に無いタグを人が直した記録 (サーバーが書く。次から自動で直し、LLM にも渡す)
  user_tags.csv        自前の追加タグ辞書 (LLM作成タブの「📖 辞書に追加」で追記。tagcomplete の辞書に足して読む)
  secrets.json         OpenRouter の API キー (git 管理外、/api/data からは読めない)
  llm/*.md             LLM への指示文テンプレート (character / outfit / situation。"## system" / "## create" / "## refine" 節)
  workflows/*.json     ComfyUI の API 形式ワークフロー (docs/comfyui.md)
recipes/*.json         レシピ = 1作品の設計図
output/                生成結果 (NN_シチュID/YYYYMMDD_HHMMSS_シード_ハッシュ8桁.png)
                       .gallery_index.json (タグ索引) / .image_scores.npz (画像スコア・埋め込み) / .image_tags.json (WD14 のタグ確率) / .image_hands.json (手の検出と崩れタグの確率) もここ
                       フリータブ生成は output/_free/YYYYMMDD/ 配下
library/               situations.json の可読エクスポート (自動生成)
```

- `data/*.json` は `app/config.py` の `DATA_FILES` で列挙されたものだけが `/api/data/{name}` 経由で読み書き可能
- settings 以外はファイルが無ければ `DATA_DEFAULTS` の空の骨組みを返す (`read_data()`)。サーバー内でも data を読むときは `read_data()` を使う
- スキーマを変える場合は GUI 側 (`static/js/`) のロード/セーブも合わせて修正する
- タグ辞書は `settings.json` の `tagsDir` が指すローカルパス (SD WebUI の tagcomplete 拡張) に依存
