/* ═══════════════════════════════════════════════════════════════════════
   re_payments.js — the Payment Tracker screen.

   Same table machinery as the master screen, plus the things only invoices
   need: a live Total Due as the user types, a vendor picker that fills in
   country and city, bulk delete, and the derived Overdue badge.

   Status shown on screen is always the DERIVED bucket (Paid / Pending /
   Overdue / Partially Paid), never the stored value. Overdue is not something
   anyone can select — it is Pending whose due date has passed.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  var U = window.REUtil;
  if (typeof RE_URLS === 'undefined') { return; }

  var CONST = U.readJson('re-constants') || {};
  var CAN = U.readJson('re-can') || {};
  var BUCKETS = CONST.buckets || [];

  var state = {
    page: 1, pageSize: 25, sort: 'invoice_date', dir: 'desc',
    search: '', status: [], country: [], currency: [],
    dateField: 'invoice', from: '', to: '',
    rows: [], meta: {}, selected: {},
  };

  var multi = {};
  var vendors = [];

  /* ── columns ─────────────────────────────────────────────────────────── */
  var COLUMNS = [
    { key: 'id',               label: 'Sr. No.',          sort: 'id',               hideable: false, num: true },
    { key: 'country',          label: 'Country',          sort: 'country' },
    { key: 'city',             label: 'City',             sort: 'city' },
    { key: 'vendor',           label: 'Vendor',           sort: 'vendor__landlord_vendor', hideable: false },
    { key: 'invoice_no',       label: 'Invoice No.',      sort: 'invoice_no',       hideable: false },
    { key: 'invoice_date',     label: 'Invoice Date',     sort: 'invoice_date' },
    { key: 'payment_due_date', label: 'Payment Due Date', sort: 'payment_due_date' },
    { key: 'payment_date',     label: 'Payment Date',     sort: 'payment_date' },
    { key: 'rent_period',      label: 'Rent Period',      sort: 'rent_period' },
    { key: 'due_amount',       label: 'Due Amount',       sort: 'due_amount',       num: true },
    { key: 'tax_raw',          label: 'Tax / VAT' },
    { key: 'vat_percent',      label: 'VAT %',                                      num: true },
    { key: 'other_charges_raw',label: 'Other Charges' },
    { key: 'total_due',        label: 'Total Due',        sort: 'total_due',        num: true, hideable: false },
    { key: 'currency',         label: 'Currency',         sort: 'currency' },
    { key: 'status',           label: 'Payment Status',   sort: 'payment_status',   hideable: false },
    { key: 'remarks',          label: 'Remarks' },
  ];

  var HIDDEN_KEY = 're_payments_hidden_columns';

  // Wide table — a few columns start hidden so the first view is readable.
  var DEFAULT_HIDDEN = ['City', 'Rent Period', 'VAT %', 'Other Charges', 'Remarks'];

  function hiddenColumns() {
    try {
      var raw = localStorage.getItem(HIDDEN_KEY);
      return raw === null ? DEFAULT_HIDDEN.slice() : (JSON.parse(raw) || []);
    } catch (e) {
      return DEFAULT_HIDDEN.slice();
    }
  }

  function setHiddenColumns(list) {
    try { localStorage.setItem(HIDDEN_KEY, JSON.stringify(list)); } catch (e) { /* ignore */ }
  }

  function visibleColumns() {
    var hidden = hiddenColumns();
    return COLUMNS.filter(function (c) {
      return c.hideable === false || hidden.indexOf(c.label) === -1;
    });
  }

  /* ── cells ───────────────────────────────────────────────────────────── */

  function cell(row, col) {
    var v = row[col.key];

    switch (col.key) {
      case 'id':
        return '<span class="re-cell-muted">' + row.id + '</span>';
      case 'vendor':
      case 'invoice_no':
        return '<span class="re-cell-strong">' + U.esc(v) + '</span>';
      case 'invoice_date':
        return U.dateText(row.invoice_date);
      case 'payment_due_date':
        // An overdue due-date is the single most useful thing on this row.
        return row.payment_due_date
          ? (row.is_overdue
              ? '<span class="re-neg">' + U.dateText(row.payment_due_date) +
                '</span><br><span style="font-size:11px;color:#991b1b">' +
                row.days_overdue + ' days late</span>'
              : U.dateText(row.payment_due_date))
          : '<span class="re-cell-muted">—</span>';
      case 'payment_date':
        return row.payment_date ? U.dateText(row.payment_date)
                                : '<span class="re-cell-muted">—</span>';
      case 'due_amount':
      case 'total_due':
        return U.amount(v);
      case 'vat_percent':
        // Stored as a fraction (0.13); shown as a percentage, which is how it
        // is spoken about.
        return v === null || v === undefined
          ? '<span class="re-cell-muted">—</span>'
          : (Number(v) * 100).toFixed(2) + '%';
      case 'tax_raw':
      case 'other_charges_raw':
        return v ? U.esc(v) : '<span class="re-cell-muted">—</span>';
      case 'status':
        return U.badge(row.status_label, row.status_tone);
      case 'remarks':
        return v
          ? '<span class="re-cell-muted" title="' + U.esc(v) + '">' +
            U.esc(v.length > 40 ? v.slice(0, 40) + '…' : v) + '</span>'
          : '<span class="re-cell-muted">—</span>';
      default:
        return v ? U.esc(v) : '<span class="re-cell-muted">—</span>';
    }
  }

  /* ── table ───────────────────────────────────────────────────────────── */

  function renderHead() {
    var cols = visibleColumns();
    var html = CAN['delete']
      ? '<th style="width:34px"><input type="checkbox" id="reSelAll"></th>' : '';

    html += cols.map(function (c) {
      var sorted = state.sort === c.sort;
      return '<th class="' + (c.sort ? 're-sortable ' : '') +
             (sorted ? 're-sorted ' : '') + (c.num ? 're-cell-num' : '') + '"' +
             (c.sort ? ' data-sort="' + c.sort + '"' : '') + '>' +
             U.esc(c.label) +
             (c.sort ? '<i class="fas fa-sort' +
               (sorted ? (state.dir === 'asc' ? '-up' : '-down') : '') +
               ' re-sort-ind"></i>' : '') + '</th>';
    }).join('');

    html += '<th style="width:110px;text-align:right">Actions</th>';
    U.$('reHead').innerHTML = html;

    U.$('reHead').querySelectorAll('[data-sort]').forEach(function (th) {
      th.addEventListener('click', function () {
        var key = th.dataset.sort;
        if (state.sort === key) {
          state.dir = state.dir === 'asc' ? 'desc' : 'asc';
        } else {
          state.sort = key;
          // Dates are far more useful newest-first on first click; text is not.
          state.dir = key.indexOf('date') > -1 ? 'desc' : 'asc';
        }
        state.page = 1;
        load();
      });
    });

    var selAll = U.$('reSelAll');
    if (selAll) {
      selAll.addEventListener('change', function () {
        state.rows.forEach(function (r) {
          if (selAll.checked) { state.selected[r.id] = true; }
          else { delete state.selected[r.id]; }
        });
        renderBody();
        refreshBulk();
      });
    }
  }

  function colSpan() {
    return visibleColumns().length + 1 + (CAN['delete'] ? 1 : 0);
  }

  function renderBody() {
    var cols = visibleColumns();
    var body = U.$('reBody');

    if (!state.rows.length) {
      body.innerHTML = '<tr><td class="re-empty" colspan="' + colSpan() + '">' +
        '<i class="fas fa-inbox"></i>No invoices found.' +
        (state.search || state.status.length ? ' Try clearing the filters.' : '') +
        '</td></tr>';
      return;
    }

    body.innerHTML = state.rows.map(function (row) {
      var check = CAN['delete']
        ? '<td><input type="checkbox" data-sel="' + row.id + '"' +
          (state.selected[row.id] ? ' checked' : '') + '></td>' : '';

      var cells = cols.map(function (c) {
        return '<td class="' + (c.num ? 're-cell-num' : '') + '">' +
               cell(row, c) + '</td>';
      }).join('');

      var actions =
        '<button class="re-icon-btn" data-view="' + row.id + '" title="View">' +
        '<i class="fas fa-eye"></i></button>' +
        (CAN.edit
          ? '<button class="re-icon-btn" data-edit="' + row.id + '" title="Edit">' +
            '<i class="fas fa-pen"></i></button>' : '') +
        (CAN['delete']
          ? '<button class="re-icon-btn re-danger" data-del="' + row.id +
            '" title="Delete"><i class="fas fa-trash"></i></button>' : '');

      return '<tr>' + check + cells +
             '<td><div class="re-row-actions">' + actions + '</div></td></tr>';
    }).join('');

    body.querySelectorAll('[data-view]').forEach(function (b) {
      b.addEventListener('click', function () { openForm(b.dataset.view, true); });
    });
    body.querySelectorAll('[data-edit]').forEach(function (b) {
      b.addEventListener('click', function () { openForm(b.dataset.edit, false); });
    });
    body.querySelectorAll('[data-del]').forEach(function (b) {
      b.addEventListener('click', function () { remove(b.dataset.del); });
    });
    body.querySelectorAll('[data-sel]').forEach(function (box) {
      box.addEventListener('change', function () {
        if (box.checked) { state.selected[box.dataset.sel] = true; }
        else { delete state.selected[box.dataset.sel]; }
        refreshBulk();
      });
    });
  }

  function refreshBulk() {
    var btn = U.$('reBulkDelete');
    if (!btn) { return; }
    var n = Object.keys(state.selected).length;
    btn.hidden = n === 0;
    U.$('reSelCount').textContent = n;
  }

  /** The table's search, filters and sort — what the export narrows by too,
      as on the Uploaded Data tab. The export used to ignore all of them. */
  function filterParams() {
    var params = {
      sort: state.sort, dir: state.dir, search: state.search,
      status: state.status, country: state.country, currency: state.currency,
    };
    params[state.dateField + '_from'] = state.from;
    params[state.dateField + '_to'] = state.to;
    return params;
  }

  async function load() {
    var err = U.$('reError');
    err.hidden = true;

    U.$('reBody').innerHTML = '<tr><td class="re-loading" colspan="' + colSpan() +
      '"><span class="re-spinner"></span> Loading…</td></tr>';

    var params = filterParams();
    // A ticked row survives paging, but not a change of search or filters:
    // "Delete selected" would otherwise remove invoices no longer on screen.
    var scope = JSON.stringify([params.search, params.status, params.country,
      params.currency, state.dateField, state.from, state.to]);
    if (state.selScope !== undefined && state.selScope !== scope) { state.selected = {}; }
    state.selScope = scope;
    params.page = state.page;
    params.page_size = state.pageSize;

    try {
      var res = await U.api(U.withParams(RE_URLS.list, params));
      state.rows = res.data;
      state.meta = res.meta;

      renderHead();
      renderBody();
      refreshBulk();

      var from = res.meta.count ? (res.meta.page - 1) * res.meta.page_size + 1 : 0;
      var to = Math.min(res.meta.page * res.meta.page_size, res.meta.count);
      U.$('reCount').textContent = res.meta.count
        ? 'Showing ' + from + '–' + to + ' of ' + U.int(res.meta.count) + ' invoices'
        : 'No invoices';
      U.$('rePagiInfo').textContent = res.meta.count
        ? 'Page ' + res.meta.page + ' of ' + res.meta.pages : '';

      U.pagination(U.$('rePagiBtns'), res.meta, function (p) {
        state.page = p;
        load();
        window.scrollTo({ top: 0, behavior: 'smooth' });
      });
    } catch (e) {
      U.$('reBody').innerHTML = '';
      U.$('reErrorText').textContent = U.errorMessage(e, 'Could not load invoices.');
      err.hidden = false;
    }
  }

  /* ── vendors ─────────────────────────────────────────────────────────── */

  async function loadVendors() {
    if (vendors.length) { return vendors; }
    try {
      var res = await U.api(RE_URLS.vendors);
      vendors = res.data;
    } catch (e) {
      vendors = [];
    }
    return vendors;
  }

  /* ── form ────────────────────────────────────────────────────────────── */

  function field(label, name, control, required, full) {
    return '<div class="re-field' + (full ? ' re-field-full' : '') + '">' +
      '<span class="re-field-label">' + U.esc(label) +
      (required ? '<span class="re-req">*</span>' : '') + '</span>' +
      control +
      '<span class="re-field-error" data-err="' + name + '"></span></div>';
  }

  function input(name, value, type, attrs) {
    return '<input class="re-input" name="' + name + '" type="' + (type || 'text') +
           '" value="' + U.esc(value === null || value === undefined ? '' : value) +
           '" ' + (attrs || '') + '>';
  }

  async function openForm(id, readOnly) {
    var host = U.$('reModalHost');
    var row = {};
    var attachments = [];

    await loadVendors();

    if (id) {
      try {
        var res = await U.api(RE_URLS.detail.replace('/0/', '/' + id + '/'));
        row = res.data;
        attachments = res.data.attachment_list || [];
      } catch (e) {
        U.toast(U.errorMessage(e, 'Could not open that invoice.'), true);
        return;
      }
    }

    var vendorOptions = vendors.map(function (v) {
      return { value: v.id, label: v.label };
    });

    var title = !id ? 'Add Invoice'
              : (readOnly ? 'Invoice ' + row.invoice_no : 'Edit ' + row.invoice_no);

    host.innerHTML =
      '<div class="re-modal-back" id="reFormBack"><div class="re-modal re-modal-lg">' +
      '<div class="re-modal-hdr"><i class="fas fa-file-invoice-dollar"></i>' +
      '<h3>' + U.esc(title) + '</h3>' +
      '<button class="re-modal-close" data-act="close"><i class="fas fa-times"></i></button></div>' +

      '<div class="re-modal-body"><form id="reForm"><div class="re-form-grid">' +

      field('Vendor', 'vendor_id',
        '<select class="re-select" name="vendor_id">' +
        U.optionsHtml(vendorOptions, row.vendor_id, 'Select a property / vendor') +
        '</select>', true, true) +

      field('Country', 'country',
        '<select class="re-select" name="country">' +
        U.optionsHtml(CONST.countries, row.country, 'Select a country') +
        '</select>', true) +
      field('City', 'city', input('city', row.city)) +

      field('Invoice No.', 'invoice_no', input('invoice_no', row.invoice_no), true) +
      field('Invoice Date', 'invoice_date', input('invoice_date', row.invoice_date, 'date'), true) +
      field('Payment Due Date', 'payment_due_date', input('payment_due_date', row.payment_due_date, 'date')) +
      field('Payment Date', 'payment_date', input('payment_date', row.payment_date, 'date')) +
      field('Rent Period', 'rent_period', input('rent_period', row.rent_period, 'text', 'placeholder="Aug\'26"')) +

      field('Due Amount', 'due_amount', input('due_amount', row.due_amount, 'number', 'step="0.01" min="0"'), true) +
      field('Tax / VAT', 'tax_raw', input('tax_raw', row.tax_raw, 'text', 'placeholder="Amount or Included"')) +
      field('VAT %', 'vat_percent', input('vat_percent', row.vat_percent, 'number', 'step="0.0001" placeholder="0.13 for 13%"')) +
      field('Other Charges', 'other_charges_raw', input('other_charges_raw', row.other_charges_raw, 'text', 'placeholder="Amount or Included"')) +

      '<div class="re-field"><span class="re-field-label">Total Due</span>' +
      '<div class="re-derived" id="reTotalDue">0.00</div>' +
      '<span class="re-field-error">Calculated from the three amounts above</span></div>' +

      field('Currency', 'currency',
        '<select class="re-select" name="currency">' +
        U.optionsHtml(CONST.currencies, row.currency, 'Select a currency') +
        '</select>', true) +

      field('Payment Status', 'payment_status',
        '<select class="re-select" name="payment_status">' +
        U.optionsHtml(CONST.payment_statuses, row.payment_status || 'Pending') +
        '</select>', true) +

      field('Remarks', 'remarks',
        '<textarea class="re-textarea" name="remarks">' +
        U.esc(row.remarks || '') + '</textarea>', false, true) +

      '</div></form>' +

      (id ? attachmentsBlock(attachments, readOnly) : '') +
      '</div>' +

      '<div class="re-modal-foot">' +
      (id ? '<span class="re-foot-note">Status shown on the list: ' +
            U.badge(row.status_label, row.status_tone) + '</span>' : '') +
      '<button class="re-btn" data-act="close">' + (readOnly ? 'Close' : 'Cancel') + '</button>' +
      (readOnly ? '' :
        '<button class="re-btn re-btn-primary" data-act="save">' +
        '<i class="fas fa-check"></i> Save</button>') +
      '</div></div></div>';

    if (readOnly) {
      host.querySelectorAll('#reForm input, #reForm select, #reForm textarea')
          .forEach(function (el) { el.disabled = true; });
    }

    bindForm(id, readOnly);
    recalcTotal();
  }

  function attachmentsBlock(list, readOnly) {
    return '<div style="margin-top:18px">' +
      '<span class="re-field-label">Invoice copy &amp; payment proof</span>' +
      '<div class="re-attach-list" id="reAttachList" style="margin-top:8px">' +
      (list.length ? list.map(function (a) {
        return '<div class="re-attach"><i class="fas fa-paperclip"></i>' +
          '<a href="' + U.esc(a.url) + '" target="_blank" rel="noopener">' +
          U.esc(a.name) + '</a>' +
          '<span class="re-attach-meta">' + U.dateText(a.uploaded_at) + '</span>' +
          (CAN.attach && !readOnly
            ? '<button class="re-icon-btn re-danger" data-detach="' + a.id +
              '"><i class="fas fa-trash"></i></button>' : '') +
          '</div>';
      }).join('') : '<span class="re-cell-muted" style="font-size:12.5px">' +
                     'No files attached.</span>') +
      '</div>' +
      (CAN.attach && !readOnly
        ? '<div style="margin-top:10px">' +
          '<input type="file" id="reAttachFile" accept=".pdf,.jpg,.jpeg,.png,.webp,.doc,.docx" hidden>' +
          '<button class="re-btn re-btn-sm" id="reAttachBtn">' +
          '<i class="fas fa-paperclip"></i> Attach invoice or payment proof</button></div>'
        : '') +
      '</div>';
  }

  /**
   * Mirror of RealEstatePayment.recalculate, so the figure updates as the user
   * types. The server recalculates on save regardless — this is a preview of
   * that result, never the value that gets stored.
   */
  function recalcTotal() {
    var form = U.$('reForm');
    if (!form) { return; }

    function amountOf(name) {
      var raw = (form.querySelector('[name="' + name + '"]') || {}).value || '';
      var text = String(raw).trim();
      if (!text) { return 0; }
      var n = Number(text.replace(/,/g, ''));
      // "Included" and any other free text count as zero, exactly as the model
      // treats them.
      return isNaN(n) ? 0 : n;
    }

    var total = amountOf('due_amount') + amountOf('tax_raw') +
                amountOf('other_charges_raw');
    U.$('reTotalDue').textContent = U.amount(total);
  }

  function bindForm(id, readOnly) {
    var host = U.$('reModalHost');
    var form = U.$('reForm');

    host.querySelectorAll('[data-act]').forEach(function (b) {
      b.addEventListener('click', function () {
        if (b.dataset.act === 'close') { host.innerHTML = ''; }
        if (b.dataset.act === 'save') { save(id, b); }
      });
    });

    var back = U.$('reFormBack');
    back.addEventListener('click', function (e) {
      if (e.target === back) { host.innerHTML = ''; }
    });

    if (readOnly) { return; }

    ['due_amount', 'tax_raw', 'other_charges_raw'].forEach(function (name) {
      var el = form.querySelector('[name="' + name + '"]');
      if (el) { el.addEventListener('input', recalcTotal); }
    });

    // Picking a vendor fills country, city and currency from the property, so
    // the pair always matches a real row rather than being retyped by hand.
    var vendorSelect = form.querySelector('[name="vendor_id"]');
    vendorSelect.addEventListener('change', function () {
      var v = vendors.filter(function (x) {
        return String(x.id) === String(vendorSelect.value);
      })[0];
      if (!v) { return; }
      var country = form.querySelector('[name="country"]');
      var city = form.querySelector('[name="city"]');
      var currency = form.querySelector('[name="currency"]');
      if (!country.value) { country.value = v.country; }
      if (!city.value) { city.value = v.city; }
      if (!currency.value && v.currency) { currency.value = v.currency; }
    });

    // A payment date means the money moved, so the status follows — mirroring
    // what the model does on save, rather than letting the form disagree.
    var paidOn = form.querySelector('[name="payment_date"]');
    var status = form.querySelector('[name="payment_status"]');
    paidOn.addEventListener('change', function () {
      if (paidOn.value && status.value !== 'Partially Paid') {
        status.value = 'Paid';
      }
    });

    if (!id) { return; }

    var btn = U.$('reAttachBtn');
    if (btn) {
      var file = U.$('reAttachFile');
      btn.addEventListener('click', function () { file.click(); });
      file.addEventListener('change', async function () {
        if (!file.files.length) { return; }
        var fd = new FormData();
        fd.append('file', file.files[0]);
        btn.disabled = true;
        btn.innerHTML = '<span class="re-spinner"></span> Uploading…';
        try {
          await U.api(RE_URLS.attach.replace('/0/', '/' + id + '/'),
                      { method: 'POST', body: fd });
          U.toast('File attached');
          openForm(id, false);
        } catch (e) {
          btn.disabled = false;
          btn.innerHTML = '<i class="fas fa-paperclip"></i> Attach invoice or payment proof';
          U.toast(U.errorMessage(e, 'Could not attach that file.'), true);
        }
      });
    }

    host.querySelectorAll('[data-detach]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!window.confirm('Remove this file? This cannot be undone.')) { return; }
        try {
          await U.api(RE_URLS.detach.replace('/0/', '/' + b.dataset.detach + '/'),
                      { method: 'POST' });
          U.toast('File removed');
          openForm(id, false);
        } catch (e) {
          U.toast(U.errorMessage(e, 'Could not remove that file.'), true);
        }
      });
    });
  }

  async function save(id, button) {
    var form = U.$('reForm');
    var payload = {};
    new FormData(form).forEach(function (v, k) { payload[k] = v; });

    form.querySelectorAll('[data-err]').forEach(function (el) {
      if (el.dataset.err) { el.textContent = ''; }
    });
    form.querySelectorAll('.is-invalid').forEach(function (el) {
      el.classList.remove('is-invalid');
    });

    button.disabled = true;
    button.innerHTML = '<span class="re-spinner"></span> Saving…';

    var url = id ? RE_URLS.update.replace('/0/', '/' + id + '/') : RE_URLS.create;

    try {
      await U.api(url, { method: 'POST', body: JSON.stringify(payload) });
      U.$('reModalHost').innerHTML = '';
      U.toast(id ? 'Invoice updated' : 'Invoice added');
      load();
    } catch (e) {
      button.disabled = false;
      button.innerHTML = '<i class="fas fa-check"></i> Save';

      var errors = U.fieldErrors(e);
      Object.keys(errors).forEach(function (name) {
        var slot = form.querySelector('[data-err="' + name + '"]');
        if (slot) { slot.textContent = errors[name]; }
        var el = form.querySelector('[name="' + name + '"]');
        if (el) { el.classList.add('is-invalid'); }
      });
      U.toast(U.errorMessage(e, 'Could not save.'), true);
    }
  }

  async function remove(id) {
    if (!window.confirm('Delete this invoice? This cannot be undone.')) { return; }
    try {
      await U.api(RE_URLS.remove.replace('/0/', '/' + id + '/'), { method: 'POST' });
      delete state.selected[id];
      U.toast('Invoice deleted');
      load();
    } catch (e) {
      U.toast(U.errorMessage(e, 'Could not delete that invoice.'), true);
    }
  }

  async function bulkDelete() {
    var ids = Object.keys(state.selected);
    if (!ids.length) { return; }
    if (!window.confirm('Delete ' + ids.length + ' invoice(s)? This cannot be undone.')) {
      return;
    }
    try {
      var res = await U.api(RE_URLS.bulkDelete, {
        method: 'POST', body: JSON.stringify({ ids: ids }),
      });
      state.selected = {};
      U.toast(res.deleted + ' invoice(s) deleted');
      load();
    } catch (e) {
      U.toast(U.errorMessage(e, 'Could not delete those invoices.'), true);
    }
  }

  /* ── controls ────────────────────────────────────────────────────────── */

  function buildControls() {
    // Status filters name the DERIVED buckets, including Overdue, which is not
    // a stored value — the server translates it back into its condition.
    var statusLabels = BUCKETS.map(function (b) { return b.label; });
    var labelToKey = {};
    BUCKETS.forEach(function (b) { labelToKey[b.label] = b.key; });

    multi.status = U.multiSelect(U.$('fStatus'), 'All statuses', statusLabels,
      function (labels) {
        state.status = labels.map(function (l) { return labelToKey[l]; });
        state.page = 1;
        load();
      });

    multi.country = U.multiSelect(U.$('fCountry'), 'All countries',
      CONST.countries, function (v) { state.country = v; state.page = 1; load(); });
    multi.currency = U.multiSelect(U.$('fCurrency'), 'All currencies',
      CONST.currencies, function (v) { state.currency = v; state.page = 1; load(); });

    var hideable = COLUMNS.filter(function (c) { return c.hideable !== false; })
                          .map(function (c) { return c.label; });
    var shown = hideable.filter(function (l) { return hiddenColumns().indexOf(l) === -1; });

    multi.columns = U.multiSelect(U.$('fColumns'), 'Columns', hideable,
      function (visible) {
        setHiddenColumns(hideable.filter(function (l) {
          return visible.indexOf(l) === -1;
        }));
        renderHead();
        renderBody();
      });
    multi.columns.set(shown);

    U.$('fPageSize').innerHTML = U.optionsHtml(
      (CONST.page_sizes || [25, 50, 100]).map(function (n) {
        return { value: n, label: n + ' per page' };
      }), state.pageSize);
    U.$('fPageSize').addEventListener('change', function () {
      state.pageSize = Number(this.value);
      state.page = 1;
      load();
    });

    U.$('fSearch').addEventListener('input', U.debounce(function () {
      state.search = this.value.trim();
      state.page = 1;
      load();
    }, 320));

    U.$('fDateField').addEventListener('change', function () {
      state.dateField = this.value;
      // Only reload when a range is actually set — otherwise switching which
      // field the range applies to changes nothing and the fetch is wasted.
      if (state.from || state.to) { state.page = 1; load(); }
    });

    U.$('fFrom').addEventListener('change', function () {
      state.from = this.value; state.page = 1; load();
    });
    U.$('fTo').addEventListener('change', function () {
      state.to = this.value; state.page = 1; load();
    });

    U.$('reClearFilters').addEventListener('click', function () {
      state.search = ''; state.status = []; state.country = [];
      state.currency = []; state.from = ''; state.to = '';
      U.$('fSearch').value = ''; U.$('fFrom').value = ''; U.$('fTo').value = '';
      multi.status.set([]); multi.country.set([]); multi.currency.set([]);
      state.page = 1;
      load();
      U.toast('Filters cleared');
    });
  }

  /** Read a ?status= deep link from the dashboard KPI tiles. */
  function applyUrlFilters() {
    var params = new URLSearchParams(window.location.search);
    var status = params.get('status');
    if (!status) { return; }

    state.status = status.split(',').filter(Boolean);
    var keyToLabel = {};
    BUCKETS.forEach(function (b) { keyToLabel[b.key] = b.label; });
    multi.status.set(state.status.map(function (k) { return keyToLabel[k]; })
                                 .filter(Boolean));
  }

  /* ── boot ────────────────────────────────────────────────────────────── */

  document.addEventListener('DOMContentLoaded', function () {
    buildControls();
    applyUrlFilters();
    load();

    var add = U.$('reAdd');
    if (add) { add.addEventListener('click', function () { openForm(null, false); }); }

    var bulk = U.$('reBulkDelete');
    if (bulk) { bulk.addEventListener('click', bulkDelete); }

    var exportBtn = U.$('reExport');
    if (exportBtn) {
      exportBtn.addEventListener('click', function () {
        window.location.href = U.withParams(RE_URLS.export, filterParams());
        U.toast('Preparing your workbook…');
      });
    }

    var importBtn = U.$('reImport');
    if (importBtn) {
      importBtn.addEventListener('click', function () {
        window.REUpload.open({
          title: 'Upload Payment Data',
          urls: { template: RE_URLS.template, upload: RE_URLS.upload,
                  confirm: RE_URLS.confirm },
          columns: [
            { key: 'country', header: 'Country' },
            { key: 'city', header: 'City' },
            { key: 'vendor', header: 'Vendor' },
            { key: 'invoice_no', header: 'Invoice No.' },
            { key: 'invoice_date', header: 'Invoice Date' },
            { key: 'payment_due_date', header: 'Due Date' },
            { key: 'payment_date', header: 'Payment Date' },
            { key: 'rent_period', header: 'Rent Period' },
            { key: 'due_amount', header: 'Due Amount' },
            { key: 'tax_raw', header: 'Tax / VAT' },
            { key: 'vat_percent', header: 'VAT %' },
            { key: 'other_charges_raw', header: 'Other Charges' },
            { key: 'currency', header: 'Currency' },
            { key: 'payment_status', header: 'Status' },
            { key: 'remarks', header: 'Remarks' },
          ],
          onDone: function () { state.page = 1; load(); },
        });
      });
    }
  });
})();
