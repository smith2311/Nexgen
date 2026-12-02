/* ═══════════════════════════════════════════════════════════════════════════
   epcg.js — EPCG License Application

   Port of docs/EPCG_Licence-App/EPCGLicenseApplication.aspx(.cs).

   The legacy page ran every grid through ASP.NET ViewState and did its
   recalculations with AutoPostBack round-trips:

     • btnAddNewRowMachineryDetails_Click → appended one row to EVERY grid
     • txtValues_TextChanged  → Additional Information C row maths + footer totals
     • changevalue            → Part II row maths + footer totals
     • gvAdditionalInfoC_DataBound / grvPart2_DataBound → footer totals

   All of that happens in the browser here; the whole screen is saved with a
   single POST (btnSave_Click).
═══════════════════════════════════════════════════════════════════════════ */

(function () {
  'use strict';

  /* ─── COLUMN SPECS ─────────────────────────────────────────────────────
     h = header text (verbatim from the ASPX), f = model field name,
     t = text | num | calc | date | month | select | textarea,
     tot = include in the footer total row.                               */

  const YES_NO = [
    { v: 'True', t: 'Yes' },
    { v: 'False', t: 'No' },
  ];

  const GRIDS = [
    {
      key: 'machinery',
      cols: [
        { f: 'description',       h: 'Description of Plant & Machinery', w: 240 },
        { f: 'hsn_code',          h: 'HSN Code',   w: 120 },
        { f: 'quantity',          h: 'Quantity',   t: 'num', w: 110 },
        { f: 'uom',               h: 'UOM',        w: 100 },
        { f: 'price_in_fc',       h: 'Price (FC)', t: 'num', w: 130 },
        { f: 'currency',          h: 'Currency',   w: 100 },
        { f: 'total_value_in_fc', h: 'Total (FC)', t: 'num', w: 140, tot: true },
      ],
    },
    {
      key: 'infoA',
      cols: [
        { f: 'description',          h: 'Description of Plant & Machinery', w: 220 },
        { f: 'application_function', h: 'Application/Function of each Plant & Machinery', w: 240 },
        { f: 'good_details',         h: 'Details of Finished Goods to be Produced', w: 240 },
        { f: 'good_hsn_code',        h: 'Good HSN Code', w: 130 },
        { f: 'goods_type',           h: 'Type Of Goods (RM/SFG/FG)', w: 150 },
        { f: 'installation_site',    h: 'Plant Location (Installation Site)', w: 220 },
        { f: 'production_purpose',   h: 'M/c. used for Production/R & D or Other Purpose', w: 230 },
      ],
    },
    {
      key: 'infoB',
      cols: [
        { f: 'producer',            h: 'The Goods to be produced by', t: 'select', w: 170,
          opts: [{ v: 'By Self', t: 'By Self' }, { v: 'Other Entity', t: 'Other Entity' }],
          ph: 'Select Producer' },
        { f: 'entity_name',         h: 'Entity Name', w: 200 },
        { f: 'ce_available',        h: 'Is CE Marketing available?', t: 'select', w: 170,
          opts: YES_NO, ph: 'Select CE Availability' },
        { f: 'availability',        h: 'When it will be available', w: 190 },
        { f: 'expected_month_year', h: 'Expected Month/Year of Export', t: 'month', w: 180 },
        { f: 'other_remarks',       h: 'Other Remarks', w: 220 },
      ],
    },
    {
      key: 'infoC',
      totals: true,
      cols: [
        { f: 'freight_percent',       h: 'Freight %',    t: 'num' },
        { f: 'insurance_percent',     h: 'Insurance %',  t: 'num' },
        { f: 'freight',               h: 'Freight',      t: 'calc', tot: true },
        { f: 'insurance',             h: 'Insurance',    t: 'calc', tot: true },
        { f: 'cif_value',             h: 'CIF Value',    t: 'calc', tot: true },
        { f: 'exchange_rate',         h: 'Exchange Rate', t: 'num' },
        { f: 'assessable_value',      h: 'Assessable Value as per BoE', t: 'calc', tot: true },
        { f: 'bcd_percent',           h: 'BCD %',        t: 'num' },
        { f: 'bcd_value',             h: 'BCD Value',    t: 'calc', tot: true },
        { f: 'sws_percent',           h: 'SWS %',        t: 'num' },
        { f: 'sws_value',             h: 'SWS Value',    t: 'calc', tot: true },
        { f: 'igst_percent',          h: 'IGST %',       t: 'num' },
        { f: 'igst_value',            h: 'IGST Value',   t: 'calc', tot: true },
        { f: 'duty_saved_inr',        h: 'Total Duty Saved as per EPCG Lic. In INR', t: 'calc', tot: true },
        { f: 'duty_saved_fc',         h: 'Total Duty Saved as per EPCG Lic. In FC',  t: 'calc', tot: true },
        { f: 'export_obligation_inr', h: 'Export Obligation in INR', t: 'calc', tot: true },
        { f: 'export_obligation_fc',  h: 'Export Obligation in FC',  t: 'calc', tot: true },
      ],
    },
    {
      key: 'part2',
      totals: true,
      cols: [
        { f: 'license_no',             h: 'EPCG License No.' },
        { f: 'license_date',           h: 'Date', t: 'date' },
        { f: 'bank_guarantee_no',      h: 'Bank Guarantee No.' },
        { f: 'bank_guarantee_date',    h: 'Bank Guarantee Date', t: 'date' },
        { f: 'bank_guarantee_amount',  h: 'Bank Guarantee Amount', t: 'num' },
        { f: 'supplier',               h: 'Name & Address of Supplier', w: 220 },
        { f: 'country',                h: 'Country' },
        { f: 'po_no',                  h: 'PO No.' },
        { f: 'po_date',                h: 'PO Date', t: 'date' },
        { f: 'value_fc',               h: 'Value in FC', t: 'num' },
        { f: 'description',            h: 'Description of Imported Goods (Machine)', w: 230 },
        { f: 'qty',                    h: 'Qty.', t: 'num' },
        { f: 'make',                   h: 'Make' },
        { f: 'application_function',   h: 'Application/ Function of each Plant & Machinery', w: 230 },
        { f: 'fg_details',             h: 'Details of Finished Goods to be Produced', w: 230 },
        { f: 'fg_hsn_code',            h: 'HSN Code of FG' },
        { f: 'duty_saved_inr',         h: 'Duty Saved as per EPCG Lic. (INR)', t: 'num' },
        { f: 'duty_saved_usd',         h: 'Duty Saved as per EPCG Lic. (USD)', t: 'num' },
        { f: 'export_obligation_inr',  h: 'Export Obligation as per Lic (INR)', t: 'num' },
        { f: 'export_obligation_fc',   h: 'Export Obligation as per Lic (FC)', t: 'num' },
        { f: 'inv_no',                 h: 'INV NO.' },
        { f: 'inv_date',               h: 'INV Date', t: 'date' },
        { f: 'boe_no',                 h: 'BoE No.' },
        { f: 'boe_date',               h: 'BoE Date', t: 'date' },
        { f: 'invoice_value_fc',       h: 'Invoice Value (FC)', t: 'num', tot: true },
        { f: 'freight',                h: 'Freight',   t: 'num', tot: true },
        { f: 'insurance',              h: 'Insurance', t: 'num', tot: true },
        { f: 'exchange_rate_boe',      h: 'Exchange Rate as per BoE', t: 'num' },
        { f: 'currency',               h: 'Currency' },
        { f: 'assessable_value_boe',   h: 'Assessable Value as per BoE', t: 'calc', tot: true },
        { f: 'bcd_percent',            h: 'BCD %',  t: 'num' },
        { f: 'bcd_value',              h: 'BCD Value',  t: 'calc', tot: true },
        { f: 'sws_percent',            h: 'SWS %',  t: 'num' },
        { f: 'sws_value',              h: 'SWS Value',  t: 'calc', tot: true },
        { f: 'igst_percent',           h: 'IGST %', t: 'num' },
        { f: 'igst_value',             h: 'IGST Value', t: 'calc', tot: true },
        { f: 'actual_duty_saved_inr',  h: 'Actual Duty Saved as per BoE (INR)', t: 'calc', tot: true },
        { f: 'actual_duty_saved_usd',  h: 'Actual Duty Saved as per BoE (USD)', t: 'calc', tot: true },
        { f: 'obligation_inr',         h: 'Export Obligation as per Lic (INR)', t: 'calc', tot: true },
        { f: 'obligation_usd',         h: 'Export Obligation as per Lic in USD', t: 'calc', tot: true },
        { f: 'installation_date',      h: 'Date of Installation', t: 'date' },
        { f: 'acceptance_date',        h: 'Date of Acceptance',   t: 'date' },
      ],
    },
    {
      key: 'part3',
      cols: [
        { f: 'license_no',              h: 'EPCG License No.' },
        { f: 'license_date',            h: 'Date', t: 'date' },
        { f: 'supplier',                h: 'Name & Address of Supplier', w: 220 },
        { f: 'imported_goods',          h: 'Description of Imported Goods (Machine)', w: 230 },
        { f: 'qty',                     h: 'Qty.', t: 'num' },
        { f: 'duty_saved_inr',          h: 'Duty Saved as per EPCG Lic. (INR)', t: 'num' },
        { f: 'duty_saved_usd',          h: 'Duty Saved as per EPCG Lic. (USD)', t: 'num' },
        { f: 'export_obligation_inr',   h: 'Export Obligation as per Lic (INR)', t: 'num' },
        { f: 'export_obligation_fc',    h: 'Export Obligation as per Lic (FC)', t: 'num' },
        { f: 'actual_duty_saved_inr',   h: 'Actual Duty Saved as per BoE (INR)', t: 'num' },
        { f: 'actual_duty_saved_usd',   h: 'Actual Duty Saved as per BoE (USD)', t: 'num' },
        { f: 'obligation_lic_inr',      h: 'Export Obligation as per Lic (INR)', t: 'num' },
        { f: 'obligation_lic_usd',      h: 'Export Obligation as per Lic in USD', t: 'num' },
        { f: 'goods_exported',          h: 'Description of Goods Exported (SB)', w: 220 },
        { f: 'hsn_code',                h: 'HSN Code' },
        { f: 'export_invoice_no',       h: 'Export Invoice No.' },
        { f: 'export_invoice_date',     h: 'Export Invoice Date', t: 'date' },
        { f: 'export_invoice_value',    h: 'Export Invoice Value', t: 'num' },
        { f: 'sb_no',                   h: 'SB No.' },
        { f: 'sb_date',                 h: 'SB Date', t: 'date' },
        { f: 'port_code',               h: 'Port Code' },
        { f: 'brc_no',                  h: 'BRC No.' },
        { f: 'brc_date',                h: 'BRC Date', t: 'date' },
        { f: 'export_proceeds',         h: 'Export Proceeds', t: 'num' },
        { f: 'currency',                h: 'Currency' },
        { f: 'difference_in_receipt',   h: 'Difference in Receipt', t: 'num' },
        { f: 'fob_value',               h: 'Export (FOB Value)', t: 'num' },
        { f: 'exchange_rate_fc',        h: 'Exchange Rate FC', t: 'num' },
        { f: 'exchange_rate_usd',       h: 'Exchange Rate in USD', t: 'num' },
        { f: 'eo_fob_fc',               h: 'EO (FOB in FC)', t: 'calc' },
        { f: 'eodc_submitted',          h: 'Whether EODC Submitted', t: 'select', opts: YES_NO,
          ph: 'Select Whether EODC Submitted', w: 170 },
        { f: 'eodc_submitted_date',     h: 'Date Of EODC Submitted', t: 'date' },
        { f: 'deficiency_memo',         h: 'Whether Deficiency Memo issued?', t: 'select', opts: YES_NO,
          ph: 'Select Deficiency Memo Issued', w: 170 },
        { f: 'deficiency_description',  h: 'Brief description of Deficiency', w: 220 },
        { f: 'reply_date',              h: 'Date Of Reply', t: 'date' },
        { f: 'eodc_issued_date',        h: 'Date of EODC issued', t: 'date' },
        { f: 'epcg_status',             h: 'Status of EPCG License' },
      ],
    },
    {
      key: 'part4',
      cols: [
        { f: 'license_no',              h: 'EPCG License No.' },
        { f: 'license_date',            h: 'Date', t: 'date' },
        { f: 'license_status',          h: 'Status of EPCG License' },
        { f: 'bank_name',               h: 'Name of Bank', w: 200 },
        { f: 'bg_no',                   h: 'Bank Guarantee No' },
        { f: 'bg_date',                 h: 'Bank Guarantee Date', t: 'date' },
        { f: 'bg_amount',               h: 'Bank Guarantee Amount', t: 'num' },
        { f: 'bg_closure_done',         h: 'Bank Guarantee Closure Application Done?', t: 'select',
          opts: [{ v: 'Yes', t: 'Yes' }, { v: 'No', t: 'No' }], ph: '-- Select --', w: 170 },
        { f: 'application_date',        h: 'Application Date', t: 'date' },
        { f: 'approval_date',           h: 'Approval Date', t: 'date' },
        { f: 'bg_bond_status',          h: 'BG/Bond Status' },
        { f: 'treasury_submitted_date', h: 'Submitted to Treasury Date', t: 'date' },
        { f: 'recipient_name',          h: 'Recipient Name', w: 200 },
      ],
    },
  ];

  const SPEC = {};
  GRIDS.forEach(function (g) { SPEC[g.key] = g; });

  /* ─── UTILS ────────────────────────────────────────────────────────── */
  function g(id) { return document.getElementById(id); }
  function qsa(sel, ctx) { return [].slice.call((ctx || document).querySelectorAll(sel)); }

  function num(value) {                       // GetDouble() — blank/NaN → 0.000
    var n = parseFloat(String(value == null ? '' : value).replace(/,/g, ''));
    return isNaN(n) ? 0 : n;
  }
  function fixed(n) {                         // SetText() — ToString("0.00")
    return (isFinite(n) && n !== 0) ? n.toFixed(2) : '';
  }
  function n2(n) {                            // footer labels — ToString("N2")
    return (isFinite(n) ? n : 0).toLocaleString('en-IN', {
      minimumFractionDigits: 2, maximumFractionDigits: 2,
    });
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  /* ─── TOAST (replaces the SweetAlert showSuccess/showError calls) ──── */
  function toast(msg, type) {
    var el = g('lmToast');
    if (!el) { window.alert(msg); return; }
    el.className = 'lm-toast ' + (type || 'success');
    el.querySelector('.toast-msg').textContent = msg;
    el.querySelector('i').className =
      type === 'error' ? 'fas fa-times-circle'
        : type === 'warning' ? 'fas fa-exclamation-triangle'
          : 'fas fa-check-circle';
    el.classList.add('show');
    clearTimeout(el._t);
    el._t = setTimeout(function () { el.classList.remove('show'); }, 3600);
  }

  /* ─── CELL ACCESS ──────────────────────────────────────────────────── */
  function tbody(key) { return g('body-' + key); }

  function rows(key) { return qsa('tr', tbody(key)); }

  function cell(key, rowIdx, field) {
    var tr = rows(key)[rowIdx];
    return tr ? tr.querySelector('[data-field="' + field + '"]') : null;
  }
  function getVal(key, rowIdx, field) {
    var el = cell(key, rowIdx, field);
    return el ? el.value : '';
  }
  function setVal(key, rowIdx, field, value) {
    var el = cell(key, rowIdx, field);
    if (el) el.value = value;
  }

  /* ─── RENDER ───────────────────────────────────────────────────────── */
  function cellHtml(col, value) {
    var style = col.w ? ' style="min-width:' + col.w + 'px"' : '';
    var attrs = ' data-field="' + col.f + '"' + style;

    if (col.t === 'select') {
      var html = '<select class="form-select epcg-cell"' + attrs + '>';
      html += '<option value="">' + esc(col.ph || '-- Select --') + '</option>';
      (col.opts || []).forEach(function (o) {
        html += '<option value="' + esc(o.v) + '"' + (String(value) === o.v ? ' selected' : '') +
          '>' + esc(o.t) + '</option>';
      });
      return html + '</select>';
    }
    if (col.t === 'calc') {
      return '<input type="text" class="form-input epcg-cell epcg-calc" readonly tabindex="-1"' +
        attrs + ' value="' + esc(value) + '">';
    }
    var type = col.t === 'date' ? 'date' : col.t === 'month' ? 'month' : col.t === 'num' ? 'number' : 'text';
    var step = col.t === 'num' ? ' step="any"' : '';
    return '<input type="' + type + '" class="form-input epcg-cell' +
      (col.t === 'num' ? ' epcg-num' : '') + '"' + attrs + step + ' value="' + esc(value) + '">';
  }

  function rowHtml(spec, data) {
    var html = '<tr><td class="epcg-sr"></td>';
    spec.cols.forEach(function (col) {
      html += '<td>' + cellHtml(col, (data || {})[col.f] || '') + '</td>';
    });
    html += '<td class="epcg-rowact">' +
      '<button type="button" class="tbl-btn del" data-remove title="Remove row">' +
      '<i class="fas fa-trash-can"></i></button></td>';
    return html + '</tr>';
  }

  function buildGrid(spec, data) {
    var head = '<tr><th class="epcg-sr">Sr. No.</th>';
    spec.cols.forEach(function (col) {
      head += '<th' + (col.w ? ' style="min-width:' + col.w + 'px"' : '') + '>' + esc(col.h) + '</th>';
    });
    head += '<th class="epcg-rowact"></th></tr>';
    g('head-' + spec.key).innerHTML = head;

    tbody(spec.key).innerHTML = (data && data.length ? data : [{}])
      .map(function (r) { return rowHtml(spec, r); }).join('');

    if (spec.totals) {
      var foot = '<tr><td class="epcg-sr">Total</td>';
      spec.cols.forEach(function (col) {
        foot += '<td>' + (col.tot ? '<span class="epcg-total" data-total="' + col.f + '">0.00</span>' : '') + '</td>';
      });
      g('foot-' + spec.key).innerHTML = foot + '<td class="epcg-rowact"></td></tr>';
    }
  }

  function renumber(key) {
    rows(key).forEach(function (tr, i) {
      tr.querySelector('.epcg-sr').textContent = i + 1;
    });
    if (key === 'machinery' && g('statRows')) {
      g('statRows').textContent = rows(key).length;
    }
  }

  /* ─── CALCULATIONS ─────────────────────────────────────────────────── */

  /* Capital Goods: Total (FC) = Quantity × Price (FC). */
  function calcMachinery() {
    rows('machinery').forEach(function (tr, i) {
      var qty = num(getVal('machinery', i, 'quantity'));
      var price = num(getVal('machinery', i, 'price_in_fc'));
      if (qty && price) setVal('machinery', i, 'total_value_in_fc', fixed(qty * price));
    });
  }

  /* Base FC value behind Additional Information C row i — the legacy code had a
     hard-coded `double baseCIF = 1000;` placeholder ("can come from DB, user, or
     hidden field"); the EPCG_Record_Sheet works off the goods value of the same
     row, which is what is used here. */
  function baseValue(i) {
    var total = num(getVal('machinery', i, 'total_value_in_fc'));
    if (total) return total;
    var qty = num(getVal('machinery', i, 'quantity'));
    var price = num(getVal('machinery', i, 'price_in_fc'));
    return qty && price ? qty * price : price;
  }

  /* txtValues_TextChanged */
  function calcInfoC() {
    rows('infoC').forEach(function (tr, i) {
      var base = baseValue(i);
      var freightPct = num(getVal('infoC', i, 'freight_percent'));
      var insurancePct = num(getVal('infoC', i, 'insurance_percent'));
      var rate = num(getVal('infoC', i, 'exchange_rate'));
      var bcdPct = num(getVal('infoC', i, 'bcd_percent'));
      var swsPct = num(getVal('infoC', i, 'sws_percent'));
      var igstPct = num(getVal('infoC', i, 'igst_percent'));

      var freight = base * freightPct / 100;
      var insurance = base * insurancePct / 100;
      var cif = base + freight + insurance;
      var assessable = cif * rate;
      var bcd = assessable * bcdPct / 100;
      var sws = bcd * swsPct / 100;
      var igst = (assessable + bcd + sws) * igstPct / 100;
      var dutyInr = bcd + sws + igst;
      var dutyFc = rate ? dutyInr / rate : 0;
      var eoInr = dutyInr * 6;
      var eoFc = rate ? eoInr / rate : 0;

      setVal('infoC', i, 'freight', fixed(freight));
      setVal('infoC', i, 'insurance', fixed(insurance));
      setVal('infoC', i, 'cif_value', fixed(cif));
      setVal('infoC', i, 'assessable_value', fixed(assessable));
      setVal('infoC', i, 'bcd_value', fixed(bcd));
      setVal('infoC', i, 'sws_value', fixed(sws));
      setVal('infoC', i, 'igst_value', fixed(igst));
      setVal('infoC', i, 'duty_saved_inr', fixed(dutyInr));
      setVal('infoC', i, 'duty_saved_fc', fixed(dutyFc));
      setVal('infoC', i, 'export_obligation_inr', fixed(eoInr));
      setVal('infoC', i, 'export_obligation_fc', fixed(eoFc));
    });
    calcTotals('infoC');
  }

  /* changevalue */
  function calcPart2() {
    rows('part2').forEach(function (tr, i) {
      var invoice = num(getVal('part2', i, 'invoice_value_fc'));
      var freight = num(getVal('part2', i, 'freight'));
      var insurance = num(getVal('part2', i, 'insurance'));
      var rate = num(getVal('part2', i, 'exchange_rate_boe'));
      var bcdPct = num(getVal('part2', i, 'bcd_percent'));
      var swsPct = num(getVal('part2', i, 'sws_percent'));
      var igstPct = num(getVal('part2', i, 'igst_percent'));

      var assessable = (invoice + freight + insurance) * rate;
      var bcd = assessable * bcdPct / 100;
      var sws = bcd * swsPct / 100;
      var igst = (assessable + bcd + sws) * igstPct / 100;
      var actualInr = bcd + sws + igst;
      var actualUsd = rate ? actualInr / rate : 0;
      var eoInr = actualInr * 6;
      var eoUsd = rate ? eoInr / rate : 0;

      setVal('part2', i, 'assessable_value_boe', fixed(assessable));
      setVal('part2', i, 'bcd_value', fixed(bcd));
      setVal('part2', i, 'sws_value', fixed(sws));
      setVal('part2', i, 'igst_value', fixed(igst));
      setVal('part2', i, 'actual_duty_saved_inr', fixed(actualInr));
      setVal('part2', i, 'actual_duty_saved_usd', fixed(actualUsd));
      setVal('part2', i, 'obligation_inr', fixed(eoInr));
      setVal('part2', i, 'obligation_usd', fixed(eoUsd));
    });
    calcTotals('part2');
  }

  /* Part III — the legacy "EO (FOB in FC)" cell was disabled with no formula
     behind it; it is filled here from the FOB value and the FC exchange rate. */
  function calcPart3() {
    rows('part3').forEach(function (tr, i) {
      var fob = num(getVal('part3', i, 'fob_value'));
      var rate = num(getVal('part3', i, 'exchange_rate_fc'));
      setVal('part3', i, 'eo_fob_fc', rate ? fixed(fob / rate) : '');
    });
  }

  /* CalculateFooterTotals / CalculateFooterTotalsPart2 */
  function calcTotals(key) {
    var spec = SPEC[key];
    var foot = g('foot-' + key);
    if (!spec.totals || !foot) return;
    spec.cols.filter(function (c) { return c.tot; }).forEach(function (col) {
      var sum = 0;
      rows(key).forEach(function (tr, i) { sum += num(getVal(key, i, col.f)); });
      var label = foot.querySelector('[data-total="' + col.f + '"]');
      if (label) label.textContent = n2(sum);
    });
  }

  function recalcAll() {
    calcMachinery();
    calcInfoC();
    calcPart2();
    calcPart3();
    calcTotals('machinery');
  }

  /* ─── ROW ACTIONS ──────────────────────────────────────────────────── */

  /* btnAddNewRowMachineryDetails_Click — one row appended to every grid, so
     row i of each grid keeps describing the same machine. */
  function addRowAll() {
    GRIDS.forEach(function (spec) {
      tbody(spec.key).insertAdjacentHTML('beforeend', rowHtml(spec, {}));
      renumber(spec.key);
    });
    recalcAll();
  }

  function removeRow(key, tr) {
    if (rows(key).length <= 1) {
      qsa('.epcg-cell', tr).forEach(function (el) { el.value = ''; });
    } else {
      tr.remove();
    }
    renumber(key);
    recalcAll();
  }

  /* ─── SERIALISE + SAVE (btnSave_Click) ─────────────────────────────── */
  function collect() {
    var header = {};
    qsa('[data-header]').forEach(function (el) { header[el.dataset.header] = el.value; });

    var grids = {};
    GRIDS.forEach(function (spec) {
      grids[spec.key] = rows(spec.key).map(function (tr) {
        var row = {};
        spec.cols.forEach(function (col) {
          var el = tr.querySelector('[data-field="' + col.f + '"]');
          row[col.f] = el ? el.value.trim() : '';
        });
        return row;
      });
    });
    return { header: header, grids: grids };
  }

  function save() {
    var btn = g('btnSave');
    var payload = collect();

    if (!payload.header.indent_no) {
      toast('Indent No is required.', 'error');
      var indent = document.querySelector('[data-header="indent_no"]');
      if (indent) indent.focus();
      return;
    }

    btn.disabled = true;
    var original = btn.innerHTML;
    btn.innerHTML = '<i class="fas fa-circle-notch fa-spin"></i> Saving…';

    fetch(window.EPCG_CONFIG.saveUrl, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': window.EPCG_CONFIG.csrfToken,
        'X-Requested-With': 'XMLHttpRequest',
      },
      body: JSON.stringify(payload),
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
      .then(function (res) {
        btn.disabled = false;
        btn.innerHTML = original;
        if (!res.ok || !res.data.ok) {
          toast(res.data.message || 'Save failed.', 'error');
          return;
        }
        toast(res.data.message, 'success');
        if (!window.EPCG_CONFIG.applicationId) {
          setTimeout(function () { window.location.href = res.data.url; }, 900);
        }
      })
      .catch(function (err) {
        btn.disabled = false;
        btn.innerHTML = original;
        toast(err.message || 'Save failed.', 'error');
      });
  }

  /* ─── INIT ─────────────────────────────────────────────────────────── */
  document.addEventListener('DOMContentLoaded', function () {
    var seed = JSON.parse(g('epcg-grids').textContent);

    GRIDS.forEach(function (spec) {
      buildGrid(spec, seed[spec.key]);
      renumber(spec.key);

      var wrap = g('grid-' + spec.key);
      wrap.addEventListener('input', function (e) {
        if (!e.target.classList.contains('epcg-cell')) return;
        if (spec.key === 'machinery') { calcMachinery(); calcTotals('machinery'); calcInfoC(); }
        else if (spec.key === 'infoC') calcInfoC();
        else if (spec.key === 'part2') calcPart2();
        else if (spec.key === 'part3') calcPart3();
      });
      wrap.addEventListener('change', function (e) {
        if (e.target.classList.contains('epcg-cell')) calcTotals(spec.key);
      });
      wrap.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-remove]');
        if (btn) removeRow(spec.key, btn.closest('tr'));
      });
    });

    recalcAll();

    qsa('[data-add-row]').forEach(function (btn) { btn.addEventListener('click', addRowAll); });
    g('btnSave').addEventListener('click', save);
  });
})();
