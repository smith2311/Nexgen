/* ═══════════════════════════════════════════════════════
   user_master.js — shared pieces of every module's User Master
   (EPCG, Subsidiary Logistics Cost, …). Needs data_table (LogiTable).

   UserMaster.picker(opts)  searchable combobox of platform users
   UserMaster.toast(msg, type)
   UserMaster.send(url, method, body) -> Promise<{ok, res}>
   UserMaster.when(iso)     "12 Mar 2026", or "Never"

   The page keeps only what differs: its roles, its table and its rules.
═══════════════════════════════════════════════════════ */

window.UserMaster = (function () {
  'use strict';

  const escHtml = LogiTable.escHtml;
  const CSRF = LogiTable.getCookie('csrftoken');

  function g(id) { return document.getElementById(id); }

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
    el._t = setTimeout(function () { el.classList.remove('show'); },
                       type === 'warning' ? 6000 : 3200);
  }

  function send(url, method, body) {
    return fetch(url, {
      method: method, credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF },
      body: body ? JSON.stringify(body) : undefined,
    }).then(function (r) {
      return r.json().then(function (res) { return { ok: r.ok, res: res }; });
    });
  }

  function when(iso) {
    if (!iso) { return '<span class="tbl-sub">Never</span>'; }
    return escHtml(new Date(iso).toLocaleDateString('en-IN',
      { day: '2-digit', month: 'short', year: 'numeric' }));
  }

  /* opts:
       searchUrl       GET ?q= → {data: [user…]}
       badges(user)    html shown after the name in the result list
       onPick(user)    called once a user is chosen
       canPick(user)   optional; return false to refuse the choice
       canChange()     optional; false hides the "Change" link (editing)
     Element ids are fixed by the shared markup: userSearch, userResults,
     userPickField, userPicked. */
  function picker(opts) {
    const search = g('userSearch');
    const results = g('userResults');
    const field = g('userPickField');
    const box = g('userPicked');
    let timer = null;
    let seq = 0;
    let found = [];
    let active = -1;
    let picked = null;

    function show(list) {
      found = list;
      active = -1;
      results.innerHTML = list.length ? list.map(function (u, i) {
        const badges = opts.badges ? opts.badges(u) : '';
        return '<li role="option" id="umOpt' + i + '" data-i="' + i + '" aria-selected="false">' +
          escHtml(u.name) + (badges ? ' ' + badges : '') +
          '<small>' + escHtml(u.email) + '</small></li>';
      }).join('') : '<li class="um-empty">No active user matches. They must sign in to the platform once first.</li>';
      results.hidden = false;
      search.setAttribute('aria-expanded', 'true');
    }

    function hide() {
      results.hidden = true;
      search.setAttribute('aria-expanded', 'false');
      search.removeAttribute('aria-activedescendant');
    }

    function run() {
      const mine = ++seq;
      fetch(opts.searchUrl + '?q=' + encodeURIComponent(search.value.trim()),
            { credentials: 'same-origin' })
        .then(function (r) { return r.json(); })
        .then(function (data) { if (mine === seq) show(data.data || []); })
        .catch(function () { if (mine === seq) hide(); });
    }

    function reset() {
      picked = null;
      search.value = '';
      search.classList.remove('error');
      box.hidden = true;
      field.hidden = false;
    }

    function pick(user) {
      if (opts.canPick && opts.canPick(user) === false) return;
      picked = user;
      hide();
      field.hidden = true;
      const changeable = !opts.canChange || opts.canChange();
      box.innerHTML = '<i class="fas fa-user-circle" style="font-size:22px;color:var(--blue)"></i>' +
        '<div><b>' + escHtml(user.name) + '</b><small>' + escHtml(user.email) + '</small></div>' +
        (changeable ? '<button type="button" class="um-change">Change</button>' : '');
      box.hidden = false;
      const change = box.querySelector('.um-change');
      if (change) {
        change.addEventListener('click', function () { reset(); search.focus(); });
      }
      opts.onPick(user);
    }

    search.addEventListener('input', function () {
      clearTimeout(timer);
      timer = setTimeout(run, 200);
    });
    search.addEventListener('focus', function () { if (!picked) run(); });
    search.addEventListener('keydown', function (e) {
      const items = [...results.querySelectorAll('li[data-i]')];
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        if (!items.length) return;
        e.preventDefault();
        active = (active + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
        items.forEach(function (li, i) { li.setAttribute('aria-selected', String(i === active)); });
        search.setAttribute('aria-activedescendant', 'umOpt' + active);
        items[active].scrollIntoView({ block: 'nearest' });
      } else if (e.key === 'Enter') {
        e.preventDefault();
        if (active >= 0) pick(found[active]);
      } else if (e.key === 'Escape') {
        hide();
      }
    });
    results.addEventListener('mousedown', function (e) {
      const li = e.target.closest('li[data-i]');
      if (li) { e.preventDefault(); pick(found[+li.dataset.i]); }
    });
    search.addEventListener('blur', function () { setTimeout(hide, 120); });

    return {
      pick: pick,
      reset: reset,
      hide: hide,
      focus: function () { search.focus(); },
      picked: function () { return picked; },
      isOpen: function () { return !results.hidden; },
      markError: function () { search.classList.add('error'); },
    };
  }

  return { picker: picker, toast: toast, send: send, when: when };
})();
