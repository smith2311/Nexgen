/* ═══════════════════════════════════════════════════════
   location_master.js
   Uses shared utilities from logi_datatable.js (LogiTable)
═══════════════════════════════════════════════════════ */

(function () {
  'use strict';

  /* ─── CONFIG ─────────────────────────────────────── */
  const API = {
    list:    LM_CONFIG.urls.list,
    create:  LM_CONFIG.urls.create,
    update:  LM_CONFIG.urls.update,
    delete:  LM_CONFIG.urls.delete,
    upload:  LM_CONFIG.urls.upload,
    preview: LM_CONFIG.urls.preview,
    confirm: LM_CONFIG.urls.confirm,
    uploadStatus: LM_CONFIG.urls.uploadStatus,
    commit:  LM_CONFIG.urls.commit,
  };
  const CSRF = LogiTable.getCookie('csrftoken');

  /* ─── ADVANCED FILTER ───────────────────────────── */
  let advFilter = null;

  /* ─── STATE ──────────────────────────────────────── */
  let state = {
    locations:     [],
    allLocations:  [],
    page:          1,
    perPage:       15,
    search:        '',
    zoneFilter:    '',
    editingId:     null,
    deleteId:      null,
    uploadPreview: null,
    totalCount:    0,
    serverStats:   null,   // true full-table counts from the API (not the loaded slice)
  };

  /* ─── UTILS ──────────────────────────────────────── */
  function g(id)         { return document.getElementById(id); }
  function qs(sel, ctx)  { return (ctx || document).querySelector(sel); }
  function qsa(sel, ctx) { return [...(ctx || document).querySelectorAll(sel)]; }

  const escHtml    = LogiTable.escHtml;
  const animateVal = LogiTable.animateVal;

  /* A fetch response as { ok, data }. A server error page, a gateway timeout
     or a login redirect is HTML, not JSON — say which status it was instead
     of surfacing "Unexpected token '<'". */
  function readJson(r) {
    return r.text().then(function (text) {
      try {
        return { ok: r.ok, data: JSON.parse(text) };
      } catch (e) {
        return { ok: false, data: { message:
          'Server returned ' + r.status + (r.statusText ? ' ' + r.statusText : '') +
          ' instead of a result — check the server log.' } };
      }
    });
  }

  /* ═══ TOAST ══════════════════════════════════════ */
  function toast(msg, type) {
    type = type || 'success';
    const el = g('lmToast');
    if (!el) return;
    el.className = 'lm-toast ' + type;
    el.querySelector('.toast-msg').textContent = msg;
    el.querySelector('i').className =
      type === 'success' ? 'fas fa-check-circle'
      : type === 'error'   ? 'fas fa-times-circle'
      : type === 'warning' ? 'fas fa-exclamation-triangle'
      : 'fas fa-info-circle';
    el.classList.add('show');
    clearTimeout(el._t);
    el._t = setTimeout(function () { el.classList.remove('show'); }, 3200);
  }

  /* ═══ TABS ═══════════════════════════════════════ */
  function showTab(tabId) {
    qsa('.lm-tab-btn').forEach(function (b) { b.classList.toggle('active', b.dataset.tab === tabId); });
    qsa('.lm-tab-content').forEach(function (c) {
      var on = c.id === tabId;
      c.classList.toggle('active', on);
      c.style.display = on ? 'block' : 'none';
    });
  }

  window.switchLmTab = function (tabId) {
    showTab(tabId);
    if (tabId === 'tab-list') loadList();
  };

  /* ═══ TAB 1 — LIST ═══════════════════════════════ */
  function applyFilters() {
    const q    = state.search.toLowerCase().trim();
    const zone = state.zoneFilter;

    let filtered = state.allLocations;
    // Apply advanced filters
    if (advFilter) filtered = advFilter.filterData(filtered);

    if (zone) {
      filtered = filtered.filter(function (l) { return (l.zone || '') === zone; });
    }
    if (q) {
      filtered = filtered.filter(function (l) {
        return (l.name     || l.location || '').toLowerCase().includes(q) ||
               (l.state    || '').toLowerCase().includes(q) ||
               (l.pincode  || '').toString().includes(q) ||
               (l.courier_code || '').toLowerCase().includes(q) ||
               (l.courier_name || '').toLowerCase().includes(q);
      });
    }

    state.totalCount = filtered.length;

    const totalPages = Math.max(1, Math.ceil(state.totalCount / state.perPage));
    if (state.page > totalPages) state.page = totalPages;

    const start = (state.page - 1) * state.perPage;
    state.locations = filtered.slice(start, start + state.perPage);

    renderTable();
    LogiTable.renderPagination(state);

    const sel = g('lmPerPageSelect');
    if (sel && parseInt(sel.value) !== state.perPage) sel.value = state.perPage;

    // When no filter is active, show the LIVE full-table counts from the server.
    // Only fall back to counting the loaded rows when the user is filtering
    // client-side (the server stats wouldn't reflect that subset).
    const filtersActive = !!q || !!zone || filtered.length !== state.allLocations.length;
    if (!filtersActive && state.serverStats) {
      updateHeaderStats({
        total:  state.serverStats.total,
        active: state.serverStats.active,
        zones:  state.serverStats.zones,
        states: state.serverStats.states,
      });
    } else {
      const activeCount = filtered.filter(function (l) { return l.is_active !== false; }).length;
      const zones  = new Set(filtered.map(function (l) { return l.zone; }).filter(Boolean)).size;
      const states = new Set(filtered.map(function (l) { return l.state || l.state_name; }).filter(Boolean)).size;
      updateHeaderStats({ total: filtered.length, active: activeCount, zones: zones, states: states });
    }

    const badge = g('recordCountBadge');
    if (badge) badge.textContent =
      state.totalCount.toLocaleString('en-IN') + ' record' + (state.totalCount !== 1 ? 's' : '');
  }

  function loadList() {
    const wrap = g('listLoading');
    if (wrap) wrap.style.display = 'block';

    fetch(API.list + '?per_page=10000', { credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw new Error('Server ' + r.status); return r.json(); })
      .then(function (data) {
        state.allLocations = Array.isArray(data) ? data : (data.data || data.results || []);
        // True counts for the whole table (not just the rows we loaded).
        state.serverStats = (data && data.stats) ? data.stats : null;
        state.page = 1;
        applyFilters();
      })
      .catch(function (e) { toast('Could not load locations: ' + e.message, 'error'); })
      .finally(function () { if (wrap) wrap.style.display = 'none'; });
  }

  function renderTable() {
    const body = g('tblBody');
    if (!body) return;

    if (!state.locations.length) {
      body.innerHTML = '<div class="empty-state">' +
        '<i class="fas fa-map-marker-alt"></i>' +
        '<p>No locations found. <a href="javascript:void(0)" onclick="openAdd()" style="color:var(--blue)">Add one</a> or adjust filters.</p>' +
        '</div>';
      return;
    }

    body.innerHTML = state.locations.map(function (loc, i) {
      return '<div class="tbl-row" style="animation-delay:' + (i * 0.03) + 's">' +
        '<div class="tbl-id">#' + loc.id + '</div>' +
        '<div><div class="tbl-name">' + escHtml(loc.name || loc.location || '—') + '</div></div>' +
        '<div>' +
          '<div>' + escHtml(loc.state_name || loc.state || '—') + '</div>' +
        '</div>' +
        '<div><span class="badge badge-blue">' + escHtml(loc.zone || '—') + '</span></div>' +
        '<div><span class="badge badge-' + (loc.is_active !== false ? 'green' : 'muted') + '">' + (loc.is_active !== false ? 'Active' : 'Inactive') + '</span></div>' +
        '<div class="tbl-id">' + escHtml(String(loc.pincode || '—')) + '</div>' +
        '<div class="tbl-actions">' +
          '<button class="tbl-btn edit" onclick="openEdit(' + loc.id + ')"><i class="fas fa-pencil-alt"></i> Edit</button>' +
          '<button class="tbl-btn del"  onclick="openDelete(' + loc.id + ')"><i class="fas fa-trash"></i></button>' +
        '</div>' +
        '</div>';
    }).join('');
  }

  window.goPage = function (p) {
    const totalPages = Math.ceil(state.totalCount / state.perPage);
    if (p < 1 || p > totalPages) return;
    state.page = p; applyFilters();
  };

  window.onLmPerPageChange = function (val) {
    state.perPage = parseInt(val);
    state.page = 1;
    applyFilters();
  };

  function updateHeaderStats(stats) {
    animateVal(g('statTotal'),  stats.total  || state.totalCount);
    animateVal(g('statActive'), stats.active || 0);
    animateVal(g('statZones'),  stats.zones  || 0);
    animateVal(g('statStates'), stats.states || 0);
  }

  window.onListSearch = function (val) { state.search = val; state.page = 1; applyFilters(); };

  window.setZoneFilter = function (zone, btn) {
    state.zoneFilter = zone; state.page = 1;
    qsa('.filter-pill[data-zone]').forEach(function (b) { b.classList.remove('active'); });
    if (btn) btn.classList.add('active');
    applyFilters();
  };

  /* ═══ TAB 2 — ADD / EDIT FORM ═══════════════════ */
  const FORM_FIELDS = [
    'name','state','zone','pincode',
    'courier_code','courier_name','mode','rate','tat',
    'oda_nonoda','is_active','service_type','min_weight','notes',
  ];

  /* ─── ZONE FROM STATE ───────────────────────────
     The zone follows the state (State & Zone Master). When the picked state
     has a zone there, it is filled in and locked; otherwise the zone stays
     a free choice, as before. The server applies the same rule on save. */
  const STATE_ZONES = (function () {
    const el = g('lmStateZones');
    const map = {};
    if (!el) return map;
    try {
      const raw = JSON.parse(el.textContent) || {};
      Object.keys(raw).forEach(function (k) { map[k.trim().toLowerCase()] = raw[k]; });
    } catch (e) { /* no map: zone stays manual */ }
    return map;
  })();

  function syncZoneFromState() {
    const st = g('efield_state'), zn = g('efield_zone');
    if (!st || !zn) return;
    const zone = STATE_ZONES[(st.value || '').trim().toLowerCase()];
    const hint = g('zoneAutoHint');
    if (zone) {
      const known = [...zn.options].some(function (o) { return o.value === zone; });
      if (!known) zn.add(new Option(zone, zone));
      zn.value = zone;
      zn.classList.remove('error');
      const err = qs('[data-err="zone"]'); if (err) err.textContent = '';
    }
    // Locked, not disabled: a disabled control would drop out of the form.
    zn.style.pointerEvents = zone ? 'none' : '';
    zn.style.background    = zone ? 'var(--bg)' : '';
    zn.tabIndex            = zone ? -1 : 0;
    if (hint) hint.style.display = zone ? 'inline' : 'none';
  }

  /* ═══ EDIT MODAL (centered popup — matches Performance Upload) ═══ */
  function _fillEditModal(loc) {
    state.editingId = loc.id;

    FORM_FIELDS.forEach(function (f) {
      const el = g('efield_' + f);
      if (!el) return;
      let val = loc[f];
      if (val == null && f === 'name') val = loc.location;
      if (val == null) val = '';
      if (f === 'is_active') el.value = val ? 'true' : 'false';
      else                   el.value = val;
    });

    syncZoneFromState();

    const displayName = loc.name || loc.location || '';
    if (g('editModalTitle'))    g('editModalTitle').textContent    = 'Edit Location';
    if (g('editModalSubtitle')) g('editModalSubtitle').textContent = 'Editing: ' + displayName;

    const form = g('locationEditForm');
    if (form) {
      qsa('.form-input,.form-select,.form-textarea', form).forEach(function (el) { el.classList.remove('error'); });
      qsa('.form-error', form).forEach(function (el) { el.textContent = ''; });
    }

    const ov = g('editModalOverlay');
    if (ov) ov.classList.add('open');
    document.body.style.overflow = 'hidden';
  }

  window.openEdit = function (id) {
    const loc = state.locations.find(function (l) { return l.id === id; });
    if (loc) {
      _fillEditModal(loc);
    } else {
      fetch(API.update + id + '/', { credentials: 'same-origin' })
        .then(function (r) { if (!r.ok) throw new Error('Not found'); return r.json(); })
        .then(function (data) { _fillEditModal(data); })
        .catch(function (e) { toast('Could not load location: ' + e.message, 'error'); });
    }
  };

  window.closeEditModal = function () {
    const ov = g('editModalOverlay');
    if (ov) ov.classList.remove('open');
    document.body.style.overflow = '';
    state.editingId = null;
  };

  // Open the shared modal in CREATE mode (Add uses the same modal as Edit).
  window.openAdd = function () {
    state.editingId = null;
    const form = g('locationEditForm');
    if (form) {
      form.reset();
      qsa('.form-input,.form-select,.form-textarea', form).forEach(function (el) { el.classList.remove('error'); });
      qsa('.form-error', form).forEach(function (el) { el.textContent = ''; });
    }
    syncZoneFromState();
    if (g('editModalTitle'))    g('editModalTitle').textContent    = 'Add New Location';
    if (g('editModalSubtitle')) g('editModalSubtitle').textContent = 'Create a new location';
    const ov = g('editModalOverlay');
    if (ov) ov.classList.add('open');
    document.body.style.overflow = 'hidden';
  };

  window.submitEditModal = function (btn) {
    const form = g('locationEditForm');
    if (!validateForm(form)) return;

    const data = {};
    qsa('.form-input,.form-select,.form-textarea', form).forEach(function (el) {
      if (!el.name) return;
      const v = el.value.trim();
      data[el.name] = el.name === 'is_active' ? v === 'true' : v;
    });
    if (data.name !== undefined) data.location = data.name;

    const isEdit = !!state.editingId;
    const url    = isEdit ? API.update + state.editingId + '/' : API.create;
    const method = isEdit ? 'PUT' : 'POST';
    const orig = btn.innerHTML;
    btn.innerHTML = '<span class="loading-spinner"></span> Saving…'; btn.disabled = true;

    fetch(url, {
      method: method, credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF },
      body: JSON.stringify(data),
    })
      .then(function (r) { return r.json().then(function (result) { return { ok: r.ok, result: result }; }); })
      .then(function (res) {
        const succeeded = res.result.success === true || (res.ok && res.result.success !== false);
        if (!succeeded) {
          toast(res.result.message || res.result.detail || 'Validation failed', 'error');
          return;
        }
        toast(res.result.message || (isEdit ? 'Location updated!' : 'Location created!'), 'success');
        closeEditModal();
        loadList();
      })
      .catch(function (e) { toast('Server error: ' + e.message, 'error'); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  function resetFilters() {
    state.search = ''; state.zoneFilter = ''; state.page = 1;
    const se = g('listSearch'); if (se) se.value = '';
    qsa('.filter-pill[data-zone]').forEach(function (b) { b.classList.remove('active'); });
    const ap = qs('.filter-pill[data-zone=""]'); if (ap) ap.classList.add('active');
  }

  function validateForm(form) {
    let valid = true;
    qsa('[required]', form).forEach(function (el) {
      const err = form.querySelector('[data-err="' + el.name + '"]');
      const empty = el.type === 'checkbox' ? false : !el.value.trim();
      el.classList.toggle('error', empty);
      if (err) err.textContent = empty ? 'This field is required' : '';
      if (empty) valid = false;
    });
    return valid;
  }

  function handleFormErrors(errors) {
    if (!errors || typeof errors !== 'object') return;
    Object.entries(errors).forEach(function (entry) {
      const field = entry[0], msgs = entry[1];
      const el  = g('field_' + field);
      const err = qs('[data-err="' + field + '"]');
      if (el)  el.classList.add('error');
      if (err) err.textContent = Array.isArray(msgs) ? msgs[0] : msgs;
    });
  }

  /* ═══ DELETE MODAL ═══════════════════════════════ */
  window.openDelete = function (id) {
    const loc = state.locations.find(function (l) { return l.id === id; });
    if (!loc) return;
    state.deleteId = id;
    const rowsEl = g('deleteModalRows');
    if (rowsEl) {
      const displayName = loc.name || loc.location || '—';
      rowsEl.innerHTML = [
        ['Name', displayName],
        ['State', loc.state || '—'], ['Zone', loc.zone || '—'], ['Pincode', loc.pincode || '—'],
      ].map(function (pair) {
        return '<div class="lmodal-record-row">' +
          '<span class="lmodal-record-lbl">' + pair[0] + '</span>' +
          '<span class="lmodal-record-val">' + escHtml(String(pair[1])) + '</span></div>';
      }).join('');
    }
    const ov = g('deleteModalOverlay'); if (ov) ov.classList.add('open');
  };

  window.closeDeleteModal = function () {
    const ov = g('deleteModalOverlay'); if (ov) ov.classList.remove('open');
    state.deleteId = null;
  };

  window.confirmDelete = function (btn) {
    if (!state.deleteId) return;
    const orig = btn.innerHTML;
    btn.innerHTML = '<span class="loading-spinner"></span> Deleting…'; btn.disabled = true;
    fetch(API.delete + state.deleteId + '/', {
      method: 'DELETE', credentials: 'same-origin',
      headers: { 'X-CSRFToken': CSRF },
    })
      .then(function (r) {
        if (!r.ok) throw new Error('Delete failed');
        toast('Location deleted', 'success');
        closeDeleteModal();
        loadList();
      })
      .catch(function (e) { toast('Could not delete: ' + e.message, 'error'); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  /* ═══ TAB 3 — BULK UPLOAD ════════════════════════ */
  function initDropZone() {
    LogiTable.initDropZone({
      dropZoneId:  'dropZone',
      fileInputId: 'fileInput',
      onFile:      handleFile,
    });
  }

  window.onFileInput = function (input) { if (input.files[0]) handleFile(input.files[0]); };

  function handleFile(file) {
    LogiTable.handleFile(file, {
      nameId: 'fileSelectedName',
      sizeId: 'fileSelectedSize',
      rowId:  'fileSelectedRow',
      zoneId: 'dropZone',
      refId:  'uploadFileRef',
      onError: function (msg) { toast(msg, 'error'); },
    });
  }

  window.clearFile = function () {
    LogiTable.clearFile({
      rowId:   'fileSelectedRow',
      zoneId:  'dropZone',
      inputId: 'fileInput',
      refId:   'uploadFileRef',
    });
  };

  /* ── Loader ──────────────────────────────────────────────────────────────
     Shown while the file is read. The read happens inside the upload request,
     so there is no progress to report yet — an indeterminate bar is honest
     about that, where a percentage would be invented. */
  function showLoader(file, title) {
    const el = g('lmLoader');
    if (!el) return;
    g('lmLoaderTitle').textContent = title || 'Reading your file…';
    g('lmLoaderFile').textContent = file
      ? file.name + '  ·  ' + (file.size / 1048576).toFixed(1) + ' MB'
      : '';
    el.hidden = false;
    document.body.classList.add('lm-locked');
  }

  function hideLoader() {
    const el = g('lmLoader');
    if (!el) return;
    el.hidden = true;
    document.body.classList.remove('lm-locked');
  }

  window.submitUpload = function (btn) {
    const fi = g('fileInput'), ref = g('uploadFileRef');
    const file = (fi && fi.files[0]) || (ref && ref._file) || null;
    if (!file) { toast('Please select a file first', 'warning'); return; }
    const fd = new FormData(); fd.append('file', file);
    const orig = btn.innerHTML;
    btn.innerHTML = '<span class="loading-spinner"></span> Checking…';
    btn.disabled = true;
    showLoader(file, 'Reading your file…');

    fetch(API.upload, { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': CSRF }, body: fd })
      .then(readJson)
      .then(function (res) {
        if (!res.ok) throw new Error(res.data.message || res.data.detail || 'Upload failed');

        /* A sheet too big to draw row by row is checked by a background job
           instead. It writes nothing — the page watches, then offers Import. */
        if (res.data.mode === 'background') {
          toast(res.data.message, 'info');
          watchImport(res.data.upload_id);
          return;
        }

        state.uploadPreview = res.data;
        renderPreview(res.data);
        switchLmTab('tab-preview');
        toast('File checked — review before importing', 'info');
      })
      .catch(function (e) { toast('Upload error: ' + e.message, 'error'); })
      .finally(function () {
        hideLoader();
        btn.innerHTML = orig; btn.disabled = false;
      });
  };

  /* ── Background job progress ─────────────────────────────────────────────
     Polls the job row the worker is updating. Two seconds is often enough to
     look live without asking a question the answer to which changes every few
     thousand rows; the interval backs off once the job is clearly long. */
  let importTimer = null;
  let clockTimer  = null;
  let clockBase   = 0;     // server-reported seconds at the last poll
  let clockSince  = 0;     // Date.now() at that poll
  let pendingCommit = null; // the checked job the Confirm button would write

  function mmss(total) {
    total = Math.max(0, Math.round(total));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const sec = total % 60;
    const pad = function (n) { return n < 10 ? '0' + n : '' + n; };
    return h ? h + ':' + pad(m) + ':' + pad(sec) : m + ':' + pad(sec);
  }

  /* The clock ticks locally between polls. Polling every two (then five)
     seconds would otherwise make the elapsed time jump, which reads as a
     stalled job rather than a slow one. */
  function startClock() {
    stopClock();
    clockTimer = setInterval(function () {
      const el = g('importElapsed');
      if (el) el.textContent = mmss(clockBase + (Date.now() - clockSince) / 1000);
    }, 1000);
  }

  function stopClock() {
    if (clockTimer) { clearInterval(clockTimer); clockTimer = null; }
  }

  function watchImport(uploadId) {
    const panel = g('importPanel');
    if (!panel) return;

    /* The wait and the result belong on the same screen. A check that runs
       for two minutes under the upload form, then puts its answer on another
       tab, asks the viewer to go looking for it. */
    switchLmTab('tab-preview');
    panel.hidden = false;
    panel.classList.remove('is-done', 'is-failed');
    g('problemPanel').hidden = true;
    g('previewBody').hidden = true;
    g('importRejects').hidden = true;
    setConfirmBar('Checking the file — nothing has been saved.', '', false);
    if (importTimer) clearInterval(importTimer);

    clockBase = 0; clockSince = Date.now();
    startClock();

    let ticks = 0;
    const poll = function () {
      fetch(API.uploadStatus + uploadId + '/', { credentials: 'same-origin' })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          if (!d.success) return;
          ticks += 1;
          clockBase = d.seconds || 0; clockSince = Date.now();
          paintImport(d);

          if (!d.running) {
            clearInterval(importTimer);
            importTimer = null;
            stopClock();
            const el = g('importElapsed');
            if (el) el.textContent = mmss(d.seconds || 0);
            finishJob(d);
            return;
          }

          /* Slow the polling down on a long job: after two minutes the bar
             moving every five seconds tells the viewer just as much. */
          if (ticks === 60) {
            clearInterval(importTimer);
            importTimer = setInterval(poll, 5000);
          }
        })
        .catch(function () { /* a dropped poll is not worth a toast */ });
    };

    poll();
    importTimer = setInterval(poll, 2000);
  }

  /* What happens when a job stops depends on which pass it was: a check ends
     by asking a question, an import ends by being over. */
  function finishJob(d) {
    if (d.status !== 'COMPLETED') {
      toast('Job failed — see the panel for details', 'error');
      return;
    }

    if (d.dry_run) {
      paintCheckTiles(d);
      renderProblems(d);

      if (d.can_commit) {
        pendingCommit = d.upload_id;
        setConfirmBar(
          '<strong>' + fmt(d.writable) + '</strong> rows ready to write · ' +
          '<strong>' + fmt((d.duplicates || 0) + (d.errors || 0)) +
          '</strong> will be skipped. Nothing has been saved yet.',
          fmt(d.writable) + ' rows', true);
        toast('Check finished — review, then press Confirm Import', 'info');
      } else {
        pendingCommit = null;
        setConfirmBar('Nothing in this file can be imported — every row was ' +
                      'rejected or already exists.', '', false);
        toast('Check finished — nothing to import', 'warning');
      }
      return;
    }

    /* The import pass. There is no decision left to offer — but rows it
       rejected are still worth taking away, so the panel is drawn for the
       download even though the row list is empty on this pass. */
    pendingCommit = null;
    renderProblems(d);
    setConfirmBar('<strong>' + fmt(d.created) + '</strong> created · ' +
                  '<strong>' + fmt(d.updated) + '</strong> updated · ' +
                  '<strong>' + fmt((d.duplicates || 0) + (d.errors || 0)) +
                  '</strong> skipped.', '', false);
    toast('Imported — ' + fmt(d.created) + ' created, ' + fmt(d.updated) + ' updated',
          'success');
    if (typeof loadList === 'function') loadList();
  }

  /* The tiles, filled from a finished check rather than from a row list —
     a 600,000-row sheet never has its rows in the page to count. */
  function paintCheckTiles(d) {
    animateVal(g('prevTotal'), d.total_rows || 0);
    animateVal(g('prevNew'),   d.created    || 0);
    animateVal(g('prevUpd'),   d.updated    || 0);
    animateVal(g('prevDup'),   d.duplicates || 0);
    animateVal(g('prevWarn'),  d.errors     || 0);
  }

  function setConfirmBar(html, count, enabled) {
    const info = g('confirmInfo');
    if (info) info.innerHTML = html;
    const cnt = g('commitCount');
    if (cnt) cnt.textContent = count || '';
    const btn = g('confirmBtn');
    if (btn) {
      btn.disabled = !enabled;
      btn.classList.toggle('is-armed', !!enabled);
    }
  }

  /* One button, two flows. A small sheet has its decided rows in the page and
     confirms against the session token; a large one was checked by a worker
     and commits by job id. The user pressed the same button either way. */
  window.runImport = function (btn) {
    if (pendingCommit) return commitImport(btn);
    if (state.uploadPreview) return confirmImport(btn);
    toast('Upload a file first', 'warning');
  };

  function commitImport(btn) {
    const orig = btn.innerHTML;
    btn.innerHTML = '<span class="loading-spinner"></span> Starting…';
    btn.disabled = true;
    fetch(API.commit + pendingCommit + '/', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'X-CSRFToken': CSRF },
    })
      .then(readJson)
      .then(function (res) {
        if (!res.ok) throw new Error(res.data.message || 'Import failed to start');
        pendingCommit = null;
        g('problemPanel').hidden = true;
        toast(res.data.message, 'info');
        watchImport(res.data.upload_id);
      })
      .catch(function (e) {
        toast('Import error: ' + e.message, 'error');
        btn.innerHTML = orig; btn.disabled = false;
      });
  }

  function fmt(n) {
    return (n || 0).toLocaleString();
  }

  function paintImport(d) {
    const pct = d.progress_pct || 0;
    g('importFill').style.width = pct + '%';
    g('importPct').textContent = pct + '%';
    g('importPhase').textContent =
      (d.dry_run ? 'Checking · ' : 'Importing · ') + (d.phase_label || d.phase || '');

    const rows = g('importRows');
    rows.textContent = d.total_rows
      ? fmt(d.processed_rows) + ' of ' + fmt(d.total_rows) + ' rows'
      : 'Preparing…';

    /* An estimate, and labelled as one. Rows do not cost the same — writing
       is slower than checking — so this is a guide, not a promise. */
    const eta = g('importEta');
    if (d.running && d.processed_rows > 500 && d.total_rows && d.seconds) {
      const rate = d.processed_rows / Math.max(d.seconds, 1);
      const left = (d.total_rows - d.processed_rows) / Math.max(rate, 1);
      eta.textContent = left > 3 ? '~' + mmss(left) + ' left' : 'almost done';
    } else {
      eta.textContent = '';
    }

    /* The tiles above are the running total now, so they move with the bar
       instead of appearing only at the end. The chip strip that used to sit
       here said the same thing twice. */
    paintCheckTiles(d);

    const panel = g('importPanel');
    panel.classList.toggle('is-done',   d.status === 'COMPLETED');
    panel.classList.toggle('is-failed', d.status === 'FAILED');
    panel.classList.toggle('is-check',  !!d.dry_run);

    g('importNote').textContent = d.running
      ? (d.dry_run
          ? 'Checking only — nothing is being written.'
          : 'This keeps running if you close the page.')
      : '';

    /* The rejected-row detail only exists once the job has finished. */
    const log = g('importLog');
    if (!d.running && d.message) {
      log.hidden = false;
      log.textContent = d.message;
    }

  }

  /* ── Large sheets in the review table ────────────────────────────────────
     The updates, duplicates and rejects a finished check found, in the same
     table a small sheet uses. New rows are a count on the tiles, not a list. */
  function renderProblems(d) {
    const rows  = d.sample_rows || [];
    const total = d.sample_total || rows.length;

    if (!rows.length && !d.rejects_url) { resetReview(); return; }

    /* The import pass: no row list, but the rows it rejected are still worth
       taking away. */
    if (!rows.length) {
      showReviewHead('Rejected rows',
        fmt(d.errors || 0) + ' rejected rows — download them to see why each one failed.',
        d.rejects_url);
      g('previewBody').hidden = true;
      return;
    }

    showReviewHead('Rows that need your attention',
      (rows.length < total
        ? 'Showing ' + fmt(rows.length) + ' of ' + fmt(total) + ' — up to ' +
          fmt(d.sample_limit) + ' of each kind. '
        : fmt(total) + (total === 1 ? ' row' : ' rows') + ' to update, repeated or rejected. ') +
      'New rows are counted above, not listed.',
      d.rejects_url);
    mountReview(rows, false);
  }

  window.downloadSample = function () {
    const csv = [
      'name,state,zone,pincode,courier_code,courier_name,mode,rate,tat,oda_nonoda,min_weight,service_type,is_active',
      'New Delhi HQ,New Delhi,North Delhi,Delhi,North,110001,DTDC001,DTDC,Express,50.00,1,NONODA,0.5,Standard,true',
      'Ahmedabad Branch,Ahmedabad,Ahmedabad,Gujarat,West,380001,BLUD01,Bluedart,Express,45.00,2,NONODA,0.5,Standard,true',
    ].join('\n');
    const a = document.createElement('a');
    a.href = 'data:text/csv,' + encodeURIComponent(csv);
    a.download = 'location_master_sample.csv';
    a.click();
    toast('Sample CSV downloaded', 'success');
  };

  /* ═══ TAB 4 — IMPORT PREVIEW ════════════════════ */
  let previewTable = null;
  let emptyPreviewHtml = '';   // the "upload a file first" state, kept for reset

  // status -> [rowClass, icon, label]
  const PREV_STATUS = {
    ok:        ['ok',  'fa-plus',  'New'],
    update:    ['upd', 'fa-sync',  'Update'],
    duplicate: ['dup', 'fa-clone', 'Duplicate'],
    error:     ['err', 'fa-times', 'Rejected'],
  };
  function previewStatusBadge(row) {
    const info = PREV_STATUS[row.status] || PREV_STATUS.error;
    return '<span class="prev-status ' + info[0] + '"><i class="fas ' + info[1] + '"></i> ' + info[2] + '</span>';
  }

  function cell(r, key) { return (r.data || {})[key] || ''; }

  const REVIEW_COLUMNS = [
    { key: 'row',  label: '#',      width: '56px',  sortable: true,
      value: function (r) { return r.row; }, className: 'prev-row-num' },
    { key: 'name', label: 'Name',   width: '1.4fr', sortable: true, searchable: true,
      value:  function (r) { return cell(r, 'name') || cell(r, 'location'); },
      render: function (r) { return '<span class="tbl-id">' + escHtml(cell(r, 'name') || cell(r, 'location') || '—') + '</span>'; } },
    { key: 'state', label: 'State', width: '1fr',   sortable: true, searchable: true,
      value:  function (r) { return cell(r, 'state'); },
      render: function (r) { return escHtml(cell(r, 'state') || '—'); } },
    { key: 'zone', label: 'Zone',   width: '90px',  sortable: true,
      value:  function (r) { return cell(r, 'zone'); },
      render: function (r) { return '<span class="badge badge-blue">' + escHtml(cell(r, 'zone') || '—') + '</span>'; } },
    { key: 'pin',  label: 'Pincode', width: '100px', sortable: true, searchable: true,
      value:  function (r) { return cell(r, 'pincode'); },
      render: function (r) { return '<span class="tbl-id">' + escHtml(String(cell(r, 'pincode') || '—')) + '</span>'; } },
    { key: 'courier', label: 'Courier', width: '1fr', sortable: true, searchable: true,
      value:  function (r) { return cell(r, 'courier_name') || cell(r, 'courier_code'); },
      render: function (r) { return escHtml(cell(r, 'courier_name') || cell(r, 'courier_code') || '—'); } },
    { key: 'mode', label: 'Mode',   width: '90px',  sortable: true,
      value:  function (r) { return cell(r, 'mode'); },
      render: function (r) { return escHtml(cell(r, 'mode') || '—'); } },
    { key: 'status', label: 'Status', width: '110px', sortable: true,
      value: function (r) { return r.status; }, render: previewStatusBadge },
    { key: 'reason', label: 'Reason', width: '1.6fr', sortable: true, searchable: true,
      value:  function (r) { return r.message || ''; },
      render: function (r) {
        if (!r.message) return '<span class="tbl-sub">—</span>';
        var color = r.status === 'error' ? 'var(--red)'
                  : r.status === 'update' ? 'var(--blue)'
                  : 'var(--text-muted)';
        return '<span style="font-size:12px;color:' + color + '">' + escHtml(r.message) + '</span>';
      } },
  ];

  /* The one review table, for a small sheet's every row and a large sheet's
     check alike. Rebuilt each time so the filter counts match the rows, and
     so a large sheet — which never lists its new rows — has no New filter. */
  function mountReview(rows, withNew) {
    const filters = [{ key: 'all', label: 'All (' + fmt(rows.length) + ')',
                       test: function () { return true; } }];
    ['ok', 'update', 'duplicate', 'error'].forEach(function (status) {
      if (status === 'ok' && !withNew) return;
      const n = rows.filter(function (r) { return r.status === status; }).length;
      filters.push({ key: status, label: PREV_STATUS[status][2] + ' (' + fmt(n) + ')',
                     test: function (r) { return r.status === status; } });
    });

    if (previewTable) previewTable.destroy();
    previewTable = LogiTable.createDataTable({
      mount:    'previewBody',
      data:     rows,
      pageSize: 15,
      perPage:  [15, 25, 50, 100],
      search:   true,
      rowClass: function (r) { return (PREV_STATUS[r.status] || PREV_STATUS.error)[0]; },
      filters:  filters,
      columns:  REVIEW_COLUMNS,
    });
    g('previewBody').hidden = false;
  }

  function showReviewHead(title, sub, rejectsUrl) {
    g('problemTitle').textContent = title;
    g('problemSub').textContent = sub;
    const link = g('importRejects');
    if (rejectsUrl) { link.hidden = false; link.href = rejectsUrl; }
    else            { link.hidden = true; link.removeAttribute('href'); }
    g('problemPanel').hidden = false;
  }

  function resetReview() {
    if (previewTable) { previewTable.destroy(); previewTable = null; }
    g('problemPanel').hidden = true;
    const body = g('previewBody');
    body.innerHTML = emptyPreviewHtml;
    body.hidden = false;
  }

  function renderPreview(data) {
    const rows = data.rows || [];
    const ok  = rows.filter(function (r) { return r.status === 'ok'; }).length;
    const upd = rows.filter(function (r) { return r.status === 'update'; }).length;
    const dup = rows.filter(function (r) { return r.status === 'duplicate'; }).length;
    const err = rows.filter(function (r) { return r.status === 'error'; }).length;
    animateVal(g('prevTotal'), rows.length);
    animateVal(g('prevNew'),   ok);
    animateVal(g('prevUpd'),   upd);
    animateVal(g('prevDup'),   dup);
    animateVal(g('prevWarn'),  err);

    /* The small-sheet path owns the tab: no job panel, no leftover check from
       a previous large file. */
    pendingCommit = null;
    g('importPanel').hidden = true;

    showReviewHead('All rows in this file',
      fmt(rows.length) + (rows.length === 1 ? ' row' : ' rows') +
      ' — filter by what will happen to each one.',
      err ? data.rejects_url : null);
    mountReview(rows, true);

    setConfirmBar(
      '<strong>' + fmt(ok) + '</strong> new · <strong>' + fmt(upd) +
      '</strong> to update · <strong>' + fmt(dup + err) + '</strong> skipped',
      fmt(ok + upd) + ' rows', (ok + upd) > 0);
  }

  window.confirmImport = function (btn) {
    if (!state.uploadPreview) { toast('No preview data', 'warning'); return; }
    const orig = btn.innerHTML;
    btn.innerHTML = '<span class="loading-spinner"></span> Importing…'; btn.disabled = true;
    fetch(API.confirm, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF },
      body: JSON.stringify({ token: state.uploadPreview.token }),
    })
      .then(readJson)
      .then(function (res) {
        if (!res.ok) throw new Error(res.data.message || res.data.detail || 'Import failed');
        toast((res.data.created || 0) + ' added · ' + (res.data.updated || 0) + ' updated', 'success');
        state.uploadPreview = null;
        resetFilters();
        clearFile();
        showTab('tab-list');
        loadList();
      })
      .catch(function (e) { toast('Import error: ' + e.message, 'error'); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  window.cancelImport = function () {
    state.uploadPreview = null;
    pendingCommit = null;
    stopClock();
    if (importTimer) { clearInterval(importTimer); importTimer = null; }
    g('importPanel').hidden = true;
    resetReview();
    setConfirmBar('Upload a file to see import summary.', '', false);
    ['prevTotal', 'prevNew', 'prevUpd', 'prevDup', 'prevWarn'].forEach(function (id) {
      const el = g(id); if (el) el.textContent = '—';
    });
    clearFile();
    switchLmTab('tab-upload');
    toast('Cancelled — nothing was imported');
  };

  /* ─── INIT ────────────────────────────────────── */
  document.addEventListener('DOMContentLoaded', function () {

    const stateSel = g('efield_state');
    if (stateSel) stateSel.addEventListener('change', syncZoneFromState);

    qsa('.lm-tab-content').forEach(function (c) {
      const on = c.id === 'tab-list';
      c.classList.toggle('active', on);
      c.style.display = on ? 'block' : 'none';
    });
    qsa('.lm-tab-btn').forEach(function (b) {
      b.classList.toggle('active', b.dataset.tab === 'tab-list');
    });

    qsa('.fi').forEach(function (el) { el.style.opacity = '1'; });

    const pb = g('previewBody');
    if (pb) emptyPreviewHtml = pb.innerHTML;

    loadList();
    initDropZone();

    /* ── Advanced Filter init ── */
    if (typeof AdvFilter !== 'undefined') {
      advFilter = new AdvFilter({
        searchWrapId: 'lmSearchWrap',
        chipsId:      'lmAdvChips',
        onApply: function () { state.page = 1; applyFilters(); },
        fields: [
          { key: 'pincode',     label: 'Pincode',       type: 'text'   },
          { key: 'name',        label: 'Location Name', type: 'text'   },
          { key: 'state_name',  label: 'State',         type: 'select',
            options: ((window.LP_MASTERS && LP_MASTERS.states) || []).map(function (s) { return { v: s, l: s }; }) },
          { key: 'zone',        label: 'Zone',          type: 'select',
            options: ((window.LP_MASTERS && LP_MASTERS.zones) || []).map(function (z) { return { v: z, l: z }; }) },
          { key: 'courier_name', label: 'Courier Name', type: 'select',
            options: ((window.LP_MASTERS && LP_MASTERS.couriers) || []).map(function (c) { return { v: c.name, l: c.name }; }) },
          { key: 'mode',         label: 'Mode',         type: 'select',
            options: ((window.LP_MASTERS && LP_MASTERS.modes) || []).map(function (m) { return { v: m, l: m }; }) },
          { key: 'is_active', label: 'Status', type: 'select',
            options: [
              { v: 'true',  l: 'Active'   },
              { v: 'false', l: 'Inactive' },
            ]
          },
        ],
      });
    }

    const ov = g('deleteModalOverlay');
    if (ov) ov.addEventListener('click', function (e) { if (e.target === ov) closeDeleteModal(); });
    const eov = g('editModalOverlay');
    if (eov) eov.addEventListener('click', function (e) { if (e.target === eov) closeEditModal(); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { closeDeleteModal(); closeEditModal(); } });

    qsa('.form-input, .form-select').forEach(function (el) {
      el.addEventListener('input', function () {
        if (el.classList.contains('error') && el.value.trim()) {
          el.classList.remove('error');
          const err = qs('[data-err="' + el.name + '"]');
          if (err) err.textContent = '';
        }
      });
    });

    let st;
    const se = g('listSearch');
    if (se) se.addEventListener('input', function () {
      clearTimeout(st);
      st = setTimeout(function () { onListSearch(se.value); }, 350);
    });
  });

})();
