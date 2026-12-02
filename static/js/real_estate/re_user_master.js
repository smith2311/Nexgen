/* ═══════════════════════════════════════════════════════
   re_user_master.js
   Real Estate User Master — one role for now: Admin.
   The search picker, toast and request helper are the shared
   user_master component; this file holds only this module's rules.
═══════════════════════════════════════════════════════ */

(function () {
  'use strict';

  const API = UM_CONFIG.urls;
  const ME = UM_CONFIG.me;
  // Manager and Viewer are no longer handed out, but anyone still holding
  // them is listed with their role so an Admin can promote or remove them.
  const ROLE_LABEL = { admin: 'Admin', manager: 'Manager', viewer: 'Viewer' };
  const ROLE_BADGE = { admin: 'badge-purple', manager: 'badge-blue', viewer: 'badge-green' };

  const escHtml = LogiTable.escHtml;
  const toast = UserMaster.toast;
  const send = UserMaster.send;

  let state = {
    all:        [],
    rows:       [],
    page:       1,
    perPage:    15,
    search:     '',
    totalCount: 0,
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
    const rows = q ? state.all.filter(function (u) { return matches(u, q); }) : state.all;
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
        applyFilters();
      })
      .catch(function (e) { toast('Could not load users: ' + e.message, 'error'); });
  }
  window.loadList = loadList;

  function actionsCell(u) {
    if (locked(u)) return '<span class="tbl-sub">—</span>';
    const promote = u.role === 'admin' ? '' :
      '<button class="tbl-btn edit" onclick="promote(' + u.id + ')"><i class="fas fa-arrow-up"></i> Admin</button>';
    return promote +
      '<button class="tbl-btn del" onclick="openDelete(' + u.id + ')" aria-label="Remove ' +
      escHtml(u.name) + '"><i class="fas fa-user-minus"></i></button>';
  }

  function renderTable() {
    const body = g('tblBody');
    if (!state.rows.length) {
      body.innerHTML = '<div class="empty-state"><i class="fas fa-users"></i><p>' +
        (state.all.length ? 'No users match the search.'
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

  /* ═══ ADD MODAL ══════════════════════════════════ */
  const picker = UserMaster.picker({
    searchUrl: API.search,
    badges: function (u) { return rolePill(u.role); },
    canPick: function (u) {
      if (!locked(u)) return true;
      toast(u.is_superuser ? u.name + ' is a superuser and is always an Admin.'
                           : 'You cannot change your own role.', 'warning');
      return false;
    },
    onPick: function () {},
  });

  function clearErrors() {
    qsa('.form-error', g('umForm')).forEach(function (el) { el.textContent = ''; });
  }

  function showError(name, message) {
    const el = g('umForm').querySelector('[data-err="' + name + '"]');
    if (el) el.textContent = message;
  }

  function assign(userId) {
    return send(API.assign, 'POST', { user_id: userId, role: 'admin' })
      .then(function (out) {
        if (!out.ok || out.res.success === false) {
          Object.entries(out.res.errors || {}).forEach(function (e) { showError(e[0], e[1][0]); });
          toast(out.res.message || 'Could not save', 'error');
          return false;
        }
        toast(out.res.message, 'success');
        loadList();
        return true;
      })
      .catch(function (e) { toast('Server error: ' + e.message, 'error'); return false; });
  }

  window.openAdd = function () {
    clearErrors();
    picker.reset();
    g('editModalOverlay').classList.add('open');
    document.body.style.overflow = 'hidden';
    setTimeout(picker.focus, 50);
  };

  window.closeEditModal = function () {
    g('editModalOverlay').classList.remove('open');
    document.body.style.overflow = '';
    picker.hide();
    picker.reset();
  };

  window.submitEditModal = function (btn) {
    clearErrors();
    const user = picker.picked();
    if (!user) { showError('user', 'Pick a user from the list'); picker.markError(); return; }
    const orig = btn.innerHTML;
    btn.innerHTML = '<span class="loading-spinner"></span> Saving…'; btn.disabled = true;
    assign(user.id)
      .then(function (ok) { if (ok) closeEditModal(); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  window.promote = function (id) { assign(id); };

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
    send(urlFor(API.remove, state.deleteId), 'DELETE')
      .then(function (out) {
        if (!out.ok) throw new Error(out.res.message || 'Remove failed');
        toast(out.res.message, 'success');
        closeDeleteModal();
        loadList();
      })
      .catch(function (e) { toast('Could not remove: ' + e.message, 'error'); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  /* ═══ SEARCH ═════════════════════════════════════ */
  let listTimer = null;
  g('listSearch').addEventListener('input', function (e) {
    clearTimeout(listTimer);
    listTimer = setTimeout(function () {
      state.search = e.target.value; state.page = 1; applyFilters();
    }, 150);
  });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    if (g('editModalOverlay').classList.contains('open') && !picker.isOpen()) closeEditModal();
    if (g('deleteModalOverlay').classList.contains('open')) closeDeleteModal();
  });

  loadList();
})();
