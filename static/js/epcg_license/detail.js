/* ═══════════════════════════════════════════════════════════════════════
   detail.js — EPCG request detail

   Drives three things, each only present when the server said this user may
   use it. Nothing here grants access: the buttons exist because
   roles.permissions_for() allowed them, and every action is re-checked on the
   server.

     Stage 1b (HOD) — the Part A decision bar
     Stage 2 (Purchase) — purchase order grid + bulk upload, capital goods
                          grid, the 3 PDF uploads (AJAX, no reload),
                          Part A send-back
     Stage 3 (Import / GST) — the decision bar
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  function $(id) { return document.getElementById(id); }

  function esc(v) {
    if (v === null || v === undefined) { return ''; }
    return String(v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;',
               '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function num(v) {
    var n = parseFloat(v);
    return isNaN(n) ? 0 : n;
  }

  function toast(msg, type) {
    var el = $('lmToast');
    if (!el) { window.alert(msg); return; }
    el.className = 'lm-toast ' + (type || 'success');
    el.querySelector('.toast-msg').textContent = msg;
    el.querySelector('i').className =
      type === 'error' ? 'fas fa-times-circle'
        : type === 'warning' ? 'fas fa-exclamation-triangle'
          : 'fas fa-check-circle';
    el.classList.add('show');
    clearTimeout(el._t);
    el._t = setTimeout(function () { el.classList.remove('show'); },
                       type === 'success' ? 3600 : 6000);
  }

  // The required PDFs that have no current file. Read from the documents card
  // rather than tracked separately, so it is right after every AJAX upload.
  function missingDocs() {
    return Array.prototype.filter.call(
      document.querySelectorAll('#docsCard .wf-doc[data-doc-slot]'),
      function (slot) { return slot.dataset.count === '0'; });
  }

  function readJson(id, fallback) {
    try {
      return JSON.parse(($(id) || {}).textContent || 'null') || fallback;
    } catch (e) { return fallback; }
  }

  /* ══ STAGE 2 — PURCHASE ORDER GRID ═════════════════════════════════════ */

  // One row per PO. Rows are typed or bulk-uploaded from the SAP PO export,
  // which also fills the capital goods grid; the port is then picked per row.
  // Nothing is saved until Part B is saved, so an upload can be looked over.
  var poGrid = null;
  var goodsGrid = null;
  var poBody = $('poBody');

  if (poBody) {
    var PO_REQUIRED = [
      ['po_no', 'PO No.'],
      ['supplier_name_address', 'Supplier'],
      ['country', 'Country'], ['port', 'Port']
    ];
    var PO_FIELDS = ['po_no', 'po_date', 'pi_no', 'pi_date',
                     'expected_delivery_date', 'supplier_name_address',
                     'country', 'port'];
    var poOpts = readJson('poOptions', { countries: [], ports: [] });

    function optionsHtml(items, value, placeholder) {
      return '<option value="">' + esc(placeholder) + '</option>' +
        items.map(function (o) {
          return '<option value="' + esc(o.value) + '"' +
            (o.search ? ' data-search="' + esc(o.search) + '"' : '') +
            (String(o.value) === String(value || '') ? ' selected' : '') +
            '>' + esc(o.label) + '</option>';
        }).join('');
    }
    var countryItems = poOpts.countries.map(function (c) { return { value: c, label: c }; });
    var portItems = poOpts.ports.map(function (p) {
      return { value: p.id, label: p.label, search: p.search };
    });

    function poRowHtml(row) {
      row = row || {};
      function text(f) {
        return '<td><input class="wf-cell" data-f="' + f + '" value="' + esc(row[f]) + '"></td>';
      }
      function day(f) {
        return '<td><input type="date" class="wf-cell" data-f="' + f + '" value="' + esc(row[f]) + '"></td>';
      }
      return '' +
        '<tr class="wf-erow wf-po-row" data-id="' + esc(row.id || '') + '">' +
        '<td class="wf-sr"></td>' +
        text('po_no') + day('po_date') + text('pi_no') + day('pi_date') +
        day('expected_delivery_date') +
        '<td><textarea class="wf-cell wf-cell-ta" rows="2" data-f="supplier_name_address">' +
        esc(row.supplier_name_address) + '</textarea></td>' +
        '<td><select class="wf-cell" data-f="country" data-searchable ' +
        'data-placeholder="Search country…" aria-label="Country">' +
        optionsHtml(countryItems, row.country, 'Select country…') + '</select></td>' +
        '<td><select class="wf-cell" data-f="port" data-searchable ' +
        'data-placeholder="Search port, code or state…" aria-label="Port Name & Code">' +
        optionsHtml(portItems, row.port, 'Select port…') + '</select></td>' +
        '<td class="wf-rowact">' +
        '<button type="button" class="wf-del" title="Remove PO">&times;</button></td>' +
        '</tr>';
    }

    function poRows() { return Array.prototype.slice.call(poBody.querySelectorAll('.wf-po-row')); }

    function readPo(tr) {
      var out = { id: tr.dataset.id || null };
      PO_FIELDS.forEach(function (f) {
        var el = tr.querySelector('[data-f="' + f + '"]');
        out[f] = el ? el.value.trim() : '';
      });
      return out;
    }

    function isBlank(row) {
      return PO_FIELDS.every(function (f) { return !row[f]; });
    }

    function missingOf(row) {
      return PO_REQUIRED.filter(function (p) { return !row[p[0]]; })
        .map(function (p) { return p[1]; });
    }

    // Marks each started-but-incomplete row and says how many are left, so
    // after an upload Purchase can see which POs still need country / port.
    function refreshPo() {
      var rows = poRows();
      var filled = 0, open = 0;
      rows.forEach(function (tr, i) {
        tr.querySelector('.wf-sr').textContent = i + 1;
        var del = tr.querySelector('.wf-del');
        del.disabled = rows.length === 1;
        del.title = rows.length === 1 ? 'At least one row is kept' : 'Remove PO';
        var row = readPo(tr);
        var missing = isBlank(row) ? [] : missingOf(row);
        if (!isBlank(row)) { filled += 1; }
        if (missing.length) { open += 1; }
        tr.classList.toggle('wf-po-incomplete', missing.length > 0);
        tr.title = missing.length ? 'Still needed: ' + missing.join(', ') : '';
      });
      var status = $('poStatus');
      if (!filled) {
        status.innerHTML = '<span class="wf-pill slate">No purchase orders yet</span>';
      } else if (open) {
        status.innerHTML = '<span class="wf-pill amber">' + open + ' of ' + filled +
          ' PO' + (filled === 1 ? '' : 's') + ' incomplete</span>' +
          '<small>Pick a country and port for each highlighted row.</small>';
      } else {
        status.innerHTML = '<span class="wf-pill green">' + filled + ' PO' +
          (filled === 1 ? '' : 's') + ' complete</span>';
      }
    }

    function addPo(row) {
      poBody.insertAdjacentHTML('beforeend', poRowHtml(row));
      var tr = poBody.lastElementChild;
      if (window.epcgSearchableSelect) {
        tr.querySelectorAll('select[data-searchable]').forEach(window.epcgSearchableSelect);
      }
      return tr;
    }

    poBody.addEventListener('input', refreshPo);
    poBody.addEventListener('change', refreshPo);
    poBody.addEventListener('click', function (e) {
      var del = e.target.closest('.wf-del');
      if (!del || del.disabled) { return; }
      var tr = del.closest('.wf-po-row');
      var row = readPo(tr);
      if (!isBlank(row) && !window.confirm(
          'Remove PO ' + (row.po_no || 'row ' + tr.querySelector('.wf-sr').textContent) +
          ' from Part B?')) { return; }
      tr.remove();
      refreshPo();
    });

    $('addPoRow').addEventListener('click', function () {
      var tr = addPo();
      refreshPo();
      tr.querySelector('.wf-cell').focus();
    });

    /* ── bulk upload ─────────────────────────────────────────────────── */
    var poFile = $('poUploadFile');
    var poUploadBtn = $('poUploadBtn');

    function showWarnings(list) {
      var box = $('poWarnings');
      if (!list.length) { box.hidden = true; box.innerHTML = ''; return; }
      box.innerHTML = '<div class="wf-po-warn-hd"><i class="fas fa-triangle-exclamation"></i> ' +
        'Uploaded with ' + list.length + ' note' + (list.length === 1 ? '' : 's') +
        '<button type="button" class="wf-del" title="Dismiss">&times;</button></div>' +
        '<ul>' + list.map(function (w) { return '<li>' + esc(w) + '</li>'; }).join('') + '</ul>';
      box.hidden = false;
    }
    $('poWarnings').addEventListener('click', function (e) {
      if (e.target.closest('.wf-del')) { showWarnings([]); }
    });

    poUploadBtn.addEventListener('click', function () {
      poFile.value = '';
      poFile.click();
    });

    /* ── upload preview ──────────────────────────────────────────────── */
    // Every SAP row with what will happen to it and why. Only Confirm adds
    // the ready POs and lines to the grids.
    var PREVIEW_STATUS = {
      ready:    ['green', 'Ready', 'fa-circle-check'],
      repeat:   ['blue',  'Repeat (merged)', 'fa-clone'],
      exists:   ['amber', 'Already in grid', 'fa-rotate'],
      rejected: ['red',   'Rejected', 'fa-ban'],
      skipped:  ['slate', 'Skipped', 'fa-forward']
    };
    var preview = $('poPreview');
    var pending = null;           // the last parse, until confirmed or cancelled
    var rowFilter = 'all';

    function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }

    function day(iso) {
      if (!iso) { return '—'; }
      var p = iso.split('-');
      return p[2] + '-' + p[1] + '-' + p[0];
    }

    function statusPill(status) {
      var s = PREVIEW_STATUS[status] || PREVIEW_STATUS.rejected;
      return '<span class="wf-pill ' + s[0] + '"><i class="fas ' + s[2] + '"></i> ' +
        esc(s[1]) + '</span>';
    }

    function renderStats(sum) {
      var stats = [
        ['', sum.total, 'Rows in file'],
        ['ready', sum.ready, 'Ready to add'],
        ['repeat', sum.repeat, 'Repeats merged'],
        ['exists', sum.exists, 'Already in grid'],
        ['rejected', sum.rejected, 'Rejected'],
        ['', sum.skipped, 'Skipped']
      ];
      $('poPreviewStats').innerHTML = stats.map(function (s) {
        return '<div class="wf-prev-stat ' + s[0] + '"><b>' + s[1] + '</b><span>' +
          esc(s[2]) + '</span></div>';
      }).join('');
    }

    function renderPos(data) {
      var lines = {};
      data.goods.forEach(function (g) { lines[g.po_no] = (lines[g.po_no] || 0) + 1; });
      $('poPreviewPos').innerHTML = data.rows.length
        ? '<table class="wf-tbl"><thead><tr><th>PO No.</th><th>PO Date</th>' +
          '<th>Expected Delivery</th><th>Supplier</th><th>Country</th>' +
          '<th class="num">Lines</th></tr></thead><tbody>' +
          data.rows.map(function (r) {
            return '<tr><td>' + esc(r.po_no) + '</td><td>' + day(r.po_date) + '</td><td>' +
              day(r.expected_delivery_date) + '</td><td>' +
              esc(r.supplier_name_address || '—') + '</td><td>' +
              (r.country ? esc(r.country) : '<span class="wf-pill amber">Pick in grid</span>') +
              '</td><td class="num">' + (lines[r.po_no] || 0) + '</td></tr>';
          }).join('') + '</tbody></table>'
        : '<div class="wf-prev-empty">No purchase order in this file can be added.</div>';
    }

    function renderFilter(sum) {
      var chips = [['all', 'All', sum.total]];
      Object.keys(PREVIEW_STATUS).forEach(function (k) {
        if (sum[k]) { chips.push([k, PREVIEW_STATUS[k][1], sum[k]]); }
      });
      $('poPreviewFilter').innerHTML = chips.map(function (c) {
        return '<button type="button" data-filter="' + c[0] + '" aria-pressed="' +
          (rowFilter === c[0]) + '">' + esc(c[1]) + ' (' + c[2] + ')</button>';
      }).join('');
    }

    function renderRows() {
      var rows = pending.preview.filter(function (r) {
        return rowFilter === 'all' || r.status === rowFilter;
      });
      $('poPreviewRows').innerHTML = '<table class="wf-tbl"><thead><tr>' +
        '<th>Row</th><th>Status</th><th>Purchasing Doc.</th><th>Item</th>' +
        '<th>Purchase Req.</th><th>Mvt</th><th>Short Text</th><th>Material</th><th>HSN Code</th>' +
        '<th class="num">Qty</th><th>UOM</th><th class="num">Price in FC</th>' +
        '<th>Curr.</th><th>Delivery</th><th>Reason</th></tr></thead><tbody>' +
        (rows.length ? rows.map(function (r) {
          var why = (r.reason ? esc(r.reason) : (r.status === 'ready' ? 'Will be added.' : '')) +
            r.notes.map(function (n) {
              return '<span class="wf-prev-note"><i class="fas fa-triangle-exclamation"></i> ' +
                esc(n) + '</span>';
            }).join('');
          return '<tr class="is-' + r.status + '"><td>' + r.row + '</td><td>' +
            statusPill(r.status) + '</td><td>' + esc(r.po_no || '—') + '</td><td>' +
            esc(r.item) + '</td><td>' + esc(r.purchase_req || '—') + '</td><td>' +
            esc(r.movement_type) + '</td><td>' + esc(r.description) + '</td><td>' +
            esc(r.material_code) + '</td><td>' + esc(r.hsn_code) + '</td><td class="num">' + esc(r.quantity) + '</td><td>' +
            esc(r.uom) + '</td><td class="num">' + esc(r.price_in_fc) + '</td><td>' +
            esc(r.currency) + '</td><td>' + day(r.delivery_date) + '</td>' +
            '<td class="wf-prev-reason">' + why + '</td></tr>';
        }).join('') : '<tr><td colspan="15" class="wf-prev-empty">No rows.</td></tr>') +
        '</tbody></table>';
    }

    function openPreview(data, filename) {
      pending = data;
      rowFilter = 'all';
      var sum = data.summary;
      $('poPreviewSub').textContent = filename + ' · Indent ' + sum.indent +
        ' — only lines whose Purchase Req. is this indent are added.';
      renderStats(sum);
      var warn = $('poPreviewWarn');
      warn.hidden = !data.warnings.length;
      warn.innerHTML = data.warnings.length
        ? '<div class="wf-po-warn-hd"><i class="fas fa-triangle-exclamation"></i> ' +
          'Needs a hand after upload</div><ul>' + data.warnings.map(function (w) {
            return '<li>' + esc(w) + '</li>';
          }).join('') + '</ul>'
        : '';
      renderPos(data);
      renderFilter(sum);
      renderRows();
      var ok = data.goods.length > 0;
      var confirmBtn = $('poPreviewConfirm');
      confirmBtn.disabled = !ok;
      confirmBtn.innerHTML = '<i class="fas fa-check"></i> ' + (ok
        ? 'Confirm Upload (' + plural(data.rows.length, 'PO') + ', ' +
          plural(data.goods.length, 'line') + ')'
        : 'Nothing to upload');
      $('poPreviewInfo').textContent = ok
        ? 'Rows not marked Ready are left out.'
        : 'No row in this file is ready to add — see the reasons below.';
      preview.hidden = false;
      document.body.classList.add('wf-modal-open');
      (ok ? confirmBtn : preview.querySelector('[data-po-cancel]')).focus();
    }

    function closePreview() {
      pending = null;
      preview.hidden = true;
      document.body.classList.remove('wf-modal-open');
      poUploadBtn.focus();
    }

    preview.addEventListener('click', function (e) {
      if (e.target === preview || e.target.closest('[data-po-cancel]')) {
        closePreview();
        return;
      }
      var chip = e.target.closest('[data-filter]');
      if (chip) {
        rowFilter = chip.dataset.filter;
        renderFilter(pending.summary);
        renderRows();
      }
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && !preview.hidden) { closePreview(); }
    });

    // The ready POs join the PO grid and their lines the capital goods grid;
    // the empty starter PO row makes way for them.
    $('poPreviewConfirm').addEventListener('click', function () {
      var data = pending;
      if (!data) { return; }
      poRows().forEach(function (tr) { if (isBlank(readPo(tr))) { tr.remove(); } });
      data.rows.forEach(function (row) { addPo(row); });
      if (!poRows().length) { addPo(); }
      refreshPo();
      var goodsAdded = goodsGrid ? goodsGrid.addUploaded(data.goods) : 0;
      closePreview();
      showWarnings(data.warnings);
      toast('Added ' + plural(data.rows.length, 'PO') + ' and ' +
            plural(goodsAdded, 'capital goods line') +
            '. Pick a port for each PO, then save Part B.', 'success');
      var first = poBody.querySelector('.wf-po-incomplete');
      if (first) { first.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
    });

    poFile.addEventListener('change', function () {
      var file = poFile.files && poFile.files[0];
      if (!file) { return; }
      var body = new FormData();
      body.append('file', file);
      body.append('csrfmiddlewaretoken',
                  $('partBForm').querySelector('[name="csrfmiddlewaretoken"]').value);
      // POs already in the grid (saved or not) are not added a second time.
      poRows().forEach(function (tr) {
        var po = readPo(tr).po_no;
        if (po) { body.append('existing_po', po); }
      });
      var html = poUploadBtn.innerHTML;
      poUploadBtn.disabled = true;
      poUploadBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Reading…';

      fetch(poFile.dataset.url, {
        method: 'POST', body: body, credentials: 'same-origin',
        headers: { 'X-Requested-With': 'XMLHttpRequest' }
      }).then(function (res) {
        return res.json().catch(function () {
          throw new Error('Could not reach the server. Please refresh and try again.');
        });
      }).then(function (data) {
        if (!data.success) { throw new Error(data.message || 'Upload failed.'); }
        openPreview(data, file.name);
      }).catch(function (err) {
        toast(err.message || 'Upload failed.', 'error');
      }).then(function () {
        poUploadBtn.disabled = false;
        poUploadBtn.innerHTML = html;
        poFile.value = '';
      });
    });

    var poSeed = readJson('poSeed', []);
    if (poSeed.length) { poSeed.forEach(function (r) { addPo(r); }); } else { addPo(); }
    refreshPo();

    poGrid = {
      collect: function () {
        return poRows().map(readPo).filter(function (r) { return !isBlank(r); });
      },
      // The first row that would fail the submit check, or null.
      firstProblem: function () {
        var rows = poRows();
        var started = rows.filter(function (tr) { return !isBlank(readPo(tr)); });
        if (!started.length) { return { tr: rows[0], message: 'Add at least one purchase order.' }; }
        for (var i = 0; i < started.length; i++) {
          var missing = missingOf(readPo(started[i]));
          if (missing.length) {
            return { tr: started[i], message: 'PO row ' +
              started[i].querySelector('.wf-sr').textContent + ' still needs: ' +
              missing.join(', ') + '.' };
          }
        }
        return null;
      }
    };
  }

  /* ══ STAGE 2 — CAPITAL GOODS GRID ══════════════════════════════════════ */

  var goodsBody = $('goodsBody');

  if (goodsBody) {
    var form = $('partBForm');

    function rowHtml(row) {
      row = row || {};
      return '' +
        '<tr class="wf-erow" data-id="' + esc(row.id || '') + '"' +
        (row.po_no ? ' data-po="' + esc(row.po_no) + '"' : '') + '>' +
        '<td class="wf-sr"></td>' +
        '<td><input class="wf-cell" data-f="description" value="' + esc(row.description) + '"></td>' +
        '<td><input class="wf-cell" data-f="material_code" maxlength="60" value="' + esc(row.material_code) + '"></td>' +
        '<td><input class="wf-cell" data-f="hsn_code" value="' + esc(row.hsn_code) + '"></td>' +
        '<td><input class="wf-cell wf-calc" data-f="quantity" inputmode="decimal" value="' + esc(row.quantity) + '"></td>' +
        '<td><input class="wf-cell" data-f="uom" value="' + esc(row.uom) + '"></td>' +
        '<td><input class="wf-cell wf-calc" data-f="price_in_fc" inputmode="decimal" value="' + esc(row.price_in_fc) + '"></td>' +
        '<td><input class="wf-cell" data-f="currency" value="' + esc(row.currency) + '"></td>' +
        // Total is derived, never typed - the server recomputes it on save for
        // the same reason, because Part I sums the FOB from this column.
        '<td class="num wf-total" data-total>0.00</td>' +
        '<td class="wf-rowact">' +
        '<button type="button" class="wf-del" title="Remove row">&times;</button></td>' +
        '</tr>';
    }

    function recalc() {
      var grand = 0;
      Array.prototype.forEach.call(
        goodsBody.querySelectorAll('.wf-erow'), function (tr) {
          var qty = num(tr.querySelector('[data-f="quantity"]').value);
          var price = num(tr.querySelector('[data-f="price_in_fc"]').value);
          var total = qty * price;
          grand += total;
          tr.querySelector('[data-total]').textContent = total.toFixed(2);
        });
      $('goodsTotal').textContent = grand.toLocaleString('en-IN', {
        minimumFractionDigits: 2, maximumFractionDigits: 2
      });
    }

    function renumber() {
      var rows = goodsBody.querySelectorAll('.wf-erow');
      Array.prototype.forEach.call(rows, function (tr, i) {
        tr.querySelector('.wf-sr').textContent = i + 1;
        var del = tr.querySelector('.wf-del');
        del.disabled = rows.length === 1;
        del.title = rows.length === 1
          ? 'At least one capital goods row is required'
          : 'Remove row';
      });
      recalc();
    }

    function addRow(row) {
      goodsBody.insertAdjacentHTML('beforeend', rowHtml(row));
      renumber();
    }

    goodsBody.addEventListener('input', function (e) {
      if (e.target.classList.contains('wf-calc')) { recalc(); }
    });

    goodsBody.addEventListener('click', function (e) {
      var del = e.target.closest('.wf-del');
      if (!del || del.disabled) { return; }
      del.closest('.wf-erow').remove();
      renumber();
    });

    $('addGoodsRow').addEventListener('click', function () {
      addRow();
      var last = goodsBody.querySelector('.wf-erow:last-child .wf-cell');
      if (last) { last.focus(); }
    });

    // An uploaded PO's lines replace the rows Purchase has not filled in,
    // such as the empty starter row. A row with a quantity or price is
    // Purchase's work and stays.
    goodsGrid = {
      addUploaded: function (lines) {
        Array.prototype.forEach.call(
          goodsBody.querySelectorAll('.wf-erow'), function (tr) {
            if (tr.dataset.po) { return; }
            var qty = tr.querySelector('[data-f="quantity"]').value.trim();
            var price = tr.querySelector('[data-f="price_in_fc"]').value.trim();
            if (!qty && !price) { tr.remove(); }
          });
        lines.forEach(function (line) {
          goodsBody.insertAdjacentHTML('beforeend', rowHtml(line));
        });
        renumber();
        return lines.length;
      }
    };

    function collect() {
      return Array.prototype.map.call(
        goodsBody.querySelectorAll('.wf-erow'), function (tr) {
          var out = { id: tr.dataset.id || null };
          Array.prototype.forEach.call(tr.querySelectorAll('[data-f]'), function (el) {
            out[el.dataset.f] = el.value;
          });
          return out;
        });
    }

    Array.prototype.forEach.call(
      form.querySelectorAll('button[data-pb]'), function (btn) {
        btn.addEventListener('click', function () {
          $('partBAction').value = btn.dataset.pb;
        });
      });

    form.addEventListener('submit', function (e) {
      // Caught here so Purchase hears about an incomplete PO or a forgotten
      // PDF before anything is posted; validate_part_b still refuses both on
      // the server.
      if ($('partBAction').value === 'submit') {
        var problem = poGrid && poGrid.firstProblem();
        if (problem) {
          e.preventDefault();
          toast(problem.message, 'warning');
          if (problem.tr) {
            problem.tr.classList.remove('wf-doc-flash');
            void problem.tr.offsetWidth;
            problem.tr.classList.add('wf-doc-flash');
            problem.tr.scrollIntoView({ behavior: 'smooth', block: 'center' });
          }
          return;
        }
        var missing = missingDocs();
        if (missing.length) {
          e.preventDefault();
          toast('Please upload the required documents before submitting: ' +
                missing.map(function (s) { return s.dataset.label; }).join(', ') +
                '.', 'warning');
          missing.forEach(function (s) {
            s.classList.remove('wf-doc-flash');
            void s.offsetWidth;  // restart the animation on a repeat click
            s.classList.add('wf-doc-flash');
          });
          $('docsCard').scrollIntoView({ behavior: 'smooth', block: 'center' });
          return;
        }
      }
      $('capitalGoodsJson').value = JSON.stringify(collect());
      if (poGrid) { $('purchaseOrdersJson').value = JSON.stringify(poGrid.collect()); }
    });

    // Keep the hidden assignee name in step with the member that was picked,
    // so the stored name and address describe the same person.
    form.querySelectorAll('select[data-assignee-name]').forEach(function (select) {
      var hidden = $(select.dataset.assigneeName);
      if (!hidden) { return; }
      select.addEventListener('change', function () {
        var opt = select.options[select.selectedIndex];
        hidden.value = opt && opt.value ? (opt.dataset.name || '') : '';
      });
    });

    var seed = [];
    try {
      seed = JSON.parse(($('goodsSeed') || {}).textContent || '[]') || [];
    } catch (e) { seed = []; }
    if (seed.length) { seed.forEach(addRow); } else { addRow(); }

    /* ── send Part A back for rectification ──────────────────────────── */
    var sendBackBtn = $('sendBackBtn');
    if (sendBackBtn) {
      sendBackBtn.addEventListener('click', function () {
        var remark = window.prompt(
          'What is missing or incorrect in Part A?\n\n' +
          'It goes back to the Production member who filled it, with this ' +
          'remark at the top of their screen. Once corrected it returns via ' +
          'the HOD.');
        if (remark === null) { return; }
        if (!remark.trim()) {
          window.alert('A remark is required when sending Part A back.');
          return;
        }
        $('sendBackRemark').value = remark.trim();
        $('sendBackForm').submit();
      });
    }
  }

  /* ══ STAGE 1b — HOD DECISION ═══════════════════════════════════════════ */

  var hodForm = $('hodDecisionForm');
  if (hodForm) {
    var hodRemark = $('hodRemark');

    Array.prototype.forEach.call(
      hodForm.querySelectorAll('button[data-hod-decision]'), function (btn) {
        btn.addEventListener('click', function (e) {
          var decision = btn.dataset.hodDecision;
          $('hodDecisionValue').value = decision;

          var needsRemark = decision !== 'approved';
          $('hodRemarkStar').hidden = !needsRemark;
          if (needsRemark && !hodRemark.value.trim()) {
            e.preventDefault();
            hodRemark.focus();
            window.alert('A remark is required to ' +
              (decision === 'rejected' ? 'reject' : 'send Part A back') + '.');
            return;
          }

          if (decision === 'rejected' &&
              !window.confirm('Reject this request outright? ' +
                              'It will be closed and Production notified.')) {
            e.preventDefault();
          }
        });
      });
  }

  /* ══ STAGE 2 — DOCUMENT UPLOAD ═════════════════════════════════════════ */

  // Uploads and deletes go through fetch() and swap only the documents card,
  // so a half-filled Part B above it is not wiped by a page reload and the
  // scroll position stays where the user is working.
  var uploadForm = $('uploadForm');
  if (uploadForm) {
    var fileInput = $('uploadFile');
    var pickerBtn = null;

    function setBusy(btn, busy, label) {
      if (!btn) { return; }
      if (busy) {
        btn.dataset.html = btn.innerHTML;
        btn.disabled = true;
        btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> ' + label;
      } else if (btn.dataset.html) {
        btn.disabled = false;
        btn.innerHTML = btn.dataset.html;
      }
    }

    function swapDocsCard(html) {
      var card = $('docsCard');
      if (!card || !html) { return; }
      var tmp = document.createElement('div');
      tmp.innerHTML = html.trim();
      card.replaceWith(tmp.firstElementChild);
    }

    function postDocs(url, body, btn, label) {
      setBusy(btn, true, label);
      return fetch(url, {
        method: 'POST',
        body: body,
        credentials: 'same-origin',
        headers: { 'X-Requested-With': 'XMLHttpRequest' }
      }).then(function (res) {
        return res.json().catch(function () {
          throw new Error('Could not reach the server. Please refresh and try again.');
        });
      }).then(function (data) {
        swapDocsCard(data.html);
        toast(data.message, data.ok ? 'success' : 'error');
      }).catch(function (err) {
        toast(err.message || 'Upload failed.', 'error');
      }).then(function () {
        setBusy(btn, false);
      });
    }

    // "Add" picks any number of files for a type; "Replace" picks exactly
    // one and supersedes the file it sits next to.
    function openPicker(btn, docType, replaceId) {
      pickerBtn = btn;
      $('uploadDocType').value = docType;
      $('uploadReplaceId').value = replaceId || '';
      fileInput.multiple = !replaceId;
      fileInput.value = '';
      fileInput.click();
    }

    // Delegated: the card's buttons are replaced after every upload.
    document.addEventListener('click', function (e) {
      var add = e.target.closest('.wf-doc-add');
      if (add) { openPicker(add, add.dataset.doc, ''); return; }
      var rep = e.target.closest('.wf-doc-replace');
      if (rep) { openPicker(rep, rep.dataset.doc, rep.dataset.replace); }
    });

    document.addEventListener('submit', function (e) {
      var del = e.target.closest('.wf-doc-del-form');
      if (!del) { return; }
      e.preventDefault();
      postDocs(del.action, new FormData(del),
               del.querySelector('button'), '');
    });

    // Checked here so an oversized or non-PDF file is refused before the
    // upload starts; the server checks again, because this one is only a
    // convenience.
    fileInput.addEventListener('change', function () {
      var files = Array.prototype.slice.call(fileInput.files || []);
      if (!files.length) { return; }
      var maxMb = parseInt(uploadForm.dataset.maxMb || '10', 10);
      for (var i = 0; i < files.length; i++) {
        var file = files[i];
        if (!/\.pdf$/i.test(file.name)) {
          toast(file.name + ' is not a PDF. Only PDF files can be attached.', 'error');
          fileInput.value = '';
          return;
        }
        if (file.size > maxMb * 1024 * 1024) {
          toast(file.name + ' is ' + (file.size / 1048576).toFixed(1) +
                ' MB. The limit is ' + maxMb + ' MB.', 'error');
          fileInput.value = '';
          return;
        }
      }
      postDocs(uploadForm.action, new FormData(uploadForm),
               pickerBtn, 'Uploading…');
      fileInput.value = '';
    });
  }

  /* ══ STAGE 3 — DECISION BAR ════════════════════════════════════════════ */

  var decisionForm = $('decisionForm');
  if (decisionForm) {
    var remark = $('decisionRemark');
    var star = $('remarkStar');
    var overrideField = $('overrideField');
    var roleSelect = $('roleSelect');

    if (roleSelect) {
      roleSelect.addEventListener('change', function () {
        $('decisionRole').value = roleSelect.value;
        syncOverride();
      });
    }

    // The override box belongs to GST alone: it exists only to justify
    // approving over the Import department's decision.
    function syncOverride() {
      if (!overrideField) { return; }
      var isGst = $('decisionRole').value === 'gst';
      var approving = decisionForm.dataset.pending === 'approved';
      overrideField.hidden = !(isGst && approving);
    }

    Array.prototype.forEach.call(
      decisionForm.querySelectorAll('button[data-decision]'), function (btn) {
        btn.addEventListener('click', function (e) {
          var decision = btn.dataset.decision;
          decisionForm.dataset.pending = decision;
          $('decisionValue').value = decision;

          var needsRemark = decision !== 'approved';
          star.hidden = !needsRemark;
          if (needsRemark && !remark.value.trim()) {
            e.preventDefault();
            remark.focus();
            window.alert('A remark is required to ' +
              (decision === 'rejected' ? 'reject' : 'request rectification') + '.');
            return;
          }

          syncOverride();
          if (overrideField && !overrideField.hidden) {
            var reason = overrideField.querySelector('textarea');
            if (!reason.value.trim()) {
              e.preventDefault();
              reason.focus();
              window.alert('Approving over the Import department\'s decision ' +
                           'requires an override reason.');
              return;
            }
          }

          // Final rejection ends the request, so it is worth one confirmation.
          if (decision === 'rejected' &&
              !window.confirm('Reject this request outright? ' +
                              'Production and Purchase will be notified.')) {
            e.preventDefault();
          }
        });
      });
  }
})();
