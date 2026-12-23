"""Real import through the dashboard. No assistant or provider credentials."""
import pytest
from scripts.archive_baseline import fixture
from tests.test_unified_runtime import UnifiedRuntime


def test_evidence_browser(tmp_path):
    api=pytest.importorskip("playwright.sync_api")
    runtime=UnifiedRuntime('local',{'SEED_REFLECTIONS_HOST':'127.0.0.1'},fastapi=True)
    try:
        with api.sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            page=browser.new_page()
            page.set_default_timeout(20000)
            page.goto(f'http://127.0.0.1:{runtime.port}/consumer',wait_until='domcontentloaded')
            path=tmp_path/'history.zip'
            fixture(path)
            page.locator('#workspace-agent-root input[type=file][multiple]').first.set_input_files(str(path))
            api.expect(page.locator('.aw-import-receipts')).to_contain_text('Partial',timeout=30000)
            with page.expect_response(lambda r: r.url.endswith('/modules/overview')) as action:
                page.evaluate("switchDashTab('modules')")
            assert action.value.url.endswith('/api/v2/modules/overview')
            assert '/api/v2/api/' not in action.value.url, action.value.url
            assert action.value.ok, action.value.status
            api.expect(page.locator('#sms-stats-strip')).to_contain_text('No AI cards yet')
            api.expect(page.locator('#sms-module-sets-grid')).to_be_hidden()
            api.expect(page.locator('#ev [role=status]')).to_contain_text('with suggested modules',timeout=55000)
            with page.expect_response(lambda r: r.url.endswith('/modules/sync-archive')) as sync:
                page.locator('[onclick="syncSmsArchive()"]').click()
            assert sync.value.ok and sync.value.json()['synced_total']>0
            api.expect(page.locator('#ev [role=status]')).to_contain_text('indexed conversations',timeout=55000)
            page.get_by_label('Search full messages').fill('Discarded draft')
            page.locator('#ev form button').click()
            api.expect(page.locator('#ev article').first).to_contain_text('alternate',timeout=12000)
            api.expect(page.locator('#ev svg')).to_be_visible()
            page.set_viewport_size({'width':390,'height':844})
            assert page.locator('#ev').evaluate('el=>el.scrollWidth<=el.clientWidth+1')
            page.locator('#ev article button').first.click()
            api.expect(page.locator('#archive-branch-choice')).to_have_value('old')
            browser.close()
    finally:
        runtime.close()
