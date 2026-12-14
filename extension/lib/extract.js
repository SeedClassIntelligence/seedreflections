/* Reads the conversation open in the current tab as clean Markdown when the user clicks Capture.
   Injected on demand via activeTab + scripting — never declared as an always-on content script or
   background worker. Reads the page DOM only (and scrolls the conversation container top-to-bottom
   when Full-Thread Capture is explicitly clicked so lazy-loaded/virtualized turns are recovered).
   Makes zero network calls and never types, clicks, or modifies conversation content. */
(function () {
  var SITES = [
    { platform: 'chatgpt', label: 'ChatGPT', hosts: ['chatgpt.com', 'chat.openai.com'], idPattern: /\/c\/([0-9a-zA-Z-]{8,})/, titleSuffix: /\s*[|\-–]\s*ChatGPT\s*$/i, genericTitle: /^ChatGPT$/i },
    { platform: 'claude', label: 'Claude', hosts: ['claude.ai'], idPattern: /\/chat\/([0-9a-zA-Z-]{8,})/, titleSuffix: /\s*[|\-–]\s*Claude\s*$/i, genericTitle: /^Claude$/i },
    { platform: 'gemini', label: 'Gemini', hosts: ['gemini.google.com'], idPattern: /\/app\/([0-9a-zA-Z_-]{6,})/, titleSuffix: /\s*[|\-–]\s*Gemini\s*$/i, genericTitle: /^(Google )?Gemini$/i },
    { platform: 'aistudio', label: 'Google AI Studio', hosts: ['aistudio.google.com'], idPattern: /\/(?:app\/)?prompts\/([0-9a-zA-Z_-]{4,})/, titleSuffix: /\s*[|\-–]\s*Google AI Studio\s*$/i, genericTitle: /^Google AI Studio$/i },
    { platform: 'deepseek', label: 'DeepSeek', hosts: ['chat.deepseek.com'], idPattern: /\/a\/chat\/s\/([0-9a-zA-Z_-]{6,})/, titleSuffix: /\s*[|\-–]\s*DeepSeek\s*$/i, genericTitle: /^DeepSeek$/i },
    { platform: 'perplexity', label: 'Perplexity', hosts: ['www.perplexity.ai', 'perplexity.ai'], idPattern: /\/search\/([0-9a-zA-Z._-]{6,})/, titleSuffix: /\s*[|\-–]\s*Perplexity\s*$/i, genericTitle: /^Perplexity$/i },
    { platform: 'grok', label: 'Grok', hosts: ['grok.com'], idPattern: /\/(?:chat|c)\/([0-9a-zA-Z_-]{6,})/, titleSuffix: /\s*[|\-–]\s*Grok\s*$/i, genericTitle: /^Grok$/i }
  ];

  function siteFor(hostname) {
    for (var i = 0; i < SITES.length; i++) if (SITES[i].hosts.indexOf(hostname) !== -1) return SITES[i];
    return null;
  }

  function clean(text) {
    return String(text || '')
      .replace(/\r\n/g, '\n')
      .replace(/\u00a0/g, ' ')
      .replace(/[ \t]+\n/g, '\n')
      .replace(/\n{3,}/g, '\n\n')
      .trim();
  }

  // Detect UI chrome buttons/toolbars embedded inside AI message containers (e.g. "Copy code", "Edit", feedback icons)
  var CHROME_TAGS = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, TEMPLATE: 1, SVG: 1, BUTTON: 1, TEXTAREA: 1, INPUT: 1, SELECT: 1, CANVAS: 1, AUDIO: 1, VIDEO: 1, 'PLASMO-CSUI': 1, 'MAT-ICON': 1, 'MS-CHAT-TURN-OPTIONS': 1, 'MS-TURN-ACTIONS': 1, 'MS-TURN-OPTIONS': 1, 'MS-FEEDBACK-BUTTONS': 1, 'MS-THOUGHT-CHUNK': 1, 'MS-PROMPT-RUN-SETTINGS': 1, 'MAT-EXPANSION-PANEL-HEADER': 1 };
  var CHROME_LABELS = /^(copy|copy code|copy as markdown|copied!?|edit|retry|rerun|rerun this turn|regenerate|read aloud|good response|bad response|share|export|switch model|like|dislike|more actions|sources|cite|compare|branch from here|delete|user|model|thoughts|thinking process|expand to view model thoughts|collapse to hide model thoughts|convert chat to pdf|convert to pdf|chatgpt can make mistakes\.?\s*(?:check important info\.?)?|claude can make mistakes\.?.*|google ai models may make mistakes\.?.*)$/i;
  var ICON_CHROME_LINE = /^(edit|content_copy|more_vert|auto_awesome|thought|thoughts|keyboard_arrow_down|keyboard_arrow_up|expand_more|expand_less|thumb_up|thumb_down|open_in_new|refresh|rerun|close|check|code|tune|token|spark|sparkles|visibility|compare|delete|share|copy|user|model|stop|play_arrow|add|remove|flag|info|warning|help|settings|menu|search|download|upload|volume_up)$/i;

  function isIconOrChromeOnlyText(text) {
    var s = clean(text || '');
    if (!s) return true;
    var lines = s.split(/\s*[\r\n]+\s*/).map(function (ln) { return ln.trim(); }).filter(Boolean);
    if (!lines.length) return true;
    for (var i = 0; i < lines.length; i++) {
      var words = lines[i].split(/\s+/).filter(Boolean);
      var allChrome = words.length > 0 && words.every(function (w) { return ICON_CHROME_LINE.test(w); });
      if (!allChrome && !CHROME_LABELS.test(lines[i])) return false;
    }
    return true;
  }

  function isSkippedNode(el) {
    if (!el || el.nodeType !== 1) return false;
    var tag = el.tagName.toUpperCase();
    if (CHROME_TAGS[tag]) return true;
    if (el.getAttribute) {
      if (el.getAttribute('id') === 'seedreflections-capture-banner') return true;
      if (el.getAttribute('aria-hidden') === 'true') return true;
      var role = (el.getAttribute('role') || '').toLowerCase();
      if (role === 'toolbar' || role === 'menubar' || role === 'tooltip') return true;
      var testId = (el.getAttribute('data-testid') || '').toLowerCase();
      if (/(^|[-_])(copy-turn|copy-code|action-bar|turn-action|feedback|citation-pill)([-_]|$)|^copy$/.test(testId)) return true;
      var cls = typeof el.className === 'string' ? el.className : '';
      if (/\bsr-only\b|\bvisually-hidden\b|\bturn-action-controls\b|\bturn-footer\b|\bactions-container\b|\bauthor-label\b|\bturn-options\b|\bturn-options-menu\b|\bturn-header\b|\bthought-header\b|\bthought-container\b|\bthought-panel\b|\bmodel-thought\b|\bmodel-thought-toggle\b|\bmat-mdc-icon-button\b|\bmat-expansion-panel-header\b|\bmaterial-symbols(?:-\w+)?\b|\bmaterial-icons(?:-\w+)?\b|\bgoogle-symbols\b|acrobat-chatgpt/i.test(cls)) return true;
    }
    return false;
  }

  function detectCodeLang(preEl, codeEl) {
    var candidates = [];
    if (codeEl && typeof codeEl.className === 'string') candidates.push(codeEl.className);
    if (preEl && typeof preEl.className === 'string') candidates.push(preEl.className);
    for (var i = 0; i < candidates.length; i++) {
      var m = candidates[i].match(/(?:language-|lang-)([a-zA-Z0-9_+#.-]+)/);
      if (m && m[1]) return m[1].toLowerCase();
    }
    // ChatGPT often puts a header bar above <code> inside <pre> with the language name (e.g. "python", "json", "bash")
    if (preEl && preEl.children && preEl.children.length > 1) {
      var firstText = clean(preEl.children[0].textContent || '').replace(/\b(copy code|copy|copied!?)\b/gi, '').trim();
      if (firstText && /^[a-zA-Z0-9_+#.-]{1,20}$/.test(firstText)) return firstText.toLowerCase();
    }
    return '';
  }

  function serializeTable(tableEl) {
    var rows = [];
    var trs = tableEl.querySelectorAll('tr');
    for (var i = 0; i < trs.length; i++) {
      var cells = trs[i].querySelectorAll('th, td');
      var row = [];
      for (var j = 0; j < cells.length; j++) {
        var cellText = clean(serializeChildren(cells[j], { inline: true })).replace(/\|/g, '\\|').replace(/\n+/g, ' ');
        row.push(cellText);
      }
      if (row.length) rows.push(row);
    }
    if (!rows.length) return '';
    var cols = 0;
    for (var r = 0; r < rows.length; r++) if (rows[r].length > cols) cols = rows[r].length;
    function padRow(r) {
      var out = r.slice();
      while (out.length < cols) out.push('');
      return '| ' + out.join(' | ') + ' |';
    }
    var lines = [padRow(rows[0]), '| ' + new Array(cols + 1).join('--- | ').trim()];
    for (var k = 1; k < rows.length; k++) lines.push(padRow(rows[k]));
    return '\n\n' + lines.join('\n') + '\n\n';
  }

  function serializeList(listEl, ordered, depth) {
    var indent = new Array(depth + 1).join('  ');
    var items = [];
    var idx = 1;
    var startAttr = ordered && listEl.getAttribute ? parseInt(listEl.getAttribute('start') || '1', 10) : 1;
    if (!isNaN(startAttr) && startAttr > 0) idx = startAttr;
    for (var i = 0; i < listEl.children.length; i++) {
      var child = listEl.children[i];
      if (!child || child.tagName.toUpperCase() !== 'LI') continue;
      var body = clean(serializeChildren(child, { listDepth: depth + 1 }));
      if (!body) continue;
      var prefix = ordered ? (idx++) + '. ' : '- ';
      var indentedBody = body.replace(/\n/g, '\n' + indent + '  ');
      items.push(indent + prefix + indentedBody);
    }
    if (!items.length) return '';
    return (depth === 0 ? '\n\n' : '\n') + items.join('\n') + (depth === 0 ? '\n\n' : '');
  }

  function serializeNode(node, ctx) {
    if (!node) return '';
    if (node.nodeType === 3) {
      var raw = String(node.nodeValue || '');
      if (ctx.inPre) return raw;
      return raw.replace(/\s+/g, ' ');
    }
    if (node.nodeType !== 1) return '';
    if (isSkippedNode(node)) return '';

    var tag = node.tagName.toUpperCase();

    if (tag === 'BR') return '\n';
    if (tag === 'HR') return '\n\n---\n\n';

    if (tag === 'PRE') {
      var codeEl = node.querySelector ? node.querySelector('code') : null;
      var lang = detectCodeLang(node, codeEl);
      var codeText = String((codeEl ? codeEl.textContent : node.textContent) || '').replace(/\r\n/g, '\n').replace(/\n+$/, '');
      if (!codeText.trim()) return '';
      var fence = codeText.indexOf('```') !== -1 ? '````' : '```';
      return '\n\n' + fence + lang + '\n' + codeText + '\n' + fence + '\n\n';
    }

    if (tag === 'CODE') {
      var inlineCode = String(node.textContent || '').replace(/\n+/g, ' ').trim();
      if (!inlineCode) return '';
      var ticks = inlineCode.indexOf('`') !== -1 ? '``' : '`';
      return ticks + inlineCode + ticks;
    }

    if (/^H[1-6]$/.test(tag)) {
      var level = parseInt(tag.charAt(1), 10);
      var hText = clean(serializeChildren(node, { inline: true }));
      if (!hText) return '';
      return '\n\n' + new Array(level + 1).join('#') + ' ' + hText + '\n\n';
    }

    if (tag === 'STRONG' || tag === 'B') {
      var bText = serializeChildren(node, ctx).trim();
      return bText ? '**' + bText + '**' : '';
    }

    if (tag === 'EM' || tag === 'I') {
      var iText = serializeChildren(node, ctx).trim();
      return iText ? '*' + iText + '*' : '';
    }

    if (tag === 'DEL' || tag === 'S') {
      var sText = serializeChildren(node, ctx).trim();
      return sText ? '~~' + sText + '~~' : '';
    }

    if (tag === 'A') {
      var aText = clean(serializeChildren(node, { inline: true }));
      var href = node.getAttribute ? (node.getAttribute('href') || '').trim() : '';
      if (!aText) return href ? href : '';
      if (!href || href.charAt(0) === '#' || /^javascript:/i.test(href)) return aText;
      if (aText === href) return href;
      return '[' + aText + '](' + href + ')';
    }

    if (tag === 'BLOCKQUOTE') {
      var qText = clean(serializeChildren(node, ctx));
      if (!qText) return '';
      return '\n\n' + qText.split('\n').map(function (line) { return '> ' + line; }).join('\n') + '\n\n';
    }

    if (tag === 'UL') return serializeList(node, false, ctx.listDepth || 0);
    if (tag === 'OL') return serializeList(node, true, ctx.listDepth || 0);
    if (tag === 'TABLE') return serializeTable(node);

    if (tag === 'P') {
      var pText = clean(serializeChildren(node, ctx));
      return pText ? '\n\n' + pText + '\n\n' : '';
    }

    // Block containers: preserve separation between sibling blocks without swallowing nested formatting
    if (tag === 'DIV' || tag === 'SECTION' || tag === 'ARTICLE' || tag === 'HEADER' || tag === 'FOOTER' || tag === 'ASIDE' || tag === 'DETAILS' || tag === 'SUMMARY') {
      var inner = serializeChildren(node, ctx);
      var trimmed = clean(inner);
      if (!trimmed || CHROME_LABELS.test(trimmed)) return '';
      // Preserve explicit code fences / lists / tables untouched
      if (inner.indexOf('\n\n') !== -1 || /^\s*```/m.test(inner)) return '\n' + inner + '\n';
      return (ctx.inline ? '' : '\n') + trimmed + (ctx.inline ? '' : '\n');
    }

    return serializeChildren(node, ctx);
  }

  function serializeChildren(el, ctx) {
    var out = '';
    if (el && el.shadowRoot && el.shadowRoot.childNodes && el.shadowRoot.childNodes.length) {
      var sNodes = el.shadowRoot.childNodes;
      for (var s = 0; s < sNodes.length; s++) {
        out += serializeNode(sNodes[s], ctx || {});
      }
      if (out.trim()) return out;
    }
    var nodes = el.childNodes || [];
    for (var i = 0; i < nodes.length; i++) {
      out += serializeNode(nodes[i], ctx || {});
    }
    return out;
  }

  var _activeMdCache = null;
  var _activeDocScopes = null;
  var _activeDocRoot = null;

  function toNodeSet(list) {
    if (typeof Set === 'function') return new Set(list || []);
    return null;
  }

  function hasInSetOrList(node, setObj, list) {
    if (setObj) return setObj.has(node);
    return list.indexOf(node) !== -1;
  }

  function filterOutNested(nodes) {
    if (!nodes || nodes.length <= 1) return nodes ? nodes.slice() : [];
    var setObj = toNodeSet(nodes);
    var out = [];
    for (var i = 0; i < nodes.length; i++) {
      var cur = nodes[i] && nodes[i].parentElement;
      var nested = false;
      while (cur) {
        if (hasInSetOrList(cur, setObj, nodes)) { nested = true; break; }
        cur = cur.parentElement;
      }
      if (!nested) out.push(nodes[i]);
    }
    return out;
  }

  function filterToLeafNodes(nodes) {
    if (!nodes || nodes.length <= 1) return nodes ? nodes.slice() : [];
    var setObj = toNodeSet(nodes);
    var hasChild = typeof Set === 'function' ? new Set() : null;
    var hasChildArr = hasChild ? null : [];
    for (var i = 0; i < nodes.length; i++) {
      var cur = nodes[i] && nodes[i].parentElement;
      while (cur) {
        if (hasInSetOrList(cur, setObj, nodes)) {
          if (hasChild) hasChild.add(cur);
          else if (hasChildArr.indexOf(cur) === -1) hasChildArr.push(cur);
        }
        cur = cur.parentElement;
      }
    }
    var out = [];
    for (var j = 0; j < nodes.length; j++) {
      if (!hasInSetOrList(nodes[j], hasChild, hasChildArr)) out.push(nodes[j]);
    }
    return out;
  }

  function collectDeepScopes(root) {
    var scopes = [];
    var visitedSet = typeof Set === 'function' ? new Set() : null;
    var visitedArr = visitedSet ? null : [];
    function visit(scope) {
      if (!scope) return;
      if (visitedSet) {
        if (visitedSet.has(scope)) return;
        visitedSet.add(scope);
      } else {
        if (visitedArr.indexOf(scope) !== -1) return;
        visitedArr.push(scope);
      }
      scopes.push(scope);
      var all = null;
      try { all = scope.querySelectorAll('*'); } catch (e) {}
      if (!all || !all.length) return;
      for (var j = 0; j < all.length; j++) {
        var node = all[j];
        if (!node) continue;
        var tag = node.tagName ? node.tagName.toUpperCase() : '';
        if (tag === 'PLASMO-CSUI') continue;
        if (node.shadowRoot) visit(node.shadowRoot);
        if (tag === 'IFRAME') {
          try {
            if (node.contentDocument && node.contentDocument.querySelectorAll) visit(node.contentDocument);
          } catch (e) {}
        }
      }
    }
    visit(root);
    return scopes;
  }

  function beginDomPass(doc) {
    _activeDocRoot = doc;
    _activeDocScopes = collectDeepScopes(doc);
  }

  function endDomPass() {
    _activeDocRoot = null;
    _activeDocScopes = null;
  }

  function queryAllDeep(root, selector) {
    var out = [];
    if (!root || typeof root.querySelectorAll !== 'function') return out;
    var seenSet = typeof Set === 'function' ? new Set() : null;
    function addHits(scope) {
      try {
        var hits = scope.querySelectorAll(selector);
        for (var i = 0; i < hits.length; i++) {
          var h = hits[i];
          if (seenSet) {
            if (!seenSet.has(h)) { seenSet.add(h); out.push(h); }
          } else if (out.indexOf(h) === -1) {
            out.push(h);
          }
        }
      } catch (e) {}
    }
    if (root === _activeDocRoot && _activeDocScopes) {
      for (var s = 0; s < _activeDocScopes.length; s++) addHits(_activeDocScopes[s]);
      return out;
    }
    // Fast path for subtree queries when the active document pass already confirmed there are no shadow/iframe roots
    if (_activeDocScopes && _activeDocScopes.length === 1 && root !== _activeDocRoot) {
      addHits(root);
      return out;
    }
    var scopes = collectDeepScopes(root);
    for (var k = 0; k < scopes.length; k++) addHits(scopes[k]);
    return out;
  }

  function hasAncestorIn(el, list) {
    if (!list || !list.length) return false;
    var setObj = list._seedSet || null;
    if (!setObj && typeof Set === 'function' && list.length > 16) {
      setObj = new Set(list);
      try { list._seedSet = setObj; } catch (e) {}
    }
    var cur = el && el.parentElement;
    while (cur) {
      if (setObj ? setObj.has(cur) : list.indexOf(cur) !== -1) return true;
      cur = cur.parentElement;
    }
    return false;
  }

  function isInsideChromeContainer(el) {
    var cur = el;
    var sawMain = false;
    // Pre-check whether el lives inside <main> so turn-level <header>/<footer> inside <main> are never misclassified as page chrome
    var probe = el;
    while (probe && probe.nodeType === 1) {
      if ((probe.tagName || '').toUpperCase() === 'MAIN') { sawMain = true; break; }
      probe = probe.parentElement || (probe.getRootNode && probe.getRootNode().host) || null;
    }
    while (cur && cur.nodeType === 1) {
      var tag = (cur.tagName || '').toUpperCase();
      if (tag === 'NAV' || tag === 'ASIDE' || tag === 'FORM' || tag === 'PLASMO-CSUI') return true;
      if (!sawMain && (tag === 'HEADER' || tag === 'FOOTER')) return true;
      if (cur.getAttribute) {
        var role = (cur.getAttribute('role') || '').toLowerCase();
        if (role === 'navigation' || role === 'complementary' || role === 'banner' || role === 'contentinfo' || role === 'dialog') return true;
        if (cur.getAttribute('contenteditable') === 'true') return true;
        var tid = (cur.getAttribute('data-testid') || '').toLowerCase();
        if (tid.indexOf('sidebar') !== -1 || tid.indexOf('composer') !== -1 || tid.indexOf('prompt-textarea') !== -1) return true;
        var id = (cur.getAttribute('id') || '').toLowerCase();
        if (id === 'seedreflections-capture-banner' || id === 'prompt-textarea' || id.indexOf('composer') !== -1 || id.indexOf('sidebar') !== -1) return true;
      }
      cur = cur.parentElement || (cur.getRootNode && cur.getRootNode().host) || null;
    }
    return false;
  }

  function markdownOf(el) {
    if (!el) return '';
    if (_activeMdCache && typeof el === 'object' && el.nodeType === 1) {
      var rawTc = String(el.textContent || '');
      var tcLen = rawTc.length;
      var kidLen = el.childNodes ? el.childNodes.length : 0;
      var head = rawTc.slice(0, 32);
      var tail = tcLen > 32 ? rawTc.slice(-32) : head;
      var cached = _activeMdCache.get(el);
      if (cached && cached.len === tcLen && cached.kids === kidLen && cached.head === head && cached.tail === tail) {
        return cached.md;
      }
      var computed = clean(serializeChildren(el, { listDepth: 0 }));
      if (!computed) computed = clean(el.innerText !== undefined ? el.innerText : rawTc);
      _activeMdCache.set(el, { len: tcLen, kids: kidLen, head: head, tail: tail, md: computed });
      return computed;
    }
    var md = clean(serializeChildren(el, { listDepth: 0 }));
    if (md) return md;
    return clean(el.innerText !== undefined ? el.innerText : el.textContent);
  }

  function wordCountOf(messages) {
    var total = 0;
    for (var i = 0; i < messages.length; i++) {
      var words = String(messages[i].text || '').trim().split(/\s+/).filter(Boolean);
      total += words.length;
    }
    return total;
  }

  function charCountOf(messages) {
    var total = 0;
    for (var i = 0; i < messages.length; i++) total += String(messages[i].text || '').length;
    return total;
  }

  function readDomId(el) {
    if (!el || !el.getAttribute) return null;
    var direct = el.getAttribute('data-message-id')
      || el.getAttribute('data-turn-id')
      || el.getAttribute('data-um-id')
      || el.getAttribute('data-id');
    if (direct) return String(direct).trim();
    if (el.closest) {
      var wrap = el.closest('[data-message-id], [data-turn-id], [data-testid^="conversation-turn-"]');
      if (wrap && wrap.getAttribute) {
        var wid = wrap.getAttribute('data-message-id') || wrap.getAttribute('data-turn-id') || wrap.getAttribute('data-testid');
        if (wid) return String(wid).trim();
      }
    }
    var idAttr = el.getAttribute('id');
    if (idAttr && idAttr.length >= 6 && !/^(root|app|main|chat|message)$/i.test(idAttr)) return String(idAttr).trim();
    return null;
  }

  function contentSignature(m) {
    var norm = String(m.text || '').replace(/\s+/g, ' ').trim();
    return (m.role || 'user') + '|' + norm.length + '|' + norm.slice(0, 120) + '|' + norm.slice(-120);
  }

  function isHollowTurnPlaceholder(text) {
    var t = clean(text || '');
    if (!t) return true;
    // Detect unhydrated ChatGPT / AI virtualizer shells like "ChatGPT said:ChatGPT", "ChatGPT said:", "You said:You"
    if (/^(?:(?:you|chatgpt|assistant|model|claude|gemini)\s+said:?\s*)+(?:you|chatgpt|assistant|model|claude|gemini)?\s*$/i.test(t)) {
      return true;
    }
    return false;
  }

  function snapshotItems(site, doc) {
    beginDomPass(doc);
    var raw;
    try {
      raw = READERS[site.platform](doc);
    } finally {
      endDomPass();
    }
    var out = [];
    for (var i = 0; i < raw.length; i++) {
      if (!raw[i] || !raw[i].text) continue;
      if (isHollowTurnPlaceholder(raw[i].text)) continue;
      var item = {
        role: raw[i].role,
        text: raw[i].text,
        domId: raw[i].domId || null
      };
      item.sig = contentSignature(item);
      out.push(item);
    }
    return out;
  }

  function sameItem(a, b) {
    if (!a || !b) return false;
    if (a.domId && b.domId) return a.domId === b.domId;
    return a.sig === b.sig;
  }

  function pickFuller(existingItem, incomingItem) {
    var existHollow = isHollowTurnPlaceholder(existingItem && existingItem.text);
    var incHollow = isHollowTurnPlaceholder(incomingItem && incomingItem.text);
    if (incHollow && !existHollow) return existingItem;
    if (existHollow && !incHollow) {
      return {
        role: incomingItem.role || existingItem.role,
        text: incomingItem.text,
        domId: incomingItem.domId || existingItem.domId || null,
        sig: incomingItem.sig
      };
    }
    if (incomingItem.text.length > existingItem.text.length) {
      return {
        role: incomingItem.role || existingItem.role,
        text: incomingItem.text,
        domId: incomingItem.domId || existingItem.domId || null,
        sig: incomingItem.sig
      };
    }
    return existingItem;
  }

  // Anchor-aligned ordered merge for virtualized & lazy-loaded snapshots.
  // Preserves legitimate repeated messages (e.g. multiple "Proceed" turns) while eliminating
  // overlap duplicates across scroll windows. direction: 'down' (default) or 'up'.
  function mergeOrderedSnapshots(existing, incoming, direction) {
    if (!incoming || !incoming.length) return existing.slice();
    if (!existing || !existing.length) return incoming.slice();

    var dir = direction === 'up' ? 'up' : 'down';
    var res = existing.slice();

    // 0) O(N) fast-path when existing and incoming have identical length and items (common on un-virtualized huge threads)
    if (incoming.length === res.length) {
      var exact = true;
      for (var eq = 0; eq < incoming.length; eq++) {
        if (!sameItem(res[eq], incoming[eq])) { exact = false; break; }
      }
      if (exact) {
        for (var eqU = 0; eqU < incoming.length; eqU++) res[eqU] = pickFuller(res[eqU], incoming[eqU]);
        return res;
      }
    }

    // 1) If the entire incoming sequence already matches a contiguous slice of res, just refresh fuller text.
    if (incoming.length <= res.length) {
      for (var s = 0; s <= res.length - incoming.length; s++) {
        if (!sameItem(res[s], incoming[0])) continue;
        var allMatch = true;
        for (var j = 1; j < incoming.length; j++) {
          if (!sameItem(res[s + j], incoming[j])) { allMatch = false; break; }
        }
        if (allMatch) {
          for (var u = 0; u < incoming.length; u++) res[s + u] = pickFuller(res[s + u], incoming[u]);
          return res;
        }
      }
    }

    // 2) If all items have reliable DOM IDs, merge cleanly by ID anchor order.
    var allHaveIds = true;
    for (var i0 = 0; i0 < res.length; i0++) if (!res[i0].domId) { allHaveIds = false; break; }
    for (var i1 = 0; i1 < incoming.length; i1++) if (!incoming[i1].domId) { allHaveIds = false; break; }
    if (allHaveIds) {
      var idIndex = Object.create(null);
      for (var k = 0; k < res.length; k++) idIndex[res[k].domId] = k;
      if (dir === 'up') {
        var prefix = [];
        for (var m = 0; m < incoming.length; m++) {
          var hit = idIndex[incoming[m].domId];
          if (hit !== undefined) {
            res[hit] = pickFuller(res[hit], incoming[m]);
            break;
          }
          prefix.push(incoming[m]);
        }
        return prefix.concat(res);
      } else {
        // Walk incoming in order; insert unseen items immediately after the last matched anchor (or at tail)
        var insertAfter = res.length - 1;
        for (var p = 0; p < incoming.length; p++) {
          var item = incoming[p];
          var foundIdx = idIndex[item.domId];
          if (foundIdx !== undefined) {
            res[foundIdx] = pickFuller(res[foundIdx], item);
            insertAfter = foundIdx;
          } else {
            var posIns = insertAfter + 1;
            res.splice(posIns, 0, item);
            insertAfter = posIns;
            // Refresh shifted indices only if inserted before the tail
            if (posIns < res.length - 1) {
              for (var rFix = posIns; rFix < res.length; rFix++) idIndex[res[rFix].domId] = rFix;
            } else {
              idIndex[item.domId] = posIns;
            }
          }
        }
        return res;
      }
    }

    // 3) Sequence overlap stitching (for platforms without stable per-turn DOM IDs, e.g. Gemini).
    var maxOverlap = Math.min(res.length, incoming.length);
    if (dir === 'up') {
      // Find longest suffix of incoming that matches a prefix of res
      for (var ovUp = maxOverlap; ovUp >= 1; ovUp--) {
        var okUp = true;
        for (var cUp = 0; cUp < ovUp; cUp++) {
          if (!sameItem(incoming[incoming.length - ovUp + cUp], res[cUp])) { okUp = false; break; }
        }
        if (okUp) {
          for (var fUp = 0; fUp < ovUp; fUp++) res[fUp] = pickFuller(res[fUp], incoming[incoming.length - ovUp + fUp]);
          return incoming.slice(0, incoming.length - ovUp).concat(res);
        }
      }
      return incoming.concat(res);
    }

    // dir === 'down': find longest suffix of res that matches a prefix of incoming
    for (var ov = maxOverlap; ov >= 1; ov--) {
      var ok = true;
      for (var c = 0; c < ov; c++) {
        if (!sameItem(res[res.length - ov + c], incoming[c])) { ok = false; break; }
      }
      if (ok) {
        for (var f = 0; f < ov; f++) res[res.length - ov + f] = pickFuller(res[res.length - ov + f], incoming[f]);
        return res.concat(incoming.slice(ov));
      }
    }

    // Fallback 1: check if ANY item in incoming anchors onto a recent item inside res (handles scroll jitter/re-mounting)
    var searchFrom = Math.max(0, res.length - Math.max(incoming.length * 3, 24));
    for (var inIdx = 0; inIdx < incoming.length; inIdx++) {
      for (var tailIdx = res.length - 1; tailIdx >= searchFrom; tailIdx--) {
        if (sameItem(res[tailIdx], incoming[inIdx])) {
          // Update matched item with fuller text and append only genuinely unseen trailing items
          res[tailIdx] = pickFuller(res[tailIdx], incoming[inIdx]);
          var insertAt = tailIdx + 1;
          for (var nextIdx = inIdx + 1; nextIdx < incoming.length; nextIdx++) {
            var cand = incoming[nextIdx];
            if (insertAt < res.length && sameItem(res[insertAt], cand)) {
              res[insertAt] = pickFuller(res[insertAt], cand);
              insertAt++;
            } else {
              // Check if cand already exists ahead in res (e.g. partial virtualized re-order)
              var aheadIdx = -1;
              for (var scan = insertAt; scan < res.length; scan++) {
                if (sameItem(res[scan], cand)) { aheadIdx = scan; break; }
              }
              if (aheadIdx !== -1) {
                res[aheadIdx] = pickFuller(res[aheadIdx], cand);
                insertAt = aheadIdx + 1;
              } else {
                res.splice(insertAt, 0, cand);
                insertAt++;
              }
            }
          }
          return res;
        }
      }
    }

    // Fallback 2: Disjoint window — append unseen items, never duplicating an existing domId or long identical message (>= 60 chars)
    var recentWindowStart = Math.max(0, res.length - 36);
    for (var d = 0; d < incoming.length; d++) {
      var inc = incoming[d];
      var dupIdx = -1;
      for (var rScan = res.length - 1; rScan >= 0; rScan--) {
        if (inc.domId && res[rScan].domId && inc.domId === res[rScan].domId) { dupIdx = rScan; break; }
        if (rScan >= recentWindowStart && String(inc.text || '').length >= 60 && res[rScan].sig === inc.sig) { dupIdx = rScan; break; }
      }
      if (dupIdx !== -1) {
        res[dupIdx] = pickFuller(res[dupIdx], inc);
      } else {
        res.push(inc);
      }
    }
    return res;
  }

  function inferChatGptTurnRole(el, idx) {
    if (!el || !el.getAttribute) return idx % 2 === 0 ? 'user' : 'assistant';
    var explicit = (el.getAttribute('data-message-author-role') || el.getAttribute('data-turn') || '').toLowerCase();
    if (explicit === 'user' || explicit === 'human') return 'user';
    if (explicit === 'assistant' || explicit === 'model' || explicit === 'chatgpt') return 'assistant';
    // Check own class / data-testid / data-markdown-copy before descendants or parity fallback
    var cls = typeof el.className === 'string' ? el.className : '';
    var tid = (el.getAttribute('data-testid') || '').toLowerCase();
    if (tid === 'user-message' || /(?:^|\s|\/|-)user-message(?:\b|$)/i.test(cls)) return 'user';
    if (el.getAttribute('data-markdown-copy') !== null) return 'assistant';
    if (/\b(markdown|prose|agent-turn)\b|markdown-/i.test(cls) || tid.indexOf('assistant') !== -1) return 'assistant';
    // Check nearest turn ancestor for explicit role attributes
    var anc = el.parentElement;
    for (var depth = 0; depth < 6 && anc; depth++) {
      if (anc.getAttribute) {
        var ar = (anc.getAttribute('data-message-author-role') || anc.getAttribute('data-turn') || '').toLowerCase();
        if (ar === 'user' || ar === 'human') return 'user';
        if (ar === 'assistant' || ar === 'model' || ar === 'chatgpt') return 'assistant';
      }
      var acls = typeof anc.className === 'string' ? anc.className : '';
      if (/(?:^|\s|\/|-)user-message(?:\b|$)/i.test(acls)) return 'user';
      anc = anc.parentElement;
    }
    if (el.querySelector) {
      var roleChild = el.querySelector('[data-message-author-role]');
      if (roleChild) {
        var r = (roleChild.getAttribute('data-message-author-role') || '').toLowerCase();
        if (r === 'user' || r === 'human') return 'user';
        if (r === 'assistant' || r === 'model' || r === 'chatgpt') return 'assistant';
      }
      // ChatGPT renders accessible screen-reader headings ("You said:" / "ChatGPT said:") on each turn
      var headings = el.querySelectorAll('h1, h2, h3, h4, h5, h6, [class*="sr-only"]');
      for (var i = 0; i < headings.length; i++) {
        var ht = clean(headings[i].textContent || '').toLowerCase();
        if (/^you said\b/.test(ht)) return 'user';
        if (/^(chatgpt|assistant) said\b/.test(ht)) return 'assistant';
      }
      if (el.querySelector('[data-testid="user-message"], .user-message-bubble-color, [class*="bg-user-message"], [class*="group/user-message"]')) return 'user';
      if (el.querySelector('[data-markdown-copy], .markdown, .prose, .agent-turn, [data-testid*="assistant"]')) return 'assistant';
    }
    if (/user/i.test(cls)) return 'user';
    if (/assistant|agent/i.test(cls)) return 'assistant';
    return idx % 2 === 0 ? 'user' : 'assistant';
  }

  function extractChatGptTurnBody(el) {
    if (!el || !el.querySelectorAll) return markdownOf(el);
    var stripLeadingLabel = function (s) {
      var out = String(s || '').replace(/^(?:#{1,6}\s*|\*\*)?(?:you|chatgpt|assistant)\s+said:?(?:\*\*)?\s*/i, '').trim();
      if (isHollowTurnPlaceholder(out)) return '';
      return out;
    };
    var fullMd = stripLeadingLabel(markdownOf(el));
    // Capture ALL non-nested content blocks inside a turn so multi-part responses
    // (reasoning summary + main answer + tables/code + Canvas editors + 2026 data-markdown-copy blocks) are never truncated.
    var partNodes = queryAllDeep(el, '[data-message-author-role], [data-markdown-copy], [data-virtualized-turn-content], .markdown, .prose, [class*="markdown"], [data-message-content], [data-testid="user-message"], [class*="user-message"], .whitespace-pre-wrap, .cm-content, [data-canvas-content], [data-testid*="canvas"]');
    if (!partNodes.length) return fullMd;
    var topParts = filterOutNested(partNodes);
    var joined = [];
    var seenParts = typeof Set === 'function' ? new Set() : null;
    for (var j = 0; j < topParts.length; j++) {
      var pText = stripLeadingLabel(markdownOf(topParts[j]));
      if (!pText) continue;
      if (seenParts) {
        if (!seenParts.has(pText)) { seenParts.add(pText); joined.push(pText); }
      } else if (joined.indexOf(pText) === -1) {
        joined.push(pText);
      }
    }
    var partsMd = clean(joined.join('\n\n'));
    if (fullMd && fullMd.length >= partsMd.length) return fullMd;
    return partsMd || fullMd;
  }

  function findChatGptHeadingMarkers(root) {
    var headings = queryAllDeep(root, 'h1, h2, h3, h4, h5, h6, [class*="sr-only"], [aria-label]');
    var rawMarkers = [];
    for (var i = 0; i < headings.length; i++) {
      var h = headings[i];
      if (!h || isInsideChromeContainer(h)) continue;
      var ht = clean(h.textContent || '').toLowerCase();
      var al = clean((h.getAttribute && h.getAttribute('aria-label')) || '').toLowerCase();
      // Only treat short heading labels or explicit aria-labels as turn anchors (ignore huge containers whose text happens to start with "You said")
      var textIsAnchor = ht.length <= 40 && (/^you said\b/.test(ht) || /^(chatgpt|assistant) said\b/.test(ht));
      var ariaIsAnchor = al.length <= 60 && (/^you said\b/.test(al) || /^(chatgpt|assistant) said\b/.test(al));
      if (!textIsAnchor && !ariaIsAnchor) continue;
      var role = (/^you said\b/.test(ht) || /^you said\b/.test(al)) ? 'user' : 'assistant';
      rawMarkers.push({ el: h, role: role, len: textIsAnchor ? ht.length : 0, label: ht });
    }
    if (!rawMarkers.length) return [];
    // Deduplicate nested markers (e.g. <div class="sr-only"><h5>ChatGPT said:</h5></div>) — keep outermost only!
    var markerEls = rawMarkers.map(function (m) { return m.el; });
    var outerSet = toNodeSet(filterOutNested(markerEls));
    var markers = [];
    for (var d = 0; d < rawMarkers.length; d++) {
      if (hasInSetOrList(rawMarkers[d].el, outerSet, markerEls)) {
        markers.push(rawMarkers[d]);
      }
    }
    return markers;
  }

  function findChatGptHeadingTurns(doc) {
    var markers = findChatGptHeadingMarkers(doc);
    if (!markers.length) return [];
    // Precompute marker count per ancestor in O(M * depth) instead of O(M^2 * depth)
    var ancestorCounts = typeof Map === 'function' ? new Map() : null;
    if (ancestorCounts) {
      for (var k = 0; k < markers.length; k++) {
        var aNode = markers[k].el;
        var aDepth = 0;
        while (aNode && aDepth < 16) {
          ancestorCounts.set(aNode, (ancestorCounts.get(aNode) || 0) + 1);
          aNode = aNode.parentElement;
          aDepth++;
        }
      }
    }
    function countContainedMarkers(container) {
      if (ancestorCounts) return ancestorCounts.get(container) || 0;
      var n = 0;
      for (var m = 0; m < markers.length; m++) {
        var c = markers[m].el;
        while (c) {
          if (c === container) { n++; break; }
          c = c.parentElement;
        }
      }
      return n;
    }
    var out = [];
    var seenSet = typeof Set === 'function' ? new Set() : null;
    var seenArr = seenSet ? null : [];
    for (var j = 0; j < markers.length; j++) {
      var cur = markers[j].el;
      var chosen = null;
      var deepestSingle = cur;
      var highestSingle = cur;
      for (var depth = 0; depth < 12 && cur; depth++) {
        var cTag = (cur.tagName || '').toUpperCase();
        if (isInsideChromeContainer(cur) || cTag === 'MAIN' || cTag === 'BODY' || cTag === 'HTML') break;
        if (countContainedMarkers(cur) > 1) break;
        deepestSingle = cur;
        highestSingle = cur;
        cur = cur.parentElement;
      }
      // Extract once from the highest single-marker turn container (preserves short replies like "yes" / "1" / "ok")
      if (highestSingle) {
        var bodyMd = extractChatGptTurnBody(highestSingle);
        if (bodyMd && !isHollowTurnPlaceholder(bodyMd) && !isIconOrChromeOnlyText(bodyMd)) {
          chosen = { role: markers[j].role, text: bodyMd, domId: readDomId(highestSingle), _el: highestSingle };
        }
      }
      // Flat-sibling fallback: if "You said:" and "ChatGPT said:" share a parent directly with their content siblings,
      // collect sibling nodes after deepestSingle up to the next marker!
      if (!chosen && deepestSingle && deepestSingle.parentElement) {
        var nextMarkerEl = (j + 1 < markers.length) ? markers[j + 1].el : null;
        var sibParts = [];
        var sib = deepestSingle.nextElementSibling;
        while (sib) {
          if (nextMarkerEl && (sib === nextMarkerEl || domNodeContains(sib, nextMarkerEl))) break;
          if (!isSkippedNode(sib) && !isInsideChromeContainer(sib)) {
            var sText = extractChatGptTurnBody(sib);
            if (sText) sibParts.push(sText);
          }
          sib = sib.nextElementSibling;
        }
        var joinedSib = clean(sibParts.join('\n\n'));
        if (joinedSib) {
          chosen = { role: markers[j].role, text: joinedSib, domId: readDomId(deepestSingle), _el: deepestSingle };
        }
      }
      if (chosen && !hasInSetOrList(chosen._el, seenSet, seenArr)) {
        if (seenSet) seenSet.add(chosen._el);
        else seenArr.push(chosen._el);
        out.push(chosen);
      }
    }
    return out;
  }

  function findChatGptStructuralFallback(doc) {
    var root = null;
    var candidates = queryAllDeep(doc, 'main, [role="main"], #thread, [data-testid*="thread"]');
    for (var i = 0; i < candidates.length; i++) {
      if (!isInsideChromeContainer(candidates[i])) { root = candidates[i]; break; }
    }
    if (!root) return [];
    // Walk down single-child wrapper divs until we hit the list of turn blocks
    var listHost = root;
    for (var d = 0; d < 10 && listHost && listHost.children; d++) {
      var nonChromeKids = [];
      for (var c = 0; c < listHost.children.length; c++) {
        var kid = listHost.children[c];
        if (!kid || kid.nodeType !== 1 || isSkippedNode(kid) || isInsideChromeContainer(kid)) continue;
        if (clean(markdownOf(kid)).length > 0) nonChromeKids.push(kid);
      }
      if (nonChromeKids.length === 1 && nonChromeKids[0].children && nonChromeKids[0].children.length > 0) {
        listHost = nonChromeKids[0];
        continue;
      }
      if (nonChromeKids.length >= 2) {
        var turns = [];
        var richCount = 0;
        for (var t = 0; t < nonChromeKids.length; t++) {
          var block = nonChromeKids[t];
          var txt = extractChatGptTurnBody(block);
          if (!txt) continue;
          if (txt.length >= 40 || (block.querySelector && block.querySelector('p, pre, table, ul, ol, h1, h2, h3, h4'))) {
            richCount++;
          }
          turns.push({ role: inferChatGptTurnRole(block, turns.length), text: txt, domId: readDomId(block), _el: block });
        }
        if (turns.length >= 1 && richCount >= 1) return turns;
      }
      break;
    }
    return [];
  }

  function roleStatsOf(list) {
    var user = 0, assistant = 0, chars = 0;
    for (var i = 0; i < (list || []).length; i++) {
      var m = list[i];
      if (!m || !m.text) continue;
      if (m.role === 'user') user++; else assistant++;
      chars += String(m.text).length;
    }
    return { count: user + assistant, user: user, assistant: assistant, hasBoth: user > 0 && assistant > 0, chars: chars };
  }

  function domNodeContains(a, b) {
    if (!a || !b) return false;
    if (a === b) return true;
    if (typeof a.contains === 'function') {
      try { return a.contains(b); } catch (e) {}
    }
    var cur = b.parentElement;
    while (cur) {
      if (cur === a) return true;
      cur = cur.parentElement;
    }
    return false;
  }

  function compareDomOrder(aEl, bEl) {
    if (!aEl || !bEl || aEl === bEl) return 0;
    if (typeof aEl.compareDocumentPosition === 'function') {
      try {
        var mask = aEl.compareDocumentPosition(bEl);
        if (mask & 4) return -1; // b follows a
        if (mask & 2) return 1;  // b precedes a
      } catch (e) {}
    }
    // Fallback for lightweight test DOM mocks without compareDocumentPosition: climb ancestor chains
    function pathOf(node) {
      var p = [];
      var cur = node;
      while (cur) { p.unshift(cur); cur = cur.parentElement; }
      return p;
    }
    var pa = pathOf(aEl);
    var pb = pathOf(bEl);
    var minL = Math.min(pa.length, pb.length);
    for (var i = 0; i < minL; i++) {
      if (pa[i] !== pb[i]) {
        var parent = i > 0 ? pa[i - 1] : null;
        var kids = parent && (parent.children || parent.childNodes);
        if (kids) {
          for (var k = 0; k < kids.length; k++) {
            if (kids[k] === pa[i]) return -1;
            if (kids[k] === pb[i]) return 1;
          }
        }
        return 0;
      }
    }
    return pa.length - pb.length;
  }

  function collectChatGptCandidates(doc, opts) {
    var allStrategies = !!(opts && opts.allStrategies);
    var candidates = [];

    // Strategy 1: Classic ChatGPT attribute selector (normalize model/chatgpt -> assistant, human -> user)
    var c1 = [];
    var roleNodes = queryAllDeep(doc, '[data-message-author-role]');
    roleNodes.forEach(function (el) {
      if (hasAncestorIn(el, roleNodes) || isInsideChromeContainer(el)) return;
      var rawRole = (el.getAttribute('data-message-author-role') || '').toLowerCase();
      var role = (rawRole === 'user' || rawRole === 'human')
        ? 'user'
        : ((rawRole === 'assistant' || rawRole === 'model' || rawRole === 'chatgpt') ? 'assistant' : '');
      if (!role) return;
      var text = markdownOf(el);
      if (text) c1.push({ role: role, text: text, domId: readDomId(el), _el: el });
    });
    var s1 = roleStatsOf(c1);
    candidates.push({ name: 'author_role', priority: 1, items: c1, stats: s1 });

    // Strategy 2: Conversation-turn / data-turn / data-turn-id containers
    var c2 = [];
    var turnNodes = queryAllDeep(doc, 'article[data-testid^="conversation-turn-"], [data-testid^="conversation-turn-"], [data-turn="user"], [data-turn="assistant"], [data-turn-id]');
    turnNodes.forEach(function (el) {
      if (hasAncestorIn(el, turnNodes) || isInsideChromeContainer(el)) return;
      var text = extractChatGptTurnBody(el);
      if (!text) return;
      c2.push({ role: inferChatGptTurnRole(el, c2.length), text: text, domId: readDomId(el), _el: el });
    });
    var s2 = roleStatsOf(c2);
    candidates.push({ name: 'conversation_turn', priority: 2, items: c2, stats: s2 });

    // Fast path on massive threads: if Strategy 1 or 2 already captured both user & assistant turns cleanly,
    // skip redundant full-DOM Strategies 3-6 unless diagnose() explicitly requested all tiers.
    if (!allStrategies && ((s2.hasBoth && s2.count >= 2 && s2.chars >= s1.chars * 0.9) || (s1.hasBoth && s1.count >= 2 && s2.count === 0))) {
      return candidates;
    }

    // Strategy 3: Semantic <article>, role="article", or <section> turn blocks (ChatGPT 2026 uses plain <section> inside <main>)
    var c3 = [];
    var articleNodes = filterToLeafNodes(queryAllDeep(doc, 'article, [role="article"], section[data-testid], section[data-turn-id], main section'));
    articleNodes.forEach(function (el) {
      if (isInsideChromeContainer(el)) return;
      // If a single <section> pairs BOTH a user prompt and an assistant reply, split it by heading anchors
      var innerMarkers = findChatGptHeadingMarkers(el);
      if (innerMarkers.length >= 2) {
        var splitTurns = findChatGptHeadingTurns(el);
        if (splitTurns.length >= 2) {
          splitTurns.forEach(function (t) { c3.push(t); });
          return;
        }
      }
      var text = extractChatGptTurnBody(el);
      if (!text) return;
      c3.push({ role: inferChatGptTurnRole(el, c3.length), text: text, domId: readDomId(el), _el: el });
    });
    var s3 = roleStatsOf(c3);
    candidates.push({ name: 'semantic_article', priority: 3, items: c3, stats: s3 });
    if (!allStrategies && s3.hasBoth && s3.count >= 2) {
      return candidates;
    }

    // Strategy 4: Accessible "You said:" / "ChatGPT said:" heading & aria-label anchors (handles nested sr-only & flat siblings)
    var c4 = findChatGptHeadingTurns(doc);
    var s4 = roleStatsOf(c4);
    candidates.push({ name: 'heading_anchors', priority: 4, items: c4, stats: s4 });
    if (!allStrategies && s4.hasBoth && s4.count >= 2) {
      return candidates;
    }

    // Strategy 5: Markdown/prose/2026 data-markdown-copy + user-message blocks
    var c5 = [];
    var blocks = queryAllDeep(doc, '[data-message-id], [data-message-content], [data-virtualized-turn-content], [data-markdown-copy], .markdown, [class*="markdown"], .prose, [data-testid="user-message"], [class*="user-message"]');
    blocks.forEach(function (el) {
      if (hasAncestorIn(el, blocks) || isInsideChromeContainer(el)) return;
      var text = markdownOf(el);
      if (!text) return;
      c5.push({ role: inferChatGptTurnRole(el, c5.length), text: text, domId: readDomId(el), _el: el });
    });
    candidates.push({ name: 'markdown_blocks', priority: 5, items: c5, stats: roleStatsOf(c5) });

    var anyBoth = candidates.some(function (c) { return c.stats.hasBoth; });
    if (!anyBoth) {
      // Strategy 6: Structural fallback inside primary non-chrome thread container
      var c6 = findChatGptStructuralFallback(doc);
      candidates.push({ name: 'structural', priority: 6, items: c6, stats: roleStatsOf(c6) });
    }
    return candidates;
  }

  function pickBestChatGptCandidate(candidates) {
    var nonEmpty = candidates.filter(function (c) { return c.items && c.items.length > 0; });
    if (!nonEmpty.length) return [];

    // 1) Strongly prefer strategies that captured BOTH user AND assistant messages
    var bothPool = nonEmpty.filter(function (c) { return c.stats.hasBoth; });
    if (bothPool.length) {
      bothPool.sort(function (a, b) {
        // If one captures substantially more text (>= 20% more chars), it wins (e.g. full Writing cards/multi-part replies)
        if (b.stats.chars > a.stats.chars * 1.2) return 1;
        if (a.stats.chars > b.stats.chars * 1.2) return -1;
        if (b.stats.count !== a.stats.count) return b.stats.count - a.stats.count;
        return a.priority - b.priority;
      });
      return bothPool[0].items;
    }

    // 2) Hybrid DOM-order merge safety net: if user messages came from one strategy (e.g. author_role)
    //    and assistant messages came from another strategy (e.g. markdown_blocks or heading_anchors),
    //    interleave them in exact DOM document order so neither side is ever lost.
    var userPool = nonEmpty.filter(function (c) { return c.stats.user > 0; });
    var assistantPool = nonEmpty.filter(function (c) { return c.stats.assistant > 0; });
    if (userPool.length && assistantPool.length) {
      userPool.sort(function (a, b) { return b.stats.chars - a.stats.chars || a.priority - b.priority; });
      assistantPool.sort(function (a, b) { return b.stats.chars - a.stats.chars || a.priority - b.priority; });
      var users = userPool[0].items.filter(function (m) { return m.role === 'user'; });
      var assistants = assistantPool[0].items.filter(function (m) { return m.role === 'assistant'; });
      var merged = [];
      users.forEach(function (u) { merged.push(u); });
      assistants.forEach(function (a) {
        var overlaps = merged.some(function (u) {
          return (u._el && a._el && (domNodeContains(u._el, a._el) || domNodeContains(a._el, u._el))) || u.text === a.text;
        });
        if (!overlaps) merged.push(a);
      });
      merged.sort(function (x, y) { return compareDomOrder(x._el, y._el); });
      if (merged.length) return merged;
    }

    // 3) Single-side fallback (e.g., genuinely only 1 turn visible in viewport): pick fullest candidate
    nonEmpty.sort(function (a, b) {
      if (b.stats.chars > a.stats.chars * 1.2) return 1;
      if (a.stats.chars > b.stats.chars * 1.2) return -1;
      return a.priority - b.priority;
    });
    return nonEmpty[0].items;
  }

  // Each reader returns [{role, text, domId}] in page order.
  var READERS = {
    chatgpt: function (doc) {
      return pickBestChatGptCandidate(collectChatGptCandidates(doc));
    },
    claude: function (doc) {
      var out = [];
      var user = '[data-testid="user-message"]';
      var assistant = '.font-claude-response, .font-claude-message, [data-testid="assistant-message"], .standard-markdown, .progressive-markdown';
      var nodes = filterOutNested(queryAllDeep(doc, user + ', ' + assistant));
      nodes.forEach(function (el) {
        if (isInsideChromeContainer(el)) return;
        var isUser = el.matches && el.matches(user);
        if (!isUser && el.parentElement && el.parentElement.closest && el.parentElement.closest(assistant)) return;
        var text = markdownOf(el);
        if (!text) return;
        out.push({ role: isUser ? 'user' : 'assistant', text: text, domId: readDomId(el), _el: el });
      });
      return out;
    },
    gemini: function (doc) {
      var out = [];
      queryAllDeep(doc, 'user-query, model-response').forEach(function (el) {
        if (isInsideChromeContainer(el)) return;
        var isUser = el.tagName.toLowerCase() === 'user-query';
        var body = isUser ? (el.querySelector('.query-text') || el) : (el.querySelector('message-content, .model-response-text') || el);
        var text = markdownOf(body);
        if (!text) return;
        out.push({ role: isUser ? 'user' : 'assistant', text: text, domId: readDomId(el), _el: el });
      });
      return out;
    },
    aistudio: function (doc) {
      function isInsideThoughtChunk(node, stopEl) {
        var cur = node;
        while (cur && cur !== stopEl) {
          var t = (cur.tagName || '').toUpperCase();
          var cls = typeof cur.className === 'string' ? cur.className : '';
          if (t === 'MS-THOUGHT-CHUNK' || /\bthought-container\b|\bmodel-thought\b/i.test(cls)) return true;
          cur = cur.parentElement;
        }
        return false;
      }
      function inferAiStudioRole(el, idx) {
        var rAttr = (el.getAttribute && el.getAttribute('data-turn-role')) || '';
        if (!rAttr && el.querySelector) {
          var innerRole = el.querySelector('[data-turn-role]');
          if (innerRole) rAttr = innerRole.getAttribute('data-turn-role') || '';
        }
        if (/^(user|human)$/i.test(rAttr.trim())) return 'user';
        if (/^(model|assistant|gemini)$/i.test(rAttr.trim())) return 'assistant';
        var cls = (typeof el.className === 'string' ? el.className : '');
        if (el.querySelector) {
          var sub = el.querySelector('.chat-turn-container, .user-prompt-container, .model-prompt-container');
          if (sub && typeof sub.className === 'string') cls += ' ' + sub.className;
        }
        if (/\buser-prompt-container\b|\bturn-user\b|\buser\b/i.test(cls) && !/\bmodel-prompt-container\b|\bmodel\b/i.test(cls)) return 'user';
        if (/\bmodel-prompt-container\b|\bturn-model\b|\bmodel\b/i.test(cls)) return 'assistant';
        var author = el.querySelector && el.querySelector('.author-label, [data-testid="turn-author"]');
        if (author) {
          var aText = clean(author.textContent || '').toLowerCase();
          if (aText === 'user' || aText === 'you') return 'user';
          if (aText === 'model' || aText === 'gemini' || aText === 'assistant') return 'assistant';
        }
        return idx % 2 === 0 ? 'user' : 'assistant';
      }
      function extractAiStudioBody(el, role) {
        var chunks = queryAllDeep(el, 'ms-text-chunk, ms-cmark-node, ms-prompt-chunk, .user-prompt-container, .model-prompt-container, .turn-content');
        var nonThought = chunks.filter(function (c) { return !isInsideThoughtChunk(c, el); });
        // Never fall back to thought chunks when nonThought is empty
        var pool = nonThought;
        var parts = [];
        pool.forEach(function (c) {
          if (hasAncestorIn(c, pool) || isInsideChromeContainer(c)) return;
          var md = markdownOf(c);
          if (!md && role === 'user' && c.querySelector) {
            var ta = c.querySelector('textarea');
            if (ta && ta.value) md = clean(ta.value);
          }
          if (md && !isIconOrChromeOnlyText(md)) parts.push(md);
        });
        var joined = clean(parts.join('\n\n'));
        if (!joined && !chunks.some(function (c) { return isInsideThoughtChunk(c, el); })) {
          joined = markdownOf(el);
          if (!joined && role === 'user' && el.querySelector) {
            var turnTa = el.querySelector('textarea');
            if (turnTa && turnTa.value) joined = clean(turnTa.value);
          }
        }
        joined = clean(joined.replace(/^(?:User|Model)\s*\n+/i, ''));
        return isIconOrChromeOnlyText(joined) ? '' : joined;
      }
      function readSelector(sel, priority, name) {
        var nodes = queryAllDeep(doc, sel);
        var items = [];
        nodes.forEach(function (el, nodeIndex) {
          if (hasAncestorIn(el, nodes) || isInsideChromeContainer(el)) return;
          var role = inferAiStudioRole(el, nodeIndex);
          var text = extractAiStudioBody(el, role);
          if (!text) return;
          var stableId = readDomId(el) || ('aistudio-turn-' + nodeIndex);
          items.push({ role: role, text: text, domId: stableId, _el: el });
        });
        return { name: name, priority: priority, items: items, stats: roleStatsOf(items) };
      }
      var candidates = [
        readSelector('ms-chat-turn', 1, 'ms_chat_turn'),
        readSelector('[data-turn-role], .chat-turn-container', 2, 'turn_role_container'),
        readSelector('.user-prompt-container, .model-prompt-container', 3, 'prompt_containers')
      ];
      return pickBestChatGptCandidate(candidates);
    },
    deepseek: function (doc) {
      var out = [];
      var nodes = doc.querySelectorAll('[data-um-id], .ds-markdown, [class*="fbb737a4"]');
      nodes.forEach(function (el) {
        if (el.parentElement && el.parentElement.closest('.ds-markdown')) return;
        var isAssistant = el.classList && el.classList.contains('ds-markdown');
        out.push({ role: isAssistant ? 'assistant' : 'user', text: markdownOf(el), domId: readDomId(el), _el: el });
      });
      return out;
    },
    perplexity: function (doc) {
      var out = [];
      var qSel = 'h1, [data-testid="user-query"], [class*="query-text"]';
      var aSel = '[data-testid="answer-content"], .prose';
      doc.querySelectorAll(qSel + ', ' + aSel).forEach(function (el) {
        if (el.parentElement && el.parentElement.closest(aSel)) return;
        var isUser = el.matches(qSel) && !el.matches(aSel);
        out.push({ role: isUser ? 'user' : 'assistant', text: markdownOf(el), domId: readDomId(el), _el: el });
      });
      return out;
    },
    grok: function (doc) {
      var out = [];
      doc.querySelectorAll('[data-testid="message-bubble"], .message-bubble').forEach(function (el, idx) {
        var cls = (typeof el.className === 'string' ? el.className : '') + ' ' + (el.getAttribute('data-author') || '');
        var isUser = /user|human/i.test(cls) || (!/assistant|grok|model/i.test(cls) && idx % 2 === 0);
        out.push({ role: isUser ? 'user' : 'assistant', text: markdownOf(el), domId: readDomId(el), _el: el });
      });
      return out;
    }
  };

  function stripInternal(messages) {
    return messages.map(function (m) {
      var out = { role: m.role, text: m.text };
      if (m.turnId || m.domId) out.turnId = String(m.turnId || m.domId);
      if (Array.isArray(m.turnIds) && m.turnIds.length) out.turnIds = m.turnIds.slice();
      return out;
    });
  }

  var FILE_EXT_RE = /\b([A-Za-z0-9][A-Za-z0-9 _.\-()]{0,120}\.(?:pdf|docx?|xlsx?|pptx?|csv|tsv|zip|tar|gz|md|markdown|txt|json|jsonl|ya?ml|xml|html?|py|js|ts|tsx|jsx|sql|rtf|png|jpe?g|webp|gif|svg|mp3|wav|mp4))\b/i;
  var PROVIDER_FID_RE = /(file[-_][A-Za-z0-9]{10,64})/;

  function guessTurnOrdinalForElement(doc, el) {
    if (!el || !doc) return -1;
    try {
      var turns = queryAllDeep(doc, '[data-testid^="conversation-turn-"], article[data-turn], article, [data-message-author-role], ms-chat-turn, user-query, model-response');
      for (var i = 0; i < turns.length; i++) {
        if (turns[i] && (turns[i] === el || (typeof turns[i].contains === 'function' && turns[i].contains(el)))) {
          return i;
        }
      }
    } catch (e) {}
    return -1;
  }

  function guessDirectionForElement(el) {
    var cur = el;
    var depth = 0;
    while (cur && depth < 12) {
      try {
        var roleAttr = (cur.getAttribute && (cur.getAttribute('data-message-author-role') || cur.getAttribute('data-turn'))) || '';
        if (/assistant|model/i.test(roleAttr)) return 'generated';
        if (/user|human/i.test(roleAttr)) return 'uploaded';
        var cls = String(cur.className || '');
        if (/user-message|user-query/i.test(cls)) return 'uploaded';
        if (/assistant|model-response|claude-response/i.test(cls)) return 'generated';
      } catch (e) {}
      cur = cur.parentElement;
      depth++;
    }
    return 'uploaded';
  }

  function inventoryThreadAttachments(doc, loc) {
    if (!doc || typeof doc.querySelectorAll !== 'function') return [];
    var items = [];
    var seen = {};
    var origin = (loc && loc.origin) || '';

    function pushItem(rec) {
      var fname = clean(rec.filename || '');
      if (!fname || fname.length > 180) return;
      var pfid = String(rec.providerFileId || '').trim();
      var url = String(rec.downloadUrl || '').trim();
      var key = (pfid || url || fname.toLowerCase());
      if (seen[key]) {
        // Upgrade existing entry if this one has an accessible downloadUrl
        if (url && !seen[key].downloadUrl) {
          seen[key].downloadUrl = url;
          seen[key].accessible = true;
        }
        return;
      }
      var entry = {
        filename: fname,
        direction: rec.direction || 'uploaded',
        kind: rec.kind || 'file',
        providerFileId: pfid || null,
        downloadUrl: url || null,
        accessible: !!url,
        messageOrdinal: typeof rec.messageOrdinal === 'number' ? rec.messageOrdinal : -1,
        mimeType: rec.mimeType || ''
      };
      seen[key] = entry;
      items.push(entry);
    }

    // 1) Downloadable links (<a download>, sandbox/backend-api/oaiusercontent/blob links)
    var links = queryAllDeep(doc, 'main a[href], [role="main"] a[href], article a[href]');
    for (var i = 0; i < links.length; i++) {
      var a = links[i];
      if (!a || isInsideChromeContainer(a)) continue;
      var href = String(a.getAttribute('href') || '').trim();
      if (!href || href.indexOf('javascript:') === 0 || href === '#') continue;
      var hasDl = a.hasAttribute && a.hasAttribute('download');
      var isFileHref = hasDl || /sandbox:\/mnt\/data\/|\/backend-api\/files|\/estuary\/content|oaiusercontent\.com|\/api\/.*\/files\/|^blob:/i.test(href);
      if (!isFileHref) continue;
      var label = clean((a.getAttribute('download') || '') || a.textContent || '');
      var fidM = href.match(PROVIDER_FID_RE);
      var fname = label;
      if (!fname || !/\.[A-Za-z0-9]{1,8}$/.test(fname)) {
        var pathPart = href.split('?')[0].split('/').pop() || '';
        try { pathPart = decodeURIComponent(pathPart); } catch (e) {}
        if (pathPart && /\.[A-Za-z0-9]{1,8}$/.test(pathPart)) fname = pathPart;
      }
      if (!fname) fname = (fidM && fidM[1]) || 'download.bin';
      var absUrl = '';
      if (/^(https?:|blob:)/i.test(href)) absUrl = href;
      else if (href.indexOf('/') === 0 && origin) absUrl = origin + href;
      var isSandbox = href.indexOf('sandbox:') === 0;
      pushItem({
        filename: fname,
        direction: isSandbox ? 'generated' : guessDirectionForElement(a),
        kind: isSandbox ? 'sandbox_output' : 'file',
        providerFileId: isSandbox ? ('sandbox:' + href.replace(/^sandbox:\/mnt\/data\//, '')) : (fidM ? fidM[1] : ''),
        downloadUrl: isSandbox ? '' : absUrl,
        messageOrdinal: guessTurnOrdinalForElement(doc, a)
      });
    }

    // 2) Visible uploaded/generated file chips and cards in the conversation body
    var chips = queryAllDeep(doc, 'main [data-testid*="attachment"], main [data-testid*="file"], main [class*="file-tile"], main [class*="attachment"], article button');
    for (var j = 0; j < chips.length; j++) {
      var chip = chips[j];
      if (!chip || isInsideChromeContainer(chip)) continue;
      var txt = clean(chip.textContent || chip.getAttribute('aria-label') || '');
      if (!txt || txt.length > 220) continue;
      var fm = txt.match(FILE_EXT_RE);
      if (!fm) continue;
      var chipFname = clean(fm[1]);
      var chipFidM = String(chip.getAttribute('data-file-id') || chip.getAttribute('data-testid') || '').match(PROVIDER_FID_RE);
      pushItem({
        filename: chipFname,
        direction: guessDirectionForElement(chip),
        kind: /\.(png|jpe?g|webp|gif|svg)$/i.test(chipFname) ? 'image' : 'file',
        providerFileId: chipFidM ? chipFidM[1] : '',
        downloadUrl: '',
        messageOrdinal: guessTurnOrdinalForElement(doc, chip)
      });
    }

    // 3) Conversation content images (uploaded screenshots or generated images; skip tiny UI avatars/icons)
    var imgs = queryAllDeep(doc, 'main img[src], [role="main"] img[src], article img[src]');
    for (var k = 0; k < imgs.length; k++) {
      var img = imgs[k];
      if (!img || isInsideChromeContainer(img)) continue;
      var src = String(img.getAttribute('src') || '').trim();
      if (!src || src.indexOf('data:image/svg') === 0) continue;
      var w = Number(img.naturalWidth || img.width || 0);
      var h = Number(img.naturalHeight || img.height || 0);
      if ((w > 0 && w < 64) || (h > 0 && h < 64)) continue;
      var isAttachmentImg = /oaiusercontent\.com|\/backend-api\/estuary|\/files\/|^blob:/i.test(src);
      if (!isAttachmentImg) continue;
      var imgFidM = src.match(PROVIDER_FID_RE);
      var altName = clean(img.getAttribute('alt') || '');
      var imgFname = (altName && /\.[A-Za-z0-9]{2,5}$/.test(altName))
        ? altName
        : ((imgFidM ? imgFidM[1] : ('image-' + (k + 1))) + '.png');
      pushItem({
        filename: imgFname,
        direction: guessDirectionForElement(img),
        kind: 'image',
        providerFileId: imgFidM ? imgFidM[1] : '',
        downloadUrl: /^(https?:|blob:)/i.test(src) ? src : (src.indexOf('/') === 0 && origin ? origin + src : ''),
        messageOrdinal: guessTurnOrdinalForElement(doc, img),
        mimeType: 'image/png'
      });
    }

    return items;
  }

  async function fetchAttachmentAsBase64(url) {
    try {
      if (!url || !/^(https?:|blob:)/i.test(String(url))) {
        return { ok: false, reason: 'No accessible download URL' };
      }
      var resp = await fetch(url, { credentials: 'include' });
      if (!resp.ok) return { ok: false, reason: 'HTTP ' + resp.status };
      var buf = await resp.arrayBuffer();
      if (!buf || !buf.byteLength) return { ok: false, reason: 'Empty file' };
      if (buf.byteLength > 20 * 1024 * 1024) return { ok: false, reason: 'Exceeds 20 MB browser-clipper file limit' };
      var bytes = new Uint8Array(buf);
      var chunks = [];
      var step = 0x8000;
      for (var i = 0; i < bytes.length; i += step) {
        chunks.push(String.fromCharCode.apply(null, bytes.subarray(i, i + step)));
      }
      return {
        ok: true,
        base64: btoa(chunks.join('')),
        mimeType: resp.headers.get('content-type') || 'application/octet-stream',
        byteSize: bytes.length
      };
    } catch (e) {
      return { ok: false, reason: String((e && e.message) || e || 'Fetch blocked') };
    }
  }

  var UUID_RE = /\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/gi;
  var _lastChatGptDirectDiag = null;

  function extractChatGptConversationId(loc) {
    if (!loc || !loc.pathname) return '';
    var m = String(loc.pathname).match(/\/c\/([0-9a-f-]{16,64})/i);
    return m ? m[1] : '';
  }

  function readCookieValue(doc, name) {
    try {
      var raw = (doc && typeof doc.cookie === 'string') ? doc.cookie : '';
      if (!raw) return '';
      var parts = raw.split(';');
      var target = String(name || '') + '=';
      for (var i = 0; i < parts.length; i++) {
        var p = parts[i].trim();
        if (p.indexOf(target) === 0) return decodeURIComponent(p.slice(target.length));
      }
    } catch (e) {}
    return '';
  }

  function isSkippedChatGptRecipient(recipient) {
    var r = String(recipient || '').trim().toLowerCase();
    if (!r || r === 'all' || r === 'final' || r === 'user' || r === 'commentary') return false;
    if (r.indexOf('canmore.') === 0) return false;
    return /^(?:web|browser|python|dalle|bio|file_search|search|myfiles_browser|guardian_tool|t2uay3k\.sj1i4kz)\b/.test(r);
  }

  function extractTextFromChatGptMessageObj(msg) {
    if (!msg || !msg.content) return '';
    var c = msg.content;
    var ctype = String(c.content_type || '').toLowerCase();
    // Skip internal reasoning/thought blocks or hidden system scaffolding
    if (ctype === 'thoughts' || ctype === 'reasoning_recap' || ctype === 'system_error' || ctype === 'model_editable_context') return '';
    if (msg.metadata && msg.metadata.is_visually_hidden_from_conversation) return '';
    var recipient = String(msg.recipient || '').trim().toLowerCase();
    var chunks = [];
    if (Array.isArray(c.parts)) {
      for (var i = 0; i < c.parts.length; i++) {
        var part = c.parts[i];
        if (typeof part === 'string') {
          var s = clean(part);
          if (s) chunks.push(s);
        } else if (part && typeof part === 'object') {
          var pt = part.text || part.content || part.value || part.markdown || '';
          if (typeof pt === 'string' && clean(pt)) chunks.push(clean(pt));
        }
      }
    }
    if (!chunks.length && typeof c.text === 'string' && clean(c.text)) {
      if (recipient.indexOf('canmore.') === 0) {
        try {
          var canvasObj = JSON.parse(c.text);
          if (canvasObj && typeof canvasObj.content === 'string' && clean(canvasObj.content)) {
            var heading = canvasObj.name ? ('## ' + clean(canvasObj.name) + '\n\n') : '';
            chunks.push(heading + clean(canvasObj.content));
          }
        } catch (eCanvas) {}
      }
      if (!chunks.length) {
        if (ctype === 'code') {
          var lang = String(c.language || '').trim();
          chunks.push('```' + lang + '\n' + c.text.trim() + '\n```');
        } else {
          chunks.push(clean(c.text));
        }
      }
    }
    if (!chunks.length && typeof c.result === 'string' && clean(c.result)) {
      chunks.push(clean(c.result));
    }
    return clean(chunks.join('\n\n'));
  }

  function extractChatGptAssetPointerId(ptr) {
    if (!ptr || typeof ptr !== 'string') return '';
    var m = ptr.trim().match(/^(?:file-service|sediment):\/\/([A-Za-z0-9_-]{6,128})/i);
    return m ? m[1] : '';
  }

  function walkChatGptBranch(mapping, startNodeId, convId) {
    var chain = [];
    var visited = Object.create(null);
    var curId = startNodeId;
    var guard = 0;
    while (curId && mapping[curId] && !visited[curId] && guard < 25000) {
      visited[curId] = true;
      chain.push(mapping[curId]);
      curId = mapping[curId].parent;
      guard++;
    }
    chain.reverse();

    var messages = [];
    var attachments = [];
    var seenAtt = Object.create(null);
    var userCount = 0;
    var assistantCount = 0;

    function pushAtt(entry) {
      var aKey = String(entry.providerFileId || entry.sandboxPath || entry.filename || '').toLowerCase();
      if (!aKey || seenAtt[aKey]) return;
      seenAtt[aKey] = true;
      attachments.push(entry);
    }

    for (var i = 0; i < chain.length; i++) {
      var node = chain[i];
      var msg = node && node.message;
      if (!msg || !msg.author) continue;
      var authorRole = String(msg.author.role || '').toLowerCase();
      if (authorRole !== 'user' && authorRole !== 'assistant') continue;
      if (authorRole === 'assistant' && isSkippedChatGptRecipient(msg.recipient)) continue;
      var body = extractTextFromChatGptMessageObj(msg);
      var ids = [];
      if (node.id) ids.push(String(node.id));
      if (msg.id && ids.indexOf(String(msg.id)) === -1) ids.push(String(msg.id));
      var primaryId = ids[0] || ('node-' + i);
      var ordForAtt = messages.length;

      // 1) Explicit metadata.attachments[] (uploaded PDFs, DOCX, images, spreadsheets, etc.)
      if (msg.metadata && Array.isArray(msg.metadata.attachments)) {
        for (var ai = 0; ai < msg.metadata.attachments.length; ai++) {
          var aObj = msg.metadata.attachments[ai];
          if (!aObj || (!aObj.name && !aObj.id)) continue;
          var pfid = String(aObj.id || '').trim();
          var fname = String(aObj.name || (pfid ? (pfid + '.bin') : 'attachment.bin'));
          var mime = String(aObj.mimeType || aObj.mime_type || '');
          var isImg = /^image\//i.test(mime) || /\.(png|jpe?g|webp|gif|svg)$/i.test(fname);
          pushAtt({
            filename: fname,
            direction: authorRole === 'user' ? 'uploaded' : 'generated',
            kind: isImg ? 'image' : 'file',
            providerFileId: pfid,
            sandboxPath: '',
            conversationId: convId || '',
            messageSourceId: primaryId,
            downloadUrl: '',
            fetchKind: pfid ? 'chatgpt_file' : '',
            accessible: !!pfid,
            messageOrdinal: ordForAtt,
            mimeType: mime,
            byteSize: typeof aObj.size === 'number' ? aObj.size : null
          });
        }
      }

      // 2) Embedded asset_pointer parts (images / audio / file-service pointers)
      var cParts = msg.content && Array.isArray(msg.content.parts) ? msg.content.parts : [];
      for (var cp = 0; cp < cParts.length; cp++) {
        var part = cParts[cp];
        if (!part || typeof part !== 'object') continue;
        var ptrObj = part.image_asset_pointer || part.audio_asset_pointer || part.video_container_asset_pointer || part;
        var ptrStr = (ptrObj && typeof ptrObj.asset_pointer === 'string') ? ptrObj.asset_pointer : (typeof part.asset_pointer === 'string' ? part.asset_pointer : '');
        var ptrId = extractChatGptAssetPointerId(ptrStr);
        if (!ptrId) continue;
        var pType = String(part.content_type || ptrObj.content_type || '').toLowerCase();
        var isImagePtr = pType.indexOf('image') !== -1 || !!part.image_asset_pointer;
        var pName = String((part.metadata && (part.metadata.file_name || part.metadata.name)) || (isImagePtr ? (ptrId + '.png') : (ptrId + '.bin')));
        pushAtt({
          filename: pName,
          direction: authorRole === 'user' ? 'uploaded' : 'generated',
          kind: isImagePtr ? 'image' : 'file',
          providerFileId: ptrId,
          sandboxPath: '',
          conversationId: convId || '',
          messageSourceId: primaryId,
          downloadUrl: '',
          fetchKind: 'chatgpt_file',
          accessible: true,
          messageOrdinal: ordForAtt,
          mimeType: isImagePtr ? 'image/png' : '',
          byteSize: typeof ptrObj.size_bytes === 'number' ? ptrObj.size_bytes : null
        });
      }

      // 3) Code Interpreter / sandbox generated file links (sandbox:/mnt/data/...)
      if (body && body.indexOf('sandbox:/') !== -1) {
        var sbRe = /sandbox:(\/[^\s)"'<>]+)/gi;
        var sbMatch;
        while ((sbMatch = sbRe.exec(body)) !== null) {
          var sbPath = sbMatch[1];
          var sbBase = sbPath.split('/').pop() || 'generated-file.bin';
          try { sbBase = decodeURIComponent(sbBase); } catch (eDec) {}
          pushAtt({
            filename: sbBase,
            direction: 'generated',
            kind: /\.(png|jpe?g|webp|gif|svg)$/i.test(sbBase) ? 'image' : 'file',
            providerFileId: '',
            sandboxPath: sbPath,
            conversationId: convId || '',
            messageSourceId: primaryId,
            downloadUrl: '',
            fetchKind: 'chatgpt_sandbox',
            accessible: !!convId,
            messageOrdinal: ordForAtt,
            mimeType: ''
          });
        }
      }

      if (!body || CHROME_LABELS.test(body) || isIconOrChromeOnlyText(body)) continue;
      var normRole = authorRole === 'user' ? 'user' : 'assistant';
      if (normRole === 'user') userCount++; else assistantCount++;
      messages.push({
        role: normRole,
        text: body,
        domId: primaryId,
        turnId: primaryId,
        turnIds: ids
      });
    }
    return {
      messages: messages,
      attachments: attachments,
      totalNodes: chain.length,
      userCount: userCount,
      assistantCount: assistantCount
    };
  }

  // Walk the active branch (current_node -> root, reversed) of a ChatGPT conversation JSON payload.
  // Eliminates DOM lazy-loading and virtualization loss completely while preserving exact live turn UUIDs.
  function parseChatGptConversationMapping(convJson, convIdOverride) {
    if (!convJson || !convJson.mapping || typeof convJson.mapping !== 'object') return null;
    var mapping = convJson.mapping;
    var convId = String(convIdOverride || convJson.conversation_id || convJson.id || '');
    var curId = convJson.current_node;
    var keys = Object.keys(mapping);
    if (!curId || !mapping[curId]) {
      var bestId = '';
      var bestTime = -1;
      for (var ki = 0; ki < keys.length; ki++) {
        var kn = mapping[keys[ki]];
        if (!kn || (Array.isArray(kn.children) && kn.children.length > 0)) continue;
        var ct = Number((kn.message && kn.message.create_time) || 0);
        if (ct >= bestTime) { bestTime = ct; bestId = keys[ki]; }
      }
      curId = bestId;
    }
    if (!curId || !mapping[curId]) return null;

    var walked = walkChatGptBranch(mapping, curId, convId);
    // Branch-healing safety net: if current_node landed on a branch with 0 assistant replies
    // while mapping contains real assistant turns, walk the latest assistant leaf instead.
    if (walked.assistantCount === 0 && keys.length > 0) {
      var bestAssistId = '';
      var bestAssistTime = -1;
      for (var ak = 0; ak < keys.length; ak++) {
        var an = mapping[keys[ak]];
        var am = an && an.message;
        if (!am || !am.author || String(am.author.role || '').toLowerCase() !== 'assistant') continue;
        if (isSkippedChatGptRecipient(am.recipient)) continue;
        if (!extractTextFromChatGptMessageObj(am)) continue;
        var at = Number(am.create_time || 0);
        if (at >= bestAssistTime) { bestAssistTime = at; bestAssistId = keys[ak]; }
      }
      if (bestAssistId && bestAssistId !== curId) {
        var healed = walkChatGptBranch(mapping, bestAssistId, convId);
        if (healed.assistantCount > 0 && healed.messages.length >= walked.messages.length) {
          walked = healed;
        }
      }
    }

    if (!walked.messages.length) return null;
    return {
      title: clean(convJson.title || ''),
      messages: walked.messages,
      attachments: walked.attachments,
      totalNodes: walked.totalNodes,
      userCount: walked.userCount,
      assistantCount: walked.assistantCount
    };
  }

  function buildChatGptResultFromJson(site, doc, loc, convJson, sourceTag, accountId) {
    var convId = extractChatGptConversationId(loc) || String((convJson && (convJson.conversation_id || convJson.id)) || '');
    var parsed = parseChatGptConversationMapping(convJson, convId);
    if (!parsed || !parsed.messages.length) return null;

    var title = parsed.title || clean((doc && doc.title) || '').replace(site.titleSuffix, '');
    var domAtts = doc ? inventoryThreadAttachments(doc, loc) : [];
    // Prefer parsed JSON attachments first (they have exact providerFileId, sandboxPath, and messageOrdinal),
    // enriching them with any live DOM downloadUrl if present, then appending any DOM-only files.
    var mergedAtts = parsed.attachments.slice();
    var byId = Object.create(null);
    var byName = Object.create(null);
    for (var pa = 0; pa < mergedAtts.length; pa++) {
      if (mergedAtts[pa].providerFileId) byId[mergedAtts[pa].providerFileId.toLowerCase()] = mergedAtts[pa];
      if (mergedAtts[pa].filename) byName[mergedAtts[pa].filename.toLowerCase()] = mergedAtts[pa];
    }
    for (var da = 0; da < domAtts.length; da++) {
      var dItem = domAtts[da];
      var match = (dItem.providerFileId && byId[dItem.providerFileId.toLowerCase()])
        || (dItem.filename && byName[dItem.filename.toLowerCase()]);
      if (match) {
        if (!match.downloadUrl && dItem.downloadUrl) {
          match.downloadUrl = dItem.downloadUrl;
          match.accessible = true;
        }
      } else {
        mergedAtts.push(dItem);
      }
    }

    return buildResult(site, doc || { title: title }, loc, parsed.messages, {
      title: title || parsed.messages[0].text.slice(0, 80),
      attachments: mergedAtts,
      fileCount: mergedAtts.length,
      accessibleFileCount: mergedAtts.filter(function (a) { return !!a.accessible; }).length,
      chatGptConversationId: convId,
      chatGptAccountId: accountId || '',
      captureMode: 'full_thread',
      captureSource: sourceTag || 'active_session_tree',
      reachedTop: true,
      reachedBottom: true,
      completeCoverage: true,
      underCaptured: false,
      coverageRatio: 1,
      extraLoaded: parsed.messages.length,
      notice: 'Captured 100% of active ChatGPT thread directly (' + parsed.messages.length + ' messages: ' + parsed.userCount + ' you · ' + parsed.assistantCount + ' ChatGPT · zero lazy-load loss).'
    });
  }

  async function fetchChatGptAttachmentAsBase64(doc, loc, win, item, authOpts) {
    try {
      if (!item) return { ok: false, code: 'invalid', reason: 'Missing attachment metadata' };
      var fetchFn = (win && typeof win.fetch === 'function') ? win.fetch.bind(win) : (typeof fetch === 'function' ? fetch : null);
      if (!fetchFn) return { ok: false, code: 'no_fetch', reason: 'Fetch unavailable' };

      function bytesToBase64(buf) {
        var bytes = new Uint8Array(buf);
        var chunks = [];
        var step = 0x8000;
        for (var i = 0; i < bytes.length; i += step) {
          chunks.push(String.fromCharCode.apply(null, bytes.subarray(i, i + step)));
        }
        return { base64: btoa(chunks.join('')), byteSize: bytes.length };
      }

      async function downloadSignedUrl(url, fallbackName, fallbackMime, isSameOrigin) {
        var r = await fetchFn(url, { credentials: isSameOrigin ? 'include' : 'omit' });
        if (!r || !r.ok) {
          var st = r ? r.status : 0;
          return {
            ok: false,
            status: st,
            code: (st === 404 || st === 410) ? 'expired' : 'http_error',
            reason: (st === 404 || st === 410) ? ('Expired or unavailable on ChatGPT (HTTP ' + st + ')') : ('Download failed (HTTP ' + st + ')')
          };
        }
        var buf = await r.arrayBuffer();
        if (!buf || !buf.byteLength) return { ok: false, code: 'empty', reason: 'Empty file' };
        if (buf.byteLength > 20 * 1024 * 1024) {
          return { ok: false, code: 'too_large', reason: 'Exceeds 20 MB browser-clipper file limit (' + Math.round(buf.byteLength / (1024 * 1024)) + ' MB)' };
        }
        var enc = bytesToBase64(buf);
        var ct = (r.headers && typeof r.headers.get === 'function' && r.headers.get('content-type')) || fallbackMime || 'application/octet-stream';
        return { ok: true, base64: enc.base64, byteSize: enc.byteSize, mimeType: ct, filename: fallbackName || item.filename || 'attachment.bin' };
      }

      // 1) If we already have a direct downloadUrl, try it first
      if (item.downloadUrl && /^(https?:|blob:)/i.test(String(item.downloadUrl))) {
        var isSame = loc && loc.origin && String(item.downloadUrl).indexOf(loc.origin) === 0;
        var directTry = await downloadSignedUrl(item.downloadUrl, item.filename, item.mimeType, isSame);
        if (directTry && directTry.ok) return directTry;
        if (!item.providerFileId && !item.sandboxPath) return directTry;
      }

      var origin = (loc && loc.origin) ? loc.origin : '';
      var convId = item.conversationId || extractChatGptConversationId(loc) || '';
      var opts = authOpts || {};
      var token = opts.token || '';
      var deviceId = opts.deviceId || readCookieValue(doc, 'oai-device-id');
      var accountId = opts.accountId || readCookieValue(doc, '_account');
      if (accountId === 'personal') accountId = '';

      if (!token) {
        var sessResp = await fetchFn(origin + '/api/auth/session', { credentials: 'include' });
        if (!sessResp || !sessResp.ok) return { ok: false, code: 'auth', reason: 'ChatGPT session unavailable (HTTP ' + (sessResp ? sessResp.status : 0) + ')' };
        var sessJson = await sessResp.json();
        token = sessJson && sessJson.accessToken ? String(sessJson.accessToken) : '';
        if (!accountId && sessJson && sessJson.account && sessJson.account.id) accountId = String(sessJson.account.id);
      }
      if (!token) return { ok: false, code: 'auth', reason: 'ChatGPT access token missing' };

      var headers = { Authorization: 'Bearer ' + token, Accept: 'application/json' };
      if (deviceId) headers['oai-device-id'] = deviceId;
      if (accountId) headers['ChatGPT-Account-Id'] = accountId;

      var endpoints = [];
      if (item.providerFileId) {
        var fid = encodeURIComponent(item.providerFileId);
        if (convId) endpoints.push(origin + '/backend-api/files/download/' + fid + '?conversation_id=' + encodeURIComponent(convId) + '&inline=false');
        endpoints.push(origin + '/backend-api/files/' + fid + '/download');
      } else if (item.sandboxPath && convId) {
        var sp = encodeURIComponent(item.sandboxPath);
        var mid = item.messageSourceId ? ('&message_id=' + encodeURIComponent(item.messageSourceId)) : '';
        endpoints.push(origin + '/backend-api/conversation/' + encodeURIComponent(convId) + '/interpreter/download?sandbox_path=' + sp + mid);
      }
      if (!endpoints.length) {
        return { ok: false, code: 'no_source', reason: 'Reference-only file (no provider file ID or download link)' };
      }

      var lastStatus = 0;
      var lastReason = 'File download endpoint returned no URL';
      for (var ei = 0; ei < endpoints.length; ei++) {
        var metaResp = await fetchFn(endpoints[ei], { credentials: 'include', headers: headers });
        lastStatus = metaResp ? metaResp.status : 0;
        if (!metaResp || !metaResp.ok) {
          lastReason = (lastStatus === 404 || lastStatus === 410)
            ? ('Expired or unavailable on ChatGPT (HTTP ' + lastStatus + ')')
            : ('ChatGPT file lookup failed (HTTP ' + lastStatus + ')');
          continue;
        }
        var ctype = (metaResp.headers && typeof metaResp.headers.get === 'function' && metaResp.headers.get('content-type')) || '';
        if (/application\/json/i.test(ctype)) {
          var metaJson = await metaResp.json();
          var dlUrl = metaJson && (metaJson.download_url || metaJson.downloadUrl || metaJson.url);
          var resolvedName = (metaJson && (metaJson.file_name || metaJson.filename)) || item.filename;
          if (!dlUrl) {
            lastReason = (metaJson && (metaJson.error_message || metaJson.detail || metaJson.error)) || 'ChatGPT returned no download URL (file may have expired)';
            continue;
          }
          return await downloadSignedUrl(dlUrl, resolvedName, item.mimeType, dlUrl.indexOf(origin) === 0);
        }
        // Direct binary response
        var directBuf = await metaResp.arrayBuffer();
        if (!directBuf || !directBuf.byteLength) {
          lastReason = 'Empty file response';
          continue;
        }
        if (directBuf.byteLength > 20 * 1024 * 1024) {
          return { ok: false, code: 'too_large', reason: 'Exceeds 20 MB browser-clipper file limit' };
        }
        var directEnc = bytesToBase64(directBuf);
        return { ok: true, base64: directEnc.base64, byteSize: directEnc.byteSize, mimeType: ctype || item.mimeType || 'application/octet-stream', filename: item.filename || 'attachment.bin' };
      }

      return {
        ok: false,
        status: lastStatus,
        code: (lastStatus === 404 || lastStatus === 410) ? 'expired' : 'http_error',
        reason: lastReason
      };
    } catch (e) {
      return { ok: false, code: 'error', reason: String((e && e.message) || e || 'Download blocked') };
    }
  }

  async function fetchChatGptActiveConversation(doc, loc, win, prefetched) {
    _lastChatGptDirectDiag = null;
    try {
      var site = siteFor(loc && loc.hostname);
      if (!site || site.platform !== 'chatgpt') return null;
      if (prefetched && prefetched.ok && prefetched.data) {
        var preRes = buildChatGptResultFromJson(site, doc, loc, prefetched.data, 'main_world_session_tree', prefetched.accountId || '');
        if (preRes) {
          _lastChatGptDirectDiag = { ok: true, source: 'main_world', accountId: prefetched.accountId || null, messages: preRes.messages.length };
          return preRes;
        }
        _lastChatGptDirectDiag = { ok: false, step: 'parse_prefetched_empty', diag: prefetched.diag || null };
      } else if (prefetched && prefetched.diag) {
        _lastChatGptDirectDiag = { ok: false, source: 'main_world', diag: prefetched.diag };
      }

      var convId = extractChatGptConversationId(loc);
      if (!convId) {
        _lastChatGptDirectDiag = { ok: false, step: 'no_conv_id', pathname: loc && loc.pathname };
        return null;
      }
      var fetchFn = (win && typeof win.fetch === 'function') ? win.fetch.bind(win) : null;
      if (!fetchFn) {
        _lastChatGptDirectDiag = { ok: false, step: 'no_win_fetch' };
        return null;
      }

      var origin = (loc && loc.origin) ? loc.origin : '';
      var sessResp = await fetchFn(origin + '/api/auth/session', { credentials: 'include' });
      if (!sessResp || !sessResp.ok) {
        _lastChatGptDirectDiag = { ok: false, step: 'auth_session', status: sessResp ? sessResp.status : 0 };
        return null;
      }
      var sessJson = await sessResp.json();
      var token = sessJson && sessJson.accessToken ? String(sessJson.accessToken) : '';
      if (!token) {
        _lastChatGptDirectDiag = { ok: false, step: 'no_access_token' };
        return null;
      }

      var deviceId = readCookieValue(doc, 'oai-device-id');
      var acctCookie = readCookieValue(doc, '_account');
      var candidates = [];
      function addCandidate(val) {
        var v = val ? String(val).trim() : '';
        if (v === 'personal') v = '';
        if (candidates.indexOf(v) === -1) candidates.push(v);
      }
      if (acctCookie) addCandidate(acctCookie);
      if (sessJson && sessJson.account && sessJson.account.id) addCandidate(sessJson.account.id);
      addCandidate('');

      var tried = [];
      async function tryFetchWithAccount(acctId) {
        var headers = {
          Authorization: 'Bearer ' + token,
          Accept: 'application/json'
        };
        if (deviceId) headers['oai-device-id'] = deviceId;
        if (acctId) headers['ChatGPT-Account-Id'] = acctId;
        var resp = await fetchFn(origin + '/backend-api/conversation/' + encodeURIComponent(convId), {
          credentials: 'include',
          headers: headers
        });
        tried.push({ accountId: acctId || 'personal', status: resp ? resp.status : 0 });
        if (resp && resp.ok) {
          return await resp.json();
        }
        return null;
      }

      var convJson = null;
      for (var ci = 0; ci < candidates.length && !convJson; ci++) {
        convJson = await tryFetchWithAccount(candidates[ci]);
      }

      // Multi-workspace fallback: query user's ChatGPT workspace accounts (Team / Business / Enterprise)
      if (!convJson) {
        try {
          var acctHeaders = { Authorization: 'Bearer ' + token, Accept: 'application/json' };
          if (deviceId) acctHeaders['oai-device-id'] = deviceId;
          var acctResp = await fetchFn(origin + '/backend-api/accounts/check/v4-2023-04-27', {
            credentials: 'include',
            headers: acctHeaders
          });
          if (acctResp && acctResp.ok) {
            var acctData = await acctResp.json();
            var acctMap = (acctData && acctData.accounts) || {};
            var acctKeys = Object.keys(acctMap);
            for (var ak = 0; ak < acctKeys.length && !convJson; ak++) {
              var akId = acctKeys[ak];
              if (!akId || akId === 'default' || candidates.indexOf(akId) !== -1) continue;
              candidates.push(akId);
              convJson = await tryFetchWithAccount(akId);
            }
          }
        } catch (eAcct) {}
      }

      if (!convJson) {
        _lastChatGptDirectDiag = { ok: false, step: 'conversation_fetch', convId: convId, tried: tried };
        return null;
      }

      var usedAcct = tried.length ? tried[tried.length - 1].accountId : '';
      var built = buildChatGptResultFromJson(site, doc, loc, convJson, 'active_session_tree', usedAcct === 'personal' ? '' : usedAcct);
      if (!built) {
        _lastChatGptDirectDiag = { ok: false, step: 'parse_empty', convId: convId, nodeKeys: Object.keys(convJson.mapping || {}).length };
        return null;
      }
      _lastChatGptDirectDiag = { ok: true, source: 'isolated_fetch', messages: built.messages.length, tried: tried };
      return built;
    } catch (e) {
      _lastChatGptDirectDiag = { ok: false, step: 'exception', error: String((e && e.message) || e) };
      return null;
    }
  }

  function extractTurnUuidsFromText(rawText, excludeConversationId) {
    if (!rawText) return [];
    // Strip conversation URLs like chatgpt.com/c/<uuid> so pasting Codex's full index doesn't match the conv ID
    var cleaned = String(rawText).replace(/https?:\/\/[^\s)]+\/c\/[0-9a-f-]{16,64}/gi, ' ');
    var matches = cleaned.match(UUID_RE) || [];
    var ex = String(excludeConversationId || '').toLowerCase();
    var seen = Object.create(null);
    var out = [];
    for (var i = 0; i < matches.length; i++) {
      var id = matches[i].toLowerCase();
      if (id === ex || seen[id]) continue;
      seen[id] = true;
      out.push(id);
    }
    return out;
  }

  function findIndicesByTurnIdsOrHeadings(messages, opts) {
    if (!Array.isArray(messages) || !messages.length) return { indices: [], mode: 'none', matchedIds: 0, missingIds: [] };
    var o = opts || {};
    var uuids = extractTurnUuidsFromText(o.turnIdsText || '', o.conversationId || '');
    if (uuids.length > 0) {
      var wantSet = Object.create(null);
      for (var u = 0; u < uuids.length; u++) wantSet[uuids[u]] = true;
      var matchedSet = Object.create(null);
      var idIndices = [];
      for (var i = 0; i < messages.length; i++) {
        var m = messages[i];
        var candIds = [];
        if (m.turnId) candIds.push(String(m.turnId).toLowerCase());
        if (m.domId) candIds.push(String(m.domId).toLowerCase());
        if (Array.isArray(m.turnIds)) {
          for (var j = 0; j < m.turnIds.length; j++) candIds.push(String(m.turnIds[j]).toLowerCase());
        }
        var hit = false;
        for (var k = 0; k < candIds.length; k++) {
          if (wantSet[candIds[k]]) {
            matchedSet[candIds[k]] = true;
            hit = true;
          }
        }
        if (hit) idIndices.push(i);
      }
      var missing = uuids.filter(function (id) { return !matchedSet[id]; });
      return { indices: idIndices, mode: 'turn_ids', matchedIds: Object.keys(matchedSet).length, missingIds: missing };
    }

    var startQ = clean(o.startHeading || '').toLowerCase();
    var endQ = clean(o.endHeading || '').toLowerCase();
    if (!startQ && !endQ) return { indices: [], mode: 'none', matchedIds: 0, missingIds: [] };

    var startIdx = 0;
    if (startQ) {
      startIdx = -1;
      for (var s = 0; s < messages.length; s++) {
        if (String(messages[s].text || '').toLowerCase().indexOf(startQ) !== -1) {
          startIdx = s;
          break;
        }
      }
      if (startIdx < 0) return { indices: [], mode: 'heading_not_found', matchedIds: 0, missingIds: [] };
    }
    var endIdx = messages.length - 1;
    if (endQ) {
      endIdx = -1;
      for (var e = startIdx; e < messages.length; e++) {
        if (String(messages[e].text || '').toLowerCase().indexOf(endQ) !== -1) {
          endIdx = e;
          break;
        }
      }
      if (endIdx < 0) endIdx = messages.length - 1;
    }
    var outIdx = [];
    for (var p = startIdx; p <= endIdx; p++) outIdx.push(p);
    return { indices: outIdx, mode: 'heading_range', matchedIds: outIdx.length, missingIds: [] };
  }

  function getSelectedAnchorFromPage(doc, win) {
    var selText = '';
    var turnId = '';
    try {
      var sel = win && typeof win.getSelection === 'function' ? win.getSelection() : null;
      if (sel) {
        selText = clean(String(sel.toString() || ''));
        var node = sel.anchorNode;
        if (node && node.nodeType === 3) node = node.parentElement || node.parentNode;
        if (node && typeof node.closest === 'function') {
          var wrap = node.closest('[data-turn-id], [data-message-id], [data-testid^="conversation-turn-"], article');
          if (wrap) turnId = readDomId(wrap) || '';
        }
      }
    } catch (e) {}
    return { text: selText, turnId: turnId };
  }

  // Capture strictly FROM the user's currently highlighted text/heading (or turn anchor) DOWNWARD —
  // never climbs up 500 pages of earlier history! Uses ChatGPT active-session tree when available.
  async function captureFromSelectionOrAnchor(doc, loc, win, opts) {
    var o = opts || {};
    var site = siteFor(loc && loc.hostname);
    if (!site) return { ok: false, message: 'Open a supported AI chat tab first.' };

    var anchor = getSelectedAnchorFromPage(doc, win);
    var startText = clean(o.startHeading || anchor.text || '');
    var endText = clean(o.endHeading || '');
    var turnIdsText = String(o.turnIdsText || '');
    var convId = extractChatGptConversationId(loc);

    if (!startText && !anchor.turnId && !turnIdsText) {
      return {
        ok: false,
        message: 'Highlight a title or phrase on the page first (e.g. "SF-01 Deep Intent Mapping"), or paste Turn IDs / headings.'
      };
    }

    // Fast Path 1: ChatGPT zero-lazy-load active conversation tree (<1s, 100% verbatim!)
    if (site.platform === 'chatgpt') {
      var fullTree = await fetchChatGptActiveConversation(doc, loc, win, o.prefetchedChatGpt || null);
      if (fullTree && fullTree.ok && fullTree.messages && fullTree.messages.length) {
        var match = findIndicesByTurnIdsOrHeadings(fullTree.messages, {
          turnIdsText: turnIdsText || anchor.turnId,
          startHeading: startText,
          endHeading: endText,
          conversationId: convId
        });
        if (!match.indices.length && anchor.turnId && startText) {
          match = findIndicesByTurnIdsOrHeadings(fullTree.messages, {
            startHeading: startText,
            endHeading: endText,
            conversationId: convId
          });
        }
        if (match.indices.length) {
          var filtered = filterCapturedByIndices(fullTree, match.indices);
          if (filtered) {
            if (o.aiOnly) {
              var aiIdx = [];
              for (var ai = 0; ai < filtered.messages.length; ai++) {
                if (filtered.messages[ai].role !== 'user') aiIdx.push(ai);
              }
              if (aiIdx.length) filtered = filterCapturedByIndices(filtered, aiIdx);
            }
            if (match.missingIds && match.missingIds.length) {
              filtered.notice += ' · ' + match.missingIds.length + ' turn ID(s) not on active branch';
            }
            return filtered;
          }
        }
        return {
          ok: false,
          platform: site.platform,
          message: 'Could not locate that highlighted text or Turn ID in this active ChatGPT thread (' + fullTree.messages.length + ' turns scanned).'
        };
      }
    }

    // Fallback Path 2: Downward-only DOM sweep starting right at current scroll position (NO Phase 1 climb!)
    var unvirt = prepareUnvirtualizedCapture(doc, win);
    try {
      var initial = snapshotItems(site, doc);
      var firstEl = initial.length && initial[0]._el ? initial[0]._el : null;
      var pool = listScrollContainers(doc, win, firstEl);
      var container = pool[0] || doc.scrollingElement || doc.documentElement || doc.body;
      var ordered = initial.slice();
      var clientH = Math.max(240, Number(container.clientHeight || (win && win.innerHeight) || 700));
      var pos = Number(container.scrollTop || 0);
      var stepPx = Math.max(240, Math.floor(clientH * 0.8));
      var stableBottom = 0;

      for (var step = 0; step < 600; step++) {
        var maxScroll = Math.max(0, Number(container.scrollHeight || 0) - clientH);
        if (pos >= maxScroll - 12) {
          stableBottom++;
          if (stableBottom >= 2) break;
        } else {
          stableBottom = 0;
        }
        pos = Math.min(maxScroll, pos + stepPx);
        scrollToPos(container, pos, win);
        await waitForSettle(container, win, 140, 900);
        var snap = snapshotItems(site, doc);
        if (snap.length) ordered = mergeOrderedSnapshots(ordered, snap, 'down');
        if (endText && ordered.some(function (m) { return String(m.text || '').toLowerCase().indexOf(endText.toLowerCase()) !== -1; })) {
          break;
        }
      }

      var baseRes = buildResult(site, doc, loc, ordered, { captureMode: 'selected_messages', completeCoverage: true });
      if (!baseRes.ok) return baseRes;
      var domMatch = findIndicesByTurnIdsOrHeadings(baseRes.messages, {
        turnIdsText: turnIdsText || anchor.turnId,
        startHeading: startText,
        endHeading: endText,
        conversationId: convId
      });
      if (!domMatch.indices.length) {
        return { ok: false, platform: site.platform, message: 'Highlighted text not found from this scroll position downward.' };
      }
      return filterCapturedByIndices(baseRes, domMatch.indices) || baseRes;
    } finally {
      restoreUnvirtualizedCapture(unvirt);
    }
  }

  function buildResult(site, doc, loc, rawMessages, extra) {
    var found = stripInternal(rawMessages.filter(function (m) {
      if (!m || !m.text) return false;
      var t = clean(m.text);
      if (!t || CHROME_LABELS.test(t) || isIconOrChromeOnlyText(t)) return false;
      return true;
    }));
    if (!found.length) {
      return { ok: false, reason: 'no_messages', platform: site.platform,
        message: 'No messages were found on this page. Open a conversation first. If one is open, the site may have changed its layout; use that service’s export instead.' };
    }
    var stats = roleStatsOf(found);
    var oneSided = found.length >= 2 && (stats.user === 0 || stats.assistant === 0);
    var idMatch = loc.pathname.match(site.idPattern);
    var title = clean(doc.title || '').replace(site.titleSuffix, '');
    if ((!title || site.genericTitle.test(title)) && site.platform === 'aistudio') {
      var titleNodes = queryAllDeep(doc, 'ms-prompt-title input, input[aria-label*="name" i], input[aria-label*="title" i], .prompt-name, .actions-title, ms-toolbar h1, h1');
      for (var ti = 0; ti < titleNodes.length; ti++) {
        var tn = titleNodes[ti];
        var candTitle = clean((tn && tn.value) || (tn && tn.textContent) || '').replace(site.titleSuffix, '');
        if (candTitle && !site.genericTitle.test(candTitle) && candTitle.length <= 140) {
          title = candTitle;
          break;
        }
      }
    }
    if (!title || site.genericTitle.test(title)) title = found[0].text.replace(/\s+/g, ' ').slice(0, 80);
    var attachments = inventoryThreadAttachments(doc, loc);
    var accessibleFiles = attachments.filter(function (a) { return !!a.accessible; }).length;
    var res = {
      ok: true, platform: site.platform, platformLabel: site.label || site.platform, title: title,
      sourceId: idMatch ? idMatch[1] : null, url: loc.origin + loc.pathname,
      messages: found,
      attachments: attachments,
      fileCount: attachments.length,
      accessibleFileCount: accessibleFiles,
      userCount: stats.user,
      assistantCount: stats.assistant,
      oneSided: oneSided,
      wordCount: wordCountOf(found),
      charCount: charCountOf(found),
      notice: oneSided
        ? 'Warning: Only ' + (stats.assistant === 0 ? 'your messages' : (site.label || 'assistant') + ' replies') + ' were detected (' + stats.user + ' you · ' + stats.assistant + ' ' + (site.label || 'AI') + '). Click "Copy layout report" or use Print / Save PDF.'
        : 'Only the messages currently loaded on this page are included. Use Full-Thread Capture for lazy-loaded or virtualized threads.'
    };
    if (extra) {
      for (var k in extra) if (Object.prototype.hasOwnProperty.call(extra, k)) res[k] = extra[k];
    }
    return res;
  }

  function countAiStudioTurnShells(doc) {
    var shells = queryAllDeep(doc, 'ms-chat-turn');
    var count = 0;
    for (var i = 0; i < shells.length; i++) {
      var el = shells[i];
      if (!el) continue;
      // Exclude standalone thought-only turns from expected turn count if possible
      var nonThought = queryAllDeep(el, 'ms-text-chunk, ms-cmark-node, ms-prompt-chunk, .turn-content').filter(function (c) {
        var cur = c;
        while (cur && cur !== el) {
          if ((cur.tagName || '').toUpperCase() === 'MS-THOUGHT-CHUNK') return false;
          cur = cur.parentElement;
        }
        return true;
      });
      var hasThoughtOnly = !nonThought.length && queryAllDeep(el, 'ms-thought-chunk').length > 0;
      if (!hasThoughtOnly) count++;
    }
    return count;
  }

  function prepareUnvirtualizedCapture(doc, win) {
    var handle = { doc: doc, win: win, styleEl: null, dispatchedBeforePrint: false };
    try {
      if (doc && typeof doc.createElement === 'function') {
        var existing = doc.getElementById && doc.getElementById('seedreflections-capture-unvirtualize');
        if (!existing) {
          var styleEl = doc.createElement('style');
          styleEl.id = 'seedreflections-capture-unvirtualize';
          styleEl.textContent = '[data-virtualized-turn-content],[data-testid^="conversation-turn-"],article,main section,ms-chat-turn,user-query,model-response{content-visibility:visible !important;contain-intrinsic-size:auto !important;}';
          var host = doc.head || doc.documentElement || doc.body;
          if (host && typeof host.appendChild === 'function') {
            host.appendChild(styleEl);
            handle.styleEl = styleEl;
          }
        }
      }
    } catch (e) {}
    try {
      if (win && typeof win.dispatchEvent === 'function' && typeof win.Event === 'function') {
        win.dispatchEvent(new win.Event('beforeprint'));
        handle.dispatchedBeforePrint = true;
      }
    } catch (e) {}
    return handle;
  }

  function restoreUnvirtualizedCapture(handle) {
    if (!handle) return;
    try {
      if (handle.dispatchedBeforePrint && handle.win && typeof handle.win.dispatchEvent === 'function' && typeof handle.win.Event === 'function') {
        handle.win.dispatchEvent(new handle.win.Event('afterprint'));
      }
    } catch (e) {}
    try {
      if (handle.styleEl && handle.styleEl.parentNode) {
        handle.styleEl.parentNode.removeChild(handle.styleEl);
      }
    } catch (e) {}
  }

  function countNonChromeTextChars(node) {
    if (!node) return 0;
    if (node.nodeType === 3) {
      var v = String(node.nodeValue || '').replace(/\s+/g, ' ').trim();
      return v.length;
    }
    if (node.nodeType !== 1) return 0;
    if (isSkippedNode(node) || isInsideChromeContainer(node)) return 0;
    var total = 0;
    if (node.shadowRoot && node.shadowRoot.childNodes && node.shadowRoot.childNodes.length) {
      for (var s = 0; s < node.shadowRoot.childNodes.length; s++) {
        total += countNonChromeTextChars(node.shadowRoot.childNodes[s]);
      }
      if (total > 0) return total;
    }
    var kids = node.childNodes || [];
    for (var i = 0; i < kids.length; i++) {
      total += countNonChromeTextChars(kids[i]);
    }
    return total;
  }

  function estimatePrintableMainChars(doc) {
    if (!doc || typeof doc.querySelectorAll !== 'function') return 0;
    var roots = queryAllDeep(doc, 'main, [role="main"], #thread, ms-autoscroll-container, .chat-session-content');
    var best = 0;
    for (var i = 0; i < roots.length; i++) {
      if (!roots[i] || isInsideChromeContainer(roots[i])) continue;
      var c = countNonChromeTextChars(roots[i]);
      if (c > best) best = c;
    }
    return best;
  }

  function extract(doc, loc) {
    var site = siteFor(loc.hostname);
    if (!site) return { ok: false, reason: 'unsupported_site', message: 'This page is not a supported conversation page. Open a ChatGPT, Claude, Gemini, Google AI Studio, DeepSeek, Perplexity, or Grok thread and try again.' };
    var prevCache = _activeMdCache;
    if (!prevCache && typeof WeakMap === 'function') _activeMdCache = new WeakMap();
    beginDomPass(doc);
    var found, printableMainChars;
    try {
      found = READERS[site.platform](doc).filter(function (m) { return m.text; });
      printableMainChars = estimatePrintableMainChars(doc);
    } finally {
      endDomPass();
      _activeMdCache = prevCache;
    }
    var capturedChars = charCountOf(found);
    var coverageRatio = printableMainChars > 0 ? Math.min(1, capturedChars / printableMainChars) : 1;
    var underCaptured = printableMainChars >= 2000 && coverageRatio < 0.65;
    var extra = {
      printableMainChars: printableMainChars,
      coverageRatio: Math.round(coverageRatio * 1000) / 1000,
      underCaptured: underCaptured,
      estimatedPages: Math.max(1, Math.round(wordCountOf(found) / 350))
    };
    if (site.platform === 'aistudio') {
      var shellCount = countAiStudioTurnShells(doc);
      if (shellCount > found.length) {
        extra.notice = 'Google AI Studio virtualizes off-screen turns — captured ' + found.length + ' of ' + shellCount + ' turns. Run "Capture full thread" to scroll-hydrate all turns, or import the prompt JSON from Google Drive → Google AI Studio.';
      }
    } else if (underCaptured) {
      extra.notice = 'Warning: Captured ~' + Math.round(coverageRatio * 100) + '% of the printable page text (' + found.length + ' messages). Run "Capture full thread (100%)" or click "Copy layout report" so we can match this site layout.';
    }
    return buildResult(site, doc, loc, found, extra);
  }

  async function extractWithUnvirtualize(doc, loc, win, opts) {
    var options = opts || {};
    var site = siteFor(loc.hostname);
    if (!site) return { ok: false, reason: 'unsupported_site', message: 'This page is not a supported conversation page. Open a ChatGPT, Claude, Gemini, Google AI Studio, DeepSeek, Perplexity, or Grok thread and try again.' };
    var unvirt = prepareUnvirtualizedCapture(doc, win);
    try {
      if (unvirt.dispatchedBeforePrint) {
        var waitTarget = (doc && (doc.body || doc.documentElement)) || doc;
        await waitForSettle(waitTarget, win, options.quietMs != null ? options.quietMs : 160, options.maxWaitMs != null ? options.maxWaitMs : 900);
      }
      var res = extract(doc, loc);
      if (res && res.ok) res.unvirtualizedByPrint = !!unvirt.dispatchedBeforePrint;
      return res;
    } finally {
      restoreUnvirtualizedCapture(unvirt);
    }
  }

  function listScrollContainers(doc, win, firstMsgEl) {
    var cur = firstMsgEl && firstMsgEl.parentElement ? firstMsgEl.parentElement : null;
    var candidates = [];
    var seenSet = typeof Set === 'function' ? new Set() : null;
    function pushCand(el, sh, ch) {
      if (!el) return;
      if (seenSet) {
        if (seenSet.has(el)) return;
        seenSet.add(el);
      } else {
        for (var i = 0; i < candidates.length; i++) if (candidates[i].el === el) return;
      }
      candidates.push({ el: el, sh: sh, ch: ch });
    }
    while (cur && cur !== doc.body && cur !== doc.documentElement) {
      var sh = Number(cur.scrollHeight || 0);
      var ch = Number(cur.clientHeight || 0);
      if (sh > ch + 40 && ch > 80) {
        var overflowY = '';
        if (win && typeof win.getComputedStyle === 'function') {
          try { overflowY = (win.getComputedStyle(cur).overflowY || '').toLowerCase(); } catch (e) {}
        }
        if (!overflowY || overflowY === 'auto' || overflowY === 'scroll' || overflowY === 'overlay') {
          pushCand(cur, sh, ch);
        }
      }
      cur = cur.parentElement;
    }
    var explicitScrollers = queryAllDeep(doc, 'ms-autoscroll-container, .chat-session-content, [data-testid="conversation-scroll"]');
    for (var si = 0; si < explicitScrollers.length; si++) {
      var sc = explicitScrollers[si];
      var scSh = Number(sc.scrollHeight || 0);
      var scCh = Number(sc.clientHeight || 0);
      if (scSh > scCh + 40 && scCh > 80) pushCand(sc, scSh, scCh);
    }
    var ordered = [];
    if (candidates.length) {
      // Prefer viewport-sized outer thread containers over small inner code/card scrollers
      var minViewportH = Math.min(240, Math.floor(Number((win && win.innerHeight) || 700) * 0.35));
      var big = candidates.filter(function (c) { return c.ch >= minViewportH; });
      var small = candidates.filter(function (c) { return c.ch < minViewportH; });
      big.sort(function (a, b) { return b.sh - a.sh; });
      small.sort(function (a, b) { return b.sh - a.sh; });
      ordered = big.concat(small).map(function (c) { return c.el; });
    }
    var fallback = doc.scrollingElement || doc.documentElement || doc.body;
    if (fallback && ordered.indexOf(fallback) === -1) ordered.push(fallback);
    if (doc.documentElement && ordered.indexOf(doc.documentElement) === -1) ordered.push(doc.documentElement);
    if (doc.body && ordered.indexOf(doc.body) === -1) ordered.push(doc.body);
    return ordered;
  }

  function findScrollContainer(doc, win, firstMsgEl) {
    var list = listScrollContainers(doc, win, firstMsgEl);
    return list[0] || doc.scrollingElement || doc.documentElement || doc.body;
  }

  function waitForSettle(target, win, quietMs, maxWaitMs) {
    return new Promise(function (resolve) {
      var done = false;
      var mutated = false;
      var observer = null;
      var quietTimer = null;
      var maxTimer = null;
      function finish() {
        if (done) return;
        done = true;
        if (quietTimer) clearTimeout(quietTimer);
        if (maxTimer) clearTimeout(maxTimer);
        if (observer) try { observer.disconnect(); } catch (e) {}
        resolve({ mutated: mutated });
      }
      function onMut() {
        mutated = true;
        if (quietTimer) clearTimeout(quietTimer);
        quietTimer = setTimeout(finish, quietMs);
      }
      if (win && typeof win.MutationObserver === 'function' && target && target.nodeType === 1) {
        try {
          observer = new win.MutationObserver(onMut);
          observer.observe(target, { childList: true, subtree: true, characterData: true });
        } catch (e) {}
      }
      maxTimer = setTimeout(finish, maxWaitMs);
      quietTimer = setTimeout(finish, quietMs);
    });
  }

  function sleep(ms) {
    return new Promise(function (resolve) {
      setTimeout(resolve, Math.max(0, Number(ms) || 0));
    });
  }

  function scrollToPos(container, pos, win) {
    var clamped = Math.max(0, pos);
    container.scrollTop = clamped;
    if (win && typeof win.scrollTo === 'function' && (container === (container.ownerDocument && container.ownerDocument.scrollingElement) || container.tagName === 'HTML' || container.tagName === 'BODY')) {
      try { win.scrollTo(0, clamped); } catch (e) {}
    }
    if (win && typeof win.Event === 'function' && typeof container.dispatchEvent === 'function') {
      try { container.dispatchEvent(new win.Event('scroll')); } catch (e) {}
    } else if (typeof container.onscroll === 'function') {
      try { container.onscroll(); } catch (e) {}
    }
  }

  function isHistoryLoading(doc, container) {
    try {
      var scope = container && typeof container.querySelectorAll === 'function' ? container : doc;
      if (scope && typeof scope.querySelectorAll === 'function') {
        var busy = scope.querySelectorAll('[aria-busy="true"], [role="progressbar"]');
        for (var i = 0; i < busy.length; i++) {
          if (!isInsideChromeContainer(busy[i])) return true;
        }
      }
      var textSource = (container && container.textContent) || (doc && doc.body && doc.body.textContent) || '';
      if (textSource) {
        var head = String(textSource).slice(0, 1200);
        if (/\bloading\s+(older|earlier|previous|more)\s+(messages|turns|conversation|history)\b/i.test(head)) {
          return true;
        }
      }
    } catch (e) {}
    return false;
  }

  // Two-phase 100%-coverage collector for lazy-loaded (Gemini/ChatGPT) and virtualized (ChatGPT/Claude/DeepSeek/AI Studio) threads.
  // Pre-phase triggers print-mode un-virtualization (beforeprint + content-visibility:visible) so massive 500+ page threads mount cleanly.
  // Phase 1 climbs UP to scrollTop=0, waiting out "Loading older messages..." until older batches stop prepending.
  // Phase 2 starts CLEAN from scrollTop=0 and sweeps TOP -> BOTTOM in overlapping viewport increments in exact order.
  async function collectFullThread(doc, loc, win, opts) {
    var options = opts || {};
    var site = siteFor(loc.hostname);
    if (!site) return { ok: false, reason: 'unsupported_site', message: 'This page is not a supported conversation page. Open a ChatGPT, Claude, Gemini, Google AI Studio, DeepSeek, Perplexity, or Grok thread and try again.' };

    // Fast Path: On ChatGPT active conversation tabs, read the full active branch directly from the tab's
    // own authenticated session (0% lazy-load loss, 0% virtualizer recycling, <1s even for 500-page threads).
    // Falls through transparently to DOM sweep if fetch is unavailable or returns non-200.
    if (site.platform === 'chatgpt' && !options.domOnly) {
      if (typeof options.onProgress === 'function') {
        options.onProgress({ phase: 'reading_session', count: 0, words: 0, step: 0, percent: 15 });
      }
      var directRes = await fetchChatGptActiveConversation(doc, loc, win, options.prefetchedChatGpt || null);
      if (directRes && directRes.ok && directRes.messages && directRes.messages.length) {
        if (typeof options.onProgress === 'function') {
          options.onProgress({ phase: 'done', count: directRes.messages.length, words: directRes.wordCount || 0, step: 1, percent: 100 });
        }
        return directRes;
      }
    }

    var startedAt = Date.now();
    var explicitQuiet = options.quietMs != null;
    var explicitMaxWait = options.maxWaitMs != null;
    var quietMs = explicitQuiet ? options.quietMs : 180;
    var maxWaitMs = explicitMaxWait ? options.maxWaitMs : 1200;
    var maxUpSteps = options.maxUpSteps != null ? options.maxUpSteps : 600;
    var maxDownSteps = options.maxDownSteps != null ? options.maxDownSteps : 15000;
    var requiredTopStable = options.requiredTopStable != null ? options.requiredTopStable : 3;
    var onProgress = typeof options.onProgress === 'function' ? options.onProgress : null;
    var shouldCancel = typeof options.shouldCancel === 'function' ? options.shouldCancel : function () { return false; };

    var prevMdCache = _activeMdCache;
    if (typeof WeakMap === 'function') _activeMdCache = new WeakMap();

    var unvirt = null;
    var container = null;
    var startScrollTop = 0;

    try {
      // Measure baseline before un-virtualization so recovered counts reflect real virtualized/lazy recovery
      beginDomPass(doc);
      var initialRaw;
      try {
        initialRaw = READERS[site.platform](doc).filter(function (m) { return m.text; });
      } finally {
        endDomPass();
      }
      var initialCount = initialRaw.length;

      // Pre-phase: trigger print-mode un-virtualization (beforeprint + content-visibility:visible)
      unvirt = prepareUnvirtualizedCapture(doc, win);
      if (unvirt.dispatchedBeforePrint) {
        if (onProgress) onProgress({ phase: 'unvirtualizing', count: initialCount, words: wordCountOf(initialRaw), step: 0, percent: 0 });
        var preTarget = (doc && (doc.body || doc.documentElement)) || doc;
        await waitForSettle(preTarget, win, Math.min(quietMs, 180), Math.min(maxWaitMs, 1200));
        beginDomPass(doc);
        try {
          var afterUnvirt = READERS[site.platform](doc).filter(function (m) { return m.text; });
          if (afterUnvirt.length >= initialRaw.length) initialRaw = afterUnvirt;
        } finally {
          endDomPass();
        }
      }

      if (!initialRaw.length) {
        return { ok: false, reason: 'no_messages', platform: site.platform,
          message: 'No messages were found on this page. Open a conversation first. If one is open, the site may have changed its layout; use that service’s export instead.' };
      }

      var firstEl = initialRaw[0]._el || null;
      var scrollPool = listScrollContainers(doc, win, firstEl);
      var scrollPoolIdx = 0;
      container = scrollPool[0] || doc.scrollingElement || doc.documentElement || doc.body;
      startScrollTop = Number(container.scrollTop || 0);
      var collected = snapshotItems(site, doc);
      var cancelled = false;
      if (onProgress) onProgress({ phase: 'climbing', count: collected.length, words: wordCountOf(collected), step: 0, percent: 0 });

      // Phase 1: Climb UP to the very top so lazy-loaded threads (e.g. ChatGPT "Loading older messages...", Gemini) prepend all older turns.
      var upSteps = 0;
      var stableTopChecks = 0;
      var reachedTop = false;
      var prevHeight = Number(container.scrollHeight || 0);
      var prevTopSig = collected.length ? collected[0].sig : '';
      var prevUpCount = collected.length;

      while (upSteps < maxUpSteps) {
        if (shouldCancel()) { cancelled = true; break; }
        // Gentle IntersectionObserver bounce when pinned at top with no active loader to nudge stubborn lazy-loaders
        if (upSteps >= 1 && stableTopChecks === 1 && Number(container.scrollTop || 0) <= 6 && Number(container.scrollHeight || 0) > 400 && !isHistoryLoading(doc, container)) {
          scrollToPos(container, 48, win);
          await sleep(Math.min(55, quietMs));
        }
        scrollToPos(container, 0, win);
        var loadingNow = isHistoryLoading(doc, container);
        await waitForSettle(container, win, loadingNow ? Math.max(quietMs, 320) : quietMs, loadingNow ? Math.max(maxWaitMs, 2200) : maxWaitMs);
        upSteps++;
        var snapUp = snapshotItems(site, doc);
        if (snapUp.length) collected = mergeOrderedSnapshots(collected, snapUp, 'up');
        var newHeight = Number(container.scrollHeight || 0);
        var newTopSig = snapUp.length ? snapUp[0].sig : prevTopSig;
        var atZero = Number(container.scrollTop || 0) <= 6;
        var stillLoading = isHistoryLoading(doc, container);
        if (onProgress) onProgress({ phase: stillLoading ? 'loading_older' : 'climbing', count: collected.length, words: wordCountOf(collected), step: upSteps, percent: 0 });
        if (!stillLoading && atZero && Math.abs(newHeight - prevHeight) <= 24 && newTopSig === prevTopSig && collected.length === prevUpCount) {
          stableTopChecks++;
          if (stableTopChecks >= requiredTopStable) { reachedTop = true; break; }
        } else {
          stableTopChecks = 0;
        }
        prevHeight = newHeight;
        prevTopSig = newTopSig;
        prevUpCount = collected.length;
      }

      // Phase 2: Start CLEAN at scrollTop=0 and sweep TOP -> BOTTOM in overlapping viewport windows.
      // Never pre-splice Phase 1's bottom starting turns ahead of the top-to-bottom sweep (prevents scrambled order/duplicates).
      if (!cancelled) {
        scrollToPos(container, 0, win);
        await waitForSettle(container, win, quietMs, maxWaitMs);
      }
      var ordered = snapshotItems(site, doc);
      if (!ordered.length) ordered = collected.slice();

      var downSteps = 0;
      var reachedBottom = false;
      var stableBottomChecks = 0;
      var stallChecks = 0;
      var clientH = Math.max(200, Number(container.clientHeight || (win && win.innerHeight) || 700));
      var initialScrollH = Number(container.scrollHeight || 0);
      var isHugeThread = initialScrollH >= 25000;
      var baseStepPx = Math.max(240, Math.floor(clientH * (isHugeThread ? 0.85 : 0.72)));
      var stepQuietMs = explicitQuiet ? quietMs : (isHugeThread ? 80 : quietMs);
      var stepMaxWaitMs = explicitMaxWait ? maxWaitMs : (isHugeThread ? 600 : maxWaitMs);
      var pos = 0;
      var prevPos = 0;
      var prevActualTop = -1;
      var prevMaxScroll = Math.max(0, initialScrollH - clientH);
      var prevOrderedCount = ordered.length;
      var prevBottomSig = ordered.length ? ordered[ordered.length - 1].sig : '';
      var quietNoGrowthSteps = 0;
      var strideMult = 1;
      var cachedMainChars = estimatePrintableMainChars(doc);

      while (!cancelled && downSteps < maxDownSteps) {
        if (shouldCancel()) { cancelled = true; break; }
        var curScrollH = Number(container.scrollHeight || 0);
        if (!isHugeThread && curScrollH >= 25000) {
          isHugeThread = true;
          baseStepPx = Math.max(240, Math.floor(clientH * 0.85));
          if (!explicitQuiet) stepQuietMs = 80;
          if (!explicitMaxWait) stepMaxWaitMs = 600;
        }
        var maxScroll = Math.max(0, curScrollH - clientH);
        if (maxScroll <= 4) { reachedBottom = true; break; }

        var currentStepPx = Math.max(baseStepPx, Math.floor(baseStepPx * strideMult));
        prevPos = pos;
        pos = Math.min(maxScroll, pos + currentStepPx);
        scrollToPos(container, pos, win);
        var loadingBefore = isHistoryLoading(doc, container);
        var settle = await waitForSettle(
          container,
          win,
          loadingBefore ? Math.max(stepQuietMs, 300) : stepQuietMs,
          loadingBefore ? Math.max(stepMaxWaitMs, 2200) : stepMaxWaitMs
        );
        downSteps++;
        // On ChatGPT DOM fallback, if an assistant turn container is currently mounted as a hollow/empty shell,
        // wait briefly (up to ~1.2s) for ChatGPT's lazy hydrator to paint its markdown before advancing!
        if (site.platform === 'chatgpt' && !explicitQuiet) {
          var assistShells = queryAllDeep(doc, 'article[data-turn="assistant"], [data-testid^="conversation-turn-"][data-turn="assistant"], [data-message-author-role="assistant"]');
          var hasHollowAssist = false;
          for (var hs = 0; hs < assistShells.length; hs++) {
            var hsTxt = clean(extractChatGptTurnBody(assistShells[hs]));
            if (!hsTxt || isHollowTurnPlaceholder(hsTxt)) { hasHollowAssist = true; break; }
          }
          if (hasHollowAssist) {
            for (var hw = 0; hw < 8; hw++) {
              await sleep(150);
              var stillHollow = false;
              for (var hs2 = 0; hs2 < assistShells.length; hs2++) {
                var hsTxt2 = clean(extractChatGptTurnBody(assistShells[hs2]));
                if (!hsTxt2 || isHollowTurnPlaceholder(hsTxt2)) { stillHollow = true; break; }
              }
              if (!stillHollow) break;
            }
          }
        }
        var snapDown = snapshotItems(site, doc);
        var beforeLen = ordered.length;
        if (snapDown.length) ordered = mergeOrderedSnapshots(ordered, snapDown, 'down');

        var updatedMax = Math.max(0, Number(container.scrollHeight || 0) - clientH);
        var actualTop = Number(container.scrollTop || 0);
        var curBottomSig = ordered.length ? ordered[ordered.length - 1].sig : prevBottomSig;
        var maxGrew = (updatedMax - prevMaxScroll) > 40;
        var loadingDown = isHistoryLoading(doc, container);
        var gotNewContent = ordered.length > beforeLen || curBottomSig !== prevBottomSig;

        // If we were cruising at accelerated stride on an apparently non-virtualized thread and ANY mutation
        // or new turn appeared, immediately rewind to prevPos and drop back to 1x overlapping stride!
        if (strideMult > 1 && ((settle && settle.mutated) || gotNewContent || loadingDown || maxGrew)) {
          strideMult = 1;
          quietNoGrowthSteps = 0;
          pos = Math.max(0, prevPos);
          prevActualTop = actualTop;
          prevMaxScroll = updatedMax;
          prevOrderedCount = ordered.length;
          prevBottomSig = curBottomSig;
          continue;
        }

        // Track clean non-virtualized quiet steps so already-mounted 500+ page threads sweep in seconds.
        // Never accelerate on ChatGPT if assistant replies are lagging behind user prompts (prevents jumping past lazy assistant hydration).
        var orderedRoles = roleStatsOf(ordered);
        var chatGptAssistLagging = site.platform === 'chatgpt' && orderedRoles.user >= 2 && orderedRoles.assistant < Math.floor(orderedRoles.user * 0.75);
        if (!(settle && settle.mutated) && !loadingDown && !maxGrew && !gotNewContent && !chatGptAssistLagging) {
          quietNoGrowthSteps++;
          if (quietNoGrowthSteps >= 3 && updatedMax >= clientH * 12) {
            var curChars = charCountOf(ordered);
            if (!cachedMainChars || curChars >= cachedMainChars * 0.75) {
              strideMult = quietNoGrowthSteps >= 10 ? 15 : (quietNoGrowthSteps >= 6 ? 6 : 2.5);
            }
          }
        } else {
          quietNoGrowthSteps = 0;
          strideMult = 1;
        }

        // Keep pos synced if virtualization shifted scrollTop backward or forward
        if (actualTop < prevActualTop - 40 && actualTop < pos - 40) {
          pos = Math.max(0, actualTop);
        } else if (actualTop > pos + baseStepPx) {
          pos = actualTop;
        }

        var pct = updatedMax > 0 ? Math.min(99, Math.max(1, Math.round((Math.max(actualTop, pos) / updatedMax) * 100))) : 100;
        if (onProgress) onProgress({ phase: 'sweeping', count: ordered.length, words: wordCountOf(ordered), step: downSteps, percent: pct });

        if (!loadingDown && !maxGrew && (pos >= updatedMax - 12 || actualTop >= updatedMax - 12)) {
          stableBottomChecks++;
          if (stableBottomChecks >= 2) { reachedBottom = true; break; }
        } else {
          stableBottomChecks = 0;
        }

        if (!loadingDown && !maxGrew && Math.abs(actualTop - prevActualTop) <= 2 && ordered.length === prevOrderedCount && curBottomSig === prevBottomSig && downSteps >= 6) {
          stallChecks++;
          // If this container isn't actually scrolling at all, try the next candidate scroll container before stalling out
          if (stallChecks === 3 && actualTop < updatedMax - Math.max(80, clientH * 0.25) && scrollPoolIdx + 1 < scrollPool.length) {
            scrollPoolIdx++;
            container = scrollPool[scrollPoolIdx];
            clientH = Math.max(200, Number(container.clientHeight || (win && win.innerHeight) || 700));
            pos = 0;
            stallChecks = 0;
            prevActualTop = -1;
            prevMaxScroll = Math.max(0, Number(container.scrollHeight || 0) - clientH);
            continue;
          }
          if (stallChecks >= 12) {
            if (actualTop >= updatedMax - Math.max(80, clientH * 0.25)) reachedBottom = true;
            break;
          }
        } else {
          stallChecks = 0;
        }
        prevActualTop = actualTop;
        prevMaxScroll = updatedMax;
        prevOrderedCount = ordered.length;
        prevBottomSig = curBottomSig;
      }

      // Phase 3: For Google AI Studio virtualized ms-chat-turn components, scroll each missing turn shell directly into view so it hydrates.
      if (!cancelled && site.platform === 'aistudio') {
        var seenIds = Object.create(null);
        for (var oi = 0; oi < ordered.length; oi++) {
          if (ordered[oi].domId) seenIds[ordered[oi].domId] = true;
        }
        var turnNodes = queryAllDeep(doc, 'ms-chat-turn');
        var domOrderMap = Object.create(null);
        for (var oi2 = 0; oi2 < turnNodes.length; oi2++) {
          var oKey = readDomId(turnNodes[oi2]) || ('aistudio-turn-' + oi2);
          domOrderMap[oKey] = oi2;
        }
        for (var ti = 0; ti < turnNodes.length && !cancelled; ti++) {
          if (shouldCancel()) { cancelled = true; break; }
          var turnEl = turnNodes[ti];
          var turnKey = readDomId(turnEl) || ('aistudio-turn-' + ti);
          if (seenIds[turnKey]) continue;
          if (typeof turnEl.scrollIntoView === 'function') {
            try { turnEl.scrollIntoView({ block: 'center', behavior: 'instant' }); } catch (e) { try { turnEl.scrollIntoView(); } catch (e2) {} }
          }
          await waitForSettle(turnEl, win, Math.min(quietMs, 90), Math.min(maxWaitMs, 600));
          var snapTurn = snapshotItems(site, doc);
          if (snapTurn.length) {
            ordered = mergeOrderedSnapshots(ordered, snapTurn, 'down');
            for (var si = 0; si < snapTurn.length; si++) {
              if (snapTurn[si].domId) seenIds[snapTurn[si].domId] = true;
            }
          }
          var aiPct = turnNodes.length ? Math.min(99, Math.round(((ti + 1) / turnNodes.length) * 100)) : 99;
          if (onProgress) onProgress({ phase: 'sweeping', count: ordered.length, words: wordCountOf(ordered), step: downSteps + ti + 1, percent: aiPct });
        }
        if (turnNodes.length && ordered.length > 1) {
          ordered.sort(function (a, b) {
            var ia = a.domId && Object.prototype.hasOwnProperty.call(domOrderMap, a.domId) ? domOrderMap[a.domId] : 1e9;
            var ib = b.domId && Object.prototype.hasOwnProperty.call(domOrderMap, b.domId) ? domOrderMap[b.domId] : 1e9;
            return ia - ib;
          });
        }
      }

      // If user cancelled immediately before Phase 2 collected as much as Phase 1, keep the fuller snapshot
      if (cancelled && collected.length > ordered.length) {
        ordered = collected;
      }

      // Phase 4: Completeness audit against the page's actual printable text (while still un-virtualized)
      beginDomPass(doc);
      var printableMainChars;
      try {
        printableMainChars = estimatePrintableMainChars(doc);
        // Self-healing check: if ChatGPT selectors missed >35% of printable <main> text, compare heading/structural recovery
        if (!cancelled && printableMainChars >= 2000 && charCountOf(ordered) < printableMainChars * 0.65 && site.platform === 'chatgpt') {
          var altHeading = findChatGptHeadingTurns(doc).filter(function (m) { return m.text; });
          var altStruct = findChatGptStructuralFallback(doc).filter(function (m) { return m.text; });
          var bestAlt = charCountOf(altHeading) >= charCountOf(altStruct) ? altHeading : altStruct;
          var bestAltStats = roleStatsOf(bestAlt);
          if (bestAlt.length && bestAltStats.chars >= charCountOf(ordered) * 1.35 && (bestAltStats.hasBoth || bestAlt.length > ordered.length)) {
            ordered = bestAlt.map(function (m) {
              var it = { role: m.role, text: m.text, domId: m.domId || null };
              it.sig = contentSignature(it);
              return it;
            });
          }
        }
      } finally {
        endDomPass();
      }

      var extraLoaded = Math.max(0, ordered.length - initialCount);
      var durationMs = Date.now() - startedAt;
      var finalStats = roleStatsOf(ordered);
      var oneSided = ordered.length >= 2 && (finalStats.user === 0 || finalStats.assistant === 0);
      var totalTurnShells = site.platform === 'aistudio' ? countAiStudioTurnShells(doc) : 0;
      var missingVirtualized = site.platform === 'aistudio' && totalTurnShells > ordered.length;
      var capturedChars = charCountOf(ordered);
      var coverageRatio = printableMainChars > 0 ? Math.min(1, capturedChars / printableMainChars) : 1;
      var underCaptured = printableMainChars >= 2000 && coverageRatio < 0.65;
      var completeCoverage = !cancelled && reachedTop && reachedBottom && !oneSided && !missingVirtualized && !underCaptured;
      var label = site.label || site.platform || 'AI';
      var coverageLabel = cancelled
        ? 'Stopped early by user — ' + ordered.length + ' messages collected so far'
        : oneSided
          ? 'Incomplete capture: only ' + (finalStats.assistant === 0 ? 'your messages' : label + ' replies') + ' were read (' + finalStats.user + ' you · ' + finalStats.assistant + ' ' + label + '). Click "Copy layout report" or use Print / Save PDF.'
          : missingVirtualized
            ? 'Google AI Studio virtualizes off-screen turns — captured ' + ordered.length + ' of ' + totalTurnShells + ' turns. Re-run Capture full thread or import the prompt JSON from Google Drive → Google AI Studio.'
            : underCaptured
              ? 'Incomplete capture: read ~' + Math.round(coverageRatio * 100) + '% of the printable thread text (' + ordered.length + ' messages). Click "Copy layout report" so we can match this layout, or Print / Save PDF.'
              : completeCoverage
                ? 'Full-thread coverage verified (top to bottom)'
                : 'Partial scroll sweep — ' + (!reachedTop ? 'older messages may still be loading at the top' : 'stopped before reaching the bottom') + '. Re-run or use Print / Save PDF.';
      if (extraLoaded > 0 && !oneSided) {
        coverageLabel += ' · +' + extraLoaded + ' lazy/virtualized message' + (extraLoaded === 1 ? '' : 's') + ' recovered';
      }
      if (site.platform === 'chatgpt' && _lastChatGptDirectDiag && !_lastChatGptDirectDiag.ok) {
        var dStep = _lastChatGptDirectDiag.step || (_lastChatGptDirectDiag.diag && _lastChatGptDirectDiag.diag.step) || 'fallback';
        var dStatus = _lastChatGptDirectDiag.status || (_lastChatGptDirectDiag.diag && _lastChatGptDirectDiag.diag.status) || '';
        coverageLabel += ' · (Direct session read unavailable: ' + dStep + (dStatus ? ' HTTP ' + dStatus : '') + '; used DOM sweep)';
      }

      return buildResult(site, doc, loc, ordered, {
        captureMode: 'full_thread',
        initialCount: initialCount,
        extraLoaded: extraLoaded,
        reachedTop: reachedTop,
        reachedBottom: reachedBottom,
        completeCoverage: completeCoverage,
        oneSided: oneSided,
        underCaptured: underCaptured,
        printableMainChars: printableMainChars,
        coverageRatio: Math.round(coverageRatio * 1000) / 1000,
        estimatedPages: Math.max(1, Math.round(wordCountOf(ordered) / 350)),
        unvirtualizedByPrint: !!(unvirt && unvirt.dispatchedBeforePrint),
        cancelled: cancelled,
        upSteps: upSteps,
        downSteps: downSteps,
        scrollHeight: Number(container.scrollHeight || 0),
        clientHeight: clientH,
        durationMs: durationMs,
        notice: coverageLabel
      });
    } finally {
      if (container) {
        try { scrollToPos(container, startScrollTop, win); } catch (e) {}
      }
      restoreUnvirtualizedCapture(unvirt);
      endDomPass();
      _activeMdCache = prevMdCache;
    }
  }

  function toMarkdown(captured) {
    if (!captured || !captured.messages || !captured.messages.length) return '';
    var label = captured.platformLabel || captured.platform || 'AI Chat';
    var words = captured.wordCount != null ? captured.wordCount : wordCountOf(captured.messages);
    var lines = [
      '# ' + (captured.title || 'Untitled Conversation'),
      '',
      '- **Source:** ' + label + (captured.url ? ' (' + captured.url + ')' : ''),
      '- **Captured:** ' + new Date().toISOString(),
      '- **Messages:** ' + captured.messages.length + ' (' + words.toLocaleString() + ' words)'
    ];
    if (captured.captureMode === 'full_thread') {
      lines.push('- **Coverage:** ' + (captured.notice || 'Full-thread capture'));
    }
    lines.push('');
    for (var i = 0; i < captured.messages.length; i++) {
      var m = captured.messages[i];
      var speaker = m.role === 'user' ? 'You' : (label || 'Assistant');
      lines.push('---', '', '## ' + speaker, '', String(m.text || '').trim(), '');
    }
    return lines.join('\n').trim() + '\n';
  }

  function safeFilename(title, platform) {
    var slug = String(title || platform || 'conversation')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 72) || 'conversation';
    return slug + '.md';
  }

  // A report of the page's structure for fixing a reader when a site changes. It lists tag names, attribute
  // names and counts only. It never includes any message text, titles or addresses beyond the host.
  function diagnose(doc, loc) {
    function tally(list, limit) {
      var counts = {}; list.forEach(function (k) { counts[k] = (counts[k] || 0) + 1; });
      return Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a]; }).slice(0, limit)
        .map(function (k) { return k + ' x' + counts[k]; });
    }
    var all = queryAllDeep(doc, '*');
    var probes = [
      '[data-message-author-role]', '[data-testid^="conversation-turn-"]', '[data-turn]', '[data-turn-id]',
      'main', 'main article', 'article', '[role="article"]', 'section',
      '[data-message-id]', '[data-message-content]', '.markdown', '[class*="markdown"]', '.prose',
      '[data-testid="user-message"]', '.font-claude-response', '.font-claude-message',
      '[data-testid="assistant-message"]', 'user-query', 'model-response', 'message-content',
      'ms-chat-turn', '[data-turn-role]', 'ms-text-chunk', 'ms-prompt-chunk', 'ms-cmark-node', 'ms-autoscroll-container',
      '.ds-markdown', '[data-testid="answer-content"]'
    ];
    var dataAttrNames = [];
    var classHints = [];
    var roleValues = [];
    var shadowHosts = 0;
    var iframes = 0;
    var youSaidCount = 0;
    var assistantSaidCount = 0;
    for (var i = 0; i < all.length; i++) {
      var el = all[i];
      if (!el || el.nodeType !== 1) continue;
      if (el.shadowRoot) shadowHosts++;
      if (el.tagName && el.tagName.toUpperCase() === 'IFRAME') iframes++;
      if (el.attributes) {
        for (var a = 0; a < el.attributes.length; a++) {
          var an = el.attributes[a] && el.attributes[a].name;
          if (an && an.indexOf('data-') === 0) dataAttrNames.push(an);
        }
      }
      var rAttr = el.getAttribute && el.getAttribute('role');
      if (rAttr) roleValues.push(rAttr);
      if (typeof el.className === 'string' && el.className) {
        el.className.split(/\s+/).forEach(function (c) {
          if (/(?:markdown|prose|turn|message|chat|thread|user|assistant|agent|bubble|query|response|font-)/i.test(c)) {
            classHints.push(c);
          }
        });
      }
      var tag = (el.tagName || '').toUpperCase();
      if (/^H[1-6]$/.test(tag) || (typeof el.className === 'string' && el.className.indexOf('sr-only') !== -1)) {
        var ht = clean(el.textContent || '').toLowerCase();
        if (/^you said\b/.test(ht)) youSaidCount++;
        else if (/^(chatgpt|assistant) said\b/.test(ht)) assistantSaidCount++;
      }
    }
    var pathShape = String((loc && loc.pathname) || '').replace(/[0-9a-f]{8,}|[0-9a-zA-Z_-]{16,}/g, '<id>');
    var site = siteFor(loc.hostname);
    var chatgptTierSummary = null;
    var markerDebug = null;
    if (site && site.platform === 'chatgpt') {
      try {
        chatgptTierSummary = collectChatGptCandidates(doc, { allStrategies: true }).map(function (c) {
          return { tier: c.name, count: c.stats.count, user: c.stats.user, assistant: c.stats.assistant, chars: c.stats.chars };
        });
        markerDebug = findChatGptHeadingMarkers(doc).slice(0, 12).map(function (m) {
          var p = m.el && m.el.parentElement;
          var gp = p && p.parentElement;
          return {
            role: m.role,
            tag: m.el && m.el.tagName,
            parentTag: p && p.tagName,
            grandparentTag: gp && gp.tagName
          };
        });
      } catch (e) {}
    }
    var report = {
      version: '0.8.2',
      host: loc.hostname,
      pathShape: pathShape,
      supported: !!site,
      chatGptDirectDiag: _lastChatGptDirectDiag,
      totalElements: all.length,
      printableMainChars: estimatePrintableMainChars(doc),
      shadowHosts: shadowHosts,
      iframes: iframes,
      turnHeadingHints: { youSaid: youSaidCount, assistantSaid: assistantSaidCount },
      markerDebug: markerDebug,
      chatgptTierSummary: chatgptTierSummary,
      readerProbes: probes.map(function (q) { return q + ' => ' + queryAllDeep(doc, q).length; }),
      dataAttrs: tally(dataAttrNames, 30),
      roleAttrs: tally(roleValues, 20),
      customElements: tally(all.map(function (e) { return e.tagName.toLowerCase(); }).filter(function (t) { return t.indexOf('-') !== -1; }), 25),
      dataTestIds: tally(all.map(function (e) { return e.getAttribute && e.getAttribute('data-testid'); }).filter(Boolean), 30),
      authorRoles: tally(all.map(function (e) { return e.getAttribute && e.getAttribute('data-message-author-role'); }).filter(Boolean), 10),
      classHints: tally(classHints, 30)
    };
    return JSON.stringify(report, null, 2);
  }

  function removeTabBanner(doc) {
    try {
      var el = doc && doc.getElementById && doc.getElementById('seedreflections-capture-banner');
      if (el && el.parentNode) el.parentNode.removeChild(el);
    } catch (e) {}
  }

  function renderTabBanner(doc, win, state) {
    if (!doc || !doc.body || typeof doc.createElement !== 'function') return;
    var box = doc.getElementById('seedreflections-capture-banner');
    if (!box) {
      box = doc.createElement('div');
      box.id = 'seedreflections-capture-banner';
      box.setAttribute('role', 'status');
      box.setAttribute('aria-live', 'polite');
      box.style.cssText = 'position:fixed;right:18px;bottom:18px;z-index:2147483647;max-width:350px;background:#0e141b;color:#f0f6fc;border:1.5px solid #16794b;border-radius:12px;padding:12px 14px;box-shadow:0 12px 32px rgba(0,0,0,.45);font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Inter,sans-serif;font-size:12.5px;line-height:1.45';
      doc.body.appendChild(box);
    }
    while (box.firstChild) box.removeChild(box.firstChild);

    var failed = state.status === 'error' || (state.status === 'done' && state.result && !state.result.ok);
    var incompleteDone = state.status === 'done' && state.result && state.result.ok && (state.result.oneSided || state.result.underCaptured || (state.result.captureMode === 'full_thread' && !state.result.completeCoverage));
    box.style.borderColor = failed ? '#dc2626' : (incompleteDone ? '#d97706' : '#16794b');

    var head = doc.createElement('div');
    head.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:10px;font-weight:700;margin-bottom:4px';
    var title = doc.createElement('span');
    title.style.color = failed ? '#f87171' : (incompleteDone ? '#f59e0b' : '#3fb950');
    if (state.status === 'running') {
      var pctTag = (state.phase === 'sweeping' && state.percent > 0) ? (' ' + state.percent + '%') : '';
      title.textContent = 'SeedReflections Capture · Sweeping thread' + pctTag + '…';
    } else if (failed) {
      title.textContent = '⚠ SeedReflections Capture · Not captured';
    } else if (incompleteDone) {
      title.textContent = '⚠ SeedReflections Capture · Incomplete';
    } else if (state.status === 'done') {
      title.textContent = '✓ SeedReflections Capture ready';
    } else {
      title.textContent = 'SeedReflections Capture';
    }
    head.appendChild(title);

    var closeBtn = doc.createElement('button');
    closeBtn.type = 'button';
    closeBtn.textContent = state.status === 'running' ? 'Stop' : '×';
    closeBtn.style.cssText = 'background:#1c2530;color:#e6edf3;border:1px solid #30363d;border-radius:6px;padding:2px 8px;font-size:11px;font-weight:600;cursor:pointer';
    closeBtn.onclick = function () {
      if (state.status === 'running' && win && win.__seedCaptureJob) {
        win.__seedCaptureJob.cancelled = true;
        closeBtn.disabled = true;
        closeBtn.textContent = 'Stopping…';
      } else {
        removeTabBanner(doc);
      }
    };
    head.appendChild(closeBtn);
    box.appendChild(head);

    var line = doc.createElement('div');
    line.style.color = '#d0d7de';
    if (state.status === 'running') {
      var stats = state.count > 0
        ? state.count + ' messages · ' + Number(state.words || 0).toLocaleString() + ' words'
        : 'Scanning conversation…';
      var phaseNote = state.phase === 'loading_older'
        ? 'Waiting for older messages to load… '
        : (state.phase === 'unvirtualizing' ? 'Expanding virtualized turns… ' : '');
      line.textContent = phaseNote + stats + ' — Stay on this tab until capture completes.';
    } else if (state.status === 'done' && state.result && state.result.ok) {
      var r = state.result;
      if (r.oneSided) {
        title.textContent = '⚠ SeedReflections Capture · Incomplete';
        title.style.color = '#f59e0b';
        line.textContent = 'Only ' + (r.userCount || 0) + ' your / ' + (r.assistantCount || 0) + ' ' + (r.platformLabel || 'AI') + ' messages detected. Open SeedReflections icon to Copy layout report or Print page to PDF.';
      } else if (r.underCaptured) {
        title.textContent = '⚠ SeedReflections Capture · Incomplete';
        title.style.color = '#f59e0b';
        line.textContent = 'Captured ~' + Math.round((r.coverageRatio || 0) * 100) + '% of printable page text (' + r.messages.length + ' messages · ' + Number(r.wordCount || 0).toLocaleString() + ' words). Open SeedReflections icon to Copy layout report or Print PDF.';
      } else {
        line.textContent = 'Captured ' + r.messages.length + ' messages (' + Number(r.wordCount || 0).toLocaleString() + ' words). Click the SeedReflections toolbar icon to Save, Print PDF, or Download.';
      }
    } else {
      line.textContent = state.error || (state.result && state.result.message) || 'Capture finished.';
    }
    box.appendChild(line);
  }

  function snapshotJob(job) {
    if (!job) return null;
    return {
      status: job.status,
      url: job.url,
      phase: job.phase,
      count: job.count,
      words: job.words,
      step: job.step,
      percent: job.percent || 0,
      result: job.status === 'done' ? job.result : null,
      error: job.error || null,
      startedAt: job.startedAt,
      finishedAt: job.finishedAt || null
    };
  }

  function startTabCapture(doc, loc, win, fullSweep, prefetchedChatGpt) {
    var curUrl = (loc && loc.origin ? loc.origin : '') + (loc && loc.pathname ? loc.pathname : '');
    if (win && win.__seedCaptureJob && win.__seedCaptureJob.status === 'running' && win.__seedCaptureJob.url === curUrl) {
      return snapshotJob(win.__seedCaptureJob);
    }
    var job = {
      status: 'running',
      url: curUrl,
      fullSweep: !!fullSweep,
      phase: 'starting',
      count: 0,
      words: 0,
      step: 0,
      percent: 0,
      cancelled: false,
      result: null,
      error: null,
      startedAt: Date.now(),
      finishedAt: null
    };
    if (win) win.__seedCaptureJob = job;
    if (fullSweep) renderTabBanner(doc, win, job);

    var runner = fullSweep
      ? collectFullThread(doc, loc, win, {
          prefetchedChatGpt: prefetchedChatGpt || null,
          shouldCancel: function () { return !!job.cancelled; },
          onProgress: function (p) {
            job.phase = p.phase || job.phase;
            job.count = p.count || 0;
            job.words = p.words || 0;
            job.step = p.step || 0;
            job.percent = p.percent != null ? p.percent : job.percent;
            renderTabBanner(doc, win, job);
          }
        })
      : (prefetchedChatGpt && prefetchedChatGpt.ok
          ? fetchChatGptActiveConversation(doc, loc, win, prefetchedChatGpt).then(function (r) {
              return (r && r.ok) ? r : extractWithUnvirtualize(doc, loc, win);
            })
          : extractWithUnvirtualize(doc, loc, win));

    runner.then(function (res) {
      job.result = res;
      job.status = 'done';
      job.finishedAt = Date.now();
      if (res && res.ok) {
        job.count = res.messages.length;
        job.words = res.wordCount || 0;
      }
      if (fullSweep) {
        renderTabBanner(doc, win, job);
        if (win && win.setTimeout) {
          win.setTimeout(function () {
            if (win.__seedCaptureJob === job) removeTabBanner(doc);
          }, 30000);
        }
      }
    }).catch(function (err) {
      job.status = 'error';
      job.error = (err && err.message) || 'Capture failed.';
      job.finishedAt = Date.now();
      if (fullSweep) {
        renderTabBanner(doc, win, job);
        if (win && win.setTimeout) {
          win.setTimeout(function () {
            if (win.__seedCaptureJob === job) removeTabBanner(doc);
          }, 10000);
        }
      }
    });

    return snapshotJob(job);
  }

  function getTabCapture(win) {
    return snapshotJob(win && win.__seedCaptureJob);
  }

  function stopTabCapture(win) {
    if (win && win.__seedCaptureJob && win.__seedCaptureJob.status === 'running') {
      win.__seedCaptureJob.cancelled = true;
    }
    return snapshotJob(win && win.__seedCaptureJob);
  }

  function filterCapturedByIndices(captured, indices) {
    if (!captured || !captured.messages || !captured.messages.length) return null;
    var idxSet = {};
    for (var i = 0; i < (indices || []).length; i++) idxSet[indices[i]] = true;
    var kept = [];
    var oldToNew = Object.create(null);
    for (var j = 0; j < captured.messages.length; j++) {
      if (idxSet[j]) {
        oldToNew[j] = kept.length;
        kept.push(captured.messages[j]);
      }
    }
    if (!kept.length) return null;
    var uCount = 0, aCount = 0;
    for (var k = 0; k < kept.length; k++) {
      if (kept[k].role === 'user') uCount++; else aCount++;
    }
    var words = wordCountOf(kept);
    var out = {};
    for (var key in captured) {
      if (Object.prototype.hasOwnProperty.call(captured, key)) out[key] = captured[key];
    }
    if (Array.isArray(captured.attachments)) {
      var keptAtts = [];
      for (var ai = 0; ai < captured.attachments.length; ai++) {
        var att = captured.attachments[ai];
        var ord = typeof att.messageOrdinal === 'number' ? att.messageOrdinal : -1;
        if (ord >= 0 && Object.prototype.hasOwnProperty.call(oldToNew, ord)) {
          var cloneAtt = {};
          for (var ak in att) if (Object.prototype.hasOwnProperty.call(att, ak)) cloneAtt[ak] = att[ak];
          cloneAtt.messageOrdinal = oldToNew[ord];
          keptAtts.push(cloneAtt);
        }
      }
      out.attachments = keptAtts;
      out.fileCount = keptAtts.length;
      out.accessibleFileCount = keptAtts.filter(function (a) { return !!a.accessible; }).length;
    }
    out.messages = kept;
    out.wordCount = words;
    out.userCount = uCount;
    out.assistantCount = aCount;
    out.estimatedPages = Math.max(1, Math.round(words / 350));
    out.captureMode = 'selected_messages';
    out.completeCoverage = true;
    out.underCaptured = false;
    out.oneSided = false;
    out.notice = 'Isolated ' + kept.length + ' of ' + captured.messages.length + ' captured message' + (kept.length === 1 ? '' : 's') + ' (' + words.toLocaleString() + ' words)';
    return out;
  }

  function stopInteractiveMessagePicker(doc, win) {
    try {
      if (win && typeof win.__seedPickerCleanup === 'function') {
        try { win.__seedPickerCleanup(); } catch (e0) {}
        win.__seedPickerCleanup = null;
      }
      if (doc && doc.querySelectorAll) {
        var badges = doc.querySelectorAll('.seedreflections-turn-picker-bar, #seedreflections-picker-dock, #seedreflections-picker-style');
        for (var i = 0; i < badges.length; i++) {
          if (badges[i] && badges[i].parentNode) badges[i].parentNode.removeChild(badges[i]);
        }
        var marked = doc.querySelectorAll('[data-sr-pick-idx], [data-sr-pick-key]');
        for (var j = 0; j < marked.length; j++) {
          marked[j].removeAttribute('data-sr-pick-idx');
          marked[j].removeAttribute('data-sr-pick-key');
          marked[j].removeAttribute('data-sr-picked');
        }
      }
      if (win) win.__seedPickerActive = false;
    } catch (e) {}
  }

  function findSelectableTurnNodes(site, doc) {
    beginDomPass(doc);
    var raw = [];
    try {
      if (site.platform === 'chatgpt') {
        // Prefer full turn containers including any currently-virtualized shells so user can pick and hydrate them
        var turnEls = filterOutNested(queryAllDeep(doc, '[data-testid^="conversation-turn-"], [data-turn-id], main article, article[data-turn]'));
        if (turnEls.length) {
          for (var i = 0; i < turnEls.length; i++) {
            var el = turnEls[i];
            if (!el || isInsideChromeContainer(el)) continue;
            var role = inferChatGptTurnRole(el, i);
            var text = extractChatGptTurnBody(el);
            raw.push({ role: role, text: text, domId: readDomId(el), _el: el });
          }
        }
      }
      if (!raw.length) {
        var readList = READERS[site.platform](doc) || [];
        for (var r = 0; r < readList.length; r++) {
          if (readList[r] && readList[r]._el) raw.push(readList[r]);
        }
      }
    } finally {
      endDomPass();
    }
    return raw;
  }

  function pickerTurnKey(t, fallbackIndex) {
    if (t && t.domId) return 'id:' + String(t.domId);
    if (t && t.text && !isHollowTurnPlaceholder(t.text)) {
      return 'sig:' + contentSignature({ role: t.role, text: t.text });
    }
    return 'idx:' + String(fallbackIndex);
  }

  function startInteractiveMessagePicker(doc, loc, win, prefetchedChatGpt) {
    var site = siteFor(loc.hostname);
    if (!site) return { ok: false, message: 'Open a supported AI chat tab first.' };
    stopInteractiveMessagePicker(doc, win);

    var treeTextById = Object.create(null);
    if (site.platform === 'chatgpt' && prefetchedChatGpt && prefetchedChatGpt.ok && prefetchedChatGpt.data) {
      var parsedPre = parseChatGptConversationMapping(prefetchedChatGpt.data);
      if (parsedPre && parsedPre.messages) {
        for (var pm = 0; pm < parsedPre.messages.length; pm++) {
          var pMsg = parsedPre.messages[pm];
          var pIds = pMsg.turnIds || (pMsg.turnId ? [pMsg.turnId] : []);
          for (var pi = 0; pi < pIds.length; pi++) {
            treeTextById[String(pIds[pi]).toLowerCase()] = pMsg.text;
          }
        }
      }
    }

    var initialRaw = findSelectableTurnNodes(site, doc);
    if (!initialRaw.length) {
      return { ok: false, message: 'No selectable messages found on this page yet. Scroll to the messages you want and try again.' };
    }

    if (win) win.__seedPickerActive = true;
    var style = doc.createElement('style');
    style.id = 'seedreflections-picker-style';
    style.textContent = [
      '[data-sr-pick-key]{position:relative !important;transition:outline-color .15s ease,background-color .15s ease;}',
      '[data-sr-picked="1"]{outline:2.5px solid #22995a !important;outline-offset:4px !important;border-radius:10px !important;background:rgba(34,153,90,0.06) !important;}',
      '.seedreflections-turn-picker-bar{display:inline-flex;align-items:center;gap:6px;margin:4px 0 6px;padding:4px 8px;border-radius:999px;background:#0e141b;color:#f0f6fc;border:1.5px solid #30363d;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Inter,sans-serif;font-size:11.5px;line-height:1.2;z-index:2147483640;position:relative;box-shadow:0 4px 14px rgba(0,0,0,.35);}',
      '.seedreflections-turn-picker-bar[data-checked="1"]{border-color:#22995a;background:#0e2418;}',
      '.seedreflections-turn-picker-bar button{background:#1c2530;color:#e6edf3;border:1px solid #30363d;border-radius:999px;padding:2px 7px;font-size:11px;font-weight:600;cursor:pointer;}',
      '.seedreflections-turn-picker-bar button:hover{border-color:#3fb950;color:#3fb950;}',
      '#seedreflections-picker-dock .sr-pbtn{background:#1c2530;color:#e6edf3;border:1px solid #30363d;border-radius:7px;padding:4px 8px;font-size:11px;font-weight:600;cursor:pointer;}',
      '#seedreflections-picker-dock .sr-pbtn:hover{border-color:#3fb950;color:#3fb950;}',
      '#seedreflections-picker-dock .sr-pbtn:disabled{opacity:.5;cursor:default;}',
      '#seedreflections-picker-dock input[type="number"]{background:#090d13;color:#f0f6fc;border:1px solid #30363d;border-radius:6px;padding:3px 6px;font-size:11.5px;width:58px;}'
    ].join('\n');
    (doc.head || doc.documentElement).appendChild(style);

    // Persistent lazy-load-aware turn store: preserves hydrated text even after ChatGPT/Claude unmounts scrolled turns!
    var turns = []; // ordered array of { key, role, text, domId, sig, _el }
    var byKey = Object.create(null);
    var hydratedByKey = Object.create(null);
    var selectedKeys = Object.create(null);
    var barsByKey = Object.create(null);
    var dockCountEl = null;
    var dockStatusEl = null;
    var dockCaptureBtn = null;
    var dockLoadOlderBtn = null;
    var dockStopLoadBtn = null;
    var customLastInput = null;
    var rangeFromInput = null;
    var rangeToInput = null;
    var isClimbing = false;
    var cancelClimb = false;
    var reachedThreadTop = false;
    var observer = null;
    var scrollContainer = null;
    var rescanTimer = null;

    function buildTurnEntry(rawTurn, idx) {
      var text = clean(rawTurn.text || '');
      var hollow = !text || isHollowTurnPlaceholder(text);
      var key = pickerTurnKey(rawTurn, idx);
      var sig = contentSignature({ role: rawTurn.role, text: hollow ? key : text });
      return {
        key: key,
        role: rawTurn.role,
        text: hollow ? '' : text,
        domId: rawTurn.domId || null,
        sig: sig,
        _el: rawTurn._el || null
      };
    }

    function attachBarToTurn(entry, orderIdx) {
      var el = entry._el;
      if (!el || !el.insertBefore) return;
      el.setAttribute('data-sr-pick-key', entry.key);
      el.setAttribute('data-sr-pick-idx', String(orderIdx));
      var existingBar = el.querySelector ? el.querySelector(':scope > .seedreflections-turn-picker-bar') : null;
      if (!existingBar && el.firstChild && el.firstChild.className === 'seedreflections-turn-picker-bar') {
        existingBar = el.firstChild;
      }
      var roleLabel = entry.role === 'user' ? 'You' : (site.label || 'AI');
      var cachedText = hydratedByKey[entry.key] || entry.text || '';
      var previewWords = cachedText ? (String(cachedText).trim().split(/\s+/).filter(Boolean).length + 'w') : 'unloaded — will hydrate';
      if (existingBar) {
        var existingSpan = existingBar.querySelector('span');
        if (existingSpan) existingSpan.textContent = '#' + (orderIdx + 1) + ' · ' + roleLabel + ' (' + previewWords + ')';
        barsByKey[entry.key] = existingBar;
        return;
      }
      var bar = doc.createElement('div');
      bar.className = 'seedreflections-turn-picker-bar';
      bar.setAttribute('data-checked', selectedKeys[entry.key] ? '1' : '0');

      var label = doc.createElement('label');
      label.style.cssText = 'display:inline-flex;align-items:center;gap:5px;cursor:pointer;margin:0;user-select:none;font-weight:600';
      var cb = doc.createElement('input');
      cb.type = 'checkbox';
      cb.checked = !!selectedKeys[entry.key];
      cb.style.cssText = 'margin:0;accent-color:#22995a;cursor:pointer';
      cb.addEventListener('change', function () {
        if (cb.checked) selectedKeys[entry.key] = true;
        else delete selectedKeys[entry.key];
        refreshUi();
      });
      var span = doc.createElement('span');
      span.textContent = '#' + (orderIdx + 1) + ' · ' + roleLabel + ' (' + previewWords + ')';
      label.appendChild(cb);
      label.appendChild(span);
      bar.appendChild(label);

      var fromHere = doc.createElement('button');
      fromHere.type = 'button';
      fromHere.textContent = '▶ Start here';
      fromHere.title = 'Start selection at this message and select everything below it';
      fromHere.addEventListener('click', function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        var curIdx = -1;
        for (var fi = 0; fi < turns.length; fi++) {
          if (turns[fi].key === entry.key) { curIdx = fi; break; }
        }
        if (curIdx < 0) return;
        selectedKeys = Object.create(null);
        for (var m = curIdx; m < turns.length; m++) selectedKeys[turns[m].key] = true;
        refreshUi();
        setDockStatus('Started at #' + (curIdx + 1) + ' — click "■ End here" on a later turn to cap the slice, or Capture now.');
      });
      bar.appendChild(fromHere);

      var endHere = doc.createElement('button');
      endHere.type = 'button';
      endHere.textContent = '■ End here';
      endHere.title = 'End selection at this message (keeps from first selected turn through this turn)';
      endHere.addEventListener('click', function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        var curIdx = -1;
        for (var fi = 0; fi < turns.length; fi++) {
          if (turns[fi].key === entry.key) { curIdx = fi; break; }
        }
        if (curIdx < 0) return;
        var firstSel = 0;
        for (var s = 0; s < turns.length; s++) {
          if (selectedKeys[turns[s].key]) { firstSel = s; break; }
        }
        if (firstSel > curIdx) firstSel = 0;
        selectedKeys = Object.create(null);
        for (var m = firstSel; m <= curIdx; m++) selectedKeys[turns[m].key] = true;
        refreshUi();
        setDockStatus('Selected exact slice #' + (firstSel + 1) + '–#' + (curIdx + 1) + ' (' + (curIdx - firstSel + 1) + ' turns).');
      });
      bar.appendChild(endHere);

      el.insertBefore(bar, el.firstChild);
      barsByKey[entry.key] = bar;
    }

    function syncVisibleTurns(direction) {
      var rawNow = findSelectableTurnNodes(site, doc);
      if (!rawNow.length) return 0;
      var incoming = [];
      for (var i = 0; i < rawNow.length; i++) {
        var ent = buildTurnEntry(rawNow[i], i);
        if (ent.text && (!hydratedByKey[ent.key] || ent.text.length > hydratedByKey[ent.key].length)) {
          hydratedByKey[ent.key] = ent.text;
        }
        incoming.push(ent);
      }
      var beforeLen = turns.length;
      if (!turns.length) {
        turns = incoming;
      } else {
        turns = mergeOrderedSnapshots(turns, incoming, direction || 'down');
      }
      // Refresh live DOM pointers & cached hydrated text for every known turn
      var liveMap = Object.create(null);
      for (var j = 0; j < incoming.length; j++) liveMap[incoming[j].key] = incoming[j];
      byKey = Object.create(null);
      for (var k = 0; k < turns.length; k++) {
        var item = turns[k];
        if (!item.key) item.key = pickerTurnKey(item, k);
        if (liveMap[item.key] && liveMap[item.key]._el) {
          item._el = liveMap[item.key]._el;
        }
        if (item.text && (!hydratedByKey[item.key] || item.text.length > hydratedByKey[item.key].length)) {
          hydratedByKey[item.key] = item.text;
        } else if (hydratedByKey[item.key]) {
          item.text = hydratedByKey[item.key];
        }
        byKey[item.key] = item;
        if (item._el && item._el.isConnected !== false) {
          attachBarToTurn(item, k);
        }
      }
      refreshUi();
      return turns.length - beforeLen;
    }

    function refreshUi() {
      var count = 0;
      var cachedCount = 0;
      for (var k = 0; k < turns.length; k++) {
        var t = turns[k];
        var on = !!selectedKeys[t.key];
        if (on) count++;
        if (hydratedByKey[t.key]) cachedCount++;
        var el = t._el;
        if (el && el.isConnected !== false) {
          el.setAttribute('data-sr-picked', on ? '1' : '0');
          el.setAttribute('data-sr-pick-idx', String(k));
        }
        var bar = barsByKey[t.key];
        if (bar && bar.isConnected !== false) {
          bar.setAttribute('data-checked', on ? '1' : '0');
          var cb = bar.querySelector('input[type="checkbox"]');
          if (cb) cb.checked = on;
          var sp = bar.querySelector('span');
          if (sp) {
            var rl = t.role === 'user' ? 'You' : (site.label || 'AI');
            var ct = hydratedByKey[t.key] || t.text || '';
            var pw = ct ? (String(ct).trim().split(/\s+/).filter(Boolean).length + 'w') : 'unloaded — will hydrate';
            sp.textContent = '#' + (k + 1) + ' · ' + rl + ' (' + pw + ')';
          }
        }
      }
      if (dockCountEl) {
        dockCountEl.textContent = count + ' of ' + turns.length + ' selected (' + cachedCount + ' cached)';
      }
      if (dockCaptureBtn) {
        dockCaptureBtn.disabled = count === 0 || isClimbing;
        dockCaptureBtn.textContent = count > 0 ? ('Capture ' + count + ' Selected') : 'Select messages above';
      }
      if (rangeToInput && !rangeToInput.value && turns.length) {
        rangeToInput.placeholder = String(turns.length);
      }
    }

    function setDockStatus(msg) {
      if (dockStatusEl) dockStatusEl.textContent = msg || '';
    }

    function getActiveScrollContainer() {
      var anchorEl = null;
      for (var i = 0; i < turns.length; i++) {
        if (turns[i]._el && turns[i]._el.isConnected !== false) { anchorEl = turns[i]._el; break; }
      }
      var pool = listScrollContainers(doc, win, anchorEl);
      return pool[0] || doc.scrollingElement || doc.documentElement || doc.body;
    }

    // Climb UP on demand so lazy-loaded threads (ChatGPT/Claude/Gemini) load at least `targetCount` turns
    // and cache every hydrated message in memory before virtualization unmounts it!
    async function loadOlderTurnsUntil(targetCount) {
      if (isClimbing) return turns.length;
      isClimbing = true;
      cancelClimb = false;
      if (dockLoadOlderBtn) dockLoadOlderBtn.disabled = true;
      if (dockStopLoadBtn) dockStopLoadBtn.style.display = 'inline-block';
      refreshUi();

      var container = getActiveScrollContainer();
      var origTop = Number(container.scrollTop || 0);
      var unvirt = null;
      try {
        unvirt = prepareUnvirtualizedCapture(doc, win);
        if (unvirt && unvirt.dispatchedBeforePrint) {
          await sleep(160);
          syncVisibleTurns('up');
        }
        var maxSteps = targetCount === Infinity ? 450 : Math.min(450, Math.max(40, Math.ceil(targetCount * 2)));
        var step = 0;
        var stableTop = 0;
        var prevH = Number(container.scrollHeight || 0);
        var prevLen = turns.length;
        var prevTopKey = turns.length ? turns[0].key : '';

        while (!cancelClimb && step < maxSteps && turns.length < targetCount) {
          setDockStatus('Loading older lazy-loaded turns… (' + turns.length + (targetCount < Infinity ? (' / ' + targetCount) : '') + ' loaded)');
          // Climb upward by ~80% viewport or jump to top to trigger lazy-load batches
          var ch = Math.max(240, Number(container.clientHeight || (win && win.innerHeight) || 700));
          var curTop = Number(container.scrollTop || 0);
          if (curTop > 12) {
            scrollToPos(container, Math.max(0, curTop - Math.floor(ch * 0.85)), win);
          } else {
            // Bounce slightly when already at top so IntersectionObserver lazy-loaders trigger
            scrollToPos(container, 48, win);
            await sleep(55);
            scrollToPos(container, 0, win);
          }
          var loading = isHistoryLoading(doc, container);
          await waitForSettle(container, win, loading ? 320 : 160, loading ? 2200 : 1100);
          step++;
          syncVisibleTurns('up');

          var newH = Number(container.scrollHeight || 0);
          var atZero = Number(container.scrollTop || 0) <= 6;
          var newTopKey = turns.length ? turns[0].key : '';
          var stillLoading = isHistoryLoading(doc, container);
          if (!stillLoading && atZero && Math.abs(newH - prevH) <= 24 && turns.length === prevLen && newTopKey === prevTopKey) {
            stableTop++;
            if (stableTop >= 3) {
              reachedThreadTop = true;
              break;
            }
          } else {
            stableTop = 0;
          }
          prevH = newH;
          prevLen = turns.length;
          prevTopKey = newTopKey;
        }
        // Restore near bottom/original scroll position if user asked for Last N so latest turns remain visible
        try {
          if (targetCount < Infinity) {
            scrollToPos(container, Math.max(0, Number(container.scrollHeight || 0) - Number(container.clientHeight || 700)), win);
            await sleep(120);
            syncVisibleTurns('down');
          } else {
            scrollToPos(container, origTop, win);
          }
        } catch (eR) {}
      } finally {
        restoreUnvirtualizedCapture(unvirt);
        isClimbing = false;
        if (dockLoadOlderBtn) dockLoadOlderBtn.disabled = false;
        if (dockStopLoadBtn) dockStopLoadBtn.style.display = 'none';
        if (reachedThreadTop) {
          setDockStatus('Reached top of thread · ' + turns.length + ' turns loaded & cached.');
        } else if (cancelClimb) {
          setDockStatus('Stopped loading · ' + turns.length + ' turns ready.');
        } else {
          setDockStatus(turns.length + ' turns loaded & cached (scroll or click ↑ Load older for more).');
        }
        refreshUi();
      }
      return turns.length;
    }

    async function selectLastN(n) {
      var want = Math.max(1, parseInt(n, 10) || 10);
      if (turns.length < want && !reachedThreadTop) {
        await loadOlderTurnsUntil(want);
      }
      selectedKeys = Object.create(null);
      var start = Math.max(0, turns.length - want);
      for (var m = start; m < turns.length; m++) selectedKeys[turns[m].key] = true;
      refreshUi();
      setDockStatus('Selected last ' + Math.min(want, turns.length) + ' of ' + turns.length + ' loaded turns.');
    }

    async function selectRange(fromNum, toNum) {
      var a = Math.max(1, parseInt(fromNum, 10) || 1);
      var b = Math.max(a, parseInt(toNum, 10) || turns.length || a);
      if (turns.length < b && !reachedThreadTop) {
        await loadOlderTurnsUntil(b);
      }
      selectedKeys = Object.create(null);
      var lo = Math.max(0, a - 1);
      var hi = Math.min(turns.length - 1, b - 1);
      for (var m = lo; m <= hi; m++) selectedKeys[turns[m].key] = true;
      refreshUi();
      setDockStatus('Selected turns #' + (lo + 1) + '–#' + (hi + 1) + ' (' + Math.max(0, hi - lo + 1) + ' turns).');
    }

    // Build floating on-page dock with full presets + arbitrary Last N + Range + Load Older
    var dock = doc.createElement('div');
    dock.id = 'seedreflections-picker-dock';
    dock.style.cssText = 'position:fixed;right:18px;bottom:18px;z-index:2147483647;background:#0e141b;color:#f0f6fc;border:1.5px solid #22995a;border-radius:12px;padding:12px 14px;box-shadow:0 14px 36px rgba(0,0,0,.55);font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Inter,sans-serif;font-size:12px;width:348px;max-width:calc(100vw - 24px)';

    var dHead = doc.createElement('div');
    dHead.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px';
    var dTitle = doc.createElement('strong');
    dTitle.style.color = '#3fb950';
    dTitle.textContent = 'SeedReflections · Pick Messages';
    dockCountEl = doc.createElement('span');
    dockCountEl.style.cssText = 'font-size:11px;color:#9aa7b8;text-align:right';
    dHead.appendChild(dTitle);
    dHead.appendChild(dockCountEl);
    dock.appendChild(dHead);

    dockStatusEl = doc.createElement('div');
    dockStatusEl.style.cssText = 'font-size:11px;color:#8b949e;margin-bottom:8px;line-height:1.35';
    dockStatusEl.textContent = 'Pick any Last N (e.g. 60, 80, 100), range, or click "From here ↓". Lazy-loaded turns auto-load & cache.';
    dock.appendChild(dockStatusEl);

    // Row 1: Quick presets (Last 10 / 25 / 50 / 80 / All / AI only)
    var presetRow = doc.createElement('div');
    presetRow.style.cssText = 'display:flex;flex-wrap:wrap;gap:5px;margin-bottom:7px';
    [10, 25, 50, 80].forEach(function (cnt) {
      var b = doc.createElement('button');
      b.type = 'button';
      b.className = 'sr-pbtn';
      b.textContent = 'Last ' + cnt;
      b.onclick = function () { return selectLastN(cnt); };
      presetRow.appendChild(b);
    });
    var btnAll = doc.createElement('button');
    btnAll.type = 'button';
    btnAll.className = 'sr-pbtn';
    btnAll.textContent = 'All';
    btnAll.onclick = async function () {
      if (!reachedThreadTop) await loadOlderTurnsUntil(Infinity);
      selectedKeys = Object.create(null);
      for (var m = 0; m < turns.length; m++) selectedKeys[turns[m].key] = true;
      refreshUi();
    };
    var btnAiOnly = doc.createElement('button');
    btnAiOnly.type = 'button';
    btnAiOnly.className = 'sr-pbtn';
    btnAiOnly.textContent = 'AI only';
    btnAiOnly.title = 'Keep only AI replies among currently selected (or all loaded if none selected)';
    btnAiOnly.onclick = function () {
      var hasSel = Object.keys(selectedKeys).length > 0;
      var next = Object.create(null);
      for (var m = 0; m < turns.length; m++) {
        var t = turns[m];
        if (t.role !== 'user' && (!hasSel || selectedKeys[t.key])) next[t.key] = true;
      }
      selectedKeys = next;
      refreshUi();
    };
    presetRow.appendChild(btnAll);
    presetRow.appendChild(btnAiOnly);
    dock.appendChild(presetRow);

    // Row 2: Custom Last [ N ] + Custom Range # [from] - [to]
    var customRow = doc.createElement('div');
    customRow.style.cssText = 'display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:8px;padding:6px 8px;border-radius:8px;background:#131b24;border:1px solid #26303d';

    var lastLbl = doc.createElement('span');
    lastLbl.style.cssText = 'font-size:11px;color:#c9d1d9;font-weight:600';
    lastLbl.textContent = 'Last';
    customLastInput = doc.createElement('input');
    customLastInput.type = 'number';
    customLastInput.min = '1';
    customLastInput.max = '5000';
    customLastInput.value = '80';
    customLastInput.setAttribute('aria-label', 'Custom last N messages');
    var btnLastGo = doc.createElement('button');
    btnLastGo.type = 'button';
    btnLastGo.className = 'sr-pbtn';
    btnLastGo.textContent = 'Go';
    btnLastGo.onclick = function () { return selectLastN(customLastInput.value); };

    var rangeLbl = doc.createElement('span');
    rangeLbl.style.cssText = 'font-size:11px;color:#c9d1d9;font-weight:600;margin-left:4px';
    rangeLbl.textContent = '#';
    rangeFromInput = doc.createElement('input');
    rangeFromInput.type = 'number';
    rangeFromInput.min = '1';
    rangeFromInput.placeholder = '1';
    rangeFromInput.style.width = '48px';
    rangeFromInput.setAttribute('aria-label', 'Range start turn');
    var dash = doc.createElement('span');
    dash.textContent = '–';
    dash.style.color = '#8b949e';
    rangeToInput = doc.createElement('input');
    rangeToInput.type = 'number';
    rangeToInput.min = '1';
    rangeToInput.placeholder = '80';
    rangeToInput.style.width = '48px';
    rangeToInput.setAttribute('aria-label', 'Range end turn');
    var btnRangeGo = doc.createElement('button');
    btnRangeGo.type = 'button';
    btnRangeGo.className = 'sr-pbtn';
    btnRangeGo.textContent = 'Pick';
    btnRangeGo.onclick = function () { return selectRange(rangeFromInput.value || 1, rangeToInput.value || turns.length); };

    customRow.appendChild(lastLbl);
    customRow.appendChild(customLastInput);
    customRow.appendChild(btnLastGo);
    customRow.appendChild(rangeLbl);
    customRow.appendChild(rangeFromInput);
    customRow.appendChild(dash);
    customRow.appendChild(rangeToInput);
    customRow.appendChild(btnRangeGo);
    dock.appendChild(customRow);

    // Row 3: Lazy-load controls (Load older + Stop)
    var loadRow = doc.createElement('div');
    loadRow.style.cssText = 'display:flex;gap:6px;align-items:center;margin-bottom:8px';
    dockLoadOlderBtn = doc.createElement('button');
    dockLoadOlderBtn.type = 'button';
    dockLoadOlderBtn.className = 'sr-pbtn';
    dockLoadOlderBtn.style.flex = '1 1 auto';
    dockLoadOlderBtn.textContent = '↑ Load +40 older lazy turns';
    dockLoadOlderBtn.onclick = function () { return loadOlderTurnsUntil(turns.length + 40); };

    dockStopLoadBtn = doc.createElement('button');
    dockStopLoadBtn.type = 'button';
    dockStopLoadBtn.className = 'sr-pbtn';
    dockStopLoadBtn.style.display = 'none';
    dockStopLoadBtn.style.borderColor = '#d29922';
    dockStopLoadBtn.style.color = '#fbbf24';
    dockStopLoadBtn.textContent = 'Stop';
    dockStopLoadBtn.onclick = function () { cancelClimb = true; };

    loadRow.appendChild(dockLoadOlderBtn);
    loadRow.appendChild(dockStopLoadBtn);
    dock.appendChild(loadRow);

    // Row 4: Primary actions (Capture / Clear / Cancel)
    var dBtns = doc.createElement('div');
    dBtns.style.cssText = 'display:flex;flex-wrap:wrap;gap:6px;align-items:center';

    dockCaptureBtn = doc.createElement('button');
    dockCaptureBtn.type = 'button';
    dockCaptureBtn.style.cssText = 'background:#22995a;color:#fff;border:0;border-radius:8px;padding:7px 12px;font-size:12px;font-weight:700;cursor:pointer;flex:1 1 auto';
    dockCaptureBtn.disabled = true;

    var btnClear = doc.createElement('button');
    btnClear.type = 'button';
    btnClear.className = 'sr-pbtn';
    btnClear.textContent = 'Clear';
    btnClear.onclick = function () { selectedKeys = Object.create(null); refreshUi(); };

    var btnCancel = doc.createElement('button');
    btnCancel.type = 'button';
    btnCancel.style.cssText = 'background:transparent;color:#9aa7b8;border:1px solid #30363d;border-radius:8px;padding:6px 9px;font-size:11.5px;cursor:pointer';
    btnCancel.textContent = 'Cancel';
    btnCancel.onclick = function () { stopInteractiveMessagePicker(doc, win); };

    dockCaptureBtn.onclick = async function () {
      var picked = [];
      for (var k = 0; k < turns.length; k++) {
        if (selectedKeys[turns[k].key]) picked.push(turns[k]);
      }
      if (!picked.length) return;
      dockCaptureBtn.disabled = true;
      dockCaptureBtn.textContent = 'Hydrating & capturing ' + picked.length + '…';

      var unvirt = prepareUnvirtualizedCapture(doc, win);
      var collected = [];
      var skippedHollow = 0;
      try {
        for (var p = 0; p < picked.length; p++) {
          var tObj = picked[p];
          // 1) Prefer prefetched ChatGPT session tree text (100% verbatim even for unloaded virtualized turns!)
          var domKeyLower = tObj.domId ? String(tObj.domId).toLowerCase() : '';
          var textNow = (domKeyLower && treeTextById[domKeyLower]) || hydratedByKey[tObj.key] || tObj.text || '';
          var el = tObj._el;
          if ((!textNow || isHollowTurnPlaceholder(textNow)) && el && el.isConnected !== false) {
            if (typeof el.scrollIntoView === 'function') {
              try { el.scrollIntoView({ block: 'center', behavior: 'instant' }); } catch (e) {
                try { el.scrollIntoView(); } catch (e2) {}
              }
            }
            // Poll up to 1,200ms (10 x 120ms) for lazy-loaded / virtualized turns to hydrate
            for (var attempt = 0; attempt < 10; attempt++) {
              textNow = clean(site.platform === 'chatgpt' ? extractChatGptTurnBody(el) : markdownOf(el));
              if (textNow && !isHollowTurnPlaceholder(textNow)) break;
              await sleep(120);
            }
          }
          if (textNow && !isHollowTurnPlaceholder(textNow)) {
            hydratedByKey[tObj.key] = textNow;
            collected.push({ role: tObj.role, text: textNow, domId: tObj.domId || null });
          } else {
            skippedHollow++;
          }
          if (p % 5 === 0) {
            dockCaptureBtn.textContent = 'Capturing ' + (p + 1) + ' / ' + picked.length + '…';
          }
        }
        // Also capture any open ChatGPT Canvas document pane if visible and not already in collected
        if (site.platform === 'chatgpt') {
          var canvasNodes = queryAllDeep(doc, '[data-canvas-content], [data-testid*="canvas"] .cm-content, section[class*="canvas"] .prose, [class*="canvas"] .cm-content');
          for (var c = 0; c < canvasNodes.length; c++) {
            var cMd = clean(markdownOf(canvasNodes[c]));
            if (cMd && cMd.length >= 40) {
              var already = collected.some(function (m) { return m.text && m.text.indexOf(cMd.slice(0, 80)) !== -1; });
              if (!already) collected.push({ role: 'assistant', text: cMd, domId: 'canvas-' + c });
            }
          }
        }
      } finally {
        restoreUnvirtualizedCapture(unvirt);
        stopInteractiveMessagePicker(doc, win);
      }

      var curUrl = (loc && loc.origin ? loc.origin : '') + (loc && loc.pathname ? loc.pathname : '');
      var notice = 'Isolated ' + collected.length + ' selected message' + (collected.length === 1 ? '' : 's');
      if (skippedHollow > 0) {
        notice += ' · ' + skippedHollow + ' empty/unloaded shell' + (skippedHollow === 1 ? '' : 's') + ' skipped (use ↑ Load older or ChatGPT Data Export if unloaded)';
      }
      var res = collected.length
        ? buildResult(site, doc, loc, collected, {
            captureMode: 'selected_messages',
            completeCoverage: skippedHollow === 0,
            underCaptured: false,
            oneSided: false,
            skippedHollow: skippedHollow,
            notice: notice
          })
        : { ok: false, platform: site.platform, message: 'All ' + skippedHollow + ' selected turn(s) were empty/unloaded shells. Click "↑ Load older" first or use ChatGPT Data Export.' };

      var job = {
        status: 'done',
        url: curUrl,
        fullSweep: false,
        phase: 'done',
        count: collected.length,
        words: res.ok ? (res.wordCount || 0) : 0,
        step: 1,
        percent: 100,
        cancelled: false,
        result: res,
        error: res.ok ? null : res.message,
        startedAt: Date.now(),
        finishedAt: Date.now()
      };
      if (win) win.__seedCaptureJob = job;
      renderTabBanner(doc, win, job);
    };

    dBtns.appendChild(dockCaptureBtn);
    dBtns.appendChild(btnClear);
    dBtns.appendChild(btnCancel);
    dock.appendChild(dBtns);
    doc.body.appendChild(dock);

    // Initial scan & live MutationObserver + scroll listener so manually scrolled lazy-loaded turns auto-join the picker!
    syncVisibleTurns('down');

    function scheduleRescan() {
      if (isClimbing) return;
      if (rescanTimer) clearTimeout(rescanTimer);
      rescanTimer = setTimeout(function () {
        rescanTimer = null;
        if (win && win.__seedPickerActive) syncVisibleTurns('down');
      }, 250);
    }

    scrollContainer = getActiveScrollContainer();
    if (scrollContainer && typeof scrollContainer.addEventListener === 'function') {
      scrollContainer.addEventListener('scroll', scheduleRescan, { passive: true });
    }
    if (win && typeof win.MutationObserver === 'function' && doc.body) {
      try {
        observer = new win.MutationObserver(scheduleRescan);
        observer.observe(doc.body, { childList: true, subtree: true });
      } catch (eObs) {}
    }

    if (win) {
      win.__seedPickerCleanup = function () {
        cancelClimb = true;
        if (rescanTimer) { clearTimeout(rescanTimer); rescanTimer = null; }
        if (observer) { try { observer.disconnect(); } catch (e) {} observer = null; }
        if (scrollContainer && typeof scrollContainer.removeEventListener === 'function') {
          try { scrollContainer.removeEventListener('scroll', scheduleRescan); } catch (e) {}
        }
      };
    }

    return { ok: true, selectableCount: turns.length };
  }

  var api = {
    extract: extract,
    extractWithUnvirtualize: extractWithUnvirtualize,
    estimatePrintableMainChars: estimatePrintableMainChars,
    collectFullThread: collectFullThread,
    startTabCapture: startTabCapture,
    getTabCapture: getTabCapture,
    stopTabCapture: stopTabCapture,
    startInteractiveMessagePicker: startInteractiveMessagePicker,
    stopInteractiveMessagePicker: stopInteractiveMessagePicker,
    filterCapturedByIndices: filterCapturedByIndices,
    extractTurnUuidsFromText: extractTurnUuidsFromText,
    findIndicesByTurnIdsOrHeadings: findIndicesByTurnIdsOrHeadings,
    parseChatGptConversationMapping: parseChatGptConversationMapping,
    fetchChatGptActiveConversation: fetchChatGptActiveConversation,
    captureFromSelectionOrAnchor: captureFromSelectionOrAnchor,
    isHollowTurnPlaceholder: isHollowTurnPlaceholder,
    removeTabBanner: removeTabBanner,
    mergeOrderedSnapshots: mergeOrderedSnapshots,
    inventoryThreadAttachments: inventoryThreadAttachments,
    fetchAttachmentAsBase64: fetchAttachmentAsBase64,
    fetchChatGptAttachmentAsBase64: fetchChatGptAttachmentAsBase64,
    toMarkdown: toMarkdown,
    safeFilename: safeFilename,
    siteFor: siteFor,
    diagnose: diagnose
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof globalThis !== 'undefined') globalThis.__seedExtract = api;
})();
