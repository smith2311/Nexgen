/* Export E2E — page behaviour (vanilla JS; Highcharts only on the dashboard overview). */
(function () {
  'use strict';

  var EXCEL = /\.(xlsx|xlsm|xls)$/i;

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return [].slice.call((root || document).querySelectorAll(sel)); }

  // ── Dialog close wiring (✕, Cancel, backdrop click) ───────────────────
  $$('dialog.e2c-modal').forEach(function (dlg) {
    dlg.addEventListener('click', function (e) {
      if (e.target === dlg || (e.target.closest && e.target.closest('[data-close]'))) dlg.close();
    });
  });

  // ── Dropdown menus: one open at a time, closed by an outside click or Esc ──
  var menus = $$('details.e2c-menu');
  menus.forEach(function (m) {
    m.addEventListener('toggle', function () {
      if (m.open) menus.forEach(function (o) { if (o !== m) o.open = false; });
    });
  });
  document.addEventListener('click', function (e) {
    menus.forEach(function (m) { if (m.open && !m.contains(e.target)) m.open = false; });
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') menus.forEach(function (m) { m.open = false; });
  });

  // ── One drop zone: click or drag an Excel file onto it ────────────────
  // onChange(file|null) is told whether an acceptable file is now chosen.
  function dropZone(drop, onChange) {
    var input = $('input[type=file]', drop);
    var main = $('[data-e2c-drop-main]', drop);
    var idle = main.innerHTML;

    function accept(file) {
      var ok = file && EXCEL.test(file.name);
      drop.classList.toggle('has-file', !!ok);
      if (ok) main.textContent = file.name;
      else if (file) main.textContent = 'Only Excel files (.xlsx, .xls)';
      else main.innerHTML = idle;
      if (!ok) input.value = '';
      onChange(ok ? file : null);
    }
    input.addEventListener('change', function () { accept(input.files[0]); });
    ['dragenter', 'dragover'].forEach(function (ev) {
      drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add('is-over'); });
    });
    ['dragleave', 'drop'].forEach(function (ev) {
      drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove('is-over'); });
    });
    drop.addEventListener('drop', function (e) {
      var file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (!file) return;
      try {
        var dt = new DataTransfer();
        dt.items.add(file);
        input.files = dt.files;
      } catch (err) { /* very old browser: fall back to the file picker */ }
      accept(file);
    });
  }

  // Single-file forms (tracker check, reference lists).
  $$('form[data-e2c-upload]').forEach(function (form) {
    var submit = $('[data-e2c-submit]', form);
    var busy = $('[data-e2c-busy]', form);
    dropZone($('[data-e2c-drop]', form), function (file) { submit.disabled = !file; });
    form.addEventListener('submit', function () {
      submit.disabled = true;
      if (busy) busy.hidden = false;
    });
  });

  // ── Generate: four tiles, each a new file or the last one reused ──────
  $$('form[data-e2c-generate]').forEach(function (form) {
    var slots = $$('[data-e2c-slot]', form);
    var submit = $('[data-e2c-submit]', form);
    var ready = $('[data-e2c-ready]', form);
    var readyWrap = $('[data-e2c-ready-wrap]', form);
    var dots = $$('.e2c-ready-dots span', form);
    var busy = $('[data-e2c-busy]', form);
    var chosen = slots.map(function () { return null; });

    // Reuse is for a dashboard that differs from the latest one, or for a
    // retry with the files kept from a failed attempt (the server checks too).
    function update() {
      var fresh = 0, missing = 0, kept = 0;
      slots.forEach(function (s, i) {
        var reuse = !chosen[i] && s.hasAttribute('data-has-last');
        if (chosen[i]) fresh++;
        else if (!reuse) missing++;
        else if (!s.hasAttribute('data-in-latest')) kept++;
        if (dots[i]) {
          dots[i].classList.toggle('is-on', !!chosen[i]);
          dots[i].classList.toggle('is-reuse', reuse);
        }
      });
      var unchanged = !missing && !fresh && !kept;
      submit.disabled = missing > 0 || unchanged;
      if (missing) ready.textContent = missing + ' file' + (missing > 1 ? 's' : '') + ' to go';
      else if (unchanged) ready.textContent = 'Same files as the latest dashboard — choose at least one new file';
      else if (!fresh) ready.textContent = 'Retry with the files kept from the last try';
      else if (fresh < 4) ready.textContent = fresh + ' new · ' + (4 - fresh) + ' reused';
      else ready.textContent = 'All four files ready';
    }
    slots.forEach(function (slot, i) {
      var msg = $('[data-e2c-slot-msg]', slot);
      var icon = $('[data-e2c-slot-icon]', slot);
      var iconClass = icon ? icon.className : '';
      var drop = slot.hasAttribute('data-e2c-drop') ? slot : $('[data-e2c-drop]', slot);
      dropZone(drop, function (file) {
        chosen[i] = file;
        slot.classList.remove('has-error');
        if (msg) msg.hidden = !!file;
        if (icon) icon.className = file ? 'fas fa-check' : iconClass;
        update();
      });
    });
    update();
    form.addEventListener('submit', function () {
      submit.disabled = true;
      if (readyWrap) readyWrap.hidden = true;
      busy.hidden = false;
    });
  });

  // ── Filters apply as soon as a choice changes ─────────────────────────
  // Empty fields are left out of the URL, so it stays short and readable.
  function submitClean(form) {
    $$('input, select', form).forEach(function (el) {
      if (el.name && !el.value && el.type !== 'checkbox') el.disabled = true;
    });
    form.submit();
  }
  $$('form[data-e2c-autosubmit]').forEach(function (form) {
    $$('select, input[type=checkbox], input[type=radio], input[list]', form).forEach(function (el) {
      el.addEventListener('change', function () { submitClean(form); });
    });
    form.addEventListener('submit', function (e) { e.preventDefault(); submitClean(form); });
  });

  // ── Confirm before a destructive form posts ───────────────────────────
  var confirmDlg = $('#e2cConfirm');
  $$('form[data-e2c-confirm]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      if (form.dataset.confirmed === '1' || !confirmDlg || typeof confirmDlg.showModal !== 'function') return;
      e.preventDefault();
      menus.forEach(function (m) { m.open = false; });
      $('[data-e2c-confirm-title]', confirmDlg).textContent = form.dataset.e2cConfirmTitle || 'Delete this dashboard?';
      $('[data-e2c-confirm-msg]', confirmDlg).textContent = form.getAttribute('data-e2c-confirm');
      confirmDlg.showModal();
      $('[data-e2c-confirm-ok]', confirmDlg).onclick = function () {
        confirmDlg.close();
        form.dataset.confirmed = '1';
        form.submit();
      };
    });
  });

  // ── A <select> whose options are URLs (the saved-dashboard picker) ────
  $$('select[data-e2c-nav-select]').forEach(function (sel) {
    sel.addEventListener('change', function () { if (sel.value) window.location.href = sel.value; });
  });

  // ── Order line → its journey, in a dialog ─────────────────────────────
  var lineDlg = $('#e2cLine');
  function openLine(url) {
    if (!lineDlg || typeof lineDlg.showModal !== 'function') { window.location.href = url; return; }
    var body = $('[data-e2c-line-body]', lineDlg);
    var title = $('[data-e2c-line-title]', lineDlg);
    body.innerHTML = '<div class="e2c-empty"><i class="fas fa-spinner fa-spin"></i>Loading…</div>';
    title.textContent = 'Order line';
    lineDlg.showModal();
    fetch(url, { credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (html) {
        body.innerHTML = html;
        var head = $('[data-e2c-line-heading]', body);
        if (head) title.textContent = head.getAttribute('data-e2c-line-heading');
      })
      .catch(function () { body.innerHTML = '<div class="e2c-empty">Could not load this line — please try again.</div>'; });
  }
  // Delegated, so lines loaded later (the Dashboard's side panel) open too.
  document.addEventListener('click', function (e) {
    var el = e.target.closest && e.target.closest('[data-e2c-line]');
    if (!el || e.target.closest('a, button')) return;
    openLine(el.getAttribute('data-e2c-line'));
  });
  document.addEventListener('keydown', function (e) {
    var el = e.target.closest && e.target.closest('[data-e2c-line]');
    if (el && e.target === el && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      openLine(el.getAttribute('data-e2c-line'));
    }
  });

  // ── Dashboard: a summary row → its orders in a side panel ─────────────
  // The panel lists the row's orders (the dashboard's filters applied); an
  // order opens its lines in place; a line opens its journey dialog.
  var drawer = $('#e2cDrawer');
  if (drawer) {
    var dBody = $('[data-e2c-drawer-body]', drawer);
    var dTitle = $('[data-e2c-drawer-title]', drawer);
    var dSub = $('[data-e2c-drawer-sub]', drawer);
    var dHead = $('.e2c-drawer-head', drawer);
    var current = null;
    var LOADING = '<div class="e2c-empty"><i class="fas fa-spinner fa-spin"></i>Loading…</div>';

    function get(url) {
      return fetch(url, { credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); });
    }
    function closeDrawer() {
      drawer.hidden = true;
      document.body.classList.remove('e2c-drawer-open');
      if (current) current.classList.remove('is-selected');
      current = null;
    }
    function openDrawer(tr) {
      if (current) current.classList.remove('is-selected');
      current = tr;
      tr.classList.add('is-selected');
      dTitle.textContent = tr.dataset.title;
      dSub.textContent = tr.dataset.full !== tr.dataset.title ? tr.dataset.full : '';
      dHead.className = 'e2c-drawer-head' + (tr.dataset.tone ? ' e2c-tone--' + tr.dataset.tone : '');
      dBody.innerHTML = LOADING;
      drawer.hidden = false;
      document.body.classList.add('e2c-drawer-open');
      var q = drawer.dataset.query;
      var url = drawer.dataset.url + '?' + (q ? q + '&' : '') + 'row=' + encodeURIComponent(tr.dataset.e2cSumRow);
      get(url).then(function (html) { if (current === tr) dBody.innerHTML = html; })
        .catch(function () { dBody.innerHTML = '<div class="e2c-empty">Could not load the orders — please try again.</div>'; });
    }
    $$('tr[data-e2c-sum-row]').forEach(function (tr) {
      tr.addEventListener('click', function () { if (current === tr && !drawer.hidden) closeDrawer(); else openDrawer(tr); });
      tr.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openDrawer(tr); }
      });
    });
    $('[data-e2c-drawer-close]', drawer).addEventListener('click', closeDrawer);
    document.addEventListener('keydown', function (e) {
      var dlg = $('#e2cLine');
      if (e.key === 'Escape' && !drawer.hidden && !(dlg && dlg.open)) closeDrawer();
    });
    function fold(head) {
      head.setAttribute('aria-expanded', 'false');
      head.parentNode.classList.remove('is-open');
      head.nextElementSibling.hidden = true;
    }
    // An order → its lines, opened in place; one order is open at a time,
    // and a second click folds it away.
    dBody.addEventListener('click', function (e) {
      var more = e.target.closest && e.target.closest('[data-e2c-more]');
      if (more) { more.parentNode.classList.add('is-all'); more.remove(); return; }
      var head = e.target.closest && e.target.closest('[data-e2c-order]');
      if (!head) return;
      var body = head.nextElementSibling;
      if (head.getAttribute('aria-expanded') === 'true') { fold(head); return; }
      $$('[data-e2c-order][aria-expanded="true"]', dBody).forEach(fold);
      head.setAttribute('aria-expanded', 'true');
      head.parentNode.classList.add('is-open');
      body.hidden = false;
      if (!body.dataset.loaded) {
        body.innerHTML = LOADING;
        get(head.getAttribute('data-e2c-order'))
          .then(function (html) { body.innerHTML = html; body.dataset.loaded = '1'; })
          .catch(function () { body.innerHTML = '<div class="e2c-empty">Could not load the lines.</div>'; });
      }
      // Keep the opened order's header in view under the sticky search bar.
      var bar = $('[data-e2c-psearch]', dBody);
      var top = head.parentNode.offsetTop - (bar ? bar.offsetHeight + 8 : 0);
      if (top < dBody.scrollTop) dBody.scrollTop = top;
    });

    // Search (order, customer, country, material code / description) and sort,
    // all in the browser — the panel already holds every order of the row.
    function applySearch() {
      var input = $('[data-e2c-psearch-input]', dBody);
      var list = $('[data-e2c-olist]', dBody);
      if (!input || !list) return;
      var words = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      var items = $$('.e2c-oitem', list);
      var shown = 0;
      items.forEach(function (li) {
        var text = li.dataset.search || '';
        var hit = words.every(function (w) { return text.indexOf(w) !== -1; });
        li.hidden = !hit;
        if (hit) shown++;
      });
      var count = $('[data-e2c-psearch-count]', dBody);
      if (count) count.textContent = words.length ? shown + ' of ' + items.length + ' orders'
                                                  : items.length + (items.length === 1 ? ' order' : ' orders');
      var empty = $('[data-e2c-psearch-empty]', dBody);
      if (empty) empty.hidden = !(words.length && !shown);
    }
    function applySort(by) {
      var list = $('[data-e2c-olist]', dBody);
      if (!list) return;
      var num = function (li, k) { return parseFloat(li.dataset[k]) || 0; };
      $$('.e2c-oitem', list).sort(function (a, b) {
        if (by === 'pending') return num(b, 'pending') - num(a, 'pending');
        if (by === 'number') return a.dataset.number.localeCompare(b.dataset.number, undefined, { numeric: true });
        return num(b, 'age') - num(a, 'age') || a.dataset.number.localeCompare(b.dataset.number, undefined, { numeric: true });
      }).forEach(function (li) { list.appendChild(li); });
    }
    dBody.addEventListener('input', function (e) {
      if (e.target.matches('[data-e2c-psearch-input]')) applySearch();
    });
    dBody.addEventListener('change', function (e) {
      if (e.target.matches('[data-e2c-psearch-sort]')) applySort(e.target.value);
    });
  }

  // ── Pending: a tree that opens one level per click ────────────────────
  // Each row carries the URL of its children (an HTML fragment of rows) or,
  // for an order line, of its journey. Rows record their path from the root,
  // so closing a row removes everything opened beneath it.
  var SEP = '\u0001';
  $$('table[data-e2c-drill]').forEach(function (table) {
    var tbody = table.tBodies[0];
    var cache = {};
    $$('tr', tbody).forEach(function (tr) { tr.dataset.path = tr.dataset.key || ''; });

    function close(tr) {
      var prefix = tr.dataset.path + SEP;
      $$('tr', tbody).forEach(function (r) {
        if (r.dataset.path && r.dataset.path.indexOf(prefix) === 0) r.remove();
      });
      tr.setAttribute('aria-expanded', 'false');
    }
    function insert(tr, html) {
      var holder = document.createElement('tbody');
      holder.innerHTML = html;
      var after = tr;
      [].slice.call(holder.children).forEach(function (row) {
        row.dataset.path = tr.dataset.path + SEP + (row.dataset.key || 'detail');
        after.after(row);
        after = row;
      });
    }
    function open(tr) {
      var url = tr.dataset.drillUrl;
      var line = tr.dataset.kind === 'line';
      tr.setAttribute('aria-expanded', 'true');
      function show(html) {
        if (line) {
          html = '<tr class="e2c-drill-detail" data-key="detail"><td colspan="5"><div class="e2c-drill-panel">' +
                 html + '</div></td></tr>';
        }
        insert(tr, html);
      }
      if (cache[url]) { show(cache[url]); return; }
      tr.classList.add('is-loading');
      fetch(url, { credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
        .then(function (html) { cache[url] = html; show(html); })
        .catch(function () { tr.setAttribute('aria-expanded', 'false'); })
        .then(function () { tr.classList.remove('is-loading'); });
    }
    function toggle(tr) {
      if (!tr.dataset.drillUrl || tr.classList.contains('is-loading')) return;
      if (tr.getAttribute('aria-expanded') === 'true') close(tr); else open(tr);
    }
    tbody.addEventListener('click', function (e) {
      var tr = e.target.closest && e.target.closest('tr.e2c-drill-row');
      if (tr && !e.target.closest('a, button')) toggle(tr);
    });
    tbody.addEventListener('keydown', function (e) {
      var tr = e.target.closest && e.target.closest('tr.e2c-drill-row');
      if (!tr || e.target !== tr) return;
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(tr); }
      else if (e.key === 'ArrowRight' && tr.getAttribute('aria-expanded') !== 'true') { e.preventDefault(); toggle(tr); }
      else if (e.key === 'ArrowLeft' && tr.getAttribute('aria-expanded') === 'true') { e.preventDefault(); close(tr); }
    });
  });

  // ── Searchable checkbox lists (Settings → owner teams) ────────────────
  $$('[data-e2c-checklist]').forEach(function (box) {
    var filter = $('.e2c-checklist-filter', box);
    var labels = $$('label', box);
    function mark() {
      labels.forEach(function (l) { l.classList.toggle('is-checked', !!$('input', l).checked); });
    }
    // Checked groups first, so a team's members are visible without scrolling.
    var items = $('.e2c-checklist-items', box);
    labels.filter(function (l) { return $('input', l).checked; }).reverse()
          .forEach(function (l) { items.insertBefore(l, items.firstChild); });
    labels.forEach(function (l) { $('input', l).addEventListener('change', mark); });
    mark();
    if (filter) filter.addEventListener('input', function () {
      var q = filter.value.trim().toLowerCase();
      labels.forEach(function (l) { l.hidden = q && l.textContent.toLowerCase().indexOf(q) === -1; });
    });
  });

  // ── Charts ────────────────────────────────────────────────────────────
  var TONES = { planning: '#7c3aed', manufacturing: '#7c3aed', allocated: '#0284c7', pfi: '#2563eb', awb: '#d97706',
                transit: '#0d9488', delivered: '#16a34a', other: '#94a3b8' };
  var PALETTE = ['#2563eb', '#0d9488', '#7c3aed', '#d97706', '#0284c7', '#16a34a', '#db2777', '#64748b'];

  function baseCharts() {
    if (!window.Highcharts) return false;
    Highcharts.setOptions({
      credits: { enabled: false },
      lang: { thousandsSep: ',' },
      colors: PALETTE,
      chart: { style: { fontFamily: 'inherit' }, backgroundColor: 'transparent', spacing: [4, 4, 4, 4] },
      title: { text: null },
      xAxis: { lineColor: '#e3e8ef', tickLength: 0, labels: { style: { color: '#475569', fontSize: '12px' } } },
      yAxis: { gridLineColor: '#eef2f6', labels: { style: { color: '#8a97a8' } } },
      tooltip: { borderRadius: 10, borderWidth: 0, shadow: true, backgroundColor: 'rgba(255,255,255,.98)' },
      plotOptions: { series: { animation: { duration: 400 } } }
    });
    return true;
  }

  function hbar(id, points, colorOf) {
    if (!document.getElementById(id) || !points.length) return;
    Highcharts.chart(id, {
      chart: { type: 'bar', height: Math.max(200, 30 + points.length * 34) },
      xAxis: { categories: points.map(function (p) { return p.name; }) },
      yAxis: { title: { text: null }, allowDecimals: false, visible: false },
      legend: { enabled: false },
      plotOptions: { bar: { borderRadius: 5, pointPadding: .12, groupPadding: .06, borderWidth: 0,
                            dataLabels: { enabled: true, style: { fontWeight: '350', textOutline: 'none', color: '#0f172a' } } } },
      series: [{ name: 'Count', data: points.map(function (p, i) { return { y: p.y, color: colorOf(p, i) }; }) }]
    });
  }

  function e2eDashboard(data) {
    if (!data || !baseCharts()) return;
    hbar('e2eStatusChart', data.status || [], function (p) { return TONES[p.stage] || '#2563eb'; });
    hbar('e2eShipmentChart', data.shipments || [], function () { return '#0d9488'; });
    var owner = data.owner || [];
    if (document.getElementById('e2eOwnerChart') && owner.length) {
      Highcharts.chart('e2eOwnerChart', {
        chart: { type: 'pie', height: 320 },
        plotOptions: { pie: { innerSize: '62%', borderWidth: 2, borderColor: '#fff',
                              dataLabels: { enabled: true, format: '{point.name}<br><b>{point.y}</b>', distance: 18,
                                            style: { fontWeight: '500', textOutline: 'none', color: '#475569' } } } },
        tooltip: { pointFormat: '<b>{point.y}</b> open lines ({point.percentage:.0f}%)' },
        series: [{ name: 'Open lines', data: owner.map(function (o) { return { name: o.owner, y: o.n }; }) }]
      });
    }
  }

  // The Dashboard tab: pending value (lakh) by summary row, and by owner.
  function summaryDashboard(data) {
    if (!data || !baseCharts()) return;
    hbar('e2eSumChart', data.rows || [], function (p, i) { return TONES[p.stage] || PALETTE[i % PALETTE.length]; });
    var unit = data.unit || 'lakh', qty = unit === 'qty';
    var num = qty ? '{point.y:,.0f}' : '{point.y:,.2f}';
    var owner = data.owner || [];
    if (document.getElementById('e2eSumOwner') && owner.length) {
      Highcharts.chart('e2eSumOwner', {
        chart: { type: 'pie', height: 320 },
        plotOptions: { pie: { innerSize: '62%', borderWidth: 2, borderColor: '#fff',
                              dataLabels: { enabled: true, format: '{point.name}<br><b>' + num + '</b>', distance: 18,
                                            style: { fontWeight: '500', textOutline: 'none', color: '#475569' } } } },
        tooltip: { pointFormat: '<b>' + num + '</b> ' + unit + ' ({point.percentage:.0f}%)' },
        series: [{ name: qty ? 'Pending qty' : 'Pending value',
                   data: owner.map(function (o) { return { name: o.owner, y: o.n }; }) }]
      });
    }
  }

  // ── Export Shipment: follow the background read of the register ───────
  // While it runs the page shows its progress; when it ends the page reloads
  // (with the same filters) to show the rows it read, or why it could not.
  var live = $('[data-e2c-live]');
  if (live && live.getAttribute('data-running') === '1') {
    var bar = $('[data-e2c-live-bar]', live);
    var poll = function () {
      fetch(live.getAttribute('data-status-url'), { credentials: 'same-origin' })
        .then(function (r) { return r.json(); })
        .then(function (s) {
          if (!s.running) { window.location.reload(); return; }
          var pct = s.pages ? Math.round(100 * s.done / s.pages) : 2;
          if (bar) { bar.firstElementChild.style.width = pct + '%'; bar.setAttribute('aria-valuenow', pct); }
          $$('[data-e2c-live-text]', live).forEach(function (el) {
            el.textContent = s.pages ? 'Page ' + s.done + ' of ' + s.pages : 'Connecting…';
          });
          setTimeout(poll, 1500);
        })
        .catch(function () { setTimeout(poll, 5000); });
    };
    setTimeout(poll, 1500);
  }

  window.E2E = { e2eDashboard: e2eDashboard, summaryDashboard: summaryDashboard };
})();
