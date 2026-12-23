"""Exercise the real compiled workspace with simulated HTTP responses."""
import json
from pathlib import Path
import pytest


def test_citation_navigation():
    api = pytest.importorskip("playwright.sync_api")
    bundle = Path(__file__).resolve().parents[1] / 'web/dist-embed'
    if not (bundle/'agent-workspace.js').exists():
        pytest.skip("Run web build:embed first")
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width":1440,"height":900})
        page.set_default_timeout(6000)
        def route(r):
            url = r.request.url
            if url.endswith('/consumer'):
                return r.fulfill(content_type='text/html',body='<div id="root" style="height:800px"></div>')
            if url.endswith('/work/stream'):
                src = dict(title='MIKH',conversation_id='c',messages=[*range(430,515,2),0,999])
                events = [('session',dict(session_id='test')),('delta',dict(text='Found')),
                          ('done',dict(sources=[src]))]
                return r.fulfill(content_type='text/event-stream',body=''.join(
                    f'event: {name}\ndata: {json.dumps(data)}\n\n' for name,data in events))
            if url.endswith('/conversations/c'):
                return r.fulfill(json=dict(messages=[dict(ordinal=i,role='assistant',content=f'Item {i}') for i in range(533)]))
            return r.fulfill(json={})
        page.route('**/*',route)
        page.goto('http://localhost/consumer')
        page.add_style_tag(path=bundle/'agent-workspace.css')
        page.add_script_tag(path=bundle/'agent-workspace.js')
        page.evaluate("window.SeedAgentWorkspace.mount(document.querySelector('#root'))")
        box = page.get_by_label('Workspace prompt')
        box.fill('Locate my documents')
        box.press('Enter')
        page.locator('.aw-source-chip').first.click()
        select = page.get_by_label('Jump to citation')
        for i in [*range(430,515,2),0]:
            if i != 430:
                select.select_option(str(i))
            api.expect(page.locator('.aw-source-msg').nth(i)).to_be_in_viewport()
        select.select_option('999')
        api.expect(page.get_by_text('Cited message unavailable',exact=False)).to_be_visible()
        browser.close()
