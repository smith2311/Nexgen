/* ═══════════════════════════════════════════════════════
   user_master.js
   Subsidiary Logistics Cost User Master — Admin and Viewer.
   The search picker, toast and request helper are the shared
   user_master component; this file holds only this module's rules.
═══════════════════════════════════════════════════════ */

(function () {
  'use strict';

  const API = UM_CONFIG.urls;
  const ME = UM_CONFIG.me;
  const ROLE_LABEL = { admin: 'Admin', viewer: 'Viewer' };
  const ROLE_BADGE = { admin: 'badge-purple', viewer: 'badge-green' };

  const escHtml = LogiTable.escHtml;
  const toast = UserMaster.toast;
  const send = UserMaster.send;

  let state = {
    all:        [],
    rows:       [],
    page:       1,
    perPage:    15,
    search:     '',
    role:       '',
    totalCount: 0,
    editing:    null,     // the user being edited, or null when adding
    deleteId:   null,
  };

  function g(id)         { return document.getElementById(id); }
  function qsa(sel, ctx) { return [...(ctx || document).querySelectorAll(sel)]; }
  function urlFor(tpl, id) { return tpl.replace('/0/', '/' + id + '/'); }

  function rolePill(role) {
    if (!role) return '';
    return '<span class="badge ' + ROLE_BADGE[role] + '">' + escHtml(ROLE_LABEL[role]) + '</span>';
  }

  // Superusers are always Admin, and nobody changes their own role.
  function locked(u) { return u.is_superuser || u.id === ME; }

  /* ═══ LIST ═══════════════════════════════════════ */
  function matches(u, q) {
    return [u.name, u.email, u.username].some(function (v) {
      return (v || '').toLowerCase().includes(q);
    });
  }

  function applyFilters() {
    const q = state.search.toLowerCase().trim();
    const rows = state.all.filter(function (u) {
      return (!state.role || u.role === state.role) && (!q || matches(u, q));
    });
    state.totalCount = rows.length;
    const totalPages = Math.max(1, Math.ceil(state.totalCount / state.perPage));
    if (state.page > totalPages) state.page = totalPages;
    const start = (state.page - 1) * state.perPage;
    state.rows = rows.slice(start, start + state.perPage);
    renderTable();
    LogiTable.renderPagination(state);
    g('recordCountBadge').textContent =
      state.totalCount.toLocaleString('en-IN') + ' user' + (state.totalCount !== 1 ? 's' : '');
  }

  function loadList() {
    fetch(API.list, { credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw new Error('Server ' + r.status); return r.json(); })
      .then(function (data) {
        state.all = data.data || [];
        LogiTable.animateVal(g('statTotal'), data.stats.total);
        LogiTable.animateVal(g('statAdmin'), data.stats.admin);
        LogiTable.animateVal(g('statViewer'), data.stats.viewer);
        applyFilters();
      })
      .catch(function (e) { toast('Could not load users: ' + e.message, 'error'); });
  }
  window.loadList = loadList;

  function actionsCell(u) {
    if (locked(u)) return '<span class="tbl-sub">—</span>';
    return '<button class="tbl-btn edit" onclick="openEdit(' + u.id + ')"><i class="fas fa-pencil-alt"></i> Edit</button>' +
      '<button class="tbl-btn del" onclick="openDelete(' + u.id + ')" aria-label="Remove ' +
      escHtml(u.name) + '"><i class="fas fa-user-minus"></i></button>';
  }

  function renderTable() {
    const body = g('tblBody');
    if (!state.rows.length) {
      body.innerHTML = '<div class="empty-state"><i class="fas fa-users"></i><p>' +
        (state.all.length ? 'No users match the filter.'
          : 'No users yet. <a href="javascript:void(0)" onclick="openAdd()" ' +
            'style="color:var(--blue)">Add one</a>.') + '</p></div>';
      return;
    }
    body.innerHTML = state.rows.map(function (u, i) {
      const note = u.is_superuser ? ' · Superuser' : (u.id === ME ? ' · You' : '');
      return '<div class="tbl-row" style="animation-delay:' + (i * 0.03) + 's">' +
        '<div><div class="tbl-name">' + escHtml(u.name) + '</div>' +
          '<div class="tbl-sub">' + escHtml(u.username) + escHtml(note) +
          (u.is_active ? '' : ' · <span class="badge badge-red">Inactive</span>') + '</div></div>' +
        '<div>' + escHtml(u.email) + '</div>' +
        '<div>' + rolePill(u.role) + '</div>' +
        '<div>' + UserMaster.when(u.last_login) + '</div>' +
        '<div class="tbl-actions">' + actionsCell(u) + '</div></div>';
    }).join('');
  }

  window.goPage = function (p) {
    const totalPages = Math.ceil(state.totalCount / state.perPage);
    if (p < 1 || p > totalPages) return;
    state.page = p; applyFilters();
  };

  function findUser(id) {
    return state.all.find(function (u) { return u.id === id; });
  }

  /* ═══ ADD / EDIT MODAL ═══════════════════════════ */
  function roleRadios() { return qsa('input[name="role"]', g('umForm')); }

  function setRole(role) {
    roleRadios().forEach(function (rb) { rb.checked = rb.value === role; });
  }

  function checkedRole() {
    const rb = roleRadios().find(function (r) { return r.checked; });
    return rb ? rb.value : null;
  }

  const picker = UserMaster.picker({
    searchUrl: API.search,
    badges: function (u) { return rolePill(u.role); },
    canPick: function (u) {
      if (state.editing || !locked(u)) return true;
      toast(u.is_superuser ? u.name + ' is a superuser and is always an Admin.'
                           : 'You cannot change your own role.', 'warning');
      return false;
    },
    canChange: function () { return !state.editing; },
    // Someone who already has access opens with their current role selected.
    onPick: function (u) { setRole(u.role); },
  });

  function clearErrors() {
    qsa('.form-error', g('umForm')).forEach(function (el) { el.textContent = ''; });
  }

  function showError(name, message) {
    const el = g('umForm').querySelector('[data-err="' + name + '"]');
    if (el) el.textContent = message;
  }

  function openModal(title, subtitle) {
    g('editModalTitle').textContent = title;
    g('editModalSubtitle').textContent = subtitle;
    g('editModalOverlay').classList.add('open');
    document.body.style.overflow = 'hidden';
  }

  window.openAdd = function () {
    state.editing = null;
    clearErrors();
    picker.reset();
    setRole(null);
    openModal('Add User', 'Give a user access to this module');
    setTimeout(picker.focus, 50);
  };

  window.openEdit = function (id) {
    const u = findUser(id);
    if (!u) { toast('Could not load user', 'error'); return; }
    state.editing = u;
    clearErrors();
    picker.pick(u);
    openModal('Edit User', 'Change ' + u.name + '’s role');
  };

  window.closeEditModal = function () {
    g('editModalOverlay').classList.remove('open');
    document.body.style.overflow = '';
    picker.hide();
    picker.reset();
    state.editing = null;
  };

  window.submitEditModal = function (btn) {
    clearErrors();
    const role = checkedRole();
    const user = picker.picked();
    if (!user) { showError('user', 'Pick a user from the list'); picker.markError(); }
    if (!role) { showError('role', 'Pick a role'); }
    if (!user || !role) return;

    const orig = btn.innerHTML;
    btn.innerHTML = '<span class="loading-spinner"></span> Saving…'; btn.disabled = true;
    const req = state.editing
      ? send(urlFor(API.role, state.editing.id), 'PUT', { role: role })
      : send(API.assign, 'POST', { user_id: user.id, role: role });
    req.then(function (out) {
      if (!out.ok || out.res.success === false) {
        Object.entries(out.res.errors || {}).forEach(function (e) { showError(e[0], e[1][0]); });
        toast(out.res.message || 'Could not save', 'error');
        return;
      }
      toast(out.res.message, 'success');
      closeEditModal();
      loadList();
    })
      .catch(function (e) { toast('Server error: ' + e.message, 'error'); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  /* ═══ REMOVE MODAL ═══════════════════════════════ */
  window.openDelete = function (id) {
    const u = findUser(id);
    if (!u) return;
    state.deleteId = id;
    g('deleteModalRows').innerHTML = [
      ['Name', escHtml(u.name)], ['Email', escHtml(u.email)], ['Role', rolePill(u.role)],
    ].map(function (pair) {
      return '<div class="lmodal-record-row"><span class="lmodal-record-lbl">' + pair[0] +
        '</span><span class="lmodal-record-val">' + pair[1] + '</span></div>';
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
    btn.innerHTML = '<span class="loading-spinner"></span> Removing…'; btn.disabled = true;
    send(urlFor(API.role, state.deleteId), 'DELETE')
      .then(function (out) {
        if (!out.ok) throw new Error(out.res.message || 'Remove failed');
        toast(out.res.message, 'success');
        closeDeleteModal();
        loadList();
      })
      .catch(function (e) { toast('Could not remove: ' + e.message, 'error'); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  /* ═══ FILTERS ════════════════════════════════════ */
  let listTimer = null;
  g('listSearch').addEventListener('input', function (e) {
    clearTimeout(listTimer);
    listTimer = setTimeout(function () {
      state.search = e.target.value; state.page = 1; applyFilters();
    }, 150);
  });
  g('roleFilter').addEventListener('click', function (e) {
    const btn = e.target.closest('button[data-role]');
    if (!btn) return;
    state.role = btn.dataset.role;
    state.page = 1;
    qsa('button', g('roleFilter')).forEach(function (b) {
      b.setAttribute('aria-pressed', String(b === btn));
    });
    applyFilters();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    if (g('editModalOverlay').classList.contains('open') && !picker.isOpen()) closeEditModal();
    if (g('deleteModalOverlay').classList.contains('open')) closeDeleteModal();
  });

  loadList();
})();
