# MCP サーバー (mcp_server.py)

muse などのエージェントから操作するための MCP サーバー。`server.py` の HTTP API を呼ぶだけの薄いラッパーで、生成キュー・GPU 排他はサーバー側 (`app/`) にある (import して直接呼ばない)。`pip install "mcp>=2.3,<3"` (2.x の `MCPServer` を使う。1.x の FastMCP ではない)

- 起動: クライアントの設定から `python C:\temp\sell\SituationEditor\mcp_server.py` (stdio)。`--http` で Streamable HTTP (`http://127.0.0.1:8862/mcp`、ポートは `SITUATION_EDITOR_MCP_PORT`)。接続先は `SITUATION_EDITOR_URL` > `settings.editorPort`。server.py が起動済みであること
- エージェント向けの説明書は `MCP_GUIDE.md` (`read_guide` ツールで返す)。ツールを増やしたり変えたりしたら説明書も直す
- ツール: ライブラリ (`list_library` / `get_library_item` / `search_tags` / `check_tags`)、プロンプト (`compose_prompt` / `plan_recipe` / `get_image_prompt`)、LLM (`llm_status` / `llm_rules` / `llm_requests` / `llm_get_request` / `llm_generate`)、生成 (`generate_free` / `generate_situation` / `run_recipe` / `wait_job` / `progress` / `cancel_job` / `stop_all`)、画像 (`recent_images` / `get_image`)
- 想定内の失敗は `EditorError` (= `ToolError`) で投げる。それ以外の例外は文言がクライアントに届かない
- `compose_prompt` / `generate_situation` は一時レシピを `POST /api/plan` (`format: "json"`) に通すので実生成と同じ合成になる。LLM の未登録下書きは `situations` に入れて渡す (同じ id の登録済みより優先)。キャラ・服装の下書きは GUI の `llmFreePayload()` (`static/js/llm_detail.js`) と同じ組み立て
- `wait_job` は `GET /api/queue/{id}` (`JOB_RESULTS`) をポーリングし、画像は JPEG に縮小して返す
- 入れていないもの: 画像削除・settings の書き換え・`/api/data` への丸ごと書き込み。LLM の結果のライブラリ登録は GUI で人が行う
