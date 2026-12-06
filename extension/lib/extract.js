/* Reads the conversation that is open in the current tab as clean, lossless Markdown.
   Nothing here runs unless the person clicks the extension button: it is injected on demand,
   never declared as an always-on script. It only reads the page DOM. It does not click,
   scroll, type or call any network API. */
(function () {
  var SITES = [
    { platform: 'chatgpt', label: 'ChatGPT', hosts: ['chatgpt.com', 'chat.openai.com'], idPattern: /\/c\/([0-9a-zA-Z-]{8,})/, titleSuffix: /\s*[|\-–]\s*ChatGPT\s*$/i, genericTitle: /^ChatGPT$/i },
    { platform: 'claude', label: 'Claude', hosts: ['claude.ai'], idPattern: /\/chat\/([0-9a-zA-Z-]{8,})/, titleSuffix: /\s*[|\-–]\s*Claude\s*$/i, genericTitle: /^Claude$/i },
    { platform: 'gemini', label: 'Gemini', hosts: ['gemini.google.com'], idPattern: /\/app\/([0-9a-zA-Z_-]{6,})/, titleSuffix: /\s*[|\-–]\s*Gemini\s*$/i, genericTitle: /^(Google )?Gemini$/i },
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
  var CHROME_TAGS = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, TEMPLATE: 1, SVG: 1, BUTTON: 1, TEXTAREA: 1, INPUT: 1, SELECT: 1, CANVAS: 1, AUDIO: 1, VIDEO: 1 };
  var CHROME_LABELS = /^(copy|copy code|copied!?|edit|retry|regenerate|read aloud|good response|bad response|share|export|switch model|like|dislike|more actions|sources|cite)$/i;

  function isSkippedNode(el) {
    if (!el || el.nodeType !== 1) return false;
    var tag = el.tagName.toUpperCase();
    if (CHROME_TAGS[tag]) return true;
    if (el.getAttribute) {
      if (el.getAttribute('aria-hidden') === 'true') return true;
      var role = (el.getAttribute('role') || '').toLowerCase();
      if (role === 'toolbar' || role === 'menubar' || role === 'tooltip') return true;
      var testId = (el.getAttribute('data-testid') || '').toLowerCase();
      if (/copy|action-bar|turn-action|feedback|citation-pill/.test(testId)) return true;
      var cls = typeof el.className === 'string' ? el.className : '';
      if (/\bsr-only\b|\bvisually-hidden\b/.test(cls)) return true;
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
    var nodes = el.childNodes || [];
    for (var i = 0; i < nodes.length; i++) {
      out += serializeNode(nodes[i], ctx || {});
    }
    return out;
  }

  function markdownOf(el) {
    if (!el) return '';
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

  // Each reader returns [{role, text}] in page order.
  var READERS = {
    chatgpt: function (doc) {
      var out = [];
      doc.querySelectorAll('[data-message-author-role]').forEach(function (el) {
        var role = el.getAttribute('data-message-author-role');
        if (role === 'user' || role === 'assistant') out.push({ role: role, text: markdownOf(el) });
      });
      return out;
    },
    claude: function (doc) {
      var out = [];
      var user = '[data-testid="user-message"]';
      var assistant = '.font-claude-response, .font-claude-message, [data-testid="assistant-message"]';
      doc.querySelectorAll(user + ', ' + assistant).forEach(function (el) {
        if (el.parentElement && el.parentElement.closest(assistant)) return;          // skip nested matches
        out.push({ role: el.matches(user) ? 'user' : 'assistant', text: markdownOf(el) });
      });
      return out;
    },
    gemini: function (doc) {
      var out = [];
      doc.querySelectorAll('user-query, model-response').forEach(function (el) {
        var isUser = el.tagName.toLowerCase() === 'user-query';
        var body = isUser ? (el.querySelector('.query-text') || el) : (el.querySelector('message-content, .model-response-text') || el);
        out.push({ role: isUser ? 'user' : 'assistant', text: markdownOf(body) });
      });
      return out;
    },
    deepseek: function (doc) {
      var out = [];
      var nodes = doc.querySelectorAll('[data-um-id], .ds-markdown, [class*="fbb737a4"]');
      nodes.forEach(function (el) {
        if (el.parentElement && el.parentElement.closest('.ds-markdown')) return;
        var isAssistant = el.classList && el.classList.contains('ds-markdown');
        out.push({ role: isAssistant ? 'assistant' : 'user', text: markdownOf(el) });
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
        out.push({ role: isUser ? 'user' : 'assistant', text: markdownOf(el) });
      });
      return out;
    },
    grok: function (doc) {
      var out = [];
      doc.querySelectorAll('[data-testid="message-bubble"], .message-bubble').forEach(function (el, idx) {
        var cls = (typeof el.className === 'string' ? el.className : '') + ' ' + (el.getAttribute('data-author') || '');
        var isUser = /user|human/i.test(cls) || (!/assistant|grok|model/i.test(cls) && idx % 2 === 0);
        out.push({ role: isUser ? 'user' : 'assistant', text: markdownOf(el) });
      });
      return out;
    }
  };

  function extract(doc, loc) {
    var site = siteFor(loc.hostname);
    if (!site) return { ok: false, reason: 'unsupported_site', message: 'This page is not a supported conversation page. Open a ChatGPT, Claude, Gemini, DeepSeek, Perplexity, or Grok thread and try again.' };
    var found = READERS[site.platform](doc).filter(function (m) { return m.text; });
    if (!found.length) {
      return { ok: false, reason: 'no_messages', platform: site.platform,
        message: 'No messages were found on this page. Open a conversation first. If one is open, the site may have changed its layout; use that service’s export instead.' };
    }
    var idMatch = loc.pathname.match(site.idPattern);
    var title = clean(doc.title || '').replace(site.titleSuffix, '');
    if (!title || site.genericTitle.test(title)) title = found[0].text.replace(/\s+/g, ' ').slice(0, 80);
    return {
      ok: true, platform: site.platform, platformLabel: site.label || site.platform, title: title,
      sourceId: idMatch ? idMatch[1] : null, url: loc.origin + loc.pathname,
      messages: found,
      wordCount: wordCountOf(found),
      charCount: charCountOf(found),
      notice: 'Only the messages currently loaded on this page are included. Scroll to the top of very long threads first if earlier turns were lazy-loaded.'
    };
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
      '- **Messages:** ' + captured.messages.length + ' (' + words.toLocaleString() + ' words)',
      ''
    ];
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
    var all = Array.prototype.slice.call(doc.querySelectorAll('*'));
    var probes = ['[data-message-author-role]', '[data-testid="user-message"]', '.font-claude-response', '.font-claude-message',
      '[data-testid="assistant-message"]', 'user-query', 'model-response', 'message-content', '.ds-markdown', '[data-testid="answer-content"]'];
    var report = {
      host: loc.hostname, supported: !!siteFor(loc.hostname),
      readerProbes: probes.map(function (q) { return q + ' => ' + doc.querySelectorAll(q).length; }),
      customElements: tally(all.map(function (e) { return e.tagName.toLowerCase(); }).filter(function (t) { return t.indexOf('-') !== -1; }), 25),
      dataTestIds: tally(all.map(function (e) { return e.getAttribute('data-testid'); }).filter(Boolean), 30),
      authorRoles: tally(all.map(function (e) { return e.getAttribute('data-message-author-role'); }).filter(Boolean), 10),
      fontClasses: tally(all.reduce(function (a, e) { (e.className && e.className.split ? e.className.split(/\s+/) : []).forEach(function (c) { if (/^font-/.test(c)) a.push(c); }); return a; }, []), 15)
    };
    return JSON.stringify(report, null, 2);
  }

  var api = { extract: extract, toMarkdown: toMarkdown, safeFilename: safeFilename, siteFor: siteFor, diagnose: diagnose };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof globalThis !== 'undefined') globalThis.__seedExtract = api;
})();
