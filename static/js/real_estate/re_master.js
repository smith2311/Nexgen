/* ═══════════════════════════════════════════════════════════════════════
   re_master.js — the Real Estate Master screen.

   Table, filters, sorting, pagination, column visibility, the add/edit form,
   attachments and the bulk importer. Every write goes through the API and the
   table reloads from the server afterwards, so what is on screen is always
   what was actually stored.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  var U = window.REUtil;
  if (typeof RE_URLS === 'undefined') { return; }

  var CONST = U.readJson('re-constants') || {};
  var CAN = U.readJson('re-can') || {};

  var state = {
    page: 1, pageSize: 25, sort: 'country', dir: 'asc',
    search: '', country: [], property_type: [], currency: [], payment_method: [],
    rows: [], meta: {},
  };

  var multi = {};

  /* ── columns ─────────────────────────────────────────────────────────── */
  // `hideable:false` marks the columns the table is unusable without.
  var COLUMNS = [
    { key: 'id',              label: 'Sr. No.',   sort: 'id',              hideable: false, num: true },
    { key: 'country',         label: 'Country',   sort: 'country',         hideable: false },
    { key: 'city',            label: 'City',      sort: 'city',            hideable: false },
    { key: 'subsidiary',      label: 'Subsidiary / Legal Entity', sort: 'subsidiary' },
    { key: 'property_type',   label: 'Property Type', sort: 'property_type' },
    { key: 'landlord_vendor', label: 'Landlord / Vendor', sort: 'landlord_vendor', hideable: false },
    { key: 'space_area',      label: 'Space / Area', sort: 'space_area',   num: true },
    { key: 'unit',            label: 'Unit',      sort: 'unit' },
    { key: 'lease_end_date',  label: 'Lease End Date', sort: 'lease_end_date' },
    { key: 'priority',        label: 'Priority' },
    { key: 'monthly_rent',    label: 'Monthly Rent', sort: 'monthly_rent', num: true },
    { key: 'currency',        label: 'Currency',  sort: 'currency' },
    { key: 'payment_method',  label: 'Payment Method', sort: 'payment_method' },
  ];

  var HIDDEN_KEY = 're_master_hidden_columns';

  function hiddenColumns() {
    try {
      return JSON.parse(localStorage.getItem(HIDDEN_KEY)) || [];
    } catch (e) {
      // A private window or blocked site data throws here. A remembered column
      // choice is a convenience, never a requirement.
      return [];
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
      case 'country':
      case 'landlord_vendor':
        return '<span class="re-cell-strong">' + U.esc(v) + '</span>';
      case 'lease_end_date':
        return U.dateText(v);
      case 'priority':
        return U.badge(row.priority, row.priority_tone);
      case 'monthly_rent':
        return v === null ? '<span class="re-cell-muted">—</span>'
                          : U.amount(v);
      case 'space_area':
        return v === null ? '<span class="re-cell-muted">—</span>'
                          : Number(v).toLocaleString('en-IN');
      case 'currency':
        return v ? U.esc(v) : '<span class="re-badge re-badge-muted">Not set</span>';
      default:
        return v ? U.esc(v) : '<span class="re-cell-muted">—</span>';
    }
  }

  /* ── table ───────────────────────────────────────────────────────────── */

  function renderHead() {
    var cols = visibleColumns();
    var html = cols.map(function (c) {
      var sorted = state.sort === c.sort;
      return '<th class="' + (c.sort ? 're-sortable ' : '') +
             (sorted ? 're-sorted ' : '') + (c.num ? 're-cell-num' : '') + '"' +
             (c.sort ? ' data-sort="' + c.sort + '"' : '') + '>' +
             U.esc(c.label) +
             (c.sort ? '<i class="fas fa-sort' +
               (sorted ? (state.dir === 'asc' ? '-up' : '-down') : '') +
               ' re-sort-ind"></i>' : '') +
             '</th>';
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
          state.dir = 'asc';
        }
        state.page = 1;
        load();
      });
    });
  }

  function renderBody() {
    var cols = visibleColumns();
    var body = U.$('reBody');
    var span = cols.length + 1;

    if (!state.rows.length) {
      body.innerHTML = '<tr><td class="re-empty" colspan="' + span + '">' +
        '<i class="fas fa-inbox"></i>No properties found.' +
        (state.search || state.country.length
          ? ' Try clearing the filters.' : '') + '</td></tr>';
      return;
    }

    body.innerHTML = state.rows.map(function (row) {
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

      return '<tr>' + cells +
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
  }

  /** The table's search, filters and sort — what the export narrows by too. */
  function filterParams() {
    return {
      sort: state.sort, dir: state.dir, search: state.search,
      country: state.country, property_type: state.property_type,
      currency: state.currency, payment_method: state.payment_method,
    };
  }

  async function load() {
    var err = U.$('reError');
    err.hidden = true;

    U.$('reBody').innerHTML = '<tr><td class="re-loading" colspan="' +
      (visibleColumns().length + 1) + '"><span class="re-spinner"></span> Loading…</td></tr>';

    try {
      var res = await U.api(U.withParams(RE_URLS.list, Object.assign({
        page: state.page, page_size: state.pageSize,
      }, filterParams())));

      state.rows = res.data;
      state.meta = res.meta;

      renderHead();
      renderBody();

      var from = res.meta.count ? (res.meta.page - 1) * res.meta.page_size + 1 : 0;
      var to = Math.min(res.meta.page * res.meta.page_size, res.meta.count);
      U.$('reCount').textContent = res.meta.count
        ? 'Showing ' + from + '–' + to + ' of ' + U.int(res.meta.count) + ' properties'
        : 'No properties';
      U.$('rePagiInfo').textContent = res.meta.count
        ? 'Page ' + res.meta.page + ' of ' + res.meta.pages : '';

      U.pagination(U.$('rePagiBtns'), res.meta, function (p) {
        state.page = p;
        load();
        window.scrollTo({ top: 0, behavior: 'smooth' });
      });
    } catch (e) {
      U.$('reBody').innerHTML = '';
      U.$('reErrorText').textContent = U.errorMessage(e, 'Could not load properties.');
      err.hidden = false;
    }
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

  function select(name, values, value, placeholder) {
    return '<select class="re-select" name="' + name + '">' +
           U.optionsHtml(values, value, placeholder) + '</select>';
  }

  async function openForm(id, readOnly) {
    var host = U.$('reModalHost');
    var row = { };
    var attachments = [];

    if (id) {
      try {
        var res = await U.api(RE_URLS.detail.replace('/0/', '/' + id + '/'));
        row = res.data;
        attachments = res.data.attachment_list || [];
      } catch (e) {
        U.toast(U.errorMessage(e, 'Could not open that property.'), true);
        return;
      }
    }

    var title = !id ? 'Add Property'
              : (readOnly ? 'Property #' + id : 'Edit Property #' + id);

    host.innerHTML =
      '<div class="re-modal-back" id="reFormBack"><div class="re-modal">' +
      '<div class="re-modal-hdr"><i class="fas fa-city"></i><h3>' + U.esc(title) + '</h3>' +
      '<button class="re-modal-close" data-act="close"><i class="fas fa-times"></i></button></div>' +

      '<div class="re-modal-body"><form id="reForm"><div class="re-form-grid">' +
      field('Country', 'country', select('country', CONST.countries, row.country, 'Select a country'), true) +
      field('City', 'city', input('city', row.city), true) +
      field('Subsidiary / Legal Entity', 'subsidiary', input('subsidiary', row.subsidiary), false, true) +
      field('Property Type', 'property_type', select('property_type', CONST.property_types, row.property_type, 'Select a type'), true) +
      field('Landlord / Vendor', 'landlord_vendor', input('landlord_vendor', row.landlord_vendor), true) +
      field('Space / Area', 'space_area', input('space_area', row.space_area, 'number', 'step="0.01" min="0"')) +
      field('Unit', 'unit', select('unit', CONST.units, row.unit, '—')) +
      field('Lease End Date', 'lease_end_date', input('lease_end_date', row.lease_end_date, 'date'), true) +
      field('Monthly Rent', 'monthly_rent', input('monthly_rent', row.monthly_rent, 'number', 'step="0.01" min="0"')) +
      field('Currency', 'currency', select('currency', CONST.currencies, row.currency, '—')) +
      field('Payment Method', 'payment_method', select('payment_method', CONST.payment_methods, row.payment_method, '—')) +
      '</div></form>' +

      (id ? attachmentsBlock(attachments, readOnly) : '') +
      '</div>' +

      '<div class="re-modal-foot">' +
      (row.priority
        ? '<span class="re-foot-note">Lease status: ' + U.esc(row.priority) +
          ' · ' + (row.days_left < 0 ? Math.abs(row.days_left) + ' days ago'
                                     : row.days_left + ' days left') + '</span>'
        : '') +
      '<button class="re-btn" data-act="close">' + (readOnly ? 'Close' : 'Cancel') + '</button>' +
      (readOnly ? '' :
        '<button class="re-btn re-btn-primary" data-act="save">' +
        '<i class="fas fa-check"></i> Save</button>') +
      '</div></div></div>';

    if (readOnly) {
      host.querySelectorAll('#reForm input, #reForm select').forEach(function (el) {
        el.disabled = true;
      });
    }

    bindForm(id, readOnly);
  }

  function attachmentsBlock(list, readOnly) {
    return '<div style="margin-top:18px">' +
      '<span class="re-field-label">Documents</span>' +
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
                     'No documents attached.</span>') +
      '</div>' +
      (CAN.attach && !readOnly
        ? '<div style="margin-top:10px">' +
          '<input type="file" id="reAttachFile" accept=".pdf,.jpg,.jpeg,.png,.webp,.doc,.docx" hidden>' +
          '<button class="re-btn re-btn-sm" id="reAttachBtn">' +
          '<i class="fas fa-paperclip"></i> Attach lease agreement or document</button></div>'
        : '') +
      '</div>';
  }

  function bindForm(id, readOnly) {
    var host = U.$('reModalHost');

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

    if (readOnly || !id) { return; }

    var btn = U.$('reAttachBtn');
    if (btn) {
      var file = U.$('reAttachFile');
      btn.addEventListener('click', function () { file.click(); });
      file.addEventListener('change', async function () {
        if (!file.files.length) { return; }
        var form = new FormData();
        form.append('file', file.files[0]);
        btn.disabled = true;
        btn.innerHTML = '<span class="re-spinner"></span> Uploading…';
        try {
          await U.api(RE_URLS.attach.replace('/0/', '/' + id + '/'),
                      { method: 'POST', body: form });
          U.toast('Document attached');
          openForm(id, false);   // reopen so the list reflects the server
        } catch (e) {
          btn.disabled = false;
          btn.innerHTML = '<i class="fas fa-paperclip"></i> Attach lease agreement or document';
          U.toast(U.errorMessage(e, 'Could not attach that file.'), true);
        }
      });
    }

    host.querySelectorAll('[data-detach]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!window.confirm('Remove this document? This cannot be undone.')) { return; }
        try {
          await U.api(RE_URLS.detach.replace('/0/', '/' + b.dataset.detach + '/'),
                      { method: 'POST' });
          U.toast('Document removed');
          openForm(id, false);
        } catch (e) {
          U.toast(U.errorMessage(e, 'Could not remove that document.'), true);
        }
      });
    });
  }

  async function save(id, button) {
    var form = U.$('reForm');
    var payload = {};
    new FormData(form).forEach(function (v, k) { payload[k] = v; });

    form.querySelectorAll('[data-err]').forEach(function (el) { el.textContent = ''; });
    form.querySelectorAll('.is-invalid').forEach(function (el) {
      el.classList.remove('is-invalid');
    });

    button.disabled = true;
    button.innerHTML = '<span class="re-spinner"></span> Saving…';

    var url = id ? RE_URLS.update.replace('/0/', '/' + id + '/') : RE_URLS.create;

    try {
      await U.api(url, { method: 'POST', body: JSON.stringify(payload) });
      U.$('reModalHost').innerHTML = '';
      U.toast(id ? 'Property updated' : 'Property added');
      load();
    } catch (e) {
      button.disabled = false;
      button.innerHTML = '<i class="fas fa-check"></i> Save';

      var errors = U.fieldErrors(e);
      Object.keys(errors).forEach(function (name) {
        var slot = form.querySelector('[data-err="' + name + '"]');
        if (slot) { slot.textContent = errors[name]; }
        var input = form.querySelector('[name="' + name + '"]');
        if (input) { input.classList.add('is-invalid'); }
      });
      U.toast(U.errorMessage(e, 'Could not save.'), true);
    }
  }

  async function remove(id) {
    if (!window.confirm('Delete this property? This cannot be undone.')) { return; }
    try {
      await U.api(RE_URLS.remove.replace('/0/', '/' + id + '/'), { method: 'POST' });
      U.toast('Property deleted');
      load();
    } catch (e) {
      // A 409 here means invoices still reference it — the message explains
      // exactly that, so show it rather than a generic failure.
      U.toast(U.errorMessage(e, 'Could not delete that property.'), true);
    }
  }

  /* ── filters and controls ────────────────────────────────────────────── */

  function buildControls() {
    multi.country = U.multiSelect(U.$('fCountry'), 'All countries',
      CONST.countries, function (v) { state.country = v; state.page = 1; load(); });
    multi.type = U.multiSelect(U.$('fType'), 'All types',
      CONST.property_types, function (v) { state.property_type = v; state.page = 1; load(); });
    multi.currency = U.multiSelect(U.$('fCurrency'), 'All currencies',
      CONST.currencies, function (v) { state.currency = v; state.page = 1; load(); });
    multi.method = U.multiSelect(U.$('fMethod'), 'All methods',
      CONST.payment_methods, function (v) { state.payment_method = v; state.page = 1; load(); });

    // Column toggle holds the columns that ARE shown, so ticking a box shows a
    // column — the inverse would read backwards.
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

    U.$('reClearFilters').addEventListener('click', function () {
      state.search = '';
      state.country = []; state.property_type = [];
      state.currency = []; state.payment_method = [];
      U.$('fSearch').value = '';
      multi.country.set([]); multi.type.set([]);
      multi.currency.set([]); multi.method.set([]);
      state.page = 1;
      load();
      U.toast('Filters cleared');
    });
  }

  /* ── boot ────────────────────────────────────────────────────────────── */

  document.addEventListener('DOMContentLoaded', function () {
    buildControls();
    load();

    var add = U.$('reAdd');
    if (add) { add.addEventListener('click', function () { openForm(null, false); }); }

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
          title: 'Bulk Import — Real Estate Master',
          urls: { template: RE_URLS.template, upload: RE_URLS.upload,
                  confirm: RE_URLS.confirm },
          columns: [
            { key: 'country', header: 'Country' },
            { key: 'city', header: 'City' },
            { key: 'subsidiary', header: 'Subsidiary' },
            { key: 'property_type', header: 'Property Type' },
            { key: 'landlord_vendor', header: 'Landlord / Vendor' },
            { key: 'space_area', header: 'Area' },
            { key: 'unit', header: 'Unit' },
            { key: 'lease_end_date', header: 'Lease End' },
            { key: 'monthly_rent', header: 'Rent' },
            { key: 'currency', header: 'Currency' },
            { key: 'payment_method', header: 'Payment Method' },
          ],
          onDone: function () { state.page = 1; load(); },
        });
      });
    }
  });
})();
