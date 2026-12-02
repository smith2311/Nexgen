/* ═══════════════════════════════════════════════════════════════════════
   sl_dashboard.js — Subsidiary Logistics Cost dashboard

   One call to /sub/api/dashboard/ fills every KPI, chart and the breakdown
   table, so no two panels can disagree.

   Chart.js comes from the same CDN and version the grocery dashboard pins, so
   the two share one cached copy. If it fails to load the page still works:
   the tables are plain DOM and each chart falls back to its empty state.

   The two percentages match SubsidiaryLogCost.aspx.cs exactly:
       Log Cost % = OB / Sales
       Overall  % = (CHA + OB + WH) / Sales
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  if (typeof SL_URLS === 'undefined') { return; }

  var charts = {};
  var state = { year: '', period: 'YTD', month: '', quarter: '',
                country: '', subsidiary: '' };
  var booted = false;

  var $ = function (id) { return document.getElementById(id); };
  var hasChart = function () { return typeof Chart !== 'undefined'; };

  var COLOR = {
    blue: '#0076c8', teal: '#00c2a8', green: '#10b981', amber: '#f59e0b',
    red: '#ef4444', purple: '#8b5cf6', slate: '#64748b', navy: '#0b1f3a',
  };
  var SERIES = [COLOR.blue, COLOR.teal, COLOR.amber, COLOR.purple, COLOR.green,
                COLOR.red, COLOR.slate, COLOR.navy];
  var BAND = { low: COLOR.green, mid: COLOR.amber, high: COLOR.red,
               none: COLOR.slate };

  /* ── formatting ──────────────────────────────────────────────────────── */

  function esc(v) {
    if (v === null || v === undefined) { return ''; }
    return String(v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;',
               '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  // Figures are captured in crore, as the upload template states, so they are
  // shown with the unit rather than as bare numbers that invite misreading.
  function cr(v) {
    if (v === null || v === undefined) { return '—'; }
    return Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2,
                                               maximumFractionDigits: 2 });
  }

  function pct(v) {
    return (v === null || v === undefined) ? '—' : Number(v).toFixed(2) + '%';
  }

  function pill(value, band) {
    if (value === null || value === undefined) {
      return '<span class="sl-pct none">—</span>';
    }
    return '<span class="sl-pct ' + esc(band) + '">' +
           Number(value).toFixed(2) + '%</span>';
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
    toast._t = setTimeout(function () { el.classList.remove('show'); }, 3600);
  }

  function options(sel, list, value, placeholder) {
    var html = placeholder ? '<option value="">' + esc(placeholder) + '</option>' : '';
    list.forEach(function (o) {
      var v = (o && typeof o === 'object') ? o.value : o;
      var l = (o && typeof o === 'object') ? o.label : o;
      html += '<option value="' + esc(v) + '"' +
              (String(v) === String(value) ? ' selected' : '') + '>' +
              esc(l) + '</option>';
    });
    sel.innerHTML = html;
  }

  function query() {
    var p = [];
    Object.keys(state).forEach(function (k) {
      if (state[k] !== '' && state[k] !== null && state[k] !== undefined) {
        p.push(encodeURIComponent(k) + '=' + encodeURIComponent(state[k]));
      }
    });
    return p.length ? '?' + p.join('&') : '';
  }

  /* ── charts ──────────────────────────────────────────────────────────── */

  function destroy(k) {
    if (charts[k]) { charts[k].destroy(); delete charts[k]; }
  }

  function show(canvasId, emptyId, hasData) {
    var box = $(canvasId).parentElement;
    box.hidden = !hasData;
    $(emptyId).hidden = hasData;
    return hasData && hasChart();
  }

  var BASE = {
    responsive: true,
    maintainAspectRatio: false,
    plugins: { legend: { labels: { boxWidth: 12, font: { size: 11 } } } },
  };

  function legendSide(width) { return width < 420 ? 'bottom' : 'right'; }

  function renderComposition(rows) {
    if (!show('chartComposition', 'emptyComposition', rows.length)) { return; }
    destroy('composition');

    charts.composition = new Chart($('chartComposition'), {
      type: 'doughnut',
      data: {
        labels: rows.map(function (r) { return r.name; }),
        datasets: [{
          data: rows.map(function (r) { return r.value; }),
          backgroundColor: [COLOR.blue, COLOR.amber, COLOR.teal],
          borderWidth: 0,
        }],
      },
      options: Object.assign({}, BASE, {
        cutout: '58%',
        // A legend beside the ring squeezes it to a sliver on a phone, so it
        // drops beneath once the box is narrow — and moves back on rotation.
        onResize: function (chart, size) {
          var pos = legendSide(size.width);
          if (chart.options.plugins.legend.position !== pos) {
            chart.options.plugins.legend.position = pos;
            chart.update('none');
          }
        },
        plugins: {
          legend: { position: legendSide($('chartComposition').parentElement.clientWidth),
                    labels: { boxWidth: 11, font: { size: 11 } } },
          tooltip: { callbacks: { label: function (c) {
            var total = c.dataset.data.reduce(function (a, b) { return a + b; }, 0);
            var share = total ? (c.parsed / total * 100).toFixed(1) : '0.0';
            return c.label + ': ' + cr(c.parsed) + ' Cr (' + share + '%)';
          } } },
        },
      }),
    });
  }

  function renderWorst(rows) {
    if (!show('chartWorst', 'emptyWorst', rows.length)) { return; }
    destroy('worst');

    charts.worst = new Chart($('chartWorst'), {
      type: 'bar',
      data: {
        labels: rows.map(function (r) {
          return r.subsidiary_name || r.country || '—';
        }),
        datasets: [{
          label: 'Overall %',
          data: rows.map(function (r) { return r.overall_pct; }),
          // Bar colour follows the same band as the row's pill, so the chart
          // and the table can never signal different severities.
          backgroundColor: rows.map(function (r) {
            return BAND[r.overall_band] || COLOR.slate;
          }),
          borderRadius: 6,
        }],
      },
      options: Object.assign({}, BASE, {
        indexAxis: 'y',
        plugins: {
          legend: { display: false },
          tooltip: { callbacks: { label: function (c) {
            return 'Overall ' + Number(c.parsed.x).toFixed(2) + '% of sales';
          } } },
        },
        scales: {
          x: { beginAtZero: true,
               ticks: { callback: function (v) { return v + '%'; } } },
          y: { ticks: { font: { size: 10 } } },
        },
      }),
    });
  }

  function renderCountry(rows) {
    var any = rows.some(function (r) { return r.log_cost > 0; });
    if (!show('chartCountry', 'emptyCountry', any)) { return; }
    destroy('country');

    charts.country = new Chart($('chartCountry'), {
      type: 'bar',
      data: {
        labels: rows.map(function (r) { return r.country; }),
        datasets: [{
          label: 'Logistics cost (Cr)',
          data: rows.map(function (r) { return r.log_cost; }),
          backgroundColor: COLOR.blue,
          borderRadius: 6,
        }],
      },
      options: Object.assign({}, BASE, {
        plugins: {
          legend: { display: false },
          tooltip: { callbacks: { label: function (c) {
            var r = rows[c.dataIndex];
            return cr(r.log_cost) + ' Cr  ·  ' + pct(r.overall_pct) + ' of sales';
          } } },
        },
        scales: {
          y: { beginAtZero: true },
          x: { ticks: { font: { size: 10 }, maxRotation: 45, minRotation: 0 } },
        },
      }),
    });
  }

  function renderTrend(rows, d) {
    // Two points are the minimum for a line to mean anything; one bucket is a
    // dot, not a trend. Say WHY rather than offering advice that may already
    // have been followed — "choose YTD" is useless to someone on YTD whose
    // data simply all lands in one month.
    var note = $('emptyTrendText');
    if (note) {
      var period = (d && d.filters && d.filters.period) || 'YTD';
      if (!rows.length) {
        note.textContent = 'No records in this period, so there is nothing '
          + 'to plot.';
      } else if (rows.length === 1) {
        note.textContent = 'Every record in this period falls in '
          + rows[0].label + '. A trend needs at least two months'
          + (period === 'YTD'
              ? ' — add data for other months, or check whether earlier '
                + 'uploads were removed.'
              : ' — switch the period to YTD to widen the window.');
      }
    }

    if (!show('chartTrend', 'emptyTrend', rows.length > 1)) { return; }
    destroy('trend');

    charts.trend = new Chart($('chartTrend'), {
      type: 'line',
      data: {
        labels: rows.map(function (r) { return r.label; }),
        datasets: [
          { label: 'Sales (Cr)', data: rows.map(function (r) { return r.sales; }),
            borderColor: COLOR.blue, backgroundColor: 'rgba(0,118,200,.10)',
            fill: true, tension: .3, pointRadius: 3, yAxisID: 'y' },
          { label: 'Logistics cost (Cr)',
            data: rows.map(function (r) { return r.log_cost; }),
            borderColor: COLOR.amber, backgroundColor: 'rgba(245,158,11,.12)',
            fill: true, tension: .3, pointRadius: 3, yAxisID: 'y' },
        ],
      },
      options: Object.assign({}, BASE, {
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: { labels: { boxWidth: 12, font: { size: 11 } } },
          tooltip: { callbacks: {
            label: function (c) { return c.dataset.label + ': ' + cr(c.parsed.y) + ' Cr'; },
            afterBody: function (items) {
              var r = rows[items[0].dataIndex];
              return 'Overall: ' + pct(r.overall_pct);
            },
          } },
        },
        scales: { y: { beginAtZero: true } },
      }),
    });
  }

  /* ── KPIs ────────────────────────────────────────────────────────────── */

  function renderKpis(d) {
    var t = d.totals;

    // Each money figure is paired with the percentage it produces, and the
    // percentage sits in its own card directly beneath the figure it divides.
    //
    // The pairs are emitted as columns rather than as nine tiles in one flat
    // grid. A flat grid reflows purely on available width, so at some viewport
    // widths a percentage would seat itself beside a figure it has nothing to
    // do with — the pairing would hold only at the widths it was checked at. A
    // column can only ever wrap as a whole, so the two stay together.
    //
    // Every share arrives from the API already divided (see _totals()); none
    // of it is recomputed here.
    //
    // Each money figure carries a letter, and the percentage notes are written
    // in those letters, so a ratio can be traced back to the cards it divides.
    // A percentage card is named after the figure above it plus '%'. Purchase
    // has no card on this dashboard, so it stays spelt out in the CHA formula.
    var columns = [
      { value: { label: 'Total Sales', value: cr(t.total_sales) + ' Cr',
                 icon: 'fas fa-indian-rupee-sign', tone: 'blue', letter: 'A',
                 note: d.subsidiary_count + ' subsidiary row(s)' },
        pct:   { label: 'Overall Log Cost %', share: t.overall_pct,
                 note: '(B + C + D) / A' } },

      { value: { label: 'Import CHA Cost', value: cr(t.import_cha_cost) + ' Cr',
                 icon: 'fas fa-ship', tone: 'teal', letter: 'B',
                 note: 'Customs & handling' },
        pct:   { label: 'Import CHA Cost %', share: t.import_cha_pct,
                 note: 'B / Purchase' } },

      { value: { label: 'OB Logistics Cost',
                 value: cr(t.ob_logistics_cost) + ' Cr',
                 icon: 'fas fa-truck-fast', tone: 'amber', letter: 'C',
                 note: 'Outbound freight' },
        pct:   { label: 'OB Logistics Cost %', share: t.log_cost_pct,
                 note: 'C / A' } },

      { value: { label: 'Warehouse Cost', value: cr(t.wh_cost) + ' Cr',
                 icon: 'fas fa-warehouse', tone: 'purple', letter: 'D',
                 note: 'Own & 3PL' },
        pct:   { label: 'Warehouse Cost %', share: t.wh_pct,
                 note: 'D / A' } },

      // Inventory is stock held, not spend. It has no share of sales to pair
      // with — one written anyway would read as a cost ratio it is not — so
      // this column is the figure on its own.
      { value: { label: 'Inventory', value: cr(t.inventory_value) + ' Cr',
                 icon: 'fas fa-boxes-stacked', tone: 'slate', letter: 'E',
                 note: 'Stock held' } },
    ];

    $('slKpis').innerHTML = columns.map(function (col) {
      return '<div class="sl-kpi-col">' + kpiTile(col.value) +
             (col.pct ? pctTile(d, col.pct) : '') + '</div>';
    }).join('');
  }

  function kpiTile(c) {
    return '<div class="sl-kpi">' +
      '<span class="sl-kpi-icon sl-fill-' + c.tone + '">' +
      '<i class="' + c.icon + '"></i>' +
      (c.letter ? '<span class="sl-kpi-letter">' + esc(c.letter) + '</span>' : '') +
      '</span>' +
      '<span class="sl-kpi-body">' +
      '<span class="sl-kpi-value">' + esc(c.value) + '</span>' +
      '<span class="sl-kpi-label">' + esc(c.label) + '</span>' +
      '<span class="sl-kpi-note">' + esc(c.note) + '</span>' +
      '</span></div>';
  }

  // The percentage half of a pair. The icon tone carries the band, so the card
  // reads as good or bad before the number itself is read. A window with no
  // sales has no ratio at all: that stays slate and prints '—', because 0.00%
  // in green would read as excellent performance.
  function pctTile(d, c) {
    var known = c.share !== null && c.share !== undefined;
    return kpiTile({
      label: c.label,
      value: pct(c.share),
      icon: 'fas fa-percent',
      tone: known ? bandTone(d, c.share) : 'slate',
      note: c.note,
    });
  }

  function bandTone(d, value) {
    var th = d.thresholds || { low: 5, mid: 10 };
    if (value < th.low) { return 'green'; }
    if (value < th.mid) { return 'amber'; }
    return 'red';
  }

  /* ── breakdown table ─────────────────────────────────────────────────── */

  function renderTable(d) {
    var rows = d.breakdown || [];
    var body = $('slBody');

    if (!rows.length) {
      body.innerHTML = '<tr><td class="sl-empty" colspan="10">' +
        '<i class="fas fa-inbox"></i>No records for this filter.</td></tr>';
      $('slFoot').innerHTML = '';
      return;
    }

    body.innerHTML = rows.map(function (r) {
      // MAX(WHType) collapses a subsidiary that has both arrangements into one
      // value; the marker says so rather than presenting a half-truth.
      var whMixed = r.wh_type_mixed
        ? '<i class="fas fa-circle-info sl-mixed" title="This subsidiary has ' +
          'both Own and 3PL rows; one value is shown"></i>' : '';
      return '<tr>' +
        '<td class="num sr">' + r.sr_no + '</td>' +
        '<td class="strong">' + (r.subsidiary_name
            ? esc(r.subsidiary_name)
            : '<span class="sl-muted">— not set —</span>') + '</td>' +
        '<td>' + esc(r.country) + '</td>' +
        '<td class="num">' + cr(r.import_cha_cost) + '</td>' +
        '<td class="num">' + cr(r.ob_logistics_cost) + '</td>' +
        '<td class="num">' + cr(r.wh_cost) + '</td>' +
        '<td>' + (r.wh_type ? esc(r.wh_type) + whMixed
                            : '<span class="sl-muted">—</span>') + '</td>' +
        '<td class="num">' + cr(r.total_sales) + '</td>' +
        '<td class="num">' + pill(r.log_cost_pct, r.log_cost_band) + '</td>' +
        '<td class="num">' + pill(r.overall_pct, r.overall_band) + '</td>' +
      '</tr>';
    }).join('');

    var t = d.totals;
    $('slFoot').innerHTML =
      '<tr>' +
      '<td></td><td>Total</td><td></td>' +
      '<td class="num">' + cr(t.import_cha_cost) + '</td>' +
      '<td class="num">' + cr(t.ob_logistics_cost) + '</td>' +
      '<td class="num">' + cr(t.wh_cost) + '</td>' +
      '<td></td>' +
      '<td class="num">' + cr(t.total_sales) + '</td>' +
      '<td class="num">' + pct(t.log_cost_pct) + '</td>' +
      '<td class="num">' + pct(t.overall_pct) + '</td>' +
      '</tr>';

    $('slRecordCount').textContent =
      d.record_count + ' record(s) · ' + rows.length + ' row(s)';
  }

  function renderAlerts(alerts) {
    $('slAlerts').innerHTML = alerts.map(function (a) {
      var raised = a.value > 0;
      return '<div class="sl-alert ' +
        (raised ? 'is-raised' : 'is-clear') + '">' +
        '<span class="sl-alert-icon sl-fill-' + (raised ? a.tone : 'slate') + '">' +
        '<i class="' + a.icon + '"></i></span><span>' +
        '<span class="sl-alert-value">' + a.value + '</span>' +
        '<span class="sl-alert-label">' + esc(a.label) + '</span>' +
        '</span></div>';
    }).join('');
  }

  /* ── filters ─────────────────────────────────────────────────────────── */

  function syncPeriodVisibility() {
    $('fMonthWrap').hidden = state.period !== 'Month';
    $('fQuarterWrap').hidden = state.period !== 'QTR';
  }

  function buildFilters(d) {
    var o = d.options;

    // Built once; afterwards only the selected values are re-synced, so a
    // reload does not reset a dropdown the user is mid-way through.
    if (!booted) {
      options($('fYear'), o.years, d.filters.year);
      options($('fMonth'), o.months, d.filters.month, '— Select —');
      options($('fQuarter'), o.quarters, d.filters.quarter, '— Select —');
      options($('fCountry'), o.countries, d.filters.country, 'All Countries');
      options($('fSubsidiary'), o.subsidiaries, d.filters.subsidiary,
              'All Subsidiaries');
      $('fPeriod').value = d.filters.period;

      state.year = d.filters.year;
      booted = true;
    }
    syncPeriodVisibility();
  }

  function bind() {
    $('fYear').addEventListener('change', function () {
      state.year = this.value; load();
    });

    $('fPeriod').addEventListener('change', function () {
      state.period = this.value;
      // Clear the sub-selection when switching, so a stale month cannot linger
      // behind a hidden control and silently narrow the window.
      state.month = '';
      state.quarter = '';
      $('fMonth').value = '';
      $('fQuarter').value = '';
      syncPeriodVisibility();
      load();
    });

    $('fMonth').addEventListener('change', function () {
      state.month = this.value; load();
    });
    $('fQuarter').addEventListener('change', function () {
      state.quarter = this.value; load();
    });
    $('fCountry').addEventListener('change', function () {
      state.country = this.value; load();
    });
    $('fSubsidiary').addEventListener('change', function () {
      state.subsidiary = this.value; load();
    });

    $('slReset').addEventListener('click', function () {
      state.period = 'YTD';
      state.month = state.quarter = state.country = state.subsidiary = '';
      $('fPeriod').value = 'YTD';
      $('fMonth').value = '';
      $('fQuarter').value = '';
      $('fCountry').value = '';
      $('fSubsidiary').value = '';
      syncPeriodVisibility();
      load();
      toast('Filters reset');
    });

    $('slRefresh').addEventListener('click', function () {
      load();
      toast('Dashboard refreshed');
    });

    $('slExport').addEventListener('click', function () {
      // The export must reflect what is on screen, so it carries the filters.
      window.location.href = SL_URLS.export + query();
      toast('Preparing your workbook…');
    });
  }

  /* ── load ────────────────────────────────────────────────────────────── */

  async function load() {
    var err = $('slError');
    err.hidden = true;

    try {
      var res = await fetch(SL_URLS.dashboard + query(), {
        credentials: 'same-origin',
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
      });
      if (!res.ok) { throw new Error('HTTP ' + res.status); }
      var d = await res.json();

      buildFilters(d);
      $('slPeriod').textContent = d.period.label;

      renderKpis(d);
      renderComposition(d.composition || []);
      renderWorst((d.ranked && d.ranked.worst_pct) || []);
      renderCountry(d.by_country || []);
      renderTrend(d.trend || [], d);
      renderTable(d);
      renderAlerts(d.alerts || []);

      if (!hasChart()) {
        $('slErrorText').textContent = 'Charts could not load (the chart '
          + 'library is unreachable). Every figure in the tables is still accurate.';
        err.hidden = false;
      }
    } catch (e) {
      $('slKpis').innerHTML = '';
      $('slErrorText').textContent =
        'Could not load the dashboard. ' + (e.message || '');
      err.hidden = false;
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    bind();
    load();
  });
})();
