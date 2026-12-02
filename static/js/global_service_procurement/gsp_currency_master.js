/* ═══════════════════════════════════════════════════════════════════════
   gsp_currency_master.js — the Currency Master screen.

   List, search, add, edit, delete and bulk upload for Country, Currency and
   Code — the same shape as gsp_user_master.js, because it is the same kind
   of screen.

   The Code is what matters: a Subsidiaries Purchase row's Currency must be
   one of them, and its exchange rate is fetched for it. The server refuses a
   Code that is not a real three-letter currency code, on the form and on the
   upload alike; this script only says so sooner.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  if (typeof GSP_CM === 'undefined') return;

  const U = window.GSUtil;
  const cfg = GSP_CM;
  const $ = (id) => document.getElementById(id);
  const CODE_SHAPE = /^[A-Za-z]{3}$/;

  const state = {
    page: 1, pageSize: 50, search: '',
    count: 0, rows: [],
    editingId: null,     // null = adding
    deleting: null,
  };

  /* ── table ──────────────────────────────────────────────────────────── */

  function renderHead() {
    const cells = cfg.columns.map((c) =>
      '<th>' + U.esc(c.header) + '</th>').join('');
    $('gspTblHead').innerHTML = '<tr>' + cells
      + '<th style="width:110px;text-align:right">Actions</th></tr>';
  }

  function renderBody() {
    const body = $('gspTblBody');
    const span = cfg.columns.length + 1;

    if (!state.rows.length) {
      body.innerHTML = '<tr><td class="gs-empty" colspan="' + span + '">'
        + '<i class="fas fa-coins"></i>'
        + (state.search ? 'No currency matches your search.'
                        : 'No currencies yet. Add one, or upload the Currency Master sheet.')
        + '</td></tr>';
      return;
    }

    body.innerHTML = state.rows.map((row) => {
      const cells = cfg.columns.map((column) => {
        const value = row[column.field];
        const cls = column.field === 'code' ? ' class="gs-cell-code"' : '';
        return '<td' + cls + '>' + (value
          ? U.esc(value) : '<span class="gs-cell-muted">—</span>') + '</td>';
      }).join('');

      return '<tr>' + cells
        + '<td><div class="gs-row-actions">'
        + '<button class="gs-icon-btn" data-edit="' + row.id
        + '" title="Edit"><i class="fas fa-pen"></i></button>'
        + '<button class="gs-icon-btn gs-danger" data-delete="' + row.id
        + '" title="Remove"><i class="fas fa-trash"></i></button>'
        + '</div></td></tr>';
    }).join('');
  }

  function load() {
    const params = new URLSearchParams({
      page: state.page, page_size: state.pageSize,
    });
    if (state.search) params.set('search', state.search);

    return U.api(cfg.apiBase + '?' + params.toString()).then((data) => {
      state.rows = data.results || [];
      state.count = data.count || 0;
      renderBody();

      $('statTotal').textContent = data.total === undefined ? state.count : data.total;
      $('gspRecordCount').textContent = state.count
        ? state.count + ' currenc' + (state.count === 1 ? 'y' : 'ies') : 'No currencies';

      U.renderPagination({
        page: state.page, pageSize: state.pageSize, count: state.count,
      }, (page) => { state.page = page; load(); });
    }).catch((e) => {
      $('gspTblBody').innerHTML = '<tr><td class="gs-empty" colspan="'
        + (cfg.columns.length + 1) + '"><i class="fas fa-triangle-exclamation"></i>'
        + U.esc(U.errorMessage(e, 'Could not load the currency master.'))
        + '</td></tr>';
    });
  }

  /* ── add / edit modal ───────────────────────────────────────────────── */

  function buildForm() {
    $('gspFormGrid').innerHTML = cfg.columns.map((column) => `
      <div class="form-field">
        <label for="f_${column.field}">${U.esc(column.header)}
          <span style="color:var(--red)">*</span></label>
        <input class="form-input" id="f_${column.field}"
               name="${U.esc(column.field)}" type="text" autocomplete="off"
               ${column.field === 'code'
                 ? 'maxlength="3" placeholder="e.g. USD" style="text-transform:uppercase"'
                 : ''}>
      </div>`).join('');
  }

  function openForm(row) {
    state.editingId = row ? row.id : null;
    $('gspModalTitle').textContent = row ? 'Edit Currency' : 'Add Currency';
    $('gspFormError').hidden = true;
    cfg.columns.forEach((column) => {
      $('f_' + column.field).value = row ? (row[column.field] || '') : '';
    });
    Modal.open('gspEditOverlay');
    $('f_' + cfg.columns[0].field).focus();
  }

  function save() {
    const payload = {};
    cfg.columns.forEach((column) => {
      payload[column.field] = $('f_' + column.field).value.trim();
    });
    payload.code = payload.code.toUpperCase();

    const missing = cfg.columns.filter((c) => !payload[c.field]);
    if (missing.length) {
      showFormError('Please fill in: ' + missing.map((c) => c.header).join(', ') + '.');
      return;
    }
    if (!CODE_SHAPE.test(payload.code)) {
      showFormError('Code must be the three-letter currency code, e.g. USD.');
      return;
    }

    const editing = state.editingId !== null;
    const btn = $('gspSaveBtn');
    const original = btn.innerHTML;
    btn.innerHTML = '<span class="gs-spinner"></span> Saving…';
    btn.disabled = true;

    U.api(editing ? cfg.apiBase + state.editingId + '/' : cfg.apiBase, {
      method: editing ? 'PATCH' : 'POST',
      body: JSON.stringify(payload),
    })
      .then(() => {
        Modal.close('gspEditOverlay');
        U.toast(editing ? 'Currency updated' : 'Currency added');
        load();
      })
      .catch((e) => showFormError(U.errorMessage(e, 'Could not save this currency.')))
      .finally(() => { btn.innerHTML = original; btn.disabled = false; });
  }

  function showFormError(message) {
    $('gspFormErrorText').textContent = message;
    $('gspFormError').hidden = false;
  }

  /* ── delete ─────────────────────────────────────────────────────────── */

  function openDelete(row) {
    state.deleting = row;
    $('gspDeleteRecord').innerHTML = '<strong>' + U.esc(row.code) + ' — '
      + U.esc(row.currency) + '</strong><br><span class="gs-cell-muted">'
      + U.esc(row.country) + '</span>';
    Modal.open('gspDeleteOverlay');
  }

  function confirmDelete() {
    if (!state.deleting) return;
    U.api(cfg.apiBase + state.deleting.id + '/', { method: 'DELETE' })
      .then(() => {
        Modal.close('gspDeleteOverlay');
        U.toast('Currency removed');
        state.deleting = null;
        load();
      })
      .catch((e) => U.toast(U.errorMessage(e, 'Could not remove this currency'), true));
  }

  /* ── wiring ─────────────────────────────────────────────────────────── */

  document.addEventListener('DOMContentLoaded', function () {
    Modal.wire();
    renderHead();
    buildForm();
    load();

    GSP.initUpload({
      uploadUrl: cfg.apiBase + 'upload/',
      confirmUrl: cfg.apiBase + 'upload/confirm/',
      cancelUrl: cfg.apiBase + 'upload/cancel/',
      columns: cfg.columns,
      requiredFields: cfg.columns.map((c) => c.field),
      previewFields: cfg.columns.map((c) => c.field),
      onImported: load,
      onShowList: load,
    });

    const search = $('gspSearch');
    const clear = $('gspSearchClear');
    let timer;
    search.addEventListener('input', function () {
      clearTimeout(timer);
      clear.hidden = !this.value;
      timer = setTimeout(() => {
        state.search = search.value.trim();
        state.page = 1;
        load();
      }, 300);
    });

    clear.addEventListener('click', function () {
      search.value = '';
      clear.hidden = true;
      state.search = '';
      state.page = 1;
      load();
    });

    $('gspPerPage').addEventListener('change', function () {
      state.pageSize = parseInt(this.value, 10) || 50;
      state.page = 1;
      load();
    });

    $('gspRefreshBtn').addEventListener('click', () => load());
    $('gspAddBtn').addEventListener('click', () => openForm(null));

    $('gspTblBody').addEventListener('click', function (event) {
      const edit = event.target.closest('[data-edit]');
      if (edit) {
        const row = state.rows.find((r) => String(r.id) === edit.dataset.edit);
        if (row) openForm(row);
        return;
      }
      const remove = event.target.closest('[data-delete]');
      if (remove) {
        const row = state.rows.find((r) => String(r.id) === remove.dataset.delete);
        if (row) openDelete(row);
      }
    });

    $('gspSaveBtn').addEventListener('click', save);
    $('gspCancelBtn').addEventListener('click', () => Modal.close('gspEditOverlay'));
    $('gspModalClose').addEventListener('click', () => Modal.close('gspEditOverlay'));
    $('gspDeleteCancel').addEventListener('click', () => Modal.close('gspDeleteOverlay'));
    $('gspDeleteConfirm').addEventListener('click', confirmDelete);
  });
})();
