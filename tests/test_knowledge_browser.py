"""Exercise the actual Library without a provider account."""
import pytest
from scripts.archive_baseline import fixture
from tests.test_unified_runtime import UnifiedRuntime


def test_connected_work(tmp_path):
    api=pytest.importorskip("playwright.sync_api")
    runtime=UnifiedRuntime("local", {"SEED_REFLECTIONS_HOST":"127.0.0.1"}, fastapi=True)
    try:
        with api.sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            page=browser.new_page()
            page.set_default_timeout(18000)
            page.goto(f"http://127.0.0.1:{runtime.port}/consumer",wait_until="domcontentloaded")
            path=tmp_path/"history.zip"
            fixture(path)
            page.locator('#workspace-agent-root input[type=file][multiple]').first.set_input_files(str(path))
            api.expect(page.locator(".aw-import-receipts")).to_contain_text("Partial",timeout=30000)
            page.evaluate("switchDashTab('map')")
            page.locator('#archive-map-search').fill('Discarded draft | Approved draft')
            page.locator('#correlate-topic-btn').click()
            api.expect(page.locator('#k-status')).to_contain_text('2 matching messages',timeout=15000)
            page.locator('#k-toggle').click()
            api.expect(page.locator('#k-graph svg path')).to_have_count(2)
            page.locator('#k-graph .kg-leaves button').first.click()
            api.expect(page.locator('#k-focus blockquote')).to_be_visible()
            page.set_viewport_size({'width':390,'height':844})
            assert page.locator('#knowledge').evaluate("e=>e.scrollWidth<=e.clientWidth+1")
            page.set_viewport_size({'width':1280,'height':900})
            page.locator('#k-toggle').click()
            page.locator('#k-mode').select_option('timeline')
            cards=page.locator('#k-list article')
            api.expect(cards).to_have_count(2)
            card=cards.filter(has_text='Discarded draft')
            card.locator('select').select_option('decision')
            api.expect(page.locator('#k-status')).to_contain_text('2 matching')
            page.locator('#k-mode').select_option('marked')
            api.expect(cards).to_have_count(1)
            card.get_by_text('Open original message').click()
            api.expect(page.locator('#archive-map-detail .archive-source-flag')).to_have_text('Matching passage')
            api.expect(page.locator('#archive-branch-choice')).to_have_value('old')
            page.set_viewport_size({'width':390,'height':844})
            page.locator('#k-return').click()
            assert page.locator('#knowledge').evaluate("e=>e.scrollWidth<=e.clientWidth+1")
            page.locator('#k-save').click()
            api.expect(page.locator('#k-save')).to_have_text('Unsave topic')
            page.reload(wait_until="domcontentloaded")
            page.evaluate("switchDashTab('map')")
            page.locator('#knowledge summary').click()
            page.locator('#k-groups').get_by_text('discarded draft | approved draft').click()
            api.expect(page.locator('.topic-passages article')).to_have_count(2)
            page.get_by_text('Refresh full history',exact=True).click()
            api.expect(page.locator('#k-status')).to_contain_text('2 matching messages',timeout=15000)
            page.locator('#k-quick').click()
            indexed=page.locator('.topic-passages article')
            api.expect(indexed).to_have_count(2)
            picker=page.get_by_label('Indexed source app')
            picker.select_option(index=1)
            api.expect(page.get_by_label('Indexed source app')).not_to_have_value('')
            api.expect(indexed).to_have_count(2)
            api.expect(indexed.filter(has_text='Discarded draft')).to_contain_text('Your label')
            assert page.locator('#knowledge').evaluate("e=>e.scrollWidth<=e.clientWidth+1")
            indexed.filter(has_text='Discarded draft').get_by_text('Open original message').click()
            api.expect(page.locator('#archive-branch-choice')).to_have_value('old')
            page.locator('#k-return').click()
            page.locator('#k-browse').click()
            page.get_by_text('Organize recurring topics',exact=True).click()
            api.expect(page.locator('#k-status')).to_contain_text('No new recurring topics')
            browser.close()
    finally:
        runtime.close()


def test_paraphrase_graph_and_confirm(tmp_path):
    import zipfile
    from scia_api import semantic_model
    if not (semantic_model.directory()/'model.safetensors').is_file():
        pytest.skip('Install the offline model first')
    api=pytest.importorskip("playwright.sync_api")
    runtime=UnifiedRuntime("local", {"SEED_REFLECTIONS_HOST":"127.0.0.1"}, fastapi=True)
    try:
        with api.sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            page=browser.new_page()
            page.set_default_timeout(20000)
            page.goto(f"http://127.0.0.1:{runtime.port}/consumer",wait_until="domcontentloaded")
            path=tmp_path/"test.zip"
            fixture(path)
            archive=tmp_path/"history.zip"
            with zipfile.ZipFile(path) as src, zipfile.ZipFile(archive,'w') as out:
                for name in src.namelist():
                    out.writestr(name,src.read(name).replace(b"Discarded draft",
                        b"How can I restore my lost documents from a backup?"))
            page.locator('#workspace-agent-root input[type=file][multiple]').first.set_input_files(str(archive))
            api.expect(page.locator(".aw-import-receipts")).to_contain_text("Partial",timeout=30000)
            page.evaluate("switchDashTab('map')")
            page.locator('#knowledge summary').click()
            page.locator('#k-query').fill('recover deleted files')
            page.locator('#k-discover').click()
            api.expect(page.locator('#k-status')).to_contain_text('1 possible connection',timeout=20000)
            page.reload(wait_until="domcontentloaded")
            page.evaluate("switchDashTab('map')")
            page.locator('#knowledge summary').click()
            page.locator('#k-groups').get_by_text('Reopen related ideas').click()
            api.expect(page.locator('#k-status')).to_contain_text('1 possible connection')
            page.locator('#k-toggle').click()
            page.locator('#k-graph .kg-suggestion').click()
            api.expect(page.locator('#k-focus')).to_contain_text('restore my lost documents')
            page.locator('#k-focus').get_by_text('Confirm connection').click()
            api.expect(page.locator('#k-counts')).to_contain_text('1 confirmed')
            page.locator('#k-mode').select_option('linked')
            page.locator('#k-graph .kg-leaves button').first.click()
            page.locator('#k-focus').get_by_text('Open original message').click()
            api.expect(page.locator('#archive-branch-choice')).to_have_value('old')
            browser.close()
    finally:
        runtime.close()


def test_uploaded_archive_organizes_without_a_manual_trace(tmp_path):
    import zipfile
    api=pytest.importorskip("playwright.sync_api")
    runtime=UnifiedRuntime("local", {"SEED_REFLECTIONS_HOST":"127.0.0.1"}, fastapi=True)
    try:
        with api.sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            page=browser.new_page(viewport={"width":390,"height":844})
            page.set_default_timeout(20000)
            page.goto(f"http://127.0.0.1:{runtime.port}/consumer",wait_until="domcontentloaded")
            source=tmp_path/"original.zip"
            fixture(source)
            archive=tmp_path/"history.zip"
            with zipfile.ZipFile(source) as src, zipfile.ZipFile(archive,'w') as out:
                for name in src.namelist():
                    out.writestr(name,src.read(name).replace(b"Orchard",b"RoseGarden")
                                 .replace(b"Discarded draft",b"RoseGarden first draft")
                                 .replace(b"Approved draft",b"RoseGarden correction"))
            page.locator('#workspace-agent-root input[type=file][multiple]').first.set_input_files(str(archive))
            api.expect(page.locator(".aw-import-receipts")).to_contain_text("Partial",timeout=30000)
            page.evaluate("switchDashTab('map')")
            page.locator('#knowledge summary').click()
            api.expect(page.locator('#k-organizer')).to_be_visible()
            api.expect(page.locator('#k-organizer')).to_contain_text('1 automatic topic',timeout=15000)
            api.expect(page.locator('#k-groups')).to_contain_text('1 conversation / 1 platform')
            page.get_by_label('Subject coverage').select_option('across')
            api.expect(page.locator('#k-organizer')).to_contain_text('No matching subjects')
            page.get_by_label('Subject coverage').select_option('all')
            page.locator('#k-groups').get_by_text('rosegarden',exact=True).click()
            api.expect(page.locator('.topic-passages article')).to_have_count(2)
            assert page.locator('#knowledge').evaluate("e=>e.scrollWidth<=e.clientWidth+1")
            page.get_by_role('button',name='Intellectual history',exact=True).click()
            api.expect(page.get_by_label('Projects containing this subject')).to_be_visible()
            api.expect(page.get_by_role('button',name='User wording',exact=False)).to_have_count(0)
            page.get_by_label('Subject module').select_option('development')
            page.get_by_role('button',name='Corrections',exact=False).click()
            api.expect(page.locator('.topic-passages article')).to_have_count(1)
            page.get_by_label('Subject module').select_option('')
            api.expect(page.locator('.topic-passages article')).to_have_count(2)
            page.locator('.topic-passages article').filter(has_text='first draft').get_by_label('Mark history stage').select_option('rejected')
            api.expect(page.locator('.topic-passages')).to_contain_text('Your label \u00b7 Rejected proposals')
            assert page.locator('#knowledge').evaluate("e=>e.scrollWidth<=e.clientWidth+1")
            page.get_by_role('button',name='Your label',exact=False).click()
            api.expect(page.locator('.topic-passages article:focus')).to_contain_text('first draft')
            page.locator('.topic-passages article').filter(has_text='first draft').get_by_text('Open original message').click()
            api.expect(page.locator('#archive-branch-choice')).to_have_value('old')
            browser.close()
    finally:
        runtime.close()
