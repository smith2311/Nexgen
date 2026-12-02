/* ═══════════════════════════════════════════════════════════════════════
   part_ii.js — EPCG Part II (Form 2): imports against an issued licence

   One EPCG application per screen, like Part I: a sheet per request and one
   Installation Certificate block for all of them. Everything Part I holds is
   shown read-only; per machine line GST types the asset code, the price and
   currency as per BOE, the received quantity and the invoice and BOE.

   The import status shown while typing mirrors EPCGPartII.line_status so
   the user sees it change; the server works it out again on save, and that
   is the one stored.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  var form = document.getElementById('p2Form');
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
  function fmt(v, inr) {
    if (v === null || v === undefined || v === '') { return '—'; }
    var n = Number(v);
    if (isNaN(n)) { return '—'; }
    return n.toLocaleString(inr ? 'en-IN' : 'en-US',
      { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function fmtQty(v) {
    if (v === null || v === undefined || v === '') { return '—'; }
    var n = Number(String(v).replace(/,/g, ''));
    return isNaN(n) ? '—' : n.toLocaleString('en-IN', { maximumFractionDigits: 3 });
  }
  function day(iso) {
    if (!iso) { return '—'; }
    var p = iso.split('-');
    return p.length === 3 ? p[2] + '-' + p[1] + '-' + p[0] : iso;
  }

  var csrf = form.querySelector('[name="csrfmiddlewaretoken"]').value;
  var sheetsWrap = $('p2Sheets');
  var sheetTpl = $('p2SheetTpl');
  var machineTpl = $('p2MachineTpl');
  var icBlock = $('p2Ic');
  var state = { meta: null, dirty: false };

  var INPUT_FIELDS = ['asset_code', 'price_in_fc_boe', 'currency_boe', 'received_qty',
                      'invoice_no', 'invoice_date', 'boe_no', 'boe_date'];
  var READ_FIELDS = ['description', 'application_function', 'fg_details', 'fg_hsn_code',
                     'pi_quantity', 'pi_price_in_fc_po', 'currency'];

  var PENDING = 'Import Pending';
  var PARTIAL = 'Partially Imported';
  var COMPLETED = 'Import Completed';
  var STATUS_CSS = {};
  STATUS_CSS[PENDING] = 'badge-amber';
  STATUS_CSS[PARTIAL] = 'badge-blue';
  STATUS_CSS[COMPLETED] = 'badge-green';

  function paintBadge(el, text, css) {
    el.textContent = text;
    el.className = el.className.replace(/\bbadge-\w+/g, '').trim() + ' ' + css;
  }

  function lineStatus(row) {
    if (!(row.boe_no && row.boe_date)) { return PENDING; }
    var got = Number(String(row.received_qty || '').replace(/,/g, ''));
    var ordered = Number(String(row.pi_quantity || '').replace(/,/g, ''));
    return row.received_qty !== '' && !isNaN(got) && got === ordered ? COMPLETED : PARTIAL;
  }

  function overallStatus(statuses) {
    if (statuses.length && statuses.every(function (s) { return s === COMPLETED; })) { return COMPLETED; }
    if (!statuses.length || statuses.every(function (s) { return s === PENDING; })) { return PENDING; }
    return PARTIAL;
  }

  function setDirty(on) {
    state.dirty = on;
    $('p2Dirty').hidden = !on;
  }

  // ── sheets ───────────────────────────────────────────────────────────
  function sheets() { return all('.p2-sheet', sheetsWrap); }
  function cards(sheet) { return all('.p2-machine', sheet); }

  function readRow(card) {
    var row = { item_id: Number(card.dataset.itemId), pi_quantity: card.dataset.poQty };
    INPUT_FIELDS.forEach(function (f) {
      row[f] = card.querySelector('[data-f="' + f + '"]').value.trim();
    });
    return row;
  }

  function readSheets() {
    return sheets().map(function (sheet) {
      return { request_id: Number(sheet.dataset.requestId),
               rows: cards(sheet).map(readRow) };
    });
  }

  function readIc() {
    var ic = {};
    all('.p2-ic', icBlock).forEach(function (el) { ic[el.name] = el.value.trim(); });
    return ic;
  }

  function addMachine(sheet, row, open) {
    var card = machineTpl.content.firstElementChild.cloneNode(true);
    card.dataset.itemId = row.item_id;
    card.dataset.poQty = row.pi_quantity || '';
    card.querySelector('.pi-m-no').textContent = row.row_no;
    card.querySelector('.pi-m-name').textContent = row.description || 'Machine ' + row.row_no;
    card.querySelector('.pi-m-sub').textContent = [
      row.pi_quantity ? 'PO Qty ' + fmtQty(row.pi_quantity) : '', row.currency
    ].filter(Boolean).join(' · ');
    READ_FIELDS.forEach(function (f) {
      card.querySelector('[data-r="' + f + '"]').value = row[f] == null ? '' : row[f];
    });
    INPUT_FIELDS.forEach(function (f) {
      card.querySelector('[data-f="' + f + '"]').value = row[f] == null ? '' : row[f];
    });
    all('[data-c]', card).forEach(function (el) {
      el.textContent = fmt(row[el.dataset.c], el.hasAttribute('data-inr'));
    });
    if (!open) { card.classList.add('pi-collapsed'); }
    sheet.querySelector('.p2-machines').appendChild(card);
  }

  function buildSheet(data, many) {
    var sheet = sheetTpl.content.firstElementChild.cloneNode(true);
    sheet.dataset.requestId = data.request_id;
    sheet.dataset.requestNo = data.request_no;
    sheet.querySelector('.p2-dgft').value = data.dgft_lic_sr_no || '';

    var bar = sheet.querySelector('.pi-sheet-bar');
    bar.hidden = !many;
    var link = sheet.querySelector('.pi-sheet-no');
    link.textContent = data.request_no;
    link.href = data.detail_url || '#';
    sheet.querySelector('.pi-sheet-sub').textContent =
      data.indent_no ? 'Indent ' + data.indent_no : '';

    var pos = data.purchase_orders || [];
    sheet.querySelector('.p2-pos').innerHTML = pos.length ? pos.map(function (po, i) {
      return '<tr><td>' + (i + 1) + '</td><td>' + esc(po.po_no || '—') + '</td><td>' +
        esc(po.supplier_name_address || '—') + '</td><td>' + esc(po.country || '—') + '</td></tr>';
    }).join('') : '<tr><td colspan="4" class="pi-t-empty">No purchase orders on Part I.</td></tr>';

    sheetsWrap.appendChild(sheet);
    var rows = data.rows || [];
    rows.forEach(function (r) { addMachine(sheet, r, rows.length <= 2); });
    return sheet;
  }

  // The summary table and status badges, from what is on screen now.
  function paintStatus() {
    var statuses = [];
    sheets().forEach(function (sheet) {
      var html = cards(sheet).map(function (card, i) {
        var row = readRow(card);
        var status = lineStatus(row);
        statuses.push(status);
        paintBadge(card.querySelector('.p2-status'), status, STATUS_CSS[status]);
        return '<tr data-jump="' + i + '"><td>' + esc(card.querySelector('.pi-m-no').textContent) +
          '</td><td class="p2-t-desc">' + esc(card.querySelector('.pi-m-name').textContent) +
          '</td><td>' + esc(row.asset_code || '—') + '</td>' +
          '<td class="num">' + fmtQty(row.pi_quantity) + '</td>' +
          '<td class="num">' + fmtQty(row.received_qty) + '</td>' +
          '<td>' + esc(row.boe_no || '—') + '</td><td>' + day(row.boe_date) + '</td>' +
          '<td><span class="badge ' + STATUS_CSS[status] + '">' + esc(status) + '</span></td></tr>';
      }).join('');
      sheet.querySelector('.p2-sum-rows').innerHTML = html ||
        '<tr><td colspan="8" class="pi-t-empty">No machines on Part I.</td></tr>';
    });
    var overall = overallStatus(statuses);
    paintBadge($('p2Status'), overall, STATUS_CSS[overall]);

    var approved = !!icBlock.querySelector('[name="ic_approval_date"]').value;
    var icText = approved ? 'Yes' : 'Pending';
    $('p2IcApproval').value = icText;
    paintBadge($('p2IcBadge'), 'IC Approval: ' + icText, approved ? 'badge-green' : 'badge-amber');
    paintBadge($('p2IcStatus'), 'IC ' + (approved ? 'approved' : 'pending'),
               approved ? 'badge-green' : 'badge-amber');
  }

  function fill(data) {
    var list = data.sheets || [];
    var many = list.length > 1;
    sheetsWrap.innerHTML = '';
    list.forEach(function (s) { buildSheet(s, many); });

    $('p2LicNo').value = (data.licence || {}).epcg_license_no || '';
    $('p2LicDate').value = (data.licence || {}).epcg_license_date || '';
    var ic = data.ic || {};
    all('.p2-ic', icBlock).forEach(function (el) { el.value = ic[el.name] || ''; });

    applyMeta(data.meta);
    clearErrors();
    setDirty(false);
    paintStatus();
    $('p2Body').hidden = false;
    $('p2Empty').hidden = true;
    $('p2Summary').hidden = false;
    $('p2SumHint').textContent = data.meta.group
      ? 'Merged EPCG application of ' + data.meta.group.members.length + ' requests: ' +
        data.meta.group.members.join(', ')
      : 'Licence ' + ((data.licence || {}).epcg_license_no || '—');
    all('textarea.pi-auto', sheetsWrap).forEach(autosize);
  }

  function applyMeta(meta) {
    state.meta = meta;
    var canFill = !!meta.can_fill;
    all('[data-f], .p2-ic', $('p2Body')).forEach(function (el) { el.disabled = !canFill; });
    form.classList.toggle('pi-readonly', !canFill);
    $('p2Save').hidden = !canFill;
    $('p2Reset').hidden = !canFill;
    $('p2IcShared').hidden = !meta.group;
    $('p2Export').href = meta.export_url;
    var saved = $('p2Saved');
    saved.hidden = !meta.saved_at;
    saved.textContent = meta.saved_at ? 'Last saved ' + meta.saved_at : '';
    $('p2HeaderActions').hidden = false;
    $('p2RequestNo').textContent = meta.request_no;
    $('p2RequestLink').href = meta.detail_url;
    $('p2PartILink').href = meta.part_i_url;
    $('p2PartIIILink').hidden = !meta.part_iii_url;
    $('p2PartIIILink').href = meta.part_iii_url || '#';
    $('p2SumRequest').innerHTML = (meta.group ? '<i class="fas fa-object-group"></i> ' : '') +
      esc(meta.request_no);
  }

  function autosize(el) {
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight + 2, 160) + 'px';
  }

  // ── errors & messages ────────────────────────────────────────────────
  function clearErrors() {
    $('p2Errors').hidden = true;
    $('p2ErrorList').innerHTML = '';
    all('.error', form).forEach(function (el) { el.classList.remove('error'); });
    all('.pi-has-error', sheetsWrap).forEach(function (c) { c.classList.remove('pi-has-error'); });
  }

  function fieldFor(e) {
    if (e.sheet === null || e.sheet === undefined) {
      return icBlock.querySelector('[name="' + e.field + '"]');
    }
    var sheet = sheets()[e.sheet];
    var card = sheet && e.row ? cards(sheet)[e.row - 1] : null;
    if (!card) { return null; }
    card.classList.remove('pi-collapsed');
    card.classList.add('pi-has-error');
    return card.querySelector('[data-f="' + e.field + '"]');
  }

  function showErrors(errors) {
    clearErrors();
    $('p2ErrorTitle').textContent = errors.length === 1
      ? 'One thing to fix' : errors.length + ' things to fix';
    $('p2ErrorList').innerHTML = errors.map(function (e) {
      return '<li>' + esc(e.message) + '</li>';
    }).join('');
    errors.forEach(function (e) {
      var el = fieldFor(e);
      if (el) { el.classList.add('error'); }
    });
    $('p2Errors').hidden = false;
    $('p2Errors').scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  function flash(text, kind) {
    var el = $('p2Flash');
    el.className = 'alert-banner pi-flash ' + (kind || 'success');
    el.innerHTML = '<i class="fas fa-' + (kind === 'error' ? 'circle-exclamation' : 'circle-check') +
                   '"></i> ' + esc(text);
    el.hidden = false;
    clearTimeout(flash.t);
    flash.t = setTimeout(function () { el.hidden = true; }, 6000);
  }

  // ── picking an application ───────────────────────────────────────────
  var indentInput = $('p2Indent');
  var options = all('#p2IndentList option');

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

  $('p2Reset').addEventListener('click', function () {
    if (!state.meta) { return; }
    if (state.dirty && !window.confirm('Discard unsaved changes and reload the last saved version?')) {
      return;
    }
    load(state.meta.request_id);
  });

  // ── typing ───────────────────────────────────────────────────────────
  sheetsWrap.addEventListener('click', function (e) {
    var sheet = e.target.closest('.p2-sheet');
    if (!sheet) { return; }
    var tr = e.target.closest('[data-jump]');
    if (tr) {
      var target = cards(sheet)[Number(tr.dataset.jump)];
      if (target) {
        target.classList.remove('pi-collapsed');
        target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
      return;
    }
    var card = e.target.closest('.p2-machine');
    if (card && e.target.closest('.pi-m-hd')) {
      card.classList.toggle('pi-collapsed');
      if (!card.classList.contains('pi-collapsed')) {
        all('textarea.pi-auto', card).forEach(autosize);
      }
    }
  });

  function onEdit(e) {
    if (!e.target.matches('[data-f], .p2-ic')) { return; }
    e.target.classList.remove('error');
    setDirty(true);
    paintStatus();
  }
  form.addEventListener('input', onEdit);
  form.addEventListener('change', onEdit);

  // ── save ─────────────────────────────────────────────────────────────
  $('p2Save').addEventListener('click', function () {
    if (!state.meta) { return; }
    var btn = $('p2Save');
    btn.disabled = true;
    fetch(state.meta.save_url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf,
                 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify({ sheets: readSheets(), ic: readIc() })
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.d.success) {
          if (res.d.errors && res.d.errors.length) { showErrors(res.d.errors); }
          else { flash(res.d.error || 'Could not save Part II.', 'error'); }
          return;
        }
        fill(res.d);
        flash(res.d.message, 'success');
        window.scrollTo({ top: 0, behavior: 'smooth' });
      })
      .catch(function () { flash('Could not save Part II. Check your connection.', 'error'); })
      .then(function () { btn.disabled = false; });
  });

  $('p2Export').addEventListener('click', function (e) {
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
  var initial = readJson('p2Initial');
  if (initial) {
    fill(initial);
    indentInput.value = labelForId(initial.meta.request_id);
  }
})();
