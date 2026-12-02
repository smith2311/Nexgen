/* ═══════════════════════════════════════════════════════════════════════
   gsp_module_master.js — the Vendor Master and Category Master screens.

   One script for both masters on both purchase registers: the columns come
   from GSP_MM.columns (columns.py) and every request carries ?module=, so the
   Domestic and Subsidiaries lists never mix. Same shape as the User Master —
   search, table, add/edit modal, soft delete — plus "Load from records",
   which fills a fresh master from the values already in the register.

   Opened with ?new=1 (the "Vendor Master (Create)" card) the Add form opens
   straight away.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  if (typeof GSP_MM === 'undefined') return;

  const U = window.GSUtil;
  const cfg = GSP_MM;
  const $ = (id) => document.getElementById(id);

  const state = {
    page: 1, pageSize: 50, search: '', count: 0, rows: [],
    editingId: null, deleting: null,
  };

  // The table shows the short columns; Address and other free text stay in
  // the form, where there is room for them.
  const listColumns = cfg.columns.filter((c) => c.type !== 'longtext');

  function url(path, params) {
    const query = new URLSearchParams(Object.assign({ module: cfg.module }, params || {}));
    return cfg.apiBase + (path || '') + '?' + query.toString();
  }

  /* ── table ── */

  function renderHead() {
    $('gspTblHead').innerHTML = '<tr>'
      + listColumns.map((c) => '<th>' + U.esc(c.header) + '</th>').join('')
      + '<th style="width:110px;text-align:right">Actions</th></tr>';
  }

  function renderBody() {
    const span = listColumns.length + 1;
    if (!state.rows.length) {
      $('gspTblBody').innerHTML = '<tr><td class="gs-empty" colspan="' + span + '">'
        + '<i class="fas fa-inbox"></i>'
        + (state.search ? 'Nothing matches that search.'
                        : 'Nothing here yet. Add one'
                          + (cfg.canSeed ? ', or use Load from records.' : '.'))
        + '</td></tr>';
      return;
    }
    $('gspTblBody').innerHTML = state.rows.map((row) => {
      const cells = listColumns.map((column) => {
        const value = row[column.field];
        const cls = column.field === 'name' ? ' class="gs-cell-code"' : '';
        return '<td' + cls + '>' + (value ? U.esc(value)
          : '<span class="gs-cell-muted">—</span>') + '</td>';
      }).join('');
      return '<tr>' + cells + '<td><div class="gs-row-actions">'
        + '<button class="gs-icon-btn" data-edit="' + row.id + '" title="Edit">'
        + '<i class="fas fa-pen"></i></button>'
        + '<button class="gs-icon-btn gs-danger" data-delete="' + row.id
        + '" title="Remove"><i class="fas fa-trash"></i></button>'
        + '</div></td></tr>';
    }).join('');
  }

  function load() {
    const params = { page: state.page, page_size: state.pageSize };
    if (state.search) params.search = state.search;
    return U.api(url('', params)).then((data) => {
      state.rows = data.results || [];
      state.count = data.count || 0;
      renderBody();
      $('statTotal').textContent = state.count;
      $('gspRecordCount').textContent = state.count
        ? state.count + ' entr' + (state.count === 1 ? 'y' : 'ies') : 'None yet';
      U.renderPagination({
        page: state.page, pageSize: state.pageSize, count: state.count,
      }, (page) => { state.page = page; load(); });
    }).catch((e) => {
      $('gspTblBody').innerHTML = '<tr><td class="gs-empty" colspan="'
        + (listColumns.length + 1) + '"><i class="fas fa-triangle-exclamation"></i>'
        + U.esc(U.errorMessage(e, 'Could not load this master.')) + '</td></tr>';
    });
  }

  /* ── add / edit ── */

  function buildForm() {
    $('gspFormGrid').innerHTML = cfg.columns.map((column) => {
      const id = 'f_' + column.field;
      const star = column.required ? ' <span style="color:var(--red)">*</span>' : '';
      const control = column.type === 'longtext'
        ? '<textarea class="form-textarea" id="' + id + '" rows="2"></textarea>'
        : '<input class="form-input" id="' + id + '" type="'
          + (column.field === 'email' ? 'email' : 'text') + '" autocomplete="off">';
      return '<div class="form-field' + (column.type === 'longtext' ? ' span-2' : '')
        + '"><label class="form-label" for="' + id + '">' + U.esc(column.header) + star + '</label>'
        + control + '</div>';
    }).join('');
  }

  function openForm(row) {
    state.editingId = row ? row.id : null;
    $('gspModalTitle').textContent = (row ? 'Edit ' : 'Add ') + cfg.noun;
    $('gspFormError').hidden = true;
    cfg.columns.forEach((column) => {
      $('f_' + column.field).value = row ? (row[column.field] || '') : '';
    });
    Modal.open('gspEditOverlay');
    const first = $('f_' + cfg.columns[0].field);
    if (first) first.focus();
  }

  function showFormError(message) {
    $('gspFormErrorText').textContent = message;
    $('gspFormError').hidden = false;
  }

  function save() {
    const payload = {};
    cfg.columns.forEach((column) => {
      payload[column.field] = $('f_' + column.field).value.trim();
    });
    const missing = cfg.columns.filter((c) => c.required && !payload[c.field]);
    if (missing.length) {
      showFormError('Please fill in: ' + missing.map((c) => c.header).join(', ') + '.');
      return;
    }

    const editing = state.editingId !== null;
    const btn = $('gspSaveBtn');
    const original = btn.innerHTML;
    btn.innerHTML = '<span class="gs-spinner"></span> Saving…';
    btn.disabled = true;

    U.api(url(editing ? state.editingId + '/' : ''), {
      method: editing ? 'PATCH' : 'POST',
      body: JSON.stringify(payload),
    })
      .then(() => {
        Modal.close('gspEditOverlay');
        U.toast(cfg.noun + (editing ? ' updated' : ' added'));
        load();
      })
      .catch((e) => showFormError(GSP.failure(e, 'Could not save this entry.')))
      .finally(() => { btn.innerHTML = original; btn.disabled = false; });
  }

  /* ── delete ── */

  function openDelete(row) {
    state.deleting = row;
    $('gspDeleteRecord').innerHTML = '<strong>' + U.esc(row.name) + '</strong>';
    Modal.open('gspDeleteOverlay');
  }

  function confirmDelete() {
    if (!state.deleting) return;
    U.api(url(state.deleting.id + '/'), { method: 'DELETE' })
      .then(() => {
        Modal.close('gspDeleteOverlay');
        U.toast(cfg.noun + ' removed');
        state.deleting = null;
        load();
      })
      .catch((e) => U.toast(U.errorMessage(e, 'Could not remove this entry'), true));
  }

  /* ── load from records ── */

  function seed(btn) {
    if (!window.confirm('Add every ' + cfg.noun + ' name already in the '
                        + 'records that is not in this list yet?')) return;
    const original = btn.innerHTML;
    btn.innerHTML = '<span class="gs-spinner"></span> Loading…';
    btn.disabled = true;
    U.api(url('seed/'), { method: 'POST', body: '{}' })
      .then((data) => { U.toast(data.message); state.page = 1; load(); })
      .catch((e) => U.toast(GSP.failure(e, 'Could not load from the records'), true))
      .finally(() => { btn.innerHTML = original; btn.disabled = false; });
  }

  /* ── wiring ── */

  document.addEventListener('DOMContentLoaded', function () {
    Modal.wire();
    renderHead();
    buildForm();
    load();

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
    const seedBtn = $('gspSeedBtn');
    if (seedBtn) seedBtn.addEventListener('click', () => seed(seedBtn));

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

    // The "Vendor Master (Create)" card.
    if (new URLSearchParams(window.location.search).get('new') === '1') {
      openForm(null);
    }
  });
})();
