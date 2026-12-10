/* Full-page Markdown & Clean Print/PDF Preview tab for SeedReflections Capture (MV3 CSP-safe, pure DOM APIs). */
(function () {
  var E = globalThis.__seedExtract;
  var S = globalThis.__seedSend;
  var currentCapture = null;
  var currentMarkdown = '';
  var currentMode = 'markdown';
  var pairedCreds = null;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function setStatus(msg, isErr) {
    var box = document.getElementById('status-msg');
    if (!box) return;
    box.textContent = msg || '';
    box.className = isErr ? 'status-msg err' : 'status-msg';
  }

  function formatBytes(chars) {
    var kb = Math.max(1, Math.round(Number(chars || 0) / 1024));
    return kb >= 1024 ? (kb / 1024).toFixed(1) + ' MB' : kb + ' KB';
  }

  function renderMarkdownBlocks(container, text) {
    var lines = String(text || '').replace(/\r\n/g, '\n').split('\n');
    var i = 0;
    while (i < lines.length) {
      var line = lines[i];
      if (!line.trim()) { i++; continue; }

      var fence = line.match(/^(`{3,})(.*)$/);
      if (fence) {
        var delim = fence[1];
        var codeLines = [];
        i++;
        while (i < lines.length && lines[i].indexOf(delim) !== 0) {
          codeLines.push(lines[i]);
          i++;
        }
        if (i < lines.length) i++;
        var pre = el('pre');
        pre.appendChild(el('code', null, codeLines.join('\n')));
        container.appendChild(pre);
        continue;
      }

      if (line.trim().charAt(0) === '|' && i + 1 < lines.length && /^\s*\|?\s*[-:]+/.test(lines[i + 1])) {
        var table = el('table');
        var parseRow = function (rowStr) {
          return rowStr.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(function (c) { return c.trim(); });
        };
        var thead = el('thead');
        var htr = el('tr');
        parseRow(line).forEach(function (h) { htr.appendChild(el('th', null, h)); });
        thead.appendChild(htr);
        table.appendChild(thead);
        i += 2;
        var tbody = el('tbody');
        while (i < lines.length && lines[i].trim().charAt(0) === '|') {
          var tr = el('tr');
          parseRow(lines[i]).forEach(function (c) { tr.appendChild(el('td', null, c)); });
          tbody.appendChild(tr);
          i++;
        }
        table.appendChild(tbody);
        container.appendChild(table);
        continue;
      }

      var hm = line.match(/^(#{1,4})\s+(.+)$/);
      if (hm) {
        container.appendChild(el('h' + hm[1].length, null, hm[2].trim()));
        i++;
        continue;
      }

      if (/^\s*>\s?/.test(line)) {
        var qLines = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          qLines.push(lines[i].replace(/^\s*>\s?/, ''));
          i++;
        }
        container.appendChild(el('blockquote', null, qLines.join('\n')));
        continue;
      }

      var isUl = /^\s*[-*]\s+/.test(line);
      var isOl = /^\s*\d+\.\s+/.test(line);
      if (isUl || isOl) {
        var list = el(isOl ? 'ol' : 'ul');
        while (i < lines.length && (isUl ? /^\s*[-*]\s+/.test(lines[i]) : /^\s*\d+\.\s+/.test(lines[i]))) {
          list.appendChild(el('li', null, lines[i].replace(isUl ? /^\s*[-*]\s+/ : /^\s*\d+\.\s+/, '')));
          i++;
        }
        container.appendChild(list);
        continue;
      }

      var para = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^(`{3,})/.test(lines[i]) &&
        !/^(#{1,4})\s+/.test(lines[i]) &&
        !/^\s*>\s?/.test(lines[i]) &&
        !/^\s*[-*]\s+/.test(lines[i]) &&
        !/^\s*\d+\.\s+/.test(lines[i]) &&
        !(lines[i].trim().charAt(0) === '|' && i + 1 < lines.length && /^\s*\|?\s*[-:]+/.test(lines[i + 1]))
      ) {
        para.push(lines[i]);
        i++;
      }
      if (para.length) container.appendChild(el('p', null, para.join('\n')));
    }
  }

  function updateTabs() {
    var mdTab = document.getElementById('tab-markdown');
    var rdTab = document.getElementById('tab-reader');
    if (mdTab) {
      mdTab.className = currentMode === 'markdown' ? 'active' : '';
      mdTab.setAttribute('aria-selected', currentMode === 'markdown' ? 'true' : 'false');
    }
    if (rdTab) {
      rdTab.className = currentMode === 'reader' ? 'active' : '';
      rdTab.setAttribute('aria-selected', currentMode === 'reader' ? 'true' : 'false');
    }
  }

  function render() {
    updateTabs();
    var root = document.getElementById('root');
    var warnEl = document.getElementById('warn-banner');
    while (root.firstChild) root.removeChild(root.firstChild);

    if (!currentCapture || !currentCapture.messages || !currentCapture.messages.length) {
      if (warnEl) warnEl.hidden = true;
      root.appendChild(el('div', 'empty', 'No captured conversation found to preview. Return to your AI chat tab and run SeedReflections Capture first.'));
      return;
    }

    var cap = currentCapture;
    var label = cap.platformLabel || cap.platform || 'AI Chat';
    var title = cap.title || 'Untitled Conversation';
    document.title = title + ' — SeedReflections ' + (currentMode === 'markdown' ? 'Markdown' : 'Print');

    var uCount = 0, aCount = 0;
    cap.messages.forEach(function (m) { if (m.role === 'user') uCount++; else aCount++; });
    var oneSided = !!(cap.oneSided || (cap.messages.length >= 2 && (uCount === 0 || aCount === 0)));
    if (warnEl) {
      if (oneSided) {
        warnEl.textContent = '⚠ Incomplete capture: only ' + uCount + ' your / ' + aCount + ' ' + label + ' messages were detected. Use Copy layout report in the extension popup or Print / Save page as PDF on the chat tab.';
        warnEl.hidden = false;
      } else {
        warnEl.hidden = true;
      }
    }

    var article = el('article', 'doc');
    var head = el('header', 'doc-head');
    head.appendChild(el('h1', null, title));
    var words = cap.wordCount != null ? Number(cap.wordCount).toLocaleString() + ' words' : '';
    var metaParts = [
      'Source: ' + label,
      cap.messages.length + ' messages (' + uCount + ' You · ' + aCount + ' ' + label + ')',
      words,
      formatBytes(currentMarkdown.length) + ' Markdown'
    ].filter(Boolean);
    if (cap.url) metaParts.push(cap.url);
    head.appendChild(el('p', 'meta', metaParts.join(' · ')));
    article.appendChild(head);

    if (currentMode === 'markdown') {
      article.appendChild(el('pre', 'md-view', currentMarkdown));
    } else {
      cap.messages.forEach(function (m, idx) {
        var isUser = m.role === 'user';
        var sec = el('section', 'turn ' + (isUser ? 'turn-user' : 'turn-assistant'));
        sec.appendChild(el('div', 'speaker', (isUser ? 'You' : label) + ' · #' + (idx + 1)));
        var body = el('div', 'turn-body');
        renderMarkdownBlocks(body, m.text);
        sec.appendChild(body);
        article.appendChild(sec);
      });
    }
    root.appendChild(article);
  }

  document.getElementById('tab-markdown').addEventListener('click', function () {
    currentMode = 'markdown';
    render();
  });

  document.getElementById('tab-reader').addEventListener('click', function () {
    currentMode = 'reader';
    render();
  });

  document.getElementById('btn-copy-md').addEventListener('click', async function () {
    if (!currentMarkdown) return;
    try {
      await navigator.clipboard.writeText(currentMarkdown);
      setStatus('Copied full Markdown (' + Number((currentCapture && currentCapture.wordCount) || 0).toLocaleString() + ' words · ' + formatBytes(currentMarkdown.length) + ') to clipboard.');
    } catch (e) {
      setStatus('Could not copy automatically — select the text below and press Ctrl+C.', true);
    }
  });

  document.getElementById('btn-download-md').addEventListener('click', function () {
    if (!currentMarkdown || !currentCapture) return;
    try {
      var filename = E ? E.safeFilename(currentCapture.title, currentCapture.platform) : 'conversation.md';
      var blob = new Blob([currentMarkdown], { type: 'text/markdown;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
      setStatus('Downloaded ' + filename + ' (SeedBridge also auto-detects saved AI .md files in Downloads).');
    } catch (e) {
      setStatus('Could not create Markdown download.', true);
    }
  });

  document.getElementById('btn-save-sr').addEventListener('click', async function () {
    if (!currentCapture || !pairedCreds || !S) return;
    var btn = document.getElementById('btn-save-sr');
    btn.disabled = true;
    btn.textContent = 'Saving…';
    setStatus('Saving to ' + pairedCreds.server + '…');
    try {
      var res = await S.send(pairedCreds.server, pairedCreds.token, currentCapture);
      var cnt = res.message_count || currentCapture.messages.length;
      btn.textContent = '✓ Saved (' + cnt + ' msgs)';
      setStatus('Saved ' + cnt + ' messages (' + Number(currentCapture.wordCount || 0).toLocaleString() + ' words) to ' + pairedCreds.server + '!');
    } catch (e) {
      btn.textContent = 'Save to SeedReflections';
      setStatus((e && e.message) || 'Could not save to SeedReflections.', true);
    }
    btn.disabled = false;
  });

  document.getElementById('btn-print').addEventListener('click', function () {
    if (currentMode !== 'reader') {
      currentMode = 'reader';
      render();
    }
    setTimeout(function () { window.print(); }, 100);
  });

  document.getElementById('btn-close').addEventListener('click', function () { window.close(); });

  var params = new URLSearchParams(location.search || '');
  var requestedMode = (params.get('mode') || 'print').toLowerCase();
  currentMode = requestedMode === 'markdown' ? 'markdown' : 'reader';

  chrome.storage.local.get(['printCapture', 'lastCapture', 'server', 'token'], function (saved) {
    currentCapture = (saved && saved.printCapture) || (saved && saved.lastCapture && saved.lastCapture.result) || null;
    currentMarkdown = (currentCapture && E) ? E.toMarkdown(currentCapture) : '';
    if (saved && saved.server && saved.token) {
      pairedCreds = { server: saved.server, token: saved.token };
      var saveBtn = document.getElementById('btn-save-sr');
      if (saveBtn) saveBtn.hidden = false;
      var copyBtn = document.getElementById('btn-copy-md');
      if (copyBtn) copyBtn.className = '';
    }
    render();
    if (requestedMode === 'print' && currentCapture && currentCapture.messages && currentCapture.messages.length) {
      setTimeout(function () { window.print(); }, 250);
    }
  });
})();
