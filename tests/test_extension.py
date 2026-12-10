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
        if (s === 'main section') return this.tagName === 'SECTION' && this.closest('main') !== null;
        if (s === 'main') return this.tagName === 'MAIN';
        if (s === '[data-markdown-copy]') return 'data-markdown-copy' in this._attrs;
        if (s === '[data-virtualized-turn-content]') return 'data-virtualized-turn-content' in this._attrs;
        if (s === '[class*="user-message"]') return this.className.includes('user-message');
        if (s === '[aria-label]') return 'aria-label' in this._attrs;
        if (s === 'ms-chat-turn') return this.tagName === 'MS-CHAT-TURN';
        if (s === '[data-turn-role]') return 'data-turn-role' in this._attrs;
        if (s === '.chat-turn-container') return this.className.split(/\s+/).includes('chat-turn-container');
        if (s === 'ms-text-chunk') return this.tagName === 'MS-TEXT-CHUNK';
        if (s === 'ms-prompt-chunk') return this.tagName === 'MS-PROMPT-CHUNK';
        if (s === 'ms-cmark-node') return this.tagName === 'MS-CMARK-NODE';
        if (s === 'ms-prompt-title') return this.tagName === 'MS-PROMPT-TITLE';
        if (s === 'ms-prompt-title input') return this.tagName === 'INPUT' && this.closest('ms-prompt-title') !== null;
        if (s === '.author-label') return this.className.split(/\s+/).includes('author-label');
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

// Case 5 (MIKH regression): User bubbles have [data-message-author-role="user"], assistant turns DO NOT have [data-message-author-role]
// Tier 1 MUST NOT short-circuit and drop all assistant replies!
const mikhTurn1 = makeEl('article', { 'data-testid': 'conversation-turn-1', 'data-turn': 'user' }, [
  makeEl('div', { 'data-message-author-role': 'user' }, [], 'What does OBI and PROV-O represent?')
]);
const mikhTurn2 = makeEl('article', { 'data-testid': 'conversation-turn-2', 'data-turn': 'assistant' }, [
  makeEl('h6', { class: 'sr-only' }, [], 'ChatGPT said:'),
  makeEl('div', { class: 'markdown' }, [
    makeEl('h2', {}, [], 'ACES RM Master Development Specification — Version 1.0'),
    makeEl('p', {}, [], 'OBI and PROV-O represent organized bodies of formal human understanding.')
  ])
]);
const mikhTurn3 = makeEl('article', { 'data-testid': 'conversation-turn-3', 'data-turn': 'user' }, [
  makeEl('div', { 'data-message-author-role': 'user' }, [], 'Create modules of intelligence.')
]);
const mikhTurn4 = makeEl('article', { 'data-testid': 'conversation-turn-4', 'data-turn': 'assistant' }, [
  makeEl('h6', { class: 'sr-only' }, [], 'ChatGPT said:'),
  makeEl('div', { class: 'markdown' }, [makeEl('p', {}, [], '10-phase revised ACES RM construction plan.')])
]);
const root5 = makeEl('div', {}, [mikhTurn1, mikhTurn2, mikhTurn3, mikhTurn4]);
const doc5 = { title: 'MIKH - ChatGPT', querySelectorAll: sel => root5.querySelectorAll(sel) };
const r5 = E.extract(doc5, { hostname: 'chatgpt.com', origin: 'https://chatgpt.com', pathname: '/c/6aaf4c35-9348-83e8-ad82-5c1c5b7265fe' });
if (!r5.ok || r5.messages.length !== 4 || r5.userCount !== 2 || r5.assistantCount !== 2 || r5.oneSided !== false || !r5.messages[1].text.includes('Master Development Specification')) {
  console.error('CASE 5 FAILED:', JSON.stringify(r5));
  process.exit(1);
}

// Case 6 (Hybrid split DOM): User bubbles only have [data-message-author-role="user"] and assistant blocks ONLY have .markdown-new-styling (no <article>, no heading)
const hybU1 = makeEl('div', { 'data-message-author-role': 'user' }, [], 'First user question');
const hybA1 = makeEl('div', { class: 'markdown-new-styling' }, [makeEl('p', {}, [], 'First detailed ChatGPT answer about OBI.')]);
const hybU2 = makeEl('div', { 'data-message-author-role': 'user' }, [], 'Second user question');
const hybA2 = makeEl('div', { class: 'markdown-new-styling' }, [makeEl('p', {}, [], 'Second detailed ChatGPT answer about ACES RM.')]);
const root6 = makeEl('div', {}, [hybU1, hybA1, hybU2, hybA2]);
const doc6 = { title: 'MIKH - ChatGPT', querySelectorAll: sel => root6.querySelectorAll(sel) };
const r6 = E.extract(doc6, { hostname: 'chatgpt.com', origin: 'https://chatgpt.com', pathname: '/c/6aaf4c35-9348-83e8-ad82-5c1c5b7265fe' });
if (!r6.ok || r6.messages.length !== 4 || r6.messages[0].role !== 'user' || r6.messages[1].role !== 'assistant' || r6.messages[2].role !== 'user' || r6.messages[3].role !== 'assistant') {
  console.error('CASE 6 FAILED:', JSON.stringify(r6));
  process.exit(1);
}

// Case 7 (Honest one-sided warning): If a page genuinely only yields user prompts, oneSided MUST be true
const onlyU1 = makeEl('div', { 'data-message-author-role': 'user' }, [], 'Prompt one');
const onlyU2 = makeEl('div', { 'data-message-author-role': 'user' }, [], 'Prompt two');
const root7 = makeEl('div', {}, [onlyU1, onlyU2]);
const doc7 = { title: 'MIKH - ChatGPT', querySelectorAll: sel => root7.querySelectorAll(sel) };
const r7 = E.extract(doc7, { hostname: 'chatgpt.com', origin: 'https://chatgpt.com', pathname: '/c/6aaf4c35-9348-83e8-ad82-5c1c5b7265fe' });
if (!r7.ok || r7.oneSided !== true || r7.userCount !== 2 || r7.assistantCount !== 0) {
  console.error('CASE 7 FAILED:', JSON.stringify(r7));
  process.exit(1);
}

// Case 8 ("Loading older messages..." wait + strict top-to-bottom chronological order when starting near bottom)
(async () => {
  const allTurns = [
    { id: 't1', role: 'user', text: 'Turn 1: OBI and PROV-O' },
    { id: 't2', role: 'assistant', text: 'Turn 2: Detailed OBI response' },
    { id: 't3', role: 'user', text: 'Turn 3: ACES RM standalone' },
    { id: 't4', role: 'assistant', text: 'Turn 4: ACES RM standalone reply' },
    { id: 't5', role: 'user', text: 'Turn 5: Body to business' },
    { id: 't6', role: 'assistant', text: 'Turn 6: Bionetiks reply' },
    { id: 't7', role: 'user', text: 'Turn 7: Master specification' },
    { id: 't8', role: 'assistant', text: 'Turn 8: Master specification v1.0 Sections 01-33' }
  ];
  let loadedFrom = 4; // starts with only turns 5..8 mounted, user scrolled near bottom
  let loadingTicks = 0;
  let scrollTopVal = 1200;
  const scroller = makeEl('div', { id: 'scroller' }, []);
  scroller.clientHeight = 400;
  Object.defineProperty(scroller, 'scrollHeight', { get() { return (allTurns.length - loadedFrom) * 350; } });
  Object.defineProperty(scroller, 'scrollTop', {
    get() { return scrollTopVal; },
    set(v) {
      scrollTopVal = Math.max(0, v);
      if (scrollTopVal === 0 && loadedFrom > 0) {
        loadingTicks++;
        if (loadingTicks >= 2) { loadedFrom = Math.max(0, loadedFrom - 2); loadingTicks = 0; }
      }
      renderWindow();
    }
  });
  function renderWindow() {
    scroller.children = [];
    scroller.childNodes = [];
    if (loadedFrom > 0 && scrollTopVal === 0) {
      const loader = makeEl('div', { 'aria-busy': 'true' }, [], 'Loading older messages…');
      loader.parentElement = scroller;
      scroller.children.push(loader);
      scroller.childNodes.push(loader);
    }
    const startIdx = Math.max(loadedFrom, loadedFrom + Math.floor(scrollTopVal / 350));
    const endIdx = Math.min(allTurns.length, startIdx + 3);
    for (let i = startIdx; i < endIdx; i++) {
      const t = allTurns[i];
      const node = makeEl('article', { 'data-testid': 'conversation-turn-' + (i + 1), 'data-turn': t.role, 'data-turn-id': t.id }, [
        makeEl('div', { class: t.role === 'assistant' ? 'markdown' : 'whitespace-pre-wrap' }, [], t.text)
      ]);
      node.parentElement = scroller;
      scroller.children.push(node);
      scroller.childNodes.push(node);
    }
  }
  renderWindow();
  const doc8 = {
    title: 'MIKH - ChatGPT',
    body: scroller,
    documentElement: scroller,
    scrollingElement: scroller,
    querySelectorAll: sel => scroller.querySelectorAll(sel)
  };
  const r8 = await E.collectFullThread(
    doc8,
    { hostname: 'chatgpt.com', origin: 'https://chatgpt.com', pathname: '/c/6aaf4c35-9348-83e8-ad82-5c1c5b7265fe' },
    { innerHeight: 400, getComputedStyle: () => ({ overflowY: 'auto' }) },
    { quietMs: 5, maxWaitMs: 15, requiredTopStable: 2 }
  );
  const gotTexts = (r8.messages || []).map(m => m.text);
  const expectedTexts = allTurns.map(t => t.text);
  if (!r8.ok || !r8.completeCoverage || JSON.stringify(gotTexts) !== JSON.stringify(expectedTexts)) {
    console.error('CASE 8 FAILED:', JSON.stringify({ ok: r8.ok, completeCoverage: r8.completeCoverage, reachedTop: r8.reachedTop, reachedBottom: r8.reachedBottom, gotTexts }));
    process.exit(1);
  }

  // Case 9 (EXACT live late-2026 ChatGPT DOM from user layout report):
  // ZERO [data-message-author-role], ZERO <article>, ZERO .markdown/.prose!
  // Uses plain <main><section>, nested <h5><span class="sr-only">You said:</span></h5> + <h5><span class="sr-only">ChatGPT said:</span></h5>,
  // bg-user-message, data-markdown-copy blocks, turn-action-controls & acrobat-chatgpt buttons!
  function wireSiblings(parent) {
    for (let i = 0; i < parent.children.length; i++) {
      parent.children[i].nextElementSibling = parent.children[i + 1] || null;
      wireSiblings(parent.children[i]);
    }
  }
  const sec1 = makeEl('section', {}, [
    makeEl('header', {}, [
      makeEl('h5', { class: 'sr-only' }, [makeEl('span', { class: 'sr-only' }, [], 'You said:')])
    ]),
    makeEl('div', { class: 'group/user-message bg-user-message text-user-message' }, [], 'Explain OBI and PROV-O methodologies.'),
    makeEl('div', { class: 'turn-action-controls' }, [], 'Copy')
  ]);
  const sec2 = makeEl('section', {}, [
    makeEl('header', {}, [
      makeEl('h5', { class: 'sr-only' }, [makeEl('span', { class: 'sr-only' }, [], 'ChatGPT said:')])
    ]),
    makeEl('div', { 'data-virtualized-turn-content': '' }, [
      makeEl('p', { 'data-markdown-copy': '' }, [], 'Stop requiring one neural model to contain the entirety of intelligence.'),
      makeEl('p', { 'data-markdown-copy': '' }, [], 'Put accumulated human problem-solving experience into explicit ontologies.')
    ]),
    makeEl('div', { class: 'turn-action-controls' }, [
      makeEl('div', { class: 'acrobat-chatgpt-response-convert-btn' }, [], 'Convert chat to PDF')
    ])
  ]);
  const pairedSec3 = makeEl('section', {}, [
    makeEl('h5', { class: 'sr-only' }, [], 'You said:'),
    makeEl('div', { class: 'bg-user-message' }, [], 'Now write the master specification for ACES RM.'),
    makeEl('h6', { class: 'sr-only' }, [], 'ChatGPT said:'),
    makeEl('div', { 'data-markdown-copy': '' }, [
      makeEl('h2', {}, [], 'ACES RM Master Development Specification — Version 1.0'),
      makeEl('p', {}, [], 'Section 01 defines the permanent intellectual orientation.')
    ])
  ]);
  const main9 = makeEl('main', {}, [sec1, sec2, pairedSec3]);
  wireSiblings(main9);
  const doc9 = { title: 'MIKH - ChatGPT', querySelectorAll: sel => main9.querySelectorAll(sel) };
  const r9 = E.extract(doc9, { hostname: 'chatgpt.com', origin: 'https://chatgpt.com', pathname: '/c/6aaf4c35-9348-83e8-ad82-5c1c5b7265fe' });
  if (!r9.ok || r9.messages.length !== 4 || r9.userCount !== 2 || r9.assistantCount !== 2 || r9.oneSided !== false) {
    console.error('CASE 9 FAILED:', JSON.stringify(r9));
    process.exit(1);
  }
  if (!r9.messages[1].text.includes('Stop requiring one neural model') || !r9.messages[3].text.includes('Master Development Specification') || r9.messages[1].text.includes('Convert chat to PDF')) {
    console.error('CASE 9 CONTENT FAILED:', JSON.stringify(r9.messages));
    process.exit(1);
  }

  // Case 10 (Google AI Studio: aistudio.google.com ms-chat-turn + data-turn-role + ms-thought-chunk exclusion + prompt title)
  const aisTitle = makeEl('ms-prompt-title', {}, [makeEl('input', { 'aria-label': 'Prompt name' }, [])]);
  aisTitle.children[0].value = 'Seed-Class Intelligence Module 1';
  const aisTurn1 = makeEl('ms-chat-turn', {}, [
    makeEl('div', { class: 'chat-turn-container user', 'data-turn-role': 'User' }, [
      makeEl('div', { class: 'author-label' }, [], 'User'),
      makeEl('ms-prompt-chunk', {}, [
        makeEl('ms-text-chunk', {}, [
          makeEl('ms-cmark-node', {}, [makeEl('p', {}, [], 'Define the database storage implementation for Step 8.1.')])
        ])
      ])
    ])
  ]);
  const aisTurn2 = makeEl('ms-chat-turn', {}, [
    makeEl('div', { class: 'chat-turn-container model', 'data-turn-role': 'Model' }, [
      makeEl('div', { class: 'author-label' }, [], 'Model'),
      makeEl('ms-thought-chunk', {}, [
        makeEl('div', { class: 'thought-header' }, [], 'Thoughts'),
        makeEl('ms-text-chunk', {}, [makeEl('p', {}, [], 'Internal hidden chain of thought that should stay excluded.')])
      ]),
      makeEl('ms-prompt-chunk', {}, [
        makeEl('ms-text-chunk', {}, [
          makeEl('ms-cmark-node', {}, [
            makeEl('p', {}, [], 'Once these are done, the core engine (SeedFlow -> ACES -> Persona -> Memory) is functional.'),
            makeEl('p', {}, [], 'Shall we proceed with defining the database storage implementation (Step 8.1)?')
          ])
        ])
      ]),
      makeEl('div', { class: 'turn-footer' }, [makeEl('button', {}, [], 'Rerun')])
    ])
  ]);
  const root10 = makeEl('div', {}, [aisTitle, aisTurn1, aisTurn2]);
  const doc10 = { title: 'Google AI Studio', querySelectorAll: sel => root10.querySelectorAll(sel) };
  const r10 = E.extract(doc10, { hostname: 'aistudio.google.com', origin: 'https://aistudio.google.com', pathname: '/prompts/1abcDEF23456' });
  if (!r10.ok || r10.platform !== 'aistudio' || r10.title !== 'Seed-Class Intelligence Module 1' || r10.messages.length !== 2 || r10.userCount !== 1 || r10.assistantCount !== 1) {
    console.error('CASE 10 FAILED:', JSON.stringify(r10));
    process.exit(1);
  }
  if (!r10.messages[1].text.includes('SeedFlow -> ACES') || r10.messages[1].text.includes('Internal hidden chain of thought')) {
    console.error('CASE 10 CONTENT FAILED:', JSON.stringify(r10.messages));
    process.exit(1);
  }

  // Case 11 (Banner error state: unsupported page MUST NOT render green "Capture ready" title)
  const createdNodes = [];
  const fakeDoc = {
    body: {
      children: [],
      appendChild(n) { this.children.push(n); return n; }
    },
    getElementById(id) { return createdNodes.find(n => n.id === id) || null; },
    createElement(tag) {
      const node = {
        tagName: tag.toUpperCase(),
        id: '',
        style: {},
        textContent: '',
        children: [],
        get firstChild() { return this.children[0] || null; },
        setAttribute() {},
        appendChild(c) { this.children.push(c); return c; },
        removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); }
      };
      createdNodes.push(node);
      return node;
    }
  };
  const fakeWin = {};
  E.startTabCapture(fakeDoc, { hostname: 'example.com', origin: 'https://example.com', pathname: '/foo' }, fakeWin, true);
  await new Promise(r => setTimeout(r, 20));
  const banner = fakeDoc.getElementById('seedreflections-capture-banner');
  const titleSpan = banner && banner.children[0] && banner.children[0].children[0];
  if (!titleSpan || titleSpan.textContent.includes('ready') || titleSpan.style.color !== '#f87171') {
    console.error('CASE 11 FAILED:', JSON.stringify({ title: titleSpan && titleSpan.textContent, color: titleSpan && titleSpan.style.color }));
    process.exit(1);
  }
  console.log('OK', r1.messages.length, r2.messages.length, r3.messages[0].text.length, r5.messages.length, r6.messages.length, r8.messages.length, r9.messages.length, r10.messages.length);
})();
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
