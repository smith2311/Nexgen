/* ═══════════════════════════════════════════════════════════════════════
   re_live.js — the Live Data tab of the Real Estate Master screen, and the
   switch between it and the Uploaded Data tab (re_master.js).

   The register is a few hundred rows, so it is fetched once and searched,
   filtered, sorted and paged here. Columns, their labels and which ones get a
   filter come from portfolio_columns.LIVE_COLUMNS (the |json_script block),
   the same list the Excel export uses, so the two cannot drift. Country,
   State and Division arrive as names; the server resolves the ids.

   The tab is read-only: these rows belong to the Real Estate register and are
   changed there, not here.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  var U = window.REUtil;
  if (typeof RE_URLS === 'undefined' || !RE_URLS.live) { return; }

  var CONST = U.readJson('re-constants') || {};
  var COLUMNS = U.readJson('re-live-columns') || [];
  var FILTERS = COLUMNS.filter(function (c) { return c.filter; });

  var HIDDEN_KEY = 're_live_hidden_columns';
  var TAB_KEY = 're_master_tab';
  var PANES = ['live', 'uploaded'];

  var state = {
    rows: [], shown: [], page: 1, pageSize: 25,
    sort: 'unique_code', dir: 'asc', search: '', filters: {},
  };
  var multi = {};

  /* ── tabs ────────────────────────────────────────────────────────────── */

  function storedTab() {
    var fromHash = window.location.hash.replace('#', '');
    if (PANES.indexOf(fromHash) > -1) { return fromHash; }
    try {
      var saved = localStorage.getItem(TAB_KEY);
      return PANES.indexOf(saved) > -1 ? saved : 'live';
    } catch (e) {
      return 'live';
    }
  }

  function showTab(name) {
    document.querySelectorAll('.re-view-tab').forEach(function (t) {
      var on = t.dataset.pane === name;
      t.classList.toggle('is-active', on);
      t.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    document.querySelectorAll('.re-pane').forEach(function (p) {
      p.hidden = p.dataset.pane !== name;
    });
    document.querySelectorAll('[data-pane-action]').forEach(function (b) {
      b.hidden = b.dataset.paneAction !== name;
    });
    try { localStorage.setItem(TAB_KEY, name); } catch (e) { /* ignore */ }
    if (window.history.replaceState) {
      window.history.replaceState(null, '', '#' + name);
    }
  }

  /* ── columns ─────────────────────────────────────────────────────────── */

  function hiddenColumns() {
    try {
      var saved = JSON.parse(localStorage.getItem(HIDDEN_KEY));
      if (Array.isArray(saved)) { return saved; }
    } catch (e) { /* private window or blocked storage */ }
    return COLUMNS.filter(function (c) { return c.hidden; })
                  .map(function (c) { return c.label; });
  }

  function setHiddenColumns(list) {
    try { localStorage.setItem(HIDDEN_KEY, JSON.stringify(list)); } catch (e) { /* ignore */ }
  }

  function visibleColumns() {
    var hidden = hiddenColumns();
    return COLUMNS.filter(function (c) { return hidden.indexOf(c.label) === -1; });
  }

  function isNumeric(col) { return col.type === 'num' || col.type === 'money'; }

  function cell(row, col) {
    var v = row[col.key];
    if (v === null || v === undefined || v === '') {
      return '<span class="re-cell-muted">—</span>';
    }
    switch (col.type) {
      case 'money': return U.amount(v);
      case 'num':   return U.int(v);
      case 'date':  return U.dateText(v);
    }
    if (col.key === 'agreement_status') {
      return U.badge(v, String(v).toLowerCase() === 'live' ? 'green' : 'muted');
    }
    if (col.key === 'unique_code' || col.key === 'landlord') {
      return '<span class="re-cell-strong">' + U.esc(v) + '</span>';
    }
    return U.esc(v);
  }

  /* ── search, filter, sort ────────────────────────────────────────────── */

  function compare(a, b, col) {
    var x = a[col.key], y = b[col.key];
    if (isNumeric(col)) { return (Number(x) || 0) - (Number(y) || 0); }
    return String(x || '').localeCompare(String(y || ''), undefined,
                                         { numeric: true, sensitivity: 'base' });
  }

  function apply() {
    var needle = state.search.toLowerCase();
    var active = FILTERS.filter(function (f) {
      return (state.filters[f.key] || []).length;
    });

    var rows = state.rows.filter(function (r) {
      if (needle && r._text.indexOf(needle) === -1) { return false; }
      return active.every(function (f) {
        return state.filters[f.key].indexOf(r[f.key] || '') > -1;
      });
    });

    var col = COLUMNS.filter(function (c) { return c.key === state.sort; })[0];
    if (col) {
      var sign = state.dir === 'desc' ? -1 : 1;
      rows.sort(function (a, b) { return sign * compare(a, b, col); });
    }

    state.shown = rows;
    var pages = Math.max(1, Math.ceil(rows.length / state.pageSize));
    state.page = Math.min(state.page, pages);
    render();
  }

  /* ── table ───────────────────────────────────────────────────────────── */

  function renderHead() {
    var html = '<th class="re-cell-num">Sr. No.</th>' +
      visibleColumns().map(function (c) {
        var sorted = state.sort === c.key;
        return '<th class="re-sortable' + (sorted ? ' re-sorted' : '') +
               (isNumeric(c) ? ' re-cell-num' : '') + '" data-sort="' + c.key + '">' +
               U.esc(c.label) + '<i class="fas fa-sort' +
               (sorted ? (state.dir === 'asc' ? '-up' : '-down') : '') +
               ' re-sort-ind"></i></th>';
      }).join('');
    U.$('reLiveHead').innerHTML = html;

    U.$('reLiveHead').querySelectorAll('[data-sort]').forEach(function (th) {
      th.addEventListener('click', function () {
        var key = th.dataset.sort;
        state.dir = (state.sort === key && state.dir === 'asc') ? 'desc' : 'asc';
        state.sort = key;
        state.page = 1;
        apply();
      });
    });
  }

  function renderBody() {
    var cols = visibleColumns();
    var body = U.$('reLiveBody');
    var start = (state.page - 1) * state.pageSize;
    var page = state.shown.slice(start, start + state.pageSize);

    if (!page.length) {
      body.innerHTML = '<tr><td class="re-empty" colspan="' + (cols.length + 1) + '">' +
        '<i class="fas fa-inbox"></i>No agreements found.' +
        (state.rows.length ? ' Try clearing the filters.' : '') + '</td></tr>';
      return;
    }

    body.innerHTML = page.map(function (row, i) {
      return '<tr><td class="re-cell-num"><span class="re-cell-muted">' +
        (start + i + 1) + '</span></td>' +
        cols.map(function (c) {
          return '<td class="' + (isNumeric(c) ? 're-cell-num' : '') + '">' +
                 cell(row, c) + '</td>';
        }).join('') + '</tr>';
    }).join('');
  }

  function render() {
    renderHead();
    renderBody();

    var count = state.shown.length;
    var meta = {
      page: state.page, page_size: state.pageSize, count: count,
      pages: Math.max(1, Math.ceil(count / state.pageSize)),
    };
    var from = count ? (meta.page - 1) * meta.page_size + 1 : 0;
    var to = Math.min(meta.page * meta.page_size, count);

    U.$('reLiveCount').textContent = count
      ? 'Showing ' + from + '–' + to + ' of ' + U.int(count) + ' agreements' +
        (count < state.rows.length ? ' (filtered from ' + U.int(state.rows.length) + ')' : '')
      : 'No agreements';
    U.$('reLivePagiInfo').textContent = count ? 'Page ' + meta.page + ' of ' + meta.pages : '';

    U.pagination(U.$('reLivePagiBtns'), meta, function (p) {
      state.page = p;
      render();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  }

  /* ── loading ─────────────────────────────────────────────────────────── */

  function searchText(row) {
    return COLUMNS.map(function (c) { return row[c.key]; })
                  .filter(function (v) { return v !== null && v !== undefined; })
                  .join(' ').toLowerCase();
  }

  // A filter with a ``parent`` (State under Country) offers only the values
  // found in rows whose parent is ticked; nothing ticked offers them all.
  function distinct(key) {
    var spec = FILTERS.filter(function (f) { return f.key === key; })[0] || {};
    var under = spec.parent ? (state.filters[spec.parent] || []) : [];
    var seen = {};
    state.rows.forEach(function (r) {
      if (!r[key]) { return; }
      if (under.length && under.indexOf(r[spec.parent] || '') === -1) { return; }
      seen[r[key]] = true;
    });
    return Object.keys(seen).sort(function (a, b) {
      return a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' });
    });
  }

  // Built once: each multiSelect adds a document listener, so a refresh only
  // swaps the options (which also drops a selection that no longer exists).
  function buildFilters() {
    var host = U.$('lFilters');
    if (!host.childElementCount) {
      host.innerHTML = FILTERS.map(function (f) {
        return '<div class="re-field"><span class="re-field-label">' + U.esc(f.label) +
               '</span><div class="re-multi" data-filter="' + f.key + '"></div></div>';
      }).join('');
      FILTERS.forEach(function (f) {
        multi[f.key] = U.multiSelect(host.querySelector('[data-filter="' + f.key + '"]'),
          'All', [], function (v) {
            state.filters[f.key] = v;
            refreshChildren(f.key);
            state.page = 1;
            apply();
          });
      });
    }
    // Parents before children, so a child narrows by the parent's new value.
    FILTERS.filter(function (f) { return !f.parent; }).concat(
      FILTERS.filter(function (f) { return f.parent; })
    ).forEach(function (f) {
      multi[f.key].setOptions(distinct(f.key));
      state.filters[f.key] = multi[f.key].value();
    });
  }

  /** Re-offer the filters under ``parentKey``; setOptions drops stale ticks. */
  function refreshChildren(parentKey) {
    FILTERS.forEach(function (f) {
      if (f.parent !== parentKey) { return; }
      multi[f.key].setOptions(distinct(f.key));
      state.filters[f.key] = multi[f.key].value();
    });
  }

  async function load(fresh) {
    var err = U.$('reLiveError');
    var btn = U.$('reLiveRefresh');
    err.hidden = true;
    btn.disabled = true;
    U.$('reLiveBody').innerHTML = '<tr><td class="re-loading" colspan="' +
      (visibleColumns().length + 1) + '"><span class="re-spinner"></span> ' +
      'Loading live data…</td></tr>';

    try {
      var res = await U.api(U.withParams(RE_URLS.live, { fresh: fresh ? 1 : '' }));
      state.rows = (res.data || []).map(function (r) {
        r._text = searchText(r);
        return r;
      });
      buildFilters();
      apply();

      U.$('reLiveTabCount').textContent = U.int(state.rows.length);
      U.$('reLiveAsOf').textContent = res.as_of
        ? 'As of ' + new Date(res.as_of).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
        : '';
      if (fresh) { U.toast('Live data refreshed'); }
    } catch (e) {
      U.$('reLiveBody').innerHTML = '';
      U.$('reLiveTabCount').textContent = '!';
      U.$('reLiveErrorText').textContent =
        U.errorMessage(e, 'Could not load the live Real Estate register.');
      err.hidden = false;
    } finally {
      btn.disabled = false;
    }
  }

  /* ── export ──────────────────────────────────────────────────────────── */

  // The search, ticked filters and sort on screen, so the workbook holds the
  // rows the table is showing; nothing set exports the whole register. One
  // f_<key> parameter per ticked value, since a value may itself hold a comma.
  function exportUrl() {
    var params = new URLSearchParams();
    if (state.search) { params.append('search', state.search); }
    FILTERS.forEach(function (f) {
      (state.filters[f.key] || []).forEach(function (v) { params.append('f_' + f.key, v); });
    });
    params.append('sort', state.sort);
    params.append('dir', state.dir);
    return RE_URLS.liveExport + '?' + params.toString();
  }

  /* ── controls ────────────────────────────────────────────────────────── */

  function buildControls() {
    var labels = COLUMNS.map(function (c) { return c.label; });
    multi.columns = U.multiSelect(U.$('lColumns'), 'Columns', labels, function (visible) {
      setHiddenColumns(labels.filter(function (l) { return visible.indexOf(l) === -1; }));
      render();
    });
    var hidden = hiddenColumns();
    multi.columns.set(labels.filter(function (l) { return hidden.indexOf(l) === -1; }));

    U.$('lPageSize').innerHTML = U.optionsHtml(
      (CONST.page_sizes || [25, 50, 100]).map(function (n) {
        return { value: n, label: n + ' per page' };
      }), state.pageSize);
    U.$('lPageSize').addEventListener('change', function () {
      state.pageSize = Number(this.value);
      state.page = 1;
      apply();
    });

    U.$('lSearch').addEventListener('input', U.debounce(function () {
      state.search = U.$('lSearch').value.trim();
      state.page = 1;
      apply();
    }, 250));

    U.$('reLiveClear').addEventListener('click', function () {
      state.search = '';
      U.$('lSearch').value = '';
      FILTERS.forEach(function (f) {
        state.filters[f.key] = [];
        if (multi[f.key]) { multi[f.key].set([]); }
      });
      if (state.rows.length) {
        FILTERS.forEach(function (f) { refreshChildren(f.key); });
      }
      state.page = 1;
      apply();
      U.toast('Filters cleared');
    });

    U.$('reLiveRefresh').addEventListener('click', function () { load(true); });

    var exportBtn = U.$('reLiveExport');
    if (exportBtn) {
      exportBtn.addEventListener('click', function () {
        window.location.href = exportUrl();
        U.toast('Preparing your workbook…');
      });
    }

    document.querySelectorAll('.re-view-tab').forEach(function (t) {
      t.addEventListener('click', function () { showTab(t.dataset.pane); });
    });
  }

  /* ── boot ────────────────────────────────────────────────────────────── */

  document.addEventListener('DOMContentLoaded', function () {
    showTab(storedTab());
    buildControls();
    load(false);
  });
})();
