"""Offline browser regression for the built workspace. Run npm run build in web first."""
import json
from pathlib import Path

import pytest


def test_original_reader():
    pw = pytest.importorskip("playwright.sync_api")
    dist = Path(__file__).resolve().parents[1] / "web" / "dist-embed"
    documents = [
        dict(name=f"SF-{i:02d} — Methodology", position=i, ordinal=428+i*2,
             body=f"  #{i} ✓ <script>bad()</script>\r\n" + "x"*102000 + "  \n")
        for i in range(1,44)
    ]
    src = dict(conversation_id="c", title="MIKH", messages=[d["ordinal"] for d in documents],
               originals=dict(total=43,seed=True,fingerprint="a"*64))
    events = [("session",dict(session_id="s")), ("delta",dict(text="43 original documents")),
              ("done",dict(session_id="s",sources=[src]))]
    def handler(route):
        url = route.request.url
        if url.endswith("/work/stream"):
            data = "".join(f"event: {k}\ndata: {json.dumps(v)}\n\n" for k,v in events)
            return route.fulfill(content_type="text/event-stream",body=data)
        if url.endswith("/work/originals"):
            return route.fulfill(json=dict(documents=documents))
        if url.endswith("/consumer"):
            return route.fulfill(content_type="text/html",body='<div id="root"></div>')
        route.fulfill(json={})

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_default_timeout(12000)
        page.route("**/*", handler)
        page.goto("http://127.0.0.1:8476/consumer")
        page.add_style_tag(path=str(dist/"agent-workspace.css"))
        page.add_script_tag(path=str(dist/"agent-workspace.js"))
        page.evaluate("window.SeedAgentWorkspace.mount(document.getElementById('root'))")
        prompt = page.get_by_label("Workspace prompt")
        prompt.fill("Give me all 43 SeedFlow descriptions verbatim")
        prompt.press("Enter")
        pre = page.locator(".aw-originals pre")
        assert pre.text_content() == documents[0]["body"]
        assert pre.locator("script").count() == 0
        page.set_viewport_size({"width":390,"height":844})
        pw.expect(page.locator(".aw-chats-rail")).to_be_hidden()
        page.get_by_label("Choose original document").select_option("42")
        assert pre.text_content() == documents[-1]["body"]
        assert pre.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        for label, expected in [
            ("Download this text",documents[-1]["body"]),
            ("Download all 43 (.txt)","\n\n".join(d["body"] for d in documents)),
        ]:
            with page.expect_download() as download:
                page.get_by_role("button",name=label,exact=True).click()
            assert download.value.path().read_bytes() == expected.encode()
        browser.close()
