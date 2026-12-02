/* ═══════════════════════════════════════════════════════════════════════
   gsp_user_master.js — the User Master screen.

   List, search, add, edit, delete and bulk upload for the mapping between a
   person, their Collective Number and the e-mail they sign in with. Same
   shape as grocery_master.js — a filter bar, a table, a modal form and the
   three upload tabs — because it is the same kind of screen.

   This table is what decides who can see which Domestic Purchase rows, so
   the two things it must get right are the Collective Number (the join key)
   and the e-mail (the login identity). Both are unique, and the upload
   upserts on the Collective Number, as the specification requires.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  if (typeof GSP_UM === 'undefined') return;

  const U = window.GSUtil;
  const cfg = GSP_UM;
  const $ = (id) => document.getElementById(id);

  const state = {
    page: 1, pageSize: 50, search: '', role: '',
    count: 0, rows: [],
    editingId: null,     // null = adding
    deleting: null,
  };

  const ROLE_LABEL = { admin: 'Admin', user: 'Buyer' };

  /* ── table ──────────────────────────────────────────────────────────── */

  function renderHead() {
    const cells = cfg.columns.map((c) =>
      '<th>' + U.esc(c.header) + '</th>').join('');
    $('gspTblHead').innerHTML = '<tr>' + cells
      + '<th style="width:130px">Role</th>'
      + '<th style="width:110px;text-align:right">Actions</th></tr>';
  }

  function renderBody() {
    const body = $('gspTblBody');
    const span = cfg.columns.length + 2;

    if (!state.rows.length) {
      body.innerHTML = '<tr><td class="gs-empty" colspan="' + span + '">'
        + '<i class="fas fa-user-slash"></i>'
        + 'No users yet. Add one, or upload the User Master sheet.</td></tr>';
      return;
    }

    body.innerHTML = state.rows.map((row) => {
      const cells = cfg.columns.map((column) => {
        const value = row[column.field];
        // The Collective Number is the key everything else hangs off, so it
        // is set in the same weight the Grocery tables give a code column.
        const cls = column.field === 'collective_number' ? ' class="gs-cell-code"' : '';
        return '<td' + cls + '>' + (value
          ? U.esc(value) : '<span class="gs-cell-muted">—</span>') + '</td>';
      }).join('');

      // The role is assigned right here in the row — no need to open the
      // edit form just to promote a Buyer to Admin or back.
      const options = Object.keys(ROLE_LABEL).map((value) =>
        '<option value="' + value + '"' + (row.role === value ? ' selected' : '')
        + '>' + U.esc(ROLE_LABEL[value]) + '</option>').join('');

      return '<tr>' + cells
        + '<td><select class="gs-select-sm gsp-role-select is-' + U.esc(row.role)
        + '" data-role-id="' + row.id + '" title="Change this user\'s role">'
        + options + '</select></td>'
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
    if (state.role) params.set('role', state.role);

    return U.api(cfg.apiBase + '?' + params.toString()).then((data) => {
      state.rows = data.results || [];
      state.count = data.count || 0;
      renderBody();

      $('statTotal').textContent = state.count;
      $('statAdmins').textContent = data.admins;
      $('statUsers').textContent = Math.max(0, state.count - data.admins);
      $('gspRecordCount').textContent = state.count
        ? state.count + ' user' + (state.count === 1 ? '' : 's') : 'No users';

      U.renderPagination({
        page: state.page, pageSize: state.pageSize, count: state.count,
      }, (page) => { state.page = page; load(); });
    }).catch((e) => {
      $('gspTblBody').innerHTML = '<tr><td class="gs-empty" colspan="'
        + (cfg.columns.length + 2) + '"><i class="fas fa-triangle-exclamation"></i>'
        + U.esc(U.errorMessage(e, 'Could not load the user master.'))
        + '</td></tr>';
    });
  }

  /* ── add / edit modal ───────────────────────────────────────────────── */

  /** The form is built from the same three columns the upload validates, so
      the add form and the sheet can never ask for different things. */
  function buildForm() {
    const grid = $('gspFormGrid');
    grid.innerHTML = cfg.columns.map((column) => `
      <div class="form-field">
        <label for="f_${column.field}">${U.esc(column.header)}
          <span style="color:var(--red)" data-req="${U.esc(column.field)}">*</span></label>
        <input class="form-input" id="f_${column.field}"
               name="${U.esc(column.field)}"
               type="${column.field === 'email_id' ? 'email' : 'text'}"
               autocomplete="off">
      </div>`).join('') + `
      <div class="form-field">
        <label for="f_role">Role</label>
        <select class="form-select" id="f_role" name="role">
          <option value="user">Buyer — sees and edits only their own rows</option>
          <option value="admin">Admin — full dashboards and upload</option>
        </select>
      </div>`;
  }

  function openForm(row) {
    state.editingId = row ? row.id : null;
    $('gspModalTitle').textContent = row ? 'Edit User' : 'Add User';
    $('gspFormError').hidden = true;

    cfg.columns.forEach((column) => {
      $('f_' + column.field).value = row ? (row[column.field] || '') : '';
    });
    $('f_role').value = row ? row.role : 'user';
    syncRoleFields();

    Modal.open('gspEditOverlay');
    const first = $('f_' + cfg.columns[0].field);
    if (first) first.focus();
  }

  // An Admin is not scoped to a Collective Number, so it is optional for
  // them; a Buyer's Collective Number is what decides the rows they see.
  const isOptional = (field, role) =>
    field === 'collective_number' && role === 'admin';

  function syncRoleFields() {
    const role = $('f_role').value;
    const mark = $('gspFormGrid').querySelector('[data-req="collective_number"]');
    if (mark) mark.hidden = isOptional('collective_number', role);
    const input = $('f_collective_number');
    if (input) {
      input.placeholder = role === 'admin' ? 'Not needed for an Admin' : '';
    }
  }

  function save() {
    const payload = { role: $('f_role').value };
    cfg.columns.forEach((column) => {
      payload[column.field] = $('f_' + column.field).value.trim();
    });

    const missing = cfg.columns.filter((c) =>
      !payload[c.field] && !isOptional(c.field, payload.role));
    if (missing.length) {
      showFormError('Please fill in: '
        + missing.map((c) => c.header).join(', ') + '.');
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
        U.toast(editing ? 'User updated' : 'User added');
        load();
      })
      .catch((e) => showFormError(U.errorMessage(e, 'Could not save this user.')))
      .finally(() => { btn.innerHTML = original; btn.disabled = false; });
  }

  function showFormError(message) {
    $('gspFormErrorText').textContent = message;
    $('gspFormError').hidden = false;
  }

  /* ── role, straight from the table ──────────────────────────────────── */

  function changeRole(select) {
    const row = state.rows.find((r) => String(r.id) === select.dataset.roleId);
    if (!row) return;
    const role = select.value;
    if (role === row.role) return;

    const message = role === 'admin'
      ? 'Make ' + (row.name || row.email_id) + ' an Admin? They will see every '
        + 'dashboard and every row, and may upload and edit anything.'
      : 'Make ' + (row.name || row.email_id) + ' a Buyer? They will see only the '
        + 'Domestic Purchase rows for Collective Number '
        + row.collective_number + ', and no dashboards.';

    // A Buyer without a Collective Number would see nothing, and the server
    // refuses it — so send them to the form to fill it in instead.
    if (role === 'user' && !row.collective_number) {
      select.value = row.role;
      U.toast('Add a Collective Number first — a Buyer needs one', true);
      openForm(Object.assign({}, row, { role: 'user' }));
      return;
    }
    if (!window.confirm(message)) {
      select.value = row.role;
      return;
    }

    select.disabled = true;
    U.api(cfg.apiBase + row.id + '/', {
      method: 'PATCH',
      body: JSON.stringify({ role: role }),
    })
      .then(() => {
        U.toast((row.name || row.email_id) + ' is now ' + ROLE_LABEL[role]);
        load();
      })
      .catch((e) => {
        select.value = row.role;
        select.disabled = false;
        U.toast(U.errorMessage(e, 'Could not change the role'), true);
      });
  }

  /* ── delete ─────────────────────────────────────────────────────────── */

  function openDelete(row) {
    state.deleting = row;
    $('gspDeleteRecord').innerHTML = '<strong>' + U.esc(row.name)
      + '</strong><br><span class="gs-cell-muted">'
      + U.esc(row.collective_number) + ' · ' + U.esc(row.email_id) + '</span>';
    Modal.open('gspDeleteOverlay');
  }

  function confirmDelete() {
    if (!state.deleting) return;
    U.api(cfg.apiBase + state.deleting.id + '/', { method: 'DELETE' })
      .then(() => {
        Modal.close('gspDeleteOverlay');
        U.toast('User removed — they can no longer open this module');
        state.deleting = null;
        load();
      })
      .catch((e) => U.toast(U.errorMessage(e, 'Could not remove this user'), true));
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
      // Collective Number alone. It is the unique key the upsert matches on,
      // so a row without one cannot be stored; Name and E-mail ID are
      // optional on upload, even though the Add form below asks for both.
      requiredFields: ['collective_number'],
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

    $('gspRolePills').addEventListener('click', function (event) {
      const pill = event.target.closest('.gs-pill');
      if (!pill) return;
      this.querySelectorAll('.gs-pill').forEach((p) => p.classList.remove('active'));
      pill.classList.add('active');
      state.role = pill.dataset.role;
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

    $('gspTblBody').addEventListener('change', function (event) {
      const select = event.target.closest('[data-role-id]');
      if (select) changeRole(select);
    });

    $('f_role').addEventListener('change', syncRoleFields);

    $('gspSaveBtn').addEventListener('click', save);
    $('gspCancelBtn').addEventListener('click', () => Modal.close('gspEditOverlay'));
    $('gspModalClose').addEventListener('click', () => Modal.close('gspEditOverlay'));
    $('gspDeleteCancel').addEventListener('click', () => Modal.close('gspDeleteOverlay'));
    $('gspDeleteConfirm').addEventListener('click', confirmDelete);
  });
})();
