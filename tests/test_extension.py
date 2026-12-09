import json
import os
import shutil
import subprocess
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from test_unified_runtime import UnifiedRuntime

ROOT = Path(__file__).resolve().parents[1]
EXT = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"


def node_path():
    npm = shutil.which("npm")
    if not npm or not shutil.which("node"):
        return None
    root = subprocess.run([npm, "root", "-g"], capture_output=True, text=True).stdout.strip()
    return root if root and (Path(root) / "playwright").exists() else None


def post(runtime, path, body, headers):
    request = urllib.request.Request(f"http://127.0.0.1:{runtime.port}{path}", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


class ExtensionTests(unittest.TestCase):
    def test_manifest_asks_for_the_least_it_needs(self):
        manifest = json.loads((ROOT / "extension/manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(sorted(manifest["permissions"]), ["activeTab", "scripting", "storage"])
        self.assertNotIn("host_permissions", manifest)                 # no standing access to any site
        self.assertNotIn("content_scripts", manifest)                  # nothing runs unless the person clicks
        self.assertNotIn("background", manifest)                       # nothing runs in the background
        self.assertLessEqual(len(manifest["description"]), 132)        # Chrome Web Store hard limit
        opt_hosts = manifest.get("optional_host_permissions") or []
        for banned in ("https://*/*", "http://*/*", "<all_urls>", "*://*/*"):
            self.assertNotIn(banned, opt_hosts)
        for icon in manifest["icons"].values():
            self.assertTrue((ROOT / "extension" / icon).exists())
        # Zero eval / remote script execution (MV3 Remote Hosted Code policy)
        for js_file in (ROOT / "extension").rglob("*.js"):
            src = js_file.read_text(encoding="utf-8")
            self.assertNotIn("eval(", src)
            self.assertNotIn("new Function(", src)

    def test_readers_handle_late_2026_chatgpt_turn_dom_without_author_role_attr(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js not available")
        script = r"""
const E = require('./extension/lib/extract.js');
function makeEl(tag, attrs, children, text) {
  const el = {
    nodeType: 1, tagName: tag.toUpperCase(),
    className: attrs.class || '',
    _attrs: attrs, childNodes: [], children: [], parentElement: null,
    getAttribute(k) { return this._attrs[k] ?? null; },
    matches(sel) {
      return sel.split(',').map(s => s.trim()).some(s => {
        if (s === 'main article') return this.tagName === 'ARTICLE' && this.parentElement && this.parentElement.tagName === 'MAIN';
        if (s.startsWith('article[data-testid^="conversation-turn-"]')) return this.tagName === 'ARTICLE' && String(this._attrs['data-testid'] || '').startsWith('conversation-turn-');
        if (s.startsWith('[data-testid^="conversation-turn-"]')) return String(this._attrs['data-testid'] || '').startsWith('conversation-turn-');
        if (s === '[data-turn="user"]') return this._attrs['data-turn'] === 'user';
        if (s === '[data-turn="assistant"]') return this._attrs['data-turn'] === 'assistant';
        if (s === '.markdown') return this.className.includes('markdown');
        if (s === '.prose') return this.className.includes('prose');
        if (s === '[data-testid="user-message"]') return this._attrs['data-testid'] === 'user-message';
        if (s === 'h5') return this.tagName === 'H5';
        if (s === 'h6') return this.tagName === 'H6';
        if (s.includes('sr-only')) return this.className.includes('sr-only');
        return false;
      });
    },
    closest(sel) { let c = this; while (c) { if (c.matches(sel)) return c; c = c.parentElement; } return null; },
    querySelectorAll(sel) {
      const out = [];
      (function walk(n) {
        for (const ch of n.children || []) { if (ch.matches && ch.matches(sel)) out.push(ch); walk(ch); }
      })(this);
      return out;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    get textContent() { return this.childNodes.map(c => c.nodeType === 3 ? c.nodeValue : c.textContent).join(''); }
  };
  if (text) el.childNodes.push({ nodeType: 3, nodeValue: text });
  for (const ch of children || []) { ch.parentElement = el; el.children.push(ch); el.childNodes.push(ch); }
  return el;
}
const turn1 = makeEl('article', { 'data-testid': 'conversation-turn-1', 'data-turn': 'user' }, [
  makeEl('h5', { class: 'sr-only' }, [], 'You said:'),
  makeEl('div', { class: 'whitespace-pre-wrap' }, [], 'Explain MIKH intellectual examination lenses.')
]);
const turn2 = makeEl('article', { 'data-testid': 'conversation-turn-2', 'data-turn': 'assistant' }, [
  makeEl('h6', { class: 'sr-only' }, [], 'ChatGPT said:'),
  makeEl('div', { class: 'markdown prose' }, [
    makeEl('h2', {}, [], '08.2 Intellectual examination lenses'),
    makeEl('p', {}, [], 'Each lens must contain an actual investigative operation.')
  ])
]);
const main = makeEl('main', {}, [turn1, turn2]);
const doc = { title: 'MIKH - ChatGPT', querySelectorAll: sel => main.querySelectorAll(sel) };
const res = E.extract(doc, { hostname: 'chatgpt.com', origin: 'https://chatgpt.com', pathname: '/c/6aaf4c35-9348-83e8-ad82-5c1c5b7265fe' });
if (!res.ok || res.messages.length !== 2 || res.messages[0].role !== 'user' || res.messages[1].role !== 'assistant' || !res.messages[1].text.includes('08.2 Intellectual examination lenses')) {
  console.error('FAILED:', JSON.stringify(res));
  process.exit(1);
}
console.log('OK', res.messages.length);
"""
        done = subprocess.run([node, "-e", script], cwd=str(ROOT), capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_chatgpt_reader_recovers_from_empty_role_markers_and_non_main_dom(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js not available")
        script = r"""
const E = require('./extension/lib/extract.js');
function makeEl(tag, attrs, children, text) {
  const el = {
    nodeType: 1, tagName: tag.toUpperCase(),
    className: attrs.class || '',
    _attrs: attrs, childNodes: [], children: [], parentElement: null,
    getAttribute(k) { return this._attrs[k] ?? null; },
    matches(sel) {
      return sel.split(',').map(s => s.trim()).some(s => {
        if (s === '*') return true;
        if (s === '[data-message-author-role]') return 'data-message-author-role' in this._attrs;
        if (s === '[data-turn-id]') return 'data-turn-id' in this._attrs;
        if (s === 'article') return this.tagName === 'ARTICLE';
        if (s === '[role="article"]') return this._attrs.role === 'article';
        if (s === '[class*="markdown"]') return this.className.includes('markdown');
        if (s === '.markdown') return this.className.split(/\s+/).includes('markdown');
        if (s === '.prose') return this.className.split(/\s+/).includes('prose');
        if (s === 'h5') return this.tagName === 'H5';
        if (s === 'h6') return this.tagName === 'H6';
        if (s === '[class*="sr-only"]') return this.className.includes('sr-only');
        if (s === '#thread') return this._attrs.id === 'thread';
        return false;
      });
    },
    closest(sel) { let c = this; while (c) { if (c.matches(sel)) return c; c = c.parentElement; } return null; },
    querySelectorAll(sel) {
      const out = [];
      (function walk(n) {
        for (const ch of n.children || []) { if (ch.matches && ch.matches(sel)) out.push(ch); walk(ch); }
      })(this);
      return out;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    get textContent() { return this.childNodes.map(c => c.nodeType === 3 ? c.nodeValue : c.textContent).join(''); }
  };
  if (text) el.childNodes.push({ nodeType: 3, nodeValue: text });
  for (const ch of children || []) { ch.parentElement = el; el.children.push(ch); el.childNodes.push(ch); }
  return el;
}

// Case 1: Empty [data-message-author-role] markers MUST NOT short-circuit fallbacks, and NO <main>/<article> wrapper exists
const emptyMarker = makeEl('div', { 'data-message-author-role': 'assistant' }, [], '');
const userBlock = makeEl('div', {}, [
  makeEl('h5', { class: 'sr-only' }, [], 'You said:'),
  makeEl('div', {}, [], 'Describe the MIKH intellectual examination lenses.')
]);
const assistantBlock = makeEl('div', {}, [
  makeEl('h6', { class: 'sr-only' }, [], 'ChatGPT said:'),
  makeEl('div', { class: 'markdown-new-styling' }, [
    makeEl('h3', {}, [], '08.2 Intellectual examination lenses'),
    makeEl('p', {}, [], 'The engine shall possess an expandable collection of intellectual examination lenses.')
  ])
]);
const root1 = makeEl('div', { id: 'thread' }, [emptyMarker, userBlock, assistantBlock]);
const doc1 = { title: 'MIKH - ChatGPT', querySelectorAll: sel => root1.querySelectorAll(sel) };
const r1 = E.extract(doc1, { hostname: 'chatgpt.com', origin: 'https://chatgpt.com', pathname: '/c/6aaf4c35-9348-83e8-ad82-5c1c5b7265fe' });
if (!r1.ok || r1.messages.length !== 2 || r1.messages[0].role !== 'user' || r1.messages[1].role !== 'assistant' || !r1.messages[1].text.includes('08.2 Intellectual examination lenses')) {
  console.error('CASE 1 FAILED:', JSON.stringify(r1));
  process.exit(1);
}

// Case 2: Pure structural fallback inside #thread with zero known classes/attributes
const plainTurn1 = makeEl('div', {}, [makeEl('p', {}, [], 'First user question about MIKH architecture and ontology.')]);
const plainTurn2 = makeEl('div', {}, [makeEl('p', {}, [], 'Detailed assistant response outlining Semantic, Ontological, Epistemological, and Functional lenses.')]);
const root2 = makeEl('div', {}, [makeEl('div', { id: 'thread' }, [plainTurn1, plainTurn2])]);
const doc2 = { title: 'MIKH - ChatGPT', querySelectorAll: sel => root2.querySelectorAll(sel) };
const r2 = E.extract(doc2, { hostname: 'chatgpt.com', origin: 'https://chatgpt.com', pathname: '/c/6aaf4c35-9348-83e8-ad82-5c1c5b7265fe' });
if (!r2.ok || r2.messages.length !== 2 || !r2.messages[1].text.includes('Ontological')) {
  console.error('CASE 2 FAILED:', JSON.stringify(r2));
  process.exit(1);
}

// Case 3: Multi-part assistant turn (reasoning summary + main markdown body) MUST keep BOTH parts, not truncate to first .markdown
const multiTurn = makeEl('article', { 'data-testid': 'conversation-turn-2', 'data-turn': 'assistant' }, [
  makeEl('h6', { class: 'sr-only' }, [], 'ChatGPT said:'),
  makeEl('div', { class: 'markdown' }, [makeEl('p', {}, [], 'Thought for 4 seconds about MIKH.')]),
  makeEl('div', { class: 'markdown' }, [
    makeEl('h3', {}, [], 'Foundational intellectual directive'),
    makeEl('p', {}, [], 'Examine every intellectual resource beyond its surface presentation.')
  ])
]);
const root3 = makeEl('div', {}, [multiTurn]);
const doc3 = { title: 'MIKH - ChatGPT', querySelectorAll: sel => root3.querySelectorAll(sel) };
const r3 = E.extract(doc3, { hostname: 'chatgpt.com', origin: 'https://chatgpt.com', pathname: '/c/6aaf4c35-9348-83e8-ad82-5c1c5b7265fe' });
if (!r3.ok || r3.messages.length !== 1 || !r3.messages[0].text.includes('Foundational intellectual directive') || !r3.messages[0].text.includes('Examine every intellectual resource')) {
  console.error('CASE 3 FAILED:', JSON.stringify(r3));
  process.exit(1);
}

// Case 4: startTabCapture / getTabCapture exposes tab-persistent job state
const fakeWin = { setTimeout: () => {} };
const job = E.startTabCapture(doc3, { hostname: 'chatgpt.com', origin: 'https://chatgpt.com', pathname: '/c/6aaf4c35-9348-83e8-ad82-5c1c5b7265fe' }, fakeWin, false);
if (!job || job.status !== 'running' || !E.getTabCapture(fakeWin)) {
  console.error('CASE 4 FAILED:', JSON.stringify(job));
  process.exit(1);
}

console.log('OK', r1.messages.length, r2.messages.length, r3.messages[0].text.length);
"""
        done = subprocess.run([node, "-e", script], cwd=str(ROOT), capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_clipper_approval_modal_uses_visible_show_class_and_redirect_guard(self):
        dash = (ROOT / "consumer-dashboard.html").read_text(encoding="utf-8")
        self.assertIn("overlay.className = 'modal-overlay show'", dash)
        self.assertIn("overlay.style.display = 'flex'", dash)
        self.assertIn("seed_pending_clipper_code", dash)
        self.assertNotIn("overlay.className = 'modal-overlay active'", dash)
        home = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn("approve_clipper", home)
        self.assertIn("/consumer?approve_clipper=", home)

    def test_one_click_clipper_pair_flow_is_single_use_and_auth_gated(self):
        import tempfile
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        import clipper_pair_store
        import archive_store
        import auth_store
        from scia_api.app import create_app

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch.object(clipper_pair_store, "DB_PATH", root / "pair.db"),
                patch.object(archive_store, "DB_PATH", root / "archive.db"),
                patch.object(auth_store, "DB_PATH", root / "archive.db"),
            ):
                app = create_app(mode="local", data_dir=root / "data")
                with TestClient(app) as client:
                    started = client.post("/api/v2/integrations/clipper-pair/start", headers={"Origin": EXT})
                    self.assertEqual(started.status_code, 200)
                    data = started.json()
                    self.assertTrue(data["code"].startswith("SEED-"))
                    self.assertIn("approve_clipper=" + data["code"], data["approve_url"])

                    # Still pending before user approves
                    p1 = client.post("/api/v2/integrations/clipper-pair/poll", json={"code": data["code"], "poll_secret": data["poll_secret"]})
                    self.assertEqual(p1.status_code, 200)
                    self.assertEqual(p1.json()["status"], "pending")

                    # Wrong poll_secret is rejected
                    bad = client.post("/api/v2/integrations/clipper-pair/poll", json={"code": data["code"], "poll_secret": "cpoll_wrong_secret_123456"})
                    self.assertEqual(bad.status_code, 400)

                    # Approve inside authenticated session
                    appr = client.post("/api/v2/integrations/clipper-pair/approve", json={"code": data["code"]})
                    self.assertEqual(appr.status_code, 200)
                    self.assertTrue(appr.json()["approved"])

                    # First poll delivers token ONCE
                    p2 = client.post("/api/v2/integrations/clipper-pair/poll", json={"code": data["code"], "poll_secret": data["poll_secret"]})
                    self.assertEqual(p2.status_code, 200)
                    self.assertEqual(p2.json()["status"], "approved")
                    self.assertTrue(p2.json()["token"].startswith("sr_live_"))

                    # Second poll NEVER returns token again
                    p3 = client.post("/api/v2/integrations/clipper-pair/poll", json={"code": data["code"], "poll_secret": data["poll_secret"]})
                    self.assertEqual(p3.status_code, 200)
                    self.assertEqual(p3.json()["status"], "consumed")
                    self.assertNotIn("token", p3.json())

    def test_local_server_lets_the_extension_deliver_with_a_token_and_nothing_else(self):
        runtime = UnifiedRuntime("local")
        try:
            _, made = runtime.request("POST", "/api/v2/integrations", {"name": "Browser extension", "provider": "browser_extension"})
            bearer = {"Authorization": "Bearer " + made["token"]}
            conversation = {"conversation": {"id": "ext-x", "title": "t", "messages": [{"id": "m1", "role": "user", "content": "hello"}]}}
            self.assertEqual(post(runtime, "/api/v2/integrations/import", conversation, {**bearer, "Origin": EXT}), 202)
            self.assertEqual(post(runtime, "/api/v2/integrations/ping", {}, {**bearer, "Origin": EXT}), 200)
            self.assertEqual(post(runtime, "/api/v2/integrations/ping", {}, {"Origin": EXT}), 403)                      # no token
            self.assertEqual(post(runtime, "/api/v2/integrations/import", conversation, {**bearer, "Origin": "http://evil.example"}), 403)
            self.assertEqual(post(runtime, "/api/v2/agent-tokens", {"name": "x"}, {**bearer, "Origin": EXT}), 403)      # other routes stay closed
            self.assertEqual(post(runtime, "/api/v2/imports", {"data": []}, {**bearer, "Origin": EXT}), 403)
        finally:
            runtime.close()

    @unittest.skipUnless(node_path(), "Node and Playwright are not installed")
    def test_readers_payload_and_delivery_against_a_real_server(self):
        runtime = UnifiedRuntime("local")
        try:
            _, made = runtime.request("POST", "/api/v2/integrations", {"name": "Browser extension", "provider": "browser_extension"})
            done = subprocess.run(["node", str(ROOT / "tests/extension/run.js"), f"http://127.0.0.1:{runtime.port}", made["token"]],
                                  capture_output=True, text=True, env={**os.environ, "NODE_PATH": node_path()}, timeout=120)
            results = json.loads(done.stdout.strip().splitlines()[-1])
            failed = [r for r in results if not r["ok"]]
            self.assertEqual(failed, [], failed)
            _, listing = runtime.request("GET", "/api/v2/conversations")
            titles = sorted(c["title"] for c in listing["conversations"])
            self.assertEqual(titles, ["Launch checklist", "Plan my launch week", "Pricing plan"])      # saved once each
        finally:
            runtime.close()

    @unittest.skipUnless(node_path(), "Node and Playwright are not installed")
    def test_the_real_extension_loads_and_its_popup_works(self):
        done = subprocess.run(["node", str(ROOT / "tests/extension/popup.js")], capture_output=True, text=True,
                              env={**os.environ, "NODE_PATH": node_path()}, timeout=120)
        results = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual([r for r in results if not r["ok"]], [], results)


if __name__ == "__main__":
    unittest.main()
