/* ═══════════════════════════════════════════════════════════════════════
   workflow.js — EPCG Stage 1 (Part A) form

   The machinery table is edited in the browser and posted back as one JSON
   field, which is how the legacy EPCG screen (epcg.js) already works — same
   idea, one grid instead of seven.

   Conditional fields follow the paper form: "name the other entity" only
   matters when the goods are NOT exported by self, so it is hidden until then
   rather than sitting there inviting an answer to a question nobody asked.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  var form = document.getElementById('partAForm');
  if (!form) { return; }

  var body = document.getElementById('machineryBody');
  var seedEl = document.getElementById('machinerySeed');
  var types = window.EPCG_GOODS_TYPES || ['RM', 'SFG', 'FG'];

  function esc(v) {
    if (v === null || v === undefined) { return ''; }
    return String(v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;',
               '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  /* ── rows ────────────────────────────────────────────────────────────── */

  function rowHtml(row) {
    row = row || {};
    var options = ['<option value=""></option>'].concat(
      types.map(function (t) {
        return '<option value="' + esc(t) + '"' +
               (row.goods_type === t ? ' selected' : '') + '>' + esc(t) + '</option>';
      })).join('');

    return '' +
      '<tr class="wf-erow" data-id="' + esc(row.id || '') + '">' +
      '<td class="wf-sr"></td>' +
      '<td><input class="wf-cell" data-f="description" value="' + esc(row.description) + '"></td>' +
      '<td><input class="wf-cell" data-f="application_function" value="' + esc(row.application_function) + '"></td>' +
      '<td><input class="wf-cell" data-f="goods_produced" value="' + esc(row.goods_produced) + '"></td>' +
      '<td><input class="wf-cell" data-f="material_code" value="' + esc(row.material_code) + '"></td>' +
      '<td><input class="wf-cell" data-f="hsn_code" value="' + esc(row.hsn_code) + '"></td>' +
      '<td><select class="wf-cell" data-f="goods_type">' + options + '</select></td>' +
      '<td><input class="wf-cell wf-cell-num" type="number" min="1" step="1" data-f="quantity" value="' + esc(row.quantity == null ? '' : row.quantity) + '"></td>' +
      '<td><input class="wf-cell" data-f="plant_location" value="' + esc(row.plant_location) + '"></td>' +
      '<td><input class="wf-cell" data-f="machine_used_for" value="' + esc(row.machine_used_for) + '"></td>' +
      '<td class="wf-rowact">' +
      '<button type="button" class="wf-del" title="Remove row">&times;</button></td>' +
      '</tr>';
  }

  function renumber() {
    var rows = body.querySelectorAll('.wf-erow');
    Array.prototype.forEach.call(rows, function (tr, i) {
      tr.querySelector('.wf-sr').textContent = i + 1;
      // The last row cannot be removed — the form requires at least one, and a
      // disabled button explains that better than an error on submit.
      var del = tr.querySelector('.wf-del');
      del.disabled = rows.length === 1;
      del.title = rows.length === 1
        ? 'At least one machinery row is required'
        : 'Remove row';
    });
  }

  function addRow(row) {
    body.insertAdjacentHTML('beforeend', rowHtml(row));
    renumber();
  }

  body.addEventListener('click', function (e) {
    var del = e.target.closest('.wf-del');
    if (!del || del.disabled) { return; }
    del.closest('.wf-erow').remove();
    renumber();
  });

  document.getElementById('addMachineryRow').addEventListener('click', function () {
    addRow();
    var last = body.querySelector('.wf-erow:last-child .wf-cell');
    if (last) { last.focus(); }
  });

  function collect() {
    return Array.prototype.map.call(
      body.querySelectorAll('.wf-erow'),
      function (tr) {
        var out = { id: tr.dataset.id || null };
        Array.prototype.forEach.call(tr.querySelectorAll('[data-f]'), function (el) {
          out[el.dataset.f] = el.value;
        });
        return out;
      });
  }

  /* ── purchase requisition upload ─────────────────────────────────────── */

  // Same flow as the Part B PO upload: the server reads the SAP PR dump and
  // returns a preview; Confirm puts the ready rows in the grid and fills the
  // indent fields. Nothing is saved until Part A is saved, and every value
  // filled in stays editable.
  var prFile = document.getElementById('prUploadFile');
  var prBtn = document.getElementById('prUploadBtn');
  var prPreview = document.getElementById('prPreview');
  var prPending = null;
  var prFilter = 'all';
  var PR_STATUS = {
    ready:    ['green', 'Ready', 'fa-circle-check'],
    repeat:   ['blue',  'Repeat (merged)', 'fa-clone'],
    exists:   ['amber', 'Already in grid', 'fa-rotate'],
    deleted:  ['slate', 'Deleted in SAP', 'fa-trash'],
    rejected: ['red',   'Rejected', 'fa-ban'],
    skipped:  ['slate', 'Skipped', 'fa-forward']
  };

  function field(name) { return form.querySelector('[name="' + name + '"]'); }

  function toast(msg, type) {
    var el = document.getElementById('lmToast');
    if (!el) { window.alert(msg); return; }
    el.className = 'lm-toast ' + (type || 'success');
    el.querySelector('.toast-msg').textContent = msg;
    el.querySelector('i').className =
      type === 'error' ? 'fas fa-times-circle' : 'fas fa-check-circle';
    el.classList.add('show');
    clearTimeout(el._t);
    el._t = setTimeout(function () { el.classList.remove('show'); },
                       type === 'success' ? 3600 : 6000);
  }

  function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }

  function day(iso) {
    if (!iso) { return '—'; }
    var p = iso.split('-');
    return p[2] + '-' + p[1] + '-' + p[0];
  }

  // A row nobody has typed into yet (such as the empty starter row).
  function isBlankRow(tr) {
    return !Array.prototype.some.call(tr.querySelectorAll('[data-f]'), function (el) {
      return el.value.trim();
    });
  }

  function prRenderRows() {
    var rows = prPending.preview.filter(function (r) {
      return prFilter === 'all' || r.status === prFilter;
    });
    document.getElementById('prPreviewRows').innerHTML = '<table class="wf-tbl"><thead><tr>' +
      '<th>Row</th><th>Status</th><th>Purchase Requisition</th><th>Item</th>' +
      '<th>Material</th><th>Short Text</th><th class="num">Qty</th><th>UOM</th>' +
      '<th>Plant</th><th>Requisitioner</th><th>Req. Date</th><th>Reason</th></tr></thead><tbody>' +
      (rows.length ? rows.map(function (r) {
        var s = PR_STATUS[r.status] || PR_STATUS.rejected;
        var why = (r.reason ? esc(r.reason) : (r.status === 'ready' ? 'Will be added.' : '')) +
          r.notes.map(function (n) {
            return '<span class="wf-prev-note"><i class="fas fa-triangle-exclamation"></i> ' +
              esc(n) + '</span>';
          }).join('');
        return '<tr class="is-' + r.status + '"><td>' + r.row + '</td><td>' +
          '<span class="wf-pill ' + s[0] + '"><i class="fas ' + s[2] + '"></i> ' + esc(s[1]) +
          '</span></td><td>' + esc(r.purchase_req || '—') + '</td><td>' + esc(r.item) +
          '</td><td>' + esc(r.material_code) + '</td><td>' + esc(r.description) +
          '</td><td class="num">' + esc(r.quantity) + '</td><td>' + esc(r.uom) +
          '</td><td>' + esc(r.plant) + '</td><td>' + esc(r.requisitioner) + '</td><td>' +
          day(r.indent_date) + '</td><td class="wf-prev-reason">' + why + '</td></tr>';
      }).join('') : '<tr><td colspan="12" class="wf-prev-empty">No rows.</td></tr>') +
      '</tbody></table>';
  }

  function prRenderFilter() {
    var sum = prPending.summary;
    var chips = [['all', 'All', sum.total]];
    Object.keys(PR_STATUS).forEach(function (k) {
      if (sum[k]) { chips.push([k, PR_STATUS[k][1], sum[k]]); }
    });
    document.getElementById('prPreviewFilter').innerHTML = chips.map(function (c) {
      return '<button type="button" data-filter="' + c[0] + '" aria-pressed="' +
        (prFilter === c[0]) + '">' + esc(c[1]) + ' (' + c[2] + ')</button>';
    }).join('');
  }

  function prOpen(data, filename) {
    prPending = data;
    prFilter = 'all';
    var sum = data.summary;
    var h = data.header;
    document.getElementById('prPreviewSub').textContent = filename + ' · Indent ' +
      sum.indent + ' — only lines whose Purchase Requisition is this indent are added.';
    document.getElementById('prPreviewStats').innerHTML = [
      ['', sum.total, 'Rows in file'], ['ready', sum.ready, 'Ready to add'],
      ['repeat', sum.repeat, 'Repeats merged'], ['exists', sum.exists, 'Already in grid'],
      ['', sum.deleted, 'Deleted in SAP'], ['rejected', sum.rejected, 'Rejected'],
      ['', sum.skipped, 'Skipped']
    ].map(function (s) {
      return '<div class="wf-prev-stat ' + s[0] + '"><b>' + s[1] + '</b><span>' +
        esc(s[2]) + '</span></div>';
    }).join('');
    document.getElementById('prPreviewHeader').innerHTML =
      '<table class="wf-tbl"><thead><tr><th>Indent No.</th><th>Indent Date</th>' +
      '<th>Indent Raised By</th><th class="num">Machinery rows</th></tr></thead><tbody><tr><td>' +
      esc(h.indent_no) + '</td><td>' + day(h.indent_date) + '</td><td>' +
      esc(h.indent_raised_by || '—') + '</td><td class="num">' + data.rows.length +
      '</td></tr></tbody></table>';
    prRenderFilter();
    prRenderRows();
    var ok = data.rows.length > 0;
    var confirmBtn = document.getElementById('prPreviewConfirm');
    confirmBtn.disabled = !ok;
    confirmBtn.innerHTML = '<i class="fas fa-check"></i> ' +
      (ok ? 'Confirm Upload (' + plural(data.rows.length, 'row') + ')' : 'Nothing to upload');
    document.getElementById('prPreviewInfo').textContent = ok
      ? 'Rows not marked Ready are left out. Everything stays editable.'
      : 'No row in this file is ready to add — see the reasons below.';
    prPreview.hidden = false;
    document.body.classList.add('wf-modal-open');
    (ok ? confirmBtn : prPreview.querySelector('[data-pr-cancel]')).focus();
  }

  function prClose() {
    prPending = null;
    prPreview.hidden = true;
    document.body.classList.remove('wf-modal-open');
    prBtn.focus();
  }

  if (prFile && prBtn && prPreview) {
    prBtn.addEventListener('click', function () {
      prFile.value = '';
      prFile.click();
    });

    // The template names the indent when the form already has one.
    document.getElementById('prTemplateLink').addEventListener('click', function () {
      var indent = field('indent_no').value.trim();
      this.href = this.href.split('?')[0] +
        (indent ? '?indent_no=' + encodeURIComponent(indent) : '');
    });

    prPreview.addEventListener('click', function (e) {
      if (e.target === prPreview || e.target.closest('[data-pr-cancel]')) {
        prClose();
        return;
      }
      var chip = e.target.closest('[data-filter]');
      if (chip) {
        prFilter = chip.dataset.filter;
        prRenderFilter();
        prRenderRows();
      }
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && !prPreview.hidden) { prClose(); }
    });

    document.getElementById('prPreviewConfirm').addEventListener('click', function () {
      var data = prPending;
      if (!data) { return; }
      Array.prototype.forEach.call(body.querySelectorAll('.wf-erow'), function (tr) {
        if (isBlankRow(tr)) { tr.remove(); }
      });
      data.rows.forEach(addRow);
      // Indent No. and Date only fill an empty field; Raised By takes the SAP
      // Requisitioner. All of them can still be changed by hand.
      var h = data.header;
      if (!field('indent_no').value.trim()) { field('indent_no').value = h.indent_no; }
      if (h.indent_date && !field('indent_date').value) { field('indent_date').value = h.indent_date; }
      if (h.indent_raised_by) { field('indent_raised_by').value = h.indent_raised_by; }
      prClose();
      toast('Added ' + plural(data.rows.length, 'machinery row') +
            '. Fill HSN Code, Type and the other columns, then save.', 'success');
    });

    prFile.addEventListener('change', function () {
      var file = prFile.files && prFile.files[0];
      if (!file) { return; }
      var fd = new FormData();
      fd.append('file', file);
      fd.append('csrfmiddlewaretoken', field('csrfmiddlewaretoken').value);
      fd.append('indent_no', field('indent_no').value.trim());
      Array.prototype.forEach.call(body.querySelectorAll('[data-f="material_code"]'), function (el) {
        if (el.value.trim()) { fd.append('existing_material', el.value.trim()); }
      });
      var html = prBtn.innerHTML;
      prBtn.disabled = true;
      prBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Reading…';

      fetch(prFile.dataset.url, {
        method: 'POST', body: fd, credentials: 'same-origin',
        headers: { 'X-Requested-With': 'XMLHttpRequest' }
      }).then(function (res) {
        return res.json().catch(function () {
          throw new Error('Could not reach the server. Please refresh and try again.');
        });
      }).then(function (data) {
        if (!data.success) { throw new Error(data.message || 'Upload failed.'); }
        prOpen(data, file.name);
      }).catch(function (err) {
        toast(err.message || 'Upload failed.', 'error');
      }).then(function () {
        prBtn.disabled = false;
        prBtn.innerHTML = html;
        prFile.value = '';
      });
    });
  }

  /* ── conditional fields ──────────────────────────────────────────────── */

  function toggle(selectId, fieldId, showWhen) {
    var sel = document.getElementById(selectId);
    var field = document.getElementById(fieldId);
    if (!sel || !field) { return; }
    function apply() {
      var show = sel.value === showWhen;
      field.hidden = !show;
      if (!show) { field.querySelector('input').value = ''; }
    }
    sel.addEventListener('change', apply);
    apply();
  }

  toggle('exportedBySelf', 'otherEntityField', 'False');
  toggle('ceAvailable', 'ceExpectedField', 'False');

  /* ── assignees (HOD and Purchase) ────────────────────────────────────── */

  // Anyone on the platform may be named, so the datalist starts with a first
  // page of people and is refilled from the server as the user types. The
  // email box is both the search field and the value; mirroring it into a
  // hidden input keeps the posted name and the posted address in step.
  var assigneeUrl = form.getAttribute('data-assignee-url');

  function bindAssignee(prefix, listId) {
    var search = document.getElementById(prefix + 'Search');
    var emailInput = document.getElementById(prefix + 'Email');
    var nameInput = document.getElementById(prefix + 'Name');
    var list = document.getElementById(listId);
    if (!search || !emailInput || !nameInput || !list) { return; }

    var timer = null;
    var lastTerm = null;

    function syncName() {
      var match = list.querySelector('option[value="' + search.value.trim() + '"]');
      nameInput.value = match ? match.textContent.trim() : '';
    }

    function refill(term) {
      if (!assigneeUrl || term === lastTerm) { return; }
      lastTerm = term;
      var url = assigneeUrl + '?role=' + encodeURIComponent(prefix) +
                '&q=' + encodeURIComponent(term);
      fetch(url, { credentials: 'same-origin' })
        .then(function (r) { return r.ok ? r.json() : { results: [] }; })
        .then(function (data) {
          if (term !== lastTerm) { return; }   // a newer search has started
          list.innerHTML = '';
          (data.results || []).forEach(function (p) {
            var opt = document.createElement('option');
            opt.value = p.email;
            opt.textContent = p.name;
            list.appendChild(opt);
          });
          syncName();
        })
        .catch(function () { /* keep whatever the list already holds */ });
    }

    search.addEventListener('input', function () {
      emailInput.value = search.value.trim();
      syncName();
      clearTimeout(timer);
      var term = search.value.trim();
      timer = setTimeout(function () { refill(term); }, 250);
    });
  }

  bindAssignee('hod', 'hodPeople');
  bindAssignee('purchase', 'purchasePeople');

  /* ── submit ──────────────────────────────────────────────────────────── */

  Array.prototype.forEach.call(
    form.querySelectorAll('button[data-action]'),
    function (btn) {
      btn.addEventListener('click', function () {
        document.getElementById('formAction').value = btn.dataset.action;
        // A draft must save even when half-finished, so the browser's own
        // required-field blocking is lifted for it. Submit keeps validation,
        // and the server re-checks both paths regardless.
        form.noValidate = btn.dataset.action === 'draft';
      });
    });

  form.addEventListener('submit', function () {
    document.getElementById('machineryJson').value = JSON.stringify(collect());
  });

  /* ── boot ────────────────────────────────────────────────────────────── */

  var seed = [];
  try {
    seed = JSON.parse(seedEl ? seedEl.textContent : '[]') || [];
  } catch (e) {
    seed = [];
  }
  if (seed.length) {
    seed.forEach(addRow);
  } else {
    addRow();   // the form requires at least one row; start with an empty one
  }
})();
