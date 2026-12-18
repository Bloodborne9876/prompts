# -*- coding: utf-8 -*-
"""起動できる / 主要 API が 200 を返す (書き込みをしない API だけ)"""
import pytest


@pytest.mark.parametrize("path", [
    "/",
    "/api/ping",
    "/api/progress",
    "/api/last_request",
    "/api/data/settings",
    "/api/data/characters",
    "/api/data/situations",
    "/api/data/faces",
    "/api/data/styles",
    "/api/data/llm_requests",
    "/api/data/tag_fixes",
    "/api/recipes",
    "/api/tags?q=smile&limit=5",
    "/api/tags/fixes",
    "/api/scores/status",
    "/api/tagcheck/status",
    "/api/llm/template/situation",
    "/api/llm/template/character",
    "/api/llm/template/outfit",
])
def test_get_ok(client, path):
    r = client.get(path)
    assert r.status_code == 200, r.text


def test_index_is_html_and_not_cached(client):
    r = client.get("/")
    assert "text/html" in r.headers["content-type"]
    assert r.headers.get("cache-control") == "no-store"
    assert "シチュエーションエディター" in r.text


def test_unknown_data_name_is_rejected(client):
    assert client.get("/api/data/secrets").status_code in (400, 404)


def test_queue_unknown_item(client):
    assert client.get("/api/queue/987654321").status_code == 404


def test_ping_fields(client):
    p = client.get("/api/ping").json()
    assert {"pid", "startedAt", "canRestart"} <= set(p)


def test_plan_with_draft_situation(client):
    """未登録のシチュを body.situations で渡して合成できる (/api/plan は書き込みをしない)"""
    chars = client.get("/api/data/characters").json()["characters"]
    char = next(c for c in chars if c.get("outfits"))
    outfit = next(iter(char["outfits"]))
    settings = client.get("/api/data/settings").json()
    size = next(iter(settings["sizes"]))
    situ = {"id": "__test_situ", "base": "standing", "variations": ["smile", "wave"],
            "defaultOutfit": outfit, "defaultSize": size, "defaultFace": "none"}
    recipe = {"character": char["id"], "seed": 100, "seedMode": "increment",
              "steps": [{"situation": "__test_situ", "count": 3}]}
    r = client.post("/api/plan", json={"recipe": recipe, "situations": [situ], "format": "json"})
    assert r.status_code == 200, r.text
    jobs = r.json()["jobs"]
    assert [j["seed"] for j in jobs] == [100, 101, 102]
    assert all(j["folder"] == "01___test_situ" for j in jobs)
    assert "smile" in jobs[0]["prompt"] and "wave" in jobs[1]["prompt"] and "smile" in jobs[2]["prompt"]

    r = client.post("/api/plan", json={"recipe": recipe, "situations": [situ]})
    assert r.status_code == 200
    assert "===== 01___test_situ" in r.text


def test_static_files_served_without_cache(client):
    """index.html が読む css・js がすべて配信され、キャッシュさせない"""
    import re
    html = client.get("/").text
    srcs = re.findall(r'(?:src|href)="(/static/[^"]+)"', html)
    assert "/static/js/main.js" in srcs and "/static/editor.css" in srcs
    assert srcs[-1] == "/static/js/main.js"   # 起動は最後
    for src in srcs:
        r = client.get(src)
        assert r.status_code == 200, src
        assert r.headers.get("cache-control") == "no-store", src
