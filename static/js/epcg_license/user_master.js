/* ═══════════════════════════════════════════════════════
   user_master.js
   EPCG User Master — Import Department and GST Team members.
   Same shape as the Port Master; uses the shared components:
   master_page, data_table, modal, user_master.
═══════════════════════════════════════════════════════ */

(function () {
  'use strict';

  const API = UM_CONFIG.urls;
  const ROLE_LABEL = { import: 'Import Department', gst: 'GST Team' };
  const ROLE_BADGE = { import: 'badge-purple', gst: 'badge-green' };

  const escHtml    = LogiTable.escHtml;
  const animateVal = LogiTable.animateVal;
  const toast      = UserMaster.toast;
  const send       = UserMaster.send;
  const when       = UserMaster.when;

  let state = {
    all:        [],
    rows:       [],
    page:       1,
    perPage:    15,
    search:     '',
    role:       '',
    totalCount: 0,
    editing:    null,     // the member being edited, or null when adding
    deleteId:   null,
  };

  function g(id)         { return document.getElementById(id); }
  function qsa(sel, ctx) { return [...(ctx || document).querySelectorAll(sel)]; }
  function urlFor(tpl, id) { return tpl.replace('/0/', '/' + id + '/'); }

  function rolePills(roles) {
    return roles.map(function (r) {
      return '<span class="badge ' + ROLE_BADGE[r] + '">' + escHtml(ROLE_LABEL[r]) + '</span>';
    }).join(' ');
  }

  /* ═══ LIST ═══════════════════════════════════════ */
  function applyFilters() {
    const q = state.search.toLowerCase().trim();
    let rows = state.all;
    if (state.role) {
      rows = rows.filter(function (u) { return u.roles.indexOf(state.role) !== -1; });
    }
    if (q) {
      rows = rows.filter(function (u) {
        return [u.name, u.email, u.username].some(function (v) {
          return (v || '').toLowerCase().includes(q);
        });
      });
    }
    state.totalCount = rows.length;
    const totalPages = Math.max(1, Math.ceil(state.totalCount / state.perPage));
    if (state.page > totalPages) state.page = totalPages;
    const start = (state.page - 1) * state.perPage;
    state.rows = rows.slice(start, start + state.perPage);
    renderTable();
    LogiTable.renderPagination(state);
    g('recordCountBadge').textContent =
      state.totalCount.toLocaleString('en-IN') + ' member' + (state.totalCount !== 1 ? 's' : '');
  }

  function loadList() {
    fetch(API.list, { credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw new Error('Server ' + r.status); return r.json(); })
      .then(function (data) {
        state.all = data.data || [];
        animateVal(g('statTotal'), data.stats.total);
        animateVal(g('statImport'), data.stats['import']);
        animateVal(g('statGst'), data.stats.gst);
        applyFilters();
      })
      .catch(function (e) { toast('Could not load members: ' + e.message, 'error'); });
  }
  window.loadList = loadList;

  function renderTable() {
    const body = g('tblBody');
    if (!state.rows.length) {
      body.innerHTML = '<div class="empty-state"><i class="fas fa-users"></i><p>' +
        (state.all.length ? 'No members match the filter.'
          : 'No Import or GST members yet. <a href="javascript:void(0)" onclick="openAdd()" ' +
            'style="color:var(--blue)">Add one</a>.') + '</p></div>';
      return;
    }
    body.innerHTML = state.rows.map(function (u, i) {
      const open = u.roles.map(function (r) {
        const n = u.open_work[r] || 0;
        return n ? '<b>' + n + '</b> as ' + escHtml(r === 'gst' ? 'GST' : 'Import') : '';
      }).filter(Boolean);
      return '<div class="tbl-row" style="animation-delay:' + (i * 0.03) + 's">' +
        '<div><div class="tbl-name">' + escHtml(u.name) + '</div>' +
          '<div class="tbl-sub">' + escHtml(u.username) +
          (u.is_active ? '' : ' · <span class="badge badge-red">Inactive</span>') + '</div></div>' +
        '<div>' + escHtml(u.email) + '</div>' +
        '<div class="um-roles-cell">' + rolePills(u.roles) + '</div>' +
        '<div class="um-open">' + (open.length ? open.join(', ') : '<span class="tbl-sub">None</span>') + '</div>' +
        '<div>' + when(u.last_login) + '</div>' +
        '<div class="tbl-actions">' +
          '<button class="tbl-btn edit" onclick="openEdit(' + u.id + ')"><i class="fas fa-pencil-alt"></i> Edit</button>' +
          '<button class="tbl-btn del" onclick="openDelete(' + u.id + ')" aria-label="Remove ' +
            escHtml(u.name) + '"><i class="fas fa-user-minus"></i></button>' +
        '</div></div>';
    }).join('');
  }

  window.goPage = function (p) {
    const totalPages = Math.ceil(state.totalCount / state.perPage);
    if (p < 1 || p > totalPages) return;
    state.page = p; applyFilters();
  };

  function findMember(id) {
    return state.all.find(function (u) { return u.id === id; });
  }

  /* ═══ ADD / EDIT MODAL ═══════════════════════════ */
  function roleBoxes() { return qsa('input[name="roles"]', g('umForm')); }

  const picker = UserMaster.picker({
    searchUrl: API.search,
    badges: function (u) { return u.roles.length ? rolePills(u.roles) : ''; },
    canChange: function () { return !state.editing; },
    // Someone already on a team opens with their current roles ticked.
    onPick: function (u) { setRoles(u.roles); },
  });

  function setRoles(roles) {
    roleBoxes().forEach(function (cb) { cb.checked = roles.indexOf(cb.value) !== -1; });
    updateStrandWarning();
  }

  function checkedRoles() {
    return roleBoxes().filter(function (cb) { return cb.checked; })
      .map(function (cb) { return cb.value; });
  }

  // Unticking a role someone still has open requests in strands that work.
  function updateStrandWarning() {
    const user = state.editing;
    const warn = g('umStrandWarn');
    const lost = user ? user.roles.filter(function (r) {
      return checkedRoles().indexOf(r) === -1 && (user.open_work[r] || 0) > 0;
    }) : [];
    warn.hidden = !lost.length;
    g('umStrandText').textContent = lost.map(function (r) {
      const n = user.open_work[r];
      return user.name + ' is the ' + ROLE_LABEL[r] + ' assignee on ' + n +
        ' open request' + (n === 1 ? '' : 's') + '.';
    }).join(' ') + (lost.length ? ' Purchase will need to reassign them.' : '');
  }
  roleBoxes().forEach(function (cb) { cb.addEventListener('change', updateStrandWarning); });

  function clearErrors() {
    qsa('.form-error', g('umForm')).forEach(function (el) { el.textContent = ''; });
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
    setRoles([]);
    openModal('Add Member', 'Give a user the Import or GST role');
    setTimeout(picker.focus, 50);
  };

  window.openEdit = function (id) {
    const u = findMember(id);
    if (!u) { toast('Could not load member', 'error'); return; }
    state.editing = u;
    clearErrors();
    picker.pick(u);
    openModal('Edit Member', 'Change which teams ' + u.name + ' is in');
  };

  window.closeEditModal = function () {
    g('editModalOverlay').classList.remove('open');
    document.body.style.overflow = '';
    picker.hide();
    picker.reset();
    state.editing = null;
  };

  function reportWarnings(res) {
    (res.warnings || []).forEach(function (w) { toast(w, 'warning'); });
  }

  window.submitEditModal = function (btn) {
    clearErrors();
    const roles = checkedRoles();
    let valid = true;
    const user = picker.picked();
    if (!user) {
      g('umForm').querySelector('[data-err="user"]').textContent = 'Pick a user from the list';
      picker.markError();
      valid = false;
    }
    if (!roles.length) {
      g('umForm').querySelector('[data-err="roles"]').textContent =
        state.editing ? 'Pick at least one role, or use Remove' : 'Pick at least one role';
      valid = false;
    }
    if (!valid) return;

    const orig = btn.innerHTML;
    btn.innerHTML = '<span class="loading-spinner"></span> Saving…'; btn.disabled = true;
    const req = state.editing
      ? send(urlFor(API.roles, state.editing.id), 'PUT', { roles: roles })
      : send(API.assign, 'POST', { user_id: user.id, roles: roles });
    req.then(function (out) {
      if (!out.ok || out.res.success === false) {
        Object.entries(out.res.errors || {}).forEach(function (e) {
          const el = g('umForm').querySelector('[data-err="' + e[0] + '"]');
          if (el) el.textContent = e[1][0];
        });
        toast(out.res.message || 'Could not save', 'error');
        return;
      }
      toast(out.res.message, 'success');
      reportWarnings(out.res);
      closeEditModal();
      loadList();
    })
      .catch(function (e) { toast('Server error: ' + e.message, 'error'); })
      .finally(function () { btn.innerHTML = orig; btn.disabled = false; });
  };

  /* ═══ REMOVE MODAL ═══════════════════════════════ */
  window.openDelete = function (id) {
    const u = findMember(id);
    if (!u) return;
    state.deleteId = id;
    const open = u.roles.reduce(function (n, r) { return n + (u.open_work[r] || 0); }, 0);
    g('deleteWarn').textContent = open
      ? u.name + ' still has ' + open + ' open request' + (open === 1 ? '' : 's') +
        ' assigned. Purchase will need to reassign them. The account itself is not deleted.'
      : 'The account itself is not deleted. If they hold no other EPCG role they become Production again.';
    g('deleteModalRows').innerHTML = [
      ['Name', escHtml(u.name)], ['Email', escHtml(u.email)], ['Roles', rolePills(u.roles)],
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
    send(urlFor(API.roles, state.deleteId), 'DELETE')
      .then(function (out) {
        if (!out.ok) throw new Error(out.res.message || 'Remove failed');
        toast(out.res.message, 'success');
        reportWarnings(out.res);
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
