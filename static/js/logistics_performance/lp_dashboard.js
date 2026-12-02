/* ═══════════════════════════════════════════════════════════════════════
   lp_dashboard.js — Logistics Performance dashboard

   One call to /logistics/api/dashboard/ fills every KPI, chart and table, so
   no two panels can disagree about the same period.

   Chart.js comes from the same CDN and version the Subsidiary Logistics Cost
   and Grocery dashboards pin, so all three share one cached copy. If it fails
   to load the page still works: the tables are plain DOM and each chart falls
   back to its own empty state.

   Every definition on screen matches the report it links to — the on-time rule
   is the TAT Report's, the LC% is the Cost Report's, the delay buckets are the
   Courier Performance Report's. See services/perf_charts.py.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  if (typeof LPD_URLS === 'undefined') { return; }

  var charts = {};
  var state = {
    range: '', basis: '', division: '', mode: '', courier: '', plant: '',
    split_by_mode: false
  };
  var booted = false;

  var $ = function (id) { return document.getElementById(id); };
  var hasChart = function () { return typeof Chart !== 'undefined'; };

  var COLOR = {
    blue: '#0076c8', teal: '#00c2a8', green: '#10b981', amber: '#f59e0b',
    red: '#ef4444', purple: '#8b5cf6', slate: '#64748b', navy: '#0b1f3a'
  };
  var SERIES = [COLOR.blue, COLOR.teal, COLOR.amber, COLOR.purple, COLOR.green,
                COLOR.red, COLOR.slate, COLOR.navy, '#f472b6', '#22d3ee',
                '#a3e635', '#fb923c', '#94a3b8'];
  // Green through red, in the order the buckets are stacked: on time first,
  // then progressively later. The scale is the message, so it is defined once
  // and the legend reads its labels from the payload.
  var BUCKET_COLORS = ['#10b981', '#fbbf24', '#f59e0b', '#fb923c', '#ef4444', '#b91c1c'];

  /* ── formatting ──────────────────────────────────────────────────────── */

  function esc(v) {
    if (v === null || v === undefined) { return ''; }
    return String(v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;',
               '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function num(v, dp) {
    if (v === null || v === undefined) { return '—'; }
    return Number(v).toLocaleString('en-IN', {
      minimumFractionDigits: dp || 0, maximumFractionDigits: dp || 0
    });
  }

  // Freight spend runs to crores. Full rupee figures would not fit an axis
  // label or a tile, so they are abbreviated on screen and kept exact in the
  // Excel export.
  function money(v) {
    if (v === null || v === undefined) { return '—'; }
    var n = Number(v);
    var abs = Math.abs(n);
    if (abs >= 10000000) { return '₹' + (n / 10000000).toFixed(2) + ' Cr'; }
    if (abs >= 100000) { return '₹' + (n / 100000).toFixed(2) + ' L'; }
    if (abs >= 1000) { return '₹' + (n / 1000).toFixed(1) + 'K'; }
    return '₹' + n.toFixed(0);
  }

  function pct(v, dp) {
    return (v === null || v === undefined)
      ? '—' : Number(v).toFixed(dp === undefined ? 1 : dp) + '%';
  }

  function days(v) {
    return (v === null || v === undefined) ? '—' : Number(v).toFixed(1) + 'd';
  }

  // A percentage with no denominator is not zero, it is unknown, and the two
  // must not look alike — an unknown on-time rate rendered as a red 0% would
  // read as total failure.
  function pctPill(v) {
    if (v === null || v === undefined) {
      return '<span class="lpd-pct none" title="No shipment here carries a ' +
             'committed TAT to measure against">n/a</span>';
    }
    var band = v >= 95 ? 'low' : (v >= 85 ? 'mid' : 'high');
    return '<span class="lpd-pct ' + band + '">' + Number(v).toFixed(1) + '%</span>';
  }

  function toast(msg, isError) {
    var el = $('lpdToast');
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
    if (!sel) { return; }
    var html = placeholder ? '<option value="">' + esc(placeholder) + '</option>' : '';
    (list || []).forEach(function (o) {
      var v = (o && typeof o === 'object') ? o.key : o;
      var l = (o && typeof o === 'object') ? o.label : o;
      html += '<option value="' + esc(v) + '"' +
              (String(v) === String(value) ? ' selected' : '') + '>' +
              esc(l) + '</option>';
    });
    sel.innerHTML = html;
  }

  /* ── chart plumbing ──────────────────────────────────────────────────── */

  // Show the canvas or its empty state, never both. Returns whether there is
  // anything to draw, so each renderer can bail in one line.
  function toggleEmpty(name, hasRows, message) {
    var box = $('chart' + name);
    var empty = $('empty' + name);
    var text = $('empty' + name + 'Text');
    if (box && box.parentElement) { box.parentElement.hidden = !hasRows; }
    if (empty) { empty.hidden = !!hasRows; }
    if (!hasRows && text && message) { text.textContent = message; }
    return !!hasRows;
  }

  function draw(id, config) {
    if (!hasChart()) { return; }
    var el = $(id);
    if (!el) { return; }
    if (charts[id]) { charts[id].destroy(); }
    charts[id] = new Chart(el.getContext('2d'), config);
  }

  function pctAxis(title) {
    return {
      position: 'right', min: 0, max: 100,
      title: { display: !!title, text: title },
      grid: { drawOnChartArea: false },
      ticks: { callback: function (v) { return v + '%'; } }
    };
  }

  function baseOptions(extraScales, legend) {
    return {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: legend !== false, position: 'bottom',
                  labels: { boxWidth: 12, usePointStyle: true, padding: 14 } }
      },
      scales: Object.assign({
        x: { grid: { display: false },
             ticks: { autoSkip: false, maxRotation: 40, minRotation: 0 } }
      }, extraScales || {})
    };
  }

  /* ══ 1 — COMPANY-WISE SERVICE PERFORMANCE ═══════════════════════════════
     Stacked volume with the on-time rate on its own axis. Volume alone would
     rank a company with four perfect shipments above one with four thousand
     good ones; the rate alone would hide which companies actually matter. */
  function renderCompanyPerf(d) {
    var rows = d.rows || [];
    $('notePerf').textContent = rows.length
      ? num(d.judged) + ' shipments scored · ' + pct(d.on_time_pct) + ' on time overall'
      : '';
    if (!toggleEmpty('CompanyPerf', rows.length)) { return; }

    draw('chartCompanyPerf', {
      type: 'bar',
      data: {
        labels: rows.map(function (r) { return r.label; }),
        datasets: [
          { label: 'On time', data: rows.map(function (r) { return r.on_time; }),
            backgroundColor: COLOR.green, stack: 'vol', order: 3, borderRadius: 3 },
          { label: 'Delayed', data: rows.map(function (r) { return r.delayed; }),
            backgroundColor: COLOR.red, stack: 'vol', order: 3, borderRadius: 3 },
          { label: 'On time %', type: 'line', yAxisID: 'y1', order: 1,
            data: rows.map(function (r) { return r.on_time_pct; }),
            borderColor: COLOR.navy, backgroundColor: COLOR.navy,
            borderWidth: 2, tension: 0.3, pointRadius: 4, pointHoverRadius: 6 }
        ]
      },
      options: Object.assign(baseOptions(), {
        plugins: {
          legend: { position: 'bottom',
                    labels: { boxWidth: 12, usePointStyle: true, padding: 14 } },
          tooltip: { callbacks: { afterBody: function (items) {
            var r = rows[items[0].dataIndex];
            return 'Avg transit ' + days(r.avg_tat) +
                   ' against ' + days(r.committed_tat) + ' committed';
          } } }
        },
        scales: {
          x: { stacked: true, grid: { display: false } },
          y: { stacked: true, beginAtZero: true,
               title: { display: true, text: 'Shipments' },
               ticks: { callback: function (v) { return num(v); } } },
          y1: pctAxis('On time %')
        }
      })
    });
  }

  /* ══ 2 — COMPANY-WISE LOGISTICS COST ════════════════════════════════════
     Spend as bars, LC% as a line, budget as a flat dashed reference. Spend
     says where the money goes; LC% says whether that spend is proportionate
     to what was invoiced, which is the figure the business signs off on. */
  function renderCompanyCost(d) {
    var rows = d.rows || [];
    $('noteCost').textContent = rows.length
      ? money(d.total_spend) + ' total · ' + pct(d.overall_lc_pct, 2) + ' overall LC'
      : '';
    if (!toggleEmpty('CompanyCost', rows.length)) { return; }

    var budget = d.overall_budget_pct;
    draw('chartCompanyCost', {
      type: 'bar',
      data: {
        labels: rows.map(function (r) { return r.label; }),
        datasets: [
          { label: 'Logistics spend', order: 3, borderRadius: 3,
            data: rows.map(function (r) { return r.spend; }),
            backgroundColor: rows.map(function (r) {
              // Red where LC% is over budget, so the bar itself carries the
              // verdict rather than making the eye cross to the line.
              return r.over_budget ? COLOR.red : COLOR.blue;
            }) },
          { label: 'LC %', type: 'line', yAxisID: 'y1', order: 1,
            data: rows.map(function (r) { return r.lc_pct; }),
            borderColor: COLOR.amber, backgroundColor: COLOR.amber,
            borderWidth: 2, tension: 0.3, pointRadius: 4, spanGaps: false },
          { label: 'Budget LC ' + pct(budget, 2), type: 'line', yAxisID: 'y1',
            order: 2, data: rows.map(function () { return budget; }),
            borderColor: COLOR.slate, borderDash: [6, 4], borderWidth: 1.5,
            pointRadius: 0, fill: false }
        ]
      },
      options: Object.assign(baseOptions(), {
        plugins: {
          legend: { position: 'bottom',
                    labels: { boxWidth: 12, usePointStyle: true, padding: 14 } },
          tooltip: { callbacks: {
            label: function (c) {
              if (c.datasetIndex === 0) { return 'Spend ' + money(c.raw); }
              return c.dataset.label + ' ' + pct(c.raw, 2);
            },
            afterBody: function (items) {
              var r = rows[items[0].dataIndex];
              return num(r.shipments) + ' shipments · ' + pct(r.share_pct) +
                     ' of spend · ' + (r.cost_per_kg === null
                       ? 'no weight recorded' : '₹' + r.cost_per_kg + '/kg');
            } } }
        },
        scales: {
          x: { grid: { display: false } },
          y: { beginAtZero: true, title: { display: true, text: 'Spend' },
               ticks: { callback: function (v) { return money(v); } } },
          y1: { position: 'right', beginAtZero: true,
                title: { display: true, text: 'LC %' },
                grid: { drawOnChartArea: false },
                ticks: { callback: function (v) { return v + '%'; } } }
        }
      })
    });
  }

  /* ══ 3 — COURIER-WISE PERFORMANCE ═══════════════════════════════════════
     The Courier Performance report's six delay buckets, stacked as a share of
     each courier's volume. Percentages rather than counts, so a small courier
     with a bad record is as visible as a large one with a good record — which
     is the whole point of a courier comparison. */
  function renderCourierPerf(d) {
    var rows = d.rows || [];
    if (!toggleEmpty('CourierPerf', rows.length)) { return; }

    var datasets = (d.buckets || []).map(function (b, i) {
      return {
        label: b.label,
        backgroundColor: BUCKET_COLORS[i] || COLOR.slate,
        stack: 'b',
        borderRadius: 2,
        data: rows.map(function (r) {
          return r.grand ? Number(((r[b.key] / r.grand) * 100).toFixed(2)) : 0;
        }),
        // Kept alongside so the tooltip can show the actual shipment count
        // behind each percentage.
        counts: rows.map(function (r) { return r[b.key]; })
      };
    });

    draw('chartCourierPerf', {
      type: 'bar',
      data: { labels: rows.map(function (r) { return r.label; }), datasets: datasets },
      options: Object.assign(baseOptions(), {
        indexAxis: rows.length > 6 ? 'y' : 'x',
        plugins: {
          legend: { position: 'bottom',
                    labels: { boxWidth: 12, usePointStyle: true, padding: 14 } },
          tooltip: { callbacks: {
            label: function (c) {
              var n = c.dataset.counts ? c.dataset.counts[c.dataIndex] : null;
              return c.dataset.label + ': ' + pct(c.raw) +
                     (n === null ? '' : ' (' + num(n) + ')');
            },
            afterBody: function (items) {
              var r = rows[items[0].dataIndex];
              return num(r.grand) + ' shipments scored · avg transit ' + days(r.avg_tat);
            } } }
        },
        scales: rows.length > 6 ? {
          x: { stacked: true, max: 100, beginAtZero: true,
               ticks: { callback: function (v) { return v + '%'; } } },
          y: { stacked: true, grid: { display: false } }
        } : {
          x: { stacked: true, grid: { display: false } },
          y: { stacked: true, max: 100, beginAtZero: true,
               ticks: { callback: function (v) { return v + '%'; } } }
        }
      })
    });
  }

  /* ══ 4 — COURIER-WISE COST CONTRIBUTION ═════════════════════════════════ */
  function renderCourierCost(d) {
    var rows = d.rows || [];
    $('noteContrib').textContent = rows.length
      ? 'Top 3 carry ' + pct(d.top3_share) + ' of spend' : '';
    $('courierCount').textContent = rows.length
      ? 'showing ' + d.shown + ' of ' + d.total : '—';

    var body = $('courierCostBody');
    if (!rows.length) {
      toggleEmpty('CourierCost', false);
      if (body) {
        body.innerHTML = '<tr><td class="lpd-empty-cell" colspan="5">' +
                         'No freight cost recorded against a courier.</td></tr>';
      }
      return;
    }
    toggleEmpty('CourierCost', true);

    var labels = rows.map(function (r) { return r.label; });
    var values = rows.map(function (r) { return r.spend; });
    var colors = rows.map(function (_, i) { return SERIES[i % SERIES.length]; });
    // Couriers past the chart's cut-off become one slice rather than vanishing,
    // so the ring still totals the spend the tiles report.
    if (d.others) {
      labels.push('Others (' + (d.total - d.shown) + ')');
      values.push(d.others);
      colors.push('#cbd5e1');
    }

    draw('chartCourierCost', {
      type: 'doughnut',
      data: { labels: labels,
              datasets: [{ data: values, backgroundColor: colors, borderWidth: 0 }] },
      options: {
        responsive: true, maintainAspectRatio: false, cutout: '58%',
        plugins: {
          legend: { position: 'bottom',
                    labels: { boxWidth: 10, usePointStyle: true, padding: 10,
                              font: { size: 11 } } },
          tooltip: { callbacks: { label: function (c) {
            var total = values.reduce(function (a, b) { return a + b; }, 0);
            var share = total ? ((c.raw / total) * 100).toFixed(2) : '0.00';
            return c.label + ': ' + money(c.raw) + ' (' + share + '%)';
          } } }
        }
      }
    });

    body.innerHTML = rows.map(function (r) {
      return '<tr>' +
        '<td title="' + esc(r.label) + '">' + esc(r.label) + '</td>' +
        '<td class="num">' + money(r.spend) + '</td>' +
        '<td class="num">' + pct(r.share_pct, 2) + '</td>' +
        '<td class="num">' + pct(r.weight_pct, 1) + '</td>' +
        '<td class="num">' + (r.cost_per_kg === null ? '—' : '₹' + num(r.cost_per_kg, 2)) + '</td>' +
        '</tr>';
    }).join('');
  }

  /* ── KPI tiles ───────────────────────────────────────────────────────── */

  function renderKpis(d) {
    var fmt = { int: num, money: money, days: days,
                pct: function (v) { return pct(v); } };
    $('lpdKpis').innerHTML = (d.kpis || []).map(function (k) {
      var value = (fmt[k.format] || num)(k.value);
      var delta = '';
      if (k.delta_pct !== null && k.delta_pct !== undefined) {
        // good_up says which direction is welcome, so the renderer never has
        // to know whether it is looking at a count, a transit time or a cost.
        var good = k.good_up ? k.delta_pct >= 0 : k.delta_pct <= 0;
        delta = '<span class="lpd-kpi-delta ' + (good ? 'up' : 'down') + '">' +
                '<i class="fas fa-arrow-' + (k.delta_pct >= 0 ? 'up' : 'down') + '"></i> ' +
                Math.abs(k.delta_pct).toFixed(1) + '%</span>';
      } else if (k.delta_abs !== null && k.delta_abs !== undefined) {
        var goodA = k.good_up ? k.delta_abs >= 0 : k.delta_abs <= 0;
        delta = '<span class="lpd-kpi-delta ' + (goodA ? 'up' : 'down') + '">' +
                (k.delta_abs >= 0 ? '+' : '') + k.delta_abs.toFixed(1) + 'd</span>';
      }
      return '<div class="lpd-kpi">' +
             '<div class="lpd-kpi-label">' + esc(k.label) + '</div>' +
             '<div class="lpd-kpi-value">' + value + '</div>' +
             '<div class="lpd-kpi-foot">' + delta + '</div></div>';
    }).join('');
  }

  function renderCompanyTable(d) {
    var perf = d.charts.company_performance.rows || [];
    var cost = d.charts.company_cost.rows || [];
    var byLabel = {};
    perf.forEach(function (r) { byLabel[r.label] = { p: r }; });
    cost.forEach(function (r) {
      byLabel[r.label] = byLabel[r.label] || {};
      byLabel[r.label].c = r;
    });
    var labels = Object.keys(byLabel);
    $('companyCount').textContent = labels.length + ' companies';

    var body = $('companyBody');
    if (!labels.length) {
      body.innerHTML = '<tr><td class="lpd-empty-cell" colspan="11">' +
                       'No company data in this period.</td></tr>';
      return;
    }
    body.innerHTML = labels.map(function (label, i) {
      var p = byLabel[label].p || {};
      var c = byLabel[label].c || {};
      return '<tr>' +
        '<td class="num">' + (i + 1) + '</td>' +
        '<td><strong>' + esc(label) + '</strong></td>' +
        '<td class="num">' + num(p.total) + '</td>' +
        '<td class="num">' + num(p.on_time) + '</td>' +
        '<td class="num">' + num(p.delayed) + '</td>' +
        '<td class="num">' + pctPill(p.on_time_pct === undefined ? null : p.on_time_pct) + '</td>' +
        '<td class="num">' + days(p.avg_tat) + '</td>' +
        '<td class="num">' + days(p.committed_tat) + '</td>' +
        '<td class="num">' + money(c.spend) + '</td>' +
        '<td class="num">' + pct(c.share_pct === undefined ? null : c.share_pct) + '</td>' +
        '<td class="num">' + pct(c.lc_pct === undefined ? null : c.lc_pct, 2) + '</td>' +
        '</tr>';
    }).join('');
  }

  function renderHealth(d) {
    var rows = d.health || [];
    $('lpdHealth').innerHTML = rows.length
      ? rows.map(function (h) {
          return '<div class="lpd-alert ' + esc(h.level || '') + '">' +
                 '<div class="lpd-alert-n">' + num(h.count) + '</div>' +
                 '<div class="lpd-alert-l">' + esc(h.label) + '</div></div>';
        }).join('')
      : '<div class="lpd-alert ok"><div class="lpd-alert-n">0</div>' +
        '<div class="lpd-alert-l">No master data gaps</div></div>';
  }

  /* ── load ────────────────────────────────────────────────────────────── */

  function qs() {
    var p = new URLSearchParams();
    if (state.range) { p.set('range', state.range); }
    if (state.basis) { p.set('basis', state.basis); }
    if (state.division) { p.set('division', state.division); }
    if (state.mode) { p.set('mode', state.mode); }
    if (state.courier) { p.set('courier', state.courier); }
    if (state.plant) { p.set('plant', state.plant); }
    if (state.split_by_mode) { p.set('split_by_mode', '1'); }
    return p.toString();
  }

  function load() {
    var err = $('lpdError');
    if (err) { err.hidden = true; }

    fetch(LPD_URLS.dashboard + '?' + qs(), {
      headers: { 'X-Requested-With': 'XMLHttpRequest' }
    })
      .then(function (r) {
        if (!r.ok) { throw new Error('Request failed (' + r.status + ')'); }
        return r.json();
      })
      .then(render)
      .catch(function (e) {
        var box = $('lpdError');
        if (box) {
          $('lpdErrorText').textContent =
            'Could not load the dashboard: ' + e.message;
          box.hidden = false;
        }
        toast('Dashboard failed to load', true);
      });
  }

  function render(d) {
    $('lpdPeriod').textContent = d.period_label || '—';

    // The header would otherwise name a period nobody asked for.
    var w = $('lpdWidened');
    if (d.widened_from) {
      $('lpdWidenedText').textContent =
        'No shipments in ' + (d.widened_from_label || d.widened_from).toLowerCase() +
        ' — showing ' + (d.period_label || '') + ' instead. ' +
        'The most recent ' + (d.dataset.basis_label || 'date').toLowerCase() +
        ' in the data is ' + (d.dataset.span_max || 'unknown') + '.';
      w.hidden = false;
    } else if (w) {
      w.hidden = true;
    }

    if (!booted) {
      options($('fRange'), d.ranges, d.range);
      options($('fBasis'), d.bases, d.basis);
      options($('fDivision'), d.filters.divisions, state.division, 'All Companies');
      options($('fMode'), d.filters.modes, state.mode, 'All Modes');
      options($('fCourier'), d.filters.couriers, state.courier, 'All Couriers');
      options($('fPlant'), d.filters.plants, state.plant, 'All Plants');
      booted = true;
    } else {
      // The service may have widened the range; keep the control honest.
      $('fRange').value = d.range;
    }

    renderKpis(d);
    renderCompanyPerf(d.charts.company_performance);
    renderCompanyCost(d.charts.company_cost);
    renderCourierPerf(d.charts.courier_performance);
    renderCourierCost(d.charts.courier_cost);
    renderCompanyTable(d);
    renderHealth(d);
  }

  /* ── wiring ──────────────────────────────────────────────────────────── */

  function bind(id, key) {
    var el = $(id);
    if (!el) { return; }
    el.addEventListener('change', function () {
      state[key] = el.type === 'checkbox' ? el.checked : el.value;
      load();
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    bind('fRange', 'range');
    bind('fBasis', 'basis');
    bind('fDivision', 'division');
    bind('fMode', 'mode');
    bind('fCourier', 'courier');
    bind('fPlant', 'plant');
    bind('fSplitMode', 'split_by_mode');

    $('lpdRefresh').addEventListener('click', function () {
      load();
      toast('Refreshed');
    });

    $('lpdExport').addEventListener('click', function () {
      window.location = LPD_URLS.export + '?' + qs();
    });

    $('lpdReset').addEventListener('click', function () {
      state = { range: '', basis: '', division: '', mode: '', courier: '',
                plant: '', split_by_mode: false };
      booted = false;
      ['fDivision', 'fMode', 'fCourier', 'fPlant'].forEach(function (id) {
        if ($(id)) { $(id).value = ''; }
      });
      if ($('fSplitMode')) { $('fSplitMode').checked = false; }
      load();
    });

    load();
  });
})();
