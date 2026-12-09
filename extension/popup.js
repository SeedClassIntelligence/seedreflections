(function () {
  var S = globalThis.__seedSend;
  var E = globalThis.__seedExtract;
  var $ = function (id) { return document.getElementById(id); };
  var captured = null;
  var isPaired = false;

  function setStatus(msg) { $('status').textContent = msg || ''; }
  function setError(msg) { $('error').textContent = msg || ''; }
  function show(id, on) { $(id).hidden = !on; }
  function originPattern(server) { var u = new URL(server); return u.protocol + '//' + u.hostname + '/*'; }
  function store() { return chrome.storage.local; }

  async function load() {
    var saved = await store().get(['server', 'token']);
    isPaired = !!(saved.server && saved.token);
    show('pair', !isPaired);
    show('capture', isPaired);
    show('send', isPaired);
    if (isPaired) $('paired-to').textContent = 'Connected to ' + saved.server;
  }

  function setReadingBusy(busy) {
    ['read', 'read-quick', 'read-local'].forEach(function (id) {
      var btn = $(id);
      if (btn) btn.disabled = !!busy;
    });
  }

  async function readCurrentTab(fullSweep) {
    setError('');
    setStatus(fullSweep ? 'Walking full thread top-to-bottom to capture lazy-loaded & virtualized messages… keep this popup open.' : 'Reading loaded messages…');
    show('preview', false);
    show('diag-box', false);
    captured = null;
    setReadingBusy(true);
    try {
      var tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      var tab = tabs[0]; if (!tab) throw new Error('No active tab.');
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['lib/extract.js'] });
      var run;
      if (fullSweep) {
        run = await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          func: function () { return globalThis.__seedExtract.collectFullThread(document, location, window); }
        });
      } else {
        run = await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          func: function () { return globalThis.__seedExtract.extract(document, location); }
        });
      }
      var result = run && run[0] && run[0].result;
      if (!result || !result.ok) {
        setStatus('');
        setError((result && result.message) || 'This page could not be read.');
        if (result && result.platform) show('diag-box', true);
        return;
      }
      captured = result;
      var words = result.wordCount != null ? ' · ' + result.wordCount.toLocaleString() + ' words' : '';
      $('p-title').textContent = result.title;
      $('p-meta').textContent = result.messages.length + ' messages' + words + ' · ' + (result.platformLabel || result.platform);
      var covEl = $('p-coverage');
      if (result.captureMode === 'full_thread') {
        var badge = (result.reachedTop && result.reachedBottom ? '✓ 100% top-to-bottom sweep' : '⚠ Partial sweep');
        if (result.extraLoaded > 0) badge += ' (+' + result.extraLoaded + ' recovered)';
        covEl.textContent = badge;
        show('p-coverage', true);
      } else {
        show('p-coverage', false);
      }
      $('p-first').textContent = result.messages[0].text.slice(0, 220);
      $('p-notice').textContent = result.notice;
      show('send', isPaired);
      show('preview', true);
      setStatus(result.captureMode === 'full_thread' ? 'Full thread ready (' + result.messages.length + ' messages).' : 'Snapshot ready.');
    } catch (e) {
      setStatus('');
      setError('This page could not be read. Open a supported conversation (ChatGPT, Claude, Gemini, DeepSeek, Perplexity, or Grok) and try again.');
    } finally {
      setReadingBusy(false);
    }
  }

  $('pair-form').addEventListener('submit', async function (event) {
    event.preventDefault(); setError(''); setStatus('');
    var token = $('token').value.trim(), server;
    try { server = S.normalizeServer($('server').value); } catch (e) { setError(e.message); return; }
    var host = new URL(server).hostname;
    if (host !== 'seedreflections.com' && host !== 'localhost' && host !== '127.0.0.1') {
      setError('Use https://seedreflections.com (hosted) or http://127.0.0.1:8476 (Private Local).');
      return;
    }
    try {
      var granted = await chrome.permissions.request({ origins: [originPattern(server)] });   // must come straight from the click
      if (!granted) { setError('Chrome permission to reach your SeedReflections address was not granted.'); return; }
      await S.ping(server, token);
      await store().set({ server: server, token: token });
      $('token').value = ''; setStatus('Connected.'); await load();
    } catch (e) { setError(e.message || 'Could not connect.'); }
  });

  $('read').addEventListener('click', function () { readCurrentTab(true); });
  $('read-local').addEventListener('click', function () { readCurrentTab(true); });
  $('read-quick').addEventListener('click', function () { readCurrentTab(false); });

  $('copy-md').addEventListener('click', async function () {
    if (!captured) return;
    setError('');
    try {
      var md = E.toMarkdown(captured);
      await navigator.clipboard.writeText(md);
      var words = captured.wordCount != null ? captured.wordCount.toLocaleString() + ' words' : captured.messages.length + ' messages';
      setStatus('Copied clean Markdown (' + words + ') to clipboard.');
    } catch (e) {
      setError('Could not copy Markdown to clipboard.');
    }
  });

  $('download-md').addEventListener('click', function () {
    if (!captured) return;
    setError('');
    try {
      var md = E.toMarkdown(captured);
      var filename = E.safeFilename(captured.title, captured.platform);
      var blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
      setStatus('Downloaded ' + filename);
    } catch (e) {
      setError('Could not create Markdown download.');
    }
  });

  $('diag').addEventListener('click', async function () {
    try {
      var tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      var run = await chrome.scripting.executeScript({ target: { tabId: tabs[0].id }, func: function () { return globalThis.__seedExtract.diagnose(document, location); } });
      await navigator.clipboard.writeText(run[0].result); setStatus('Copied. Paste it into your message.');
    } catch (e) { setError('Could not copy the report.'); }
  });

  $('send').addEventListener('click', async function () {
    if (!captured) return;
    var button = $('send'); button.disabled = true; setError(''); setStatus('Saving…');
    try {
      var saved = await store().get(['server', 'token']);
      var result = await S.send(saved.server, saved.token, captured);
      setStatus('Saved ' + (result.message_count || captured.messages.length) + ' messages. Open SeedReflections to review them.');
    } catch (e) { setStatus(''); setError(e.message || 'Could not save.'); }
    button.disabled = false;
  });

  $('disconnect').addEventListener('click', async function () {
    var saved = await store().get(['server']);
    await store().remove(['server', 'token']);
    try { if (saved.server) await chrome.permissions.remove({ origins: [originPattern(saved.server)] }); } catch (e) {}
    captured = null; show('preview', false); setStatus('Disconnected.'); await load();
  });

  load();
})();
