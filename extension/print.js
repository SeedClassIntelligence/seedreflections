/* Renders a clean, zero-footer printable view of a captured conversation using safe DOM APIs only. */
(function () {
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function renderMarkdownBlocks(container, text) {
    var lines = String(text || '').replace(/\r\n/g, '\n').split('\n');
    var i = 0;
    while (i < lines.length) {
      var line = lines[i];
      if (!line.trim()) { i++; continue; }

      // Fenced code block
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
        var code = el('code', null, codeLines.join('\n'));
        pre.appendChild(code);
        container.appendChild(pre);
        continue;
      }

      // Markdown table
      if (line.trim().charAt(0) === '|' && i + 1 < lines.length && /^\s*\|?\s*[-:]+/.test(lines[i + 1])) {
        var table = el('table');
        var parseRow = function (rowStr) {
          return rowStr.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(function (c) { return c.trim(); });
        };
        var headers = parseRow(line);
        var thead = el('thead');
        var htr = el('tr');
        headers.forEach(function (h) { htr.appendChild(el('th', null, h)); });
        thead.appendChild(htr);
        table.appendChild(thead);
        i += 2;
        var tbody = el('tbody');
        while (i < lines.length && lines[i].trim().charAt(0) === '|') {
          var cells = parseRow(lines[i]);
          var tr = el('tr');
          cells.forEach(function (c) { tr.appendChild(el('td', null, c)); });
          tbody.appendChild(tr);
          i++;
        }
        table.appendChild(tbody);
        container.appendChild(table);
        continue;
      }

      // Heading
      var hm = line.match(/^(#{1,4})\s+(.+)$/);
      if (hm) {
        container.appendChild(el('h' + hm[1].length, null, hm[2].trim()));
        i++;
        continue;
      }

      // Blockquote
      if (/^\s*>\s?/.test(line)) {
        var qLines = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          qLines.push(lines[i].replace(/^\s*>\s?/, ''));
          i++;
        }
        container.appendChild(el('blockquote', null, qLines.join('\n')));
        continue;
      }

      // Unordered / ordered list
      var isUl = /^\s*[-*]\s+/.test(line);
      var isOl = /^\s*\d+\.\s+/.test(line);
      if (isUl || isOl) {
        var list = el(isOl ? 'ol' : 'ul');
        while (i < lines.length && (isUl ? /^\s*[-*]\s+/.test(lines[i]) : /^\s*\d+\.\s+/.test(lines[i]))) {
          var itemText = lines[i].replace(isUl ? /^\s*[-*]\s+/ : /^\s*\d+\.\s+/, '');
          list.appendChild(el('li', null, itemText));
          i++;
        }
        container.appendChild(list);
        continue;
      }

      // Paragraph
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

  function render(captured) {
    var root = document.getElementById('root');
    while (root.firstChild) root.removeChild(root.firstChild);
    if (!captured || !captured.messages || !captured.messages.length) {
      root.appendChild(el('div', 'empty', 'No captured conversation found to print. Return to your AI chat tab and run SeedReflections Capture first.'));
      return;
    }

    var label = captured.platformLabel || captured.platform || 'AI Chat';
    var title = captured.title || 'Untitled Conversation';
    document.title = title + ' — SeedReflections Print';

    var article = el('article', 'doc');
    var head = el('header', 'doc-head');
    head.appendChild(el('h1', null, title));
    var words = captured.wordCount != null ? Number(captured.wordCount).toLocaleString() + ' words' : '';
    var metaParts = [
      'Source: ' + label,
      captured.messages.length + ' messages' + (words ? ' (' + words + ')' : ''),
      'Captured: ' + new Date().toLocaleString()
    ];
    if (captured.url) metaParts.push(captured.url);
    head.appendChild(el('p', 'meta', metaParts.join(' · ')));
    article.appendChild(head);

    captured.messages.forEach(function (m, idx) {
      var isUser = m.role === 'user';
      var sec = el('section', 'turn ' + (isUser ? 'turn-user' : 'turn-assistant'));
      sec.appendChild(el('div', 'speaker', (isUser ? 'You' : label) + ' · #' + (idx + 1)));
      var body = el('div', 'turn-body');
      renderMarkdownBlocks(body, m.text);
      sec.appendChild(body);
      article.appendChild(sec);
    });

    root.appendChild(article);
  }

  document.getElementById('btn-print').addEventListener('click', function () { window.print(); });
  document.getElementById('btn-close').addEventListener('click', function () { window.close(); });

  chrome.storage.local.get(['printCapture', 'lastCapture'], function (saved) {
    var cap = (saved && saved.printCapture) || (saved && saved.lastCapture && saved.lastCapture.result) || null;
    render(cap);
    if (cap && cap.messages && cap.messages.length) {
      setTimeout(function () { window.print(); }, 250);
    }
  });
})();
