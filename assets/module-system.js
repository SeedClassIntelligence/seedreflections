/* Standalone Module System + Conversation-Card LLM Classifier + Provider Slots UI */
(function () {
  var _smsOverview = null;
  var _smsSelectedSet = '';
  var _smsSelectedProject = '';
  var _smsSelectedTier = '';
  var _smsSelectedStatus = '';
  var _smsSearchQ = '';
  var _smsPollTimer = null;
  var _smsProviderSlots = [];

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function apiFetch(path, opts) {
    if (typeof productFetch === 'function') return productFetch(path.replace(/^\/api\/v2(?=\/)/, ''), opts || {});
    var headers = Object.assign({}, (opts && opts.headers) || {});
    if (typeof authHeaders === 'function') headers = Object.assign(headers, authHeaders());
    return fetch(path, Object.assign({ credentials: 'same-origin' }, opts || {}, { headers: headers }));
  }

  function toast(msg, kind) {
    if (typeof showToast === 'function') showToast(msg, kind);
  }

  function stopSmsPoll() {
    if (_smsPollTimer) { clearInterval(_smsPollTimer); _smsPollTimer = null; }
  }

  function tierBadgeStyle(tier) {
    var t = String(tier || '').toUpperCase();
    if (t === 'CORE_PROJECT') return 'background:rgba(34,197,94,0.16);color:#22c55e;border:1px solid rgba(34,197,94,0.35)';
    if (t === 'PRODUCT_IDEA') return 'background:rgba(56,189,248,0.16);color:#38bdf8;border:1px solid rgba(56,189,248,0.35)';
    if (t === 'RESEARCH') return 'background:rgba(168,85,247,0.16);color:#c084fc;border:1px solid rgba(168,85,247,0.35)';
    if (t === 'PERSONAL_LIFE') return 'background:rgba(245,158,11,0.15);color:#f59e0b;border:1px solid rgba(245,158,11,0.35)';
    return 'background:var(--bg-elevated);color:var(--text-muted);border:1px solid var(--border)';
  }

  function maturityBadgeStyle(stage) {
    var s = String(stage || '');
    if (s === 'EXECUTABLE_MIE_CANDIDATE') return 'background:rgba(34,197,94,0.18);color:#22c55e;border:1px solid rgba(34,197,94,0.4)';
    if (s === 'INTERLOCKED_MIKH') return 'background:rgba(56,189,248,0.18);color:#38bdf8;border:1px solid rgba(56,189,248,0.4)';
    if (s === 'UNFOLDING_MKH') return 'background:rgba(168,85,247,0.18);color:#c084fc;border:1px solid rgba(168,85,247,0.4)';
    return 'background:rgba(245,158,11,0.16);color:#f59e0b;border:1px solid rgba(245,158,11,0.35)';
  }

  function renderJobBanner(job, llmErrors) {
    var jobEl = document.getElementById('sms-job-banner');
    var errEl = document.getElementById('sms-errors-banner');
    if (jobEl) {
      if (job && job.status && (job.status === 'running' || job.status === 'queued' || job.status === 'paused' || job.status === 'completed_with_errors')) {
        var total = Number(job.total_count || 0);
        var proc = Number(job.processed_count || 0);
        var pct = total > 0 ? Math.min(100, Math.round((proc / total) * 100)) : 0;
        var isRunning = job.status === 'running' || job.status === 'queued';
        jobEl.style.display = 'block';
        jobEl.innerHTML =
          '<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">' +
            '<div><strong>Classifier Job (' + esc(job.status) + ')</strong> · ' +
              proc + '/' + total + ' processed · ' + Number(job.classified_count || 0) + ' classified · ' +
              Number(job.error_count || 0) + ' errors · <code>' + esc(job.model || job.provider_slot || '') + '</code>' +
            '</div>' +
            (isRunning ? '<button type="button" class="btn btn-ghost btn-sm" onclick="pauseSmsClassification()">Pause</button>' : '') +
          '</div>' +
          '<div style="height:6px;background:var(--bg-card);border-radius:999px;overflow:hidden;margin-top:8px">' +
            '<div style="height:100%;width:' + pct + '%;background:var(--green);transition:width .25s"></div>' +
          '</div>';
      } else {
        jobEl.style.display = 'none';
      }
    }

    if (errEl) {
      var errs = Array.isArray(llmErrors) ? llmErrors : [];
      var jobErrs = (job && Array.isArray(job.errors)) ? job.errors : [];
      var combined = errs.length ? errs : jobErrs;
      if (combined.length > 0) {
        errEl.style.display = 'block';
        errEl.innerHTML =
          '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">' +
            '<strong style="color:#f59e0b">⚠ LLM Classifier Errors (' + combined.length + ') — Zero silent regex fallback applied</strong>' +
            '<button type="button" class="btn btn-ghost btn-sm" onclick="startSmsClassification(true)">↻ Resume Failed Batches</button>' +
          '</div>' +
          '<ul style="margin:0;padding-left:18px;max-height:130px;overflow:auto;font-size:12px;color:var(--text-muted)">' +
            combined.slice(0, 15).map(function (e) {
              var label = e.title ? (esc(e.title) + ': ') : (e.conversation_id ? (esc(e.conversation_id) + ': ') : '');
              return '<li>' + label + esc(e.error || 'Unknown LLM error') + '</li>';
            }).join('') +
          '</ul>';
      } else {
        errEl.style.display = 'none';
      }
    }
  }

  function renderModuleSetsGrid(overview) {
    var grid = document.getElementById('sms-module-sets-grid');
    if (!grid) return;
    var sets = (overview && overview.module_sets) || [];
    var st = (overview && overview.status_counts) || {};
    var summaryEl = document.getElementById('sms-stats-strip');
    grid.hidden = !overview.total_sessions;
    if (summaryEl && !overview.total_sessions) {
      summaryEl.textContent = 'No AI cards yet. Local module suggestions are already available in Explore connections when indexing finishes.';
      grid.replaceChildren();
      return;
    }
    if (summaryEl) {
      summaryEl.innerHTML =
        '<span><strong>' + Number(overview.total_sessions || 0).toLocaleString() + '</strong> AI cards</span>' +
        '<span>· <strong>' + Number((st.classified || 0) + (st.manual || 0)).toLocaleString() + '</strong> classified cards</span>' +
        '<span>· <strong>' + Number(st.pending || 0).toLocaleString() + '</strong> pending</span>' +
        (st.error ? '<span style="color:#f59e0b">· <strong>' + Number(st.error) + '</strong> errors</span>' : '') +
        '<span>· <strong>' + Number(overview.dissection_count || 0).toLocaleString() + '</strong> 4-layer dissections</span>';
    }

    var allActive = !_smsSelectedSet && !_smsSelectedProject;
    var cards = [
      '<button type="button" onclick="selectSmsFilter(\'\',\'\')" style="text-align:left;padding:12px;border-radius:10px;border:1px solid ' + (allActive ? 'var(--green)' : 'var(--border)') + ';background:' + (allActive ? 'var(--green-glow)' : 'var(--bg-card)') + ';color:var(--text);cursor:pointer">' +
        '<div style="display:flex;justify-content:space-between;align-items:center"><strong style="font-size:13px">All Module Sets</strong><span style="font-size:12px;font-weight:700;color:var(--green)">' + Number(overview.total_sessions || 0) + '</span></div>' +
        '<div style="font-size:11.5px;color:var(--text-muted);margin-top:4px">Browse every archived & classified thread across all 10 sets.</div>' +
      '</button>'
    ];

    sets.forEach(function (ms) {
      var active = _smsSelectedSet === ms.slug && !_smsSelectedProject;
      var pmChips = (ms.project_modules || []).slice(0, 6).map(function (pm) {
        var pmAct = _smsSelectedSet === ms.slug && _smsSelectedProject.toLowerCase() === pm.name.toLowerCase();
        return '<span onclick="event.stopPropagation();selectSmsFilter(\'' + esc(ms.slug) + '\',\'' + esc(pm.name) + '\')" ' +
          'style="display:inline-flex;align-items:center;gap:4px;padding:2px 8px;border-radius:999px;font-size:11px;cursor:pointer;' +
          (pmAct ? 'background:var(--green);color:#06120c;font-weight:700' : 'background:var(--bg-elevated);color:var(--text);border:1px solid var(--border)') + '">' +
          esc(pm.name) + ' <strong>' + Number(pm.count) + '</strong></span>';
      }).join('');

      cards.push(
        '<div onclick="selectSmsFilter(\'' + esc(ms.slug) + '\',\'\')" role="button" tabindex="0" style="text-align:left;padding:12px;border-radius:10px;border:1px solid ' + (active ? 'var(--green)' : 'var(--border)') + ';background:' + (active ? 'var(--green-glow)' : 'var(--bg-card)') + ';color:var(--text);cursor:pointer">' +
          '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">' +
            '<strong style="font-size:13px">' + esc(ms.name) + '</strong>' +
            '<span style="font-size:12px;font-weight:700;color:' + (ms.session_count ? 'var(--green)' : 'var(--text-muted)') + '">' + Number(ms.session_count || 0) + '</span>' +
          '</div>' +
          '<div style="font-size:11px;color:var(--text-muted);margin-top:3px"><code>' + esc(ms.slug) + '</code></div>' +
          (pmChips ? '<div style="display:flex;flex-wrap:wrap;gap:5px;margin-top:8px">' + pmChips + '</div>' : '') +
        '</div>'
      );
    });
    grid.innerHTML = cards.join('');
  }

  function renderSessionsTable(data) {
    var listEl = document.getElementById('sms-sessions-list');
    if (!listEl) return;
    var sessions = (data && data.sessions) || [];
    if (!sessions.length) {
      listEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text-muted);font-size:13px">No AI cards match this view. Check the filters or sync AI cards.</div>';
      return;
    }

    var msetOptions = ((_smsOverview && _smsOverview.canonical_module_sets) || []).map(function (m) {
      return '<option value="' + esc(m.slug) + '">' + esc(m.slug) + '</option>';
    }).join('');

    listEl.innerHTML = sessions.map(function (s) {
      var selOpts = msetOptions.replace('value="' + esc(s.module_set) + '"', 'value="' + esc(s.module_set) + '" selected');
      var errLine = s.classification_error
        ? '<div style="margin-top:6px;font-size:11.5px;color:#f59e0b">⚠ ' + esc(s.classification_error) + '</div>'
        : '';
      return '<div style="padding:12px 14px;border:1px solid var(--border);border-radius:10px;background:var(--bg-card);margin-bottom:8px">' +
        '<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap">' +
          '<div style="min-width:220px;flex:1">' +
            '<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">' +
              '<strong style="font-size:13.5px">' + esc(s.title) + '</strong>' +
              '<span style="font-size:11px;padding:1px 7px;border-radius:999px;background:var(--bg-elevated);color:var(--text-muted)">' + esc(s.platform) + ' · ' + Number(s.turn_count || 0) + ' turns</span>' +
              (s.value_tier ? '<span style="font-size:10.5px;font-weight:700;padding:1px 7px;border-radius:999px;' + tierBadgeStyle(s.value_tier) + '">' + esc(s.value_tier) + '</span>' : '') +
              '<span style="font-size:10.5px;padding:1px 7px;border-radius:999px;border:1px solid var(--border);color:var(--text-muted)">' + esc(s.classification_status) + '</span>' +
            '</div>' +
            '<div style="font-size:12px;color:var(--text-muted);margin-top:5px">' +
              '<code>' + esc(s.module_set || 'unassigned') + '</code> → <strong>' + esc(s.project_module || 'Unassigned') + '</strong>' +
            '</div>' +
            (s.core_ideal ? '<div style="font-size:12.5px;color:var(--text);margin-top:6px;line-height:1.45">' + esc(s.core_ideal) + '</div>' : '') +
            errLine +
          '</div>' +
          '<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">' +
            '<select aria-label="Move Module Set" style="font-size:11.5px;padding:4px 6px;border-radius:6px;border:1px solid var(--border);background:var(--bg-elevated);color:var(--text)" onchange="reassignSmsSession(\'' + esc(s.conversation_id) + '\', this.value, null)">' +
              '<option value="">Move Module Set…</option>' + selOpts +
            '</select>' +
            '<button type="button" class="btn btn-ghost btn-sm" style="font-size:11.5px" onclick="promptSmsRenameProject(\'' + esc(s.conversation_id) + '\',\'' + esc(s.module_set || 'scia') + '\',\'' + esc(s.project_module || '') + '\')">Project</button>' +
            '<button type="button" class="btn btn-primary btn-sm" style="font-size:11.5px" onclick="dissectSmsTarget(\'' + esc(s.conversation_id) + '\',\'\',\'\')">✦ Dissect 4-Layer</button>' +
          '</div>' +
        '</div>' +
      '</div>';
    }).join('');
  }

  function renderDissections(items) {
    var box = document.getElementById('sms-dissections-list');
    if (!box) return;
    if (!items || !items.length) {
      box.innerHTML = '<div style="font-size:12.5px;color:var(--text-muted);padding:10px 0">No on-demand MI / MKH / MIKH / MIE dissections yet. Click <strong>✦ Dissect 4-Layer</strong> on any thread, Project Module, or Module Set above.</div>';
      return;
    }
    box.innerHTML = items.map(function (d) {
      var prof = d.scia_4layer_profile || {};
      var layersHtml = ['MI', 'MKH', 'MIKH', 'MIE'].map(function (ln) {
        var layer = prof[ln] || { status: 'DORMANT_NEEDS_WATERING', entries: [] };
        var entries = layer.entries || [];
        return '<div style="padding:8px 10px;border:1px solid var(--border);border-radius:8px;background:var(--bg-elevated)">' +
          '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">' +
            '<strong style="font-size:12px">' + ln + '</strong>' +
            '<span style="font-size:10.5px;color:' + (entries.length ? 'var(--green)' : 'var(--text-muted)') + '">' + (entries.length ? (entries.length + ' verified') : 'DORMANT_NEEDS_WATERING') + '</span>' +
          '</div>' +
          (entries.length
            ? '<ul style="margin:0;padding-left:16px;font-size:11.5px;line-height:1.45">' + entries.map(function (e) {
                return '<li>' + esc(e.statement) + ' <span style="color:var(--text-muted)">("' + esc((e.verbatim_quote || '').slice(0, 120)) + '" · ' + esc(e.turn_id || '') + ')</span></li>';
              }).join('') + '</ul>'
            : '<div style="font-size:11px;color:var(--text-muted)">No grounded evidence in this layer yet.</div>') +
        '</div>';
      }).join('');

      var watering = Array.isArray(d.next_watering_needed) ? d.next_watering_needed : [];
      return '<div style="padding:14px;border:1px solid var(--border);border-radius:10px;background:var(--bg-card);margin-bottom:10px">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">' +
          '<div><strong style="font-size:14px">' + esc(d.title) + '</strong> ' +
            '<span style="font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px;' + maturityBadgeStyle(d.scia_maturity_stage) + '">' + esc(d.scia_maturity_stage) + '</span>' +
          '</div>' +
          '<span style="font-size:11px;color:var(--text-muted)"><code>' + esc(d.module_set || 'unassigned') + '</code> · ' + esc(d.project_module || '') + ' · ' + esc(d.model_used || '') + '</span>' +
        '</div>' +
        '<p style="font-size:12.5px;color:var(--text-muted);margin:6px 0 10px">' + esc(d.description) + '</p>' +
        '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:8px">' + layersHtml + '</div>' +
        (watering.length ? '<div style="margin-top:8px;font-size:11.5px;color:#f59e0b"><strong>Next watering needed:</strong> ' + esc(watering.join(' · ')) + '</div>' : '') +
      '</div>';
    }).join('');
  }

  window.loadModuleSystemView = async function () {
    try {
      var ovResp = await apiFetch('/api/v2/modules/overview');
      if (!ovResp.ok) return;
      _smsOverview = await ovResp.json();
      renderModuleSetsGrid(_smsOverview);
      renderJobBanner(_smsOverview.latest_job, _smsOverview.llm_errors);
      await loadSmsSessions();
      await loadSmsDissections();
      if (_smsOverview.latest_job && (_smsOverview.latest_job.status === 'running' || _smsOverview.latest_job.status === 'queued')) {
        startSmsPoll();
      }
    } catch (e) {}
  };

  async function loadSmsSessions() {
    var qs = new URLSearchParams();
    if (_smsSelectedSet) qs.set('module_set', _smsSelectedSet);
    if (_smsSelectedProject) qs.set('project_module', _smsSelectedProject);
    if (_smsSelectedTier) qs.set('value_tier', _smsSelectedTier);
    if (_smsSelectedStatus) qs.set('status', _smsSelectedStatus);
    if (_smsSearchQ) qs.set('q', _smsSearchQ);
    qs.set('limit', '100');
    var resp = await apiFetch('/api/v2/modules/sessions?' + qs.toString());
    if (!resp.ok) return;
    renderSessionsTable(await resp.json());
  }

  async function loadSmsDissections() {
    var qs = new URLSearchParams();
    if (_smsSelectedSet) qs.set('module_set', _smsSelectedSet);
    if (_smsSelectedProject) qs.set('project_module', _smsSelectedProject);
    var resp = await apiFetch('/api/v2/modules/dissections?' + qs.toString());
    if (!resp.ok) return;
    var data = await resp.json();
    renderDissections(data.dissections || []);
  }

  function startSmsPoll() {
    stopSmsPoll();
    _smsPollTimer = setInterval(async function () {
      try {
        var r = await apiFetch('/api/v2/modules/classify/status');
        if (!r.ok) return;
        var d = await r.json();
        var job = d.job;
        renderJobBanner(job, _smsOverview ? _smsOverview.llm_errors : []);
        if (!job || (job.status !== 'running' && job.status !== 'queued')) {
          stopSmsPoll();
          window.loadModuleSystemView();
        }
      } catch (e) { stopSmsPoll(); }
    }, 2000);
  }

  window.selectSmsFilter = function (mset, proj) {
    _smsSelectedSet = mset || '';
    _smsSelectedProject = proj || '';
    if (_smsOverview) renderModuleSetsGrid(_smsOverview);
    loadSmsSessions();
    loadSmsDissections();
  };

  window.onSmsFilterChanged = function () {
    var tierEl = document.getElementById('sms-filter-tier');
    var statEl = document.getElementById('sms-filter-status');
    var qEl = document.getElementById('sms-filter-q');
    _smsSelectedTier = tierEl ? tierEl.value : '';
    _smsSelectedStatus = statEl ? statEl.value : '';
    _smsSearchQ = qEl ? qEl.value.trim() : '';
    loadSmsSessions();
  };

  window.syncSmsArchive = async function () {
    toast('Syncing archive cards locally ($0 tokens)…');
    var r = await apiFetch('/api/v2/modules/sync-archive', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ limit: 10000 })
    });
    var d = await r.json().catch(function () { return {}; });
    if (!r.ok) { toast(d.detail || 'Sync failed', 'error'); return; }
    toast('Synced ' + Number(d.synced_total || 0) + ' conversations (' + Number(d.inserted || 0) + ' new · $0 tokens).');
    window.loadModuleSystemView();
  };

  window.startSmsClassification = async function (resumeFailedOnly) {
    var slotEl = document.getElementById('sms-classify-slot');
    var slot = slotEl ? slotEl.value : '';
    var r = await apiFetch('/api/v2/modules/classify/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        provider_slot: slot,
        batch_size: 10,
        resume_failed_only: !!resumeFailedOnly,
        sync_first: !resumeFailedOnly
      })
    });
    var d = await r.json().catch(function () { return {}; });
    if (!r.ok) { toast(d.detail || 'Could not start classifier', 'error'); return; }
    toast(resumeFailedOnly ? 'Resuming failed batches…' : 'Conversation-Card LLM Classifier started.');
    renderJobBanner(d, []);
    startSmsPoll();
  };

  window.pauseSmsClassification = async function () {
    await apiFetch('/api/v2/modules/classify/pause', { method: 'POST' });
    toast('Pausing classifier after current batch checkpoint…');
  };

  window.reassignSmsSession = async function (cid, moduleSet, projectModule) {
    if (!moduleSet) return;
    var body = { conversation_id: cid, module_set: moduleSet };
    if (projectModule !== null && projectModule !== undefined) body.project_module = projectModule;
    var r = await apiFetch('/api/v2/modules/reassign-session', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
    var d = await r.json().catch(function () { return {}; });
    if (!r.ok) { toast(d.detail || 'Reassign failed', 'error'); return; }
    toast('Moved conversation to ' + moduleSet + (projectModule ? (' / ' + projectModule) : '') + '.');
    window.loadModuleSystemView();
  };

  window.promptSmsRenameProject = function (cid, moduleSet, curProj) {
    var next = window.prompt('Set Project Module name for this conversation:', curProj || '');
    if (next === null || !next.trim()) return;
    window.reassignSmsSession(cid, moduleSet || 'scia', next.trim());
  };

  window.mergeSmsProjects = async function () {
    var src = (document.getElementById('sms-merge-src') && document.getElementById('sms-merge-src').value || '').trim();
    var dst = (document.getElementById('sms-merge-dst') && document.getElementById('sms-merge-dst').value || '').trim();
    if (!src || !dst) { toast('Enter both source and target Project Module names.', 'error'); return; }
    var r = await apiFetch('/api/v2/modules/merge-projects', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_project_module: src, target_project_module: dst })
    });
    var d = await r.json().catch(function () { return {}; });
    if (!r.ok) { toast(d.detail || 'Merge failed', 'error'); return; }
    toast('Merged ' + Number(d.merged_count || 0) + ' session(s) from "' + src + '" into "' + dst + '".');
    window.loadModuleSystemView();
  };

  window.buildSmsContextPacket = async function () {
    var out = document.getElementById('sms-packet-output');
    if (out) { out.style.display = 'block'; out.textContent = 'Building token-budgeted Context Packet…'; }
    var r = await apiFetch('/api/v2/modules/context-packet', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        module_set: _smsSelectedSet,
        project_module: _smsSelectedProject,
        topic: _smsSearchQ,
        max_chars: 16000,
        include_4layer: true
      })
    });
    var d = await r.json().catch(function () { return {}; });
    if (!r.ok) { if (out) out.textContent = 'Error: ' + (d.detail || 'Failed'); return; }
    if (out) {
      out.innerHTML =
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px">' +
          '<strong>Context Packet · ' + esc(d.scope) + '</strong>' +
          '<span style="font-size:12px;color:var(--green)">' + Number(d.context_reduction_pct || 0) + '% context reduction (' + Number(d.packet_chars || 0).toLocaleString() + ' chars · ~' + Number(d.estimated_tokens || 0).toLocaleString() + ' tokens)</span>' +
        '</div>' +
        '<textarea readonly rows="10" style="width:100%;font-family:ui-monospace,monospace;font-size:11.5px;background:var(--bg-elevated);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:8px">' + esc(d.packet_md || '') + '</textarea>';
    }
  };

  window.askSmsPortfolio = async function () {
    var qEl = document.getElementById('sms-portfolio-q');
    var ansEl = document.getElementById('sms-portfolio-answer');
    var q = qEl ? qEl.value.trim() : '';
    if (!q) { toast('Enter a portfolio question first.', 'error'); return; }
    var slotEl = document.getElementById('sms-classify-slot');
    if (ansEl) { ansEl.style.display = 'block'; ansEl.textContent = 'Analyzing your organized Module Sets…'; }
    var r = await apiFetch('/api/v2/modules/portfolio-ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        question: q,
        provider_slot: slotEl ? slotEl.value : '',
        module_set: _smsSelectedSet,
        exclude_personal: _smsSelectedSet !== 'personal-life-and-relationships'
      })
    });
    var d = await r.json().catch(function () { return {}; });
    if (!r.ok) { if (ansEl) ansEl.textContent = 'Error: ' + (d.detail || 'Portfolio Ask failed'); return; }
    if (ansEl) {
      ansEl.innerHTML = '<div style="font-size:11.5px;color:var(--text-muted);margin-bottom:6px">Consulted ' + Number(d.sessions_consulted || 0) + ' classified threads · ' + esc(d.model || '') + '</div>' +
        '<pre style="white-space:pre-wrap;font-family:inherit;font-size:13px;line-height:1.55;margin:0">' + esc(d.answer_md || '') + '</pre>';
    }
  };

  window.dissectSmsTarget = async function (cid, proj, mset) {
    var slotEl = document.getElementById('sms-classify-slot');
    toast('Running on-demand MI / MKH / MIKH / MIE 4-layer dissection…');
    var r = await apiFetch('/api/v2/modules/dissect', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        conversation_id: cid || '',
        project_module: proj || '',
        module_set: mset || '',
        provider_slot: slotEl ? slotEl.value : ''
      })
    });
    var d = await r.json().catch(function () { return {}; });
    if (!r.ok) { toast(d.detail || 'Dissection failed', 'error'); return; }
    if (d.llm_errors && d.llm_errors.length) {
      toast('Dissection finished with ' + d.llm_errors.length + ' LLM error(s): ' + d.llm_errors[0].error, 'error');
    } else {
      toast('Dissected ' + Number(d.seeds_created || 0) + ' verified 4-layer seed(s).');
    }
    window.loadModuleSystemView();
  };

  window.exportSmsQwenJsonl = async function () {
    var r = await apiFetch('/api/v2/modules/export-qwen-training-jsonl', { method: 'POST' });
    if (!r.ok) { toast('Could not export Qwen JSONL', 'error'); return; }
    var blob = await r.blob();
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = 'seedreflections-qwen-scia-4layer.jsonl';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
    toast('Downloaded Qwen3 SCIA 4-layer JSONL.');
  };

  // ---- Per-Provider Saved Config Slots + Live Test Button ----------------

  window.loadSmsProviderSlots = async function () {
    try {
      var r = await apiFetch('/api/v2/settings/provider-slots');
      if (!r.ok) return;
      var data = await r.json();
      _smsProviderSlots = data.slots || [];
      var sel = document.getElementById('sms-slot-select');
      var clsSel = document.getElementById('sms-classify-slot');
      var optionsHtml = _smsProviderSlots.map(function (s) {
        var tag = s.credential_configured ? (' · key ' + (s.key_hint || 'saved')) : (s.slot === 'ollama' ? ' · local' : ' · no key');
        return '<option value="' + esc(s.slot) + '">' + esc(s.label) + tag + '</option>';
      }).join('');
      if (sel) {
        sel.innerHTML = optionsHtml;
        sel.value = data.active_slot || 'groq_qwen';
        window.onSmsSlotSelectChange();
      }
      if (clsSel) {
        clsSel.innerHTML = optionsHtml;
        clsSel.value = data.active_slot || 'groq_qwen';
      }
    } catch (e) {}
  };

  window.onSmsSlotSelectChange = function () {
    var sel = document.getElementById('sms-slot-select');
    if (!sel) return;
    var found = _smsProviderSlots.find(function (s) { return s.slot === sel.value; });
    if (!found) return;
    var urlEl = document.getElementById('sms-slot-url');
    var modEl = document.getElementById('sms-slot-model');
    var keyEl = document.getElementById('sms-slot-key');
    var stEl = document.getElementById('sms-slot-status');
    if (urlEl) urlEl.value = found.api_url || '';
    if (modEl) modEl.value = found.model || '';
    if (keyEl) {
      keyEl.value = '';
      keyEl.placeholder = found.credential_configured ? ('Saved key ending in ' + found.key_hint + ' (leave blank to keep)') : 'Enter API key for this slot';
    }
    if (stEl) {
      stEl.textContent = found.credential_configured
        ? ('Encrypted key saved for ' + found.label + ' (' + found.key_hint + ').')
        : (found.slot === 'ollama' ? 'Local Ollama slot — no API key needed.' : 'No API key saved in this slot yet.');
    }
  };

  window.saveSmsProviderSlot = async function () {
    var slot = (document.getElementById('sms-slot-select') || {}).value || 'groq_qwen';
    var apiUrl = (document.getElementById('sms-slot-url') || {}).value || '';
    var model = (document.getElementById('sms-slot-model') || {}).value || '';
    var apiKey = (document.getElementById('sms-slot-key') || {}).value || '';
    var r = await apiFetch('/api/v2/settings/provider-slots', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot: slot, api_url: apiUrl, model: model, api_key: apiKey || null, set_active: true })
    });
    var d = await r.json().catch(function () { return {}; });
    if (!r.ok) { toast(d.detail || 'Could not save provider slot', 'error'); return; }
    toast('Saved ' + slot + ' slot cleanly.');
    window.loadSmsProviderSlots();
  };

  window.testSmsProviderSlot = async function () {
    var slot = (document.getElementById('sms-slot-select') || {}).value || 'groq_qwen';
    var apiUrl = (document.getElementById('sms-slot-url') || {}).value || '';
    var model = (document.getElementById('sms-slot-model') || {}).value || '';
    var apiKey = (document.getElementById('sms-slot-key') || {}).value || '';
    var stEl = document.getElementById('sms-slot-status');
    if (stEl) stEl.textContent = 'Testing live connection to ' + slot + ' (' + model + ')…';
    var r = await apiFetch('/api/v2/settings/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot: slot, api_url: apiUrl, model: model, api_key: apiKey || null })
    });
    var d = await r.json().catch(function () { return {}; });
    if (d.ok) {
      if (stEl) stEl.innerHTML = '<span style="color:var(--green)">✓ Connected to <strong>' + esc(d.model) + '</strong> in ' + Number(d.latency_ms || 0) + 'ms.</span>';
      toast('Provider test succeeded (' + d.model + ')');
    } else {
      if (stEl) stEl.innerHTML = '<span style="color:#f59e0b">✕ Connection failed (' + Number(d.latency_ms || 0) + 'ms): ' + esc(d.error || d.detail || 'Unknown error') + '</span>';
      toast('Provider test failed', 'error');
    }
  };
})();
