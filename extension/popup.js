(function () {
  var S = globalThis.__seedSend;
  var E = globalThis.__seedExtract;
  var $ = function (id) { return document.getElementById(id); };
  var captured = null;
  var selectedIndices = null;
  var isPaired = false;
  var pollTimer = null;
  var capturePollTimer = null;
  var activeCaptureTabId = null;

  function setStatus(msg) { $('status').textContent = msg || ''; }
  function setError(msg) { $('error').textContent = msg || ''; }
  function show(id, on) { var el = $(id); if (el) el.hidden = !on; }
  function originPattern(server) { var u = new URL(server); return u.protocol + '//' + u.hostname + '/*'; }
  function store() { return chrome.storage.local; }

  function stopPolling() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  function stopCapturePolling() {
    if (capturePollTimer) { clearInterval(capturePollTimer); capturePollTimer = null; }
  }

  function countRoles(messages) {
    var user = 0, assistant = 0;
    for (var i = 0; i < (messages || []).length; i++) {
      if (messages[i].role === 'user') user++; else assistant++;
    }
    return { user: user, assistant: assistant };
  }

  function getActiveCapture() {
    if (!captured || !captured.messages || !captured.messages.length) return null;
    if (!selectedIndices || selectedIndices.length === captured.messages.length) return captured;
    if (!selectedIndices.length) return null;
    return E.filterCapturedByIndices(captured, selectedIndices);
  }

  function updateSelectionSummaryUi() {
    if (!captured || !captured.messages) return;
    var total = captured.messages.length;
    var count = selectedIndices ? selectedIndices.length : total;
    var sumEl = $('msg-select-summary');
    if (sumEl) {
      sumEl.textContent = count === total
        ? ('Select / isolate messages (All ' + total + ' selected)')
        : ('Select / isolate messages (' + count + ' of ' + total + ' selected)');
    }
    var active = getActiveCapture();
    var sendBtn = $('send');
    if (sendBtn) {
      sendBtn.disabled = !active;
      sendBtn.textContent = !active
        ? 'Select at least 1 message'
        : (count === total ? 'Save to SeedReflections' : ('Save ' + count + ' Selected to SeedReflections'));
    }
    ['copy-md', 'download-md', 'open-md', 'print-md'].forEach(function (id) {
      var b = $(id);
      if (b) b.disabled = !active;
    });
    if (active) {
      var roles = countRoles(active.messages);
      var label = active.platformLabel || active.platform;
      var words = active.wordCount != null ? ' · ' + active.wordCount.toLocaleString() + ' words' : '';
      var approxPages = (active.wordCount != null && active.wordCount >= 1000)
        ? ' (~' + Math.max(1, Math.round(active.wordCount / 350)) + ' pages)'
        : '';
      $('p-meta').textContent = active.messages.length + (count < total ? (' of ' + total) : '') + ' messages (' + roles.user + ' you · ' + roles.assistant + ' ' + label + ')' + words + approxPages;
      var filesEl = $('p-files');
      if (filesEl) {
        var attList = Array.isArray(active.attachments) ? active.attachments : [];
        if (attList.length > 0) {
          var acc = attList.filter(function (a) { return !!a.accessible; }).length;
          var refOnly = attList.length - acc;
          filesEl.textContent = '📎 ' + attList.length + ' file' + (attList.length === 1 ? '' : 's') + ' found · ' + acc + ' auto-downloadable' + (refOnly > 0 ? (' · ' + refOnly + ' reference-only') : '');
          filesEl.hidden = false;
        } else {
          filesEl.textContent = '';
          filesEl.hidden = true;
        }
      }
    }
  }

  function renderMessageSelector(result) {
    var listEl = $('msg-select-list');
    var boxEl = $('msg-select-box');
    if (!listEl || !boxEl || !result || !result.messages) return;
    selectedIndices = [];
    for (var i = 0; i < result.messages.length; i++) selectedIndices.push(i);
    while (listEl.firstChild) listEl.removeChild(listEl.firstChild);
    var label = result.platformLabel || result.platform || 'AI';
    for (var j = 0; j < result.messages.length; j++) {
      (function (idx, msg) {
        var row = document.createElement('label');
        row.className = 'msg-select-row';
        var cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = true;
        cb.dataset.msgIdx = String(idx);
        cb.addEventListener('change', function () {
          var next = [];
          var cbs = listEl.querySelectorAll('input[type="checkbox"]');
          for (var c = 0; c < cbs.length; c++) {
            if (cbs[c].checked) next.push(parseInt(cbs[c].dataset.msgIdx, 10));
          }
          selectedIndices = next;
          updateSelectionSummaryUi();
        });
        var textWrap = document.createElement('span');
        textWrap.className = 'msg-select-row-text';
        var tag = document.createElement('span');
        tag.className = 'msg-select-row-tag';
        var wc = String(msg.text || '').trim().split(/\s+/).filter(Boolean).length;
        tag.textContent = '#' + (idx + 1) + ' ' + (msg.role === 'user' ? 'You' : label) + ' (' + wc + 'w):';
        textWrap.appendChild(tag);
        var cleanPreview = String(msg.text || '').replace(/\s+/g, ' ').trim().slice(0, 90);
        textWrap.appendChild(document.createTextNode(cleanPreview));
        row.appendChild(cb);
        row.appendChild(textWrap);
        listEl.appendChild(row);
      })(j, result.messages[j]);
    }
    boxEl.hidden = result.messages.length <= 1;
    updateSelectionSummaryUi();
  }

  function applySelectionPreset(mode, argA, argB) {
    var listEl = $('msg-select-list');
    if (!listEl || !captured || !captured.messages) return;
    var total = captured.messages.length;
    var cbs = listEl.querySelectorAll('input[type="checkbox"]');
    var next = [];
    var lastN = 0;
    if (mode === 'last10') lastN = 10;
    else if (mode === 'last20') lastN = 20;
    else if (mode === 'last25') lastN = 25;
    else if (mode === 'last50') lastN = 50;
    else if (mode === 'last80') lastN = 80;
    else if (mode === 'last100') lastN = 100;
    else if (mode === 'lastN') lastN = Math.max(1, parseInt(argA, 10) || 10);

    var rangeLo = -1, rangeHi = -1;
    if (mode === 'range') {
      var a = Math.max(1, parseInt(argA, 10) || 1);
      var b = Math.max(a, parseInt(argB, 10) || total);
      rangeLo = Math.max(0, a - 1);
      rangeHi = Math.min(total - 1, b - 1);
    }

    for (var i = 0; i < cbs.length; i++) {
      var idx = parseInt(cbs[i].dataset.msgIdx, 10);
      var msg = captured.messages[idx];
      var on = false;
      if (mode === 'all') on = true;
      else if (lastN > 0) on = idx >= Math.max(0, total - lastN);
      else if (mode === 'range') on = idx >= rangeLo && idx <= rangeHi;
      else if (mode === 'ai') on = !!(msg && msg.role !== 'user');
      else if (mode === 'none') on = false;
      cbs[i].checked = on;
      if (on) next.push(idx);
    }
    selectedIndices = next;
    updateSelectionSummaryUi();
  }

  function filterMessageSelectorRows(query) {
    var listEl = $('msg-select-list');
    if (!listEl || !captured || !captured.messages) return;
    var q = String(query || '').trim().toLowerCase();
    var rows = listEl.querySelectorAll('.msg-select-row');
    for (var i = 0; i < rows.length; i++) {
      var cb = rows[i].querySelector('input[type="checkbox"]');
      var idx = cb ? parseInt(cb.dataset.msgIdx, 10) : i;
      var msg = captured.messages[idx];
      var hay = ('#' + (idx + 1) + ' ' + String((msg && msg.text) || '')).toLowerCase();
      rows[i].style.display = (!q || hay.indexOf(q) !== -1) ? '' : 'none';
    }
  }

  function renderCaptured(result, extraNotice) {
    captured = result;
    var roles = countRoles(result.messages);
    var label = result.platformLabel || result.platform;
    var words = result.wordCount != null ? ' · ' + result.wordCount.toLocaleString() + ' words' : '';
    var approxPages = (result.wordCount != null && result.wordCount >= 1000)
      ? ' (~' + Math.max(1, Math.round(result.wordCount / 350)) + ' pages)'
      : '';
    var roleText = ' (' + roles.user + ' you · ' + roles.assistant + ' ' + label + ')';
    var oneSided = !!(result.oneSided || (result.messages.length >= 2 && (roles.user === 0 || roles.assistant === 0)));
    var underCaptured = !!result.underCaptured;
    $('p-title').textContent = result.title;
    $('p-meta').textContent = result.messages.length + ' messages' + roleText + words + approxPages;
    var covEl = $('p-coverage');
    if (result.captureMode === 'full_thread' || oneSided || underCaptured) {
      var badge;
      var warn = false;
      if (oneSided) {
        warn = true;
        badge = '⚠ Incomplete: ' + (roles.assistant === 0 ? '0 ' + label + ' replies read' : '0 user prompts read');
      } else if (underCaptured) {
        warn = true;
        badge = '⚠ Incomplete (~' + Math.round((result.coverageRatio || 0) * 100) + '% of printable page text)';
      } else if (result.completeCoverage && result.reachedTop && result.reachedBottom && !result.cancelled) {
        badge = '✓ 100% top-to-bottom sweep';
        if (result.extraLoaded > 0) badge += ' (+' + result.extraLoaded + ' recovered)';
      } else if (result.cancelled) {
        warn = true;
        badge = 'Stopped early';
      } else {
        warn = true;
        badge = '⚠ Partial sweep';
        if (result.extraLoaded > 0) badge += ' (+' + result.extraLoaded + ' recovered)';
      }
      covEl.textContent = badge;
      covEl.className = warn ? 'coverage-pill warn' : 'coverage-pill';
      show('p-coverage', true);
    } else {
      covEl.className = 'coverage-pill';
      show('p-coverage', false);
    }
    var filesEl = $('p-files');
    if (filesEl) {
      var attList = Array.isArray(result.attachments) ? result.attachments : [];
      if (attList.length > 0) {
        var acc = attList.filter(function (a) { return !!a.accessible; }).length;
        var refOnly = attList.length - acc;
        filesEl.textContent = '📎 ' + attList.length + ' file' + (attList.length === 1 ? '' : 's') + ' found · ' + acc + ' auto-downloadable' + (refOnly > 0 ? (' · ' + refOnly + ' reference-only') : '');
        filesEl.hidden = false;
      } else {
        filesEl.textContent = '';
        filesEl.hidden = true;
      }
    }
    if ($('p-file-failures')) $('p-file-failures').hidden = true;
    if (oneSided || underCaptured) show('diag-box', true);
    var firstText = String(result.messages[0].text || '');
    var totalWordsStr = result.wordCount != null ? Number(result.wordCount).toLocaleString() + ' words' : result.messages.length + ' messages';
    if ($('p-preview-label')) {
      $('p-preview-label').textContent = 'Snippet of message 1 of ' + result.messages.length + ' — all ' + totalWordsStr + ' captured (click Open Markdown View to read all):';
    }
    $('p-first').textContent = firstText.length > 220 ? (firstText.slice(0, 220) + '…') : firstText;
    $('p-notice').textContent = extraNotice ? (extraNotice + ' · ' + result.notice) : result.notice;
    if ($('send')) {
      $('send').textContent = 'Save to SeedReflections';
      $('send').disabled = false;
    }
    renderMessageSelector(result);
    show('open-sr', false);
    show('send', isPaired);
    show('preview', true);
    show('sweep-banner', false);
    setReadingBusy(false);
    setStatus(oneSided
      ? 'Warning: Only one side of this chat was read. Click "Copy layout report" or use Print / Save page as PDF.'
      : underCaptured
        ? 'Warning: Only part of the printable thread was read (~' + Math.round((result.coverageRatio || 0) * 100) + '%). Click "Copy layout report" or re-run Capture full thread.'
        : (result.captureMode === 'full_thread' ? 'Full thread ready (' + result.messages.length + ' messages).' : 'Snapshot ready.'));
  }

  async function saveLastCapture(result) {
    try {
      // Clear legacy duplicate printCapture key first so massive 500+ page threads stay well within chrome.storage.local quota
      await store().remove(['printCapture']);
      await store().set({ lastCapture: { result: result, savedAt: Date.now() } });
      return true;
    } catch (e) {
      return false;
    }
  }

  async function syncTabCaptureState() {
    var tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    var tab = tabs && tabs[0];
    var tabUrl = (tab && tab.url) ? tab.url.split('#')[0].split('?')[0] : '';

    if (tab && tab.id && tab.url && /^https?:\/\//i.test(tab.url)) {
      try {
        var check = await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          func: function () {
            if (!globalThis.__seedExtract || !globalThis.__seedExtract.getTabCapture) return null;
            return globalThis.__seedExtract.getTabCapture(window);
          }
        });
        var job = check && check[0] && check[0].result;
        if (job && job.status === 'running') {
          activeCaptureTabId = tab.id;
          setReadingBusy(true);
          show('preview', false);
          show('sweep-banner', true);
          $('sweep-title').textContent = 'Sweeping full thread… (' + (job.count || 0) + ' messages · ' + Number(job.words || 0).toLocaleString() + ' words)';
          $('sweep-detail').textContent = 'Stay on this tab until capture completes. Progress keeps running even if this popup closes.';
          startCapturePolling(tab.id);
          return true;
        }
        if (job && job.status === 'done' && job.result && job.result.ok) {
          await saveLastCapture(job.result);
          renderCaptured(job.result);
          try {
            await chrome.scripting.executeScript({
              target: { tabId: tab.id },
              func: function () { if (globalThis.__seedExtract && globalThis.__seedExtract.removeTabBanner) globalThis.__seedExtract.removeTabBanner(document); }
            });
          } catch (e) {}
          return true;
        }
      } catch (e) {}
    }

    // Restore last captured thread from extension storage so clicking off the popup never loses work
    var saved = await store().get(['lastCapture']);
    if (saved.lastCapture && saved.lastCapture.result && saved.lastCapture.result.ok) {
      var ageMs = Date.now() - Number(saved.lastCapture.savedAt || 0);
      if (ageMs < 6 * 60 * 60 * 1000) {
        var sameTab = tabUrl && saved.lastCapture.result.url && tabUrl.indexOf(saved.lastCapture.result.url) === 0;
        renderCaptured(saved.lastCapture.result, sameTab ? '' : 'Restored from your last captured tab');
        return true;
      }
    }
    return false;
  }

  function startCapturePolling(tabId) {
    stopCapturePolling();
    capturePollTimer = setInterval(async function () {
      try {
        var check = await chrome.scripting.executeScript({
          target: { tabId: tabId },
          func: function () {
            if (!globalThis.__seedExtract || !globalThis.__seedExtract.getTabCapture) return null;
            return globalThis.__seedExtract.getTabCapture(window);
          }
        });
        var job = check && check[0] && check[0].result;
        if (!job) {
          stopCapturePolling();
          show('sweep-banner', false);
          setReadingBusy(false);
          return;
        }
        if (job.status === 'running') {
          var pctStr = (job.phase === 'sweeping' && job.percent > 0) ? (' ' + job.percent + '%') : '';
          var prefix = job.phase === 'loading_older'
            ? 'Waiting for older messages… '
            : (job.phase === 'unvirtualizing' ? 'Expanding virtualized turns… ' : 'Sweeping full thread' + pctStr + '… ');
          $('sweep-title').textContent = prefix + '(' + (job.count || 0) + ' messages · ' + Number(job.words || 0).toLocaleString() + ' words)';
          return;
        }
        stopCapturePolling();
        show('sweep-banner', false);
        setReadingBusy(false);
        if (job.status === 'done' && job.result && job.result.ok) {
          await saveLastCapture(job.result);
          renderCaptured(job.result);
          try {
            await chrome.scripting.executeScript({
              target: { tabId: tabId },
              func: function () { if (globalThis.__seedExtract && globalThis.__seedExtract.removeTabBanner) globalThis.__seedExtract.removeTabBanner(document); }
            });
          } catch (e) {}
        } else {
          setStatus('');
          setError((job.result && job.result.message) || job.error || 'This page could not be read.');
          if (job.result && job.result.platform) show('diag-box', true);
        }
      } catch (e) {
        stopCapturePolling();
        show('sweep-banner', false);
        setReadingBusy(false);
        setError('Capture stopped because the tab changed or closed. Stay on the conversation tab until capture finishes.');
      }
    }, 450);
  }

  async function checkPendingPair(pending) {
    if (!pending || !pending.code || !pending.poll_secret || !pending.server) return false;
    if (pending.expires_at && Date.now() > pending.expires_at) {
      await store().remove(['pendingPair']);
      show('pending-pair', false);
      stopPolling();
      return false;
    }
    try {
      var res = await S.pollPair(pending.server, pending.code, pending.poll_secret);
      if (res && res.status === 'approved' && res.token) {
        stopPolling();
        await store().set({ server: pending.server, token: res.token });
        await store().remove(['pendingPair']);
        show('pending-pair', false);
        setStatus('Connected to ' + pending.server + '!');
        await load();
        return true;
      }
    } catch (e) {
      if (String(e.message || '').toLowerCase().indexOf('expired') !== -1 || String(e.message || '').toLowerCase().indexOf('invalid') !== -1) {
        stopPolling();
        await store().remove(['pendingPair']);
        show('pending-pair', false);
      }
    }
    return false;
  }

  async function load() {
    var saved = await store().get(['server', 'token', 'pendingPair']);
    isPaired = !!(saved.server && saved.token);
    show('pair', !isPaired);
    show('capture', isPaired);
    show('send', isPaired);
    if (isPaired) {
      stopPolling();
      show('pending-pair', false);
      $('paired-to').textContent = 'Connected to ' + saved.server;
      await syncTabCaptureState();
      return;
    }
    if (saved.pendingPair) {
      var done = await checkPendingPair(saved.pendingPair);
      if (!done && saved.pendingPair.code) {
        $('pair-code-display').textContent = saved.pendingPair.code;
        show('pending-pair', true);
        stopPolling();
        pollTimer = setInterval(function () { checkPendingPair(saved.pendingPair); }, 2500);
      }
    } else {
      show('pending-pair', false);
    }
    await syncTabCaptureState();
  }

  function setReadingBusy(busy) {
    ['read', 'read-quick', 'read-local', 'pick-page', 'pick-local', 'capture-from-sel', 'capture-from-sel-local', 'loc-extract-btn'].forEach(function (id) {
      var btn = $(id);
      if (btn) btn.disabled = !!busy;
    });
  }

  async function prefetchChatGptConversationInMainWorld(tabId, tabUrl) {
    try {
      if (!tabId || !tabUrl) return null;
      var u;
      try { u = new URL(tabUrl); } catch (e) { return null; }
      var host = String(u.hostname || '').toLowerCase();
      if (host !== 'chatgpt.com' && host !== 'chat.openai.com' && !host.endsWith('.chatgpt.com')) return null;
      var m = String(u.pathname || '').match(/\/c\/([0-9a-f-]{16,64})/i);
      if (!m || !m[1]) return null;
      var convId = m[1];

      var run = await chrome.scripting.executeScript({
        target: { tabId: tabId },
        world: 'MAIN',
        args: [convId],
        func: async function (cid) {
          function readCookie(name) {
            try {
              var raw = String(document.cookie || '');
              var parts = raw.split(';');
              var prefix = name + '=';
              for (var i = 0; i < parts.length; i++) {
                var p = parts[i].trim();
                if (p.indexOf(prefix) === 0) return decodeURIComponent(p.slice(prefix.length));
              }
            } catch (e) {}
            return '';
          }
          var tried = [];
          try {
            var sessResp = await window.fetch('/api/auth/session', { credentials: 'include' });
            if (!sessResp || !sessResp.ok) {
              return { ok: false, diag: { step: 'main_auth_session', status: sessResp ? sessResp.status : 0 } };
            }
            var sessJson = await sessResp.json();
            var token = sessJson && sessJson.accessToken ? String(sessJson.accessToken) : '';
            if (!token) {
              return { ok: false, diag: { step: 'main_no_token' } };
            }

            var deviceId = readCookie('oai-device-id');
            var acctCookie = readCookie('_account');
            var candidates = [];
            function addCand(v) {
              var s = v ? String(v).trim() : '';
              if (s === 'personal') s = '';
              if (candidates.indexOf(s) === -1) candidates.push(s);
            }
            if (acctCookie) addCand(acctCookie);
            if (sessJson && sessJson.account && sessJson.account.id) addCand(sessJson.account.id);
            try {
              var lsAcct = window.localStorage && (window.localStorage.getItem('chatgpt-account-id') || window.localStorage.getItem('_account'));
              if (lsAcct) addCand(lsAcct);
            } catch (eLs) {}
            addCand('');

            async function tryAcct(acctId) {
              var headers = {
                Authorization: 'Bearer ' + token,
                Accept: 'application/json',
                'oai-language': (navigator && navigator.language) || 'en-US'
              };
              if (deviceId) headers['oai-device-id'] = deviceId;
              if (acctId) headers['ChatGPT-Account-Id'] = acctId;
              var resp = await window.fetch('/backend-api/conversation/' + encodeURIComponent(cid), {
                credentials: 'include',
                headers: headers
              });
              tried.push({ accountId: acctId || 'personal', status: resp ? resp.status : 0 });
              if (resp && resp.ok) {
                var data = await resp.json();
                if (data && data.mapping) {
                  return { ok: true, data: data, accountId: acctId || 'personal', diag: { step: 'main_ok', tried: tried } };
                }
              }
              return null;
            }

            for (var i = 0; i < candidates.length; i++) {
              var hit = await tryAcct(candidates[i]);
              if (hit) return hit;
            }

            // Discover Team/Business/Enterprise workspaces if personal/cookie attempt returned 403/404
            try {
              var ah = { Authorization: 'Bearer ' + token, Accept: 'application/json' };
              if (deviceId) ah['oai-device-id'] = deviceId;
              var aResp = await window.fetch('/backend-api/accounts/check/v4-2023-04-27', {
                credentials: 'include',
                headers: ah
              });
              if (aResp && aResp.ok) {
                var aJson = await aResp.json();
                var map = (aJson && aJson.accounts) || {};
                var keys = Object.keys(map);
                for (var k = 0; k < keys.length; k++) {
                  var aid = keys[k];
                  if (!aid || aid === 'default' || candidates.indexOf(aid) !== -1) continue;
                  candidates.push(aid);
                  var hit2 = await tryAcct(aid);
                  if (hit2) return hit2;
                }
              }
            } catch (eAcct) {}

            return { ok: false, diag: { step: 'main_conv_fetch', status: tried.length ? tried[tried.length - 1].status : 0, tried: tried } };
          } catch (e) {
            return { ok: false, diag: { step: 'main_exception', error: String((e && e.message) || e), tried: tried } };
          }
        }
      });
      return (run && run[0] && run[0].result) || null;
    } catch (e) {
      return { ok: false, diag: { step: 'main_world_exec_err', error: String((e && e.message) || e) } };
    }
  }

  async function runAnchoredCapture(opts) {
    setError('');
    setStatus(opts && (opts.turnIdsText || opts.startHeading)
      ? 'Locating and extracting matching turns…'
      : 'Capturing from your highlighted text downward…');
    setReadingBusy(true);
    try {
      var tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      var tab = tabs && tabs[0];
      if (!tab || !tab.id) throw new Error('No active tab.');
      var prefetched = await prefetchChatGptConversationInMainWorld(tab.id, tab.url);
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['lib/extract.js'] });
      var callOpts = Object.assign({}, opts || {}, { prefetchedChatGpt: prefetched });
      var run = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        args: [callOpts],
        func: function (o) {
          return globalThis.__seedExtract.captureFromSelectionOrAnchor(document, location, window, o);
        }
      });
      var res = run && run[0] && run[0].result;
      if (!res || !res.ok) {
        setStatus('');
        setError((res && res.message) || 'Could not locate matching messages on this tab.');
        setReadingBusy(false);
        return;
      }
      await saveLastCapture(res);
      renderCaptured(res);
    } catch (e) {
      setStatus('');
      setError((e && e.message) || 'Open a supported AI chat tab first.');
      setReadingBusy(false);
    }
  }

  async function launchOnPageMessagePicker() {
    setError('');
    setStatus('Opening on-page message selector…');
    try {
      var tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      var tab = tabs && tabs[0];
      if (!tab || !tab.id) throw new Error('No active tab.');
      var prefetched = await prefetchChatGptConversationInMainWorld(tab.id, tab.url);
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['lib/extract.js'] });
      var run = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        args: [prefetched],
        func: function (pre) { return globalThis.__seedExtract.startInteractiveMessagePicker(document, location, window, pre); }
      });
      var res = run && run[0] && run[0].result;
      if (!res || !res.ok) {
        setStatus('');
        setError((res && res.message) || 'Could not start message picker on this tab.');
        return;
      }
      window.close();
    } catch (e) {
      setStatus('');
      setError('Open a supported AI chat tab (ChatGPT, Claude, Gemini, Google AI Studio, DeepSeek, Perplexity, or Grok) first.');
    }
  }

  async function readCurrentTab(fullSweep) {
    setError('');
    setStatus(fullSweep ? 'Reading full thread… Stay on this tab until capture completes.' : 'Reading thread…');
    show('preview', false);
    show('diag-box', false);
    captured = null;
    setReadingBusy(true);
    try {
      var tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      var tab = tabs[0]; if (!tab) throw new Error('No active tab.');
      activeCaptureTabId = tab.id;
      var prefetched = await prefetchChatGptConversationInMainWorld(tab.id, tab.url);
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['lib/extract.js'] });
      if (fullSweep) {
        var started = await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          args: [prefetched],
          func: function (pre) { return globalThis.__seedExtract.startTabCapture(document, location, window, true, pre); }
        });
        var job = started && started[0] && started[0].result;
        if (!job) throw new Error('Could not start capture on this tab.');
        show('sweep-banner', true);
        $('sweep-title').textContent = 'Reading full thread… (' + (job.count || 0) + ' messages)';
        $('sweep-detail').textContent = 'Stay on this tab until capture completes. Progress keeps running even if this popup closes.';
        startCapturePolling(tab.id);
        return;
      }
      var run = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        args: [prefetched],
        func: async function (pre) {
          if (pre && pre.ok && globalThis.__seedExtract && globalThis.__seedExtract.fetchChatGptActiveConversation) {
            var direct = await globalThis.__seedExtract.fetchChatGptActiveConversation(document, location, window, pre);
            if (direct && direct.ok) return direct;
          }
          if (globalThis.__seedExtract && globalThis.__seedExtract.extractWithUnvirtualize) {
            return globalThis.__seedExtract.extractWithUnvirtualize(document, location, window);
          }
          return globalThis.__seedExtract.extract(document, location);
        }
      });
      var result = run && run[0] && run[0].result;
      if (!result || !result.ok) {
        setStatus('');
        setError((result && result.message) || 'This page could not be read.');
        if (result && result.platform) show('diag-box', true);
        setReadingBusy(false);
        return;
      }
      await saveLastCapture(result);
      renderCaptured(result);
    } catch (e) {
      setStatus('');
      setReadingBusy(false);
      show('sweep-banner', false);
      setError('This page could not be read. Open a supported conversation (ChatGPT, Claude, Gemini, Google AI Studio, DeepSeek, Perplexity, or Grok) and try again.');
    }
  }

  $('quick-connect').addEventListener('click', async function () {
    setError(''); setStatus('Starting 1-click browser pairing…');
    var server;
    try { server = S.normalizeServer(($('server') && $('server').value) || 'https://seedreflections.com'); } catch (e) { setError(e.message); return; }
    var host = new URL(server).hostname;
    if (host !== 'seedreflections.com' && host !== 'localhost' && host !== '127.0.0.1') {
      setError('Use https://seedreflections.com (hosted) or http://127.0.0.1:8476 (Private Local).');
      return;
    }
    try {
      var granted = await chrome.permissions.request({ origins: [originPattern(server)] });
      if (!granted) { setStatus(''); setError('Chrome permission to reach ' + server + ' was not granted.'); return; }
      var started = await S.startPair(server);
      var pending = {
        server: server,
        code: started.code,
        poll_secret: started.poll_secret,
        approve_url: started.approve_url,
        expires_at: Date.now() + ((started.expires_in || 600) * 1000)
      };
      await store().set({ pendingPair: pending });
      $('pair-code-display').textContent = pending.code;
      show('pending-pair', true);
      setStatus('Approve code ' + pending.code + ' in the SeedReflections tab that just opened.');
      stopPolling();
      pollTimer = setInterval(function () { checkPendingPair(pending); }, 2500);
      if (chrome.tabs && chrome.tabs.create) {
        chrome.tabs.create({ url: pending.approve_url });
      }
    } catch (e) {
      setStatus('');
      setError(e.message || 'Could not start 1-click pairing.');
    }
  });

  $('open-approve-tab').addEventListener('click', async function () {
    var saved = await store().get(['pendingPair']);
    if (!saved.pendingPair || !saved.pendingPair.approve_url) return;
    if (saved.pendingPair.expires_at && Date.now() > saved.pendingPair.expires_at) {
      stopPolling();
      await store().remove(['pendingPair']);
      show('pending-pair', false);
      setError('Pairing code expired. Click Connect to SeedReflections (1 click) again.');
      return;
    }
    if (chrome.tabs && chrome.tabs.create) {
      chrome.tabs.create({ url: saved.pendingPair.approve_url });
    }
  });

  $('cancel-pair').addEventListener('click', async function () {
    stopPolling();
    await store().remove(['pendingPair']);
    show('pending-pair', false);
    setStatus('Pairing cancelled.');
  });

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
  if ($('capture-from-sel')) $('capture-from-sel').addEventListener('click', function () { runAnchoredCapture({}); });
  if ($('capture-from-sel-local')) $('capture-from-sel-local').addEventListener('click', function () { runAnchoredCapture({}); });
  if ($('loc-extract-btn')) $('loc-extract-btn').addEventListener('click', function () {
    runAnchoredCapture({
      startHeading: $('loc-start-heading') ? $('loc-start-heading').value : '',
      endHeading: $('loc-end-heading') ? $('loc-end-heading').value : '',
      turnIdsText: $('loc-turn-ids') ? $('loc-turn-ids').value : '',
      aiOnly: !!($('loc-ai-only') && $('loc-ai-only').checked)
    });
  });
  if ($('pick-page')) $('pick-page').addEventListener('click', launchOnPageMessagePicker);
  if ($('pick-local')) $('pick-local').addEventListener('click', launchOnPageMessagePicker);
  if ($('sel-all')) $('sel-all').addEventListener('click', function () { applySelectionPreset('all'); });
  if ($('sel-last10')) $('sel-last10').addEventListener('click', function () { applySelectionPreset('last10'); });
  if ($('sel-last25')) $('sel-last25').addEventListener('click', function () { applySelectionPreset('last25'); });
  if ($('sel-last50')) $('sel-last50').addEventListener('click', function () { applySelectionPreset('last50'); });
  if ($('sel-last80')) $('sel-last80').addEventListener('click', function () { applySelectionPreset('last80'); });
  if ($('sel-last100')) $('sel-last100').addEventListener('click', function () { applySelectionPreset('last100'); });
  if ($('sel-ai')) $('sel-ai').addEventListener('click', function () { applySelectionPreset('ai'); });
  if ($('sel-none')) $('sel-none').addEventListener('click', function () { applySelectionPreset('none'); });
  if ($('sel-custom-n-go')) $('sel-custom-n-go').addEventListener('click', function () {
    applySelectionPreset('lastN', $('sel-custom-n') ? $('sel-custom-n').value : 80);
  });
  if ($('sel-range-go')) $('sel-range-go').addEventListener('click', function () {
    applySelectionPreset('range', $('sel-range-from') ? $('sel-range-from').value : 1, $('sel-range-to') ? $('sel-range-to').value : 80);
  });
  if ($('sel-filter-q')) $('sel-filter-q').addEventListener('input', function () {
    filterMessageSelectorRows(this.value);
  });

  async function printCurrentTabPage() {
    setError('');
    setStatus('Opening Chrome Print / Save as PDF dialog on this tab…');
    try {
      var tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      var tab = tabs && tabs[0];
      if (!tab || !tab.id) throw new Error('No active tab.');
      await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: function () {
          setTimeout(function () { window.print(); }, 60);
        }
      });
      window.close();
    } catch (e) {
      setStatus('');
      setError('Could not open Print on this page. Press Ctrl+P on the conversation tab to Save as PDF.');
    }
  }
  if ($('print-page')) $('print-page').addEventListener('click', printCurrentTabPage);
  if ($('print-page-local')) $('print-page-local').addEventListener('click', printCurrentTabPage);

  async function openPreviewTab(mode) {
    var active = getActiveCapture();
    if (!active) return;
    setError('');
    try {
      // Reuse single lastCapture storage slot (print.js reads lastCapture directly) so huge 500+ page threads never hit the 10 MB quota
      var stored = await saveLastCapture(active);
      if (!stored) {
        setError('This thread is larger than browser tab preview storage. Use Save to SeedReflections or Download .md directly — all ' + active.messages.length + ' messages are ready.');
        return;
      }
      chrome.tabs.create({ url: chrome.runtime.getURL('print.html?mode=' + encodeURIComponent(mode)) });
    } catch (e) {
      setError('Could not open preview tab.');
    }
  }
  if ($('open-md')) $('open-md').addEventListener('click', function () { openPreviewTab('markdown'); });
  if ($('print-md')) $('print-md').addEventListener('click', function () { openPreviewTab('print'); });

  $('copy-md').addEventListener('click', async function () {
    var active = getActiveCapture();
    if (!active) return;
    setError('');
    try {
      var md = E.toMarkdown(active);
      await navigator.clipboard.writeText(md);
      var words = active.wordCount != null ? active.wordCount.toLocaleString() + ' words' : active.messages.length + ' messages';
      setStatus('Copied clean Markdown (' + active.messages.length + ' messages · ' + words + ') to clipboard.');
    } catch (e) {
      setError('Could not copy Markdown to clipboard.');
    }
  });

  $('download-md').addEventListener('click', function () {
    var active = getActiveCapture();
    if (!active) return;
    setError('');
    try {
      var md = E.toMarkdown(active);
      var filename = E.safeFilename(active.title, active.platform);
      var blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
      setStatus('Downloaded ' + filename + ' (' + active.messages.length + ' messages).');
    } catch (e) {
      setError('Could not create Markdown download.');
    }
  });

  async function copyLayoutReport() {
    setError('');
    try {
      var tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      await chrome.scripting.executeScript({ target: { tabId: tabs[0].id }, files: ['lib/extract.js'] });
      var run = await chrome.scripting.executeScript({ target: { tabId: tabs[0].id }, func: function () { return globalThis.__seedExtract.diagnose(document, location); } });
      var reportText = run && run[0] && run[0].result ? String(run[0].result) : '';
      show('diag-box', true);
      var out = $('diag-output');
      if (out && reportText) {
        out.value = reportText;
        out.hidden = false;
        out.select();
      }
      try {
        await navigator.clipboard.writeText(reportText);
        setStatus('Layout report copied! Paste it into our chat.');
      } catch (clipErr) {
        setStatus('Layout report ready below — press Ctrl+C to copy.');
      }
    } catch (e) { setError('Could not read the page layout. Make sure your AI chat tab is active.'); }
  }

  $('diag').addEventListener('click', copyLayoutReport);
  if ($('preview-diag')) $('preview-diag').addEventListener('click', copyLayoutReport);
  if ($('stop-sweep')) {
    $('stop-sweep').addEventListener('click', async function () {
      try {
        var tabId = activeCaptureTabId;
        if (!tabId) {
          var tabs = await chrome.tabs.query({ active: true, currentWindow: true });
          tabId = tabs[0] && tabs[0].id;
        }
        if (tabId) {
          await chrome.scripting.executeScript({
            target: { tabId: tabId },
            func: function () { if (globalThis.__seedExtract && globalThis.__seedExtract.stopTabCapture) globalThis.__seedExtract.stopTabCapture(window); }
          });
          $('sweep-title').textContent = 'Stopping sweep and keeping collected messages…';
        }
      } catch (e) {}
    });
  }

  async function getChatGptMainWorldAuth(tabId, preferredAccountId) {
    try {
      var run = await chrome.scripting.executeScript({
        target: { tabId: tabId },
        world: 'MAIN',
        args: [preferredAccountId || ''],
        func: async function (prefAcct) {
          function readCookie(name) {
            try {
              var raw = String(document.cookie || '');
              var parts = raw.split(';');
              var prefix = name + '=';
              for (var i = 0; i < parts.length; i++) {
                var p = parts[i].trim();
                if (p.indexOf(prefix) === 0) return decodeURIComponent(p.slice(prefix.length));
              }
            } catch (e) {}
            return '';
          }
          try {
            var sessResp = await window.fetch('/api/auth/session', { credentials: 'include' });
            if (!sessResp || !sessResp.ok) return { ok: false, reason: 'ChatGPT session unavailable (HTTP ' + (sessResp ? sessResp.status : 0) + ')' };
            var sessJson = await sessResp.json();
            var token = sessJson && sessJson.accessToken ? String(sessJson.accessToken) : '';
            if (!token) return { ok: false, reason: 'ChatGPT access token missing' };
            var acct = (prefAcct && prefAcct !== 'personal')
              ? prefAcct
              : (readCookie('_account') || (sessJson && sessJson.account && sessJson.account.id) || '');
            if (acct === 'personal') acct = '';
            return {
              ok: true,
              token: token,
              deviceId: readCookie('oai-device-id'),
              accountId: acct,
              language: (navigator && navigator.language) || 'en-US'
            };
          } catch (e) {
            return { ok: false, reason: String((e && e.message) || e) };
          }
        }
      });
      return (run && run[0] && run[0].result) || { ok: false, reason: 'Auth read returned empty' };
    } catch (e) {
      return { ok: false, reason: String((e && e.message) || e) };
    }
  }

  async function fetchChatGptAttachmentInMainWorld(tabId, auth, convId, item) {
    try {
      var run = await chrome.scripting.executeScript({
        target: { tabId: tabId },
        world: 'MAIN',
        args: [auth, convId || '', item],
        func: async function (a, cid, it) {
          function bytesToBase64(buf) {
            var bytes = new Uint8Array(buf);
            var chunks = [];
            var step = 0x8000;
            for (var i = 0; i < bytes.length; i += step) {
              chunks.push(String.fromCharCode.apply(null, bytes.subarray(i, i + step)));
            }
            return { base64: btoa(chunks.join('')), byteSize: bytes.length };
          }
          async function fetchBinary(url, fname, fmime, sameOrigin) {
            var r = await window.fetch(url, { credentials: sameOrigin ? 'include' : 'omit' });
            if (!r || !r.ok) {
              var st = r ? r.status : 0;
              return {
                ok: false,
                status: st,
                code: (st === 404 || st === 410) ? 'expired' : 'http_error',
                reason: (st === 404 || st === 410) ? ('Expired/unavailable on ChatGPT (HTTP ' + st + ')') : ('Download failed (HTTP ' + st + ')')
              };
            }
            var buf = await r.arrayBuffer();
            if (!buf || !buf.byteLength) return { ok: false, code: 'empty', reason: 'Empty file' };
            if (buf.byteLength > 20 * 1024 * 1024) {
              return { ok: false, code: 'too_large', reason: 'Exceeds 20 MB browser-clipper limit (' + Math.round(buf.byteLength / (1024 * 1024)) + ' MB)' };
            }
            var enc = bytesToBase64(buf);
            var ct = (r.headers && r.headers.get('content-type')) || fmime || 'application/octet-stream';
            return { ok: true, base64: enc.base64, byteSize: enc.byteSize, mimeType: ct, filename: fname || it.filename || 'attachment.bin' };
          }
          try {
            var origin = location.origin || '';
            if (it.downloadUrl && /^(https?:|blob:)/i.test(String(it.downloadUrl))) {
              var dTry = await fetchBinary(it.downloadUrl, it.filename, it.mimeType, String(it.downloadUrl).indexOf(origin) === 0);
              if (dTry && dTry.ok) return dTry;
              if (!it.providerFileId && !it.sandboxPath) return dTry;
            }
            if (!a || !a.ok || !a.token) {
              return { ok: false, code: 'auth', reason: (a && a.reason) || 'ChatGPT auth unavailable' };
            }
            var headers = {
              Authorization: 'Bearer ' + a.token,
              Accept: 'application/json',
              'oai-language': a.language || 'en-US'
            };
            if (a.deviceId) headers['oai-device-id'] = a.deviceId;
            if (a.accountId) headers['ChatGPT-Account-Id'] = a.accountId;

            var convForFile = it.conversationId || cid || '';
            var endpoints = [];
            if (it.providerFileId) {
              var fid = encodeURIComponent(it.providerFileId);
              if (convForFile) endpoints.push('/backend-api/files/download/' + fid + '?conversation_id=' + encodeURIComponent(convForFile) + '&inline=false');
              endpoints.push('/backend-api/files/' + fid + '/download');
            } else if (it.sandboxPath && convForFile) {
              var sp = encodeURIComponent(it.sandboxPath);
              var mid = it.messageSourceId ? ('&message_id=' + encodeURIComponent(it.messageSourceId)) : '';
              endpoints.push('/backend-api/conversation/' + encodeURIComponent(convForFile) + '/interpreter/download?sandbox_path=' + sp + mid);
            }
            if (!endpoints.length) {
              return { ok: false, code: 'no_source', reason: 'Reference-only file (no provider ID or download URL)' };
            }

            var lastStatus = 0;
            var lastReason = 'No download URL returned';
            for (var i = 0; i < endpoints.length; i++) {
              var resp = await window.fetch(endpoints[i], { credentials: 'include', headers: headers });
              lastStatus = resp ? resp.status : 0;
              if (!resp || !resp.ok) {
                lastReason = (lastStatus === 404 || lastStatus === 410)
                  ? ('Expired or unavailable on ChatGPT (HTTP ' + lastStatus + ')')
                  : ('ChatGPT file lookup failed (HTTP ' + lastStatus + ')');
                continue;
              }
              var ctype = (resp.headers && resp.headers.get('content-type')) || '';
              if (/application\/json/i.test(ctype)) {
                var j = await resp.json();
                var dlUrl = j && (j.download_url || j.downloadUrl || j.url);
                var rName = (j && (j.file_name || j.filename)) || it.filename;
                if (!dlUrl) {
                  lastReason = (j && (j.error_message || j.detail || j.error)) || 'ChatGPT returned no download URL (file expired)';
                  continue;
                }
                return await fetchBinary(dlUrl, rName, it.mimeType, dlUrl.indexOf(origin) === 0);
              }
              var buf = await resp.arrayBuffer();
              if (!buf || !buf.byteLength) { lastReason = 'Empty file response'; continue; }
              if (buf.byteLength > 20 * 1024 * 1024) {
                return { ok: false, code: 'too_large', reason: 'Exceeds 20 MB browser-clipper limit' };
              }
              var enc = bytesToBase64(buf);
              return { ok: true, base64: enc.base64, byteSize: enc.byteSize, mimeType: ctype || it.mimeType || 'application/octet-stream', filename: it.filename || 'attachment.bin' };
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
      });
      return (run && run[0] && run[0].result) || { ok: false, code: 'empty_result', reason: 'Empty downloader result' };
    } catch (e) {
      return { ok: false, code: 'exec_err', reason: String((e && e.message) || e) };
    }
  }

  $('send').addEventListener('click', async function () {
    var active = getActiveCapture();
    if (!active) return;
    var button = $('send'); button.disabled = true; button.textContent = 'Saving…'; setError(''); setStatus('Saving conversation to SeedReflections…');
    if ($('p-file-failures')) $('p-file-failures').hidden = true;
    try {
      var saved = await store().get(['server', 'token']);
      var result = await S.send(saved.server, saved.token, active);
      var convId = (result.conversation_ids && result.conversation_ids[0] && result.conversation_ids[0].id) || '';
      var convSourceId = S.stableId ? S.stableId(active) : '';

      // Retrieve accessible files from the active tab session (including ChatGPT MAIN-world file downloads)
      var attList = Array.isArray(active.attachments) ? active.attachments : [];
      var filesFound = attList.length;
      var filesSaved = 0;
      var filesSkippedDup = 0;
      var filesNeedAction = 0;
      var failedFiles = [];
      var quotaStopped = false;
      var quotaMessage = '';

      if (filesFound > 0) {
        var activeTabs = await chrome.tabs.query({ active: true, currentWindow: true });
        var curTab = activeTabs && activeTabs[0];
        var isChatGptTab = !!(curTab && curTab.url && /^https:\/\/(?:[^/]*\.)?(?:chatgpt\.com|chat\.openai\.com)\//i.test(curTab.url));
        var needsChatGptAuth = isChatGptTab && attList.some(function (a) { return a && (a.providerFileId || a.sandboxPath); });
        var mainAuth = needsChatGptAuth ? await getChatGptMainWorldAuth(curTab.id, active.chatGptAccountId || '') : null;
        var chatGptConvId = active.chatGptConversationId || '';
        if (!chatGptConvId && curTab && curTab.url) {
          var cm = String(curTab.url).match(/\/c\/([0-9a-f-]{16,64})/i);
          if (cm) chatGptConvId = cm[1];
        }

        for (var fi = 0; fi < attList.length; fi++) {
          var item = attList[fi];
          var fname = (item && item.filename) || ('file-' + (fi + 1));
          if (quotaStopped) {
            filesNeedAction++;
            failedFiles.push({ filename: fname, reason: 'Skipped: workspace storage quota reached' });
            continue;
          }
          var canChatGptResolve = isChatGptTab && item && (item.providerFileId || item.sandboxPath);
          var hasDirectUrl = !!(item && item.downloadUrl);
          if (!curTab || !curTab.id || (!canChatGptResolve && !hasDirectUrl)) {
            filesNeedAction++;
            failedFiles.push({ filename: fname, reason: 'Reference-only (no downloadable link on this tab)' });
            continue;
          }
          button.textContent = 'Saving files (' + (fi + 1) + '/' + filesFound + ')…';
          setStatus('Downloading & attaching file ' + (fi + 1) + ' of ' + filesFound + ': ' + fname + '…');
          try {
            var fRes;
            if (canChatGptResolve) {
              fRes = await fetchChatGptAttachmentInMainWorld(curTab.id, mainAuth, chatGptConvId, item);
            } else {
              var fetched = await chrome.scripting.executeScript({
                target: { tabId: curTab.id },
                args: [item.downloadUrl],
                func: function (url) {
                  return globalThis.__seedExtract && globalThis.__seedExtract.fetchAttachmentAsBase64
                    ? globalThis.__seedExtract.fetchAttachmentAsBase64(url)
                    : { ok: false, reason: 'Extractor unavailable' };
                }
              });
              fRes = fetched && fetched[0] && fetched[0].result;
            }
            if (!fRes || !fRes.ok || !fRes.base64) {
              filesNeedAction++;
              failedFiles.push({ filename: fname, reason: (fRes && fRes.reason) || 'Could not download from tab' });
              continue;
            }
            var upRes = await S.sendAttachment(saved.server, saved.token, {
              conversation_id: convId,
              conversation_source_id: convSourceId,
              platform: active.platform || '',
              message_ordinal: typeof item.messageOrdinal === 'number' ? item.messageOrdinal : -1,
              message_source_id: item.messageSourceId || '',
              provider_file_id: item.providerFileId || '',
              direction: item.direction || 'uploaded',
              kind: item.kind || 'file',
              filename: fRes.filename || fname,
              mime_type: fRes.mimeType || item.mimeType || '',
              content_base64: fRes.base64,
              source_origin: 'clipper'
            });
            if (upRes && upRes.duplicate) filesSkippedDup++;
            filesSaved++;
          } catch (attErr) {
            var errMsg = String((attErr && attErr.message) || attErr || 'Upload failed');
            filesNeedAction++;
            failedFiles.push({ filename: fname, reason: errMsg });
            if (/413|storage quota|storage limit|exceeds.*limit/i.test(errMsg)) {
              quotaStopped = true;
              quotaMessage = errMsg;
            }
          }
        }
      }

      var failBox = $('p-file-failures');
      var failSum = $('p-file-failures-summary');
      var failList = $('p-file-failures-list');
      if (failBox && failSum && failList) {
        if (failedFiles.length > 0) {
          failSum.textContent = failedFiles.length + ' file' + (failedFiles.length === 1 ? '' : 's') + ' could not be auto-downloaded (click to see why)';
          while (failList.firstChild) failList.removeChild(failList.firstChild);
          for (var ff = 0; ff < failedFiles.length; ff++) {
            var li = document.createElement('li');
            li.textContent = failedFiles[ff].filename + ' — ' + failedFiles[ff].reason;
            failList.appendChild(li);
          }
          failBox.hidden = false;
        } else {
          failBox.hidden = true;
        }
      }

      await store().remove(['lastCapture']);
      try {
        var tabs = await chrome.tabs.query({ active: true, currentWindow: true });
        if (tabs && tabs[0] && tabs[0].id) {
          await chrome.scripting.executeScript({
            target: { tabId: tabs[0].id },
            func: function () { globalThis.__seedCaptureJob = null; if (globalThis.__seedExtract && globalThis.__seedExtract.removeTabBanner) globalThis.__seedExtract.removeTabBanner(document); }
          });
        }
      } catch (e) {}
      var savedCount = result.message_count != null ? Number(result.message_count) : active.messages.length;
      var fileSummary = filesFound > 0
        ? (' · ' + filesFound + ' files found · ' + filesSaved + ' saved' + (filesSkippedDup > 0 ? (' (' + filesSkippedDup + ' already stored)') : '') + (filesNeedAction > 0 ? (' · ' + filesNeedAction + ' need your action') : ''))
        : '';
      if (quotaMessage) setError('Workspace storage limit reached while saving attachments: ' + quotaMessage);
      if (savedCount < active.messages.length) {
        button.textContent = '⚠ Saved ' + savedCount + ' of ' + active.messages.length;
        show('open-sr', true);
        setStatus('Warning: SeedReflections reported ' + savedCount + ' of ' + active.messages.length + ' messages saved' + fileSummary + '. Download .md as a backup too.');
      } else {
        button.textContent = filesFound > 0
          ? ('✓ Saved (' + savedCount + ' msgs · ' + filesSaved + '/' + filesFound + ' files)')
          : ('✓ Saved (' + savedCount + ' messages)');
        show('open-sr', true);
        setStatus('Saved ' + savedCount + ' messages (' + Number(active.wordCount || 0).toLocaleString() + ' words)' + fileSummary + ' to ' + saved.server + '.');
      }
    } catch (e) {
      button.textContent = 'Save to SeedReflections';
      setStatus('');
      setError(e.message || 'Could not save.');
    }
    button.disabled = false;
  });

  if ($('open-sr')) {
    $('open-sr').addEventListener('click', async function () {
      var saved = await store().get(['server']);
      var base = (saved && saved.server) || 'https://seedreflections.com';
      chrome.tabs.create({ url: base.replace(/\/$/, '') + '/consumer' });
    });
  }

  $('disconnect').addEventListener('click', async function () {
    var saved = await store().get(['server']);
    await store().remove(['server', 'token', 'lastCapture']);
    try { if (saved.server) await chrome.permissions.remove({ origins: [originPattern(saved.server)] }); } catch (e) {}
    captured = null; show('preview', false); setStatus('Disconnected.'); await load();
  });

  try {
    if ($('ext-ver') && typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.getManifest) {
      var mf = chrome.runtime.getManifest();
      if (mf && mf.version) $('ext-ver').textContent = 'v' + mf.version;
    }
  } catch (eVer) {}

  load();
})();
