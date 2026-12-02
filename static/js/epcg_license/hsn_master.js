/* ═══════════════════════════════════════════════════════
   hsn_master.js
   EPCG HSN Master — BCD / SWS / IGST / EIDC rates per HSN code, for all
   countries (blank country) or one. Part I fills machine rates from it.
   Same shape as the Port Master; uses the shared components: master_page,
   data_table, modal, adv_filter.
═══════════════════════════════════════════════════════ */

(function () {
  'use strict';

  const API = HM_CONFIG.urls;
  const CSRF = LogiTable.getCookie('csrftoken');
  const FORM_FIELDS = ['hsn_code', 'bcd_percent', 'sws_percent', 'igst_percent',
                       'eidc_percent', 'country'];
  const PERCENTS = ['bcd_percent', 'sws_percent', 'igst_percent', 'eidc_percent'];
  const ALL_COUNTRIES = 'All countries';

  function readJson(id) {
    const el = document.getElementById(id);
    try { return el ? JSON.parse(el.textContent) : []; } catch (e) { return []; }
  }
  const COUNTRIES = readJson('hmCountries');

  let advFilter = null;
  let previewTable = null;

  let state = {
    rates:         [],
    allRates:      [],
    page:          1,
    perPage:       15,
    search:        '',
    editingId:     null,
    deleteId:      null,
    uploadPreview: null,
    totalCount:    0,
  };

  function g(id)         { return document.getElementById(id); }
  function qs(sel, ctx)  { return (ctx || document).querySelector(sel); }
  function qsa(sel, ctx) { return [...(ctx || document).querySelectorAll(sel)]; }
  function urlFor(tpl, id) { return tpl.replace('/0/', '/' + id + '/'); }

  const escHtml    = LogiTable.escHtml;
  const animateVal = LogiTable.animateVal;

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
      const on = c.id === tabId;
      c.classList.toggle('active', on);
      c.style.display = on ? 'block' : 'none';
    });
  }

  window.switchLmTab = function (tabId) {
    showTab(tabId);
    if (tabId === 'tab-list') loadList();
  };

  /* ═══ LIST ═══════════════════════════════════════ */
  function applyFilters() {
    const q = state.search.toLowerCase().trim();
    let filtered = state.allRates;
    if (advFilter) filtered = advFilter.filterData(filtered);
    if (q) {
      filtered = filtered.filter(function (p) {
        return p.hsn_code.includes(q) ||
               (p.country || ALL_COUNTRIES).toLowerCase().includes(q);
      });
    }

    state.totalCount = filtered.length;
    const totalPages = Math.max(1, Math.ceil(state.totalCount / state.perPage));
    if (state.page > totalPages) state.page = totalPages;
    const start = (state.page - 1) * state.perPage;
    state.rates = filtered.slice(start, start + state.perPage);

    renderTable();
    LogiTable.renderPagination(state);

    const sel = g('lmPerPageSelect');
    if (sel && parseInt(sel.value, 10) !== state.perPage) sel.value = state.perPage;

    animateVal(g('statTotal'), state.totalCount);
    animateVal(g('statCodes'),
      new Set(filtered.map(function (p) { return p.hsn_code; })).size);
    animateVal(g('statCountry'),
      filtered.filter(function (p) { return p.country; }).length);

    const badge = g('recordCountBadge');
    if (badge) badge.textContent =
      state.totalCount.toLocaleString('en-IN') + ' record' + (state.totalCount !== 1 ? 's' : '');
  }

  function loadList() {
    const wrap = g('listLoading');
    if (wrap) wrap.style.display = 'block';
    fetch(API.list, { credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw new Error('Server ' + r.status); return r.json(); })
      .then(function (data) {
        state.allRates = data.data || [];
        state.page = 1;
        applyFilters();
      })
      .catch(function (e) { toast('Could not load HSN rates: ' + e.message, 'error'); })
      .finally(function () { if (wrap) wrap.style.display = 'none'; });
  }
  window.loadList = loadList;

  function pct(label, v) {
    return '<div class="hm-pct"><span class="hm-pct-lbl">' + label + '</span>' +
      (v === '' ? '<span class="tbl-sub">—</span>' : escHtml(v) + '%') + '</div>';
  }

  function renderTable() {
    const body = g('tblBody');
    if (!body) return;
    if (!state.rates.length) {
      body.innerHTML = '<div class="empty-state"><i class="fas fa-percent"></i>' +
        '<p>No HSN rates found. <a href="javascript:void(0)" onclick="openAdd()" style="color:var(--blue)">Add one</a> or adjust filters.</p></div>';
      return;
    }
    body.innerHTML = state.rates.map(function (p, i) {
      return '<div class="tbl-row" style="animation-delay:' + (i * 0.03) + 's">' +
        '<div class="tbl-id">#' + p.id + '</div>' +
        '<div><span class="badge badge-blue">' + escHtml(p.hsn_code) + '</span></div>' +
        pct('BCD', p.bcd_percent) + pct('SWS', p.sws_percent) +
        pct('IGST', p.igst_percent) + pct('EIDC', p.eidc_percent) +
        '<div>' + (p.country ? escHtml(p.country)
                             : '<span class="badge badge-green">' + ALL_COUNTRIES + '</span>') + '</div>' +
        '<div class="tbl-actions">' +
          '<button class="tbl-btn edit" onclick="openEdit(' + p.id + ')"><i class="fas fa-pencil-alt"></i> Edit</button>' +
          '<button class="tbl-btn del" onclick="openDelete(' + p.id + ')" aria-label="Delete"><i class="fas fa-trash"></i></button>' +
        '</div></div>';
    }).join('');
  }

  window.goPage = function (p) {
    const totalPages = Math.ceil(state.totalCount / state.perPage);
    if (p < 1 || p > totalPages) return;
    state.page = p; applyFilters();
  };

  window.onLmPerPageChange = function (val) {
    state.perPage = parseInt(val, 10);
    state.page = 1;
    applyFilters();
  };

  function findRate(id) {
    return state.allRates.find(function (x) { return x.id === id; });
  }

  /* ═══ ADD / EDIT MODAL ═══════════════════════════ */
  function clearFormErrors(form) {
    qsa('.form-input', form).forEach(function (el) { el.classList.remove('error'); });
    qsa('.form-error', form).forEach(function (el) { el.textContent = ''; });
  }

  function openModal(title, subtitle) {
    g('editModalTitle').textContent = title;
    g('editModalSubtitle').textContent = subtitle;
    g('editModalOverlay').classList.add('open');
    document.body.style.overflow = 'hidden';
    setTimeout(function () { g('efield_hsn_code').focus(); }, 50);
  }

  window.openAdd = function () {
    state.editingId = null;
    const form = g('hsnEditForm');
    form.reset();
    clearFormErrors(form);
    openModal('Add HSN Rate', 'Leave country blank for a rate that applies to every country');
  };

  window.openEdit = function (id) {
    const p = findRate(id);
    if (!p) { toast('Could not load HSN rate', 'error'); return; }
    state.editingId = id;
    const form = g('hsnEditForm');
    clearFormErrors(form);
    FORM_FIELDS.forEach(function (f) { g('efield_' + f).value = p[f] || ''; });
    openModal('Edit HSN Rate', 'Editing: ' + p.hsn_code + ' (' + (p.country || ALL_COUNTRIES) + ')');
  };

  window.closeEditModal = function () {
    g('editModalOverlay').classList.remove('open');
    document.body.style.overflow = '';
    state.editingId = null;
  };

  function fieldError(form, name, message) {
    g('efield_' + name).classList.add('error');
    qs('[data-err="' + name + '"]', form).textContent = message;
  }

  function validateForm(form) {
    let valid = true;
    qsa('[required]', form).forEach(function (el) {
      const err = form.querySelector('[data-err="' + el.name + '"]');
      const empty = !el.value.trim();
      el.classList.toggle('error', empty);
      if (err) err.textContent = empty ? 'This field is required' : '';
      if (empty) valid = false;
    });
    PERCENTS.forEach(function (f) {
      const v = g('efield_' + f).value.trim();
      if (!v) return;
      const n = Number(v.replace(/,/g, ''));
      if (isNaN(n) || n < 0 || n > 100) {
        fieldError(form, f, 'Enter a percentage between 0 and 100');
        valid = false;
      }
    });
    const country = g('efield_country').value.trim().toLowerCase();
    if (country && !COUNTRIES.some(function (c) { return c.toLowerCase() === country; })) {
      fieldError(form, 'country', 'Pick a country from the list, or leave blank for all');
      valid = false;
    }
    // Duplicate HSN + country — checked here for a quick answer; the server
    // refuses it regardless.
    const code = g('efield_hsn_code').value.replace(/\D/g, '');
    const clash = code && state.allRates.some(function (p) {
      return p.hsn_code === code && (p.country || '').toLowerCase() === country &&
             p.id !== state.editingId;
    });
    if (clash) {
      fieldError(form, 'hsn_code',
        'This HSN already has a rate for ' + (country ? 'this country' : 'all countries'));
      valid = false;
    }
    return valid;
  }

  function handleFormErrors(errors) {
    if (!errors || typeof errors !== 'object') return;
    Object.entries(errors).forEach(function (entry) {
      const el = g('efield_' + entry[0]);
      const err = qs('[data-err="' + entry[0] + '"]');
      if (el) el.classList.add('error');
      if (err) err.textContent = Array.isArray(entry[1]) ? entry[1][0] : entry[1];
    });
  }

  window.submitEditModal = function (btn) {
    const form = g('hsnEditForm');
    if (!validateForm(form)) return;

    const data = {};
    FORM_FIELDS.forEach(function (f) { data[f] = g('efield_' + f).value.trim(); });

    const isEdit = !!state.editingId;
    const url = isEdit ? urlFor(API.update, state.editingId) : API.create;
    const orig = btn.innerHTML;
    btn.innerHTML = '<span class="loading-spinner"></span> Saving…'; btn.disabled = true;

    fetch(url, {
      method: isEdit ? 'PUT' : 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF },
      body: JSON.stringify(data),
    })
      .then(function (r) { return r.json().then(function (res) { return { ok: r.ok, res: res }; }); })
      .then(function (out) {
        if (!out.ok || out.res.success === false) {
          handleFormErrors(out.res.errors);
          toast(out.res.message || 'Validation failed', 'error');
          return;
        }
        toast(out.res.message || (isEdit ? 'HSN rate updated' : 'HSN rate created'), 'success');
        closeEditModal();
        loadList();
      })
      .catch(function (e) { toast('Server error: ' + e.message, 'error'); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  /* ═══ DELETE MODAL ═══════════════════════════════ */
  window.openDelete = function (id) {
    const p = findRate(id);
    if (!p) return;
    state.deleteId = id;
    g('deleteModalRows').innerHTML = [
      ['HSN Code', p.hsn_code], ['Country', p.country || ALL_COUNTRIES],
      ['BCD %', p.bcd_percent], ['SWS %', p.sws_percent],
      ['IGST %', p.igst_percent], ['EIDC %', p.eidc_percent || '—'],
    ].map(function (pair) {
      return '<div class="lmodal-record-row"><span class="lmodal-record-lbl">' + pair[0] +
        '</span><span class="lmodal-record-val">' + escHtml(String(pair[1])) + '</span></div>';
    }).join('');
    g('deleteModalOverlay').classList.add('open');
  };

  window.closeDeleteModal = function () {
    g('deleteModalOverlay').classList.remove('open');
    state.deleteId = null;
  };

  window.confirmDelete = function (btn) {
    if (!state.deleteId) return;
    const orig = btn.innerHTML;
    btn.innerHTML = '<span class="loading-spinner"></span> Deleting…'; btn.disabled = true;
    fetch(urlFor(API.delete, state.deleteId), {
      method: 'DELETE', credentials: 'same-origin', headers: { 'X-CSRFToken': CSRF },
    })
      .then(function (r) {
        if (!r.ok) throw new Error('Delete failed');
        toast('HSN rate deleted', 'success');
        closeDeleteModal();
        loadList();
      })
      .catch(function (e) { toast('Could not delete: ' + e.message, 'error'); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  /* ═══ BULK UPLOAD ════════════════════════════════ */
  function handleFile(file) {
    LogiTable.handleFile(file, {
      nameId: 'fileSelectedName', sizeId: 'fileSelectedSize', rowId: 'fileSelectedRow',
      zoneId: 'dropZone', refId: 'uploadFileRef',
      onError: function (msg) { toast(msg, 'error'); },
    });
  }

  window.onFileInput = function (input) { if (input.files[0]) handleFile(input.files[0]); };

  window.clearFile = function () {
    LogiTable.clearFile({ rowId: 'fileSelectedRow', zoneId: 'dropZone',
                          inputId: 'fileInput', refId: 'uploadFileRef' });
  };

  window.submitUpload = function (btn) {
    const fi = g('fileInput'), ref = g('uploadFileRef');
    const file = (fi && fi.files[0]) || (ref && ref._file) || null;
    if (!file) { toast('Please select a file first', 'warning'); return; }
    const fd = new FormData(); fd.append('file', file);
    const orig = btn.innerHTML;
    btn.innerHTML = '<span class="loading-spinner"></span> Uploading…'; btn.disabled = true;
    fetch(API.upload, { method: 'POST', credentials: 'same-origin',
                        headers: { 'X-CSRFToken': CSRF }, body: fd })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
      .then(function (res) {
        if (!res.ok) throw new Error(res.data.message || 'Upload failed');
        state.uploadPreview = res.data;
        renderPreview(res.data);
        switchLmTab('tab-preview');
        toast('File uploaded — review before importing', 'info');
      })
      .catch(function (e) { toast('Upload error: ' + e.message, 'error'); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  window.downloadSample = function () {
    const csv = ['hsn_code,bcd_percent,sws_percent,igst_percent,eidc_percent,country',
                 '84713010,7.5,10,18,,',
                 '84713010,10,10,18,,China',
                 '8479,7.5,10,18,5,'].join('\n');
    const a = document.createElement('a');
    a.href = 'data:text/csv,' + encodeURIComponent(csv);
    a.download = 'epcg_hsn_master_sample.csv';
    a.click();
    toast('Sample CSV downloaded', 'success');
  };

  /* ═══ IMPORT PREVIEW ═════════════════════════════ */
  const PREV_STATUS = {
    ok:        ['ok',  'fa-plus',  'New'],
    update:    ['upd', 'fa-sync',  'Update'],
    duplicate: ['dup', 'fa-clone', 'Duplicate'],
    error:     ['err', 'fa-times', 'Error'],
  };

  function previewStatusBadge(row) {
    const info = PREV_STATUS[row.status] || PREV_STATUS.error;
    return '<span class="prev-status ' + info[0] + '"><i class="fas ' + info[1] + '"></i> ' + info[2] + '</span>';
  }

  function textCol(key, label, width, blank) {
    return { key: key, label: label, width: width, sortable: true, searchable: true,
             value:  function (r) { return (r.data || {})[key] || ''; },
             render: function (r) { return escHtml((r.data || {})[key] || blank || '—'); } };
  }

  function renderPreview(data) {
    const rows = data.rows || [];
    const count = function (s) { return rows.filter(function (r) { return r.status === s; }).length; };
    const ok = count('ok'), upd = count('update'), dup = count('duplicate'), err = count('error');
    animateVal(g('prevTotal'), rows.length);
    animateVal(g('prevOk'), ok + upd);
    animateVal(g('prevWarn'), dup + err);

    if (previewTable) {
      previewTable.setData(rows);
    } else {
      previewTable = LogiTable.createDataTable({
        mount: 'previewBody', data: rows, pageSize: 15, perPage: [15, 25, 50, 100], search: true,
        rowClass: function (r) { return (PREV_STATUS[r.status] || PREV_STATUS.error)[0]; },
        filters: [
          { key: 'all', label: 'All',       test: function ()  { return true; } },
          { key: 'ok',  label: 'New',       test: function (r) { return r.status === 'ok'; } },
          { key: 'upd', label: 'Update',    test: function (r) { return r.status === 'update'; } },
          { key: 'dup', label: 'Duplicate', test: function (r) { return r.status === 'duplicate'; } },
          { key: 'err', label: 'Error',     test: function (r) { return r.status === 'error'; } },
        ],
        columns: [
          { key: 'row', label: '#', width: '56px', sortable: true,
            value: function (r) { return r.row; }, className: 'prev-row-num' },
          textCol('hsn_code', 'HSN Code', '120px'),
          textCol('bcd_percent', 'BCD %', '80px'),
          textCol('sws_percent', 'SWS %', '80px'),
          textCol('igst_percent', 'IGST %', '80px'),
          textCol('eidc_percent', 'EIDC %', '80px'),
          textCol('country', 'Country', '1fr', ALL_COUNTRIES),
          { key: 'status', label: 'Status', width: '110px', sortable: true,
            value: function (r) { return r.status; }, render: previewStatusBadge },
          { key: 'reason', label: 'Reason', width: '1.4fr', sortable: true, searchable: true,
            value: function (r) { return r.message || ''; },
            render: function (r) {
              if (!r.message) return '<span class="tbl-sub">—</span>';
              const color = r.status === 'error' ? 'var(--red)' : 'var(--text-muted)';
              return '<span style="font-size:12px;color:' + color + '">' + escHtml(r.message) + '</span>';
            } },
        ],
      });
    }

    g('confirmInfo').innerHTML = '<strong>' + ok + '</strong> new · <strong>' + upd +
      '</strong> updates · <strong>' + (dup + err) + '</strong> skipped';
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
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
      .then(function (res) {
        if (!res.ok) throw new Error(res.data.message || 'Import failed');
        toast((res.data.created || 0) + ' HSN rates added, ' + (res.data.updated || 0) + ' updated', 'success');
        state.uploadPreview = null;
        state.search = '';
        const se = g('listSearch'); if (se) se.value = '';
        clearFile();
        showTab('tab-list');
        loadList();
      })
      .catch(function (e) { toast('Import error: ' + e.message, 'error'); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  window.cancelImport = function () {
    state.uploadPreview = null;
    clearFile();
    switchLmTab('tab-upload');
    toast('Import cancelled');
  };

  /* ─── INIT ────────────────────────────────────── */
  document.addEventListener('DOMContentLoaded', function () {
    showTab('tab-list');
    qsa('.fi').forEach(function (el) { el.style.opacity = '1'; });

    loadList();
    LogiTable.initDropZone({ dropZoneId: 'dropZone', fileInputId: 'fileInput', onFile: handleFile });

    if (typeof AdvFilter !== 'undefined') {
      const opts = function (list) { return list.map(function (v) { return { v: v, l: v }; }); };
      advFilter = new AdvFilter({
        searchWrapId: 'lmSearchWrap',
        chipsId:      'lmAdvChips',
        onApply: function () { state.page = 1; applyFilters(); },
        fields: [
          { key: 'country', label: 'Country', type: 'select', options: opts(COUNTRIES) },
        ],
      });
    }

    const ov = g('deleteModalOverlay');
    ov.addEventListener('click', function (e) { if (e.target === ov) closeDeleteModal(); });
    const eov = g('editModalOverlay');
    eov.addEventListener('click', function (e) { if (e.target === eov) closeEditModal(); });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { closeDeleteModal(); closeEditModal(); }
    });

    qsa('.form-input').forEach(function (el) {
      el.addEventListener('input', function () {
        if (el.classList.contains('error') && el.value.trim()) {
          el.classList.remove('error');
          const err = qs('[data-err="' + el.name + '"]');
          if (err) err.textContent = '';
        }
      });
    });

    let timer;
    const se = g('listSearch');
    se.addEventListener('input', function () {
      clearTimeout(timer);
      timer = setTimeout(function () { state.search = se.value; state.page = 1; applyFilters(); }, 350);
    });
  });

})();
