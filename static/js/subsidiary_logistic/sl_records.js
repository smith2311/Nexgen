/* ═══════════════════════════════════════════════════════════════════════
   sl_records.js — browse and remove uploaded subsidiary logistics rows.

   Every row carries two identifiers: a running index (its position in the
   current listing, continuing across pages) and the database id, which is what
   every delete and restore actually sends. The index is for reading; the id is
   for acting. Sorting or filtering changes the index but never the id.

   Removal is a soft delete — the row leaves every dashboard figure at once and
   can be brought back from the Removed view.

   A row can also be corrected in place through the shared edit modal (the same
   one the Logistics Performance masters use). Only the figures the upload sheet
   supplied are editable; Log Cost % and Overall % are derived on read, so the
   modal previews them rather than accepting them.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  if (typeof SL_REC === 'undefined') { return; }

  var state = {
    page: 1, page_size: 50, sort: '-created_at', status: 'active',
    search: '', country: '', subsidiary: '', date_from: '', date_to: '',
    batch: '',
  };

  var rows = [];
  var selected = {};        // id -> true, kept across pages
  var booted = false;

  var $ = function (id) { return document.getElementById(id); };

  function esc(v) {
    if (v === null || v === undefined) { return ''; }
    return String(v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;',
               '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function num(v) {
    return (v === null || v === undefined) ? '—'
      : Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2,
                                            maximumFractionDigits: 2 });
  }

  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  // Parsed by hand: `new Date("2026-04-01")` is read as UTC midnight and
  // renders as 31 March for anyone west of Greenwich.
  function dateText(v) {
    if (!v) { return '—'; }
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(v));
    if (!m) { return esc(v); }
    return m[3] + '-' + MONTHS[Number(m[2]) - 1] + '-' + m[1];
  }

  function stampText(v) {
    if (!v) { return '—'; }
    var d = new Date(v);
    if (isNaN(d)) { return esc(v); }
    return String(d.getDate()).padStart(2, '0') + '-' + MONTHS[d.getMonth()] +
           '-' + d.getFullYear() + ' ' +
           String(d.getHours()).padStart(2, '0') + ':' +
           String(d.getMinutes()).padStart(2, '0');
  }

  function csrf() {
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }

  function toast(msg, isError) {
    var el = $('slToast');
    if (!el) { return; }
    el.querySelector('.toast-msg').textContent = msg;
    el.querySelector('i').className =
      isError ? 'fas fa-circle-exclamation' : 'fas fa-check-circle';
    el.style.background = isError ? '#ef4444' : '';
    el.classList.add('show');
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.classList.remove('show'); }, 3800);
  }

  async function post(url, payload) {
    var res = await fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json',
                 'X-CSRFToken': csrf(),
                 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify(payload),
    });
    var body = null;
    try { body = await res.json(); } catch (e) { /* non-JSON */ }
    if (!res.ok) {
      throw new Error((body && body.message) || ('Request failed (' + res.status + ')'));
    }
    return body;
  }

  function options(sel, list, value, placeholder) {
    var html = placeholder ? '<option value="">' + esc(placeholder) + '</option>' : '';
    (list || []).forEach(function (o) {
      var v = (o && typeof o === 'object') ? o.value : o;
      var l = (o && typeof o === 'object') ? o.label : o;
      html += '<option value="' + esc(v) + '"' +
              (String(v) === String(value) ? ' selected' : '') + '>' +
              esc(l) + '</option>';
    });
    sel.innerHTML = html;
  }

  /* ── columns ─────────────────────────────────────────────────────────── */

  var COLUMNS = [
    { key: 'index',             label: '#',            num: true },
    { key: 'id',                label: 'Record ID',    sort: 'id', num: true },
    { key: 'subsidiary_name',   label: 'Subsidiary',   sort: 'subsidiary_name' },
    { key: 'country',           label: 'Country',      sort: 'country' },
    { key: 'total_sales',       label: 'Sales',        sort: 'total_sales', num: true },
    { key: 'import_cha_cost',   label: 'Import CHA',   sort: 'import_cha_cost', num: true },
    { key: 'ob_logistics_cost', label: 'OB Logistics', sort: 'ob_logistics_cost', num: true },
    { key: 'wh_cost',           label: 'Warehouse',    sort: 'wh_cost', num: true },
    { key: 'wh_type',           label: 'WH Type',      sort: 'wh_type' },
    { key: 'inventory_value',   label: 'Inventory',    sort: 'inventory_value', num: true },
    { key: 'period_date',       label: 'Period',       sort: 'period_date' },
    { key: 'created_at',        label: 'Uploaded',     sort: 'created_at' },
    { key: 'status',            label: 'Status' },
  ];

  // Managers get one more column. Appended after the column list rather than
  // written into it so a member's table is byte-for-byte what it was.
  if (SL_REC.canEdit) { COLUMNS.push({ key: 'actions', label: 'Edit' }); }

  function renderHead() {
    var html = SL_REC.canDelete
      ? '<th style="width:34px"><input type="checkbox" id="slSelAll"></th>' : '';

    html += COLUMNS.map(function (c) {
      var active = state.sort.replace('-', '') === c.sort;
      var arrow = active ? (state.sort.charAt(0) === '-' ? ' ▾' : ' ▴') : '';
      return '<th class="' + (c.num ? 'num' : '') + '"' +
             (c.sort ? ' data-sort="' + c.sort + '" style="cursor:pointer"' : '') +
             '>' + esc(c.label) + arrow + '</th>';
    }).join('');

    $('slHead').innerHTML = html;

    $('slHead').querySelectorAll('[data-sort]').forEach(function (th) {
      th.addEventListener('click', function () {
        var k = th.dataset.sort;
        state.sort = (state.sort === k) ? '-' + k : k;
        state.page = 1;
        load();
      });
    });

    var all = $('slSelAll');
    if (all) {
      all.addEventListener('change', function () {
        rows.forEach(function (r) {
          if (all.checked) { selected[r.id] = true; } else { delete selected[r.id]; }
        });
        renderBody();
        refreshActions();
      });
    }
  }

  function span() {
    return COLUMNS.length + (SL_REC.canDelete ? 1 : 0);
  }

  function renderBody() {
    var body = $('slBody');

    if (!rows.length) {
      body.innerHTML = '<tr><td class="sl-empty" colspan="' + span() + '">' +
        '<i class="fas fa-inbox"></i>No records match these filters.</td></tr>';
      return;
    }

    body.innerHTML = rows.map(function (r) {
      var check = SL_REC.canDelete
        ? '<td><input type="checkbox" data-sel="' + r.id + '"' +
          (selected[r.id] ? ' checked' : '') + '></td>' : '';

      var status = r.is_deleted
        ? '<span class="sl-pct high" title="Removed by ' + esc(r.deleted_by) +
          ' on ' + stampText(r.deleted_at) + '">Removed</span>'
        : '<span class="sl-pct low">Active</span>';

      // A removed row cannot be edited — correcting a figure nothing counts
      // would be invisible work. The cell says why instead of going blank.
      var actions = '';
      if (SL_REC.canEdit) {
        actions = '<td class="sl-cell-plain">' + (r.is_deleted
          ? '<span class="sl-muted" title="Restore this record before editing it">—</span>'
          : '<button type="button" class="sl-btn sl-btn-sm sl-btn-edit" ' +
            'data-edit="' + r.id + '" title="Edit record #' + r.id + '">' +
            '<i class="fas fa-pencil-alt"></i> Edit</button>') + '</td>';
      }

      return '<tr' + (r.is_deleted ? ' class="sl-row-removed"' : '') + '>' +
        check +
        '<td class="num sr">' + r.index + '</td>' +
        '<td class="num sr">#' + r.id + '</td>' +
        '<td class="strong">' + (r.subsidiary_name
            ? esc(r.subsidiary_name)
            : '<span class="sl-muted">— not set —</span>') + '</td>' +
        '<td>' + esc(r.country) + '</td>' +
        '<td class="num">' + num(r.total_sales) + '</td>' +
        '<td class="num">' + num(r.import_cha_cost) + '</td>' +
        '<td class="num">' + num(r.ob_logistics_cost) + '</td>' +
        '<td class="num">' + num(r.wh_cost) + '</td>' +
        '<td>' + (r.wh_type ? esc(r.wh_type) : '<span class="sl-muted">—</span>') + '</td>' +
        '<td class="num">' + num(r.inventory_value) + '</td>' +
        '<td>' + dateText(r.period_date) + '</td>' +
        '<td><span class="sl-muted" title="by ' + esc(r.created_by) + '">' +
            stampText(r.created_at) + '</span></td>' +
        '<td class="sl-cell-plain">' + status + '</td>' +
        actions +
      '</tr>';
    }).join('');

    body.querySelectorAll('[data-sel]').forEach(function (box) {
      box.addEventListener('change', function () {
        if (box.checked) { selected[box.dataset.sel] = true; }
        else { delete selected[box.dataset.sel]; }
        refreshActions();
      });
    });

    body.querySelectorAll('[data-edit]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        openEdit(Number(btn.dataset.edit));
      });
    });
  }

  /** Selected ids split by what can actually be done to them. */
  function partition() {
    var ids = Object.keys(selected);
    var byId = {};
    rows.forEach(function (r) { byId[r.id] = r; });

    var live = [], gone = [];
    ids.forEach(function (id) {
      var r = byId[id];
      // A selection made on another page is not visible here; assume it can be
      // removed and let the server decide — it only touches matching rows.
      if (!r || !r.is_deleted) { live.push(id); } else { gone.push(id); }
    });
    return { live: live, gone: gone, all: ids };
  }

  function refreshActions() {
    if (!SL_REC.canDelete) { return; }
    var p = partition();

    var del = $('slDelete');
    del.hidden = p.live.length === 0;
    $('slSelCount').textContent = p.live.length;

    var res = $('slRestore');
    res.hidden = p.gone.length === 0;
    $('slResCount').textContent = p.gone.length;
  }

  function pagination(meta) {
    var box = $('slPagiBtns');
    var total = Math.max(1, meta.pages || 1);
    if (total <= 1) { box.innerHTML = ''; return; }

    var html = '<button class="sl-pagi-btn" data-page="' + (meta.page - 1) + '"' +
               (meta.page <= 1 ? ' disabled' : '') + '>‹</button>';
    var start = Math.max(1, meta.page - 2);
    var end = Math.min(total, start + 4);
    start = Math.max(1, Math.min(start, end - 4));
    for (var p = start; p <= end; p++) {
      html += '<button class="sl-pagi-btn' + (p === meta.page ? ' is-active' : '') +
              '" data-page="' + p + '">' + p + '</button>';
    }
    html += '<button class="sl-pagi-btn" data-page="' + (meta.page + 1) + '"' +
            (meta.page >= total ? ' disabled' : '') + '>›</button>';

    box.innerHTML = html;
    box.querySelectorAll('[data-page]').forEach(function (b) {
      b.addEventListener('click', function () {
        var n = parseInt(b.dataset.page, 10);
        if (n >= 1 && n <= total && n !== meta.page) {
          state.page = n;
          load();
          window.scrollTo({ top: 0, behavior: 'smooth' });
        }
      });
    });
  }

  /* ── load ────────────────────────────────────────────────────────────── */

  function query() {
    var p = [];
    Object.keys(state).forEach(function (k) {
      var v = state[k];
      if (v !== '' && v !== null && v !== undefined) {
        p.push(encodeURIComponent(k) + '=' + encodeURIComponent(v));
      }
    });
    return p.length ? '?' + p.join('&') : '';
  }

  async function load() {
    var err = $('slError');
    err.hidden = true;
    $('slBody').innerHTML = '<tr><td class="sl-loading" colspan="' + span() +
      '"><span class="sl-spinner"></span> Loading…</td></tr>';

    try {
      var res = await fetch(SL_REC.list + query(), {
        credentials: 'same-origin',
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
      });
      if (!res.ok) { throw new Error('HTTP ' + res.status); }
      var d = await res.json();

      rows = d.data;

      if (!booted) {
        options($('fCountry'), d.options.countries, '', 'All countries');
        options($('fSubsidiary'), d.options.subsidiaries, '', 'All subsidiaries');
        options($('fPageSize'),
                d.options.page_sizes.map(function (n) {
                  return { value: n, label: n + ' per page' };
                }), state.page_size);
        booted = true;
      }
      // Batches are refreshed every load: removing an upload changes its label.
      var batchSel = $('fBatch');
      if (batchSel) {
        options(batchSel, d.options.batches, state.batch,
                d.options.batches.length ? '— Select an upload —'
                                         : 'No uploads recorded');
      }

      $('slCounts').innerHTML =
        '&nbsp;·&nbsp; <strong>' + d.counts.active + '</strong> active' +
        (d.counts.deleted
          ? ', <strong>' + d.counts.deleted + '</strong> removed' : '');

      renderHead();
      renderBody();
      refreshActions();

      var m = d.meta;
      var from = m.count ? (m.page - 1) * m.page_size + 1 : 0;
      var to = Math.min(m.page * m.page_size, m.count);
      $('slRecordCount').textContent = m.count
        ? 'Showing ' + from + '–' + to + ' of ' + m.count + ' record(s)'
        : 'No records';
      $('slPagiInfo').textContent = m.count
        ? 'Page ' + m.page + ' of ' + m.pages : '';
      pagination(m);
    } catch (e) {
      $('slBody').innerHTML = '';
      $('slErrorText').textContent =
        'Could not load records. ' + (e.message || '');
      err.hidden = false;
    }
  }

  /* ── actions ─────────────────────────────────────────────────────────── */

  async function removeSelected() {
    var ids = partition().live;
    if (!ids.length) { return; }
    if (!window.confirm(
        'Remove ' + ids.length + ' record(s)?\n\n' +
        'They stop counting towards the dashboard immediately. Nothing is ' +
        'erased — you can restore them from the Removed view.')) { return; }

    try {
      var res = await post(SL_REC.remove, { ids: ids });
      ids.forEach(function (id) { delete selected[id]; });
      toast(res.message);
      load();
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function restoreSelected() {
    var ids = partition().gone;
    if (!ids.length) { return; }
    try {
      var res = await post(SL_REC.restore, { ids: ids });
      ids.forEach(function (id) { delete selected[id]; });
      toast(res.message);
      load();
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function removeBatch() {
    var sel = $('fBatch');
    var value = sel.value;
    if (!value) { toast('Choose an upload first.', true); return; }

    var label = sel.options[sel.selectedIndex].textContent.trim();
    if (!window.confirm(
        'Remove the whole upload?\n\n' + label + '\n\n' +
        'Every row from that upload stops counting towards the dashboard. ' +
        'Nothing is erased — they can be restored.')) { return; }

    try {
      var res = await post(SL_REC.removeBatch, { batch: value });
      toast(res.message);
      load();
    } catch (e) {
      toast(e.message, true);
    }
  }

  /* ── edit modal ────────────────────────────────────── */

  // The upload sheet's own columns, in its order. Nothing derived: a stored
  // percentage would go stale the moment one of these was corrected.
  var EDIT_FIELDS = [
    'subsidiary_name', 'country', 'total_sales', 'import_cha_cost',
    'ob_logistics_cost', 'wh_cost', 'wh_type', 'inventory_value',
    'period_date',
  ];

  var MONEY_FIELDS = ['total_sales', 'import_cha_cost', 'ob_logistics_cost',
                      'wh_cost', 'inventory_value'];

  var REQUIRED_FIELDS = {
    country:     'Country is required.',
    total_sales: 'Total sales is required.',
    period_date: 'A valid period date is required.',
  };

  var editingId = null;

  /** The reversed URL carries a placeholder id; swap in the real one. */
  function updateUrl(id) {
    return SL_REC.update.replace(/0\/update\/$/, id + '/update/');
  }

  function field(name) { return $('efield_' + name); }

  function clearFieldErrors() {
    var form = $('slEditForm');
    if (!form) { return; }
    form.querySelectorAll('.form-input, .form-select').forEach(function (el) {
      el.classList.remove('error');
    });
    form.querySelectorAll('.form-error').forEach(function (el) {
      el.textContent = '';
    });
  }

  function showFieldErrors(errors) {
    var form = $('slEditForm');
    if (!form || !errors) { return; }
    Object.keys(errors).forEach(function (name) {
      var el = field(name);
      if (el) { el.classList.add('error'); }
      var slot = form.querySelector('[data-err="' + name + '"]');
      if (slot) {
        var msg = errors[name];
        slot.textContent = Array.isArray(msg) ? msg[0] : msg;
      }
    });
    // Take the reader to the first thing that needs fixing.
    var first = form.querySelector('.form-input.error, .form-select.error');
    if (first) { first.focus(); }
  }

  /** Preview the two percentages the dashboard derives from these figures. */
  function renderDerived() {
    var box = $('slEditDerived');
    if (!box) { return; }

    var n = function (name) {
      var v = parseFloat(field(name) ? field(name).value : '');
      return isNaN(v) ? 0 : v;
    };
    var sales = parseFloat(field('total_sales') ? field('total_sales').value : '');
    var total = n('import_cha_cost') + n('ob_logistics_cost') + n('wh_cost');

    var pct = function (part) {
      if (isNaN(sales) || !sales) { return '\u2014'; }
      return (part / sales * 100).toFixed(2) + '%';
    };

    box.innerHTML =
      '<div style="padding:10px 14px;background:var(--bg);font-size:11px;' +
      'font-weight:600;text-transform:uppercase;letter-spacing:0.06em;' +
      'color:var(--text-muted)">Derived from these figures</div>' +
      '<div class="lmodal-record-row">' +
        '<span class="lmodal-record-lbl">Total log cost (CHA + OB + WH)</span>' +
        '<span class="lmodal-record-val">' + num(total) + '</span></div>' +
      '<div class="lmodal-record-row">' +
        '<span class="lmodal-record-lbl">Log Cost % (OB / Sales)</span>' +
        '<span class="lmodal-record-val">' + pct(n('ob_logistics_cost')) +
        '</span></div>' +
      '<div class="lmodal-record-row">' +
        '<span class="lmodal-record-lbl">Overall % ((CHA + OB + WH) / Sales)</span>' +
        '<span class="lmodal-record-val">' + pct(total) + '</span></div>';
  }

  function openEdit(id) {
    if (!SL_REC.canEdit) { return; }

    var r = null;
    rows.forEach(function (row) { if (row.id === id) { r = row; } });
    if (!r) { toast('That record is no longer on this page.', true); return; }
    // Correcting a figure nothing counts would be invisible work.
    if (r.is_deleted) {
      toast('Restore this record before editing it.', true);
      return;
    }

    editingId = id;
    clearFieldErrors();

    EDIT_FIELDS.forEach(function (name) {
      var el = field(name);
      if (!el) { return; }
      var v = r[name];
      if (name === 'period_date') {
        // <input type="date"> only accepts YYYY-MM-DD.
        el.value = v ? String(v).substring(0, 10) : '';
      } else {
        el.value = (v === null || v === undefined) ? '' : v;
      }
    });

    var title = $('slEditTitle');
    var subtitle = $('slEditSubtitle');
    if (title) { title.textContent = 'Edit Record #' + r.id; }
    if (subtitle) {
      subtitle.textContent = 'Editing: ' +
        (r.subsidiary_name || r.country || 'record') + ' \u00b7 ' +
        dateText(r.period_date);
    }

    renderDerived();

    var ov = $('slEditOverlay');
    if (ov) { ov.classList.add('open'); }
    document.body.style.overflow = 'hidden';

    var first = field('subsidiary_name');
    if (first) { first.focus(); }
  }

  function closeEdit() {
    var ov = $('slEditOverlay');
    if (ov) { ov.classList.remove('open'); }
    document.body.style.overflow = '';
    editingId = null;
  }

  function collectEdit() {
    var payload = {};
    EDIT_FIELDS.forEach(function (name) {
      var el = field(name);
      payload[name] = el ? el.value.trim() : '';
    });
    return payload;
  }

  /** Client-side check, so the obvious gaps never cost a round trip. */
  function validateEdit(payload) {
    var errors = {};
    Object.keys(REQUIRED_FIELDS).forEach(function (name) {
      if (!payload[name]) { errors[name] = REQUIRED_FIELDS[name]; }
    });
    MONEY_FIELDS.forEach(function (name) {
      if (payload[name] && isNaN(Number(payload[name]))) {
        errors[name] = 'Enter a number.';
      }
    });
    return errors;
  }

  async function saveEdit() {
    if (editingId === null) { return; }

    var payload = collectEdit();
    clearFieldErrors();

    var errors = validateEdit(payload);
    if (Object.keys(errors).length) {
      showFieldErrors(errors);
      toast('Please correct the highlighted field(s).', true);
      return;
    }

    var btn = $('slEditSave');
    var original = btn ? btn.innerHTML : '';
    if (btn) {
      btn.innerHTML = '<span class="loading-spinner" style="width:14px;height:14px"></span> Saving\u2026';
      btn.disabled = true;
    }

    try {
      var res = await fetch(updateUrl(editingId), {
        method: 'PUT',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json',
                   'X-CSRFToken': csrf(),
                   'X-Requested-With': 'XMLHttpRequest' },
        body: JSON.stringify(payload),
      });

      var body = null;
      try { body = await res.json(); } catch (e) { /* non-JSON */ }

      if (!res.ok || !body || body.success !== true) {
        // Field-level messages land against their field; the summary toasts.
        if (body && body.errors) { showFieldErrors(body.errors); }
        throw new Error((body && body.message) ||
                        ('Could not save (' + res.status + ')'));
      }

      toast(body.message || 'Record updated.');
      closeEdit();
      load();
    } catch (e) {
      toast(e.message, true);
    } finally {
      if (btn) { btn.innerHTML = original; btn.disabled = false; }
    }
  }

  function bindEditModal() {
    if (!SL_REC.canEdit || !$('slEditOverlay')) { return; }

    $('slEditSave').addEventListener('click', saveEdit);
    $('slEditCancel').addEventListener('click', closeEdit);
    $('slEditClose').addEventListener('click', closeEdit);

    // Click the backdrop, not the card, to dismiss.
    $('slEditOverlay').addEventListener('click', function (e) {
      if (e.target === $('slEditOverlay')) { closeEdit(); }
    });

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && $('slEditOverlay').classList.contains('open')) {
        closeEdit();
      }
    });

    var form = $('slEditForm');
    form.addEventListener('input', function (e) {
      // Clear a field's error as soon as it is touched, and keep the derived
      // figures in step with what is on screen.
      var el = e.target;
      if (el.classList.contains('error') && el.value.trim()) {
        el.classList.remove('error');
        var slot = form.querySelector('[data-err="' + el.name + '"]');
        if (slot) { slot.textContent = ''; }
      }
      renderDerived();
    });
    form.addEventListener('change', renderDerived);
  }

  /* ── bind ────────────────────────────────────────────────────────────── */

  function debounce(fn, ms) {
    var t;
    return function () {
      var a = arguments;
      clearTimeout(t);
      t = setTimeout(function () { fn.apply(null, a); }, ms);
    };
  }

  function bindFilter(id, key, immediate) {
    var el = $(id);
    if (!el) { return; }
    var handler = function () {
      state[key] = this.value;
      state.page = 1;
      load();
    };
    el.addEventListener(immediate ? 'change' : 'input',
                        immediate ? handler : debounce(handler, 320));
  }

  document.addEventListener('DOMContentLoaded', function () {
    bindFilter('fSearch', 'search', false);
    bindFilter('fStatus', 'status', true);
    bindFilter('fCountry', 'country', true);
    bindFilter('fSubsidiary', 'subsidiary', true);
    bindFilter('fFrom', 'date_from', true);
    bindFilter('fTo', 'date_to', true);

    $('fPageSize').addEventListener('change', function () {
      state.page_size = Number(this.value);
      state.page = 1;
      load();
    });

    $('slReset').addEventListener('click', function () {
      state.search = state.country = state.subsidiary = '';
      state.date_from = state.date_to = state.batch = '';
      state.status = 'active';
      state.page = 1;
      ['fSearch', 'fCountry', 'fSubsidiary', 'fFrom', 'fTo'].forEach(function (id) {
        if ($(id)) { $(id).value = ''; }
      });
      $('fStatus').value = 'active';
      if ($('fBatch')) { $('fBatch').value = ''; }
      selected = {};
      load();
      toast('Filters reset');
    });

    $('slRefresh').addEventListener('click', function () {
      load();
      toast('Records refreshed');
    });

    bindEditModal();

    if (SL_REC.canDelete) {
      $('slDelete').addEventListener('click', removeSelected);
      $('slRestore').addEventListener('click', restoreSelected);
      $('slDeleteBatch').addEventListener('click', removeBatch);

      // Narrow the table to one upload, so you can check what it holds before
      // removing it.
      $('slViewBatch').addEventListener('click', function () {
        state.batch = $('fBatch').value;
        state.status = 'all';
        $('fStatus').value = 'all';
        state.page = 1;
        load();
        toast(state.batch ? 'Showing that upload only' : 'Showing all uploads');
      });
    }

    load();
  });
})();
