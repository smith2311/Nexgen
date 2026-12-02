/* ═══════════════════════════════════════════════════════════════════════
   part_iii.js — EPCG Part III (Form 3): the export obligation

   One EPCG application per screen, like Part II: a sheet of machines per
   request, then the application's export shipments, the obligation they
   discharge and the licence status. Part I and Part II figures are shown
   read-only; GST types the actual duty saved as per BoE and the installation
   date per machine, and the shipments.

   The figures worked out while typing mirror services/part_iii.py so the user
   sees them move; the server works them out again on save, and those are the
   ones stored.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  var form = document.getElementById('p3Form');
  if (!form) { return; }

  function $(id) { return document.getElementById(id); }
  function all(sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }
  function readJson(id) {
    var el = $(id);
    try { return el ? JSON.parse(el.textContent) : null; } catch (e) { return null; }
  }
  function esc(v) {
    if (v === null || v === undefined) { return ''; }
    return String(v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function num(v) {
    if (v === null || v === undefined || v === '') { return null; }
    var n = Number(String(v).replace(/,/g, ''));
    return isNaN(n) ? null : n;
  }
  function fmt(v, inr) {
    var n = num(v);
    if (n === null) { return '—'; }
    return n.toLocaleString(inr ? 'en-IN' : 'en-US',
      { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function fmtQty(v) {
    var n = num(v);
    return n === null ? '—' : n.toLocaleString('en-IN', { maximumFractionDigits: 3 });
  }
  function day(iso) {
    if (!iso) { return '—'; }
    var p = iso.split('-');
    return p.length === 3 ? p[2] + '-' + p[1] + '-' + p[0] : iso;
  }
  function round2(n) { return n === null ? null : Math.round(n * 100) / 100; }

  var csrf = form.querySelector('[name="csrfmiddlewaretoken"]').value;
  var sheetsWrap = $('p3Sheets');
  var exportsWrap = $('p3Exports');
  var sheetTpl = $('p3SheetTpl');
  var lineTpl = $('p3LineTpl');
  var exportTpl = $('p3ExportTpl');
  var statusBlock = $('p3StatusBlock');
  var state = { meta: null, dirty: false };

  var LINE_FIELDS = ['actual_duty_saved_inr', 'installation_date'];
  var EXPORT_FIELDS = ['goods_description', 'hsn_code', 'invoice_no', 'invoice_date',
                       'invoice_value', 'sb_no', 'sb_date', 'port_code', 'brc_no',
                       'brc_date', 'export_proceeds', 'currency', 'fob_value_fc',
                       'exchange_rate_fc', 'exchange_rate_usd'];

  var PENDING = 'EO Pending';
  var PARTIAL = 'EO Partially Fulfilled';
  var FULFILLED = 'EO Fulfilled';
  var STATUS_CSS = {};
  STATUS_CSS[PENDING] = 'badge-amber';
  STATUS_CSS[PARTIAL] = 'badge-blue';
  STATUS_CSS[FULFILLED] = 'badge-green';

  function paintBadge(el, text, css) {
    el.textContent = text;
    el.className = el.className.replace(/\bbadge-\w+/g, '').trim() + ' ' + css;
  }

  function setDirty(on) {
    state.dirty = on;
    $('p3Dirty').hidden = !on;
  }

  // ── arithmetic (mirrors services/part_iii.py) ────────────────────────
  function lineFigures(tr) {
    var inr = num(tr.querySelector('[data-f="actual_duty_saved_inr"]').value);
    if (inr === null) { return { fc: null, eoInr: null, eoFc: null }; }
    var mult = num(tr.dataset.multiplier) || 6;
    var rate = num(tr.dataset.rate);
    var fc = rate ? round2(inr / rate) : null;
    return { fc: fc, eoInr: round2(inr * mult), eoFc: fc === null ? null : round2(fc * mult) };
  }

  function exportFigures(e) {
    var fob = num(e.fob_value_fc);
    var cur = (e.currency || '').toUpperCase();
    var rateFc = num(e.exchange_rate_fc);
    var rateUsd = num(e.exchange_rate_usd);
    var inv = num(e.invoice_value);
    var got = num(e.export_proceeds);
    var fobInr = null;
    var fobUsd = null;
    if (fob !== null) {
      if (cur === 'INR') { fobInr = round2(fob); }
      else if (rateFc) { fobInr = round2(fob * rateFc); }
      if (cur === 'USD') { fobUsd = round2(fob); }
      else if (fobInr !== null && rateUsd) { fobUsd = round2(fobInr / rateUsd); }
    }
    return {
      difference_in_receipt: inv !== null && got !== null ? round2(inv - got) : null,
      fob_value_inr: fobInr,
      fob_value_usd: fobUsd
    };
  }

  function sum(values) {
    var present = values.filter(function (v) { return v !== null; });
    return present.length ? present.reduce(function (a, b) { return a + b; }, 0) : null;
  }

  // ── reading the screen ───────────────────────────────────────────────
  function sheets() { return all('.p3-sheet', sheetsWrap); }
  function lines(sheet) { return all('.p3-line', sheet); }
  function exportCards() { return all('.p3-export', exportsWrap); }

  function readLine(tr) {
    var row = { item_id: Number(tr.dataset.itemId) };
    LINE_FIELDS.forEach(function (f) {
      row[f] = tr.querySelector('[data-f="' + f + '"]').value.trim();
    });
    return row;
  }

  function readSheets() {
    return sheets().map(function (sheet) {
      return { request_id: Number(sheet.dataset.requestId), rows: lines(sheet).map(readLine) };
    });
  }

  function readExport(card) {
    var e = {};
    EXPORT_FIELDS.forEach(function (f) {
      e[f] = card.querySelector('[data-e="' + f + '"]').value.trim();
    });
    return e;
  }

  function readStatus() {
    var st = {};
    all('.p3-st', statusBlock).forEach(function (el) { st[el.name] = el.value.trim(); });
    return st;
  }

  // ── building ─────────────────────────────────────────────────────────
  function addLine(sheet, row) {
    var tr = lineTpl.content.firstElementChild.cloneNode(true);
    tr.dataset.itemId = row.item_id;
    tr.dataset.multiplier = row.pi_export_obligation_multiplier || '';
    tr.dataset.rate = row.pi_exchange_rate_export || '';
    tr.dataset.licEoInr = row.pi_export_obligation_inr || '';
    tr.dataset.licEoFc = row.pi_export_obligation_fc || '';
    tr.querySelector('.p3-no').textContent = row.row_no;
    tr.querySelector('.p3-desc').textContent = row.description || 'Machine ' + row.row_no;
    all('[data-c]', tr).forEach(function (el) {
      var v = row[el.dataset.c];
      el.textContent = el.hasAttribute('data-qty') ? fmtQty(v) : fmt(v, el.hasAttribute('data-inr'));
    });
    LINE_FIELDS.forEach(function (f) {
      tr.querySelector('[data-f="' + f + '"]').value = row[f] == null ? '' : row[f];
    });
    sheet.querySelector('.p3-rows').appendChild(tr);
  }

  function buildSheet(data, many) {
    var sheet = sheetTpl.content.firstElementChild.cloneNode(true);
    sheet.dataset.requestId = data.request_id;
    sheet.querySelector('.p3-dgft').value = data.dgft_lic_sr_no || '';
    sheet.querySelector('.p3-supplier').value = (data.purchase_orders || []).map(function (po) {
      return (po.po_no ? po.po_no + ' — ' : '') + (po.supplier_name_address || '').replace(/\n/g, ', ') +
        (po.country ? ' (' + po.country + ')' : '');
    }).join('\n');

    var bar = sheet.querySelector('.pi-sheet-bar');
    bar.hidden = !many;
    var link = sheet.querySelector('.pi-sheet-no');
    link.textContent = data.request_no;
    link.href = data.detail_url || '#';
    sheet.querySelector('.pi-sheet-sub').textContent =
      data.indent_no ? 'Indent ' + data.indent_no : '';

    sheetsWrap.appendChild(sheet);
    var rows = data.rows || [];
    rows.forEach(function (r) { addLine(sheet, r); });
    if (!rows.length) {
      sheet.querySelector('.p3-rows').innerHTML =
        '<tr><td colspan="13" class="pi-t-empty">No machines on Part I.</td></tr>';
    }
    return sheet;
  }

  function addExport(values, open) {
    var card = exportTpl.content.firstElementChild.cloneNode(true);
    EXPORT_FIELDS.forEach(function (f) {
      card.querySelector('[data-e="' + f + '"]').value = values && values[f] != null ? values[f] : '';
    });
    card.querySelector('.p3-remove').hidden = !(state.meta && state.meta.can_fill);
    all('[data-e]', card).forEach(function (el) {
      el.disabled = !(state.meta && state.meta.can_fill);
    });
    if (!open) { card.classList.add('pi-collapsed'); }
    exportsWrap.appendChild(card);
    return card;
  }

  // ── painting the worked-out figures ──────────────────────────────────
  function paint() {
    var lic = { inr: [], fc: [] };
    var eo = { inr: [], fc: [] };
    sheets().forEach(function (sheet) {
      lines(sheet).forEach(function (tr) {
        var f = lineFigures(tr);
        tr.querySelector('[data-d="actual_duty_saved_fc"]').textContent = fmt(f.fc);
        tr.querySelector('[data-d="actual_export_obligation_inr"]').textContent = fmt(f.eoInr, true);
        tr.querySelector('[data-d="actual_export_obligation_fc"]').textContent = fmt(f.eoFc);
        var licInr = num(tr.dataset.licEoInr);
        var licFc = num(tr.dataset.licEoFc);
        lic.inr.push(licInr);
        lic.fc.push(licFc);
        eo.inr.push(f.eoInr !== null ? f.eoInr : licInr);
        eo.fc.push(f.eoFc !== null ? f.eoFc : licFc);
      });
    });

    var done = { inr: [], fc: [] };
    var html = exportCards().map(function (card, i) {
      var e = readExport(card);
      var x = exportFigures(e);
      card.querySelector('.pi-m-no').textContent = i + 1;
      card.querySelector('.pi-m-name').textContent = e.sb_no ? 'SB ' + e.sb_no : 'Shipment ' + (i + 1);
      card.querySelector('.pi-m-sub').textContent = [
        e.sb_date ? day(e.sb_date) : '', x.fob_value_usd !== null ? 'USD ' + fmt(x.fob_value_usd) : ''
      ].filter(Boolean).join(' · ');
      card.querySelector('[data-x="difference_in_receipt"]').value =
        x.difference_in_receipt === null ? '' : fmt(x.difference_in_receipt);
      card.querySelector('b[data-x="fob_value_inr"]').textContent = fmt(x.fob_value_inr, true);
      card.querySelector('b[data-x="fob_value_usd"]').textContent = fmt(x.fob_value_usd);
      done.inr.push(x.fob_value_inr);
      done.fc.push(x.fob_value_usd);
      return '<tr data-jump="' + i + '"><td>' + (i + 1) + '</td><td>' + esc(e.sb_no || '—') +
        '</td><td>' + day(e.sb_date) + '</td><td>' + esc(e.invoice_no || '—') + '</td><td>' +
        esc(e.currency || '—') + '</td><td class="num">' + fmt(e.fob_value_fc) +
        '</td><td class="num">' + fmt(x.fob_value_inr, true) + '</td><td class="num">' +
        fmt(x.fob_value_usd) + '</td></tr>';
    }).join('');
    $('p3ExpSumRows').innerHTML = html ||
      '<tr><td colspan="8" class="pi-t-empty">No shipments yet &mdash; add one as goods are exported.</td></tr>';

    var t = {
      eo_licence_inr: sum(lic.inr), eo_licence_fc: sum(lic.fc),
      eo_inr: sum(eo.inr), eo_fc: sum(eo.fc),
      fulfilled_inr: sum(done.inr), fulfilled_fc: sum(done.fc)
    };
    t.pending_inr = t.eo_inr === null ? null : Math.max(t.eo_inr - (t.fulfilled_inr || 0), 0);
    t.pending_fc = t.eo_fc === null ? null : Math.max(t.eo_fc - (t.fulfilled_fc || 0), 0);
    all('[data-t]').forEach(function (el) {
      el.textContent = fmt(t[el.dataset.t], el.hasAttribute('data-inr'));
    });

    var status = !t.fulfilled_fc ? PENDING
      : (t.eo_fc !== null && t.fulfilled_fc >= t.eo_fc ? FULFILLED : PARTIAL);
    paintBadge($('p3Status'), status, STATUS_CSS[status]);
    paintBadge($('p3EoBadge'), status, STATUS_CSS[status]);
  }

  function fill(data) {
    state.meta = data.meta;
    var list = data.sheets || [];
    var many = list.length > 1;
    sheetsWrap.innerHTML = '';
    exportsWrap.innerHTML = '';
    list.forEach(function (s) { buildSheet(s, many); });
    var exports = data.exports || [];
    exports.forEach(function (e) { addExport(e, exports.length <= 1); });

    $('p3LicNo').value = (data.licence || {}).epcg_license_no || '';
    $('p3LicDate').value = (data.licence || {}).epcg_license_date || '';
    var ic = data.ic || {};
    $('p3IcFileNo').value = ic.ic_file_no || '';
    $('p3IcApproval').value = ic.ic_approval_status || '';
    var approved = ic.ic_approval_status === 'Yes';
    paintBadge($('p3IcStatus'), 'IC ' + (approved ? 'approved' : 'pending'),
               approved ? 'badge-green' : 'badge-amber');

    var st = data.status || {};
    all('.p3-st', statusBlock).forEach(function (el) { el.value = st[el.name] || ''; });

    applyMeta(data.meta);
    clearErrors();
    setDirty(false);
    paint();
    $('p3Body').hidden = false;
    $('p3Empty').hidden = true;
    $('p3Summary').hidden = false;
    $('p3SumHint').textContent = data.meta.group
      ? 'Merged EPCG application of ' + data.meta.group.members.length + ' requests: ' +
        data.meta.group.members.join(', ')
      : 'Licence ' + ((data.licence || {}).epcg_license_no || '—');
    all('textarea.pi-auto', sheetsWrap).forEach(autosize);
  }

  function applyMeta(meta) {
    var canFill = !!meta.can_fill;
    all('[data-f], [data-e], .p3-st', $('p3Body')).forEach(function (el) { el.disabled = !canFill; });
    all('.p3-remove', exportsWrap).forEach(function (b) { b.hidden = !canFill; });
    form.classList.toggle('pi-readonly', !canFill);
    $('p3Save').hidden = !canFill;
    $('p3Reset').hidden = !canFill;
    $('p3AddExport').hidden = !canFill;
    $('p3StatusShared').hidden = !meta.group;
    $('p3Export').href = meta.export_url;
    var saved = $('p3Saved');
    saved.hidden = !meta.saved_at;
    saved.textContent = meta.saved_at ? 'Last saved ' + meta.saved_at : '';
    $('p3HeaderActions').hidden = false;
    $('p3RequestNo').textContent = meta.request_no;
    $('p3RequestLink').href = meta.detail_url;
    $('p3PartIILink').href = meta.part_ii_url;
    $('p3SumRequest').innerHTML = (meta.group ? '<i class="fas fa-object-group"></i> ' : '') +
      esc(meta.request_no);
  }

  function autosize(el) {
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight + 2, 160) + 'px';
  }

  // ── errors & messages ────────────────────────────────────────────────
  function clearErrors() {
    $('p3Errors').hidden = true;
    $('p3ErrorList').innerHTML = '';
    all('.error', form).forEach(function (el) { el.classList.remove('error'); });
    all('.pi-has-error', form).forEach(function (c) { c.classList.remove('pi-has-error'); });
  }

  function fieldFor(e) {
    if (e.export) {
      var card = exportCards()[e.export - 1];
      if (!card) { return null; }
      card.classList.remove('pi-collapsed');
      card.classList.add('pi-has-error');
      return card.querySelector('[data-e="' + e.field + '"]');
    }
    if (e.sheet === null || e.sheet === undefined) {
      return statusBlock.querySelector('[name="' + e.field + '"]');
    }
    var sheet = sheets()[e.sheet];
    var tr = sheet && e.row ? lines(sheet)[e.row - 1] : null;
    return tr ? tr.querySelector('[data-f="' + e.field + '"]') : null;
  }

  function showErrors(errors) {
    clearErrors();
    $('p3ErrorTitle').textContent = errors.length === 1
      ? 'One thing to fix' : errors.length + ' things to fix';
    $('p3ErrorList').innerHTML = errors.map(function (e) {
      return '<li>' + esc(e.message) + '</li>';
    }).join('');
    errors.forEach(function (e) {
      var el = fieldFor(e);
      if (el) { el.classList.add('error'); }
    });
    $('p3Errors').hidden = false;
    $('p3Errors').scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  function flash(text, kind) {
    var el = $('p3Flash');
    el.className = 'alert-banner pi-flash ' + (kind || 'success');
    el.innerHTML = '<i class="fas fa-' + (kind === 'error' ? 'circle-exclamation' : 'circle-check') +
                   '"></i> ' + esc(text);
    el.hidden = false;
    clearTimeout(flash.t);
    flash.t = setTimeout(function () { el.hidden = true; }, 6000);
  }

  // ── picking an application ───────────────────────────────────────────
  var indentInput = $('p3Indent');
  var options = all('#p3IndentList option');

  function idForLabel(label) {
    var opt = options.filter(function (o) { return o.value === label; })[0];
    return opt ? opt.dataset.id : null;
  }
  function labelForId(id) {
    var opt = options.filter(function (o) { return o.dataset.id === String(id); })[0];
    return opt ? opt.value : '';
  }

  function load(id) {
    var url = form.dataset.dataUrl.replace(/\/0\/data\/$/, '/' + id + '/data/');
    form.classList.add('pi-loading');
    return fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.d.success) {
          flash(res.d.error || 'Could not load that indent.', 'error');
          return;
        }
        fill(res.d);
        indentInput.value = labelForId(res.d.meta.request_id);
        if (window.history && window.history.replaceState) {
          window.history.replaceState(null, '', '?request=' + res.d.meta.request_id);
        }
      })
      .catch(function () { flash('Could not load that indent.', 'error'); })
      .then(function () { form.classList.remove('pi-loading'); });
  }

  indentInput.addEventListener('change', function () {
    var id = idForLabel(indentInput.value);
    var current = state.meta ? String(state.meta.request_id) : null;
    if (!id) {
      if (indentInput.value.trim()) { flash('Pick an Indent No. from the list.', 'error'); }
      indentInput.value = current ? labelForId(current) : '';
      return;
    }
    if (id === current) { return; }
    if (state.dirty && !window.confirm('Change the Indent No.? Your unsaved changes will be lost.')) {
      indentInput.value = labelForId(current);
      return;
    }
    load(id);
  });

  $('p3Reset').addEventListener('click', function () {
    if (!state.meta) { return; }
    if (state.dirty && !window.confirm('Discard unsaved changes and reload the last saved version?')) {
      return;
    }
    load(state.meta.request_id);
  });

  // ── shipments ────────────────────────────────────────────────────────
  $('p3AddExport').addEventListener('click', function () {
    var card = addExport(null, true);
    setDirty(true);
    paint();
    card.scrollIntoView({ behavior: 'smooth', block: 'start' });
    card.querySelector('[data-e="goods_description"]').focus();
  });

  $('p3ExportsBlock').addEventListener('click', function (e) {
    var tr = e.target.closest('[data-jump]');
    if (tr) {
      var target = exportCards()[Number(tr.dataset.jump)];
      if (target) {
        target.classList.remove('pi-collapsed');
        target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
      return;
    }
    var card = e.target.closest('.p3-export');
    if (!card) { return; }
    if (e.target.closest('.p3-remove')) {
      e.stopPropagation();
      if (window.confirm('Remove this shipment? It is deleted when you save.')) {
        card.remove();
        setDirty(true);
        paint();
      }
      return;
    }
    if (e.target.closest('.pi-m-hd')) { card.classList.toggle('pi-collapsed'); }
  });

  // ── typing ───────────────────────────────────────────────────────────
  function onEdit(e) {
    if (!e.target.matches('[data-f], [data-e], .p3-st')) { return; }
    e.target.classList.remove('error');
    setDirty(true);
    paint();
  }
  form.addEventListener('input', onEdit);
  form.addEventListener('change', onEdit);

  // ── save ─────────────────────────────────────────────────────────────
  $('p3Save').addEventListener('click', function () {
    if (!state.meta) { return; }
    var btn = $('p3Save');
    btn.disabled = true;
    fetch(state.meta.save_url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf,
                 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify({ sheets: readSheets(), exports: exportCards().map(readExport),
                             status: readStatus() })
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.d.success) {
          if (res.d.errors && res.d.errors.length) { showErrors(res.d.errors); }
          else { flash(res.d.error || 'Could not save Part III.', 'error'); }
          return;
        }
        fill(res.d);
        flash(res.d.message, 'success');
        window.scrollTo({ top: 0, behavior: 'smooth' });
      })
      .catch(function () { flash('Could not save Part III. Check your connection.', 'error'); })
      .then(function () { btn.disabled = false; });
  });

  $('p3Export').addEventListener('click', function (e) {
    if (!state.meta) { e.preventDefault(); return; }
    if (state.dirty && !window.confirm(
        'You have unsaved changes. The export contains the last saved version. Continue?')) {
      e.preventDefault();
    }
  });

  window.addEventListener('beforeunload', function (e) {
    if (state.dirty && state.meta && state.meta.can_fill) {
      e.preventDefault();
      e.returnValue = '';
    }
  });

  // ── boot ─────────────────────────────────────────────────────────────
  var initial = readJson('p3Initial');
  if (initial) {
    fill(initial);
    indentInput.value = labelForId(initial.meta.request_id);
  }
})();
