/* ═══════════════════════════════════════════════════════════════════════
   part_i.js — EPCG Part I register (Plant & Machinery Import)

   The screen shows one EPCG application: a single request, or several that
   GST merged into one. Each request is a "sheet" (its header plus one card
   per machine); the EPCG License Details block appears once and applies to
   every sheet. Picking an Indent No. loads the application: the saved draft
   if GST has one, otherwise a fresh fetch from Production Part A and
   Purchase Part B. Everything fetched stays editable, except the machine
   description and Price in FC as per PO.

   Once a licence number is entered the licence document can be attached; it
   is uploaded right after the save that stores the number. After the
   application is registered the document can be emailed from a popup.

   The calculated figures come back from the server (services/calculations
   compute_row) — the same engine the save writes with — so the arithmetic is
   NOT repeated here and the figure on screen is the figure filed.

   Nothing here grants access: the server re-checks every save, merge and
   demerge, and the buttons shown follow the `meta` permissions it sends.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  var form = document.getElementById('piForm');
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

  var csrf = form.querySelector('[name="csrfmiddlewaretoken"]').value;
  var currencies = readJson('piCurrencies') || [];
  var rowDefaults = readJson('piRowDefaults') || {};
  var mergeable = readJson('piMergeable') || [];
  var sheetsWrap = $('piSheets');
  var sheetTpl = $('piSheetTpl');
  var machineTpl = $('piMachineTpl');
  var licenceBlock = $('piLicence');

  var state = { meta: null, dirty: false, seq: 0, timer: null, licenceFile: null };
  var licFileInput = $('piLicFile');

  var INPUT_FIELDS = [
    'description_po', 'description', 'material_code', 'hsn_code', 'quantity', 'price_in_fc_po', 'price_in_fc',
    'currency', 'application_function', 'fg_details', 'fg_hsn_code',
    'freight_percent', 'insurance_percent', 'exchange_rate_import',
    'bcd_percent', 'sws_percent', 'igst_percent', 'exchange_rate_export'
  ];

  // ── purchase orders ──────────────────────────────────────────────────
  // One row per Part B PO, copied onto the register so GST can correct a
  // date or an address without reopening Part B.
  var PO_FIELDS = ['po_no', 'po_date', 'pi_no', 'pi_date', 'expected_delivery_date',
                   'supplier_name_address', 'country', 'port'];
  var PO_DATES = { po_date: 1, pi_date: 1, expected_delivery_date: 1 };

  function poList(sheet) { return sheet.querySelector('.pi-pos'); }
  function poRows(sheet) { return all('.pi-po-row', poList(sheet)); }

  function addPo(sheet, po) {
    po = po || {};
    var cells = PO_FIELDS.map(function (f) {
      var v = esc(po[f]);
      if (f === 'supplier_name_address') {
        return '<td><textarea class="form-textarea pi-po-f" rows="2" data-p="' + f +
          '" aria-label="Name & Address of Supplier">' + v + '</textarea></td>';
      }
      return '<td><input class="form-input pi-po-f" data-p="' + f + '"' +
        (PO_DATES[f] ? ' type="date"' : ' type="text"') +
        (f === 'country' ? ' list="piCountries"' : '') +
        ' aria-label="' + f.replace(/_/g, ' ') + '" value="' + v + '"></td>';
    }).join('');
    poList(sheet).insertAdjacentHTML('beforeend',
      '<tr class="pi-po-row"><td class="pi-po-no"></td>' + cells +
      '<td><button type="button" class="pi-po-del" title="Remove PO">&times;</button></td></tr>');
    renumberPos(sheet);
  }

  function renumberPos(sheet) {
    poRows(sheet).forEach(function (tr, i) {
      tr.querySelector('.pi-po-no').textContent = i + 1;
    });
  }

  function readPos(sheet) {
    return poRows(sheet).map(function (tr) {
      var po = {};
      PO_FIELDS.forEach(function (f) {
        po[f] = tr.querySelector('[data-p="' + f + '"]').value.trim();
      });
      return po;
    });
  }

  function poSummary(list) {
    var nos = (list || []).map(function (p) { return p.po_no; }).filter(Boolean);
    if (!nos.length) { return ''; }
    return 'PO ' + (nos.length > 2 ? nos.slice(0, 2).join(', ') + ' +' + (nos.length - 2) : nos.join(', '));
  }

  // ── formatting ───────────────────────────────────────────────────────
  // Rupees in Indian grouping (12,34,567.89); foreign currency in Western
  // grouping, both at 2 decimals.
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

  function setDirty(on) {
    state.dirty = on;
    $('piDirty').hidden = !on;
  }

  // ── sheets & machine cards ───────────────────────────────────────────
  function sheets() { return all('.pi-sheet', sheetsWrap); }
  function machineList(sheet) { return sheet.querySelector('.pi-machines'); }
  function cards(sheet) { return all('.pi-machine', machineList(sheet)); }
  function allCards() { return all('.pi-machine', sheetsWrap); }

  function fillCurrency(select, value) {
    var opts = currencies.slice();
    if (value && opts.indexOf(value) === -1) { opts.unshift(value); }  // keep an odd fetched code
    select.innerHTML = '<option value=""></option>' + opts.map(function (c) {
      return '<option' + (c === value ? ' selected' : '') + '>' + esc(c) + '</option>';
    }).join('');
  }

  function addMachine(sheet, row, open) {
    var card = machineTpl.content.firstElementChild.cloneNode(true);
    row = row || {};
    INPUT_FIELDS.forEach(function (f) {
      var el = card.querySelector('[data-f="' + f + '"]');
      if (!el) { return; }
      if (f === 'currency') { fillCurrency(el, row[f] || ''); }
      else { el.value = row[f] == null ? '' : row[f]; }
    });
    // A register with one or two machines is easiest fully open; a long one
    // reads better as a list of headers the user opens one at a time.
    if (!open) { card.classList.add('pi-collapsed'); }
    machineList(sheet).appendChild(card);
    refreshTitle(card);
    return card;
  }

  function refreshTitle(card) {
    var desc = card.querySelector('[data-f="description"]').value.trim();
    var qty = card.querySelector('[data-f="quantity"]').value.trim();
    var cur = card.querySelector('[data-f="currency"]').value;
    var hsn = card.querySelector('[data-f="hsn_code"]').value.trim();
    card.querySelector('.pi-m-name').textContent = desc || 'New machine';
    card.querySelector('.pi-m-sub').textContent = [
      qty ? 'Qty ' + fmtQty(qty) : '', cur, hsn ? 'HSN ' + hsn : ''
    ].filter(Boolean).join(' · ');
  }

  function resequence() {
    sheets().forEach(function (sheet) {
      cards(sheet).forEach(function (card, i) {
        card.querySelector('.pi-m-no').textContent = i + 1;
      });
    });
    $('sumMachines').textContent = allCards().length;
  }

  function newRow(sheet) {
    var row = {};
    Object.keys(rowDefaults).forEach(function (k) { row[k] = rowDefaults[k]; });
    // A new machine on the same PI almost always shares the currency and the
    // exchange rates; copy them from the last card rather than leave blank.
    var last = machineList(sheet).lastElementChild;
    if (last) {
      ['currency', 'exchange_rate_import', 'exchange_rate_export'].forEach(function (f) {
        var el = last.querySelector('[data-f="' + f + '"]');
        if (el && el.value) { row[f] = el.value; }
      });
    }
    return row;
  }

  function readRows(sheet) {
    return cards(sheet).map(function (card) {
      var row = {};
      INPUT_FIELDS.forEach(function (f) {
        var el = card.querySelector('[data-f="' + f + '"]');
        row[f] = el ? el.value.trim() : '';
      });
      return row;
    });
  }

  function readHeader(sheet) {
    var h = {};
    all('.pi-h', sheet).forEach(function (el) { h[el.name] = el.value.trim(); });
    return h;
  }

  function readLicence() {
    var l = {};
    all('.pi-l', licenceBlock).forEach(function (el) { l[el.name] = el.value.trim(); });
    return l;
  }

  function readSheets() {
    return sheets().map(function (sheet) {
      return { request_id: Number(sheet.dataset.requestId),
               header: readHeader(sheet), purchase_orders: readPos(sheet),
               rows: readRows(sheet) };
    });
  }

  // ── live figures ─────────────────────────────────────────────────────
  function paintTotals(root, attr, totals) {
    all('[' + attr + ']', root).forEach(function (el) {
      var k = el.getAttribute(attr);
      el.textContent = k === 'quantity' ? fmtQty(totals[k])
                                        : fmt(totals[k], el.hasAttribute('data-inr'));
    });
  }

  function paintSheet(sheet, rows, totals) {
    var inputs = readRows(sheet);

    cards(sheet).forEach(function (card, i) {
      var r = rows[i] || {};
      all('[data-c]', card).forEach(function (el) {
        el.textContent = fmt(r[el.dataset.c], el.hasAttribute('data-inr'));
      });
      var cur = inputs[i] ? inputs[i].currency : '';
      card.querySelector('[data-chip="value"]').textContent =
        (cur ? cur + ' ' : '') + fmt(r.price_in_fc, false);
      card.querySelector('[data-chip="duty"]').textContent =
        r.duty_saved_inr == null ? '—' : '₹ ' + fmt(r.duty_saved_inr, true);
      card.querySelector('[data-chip="eo"]').textContent =
        r.export_obligation_inr == null ? '—' : '₹ ' + fmt(r.export_obligation_inr, true);
    });

    paintTotals(sheet, 'data-t', totals);
    // The PO price is reference only — not calculated on — so its total is
    // summed here rather than returned by the engine.
    var poTotal = null;
    inputs.forEach(function (inp) {
      var n = Number(String(inp.price_in_fc_po || '').replace(/,/g, ''));
      if (inp.price_in_fc_po && !isNaN(n)) { poTotal = (poTotal || 0) + n; }
    });
    sheet.querySelector('.pi-po-total').textContent = fmt(poTotal);

    sheet.querySelector('.pi-sum-rows').innerHTML = rows.map(function (r, i) {
      var inp = inputs[i] || {};
      return '<tr data-jump="' + i + '"><td>' + (i + 1) + '</td>' +
        '<td class="pi-t-desc">' + esc(inp.description || 'New machine') + '</td>' +
        '<td class="num">' + fmtQty(inp.quantity) + '</td>' +
        '<td class="num">' + fmt(inp.price_in_fc_po) + '</td>' +
        '<td class="num">' + fmt(r.price_in_fc) + '</td>' +
        '<td>' + esc(inp.currency) + '</td>' +
        '<td class="num">' + fmt(r.cif_value) + '</td>' +
        '<td class="num">' + fmt(r.assessable_value, true) + '</td>' +
        '<td class="num">' + fmt(r.bcd_value, true) + '</td>' +
        '<td class="num">' + fmt(r.sws_value, true) + '</td>' +
        '<td class="num">' + fmt(r.igst_value, true) + '</td>' +
        '<td class="num pi-t-strong">' + fmt(r.duty_saved_inr, true) + '</td>' +
        '<td class="num">' + fmt(r.duty_saved_fc) + '</td>' +
        '<td class="num pi-t-strong">' + fmt(r.export_obligation_inr, true) + '</td>' +
        '<td class="num">' + fmt(r.export_obligation_fc) + '</td></tr>';
    }).join('') || '<tr><td colspan="15" class="pi-t-empty">No machines yet.</td></tr>';

    // An unknown figure is not zero, and on a sheet a licence is filed from
    // the two must not look alike.
    var missing = rows.some(function (r) { return r.duty_saved_inr === null; });
    var missingFx = rows.some(function (r) {
      return r.duty_saved_inr !== null && r.duty_saved_fc === null;
    });
    var note = sheet.querySelector('.pi-calc-note');
    note.textContent = missing
      ? 'A machine without an import exchange rate shows “—”: its duty is unknown, not zero.'
      : (missingFx ? 'Enter the export exchange rate to see duty saved and obligation in FC.' : '');
    note.hidden = !note.textContent;
  }

  function preview() {
    var seq = ++state.seq;
    var list = sheets();
    fetch(form.dataset.previewUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf,
                 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify({ sets: list.map(readRows) })
    })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        // A slow reply to an older keystroke must not overwrite a newer one.
        if (!(d && d.success && seq === state.seq)) { return; }
        list.forEach(function (sheet, i) {
          var set = d.sets[i] || { rows: [], totals: {} };
          paintSheet(sheet, set.rows, set.totals);
        });
        paintTotals($('piGrand'), 'data-g', d.totals);
      })
      .catch(function () { /* keep the last good figures */ });
  }

  // ── HSN Master rates ─────────────────────────────────────────────────
  // Typing an HSN fills BCD, SWS and IGST from the HSN Master, for the
  // sheet's PO country (services/hsn.py does the matching). The rates stay
  // editable; an HSN the master does not know leaves them as they are.
  var HSN_RATES = ['bcd_percent', 'sws_percent', 'igst_percent'];

  // Rows are not tied to a PO, so only a sheet whose POs all name one
  // country gets that country's rates; otherwise the all-country rate.
  function sheetCountry(sheet) {
    var seen = {};
    readPos(sheet).forEach(function (p) {
      if (p.country) { seen[p.country.toLowerCase()] = p.country; }
    });
    var keys = Object.keys(seen);
    return keys.length === 1 ? seen[keys[0]] : '';
  }

  function hsnOf(card) { return card.querySelector('[data-f="hsn_code"]').value.trim(); }

  function lookupRates(sheet, list) {
    list = list.filter(function (card) { return hsnOf(card); });
    if (!list.length || !form.dataset.hsnUrl) { return; }
    var country = sheetCountry(sheet);
    var query = 'country=' + encodeURIComponent(country) + list.map(function (card) {
      return '&hsn=' + encodeURIComponent(hsnOf(card));
    }).join('');
    list.forEach(function (card) { card.dataset.hsnLooked = hsnOf(card) + '|' + country; });
    fetch(form.dataset.hsnUrl + '?' + query, { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d.success) { return; }
        var changed = false;
        list.forEach(function (card) {
          if (!card.isConnected) { return; }
          var key = card.dataset.hsnLooked.split('|')[0];
          if (hsnOf(card) !== key) { return; }      // typed on since; a newer lookup follows
          var rates = d.rates[key];
          var note = card.querySelector('.pi-hsn-note');
          if (!rates) {
            if (note) { note.textContent = 'Not in HSN Master — rates unchanged'; }
            return;
          }
          HSN_RATES.forEach(function (f) {
            var el = card.querySelector('[data-f="' + f + '"]');
            if (el && el.value !== rates[f]) { el.value = rates[f]; changed = true; }
            if (el) { el.classList.remove('error'); }
          });
          if (note) {
            note.textContent = 'Rates from HSN Master: ' + rates.matched_hsn + ' · ' +
              (rates.matched_country || 'All countries');
          }
        });
        if (changed) { setDirty(true); schedule(); }
      })
      .catch(function () { /* the rates simply stay as typed */ });
  }

  function lookupIfNew(card) {
    var sheet = card.closest('.pi-sheet');
    if (hsnOf(card) + '|' + sheetCountry(sheet) === card.dataset.hsnLooked) { return; }
    lookupRates(sheet, [card]);
  }

  // A different PO country changes which master rate applies, so every
  // machine on the sheet is looked up again.
  function countryChanged(sheet) {
    var country = sheetCountry(sheet);
    if (country === (sheet.dataset.hsnCountry || '')) { return; }
    sheet.dataset.hsnCountry = country;
    lookupRates(sheet, cards(sheet));
  }

  function schedule() {
    clearTimeout(state.timer);
    state.timer = setTimeout(preview, 250);
  }

  // ── licence ──────────────────────────────────────────────────────────
  // The status is derived, never typed: a licence number means issued, a
  // DGFT file number means the application is submitted, neither means it
  // is still being prepared. Same rule as EPCGPartI.status_for.
  function licenceStatus(l) {
    if (l.epcg_license_no) { return { text: 'License Issued', css: 'badge-green', icon: 'circle-check' }; }
    if (l.application_file_no) { return { text: 'Application Submitted', css: 'badge-blue', icon: 'paper-plane' }; }
    return { text: 'Application In Progress', css: 'badge-amber', icon: 'hourglass-half' };
  }

  function syncLicence() {
    // A date is meaningless without its number, so it opens only once the
    // number is typed and is cleared when the number is.
    [['application_file_no', 'application_file_date'],
     ['epcg_license_no', 'epcg_license_date']].forEach(function (pair) {
      var no = licenceBlock.querySelector('[name="' + pair[0] + '"]');
      var date = licenceBlock.querySelector('[name="' + pair[1] + '"]');
      var has = !!no.value.trim();
      date.disabled = !(has && !no.disabled);
      if (!has) { date.value = ''; }
    });
    // The licence document belongs to the number, like the date.
    var licNo = licenceBlock.querySelector('[name="epcg_license_no"]');
    var hasNo = !!licNo.value.trim();
    licFileInput.disabled = !(hasNo && !licNo.disabled);
    if (!hasNo) { licFileInput.value = ''; }
    paintLicenceFile();
    var s = licenceStatus(readLicence());
    var pill = $('piLicStatus');
    pill.innerHTML = '<i class="fas fa-' + s.icon + '"></i> ' + s.text;
    pill.className = 'badge pi-hdr-badge ' + s.css;
  }

  function paintLicenceFile() {
    var f = state.licenceFile;
    var hasNo = !!licenceBlock.querySelector('[name="epcg_license_no"]').value.trim();
    var cur = $('piLicFileCur');
    cur.hidden = !(f && hasNo);
    if (f) {
      cur.href = f.url;
      cur.querySelector('span').textContent = f.name;
    }
    $('piLicFileHint').textContent = !hasNo
      ? 'Enabled once the licence number is entered'
      : (f ? 'Choose a file to replace the current document · uploaded when you save'
           : 'PDF, Excel, Word or image · uploaded when you save');
  }

  // ── loading an application ───────────────────────────────────────────
  function buildSheet(data, many) {
    var sheet = sheetTpl.content.firstElementChild.cloneNode(true);
    var h = data.header || {};
    sheet.dataset.requestId = data.request_id;
    sheet.dataset.requestNo = data.request_no;
    all('.pi-h', sheet).forEach(function (el) {
      el.value = h[el.name] == null ? '' : h[el.name];
    });

    // On a merged application each sheet is labelled with its own request,
    // since the indents and POs differ.
    var bar = sheet.querySelector('.pi-sheet-bar');
    bar.hidden = !many;
    var link = sheet.querySelector('.pi-sheet-no');
    link.textContent = data.request_no;
    link.href = data.detail_url || '#';
    var pos = data.purchase_orders || [];
    sheet.querySelector('.pi-sheet-sub').textContent = [
      h.indent_no ? 'Indent ' + h.indent_no : '',
      poSummary(pos),
      ((pos[0] || {}).supplier_name_address || '').split('\n')[0]
    ].filter(Boolean).join(' · ');
    if (many) {
      sheet.querySelector('.pi-totals-note').textContent = 'This request’s machines only';
    }

    sheetsWrap.appendChild(sheet);
    if (pos.length) { pos.forEach(function (po) { addPo(sheet, po); }); } else { addPo(sheet); }
    var rows = data.rows || [];
    rows.forEach(function (r) { addMachine(sheet, r, rows.length <= 2); });
    sheet.dataset.hsnCountry = sheetCountry(sheet);
    return sheet;
  }

  function fill(data) {
    var list = data.sheets || [];
    var many = list.length > 1;
    sheetsWrap.innerHTML = '';
    list.forEach(function (s) { buildSheet(s, many); });

    var l = data.licence || {};
    all('.pi-l', licenceBlock).forEach(function (el) {
      el.value = l[el.name] == null ? '' : l[el.name];
    });
    state.licenceFile = data.licence_file || null;
    licFileInput.value = '';

    resequence();
    applyMeta(data.meta);
    syncLicence();
    clearErrors();
    setDirty(false);
    $('piBody').hidden = false;
    $('piEmpty').hidden = true;
    $('piSummary').hidden = false;

    var hint = $('sumHint');
    if (data.meta.group) {
      hint.textContent = 'Merged EPCG application of ' + data.meta.group.members.length +
        ' requests: ' + data.meta.group.members.join(', ');
    } else {
      var pos = (list[0] && list[0].purchase_orders) || [];
      hint.textContent = ((pos[0] || {}).supplier_name_address || 'Supplier not given').split('\n')[0] +
        (pos.length > 1 ? ' and ' + (pos.length - 1) + ' more' : '') +
        ' · ' + (poSummary(pos) || 'PO —');
    }
    autosizeAll();
    preview();
  }

  function applyMeta(meta) {
    state.meta = meta;
    var canFill = !!meta.can_fill;
    var canLic = !!meta.can_update_licence;
    var merged = !!meta.group;

    // Read-only unless Part I is still open; after submit only the licence
    // block stays editable.
    all('input, select, textarea', $('piBody')).forEach(function (el) {
      el.disabled = !(canFill || (canLic && el.classList.contains('pi-lic')));
    });
    all('.pi-m-del, .pi-po-del', sheetsWrap).forEach(function (b) { b.hidden = !canFill; });
    all('.pi-add, .pi-rates, .pi-po-add', sheetsWrap).forEach(function (b) { b.hidden = !canFill; });
    form.classList.toggle('pi-readonly', !canFill);
    $('piRefetch').hidden = !canFill;
    $('piDemerge').hidden = !meta.can_demerge;
    $('piDraft').hidden = !canFill;
    $('piSubmit').hidden = !canFill;
    $('piReset').hidden = !(canFill || canLic);
    $('piUpdateLic').hidden = !canLic;
    $('piMailOpen').hidden = !meta.can_mail;
    $('piPartII').hidden = !meta.part_ii_url;
    $('piPartII').href = meta.part_ii_url || '#';
    $('piGrand').hidden = !merged;
    $('piLicShared').hidden = !merged;

    var exp = $('piExport');
    exp.href = meta.export_url;
    exp.classList.toggle('pi-disabled', !meta.has_saved);
    exp.title = meta.has_saved ? 'Exports the last saved version'
                               : 'Save the register first to export it';

    var sub = $('piSubmitted');
    sub.hidden = !meta.submitted_at;
    sub.innerHTML = meta.submitted_at
      ? '<i class="fas fa-lock"></i> Submitted ' + esc(meta.submitted_at) +
        (canLic ? ' — only licence details can change' : '')
      : '';

    $('piHeaderActions').hidden = false;
    $('piRequestNo').textContent = meta.request_no;
    $('piRequestLink').href = meta.detail_url;
    $('sumRequest').innerHTML = (merged ? '<i class="fas fa-object-group"></i> ' : '') +
      esc(meta.request_no);
    $('piStagePill').textContent = meta.stage_label;
    $('piStagePill').className = 'badge ' + (meta.stage === 'completed' ? 'badge-green' : 'badge-teal');
  }

  // ── errors & messages ────────────────────────────────────────────────
  function clearErrors() {
    $('piErrors').hidden = true;
    $('piErrorList').innerHTML = '';
    all('.error', form).forEach(function (el) { el.classList.remove('error'); });
    all('.pi-machine.pi-has-error', sheetsWrap).forEach(function (c) { c.classList.remove('pi-has-error'); });
  }

  function fieldFor(e) {
    if (e.sheet === null || e.sheet === undefined) {
      return licenceBlock.querySelector('[name="' + e.field + '"]');
    }
    var sheet = sheets()[e.sheet];
    if (!sheet) { return null; }
    if (e.po_row) {
      var tr = poRows(sheet)[e.po_row - 1];
      return tr ? tr.querySelector('[data-p="' + e.field + '"]') : null;
    }
    if (e.row) {
      var card = cards(sheet)[e.row - 1];
      if (!card) { return null; }
      card.classList.remove('pi-collapsed');
      card.classList.add('pi-has-error');
      return card.querySelector('[data-f="' + e.field + '"]');
    }
    return sheet.querySelector('[name="' + e.field + '"]');
  }

  function showErrors(errors) {
    clearErrors();
    if (!errors.length) { return; }
    $('piErrorTitle').textContent = errors.length === 1
      ? 'One thing to fix' : errors.length + ' things to fix';
    $('piErrorList').innerHTML = errors.map(function (e) {
      return '<li>' + esc(e.message) + '</li>';
    }).join('');
    errors.forEach(function (e) {
      var el = fieldFor(e);
      if (el) { el.classList.add('error'); }
    });
    $('piErrors').hidden = false;
    $('piErrors').scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  function flash(text, kind) {
    var el = $('piFlash');
    el.className = 'alert-banner pi-flash ' + (kind || 'success');
    el.innerHTML = '<i class="fas fa-' + (kind === 'error' ? 'circle-exclamation' : 'circle-check') +
                   '"></i> ' + esc(text);
    el.hidden = false;
    clearTimeout(flash.t);
    flash.t = setTimeout(function () { el.hidden = true; }, 6000);
  }

  // Mirror of services/part_i.validate and workflow._validate, so the common
  // mistakes are caught before a round trip. The server check is the one
  // that counts.
  var LABEL = {
    description: 'Description as per EPCG Application', hsn_code: 'HSN',
    quantity: 'Qty.', price_in_fc: 'Price in FC (Dollar)', currency: 'Currency',
    fg_details: 'Details of Finished Goods', fg_hsn_code: 'HSN Code of FG',
    freight_percent: 'Freight', insurance_percent: 'Insurance',
    exchange_rate_import: 'Exchange Rate (Import)', bcd_percent: 'BCD %',
    sws_percent: 'SWS %', igst_percent: 'IGST %',
    exchange_rate_export: 'Exchange Rate (Export)'
  };
  var POSITIVE = ['quantity', 'price_in_fc', 'exchange_rate_import', 'exchange_rate_export'];
  var RATES = ['freight_percent', 'insurance_percent', 'bcd_percent', 'sws_percent', 'igst_percent'];
  var REQUIRED = ['description', 'quantity', 'price_in_fc', 'currency', 'fg_details',
                  'fg_hsn_code', 'exchange_rate_import', 'exchange_rate_export'];

  function validate(list, licence, final) {
    var errors = [];
    var many = list.length > 1;
    if (final && !licence.application_file_no) {
      errors.push({ sheet: null, row: null, field: 'application_file_no',
                    message: 'EPCG Application File No. is required.' });
    }
    list.forEach(function (s, si) {
      var prefix = many ? sheets()[si].dataset.requestNo + ' · ' : '';
      function err(field, message, row) {
        errors.push({ sheet: si, field: field, message: prefix + message, row: row || null });
      }
      if (final) {
        if (!s.header.dgft_lic_sr_no) { err('dgft_lic_sr_no', 'DGFT Lic. Sr. No. is required.'); }
        if (!s.header.indent_no) { err('indent_no', 'Indent No. is required.'); }
        if (!s.rows.length) { err('rows', 'Add at least one machine.'); }
      }
      s.rows.forEach(function (r, i) {
        var n = i + 1;
        var who = 'Machine ' + n + ': ';
        POSITIVE.concat(RATES).forEach(function (f) {
          if (!r[f]) { return; }
          var v = Number(r[f].replace(/,/g, ''));
          if (isNaN(v)) { err(f, who + LABEL[f] + ' must be a number.', n); }
          else if (POSITIVE.indexOf(f) !== -1 && v <= 0) { err(f, who + LABEL[f] + ' must be greater than zero.', n); }
          else if (v < 0) { err(f, who + LABEL[f] + ' cannot be negative.', n); }
        });
        if (!final) { return; }
        REQUIRED.forEach(function (f) {
          if (!r[f]) { err(f, who + LABEL[f] + ' is required.', n); }
        });
        ['hsn_code', 'fg_hsn_code'].forEach(function (f) {
          if (r[f] && !/^\d{8}$/.test(r[f])) { err(f, who + LABEL[f] + ' must be exactly 8 digits.', n); }
        });
      });
    });
    return errors;
  }

  // ── picking an application ───────────────────────────────────────────
  var indentInput = $('piIndent');
  var options = all('#piIndentList option');

  function idForLabel(label) {
    var opt = options.filter(function (o) { return o.value === label; })[0];
    return opt ? opt.dataset.id : null;
  }
  function labelForId(id) {
    var opt = options.filter(function (o) { return o.dataset.id === String(id); })[0];
    return opt ? opt.value : '';
  }

  function load(id, fresh) {
    var url = form.dataset.dataUrl.replace(/\/0\/data\/$/, '/' + id + '/data/') +
              (fresh ? '?fresh=1' : '');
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
    // Switching indent replaces every fetched value on the sheet, and any
    // unsaved typing with it — that is worth asking about.
    if (state.meta && !window.confirm(
        'Change the Indent No.? The details on this sheet will be replaced by ' +
        'the selected indent' + (state.dirty ? ', and your unsaved changes will be lost.' : '.'))) {
      indentInput.value = labelForId(current);
      return;
    }
    load(id, false);
  });

  $('piRefetch').addEventListener('click', function () {
    if (!state.meta) { return; }
    if (!window.confirm('Re-fetch from Production Part A and Purchase Part B? ' +
                        'Every value on ' + (state.meta.group ? 'every sheet' : 'this sheet') +
                        ', including rates and FG details, will be replaced. ' +
                        'The licence details are kept. Nothing is saved until you Save Draft.')) { return; }
    var licence = readLicence();
    load(state.meta.request_id, true).then(function () {
      // A re-fetch is about Parts A and B; the licence block is GST's own.
      all('.pi-l', licenceBlock).forEach(function (el) { el.value = licence[el.name] || ''; });
      syncLicence();
      setDirty(true);
    });
  });

  $('piReset').addEventListener('click', function () {
    if (!state.meta) { return; }
    if (state.dirty && !window.confirm('Discard unsaved changes and reload the last saved version?')) {
      return;
    }
    load(state.meta.request_id, false);
  });

  // ── sheet events (delegated: sheets are rebuilt on every load) ───────
  sheetsWrap.addEventListener('click', function (e) {
    var sheet = e.target.closest('.pi-sheet');
    if (!sheet) { return; }

    if (e.target.closest('.pi-add')) {
      var added = addMachine(sheet, newRow(sheet), true);
      resequence();
      setDirty(true);
      schedule();
      added.scrollIntoView({ behavior: 'smooth', block: 'center' });
      added.querySelector('[data-f="description"]').focus();
      return;
    }

    if (e.target.closest('.pi-po-add')) {
      addPo(sheet);
      setDirty(true);
      poRows(sheet).slice(-1)[0].querySelector('.pi-po-f').focus();
      return;
    }

    var poDel = e.target.closest('.pi-po-del');
    if (poDel) {
      var poTr = poDel.closest('.pi-po-row');
      var poNo = poTr.querySelector('[data-p="po_no"]').value.trim();
      if (poNo && !window.confirm('Remove PO ' + poNo + ' from this register?')) { return; }
      poTr.remove();
      renumberPos(sheet);
      setDirty(true);
      countryChanged(sheet);
      return;
    }

    if (e.target.closest('.pi-apply-rates')) {
      applyRates(sheet);
      return;
    }

    // Clicking a line in the totals table opens that machine.
    var tr = e.target.closest('[data-jump]');
    if (tr) {
      var target = cards(sheet)[Number(tr.dataset.jump)];
      if (target) {
        target.classList.remove('pi-collapsed');
        target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
      return;
    }

    var card = e.target.closest('.pi-machine');
    if (!card) { return; }
    if (e.target.closest('.pi-m-del')) {
      var name = card.querySelector('.pi-m-name').textContent;
      if (!window.confirm('Delete machine ' + card.querySelector('.pi-m-no').textContent +
                          ' (' + name + ')?')) { return; }
      card.remove();
      resequence();
      setDirty(true);
      schedule();
      return;
    }
    // The whole header toggles, except the chips' text selection.
    if (e.target.closest('.pi-m-hd')) {
      card.classList.toggle('pi-collapsed');
      if (!card.classList.contains('pi-collapsed')) { autosizeAll(); }
    }
  });

  sheetsWrap.addEventListener('input', function (e) {
    var el = e.target;
    if (el.closest('.pi-rates')) { return; }
    el.classList.remove('error');
    if (el.classList.contains('pi-h') || el.classList.contains('pi-po-f')) {
      setDirty(true);
      return;
    }
    var card = el.closest('.pi-machine');
    if (!card) { return; }
    if (el.classList.contains('pi-hsn')) {
      var digits = el.value.replace(/\D/g, '').slice(0, 8);
      if (digits !== el.value) { el.value = digits; }
      // A full 8-digit HSN is looked up as typed; a shorter one on leaving
      // the field (the change handler below).
      if (el.dataset.f === 'hsn_code' && digits.length === 8) { lookupIfNew(card); }
    }
    if (el.classList.contains('pi-auto')) { autosize(el); }
    refreshTitle(card);
    setDirty(true);
    schedule();
  });
  sheetsWrap.addEventListener('change', function (e) {
    if (e.target.matches('.pi-po-f[data-p="country"]')) {
      countryChanged(e.target.closest('.pi-sheet'));
      return;
    }
    var card = e.target.closest('.pi-machine');
    if (!card) { return; }
    if (e.target.dataset.f === 'hsn_code') { lookupIfNew(card); }
    refreshTitle(card);
    setDirty(true);
    schedule();
  });

  licFileInput.addEventListener('change', function () {
    if (licFileInput.files.length) { setDirty(true); }
  });

  licenceBlock.addEventListener('input', function (e) {
    if (!e.target.classList.contains('pi-l')) { return; }
    e.target.classList.remove('error');
    setDirty(true);
    syncLicence();
  });

  function applyRates(sheet) {
    var applied = 0;
    all('[data-rate]', sheet.querySelector('.pi-rates')).forEach(function (src) {
      var v = src.value.trim();
      if (!v) { return; }
      all('[data-f="' + src.dataset.rate + '"]', machineList(sheet)).forEach(function (el) {
        el.value = v;
        el.classList.remove('error');
      });
      applied += 1;
    });
    if (!applied) { flash('Type at least one rate to apply.', 'error'); return; }
    var n = cards(sheet).length;
    flash(applied + ' rate' + (applied > 1 ? 's' : '') + ' applied to ' +
          n + ' machine' + (n === 1 ? '' : 's') + '.');
    setDirty(true);
    schedule();
  }

  function autosize(el) {
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight + 2, 160) + 'px';
  }
  function autosizeAll() { all('textarea.pi-auto', sheetsWrap).forEach(autosize); }

  // ── save / submit ────────────────────────────────────────────────────
  function post(url, body) {
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf,
                 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify(body)
    }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); });
  }

  // The licence document goes up after the save that stored its number, so
  // the server can check the number is really there.
  function uploadLicenceFile() {
    var body = new FormData();
    body.append('file', licFileInput.files[0]);
    return fetch(state.meta.licence_file_url, {
      method: 'POST',
      headers: { 'X-CSRFToken': csrf, 'X-Requested-With': 'XMLHttpRequest' },
      body: body
    }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); });
  }

  function send(action) {
    if (!state.meta) { return; }
    var list = readSheets();
    var licence = readLicence();

    var errors = action === 'update_licence'
      ? validate([], licence, true)
      : validate(list, licence, action === 'submit');
    if (errors.length) { showErrors(errors); return; }

    if (action === 'submit' && !window.confirm(
        'Submit Part I for ' + state.meta.request_no +
        (state.meta.group ? ' (' + list.length + ' requests)' : '') + '?\n\n' +
        'The licence will be entered in the register with status "' +
        licenceStatus(licence).text + '" and the request' +
        (state.meta.group ? 's' : '') + ' closed. Afterwards only the ' +
        'EPCG License Details can be changed.')) {
      return;
    }

    all('#piActions button').forEach(function (b) { b.disabled = true; });
    post(state.meta.save_url, { action: action, licence: licence, sheets: list })
      .then(function (res) {
        if (!res.ok || !res.d.success) {
          if (res.d.errors && res.d.errors.length) { showErrors(res.d.errors); }
          else { flash(res.d.error || 'Could not save Part I.', 'error'); }
          return;
        }
        var message = res.d.message;
        if (!licFileInput.files.length || !res.d.licence.epcg_license_no) {
          fill(res.d);
          flash(message, 'success');
          window.scrollTo({ top: 0, behavior: 'smooth' });
          return;
        }
        return uploadLicenceFile().then(function (up) {
          if (!up.ok || !up.d.success) {
            // The save went through; only the document did not. Reload what
            // was saved, then tell the user to choose the file again.
            fill(res.d);
            flash(message + ' But the licence document was not uploaded: ' +
                  ((up.d && up.d.error) || 'please try again.'), 'error');
            return;
          }
          fill(up.d);
          flash(message + ' Licence document uploaded.', 'success');
          window.scrollTo({ top: 0, behavior: 'smooth' });
        });
      })
      .catch(function () { flash('Could not save Part I. Check your connection.', 'error'); })
      .then(function () {
        all('#piActions button').forEach(function (b) { b.disabled = false; });
      });
  }

  all('#piActions [data-action]').forEach(function (btn) {
    btn.addEventListener('click', function () { send(btn.dataset.action); });
  });

  $('piExport').addEventListener('click', function (e) {
    if (!state.meta || !state.meta.has_saved) { e.preventDefault(); return; }
    if (state.dirty && !window.confirm(
        'You have unsaved changes. The export contains the last saved version. Continue?')) {
      e.preventDefault();
    }
  });

  // ── send the licence document by mail ────────────────────────────────
  var mailOverlay = $('piMailOverlay');
  var EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

  function mailList(kind) { return mailOverlay.querySelector('[data-mail-list="' + kind + '"]'); }

  function addMailRow(kind, value) {
    mailList(kind).insertAdjacentHTML('beforeend',
      '<div class="pi-mail-row"><input class="form-input" type="email" data-mail="' + kind + '"' +
      ' placeholder="name@company.com" value="' + esc(value || '') + '" aria-label="' +
      (kind === 'to' ? 'To' : 'CC') + ' address">' +
      '<button type="button" class="pi-mail-del" title="Remove">&times;</button></div>');
    return mailList(kind).lastElementChild.querySelector('input');
  }

  function mailInputs() { return all('[data-mail]', mailOverlay); }

  function mailValues(kind) {
    return all('[data-mail="' + kind + '"]', mailOverlay)
      .map(function (el) { return el.value.trim(); })
      .filter(Boolean);
  }

  function mailError(text) {
    var el = $('piMailErr');
    el.textContent = text || '';
    el.hidden = !text;
  }

  function openMail() {
    var d = state.meta.mail_defaults || {};
    mailList('to').innerHTML = '';
    mailList('cc').innerHTML = '';
    addMailRow('to');
    addMailRow('cc');
    $('piMailSubject').value = d.subject || '';
    $('piMailMessage').value = d.message || '';
    $('piMailFile').textContent = state.licenceFile ? state.licenceFile.name : '';
    $('piMailSub').textContent = 'Licence ' +
      licenceBlock.querySelector('[name="epcg_license_no"]').value.trim() +
      ' · ' + state.meta.request_no;
    mailError('');
    $('piMailSend').disabled = false;
    mailOverlay.classList.add('open');
    mailList('to').querySelector('input').focus();
  }

  function closeMail() { mailOverlay.classList.remove('open'); }

  $('piMailOpen').addEventListener('click', function () {
    if (!state.meta || !state.meta.can_mail) { return; }
    if (state.dirty && !window.confirm(
        'You have unsaved changes. The mail sends the licence document as last saved. Continue?')) {
      return;
    }
    openMail();
  });

  mailOverlay.addEventListener('click', function (e) {
    if (e.target === mailOverlay || e.target.closest('[data-mail-close]')) { closeMail(); return; }
    var add = e.target.closest('[data-mail-add]');
    if (add) { addMailRow(add.dataset.mailAdd).focus(); return; }
    var del = e.target.closest('.pi-mail-del');
    if (del) {
      var list = del.closest('.pi-mail-list');
      var row = del.closest('.pi-mail-row');
      // Keep one box in each list; clearing it is the same as removing it.
      if (list.children.length > 1) { row.remove(); } else { row.querySelector('input').value = ''; }
    }
  });
  mailOverlay.addEventListener('input', function (e) {
    e.target.classList.remove('error');
    mailError('');
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && mailOverlay.classList.contains('open')) { closeMail(); }
  });

  $('piMailSend').addEventListener('click', function () {
    var to = mailValues('to');
    var cc = mailValues('cc');
    var subject = $('piMailSubject').value.trim();
    mailInputs().forEach(function (el) { el.classList.remove('error'); });
    var bad = mailInputs().filter(function (el) {
      return el.value.trim() && !EMAIL_RE.test(el.value.trim());
    });
    if (bad.length) {
      bad.forEach(function (el) { el.classList.add('error'); });
      mailError('“' + bad[0].value.trim() + '” is not a valid email address.');
      return;
    }
    if (!to.length) {
      mailList('to').querySelector('input').classList.add('error');
      mailError('Add at least one To address.');
      return;
    }
    if (!subject) { mailError('Enter a subject.'); return; }

    if (!window.confirm('Send the licence document?\n\n' +
        'To: ' + to.join(', ') + (cc.length ? '\nCC: ' + cc.join(', ') : '') +
        '\nAttachment: ' + (state.licenceFile ? state.licenceFile.name : ''))) {
      return;
    }

    var btn = $('piMailSend');
    btn.disabled = true;
    post(state.meta.mail_url, { to: to, cc: cc, subject: subject,
                                message: $('piMailMessage').value })
      .then(function (res) {
        if (!res.ok || !res.d.success) {
          mailError(res.d.error || 'The email could not be sent.');
          return;
        }
        closeMail();
        flash(res.d.message + ' To: ' + to.join(', '), 'success');
      })
      .catch(function () { mailError('Could not send. Check your connection.'); })
      .then(function () { btn.disabled = false; });
  });

  // ── merge / demerge ──────────────────────────────────────────────────
  // Merge is offered only where it can succeed: two or more requests of one
  // company, both with this user for Part I and not already merged.
  var byCompany = {};
  mergeable.forEach(function (r) {
    var key = String(r.company_id);
    (byCompany[key] = byCompany[key] || { name: r.company, items: [] }).items.push(r);
  });
  var companies = Object.keys(byCompany).filter(function (k) { return byCompany[k].items.length > 1; });
  $('piMergeOpen').hidden = !companies.length;

  $('piMergeList').innerHTML = companies.map(function (k) {
    var c = byCompany[k];
    return '<div class="pi-merge-co"><div class="pi-merge-co-hd"><i class="fas fa-building"></i> ' +
      esc(c.name) + '</div>' + c.items.map(function (r) {
        return '<label class="pi-merge-item"><input type="checkbox" value="' + r.id +
          '" data-company="' + esc(k) + '"> <b>' + esc(r.request_no) + '</b>' +
          '<span>Indent ' + esc(r.indent_no || '—') + ' · PO ' + esc(r.po_no || '—') + '</span></label>';
      }).join('') + '</div>';
  }).join('');

  function mergeChecked() { return all('#piMergeList input:checked'); }

  $('piMergeList').addEventListener('change', function () {
    var checked = mergeChecked();
    var company = checked.length ? checked[0].dataset.company : null;
    // Only one company's requests can be merged together.
    all('#piMergeList input').forEach(function (box) {
      box.disabled = company !== null && box.dataset.company !== company;
    });
    $('piMergeCount').textContent = checked.length;
    $('piMergeGo').disabled = checked.length < 2;
  });

  $('piMergeOpen').addEventListener('click', function () {
    $('piMerge').hidden = !$('piMerge').hidden;
    if (!$('piMerge').hidden) { $('piMerge').scrollIntoView({ behavior: 'smooth', block: 'start' }); }
  });
  $('piMergeCancel').addEventListener('click', function () { $('piMerge').hidden = true; });

  $('piMergeGo').addEventListener('click', function () {
    var ids = mergeChecked().map(function (b) { return Number(b.value); });
    if (ids.length < 2) { return; }
    if (!window.confirm('Merge ' + ids.length + ' requests into one EPCG application?\n\n' +
        'A new EPCG application number is generated. The EPCG License Details are ' +
        'then entered once for all of them.' +
        (state.dirty ? '\n\nUnsaved changes on the open sheet will be lost.' : ''))) { return; }
    $('piMergeGo').disabled = true;
    post(form.dataset.mergeUrl, { request_ids: ids })
      .then(function (res) {
        if (!res.ok || !res.d.success) {
          flash(res.d.error || 'Could not merge those requests.', 'error');
          $('piMergeGo').disabled = false;
          return;
        }
        state.dirty = false;
        window.location.href = res.d.redirect;
      })
      .catch(function () {
        flash('Could not merge. Check your connection.', 'error');
        $('piMergeGo').disabled = false;
      });
  });

  $('piDemerge').addEventListener('click', function () {
    if (!state.meta || !state.meta.group) { return; }
    if (!window.confirm('Demerge ' + state.meta.request_no + '?\n\n' +
        'Each request goes back to its own EPCG application number (' +
        state.meta.group.members.join(', ') + ') and keeps the licence details ' +
        'entered so far.' +
        (state.dirty ? '\n\nUnsaved changes will be lost.' : ''))) { return; }
    post(state.meta.demerge_url, {})
      .then(function (res) {
        if (!res.ok || !res.d.success) {
          flash(res.d.error || 'Could not demerge.', 'error');
          return;
        }
        state.dirty = false;
        window.location.href = res.d.redirect;
      })
      .catch(function () { flash('Could not demerge. Check your connection.', 'error'); });
  });

  window.addEventListener('beforeunload', function (e) {
    if (state.dirty && state.meta && (state.meta.can_fill || state.meta.can_update_licence)) {
      e.preventDefault();
      e.returnValue = '';
    }
  });

  // ── boot ─────────────────────────────────────────────────────────────
  var initial = readJson('piInitial');
  if (initial) {
    fill(initial);
    indentInput.value = labelForId(initial.meta.request_id);
  }
})();
