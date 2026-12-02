/* ═══════════════════════════════════════════════════════════════════════
   re_dashboard.js — the Payments half of the Real Estate dashboard.

   One call to /real-estate/api/dashboard/ fills the payment KPIs, the
   exposure table and the status chart. The Property Portfolio half above it
   is gsp_dashboard.js, fed by the Real Estate service; this file only asks it
   to re-read the service when Refresh is pressed.

   Chart.js comes from the same CDN and version the grocery dashboard pins, so
   the two share one cached copy. If it fails to load the page still works:
   every table is plain DOM, and each chart falls back to its empty-state panel
   rather than a blank box.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  var U = window.REUtil;
  if (typeof RE_URLS === 'undefined') { return; }

  var charts = {};
  var filters = { country: [], currency: [] };
  var multi = {};
  var lastData = null;

  var hasChart = function () { return typeof Chart !== 'undefined'; };

  /* ── palette, shared with the grocery dashboard ─────────────────────── */
  var COLOR = {
    blue: '#0076c8', teal: '#00c2a8', green: '#10b981', amber: '#f59e0b',
    orange: '#f97316', red: '#ef4444', purple: '#8b5cf6', yellow: '#eab308',
    slate: '#64748b', navy: '#0b1f3a',
  };

  // Bucket tone -> chart colour, so a bar and its badge are never different
  // colours for the same status.
  var TONE = {
    green: COLOR.green, amber: COLOR.amber, red: COLOR.red, blue: COLOR.blue,
    orange: COLOR.orange, yellow: COLOR.yellow, muted: COLOR.slate,
  };

  var BASE_OPTS = {
    responsive: true,
    maintainAspectRatio: false,
    plugins: { legend: { labels: { boxWidth: 12, font: { size: 11 } } } },
  };

  function destroy(key) {
    if (charts[key]) { charts[key].destroy(); delete charts[key]; }
  }

  /** Show the canvas or its empty state. Returns true when it is safe to draw. */
  function show(canvasId, emptyId, hasData) {
    var box = U.$(canvasId).parentElement;
    box.hidden = !hasData;
    U.$(emptyId).hidden = hasData;
    return hasData && hasChart();
  }

  /* ── KPI cards ───────────────────────────────────────────────────────── */

  function renderKpis(k, invoices) {
    var tiles = [
      { label: 'Invoices', value: U.int(invoices),
        icon: 'fas fa-file-invoice', tone: 'blue', link: RE_URLS.payments },
      { label: 'Pending Payments', value: U.int(k.pending_payments),
        icon: 'fas fa-clock', tone: k.pending_payments ? 'amber' : 'slate',
        link: RE_URLS.payments + '?status=pending,overdue',
        // Stated on the tile because the two payment tiles deliberately
        // overlap — without this the numbers look like a contradiction.
        note: 'Includes overdue' },
      { label: 'Overdue Payments', value: U.int(k.overdue_payments),
        icon: 'fas fa-circle-exclamation',
        tone: k.overdue_payments ? 'red' : 'slate',
        link: RE_URLS.payments + '?status=overdue',
        note: 'Subset of pending' },
    ];

    U.$('reKpis').innerHTML = tiles.map(function (t) {
      var inner =
        '<span class="re-kpi-icon re-fill-' + t.tone + '"><i class="' + t.icon + '"></i></span>' +
        '<span class="re-kpi-body">' +
        '<span class="re-kpi-value">' + t.value + '</span>' +
        '<span class="re-kpi-label">' + U.esc(t.label) + '</span>' +
        (t.note ? '<span class="re-kpi-note">' + U.esc(t.note) + '</span>' : '') +
        '</span>';
      return t.link
        ? '<a class="re-kpi re-kpi-link" href="' + t.link + '">' + inner + '</a>'
        : '<div class="re-kpi">' + inner + '</div>';
    }).join('');
  }

  /* ── Panel C — exposure by currency ──────────────────────────────────── */

  function renderExposure(rows) {
    var body = U.$('reExposureBody');
    if (!rows.length) {
      body.innerHTML = '<tr><td class="re-empty" colspan="6">' +
        '<i class="fas fa-inbox"></i>No invoices match these filters.</td></tr>';
      return;
    }

    function cell(value, cls) {
      return '<td class="re-cell-num' + (cls && value ? ' ' + cls : '') + '">' +
             (value ? U.amount(value) : '<span class="re-cell-muted">—</span>') +
             '</td>';
    }

    body.innerHTML = rows.map(function (r) {
      return '<tr>' +
        '<td class="re-cell-strong">' + U.esc(r.currency) + '</td>' +
        '<td class="re-cell-num">' + U.int(r.invoices) + '</td>' +
        cell(r.paid, 're-pos') +
        cell(r.pending) +
        cell(r.overdue, 're-neg') +
        cell(r.partially_paid) +
      '</tr>';
    }).join('');
  }

  /* ── Panel D — payment status ────────────────────────────────────────── */

  function renderStatus(panel) {
    var rows = panel.rows || [];

    U.$('reStatusBody').innerHTML = rows.map(function (r) {
      var amounts = (r.amounts || []).length
        ? r.amounts.map(function (a) {
            return U.amount(a.amount) + '<span class="re-cur">' +
                   U.esc(a.currency) + '</span>';
          }).join('<br>')
        : '<span class="re-cell-muted">—</span>';
      return '<tr>' +
        '<td>' + U.badge(r.status, r.tone) + '</td>' +
        '<td class="re-cell-num re-cell-strong">' + U.int(r.invoices) + '</td>' +
        '<td style="font-size:12px">' + amounts + '</td>' +
        '<td class="re-cell-num">' + U.pct(r.pct) + '</td>' +
      '</tr>';
    }).join('');

    var chart = panel.chart || [];
    var any = chart.some(function (c) { return c.value > 0; });
    if (!show('chartStatus', 'emptyStatus', any)) { return; }
    destroy('status');

    charts.status = new Chart(U.$('chartStatus'), {
      type: 'doughnut',
      data: {
        labels: chart.map(function (c) { return c.name; }),
        datasets: [{
          data: chart.map(function (c) { return c.value; }),
          backgroundColor: rows.map(function (r) { return TONE[r.tone] || COLOR.slate; }),
          borderWidth: 0,
        }],
      },
      options: Object.assign({}, BASE_OPTS, {
        cutout: '55%',
        plugins: {
          legend: { position: 'right', labels: { boxWidth: 11, font: { size: 10 } } },
          tooltip: { callbacks: { label: function (c) {
            return c.label + ': ' + c.parsed +
                   (c.parsed === 1 ? ' invoice' : ' invoices');
          } } },
        },
      }),
    });
  }

  /* ── filters ─────────────────────────────────────────────────────────── */

  function buildFilters(options) {
    // Built once, then only their option lists are refreshed — rebuilding the
    // controls on every load would close an open dropdown mid-click.
    if (multi.country) {
      multi.country.setOptions(options.countries);
      multi.currency.setOptions(options.currencies);
      return;
    }

    multi.country = U.multiSelect(U.$('fCountry'), 'All countries',
      options.countries, function (v) { filters.country = v; load(); });
    multi.currency = U.multiSelect(U.$('fCurrency'), 'All currencies',
      options.currencies, function (v) { filters.currency = v; load(); });

    U.$('reClearFilters').addEventListener('click', function () {
      filters = { country: [], currency: [] };
      multi.country.set([]); multi.currency.set([]);
      load();
      U.toast('Filters cleared');
    });
  }

  /* ── load ────────────────────────────────────────────────────────────── */

  function currentUrl(base) {
    return U.withParams(base, {
      country: filters.country,
      currency: filters.currency,
    });
  }

  async function load() {
    var err = U.$('reError');
    var errText = U.$('reErrorText');
    err.hidden = true;

    try {
      var d = await U.api(currentUrl(RE_URLS.dashboard));
      lastData = d;

      U.$('reAsOf').textContent = U.dateText(d.as_of);
      buildFilters(d.options);

      renderKpis(d.kpis, d.status_split.total);
      renderExposure(d.exposure);
      renderStatus(d.status_split);

      if (!hasChart()) {
        errText.textContent = 'Charts could not load (the chart library is '
          + 'unreachable). Every figure in the tables is still accurate.';
        err.hidden = false;
      }
    } catch (e) {
      U.$('reKpis').innerHTML = '';
      // Both tables still held their "Loading…" spinner rows, spinning next to
      // the error banner for as long as the page stayed open.
      ['reExposureBody', 'reStatusBody'].forEach(function (id) {
        var body = U.$(id);
        if (body) {
          body.innerHTML = '<tr><td class="re-loading" colspan="99">Not available.</td></tr>';
        }
      });
      errText.textContent = U.errorMessage(e, 'Could not load the dashboard.');
      err.hidden = false;
    }
  }

  /* ── boot ────────────────────────────────────────────────────────────── */

  document.addEventListener('DOMContentLoaded', function () {
    load();

    U.$('reRefresh').addEventListener('click', function () {
      load();
      // Drop the server's cached copy of the Real Estate register, then let
      // the portfolio half redraw its cards and charts from the fresh one.
      fetch(RE_URLS.portfolioCards + '?fresh=1', { credentials: 'same-origin' })
        .catch(function () { /* the redraw below reports the failure */ })
        .then(function () {
          var again = document.getElementById('gspRefreshBtn');
          if (again) { again.click(); }
        });
      U.toast('Dashboard refreshed');
    });

    var exportBtn = U.$('reExport');
    if (exportBtn) {
      exportBtn.addEventListener('click', function () {
        // The export must reflect what is on screen, so it carries the same
        // filters rather than exporting the unfiltered set.
        window.location.href = currentUrl(RE_URLS.export);
        U.toast('Preparing your workbook…');
      });
    }
  });
})();
