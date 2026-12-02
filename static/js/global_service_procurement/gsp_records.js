/* ═══════════════════════════════════════════════════════════════════════
   gsp_records.js — the Domestic and Subsidiaries Purchase registers.

   One script, two screens, three roles' worth of behaviour:

     Admin, Domestic          every column editable, upload tabs, export
     Admin, Subsidiaries      as above
     Buyer, Domestic          only their own rows; every column editable
                              through the row's Edit button; no upload,
                              add or delete

   Which of those applies is not decided here. The server decides it — the
   rows endpoint returns only what the caller may see and names the fields
   they may write, and the save endpoint refuses anything outside that list.
   This file reads GSP_GRID.editableFields to draw the right affordance; if it
   drew the wrong one, the save would still be refused.

   EDITING MODEL
   Two shapes, because the two jobs are different.

   A Coll. No. User has one editable column across many rows — reassigning a
   batch of records — so that column is an input from the start, edits are
   held locally, and one Submit sends them all.

   An admin correcting a register is doing the opposite: one row, several
   fields, needing to see the row whole. That is the shared edit modal (the
   same lmodal- component the Logistics Performance masters use), opened from
   an Edit button on the row and saved on its own. That action column takes
   the frozen slot, so Edit is still reachable at column 30.

   Both post to the same endpoint, in the same shape, and it re-checks the
   field allow-list and the row scope either way.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  if (typeof GSP_GRID === 'undefined') return;

  const U = window.GSUtil;
  const cfg = GSP_GRID;
  const $ = (id) => document.getElementById(id);

  const editable = new Set(cfg.canEdit ? cfg.editableFields : []);

  // Who gets the Edit button: anyone who may write and is not already
  // editing in the grid. A Coll. No. User's single always-on column is its
  // own flow and is left exactly as it was.
  const hasRowActions = cfg.canEdit && !cfg.alwaysEdit && Boolean(cfg.saveUrl);

  // Adding a row is an administrator's action; the server says so too, so a
  // button drawn here in error would still be refused there.
  const canCreate = Boolean(cfg.canCreate && cfg.createUrl);

  // The one card serves Add and Edit, so it is built when either is available.
  const hasRecordModal = hasRowActions || canCreate;

  // Subsidiaries only: supporting documents on the Add/Edit card, the PR
  // Tracker Assign screen's picker — several files, a preview of each before
  // it is sent, and the stored ones listed with preview, download and remove.
  const hasAttachments = Boolean(cfg.attachments && cfg.attachUrl);

  // Removing a record is an administrator's action, like adding one. The
  // endpoint says so too, so a tick column drawn here in error would still
  // delete nothing.
  const canDelete = Boolean(cfg.canDelete && cfg.bulkDeleteUrl);

  // Subsidiaries: Documents and Edit sit at the END of each row (frozen to
  // the right edge, so they are still in reach while the columns scroll),
  // and the page can switch between the table and a card per record.
  const rowTail = Boolean(cfg.rowTail);
  const hasDocsColumn = rowTail && hasAttachments;
  const canCards = Boolean(cfg.cardView);

  /* ── the frozen leading columns ──────────────────────────────────────
     Three things sit to the left of the register itself, and all of them
     have to stay put while thirty-five columns scroll past: the tick box,
     the row number, and the Edit button.

     Which of them exist depends on the role, so the sticky offsets are
     computed from this list rather than written into the stylesheet. Hard-
     coding "left: 84px" in CSS would silently leave a gap the moment a role
     turned one of them off.
  ──────────────────────────────────────────────────────────────────── */

  // The lease lifecycle stages (PO → Invoice → Delivery → Payment), in order.
  const STAGES = (cfg.lease && cfg.stages) || [];

  const LEAD = []
    .concat(canDelete ? [{ key: 'sel', width: 40 }] : [])
    // The row number is what people read out to each other — "row 14 is
    // wrong". The purchase registers turn it off: Subsidiaries carries its
    // own Sr No., and two numbers side by side were read as one.
    .concat(cfg.rowNumbers !== false ? [{ key: 'idx', width: 54 }] : [])
    // ORIX and MIZZO: how far each lease has got, frozen beside the row
    // number so it stays readable while the dates scroll past.
    .concat(STAGES.length ? [{ key: 'stage', width: 158 }] : [])
    .concat(hasRowActions && !rowTail
      ? [{ key: 'act', width: cfg.attachments ? 112 : 84 }] : []);

  const LEAD_LEFT = {};
  LEAD.reduce((x, column) => {
    LEAD_LEFT[column.key] = x;
    return x + column.width;
  }, 0);

  // Only the rightmost frozen column draws the divider against the scrolling
  // register; a shadow under each of them would read as three columns of
  // rules rather than one frozen group.
  const LEAD_EDGE = LEAD.length ? LEAD[LEAD.length - 1].key : null;

  // The trailing frozen columns (rowTail): Documents, then Edit, pinned to
  // the right edge. Offsets are counted from the right, last column first.
  const TAIL = !rowTail ? [] : []
    .concat(hasDocsColumn ? [{ key: 'docs', width: 92 }] : [])
    .concat(hasRowActions ? [{ key: 'act', width: 72 }] : []);

  const TAIL_RIGHT = {};
  TAIL.slice().reverse().reduce((x, column) => {
    TAIL_RIGHT[column.key] = x;
    return x + column.width;
  }, 0);
  const TAIL_EDGE = TAIL.length ? TAIL[0].key : null;

  function tailCell(tag, key, inner, extra) {
    const column = TAIL.find((c) => c.key === key);
    return '<' + tag + ' class="gsp-sticky-r gsp-tail gsp-tail-' + key
      + (key === TAIL_EDGE ? ' gsp-tail-edge' : '')
      + (extra ? ' ' + extra : '') + '" style="right:' + TAIL_RIGHT[key]
      + 'px;width:' + column.width + 'px;min-width:' + column.width + 'px">'
      + inner + '</' + tag + '>';
  }

  /** The class and inline offset for one frozen leading cell. */
  function leadCell(tag, key, inner, extra) {
    const column = LEAD.find((c) => c.key === key);
    return '<' + tag + ' class="gsp-sticky gsp-lead gsp-lead-' + key
      + (key === LEAD_EDGE ? ' gsp-lead-edge' : '')
      + (extra ? ' ' + extra : '') + '" style="left:' + LEAD_LEFT[key]
      + 'px;width:' + column.width + 'px;min-width:' + column.width + 'px">'
      + inner + '</' + tag + '>';
  }

  // Only the columns this user may write, in sheet order — the modal's form.
  // The same list serves both jobs: only an administrator may add a record,
  // and an administrator may write every column, so there is nothing an Add
  // form would need that an Edit form withholds.
  //
  // A ``computed`` column (Subsidiaries' INR and saving figures) is on the
  // card too, read-only, worked out live from the fields above it — so the
  // user sees what will be stored before they save.
  const editColumns = cfg.columns.filter((c) =>
    editable.has(c.field) || (c.computed && cfg.canEdit));
  const isComputed = (column) => Boolean(column.computed);

  /* ── the Coll. No. master ────────────────────────────────────────────
     Coll. No. is not free text. It is the row-level access key: a row
     carrying a code nobody holds is a row nobody can see, which is why the
     upload refuses one. The same rule belongs where the value is typed, so
     this column is a dropdown of the User Master rather than a text box — in
     the admin's Add/Edit card and in the Coll. No. User's grid alike — and
     each option reads "HKP — Hetal Keyur Patel" rather than "HKP".

     Blank on Subsidiaries, which has no such column; everything below falls
     back to a plain input when it is.
  ───────────────────────────────────────────────────────────────────── */

  const collField = cfg.collField || '';
  // Turned off if the master cannot be fetched: a dropdown that has lost its
  // options must not become a column nobody can edit, so the text box comes
  // back instead.
  let collSelect = Boolean(collField && cfg.collOptionsUrl
                           && editable.has(collField));
  let collOptions = [];

  /** Is this exact spelling one of the master's own? */
  function collExact(value) {
    return collOptions.some((o) => o.value === value);
  }

  /** The master row for a code, ignoring case — "hkp" finds "HKP". */
  function collMatch(value) {
    const needle = String(value || '').trim().toUpperCase();
    return collOptions.find((o) => o.value.toUpperCase() === needle) || null;
  }

  /**
   * The <option> list for one cell, with `current` selected.
   *
   * The stored value is always offered back verbatim when the master does not
   * spell it exactly that way — as itself, so opening a row never silently
   * rewrites its Coll. No. and never reports a change nobody made. Which of
   * the two reasons it differs for decides what the option says:
   *
   *   "hkp"  the master holds HKP    -> "hkp — Hetal Keyur Patel"
   *   "XYZ"  nobody holds it at all  -> "XYZ — not in the Coll. No. master"
   *
   * The second is the state the upload now rejects; a row that predates the
   * rule keeps it visibly, rather than being quietly emptied.
   */
  function collOptionsHtml(current) {
    const value = current === null || current === undefined ? '' : String(current);
    let html = '<option value="">— none —</option>';

    if (value && !collExact(value)) {
      const match = collMatch(value);
      const note = match ? (match.name || match.value)
                         : 'not in the User Master';
      html += '<option value="' + U.esc(value) + '" selected>'
        + U.esc(value) + ' — ' + U.esc(note) + '</option>';
    }

    html += collOptions.map((o) =>
      '<option value="' + U.esc(o.value) + '"'
      + (o.value === value ? ' selected' : '') + '>'
      + U.esc(o.label) + '</option>').join('');

    return html;
  }

  function loadCollOptions() {
    if (!collSelect) return Promise.resolve();
    return U.api(cfg.collOptionsUrl)
      .then((data) => { collOptions = (data && data.results) || []; })
      .catch(() => {
        // Fall back to the text box rather than to an unusable dropdown.
        collSelect = false;
        collOptions = [];
      })
      .then(() => {
        // The form was built, and the first page may have been drawn, before
        // the master arrived; both are redrawn now that it has.
        if (hasRecordModal) buildEditForm();
        if (state.rows.length) renderBody();
      });
  }

  const state = {
    page: 1,
    pageSize: 50,
    search: '',
    ordering: '',
    filters: {},
    count: 0,
    rows: [],
    // id -> { field: value } — every unsaved change on the page.
    dirty: {},
    // Ticked rows, as id strings. Deliberately NOT cleared when the page
    // changes: ticking four rows on page 1 and three on page 2 and deleting
    // all seven is the whole point of a tick column, and the selection bar
    // says the running total out loud so nothing is deleted unseen.
    selected: new Set(),
  };

  /* ── the header row ─────────────────────────────────────────────────── */

  /** Data columns plus the frozen leading ones, for a colspan. */
  function colCount() {
    return cfg.columns.length + LEAD.length + TAIL.length;
  }

  function renderHead() {
    // The leading columns take the frozen slots: an Edit button that scrolls
    // away at column 30 is an Edit button nobody uses, and a tick box you
    // cannot see is a selection you cannot trust.
    const lead = LEAD.map((column) => {
      if (column.key === 'sel') {
        return leadCell('th', 'sel',
          '<input type="checkbox" id="gspSelectAll" class="gsp-chk"'
          + ' title="Select every row on this page">');
      }
      if (column.key === 'idx') {
        return leadCell('th', 'idx', '#', 'gs-cell-num');
      }
      if (column.key === 'stage') {
        return leadCell('th', 'stage', 'Stage');
      }
      return leadCell('th', 'act', 'Edit');
    }).join('');

    const cells = cfg.columns.map((column) => {
      const classes = ['gs-sortable'];
      if (GSP.alignClass(column)) classes.push(GSP.alignClass(column));

      const sorted = state.ordering === column.field
        || state.ordering === '-' + column.field;
      if (sorted) classes.push('gs-sorted');
      const arrow = state.ordering === '-' + column.field ? '▼' : '▲';

      // A padlock on the columns this user cannot write, so "why can I not
      // type here" is answered in the header rather than by clicking — or a
      // calculator on the ones nobody writes, because they are worked out.
      const lock = column.computed
        ? ' <i class="fas fa-calculator gsp-lock-hint" title="Calculated automatically"></i>'
        : cfg.canEdit && !editable.has(column.field)
          ? ' <i class="fas fa-lock gsp-lock-hint" title="Read-only"></i>' : '';

      return '<th class="' + classes.join(' ') + '" data-field="'
        + U.esc(column.field) + '">' + U.esc(column.header) + lock
        + '<span class="gs-sort-ind">' + (sorted ? arrow : '↕') + '</span></th>';
    }).join('');

    const tail = TAIL.map((column) =>
      tailCell('th', column.key,
               column.key === 'docs' ? 'Documents' : 'Edit')).join('');

    $('gspTblHead').innerHTML = '<tr>' + lead + cells + tail + '</tr>';

    $('gspTblHead').querySelectorAll('th[data-field]').forEach((th) => {
      th.addEventListener('click', () => {
        const field = th.dataset.field;
        setOrdering(state.ordering === field ? '-' + field : field);
      });
    });
  }

  /* ── sorting ─────────────────────────────────────────────────────────
     A header click and the Sort control set the same ordering, so either
     one shows what the other chose — and the cards, which have no headers,
     can still be sorted by Sr No., PO Date or anything else. */

  function setOrdering(ordering) {
    state.ordering = ordering;
    state.page = 1;
    syncSortControl();
    load();
  }

  function syncSortControl() {
    const select = $('gspSortField');
    const dir = $('gspSortDir');
    if (!select || !dir) return;
    const desc = state.ordering.startsWith('-');
    select.value = desc ? state.ordering.slice(1) : state.ordering;
    dir.hidden = !state.ordering;
    dir.innerHTML = desc
      ? '<i class="fas fa-arrow-down-wide-short"></i> <span>Desc</span>'
      : '<i class="fas fa-arrow-up-short-wide"></i> <span>Asc</span>';
    dir.title = desc ? 'Descending — click for ascending'
                     : 'Ascending — click for descending';
  }

  function wireSortControl() {
    const select = $('gspSortField');
    const dir = $('gspSortDir');
    if (!select || !dir) return;
    select.insertAdjacentHTML('beforeend', cfg.columns.map((c) =>
      '<option value="' + U.esc(c.field) + '">' + U.esc(c.header)
      + '</option>').join(''));
    select.addEventListener('change', () => {
      // Numbers and dates read best largest / newest first; text A – Z.
      const field = select.value;
      const column = COLUMN[field];
      const desc = column && ['decimal', 'date'].includes(column.type);
      setOrdering(field ? (desc ? '-' : '') + field : '');
    });
    dir.addEventListener('click', () => {
      if (!state.ordering) return;
      setOrdering(state.ordering.startsWith('-')
        ? state.ordering.slice(1) : '-' + state.ordering);
    });
    syncSortControl();
  }

  /* ── one row ────────────────────────────────────────────────────────── */

  /** The value to show: the pending edit if there is one, else the stored
      value. Without this, re-rendering a page (a sort, say) would silently
      discard edits the user can still see in the Submit bar. */
  function currentValue(row, field) {
    const pending = state.dirty[row.id];
    if (pending && Object.prototype.hasOwnProperty.call(pending, field)) {
      return pending[field];
    }
    return row[field];
  }

  function inputType(column) {
    if (column.type === 'date') return 'date';
    if (column.type === 'decimal' || column.type === 'int') return 'number';
    return 'text';
  }

  function inputHtml(row, column) {
    const value = currentValue(row, column.field);
    const dirty = state.dirty[row.id]
      && Object.prototype.hasOwnProperty.call(state.dirty[row.id], column.field);
    const flag = dirty ? ' gsp-dirty' : '';
    const bind = ' data-id="' + row.id + '" data-field="'
      + U.esc(column.field) + '"';

    if (collSelect && column.field === collField) {
      return '<select class="gsp-edit-input gsp-coll-select' + flag + '"'
        + bind + '>' + collOptionsHtml(value) + '</select>';
    }

    return '<input class="gsp-edit-input' + flag
      + '" type="' + inputType(column) + '"'
      + (column.type === 'decimal' ? ' step="any"' : '')
      + bind
      + ' value="' + U.esc(value === null || value === undefined ? '' : value)
      + '">';
  }

  function cellHtml(row, column) {
    const classes = [];
    const align = GSP.alignClass(column);
    if (align) classes.push(align);

    const canWrite = editable.has(column.field);
    if (column.computed) classes.push('gsp-cell-calc');
    else if (cfg.canEdit && !canWrite) classes.push('gsp-cell-locked');

    const inner = canWrite && cfg.alwaysEdit
      ? inputHtml(row, column)
      : GSP.cell(column, currentValue(row, column.field));

    return '<td class="' + classes.join(' ') + '">' + inner + '</td>';
  }

  /* ── the lease Stage column ── */

  // Date-shaped, the way the dashboard's lifecycle strip reads these cells:
  // MIZZO keeps them as text, and "Pending" or a blank is a stage not yet
  // reached.
  const DATE_LIKE = /\d{1,4}[.\-\/]\d{1,2}[.\-\/]\d{1,4}/;
  const STAGE_TONES = ['po', 'inv', 'del'];

  function stageReached(value) {
    return value !== null && value !== undefined && DATE_LIKE.test(String(value));
  }

  /** The furthest stage this lease has reached, as a pill, with every
      stage's date on the title. */
  function stagePill(row) {
    let last = -1;
    STAGES.forEach((stage, i) => {
      if (stageReached(currentValue(row, stage.field))) last = i;
    });
    const tone = last < 0 ? 'none'
      : last === STAGES.length - 1 ? 'done' : (STAGE_TONES[last] || 'po');
    const label = last < 0 ? 'Not started' : STAGES[last].label;
    const title = STAGES.map((stage) => {
      const value = currentValue(row, stage.field);
      return stage.label + ': ' + (value === null || value === undefined
        || value === '' ? '—' : value);
    }).join('\n');
    return '<span class="gsp-stage-pill gsp-sp-' + tone + '" title="'
      + U.esc(title) + '"><span class="gsp-sp-label">' + U.esc(label)
      + '</span></span>';
  }

  function renderBody() {
    const body = $('gspTblBody');
    if (!state.rows.length) {
      body.innerHTML = '<tr><td class="gs-empty" colspan="' + colCount()
        + '"><i class="fas fa-inbox"></i>'
        + (cfg.emptyMessage || 'No records found.') + '</td></tr>';
      return;
    }

    // The number people read out loud. It counts from the top of the whole
    // filtered set, not from the top of the page, so "row 112" means the same
    // thing to two people looking at different pages.
    const firstIndex = (state.page - 1) * state.pageSize + 1;

    body.innerHTML = state.rows.map((row, offset) => {
      const id = String(row.id);
      const isDirty = Boolean(state.dirty[row.id]);
      const picked = state.selected.has(id);

      const lead = LEAD.map((column) => {
        if (column.key === 'sel') {
          return leadCell('td', 'sel',
            '<input type="checkbox" class="gsp-chk gsp-row-chk" data-pick="'
            + id + '"' + (picked ? ' checked' : '') + '>');
        }
        if (column.key === 'idx') {
          return leadCell('td', 'idx',
            '<span class="gsp-row-idx">' + (firstIndex + offset) + '</span>',
            'gs-cell-num');
        }
        if (column.key === 'stage') {
          return leadCell('td', 'stage', stagePill(row));
        }
        const files = (row.attachments || []).length;
        return leadCell('td', 'act',
          '<button type="button" class="gsp-row-edit" data-edit="' + id
          + '" title="Edit this record'
          + (files ? ' — ' + files + ' attachment' + (files === 1 ? '' : 's') : '') + '">'
          + '<i class="fas fa-pencil-alt"></i> Edit'
          + (files ? ' <span class="gsp-row-clip"><i class="fas fa-paperclip"></i>'
                     + files + '</span>' : '')
          + '</button>');
      }).join('');

      const tail = TAIL.map((column) => tailCell('td', column.key,
        column.key === 'docs' ? docsButton(row) : editButton(id))).join('');

      const classes = []
        .concat(isDirty ? ['gsp-row-dirty'] : [])
        .concat(picked ? ['gsp-row-picked'] : []);

      return '<tr' + (classes.length ? ' class="' + classes.join(' ') + '"' : '')
        + ' data-row="' + id + '">' + lead
        + cfg.columns.map((c) => cellHtml(row, c)).join('')
        + tail
        + '</tr>';
    }).join('');

    syncSelectAll();
  }

  /** The row's Edit button, for the trailing column and the card. */
  function editButton(id) {
    return '<button type="button" class="gsp-row-edit" data-edit="' + id
      + '" title="Edit this record"><i class="fas fa-pencil-alt"></i> Edit</button>';
  }

  /** How many documents a record has, opening the list of them. */
  function docsButton(row) {
    const files = (row.attachments || []).length;
    if (!files) {
      return '<button type="button" class="gsp-docs-btn is-empty" data-docs="'
        + row.id + '" title="No documents — click to attach some">'
        + '<i class="fas fa-paperclip"></i> None</button>';
    }
    return '<button type="button" class="gsp-docs-btn" data-docs="' + row.id
      + '" title="View the ' + files + ' document' + (files === 1 ? '' : 's')
      + ' on this record"><i class="fas fa-paperclip"></i> ' + files
      + ' file' + (files === 1 ? '' : 's') + '</button>';
  }

  /* ── the card view ──────────────────────────────────────────────────
     The same page of records, one card each: what the row is (PO, vendor,
     country, product), what it cost and what it saved, in INR, with the
     documents and Edit at the foot. The table and the cards are drawn from
     one fetch, so switching between them never reloads. */

  const VIEW_KEY = 'gsp:view:' + window.location.pathname;
  let view = 'table';
  if (canCards) {
    // A choice the user made wins. Without one, a phone opens on the cards —
    // thirty-five columns are a lot of sideways swiping on a 6-inch screen.
    let saved = null;
    try { saved = window.localStorage.getItem(VIEW_KEY); } catch (e) { saved = null; }
    const phone = window.matchMedia && window.matchMedia('(max-width: 767px)').matches;
    view = saved === 'cards' || saved === 'table' ? saved : (phone ? 'cards' : 'table');
  }

  const COLUMN = {};
  cfg.columns.forEach((c) => { COLUMN[c.field] = c; });

  function hasValue(row, field) {
    const value = row[field];
    return value !== null && value !== undefined && value !== '';
  }

  /** A rate in the row's own currency: "EUR 1.05", or "₹1.05" for INR. */
  function rateText(row, field) {
    if (!hasValue(row, field)) return '—';
    const n = Number(row[field]).toLocaleString('en-IN', { maximumFractionDigits: 4 });
    const code = String(row.currency || '').toUpperCase();
    return !code || code === 'INR' ? '₹' + n : code + ' ' + n;
  }

  // The chips under the vendor: whichever of these the register has.
  const CARD_TAGS = [
    ['country', 'fa-earth-asia', 'Country'],
    ['product_name', 'fa-box', 'Product'],
    ['client', 'fa-building', 'Client'],
    ['amended_head', 'fa-tag', 'Category Head'],
    ['coll_no', 'fa-user', 'Buyer'],
  ].filter(([f]) => COLUMN[f]);

  /**
   * One record as a card, read top to bottom the way people ask about it:
   * which order (PO and date), from whom and for what, what it cost and what
   * was saved — big, in INR — and then the detail behind it (quantity, the
   * rate before and after negotiation, the exchange rate).
   */
  function cardHtml(row) {
    const id = String(row.id);
    const picked = state.selected.has(id);

    const ref = hasValue(row, 'po_no') ? row.po_no
      : hasValue(row, 'pr_no') ? row.pr_no : '';
    const refLabel = hasValue(row, 'po_no') ? 'PO' : hasValue(row, 'pr_no') ? 'PR' : '';

    const tags = CARD_TAGS.filter(([f]) => hasValue(row, f)).map(([f, icon, label]) =>
      '<span title="' + U.esc(label + ': ' + row[f]) + '"><i class="fas ' + icon
      + '"></i>' + U.esc(row[f]) + '</span>').join('');

    const saving = Number(row.total_saving_inr || 0);
    const tone = !hasValue(row, 'total_saving_inr') ? 'none'
      : saving > 0 ? 'good' : saving < 0 ? 'bad' : 'none';
    const pct = hasValue(row, 'saving_in_percent')
      ? '<em>' + (saving < 0 ? '' : '▼ ') + GSP.percent(row.saving_in_percent) + '</em>' : '';

    const money = (label, field, extra, cls) =>
      '<div class="' + cls + '" title="' + U.esc(label + ': ' + GSP.money(row[field])) + '">'
      + '<span>' + label + '</span>'
      + '<strong>' + GSP.moneyShort(row[field]) + '</strong>' + (extra || '') + '</div>';

    const qty = hasValue(row, 'order_qty')
      ? Number(row.order_qty).toLocaleString('en-IN', { maximumFractionDigits: 4 })
        + (hasValue(row, 'uom') ? ' ' + U.esc(row.uom) : '')
      : '—';

    const changedRate = hasValue(row, 'initial_rate') && hasValue(row, 'negotiate_rate')
      && Number(row.initial_rate) !== Number(row.negotiate_rate);
    const rates = changedRate
      ? '<s>' + U.esc(rateText(row, 'initial_rate')) + '</s>'
        + '<i class="fas fa-arrow-right-long"></i><b>'
        + U.esc(rateText(row, 'negotiate_rate')) + '</b>'
      : '<b>' + U.esc(rateText(row, hasValue(row, 'negotiate_rate')
                                     ? 'negotiate_rate' : 'initial_rate')) + '</b>';

    const code = String(row.currency || '').toUpperCase();
    const fx = code && code !== 'INR' && hasValue(row, 'exch_rate')
      ? '<span class="gsp-rc-fx" title="Exchange rate on the PO Date">1 ' + U.esc(code)
        + ' = ₹' + U.esc(Number(row.exch_rate).toLocaleString('en-IN',
          { maximumFractionDigits: 4 })) + '</span>' : '';

    return '<article class="gsp-rec-card is-' + tone + (picked ? ' gsp-row-picked' : '')
      + '" data-row="' + id + '">'
      + '<header class="gsp-rc-head">'
      +   (canDelete ? '<input type="checkbox" class="gsp-chk gsp-row-chk" data-pick="'
            + id + '"' + (picked ? ' checked' : '') + ' title="Select">' : '')
      +   '<span class="gsp-rc-ref">'
      +     (ref ? '<small>' + refLabel + '</small>' + U.esc(ref)
                 : '<span class="gs-cell-muted">No PO</span>')
      +   '</span>'
      +   (hasValue(row, 'po_date')
            ? '<span class="gsp-rc-date"><i class="far fa-calendar"></i>'
              + U.dateText(row.po_date) + '</span>' : '')
      +   (hasValue(row, 'sr_no')
            ? '<span class="gsp-rc-sr" title="Sr No.">Sr ' + U.esc(row.sr_no) + '</span>' : '')
      + '</header>'
      + '<div class="gsp-rc-who">'
      +   '<div class="gsp-rc-vendor" title="' + U.esc(row.vendor || '') + '">'
      +     (hasValue(row, 'vendor') ? U.esc(row.vendor)
                                     : '<span class="gs-cell-muted">No vendor</span>')
      +   '</div>'
      +   (hasValue(row, 'short_text')
            ? '<div class="gsp-rc-what" title="' + U.esc(row.short_text) + '">'
              + U.esc(row.short_text) + '</div>' : '')
      + '</div>'
      + (tags ? '<div class="gsp-rc-tags">' + tags + '</div>' : '')
      + '<div class="gsp-rc-money">'
      +   money('Order value', 'total_order_value_inr', '', 'gsp-rc-total')
      +   money(saving < 0 ? 'Paid more' : 'Saved', 'total_saving_inr', pct,
                'gsp-rc-save is-' + tone)
      + '</div>'
      + '<div class="gsp-rc-detail">'
      +   '<span title="Order Qty"><i class="fas fa-cubes"></i>' + qty + '</span>'
      +   '<span class="gsp-rc-rates" title="Initial rate → negotiated rate, per unit">'
      +     rates + '</span>'
      +   fx
      + '</div>'
      + (hasDocsColumn || hasRowActions
          ? '<footer class="gsp-rc-foot">'
            + (hasDocsColumn ? docsButton(row) : '<span></span>')
            + (hasRowActions ? editButton(id) : '')
            + '</footer>' : '')
      + '</article>';
  }

  function renderCards() {
    const mount = $('gspCards');
    if (!mount) return;
    if (!state.rows.length) {
      mount.innerHTML = '<div class="gs-empty gsp-rec-empty"><i class="fas fa-inbox"></i>'
        + U.esc(cfg.emptyMessage || 'No records found.') + '</div>';
      return;
    }
    mount.innerHTML = state.rows.map(cardHtml).join('');
  }

  /** Show whichever of the two the user chose, and light its button. */
  function applyView() {
    if (!canCards) return;
    const cards = view === 'cards';
    const wrap = $('gspTblWrap');
    if (wrap) wrap.hidden = cards;
    const mount = $('gspCards');
    if (mount) mount.hidden = !cards;
    document.querySelectorAll('.gsp-view-btn').forEach((btn) => {
      const on = btn.dataset.view === view;
      btn.classList.toggle('is-on', on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  function wireViewToggle() {
    if (!canCards) return;
    document.querySelectorAll('.gsp-view-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        view = btn.dataset.view === 'cards' ? 'cards' : 'table';
        try { window.localStorage.setItem(VIEW_KEY, view); } catch (e) { /* per-visit only */ }
        applyView();
      });
    });
    applyView();
  }

  /* ── the Documents list ─────────────────────────────────────────────
     Every file on one record, from the row's Documents button: preview it
     in the page (the PR Tracker's viewer) or download it. Adding and
     removing files stays on the Edit card, which the footer opens. */

  let docsRowId = null;

  function openDocsModal(id) {
    const row = state.rows.find((r) => String(r.id) === String(id));
    const overlay = $('gspDocsOverlay');
    if (!row || !overlay) return;
    const files = row.attachments || [];
    if (!files.length && hasRowActions) {
      // Nothing to list — go straight to where files are added.
      openEditModal(id);
      return;
    }
    docsRowId = row.id;
    $('gspDocsTitle').textContent = files.length + ' document' + (files.length === 1 ? '' : 's');
    $('gspDocsSubtitle').textContent = [row.po_no, row.vendor]
      .filter((v) => v).join(' · ') || ('Record #' + row.id);
    $('gspDocsList').innerHTML = files.map((f) =>
      '<li><i class="fas ' + U.esc(f.icon) + ' prt-doc-icon"></i>'
      + '<span class="prt-doc-name" title="' + U.esc(f.name) + '">' + U.esc(f.name) + '</span>'
      + '<small>' + U.esc(f.size) + '</small>'
      + '<span class="prt-doc-actions">'
      + (f.previewable
          ? '<button type="button" class="prt-doc-act" data-peek-doc="' + f.id
            + '" title="Preview"><i class="fas fa-eye"></i> Preview</button>'
          : '<button type="button" class="prt-doc-act is-off" disabled '
            + 'title="This type cannot be previewed in the browser">'
            + '<i class="fas fa-eye-slash"></i> Preview</button>')
      + '<a class="prt-doc-act" href="' + U.esc(f.download_url) + '" title="Download">'
      + '<i class="fas fa-file-arrow-down"></i> Download</a>'
      + '</span></li>').join('');
    const edit = $('gspDocsEdit');
    if (edit) edit.hidden = !hasRowActions;
    overlay.classList.add('open');
    document.body.style.overflow = 'hidden';
  }

  function closeDocsModal() {
    const overlay = $('gspDocsOverlay');
    if (overlay) overlay.classList.remove('open');
    document.body.style.overflow = '';
    docsRowId = null;
  }

  function wireDocsModal() {
    const overlay = $('gspDocsOverlay');
    if (!overlay) return;
    $('gspDocsClose').addEventListener('click', closeDocsModal);
    $('gspDocsDone').addEventListener('click', closeDocsModal);
    overlay.addEventListener('click', function (event) {
      if (event.target === this) closeDocsModal();
    });
    $('gspDocsEdit').addEventListener('click', () => {
      const id = docsRowId;
      closeDocsModal();
      if (id !== null) openEditModal(id);
    });
    $('gspDocsList').addEventListener('click', (event) => {
      const peek = event.target.closest('[data-peek-doc]');
      if (!peek) return;
      const row = state.rows.find((r) => String(r.id) === String(docsRowId));
      const f = row && (row.attachments || []).find(
        (x) => String(x.id) === peek.dataset.peekDoc);
      if (f) viewer().open({ name: f.name, url: f.preview_url, download: f.download_url,
                             isImage: f.is_image, opener: peek });
    });
    document.addEventListener('keydown', function (event) {
      const peek = $('docViewer');
      if (peek && !peek.hidden) return;
      if (event.key === 'Escape' && overlay.classList.contains('open')) closeDocsModal();
    });
  }

  /* ── selection and deletion ─────────────────────────────────────────── */

  /**
   * The header tick box, reflecting this page only.
   *
   * Indeterminate when some of the page is ticked, so the control tells the
   * truth in all three states rather than flipping between "all" and "none"
   * over a half-ticked page.
   */
  function syncSelectAll() {
    const box = $('gspSelectAll');
    if (!box) return;
    const onPage = state.rows.filter(
      (row) => state.selected.has(String(row.id))).length;
    box.checked = state.rows.length > 0 && onPage === state.rows.length;
    box.indeterminate = onPage > 0 && onPage < state.rows.length;
  }

  function renderSelectBar() {
    const bar = $('gspSelectBar');
    if (!bar) return;

    const picked = state.selected.size;
    bar.hidden = picked === 0;
    $('gspDeleteCount').textContent = picked;
    $('gspSelectInfo').innerHTML = '<strong>' + picked + '</strong> record'
      + (picked === 1 ? '' : 's') + ' selected'
      + (picked > state.rows.length ? ' across more than one page' : '');

    // "Delete all matching" is offered only when there is more in scope than
    // is on the page — otherwise it would do exactly what the button beside
    // it does, under a more alarming name.
    const all = $('gspDeleteAllBtn');
    if (!all) return;
    const more = state.count > state.rows.length;
    all.hidden = !more;
    if (more) {
      $('gspDeleteAllLabel').textContent = 'Delete all '
        + state.count.toLocaleString('en-IN') + ' matching';
    }
  }

  function wireSelection() {
    if (!canDelete) return;
    const body = $('gspTblBody');

    function picked(event) {
      const box = event.target.closest('.gsp-row-chk');
      if (!box) return;
      const id = box.dataset.pick;
      if (box.checked) state.selected.add(id); else state.selected.delete(id);
      const holder = box.closest('tr, .gsp-rec-card');
      if (holder) holder.classList.toggle('gsp-row-picked', box.checked);
      syncSelectAll();
      renderSelectBar();
    }
    body.addEventListener('change', picked);
    // The card view ticks the same selection, so switching views keeps it.
    const cards = $('gspCards');
    if (cards) {
      cards.addEventListener('change', (event) => {
        picked(event);
        renderBody();
      });
    }

    // Delegated to the head, which renderHead replaces on every sort.
    $('gspTblHead').addEventListener('change', function (event) {
      if (event.target.id !== 'gspSelectAll') return;
      const on = event.target.checked;
      state.rows.forEach((row) => {
        const id = String(row.id);
        if (on) state.selected.add(id); else state.selected.delete(id);
      });
      renderBody();
      renderCards();
      renderSelectBar();
    });
  }

  /**
   * Post one deletion and reload.
   *
   * The grid's own query string goes on the URL, so an "all matching" delete
   * on the server is scoped to precisely the rows this screen is showing —
   * see _bulk_delete in views_api. Sending the filters in the body instead
   * would let the two drift apart, and this is not an endpoint to be
   * approximate with.
   */
  function runDelete(btn, payload, question) {
    if (!window.confirm(question)) return;

    const original = btn.innerHTML;
    btn.innerHTML = '<span class="gs-spinner"></span> Deleting…';
    btn.disabled = true;
    GSP.loader.show({
      title: 'Deleting records…',
      sub: 'Removing them from the register and every dashboard total.',
      icon: 'fa-trash', delay: 200,
    });

    U.api(cfg.bulkDeleteUrl + '?' + GSP.queryString(state), {
      method: 'POST', body: JSON.stringify(payload),
    })
      .then((data) => {
        state.selected.clear();
        renderSelectBar();
        U.toast(data.message || (data.deleted + ' record(s) deleted'));
        // The page the user was on may no longer exist once several hundred
        // rows have gone.
        state.page = 1;
        load();
      })
      .catch((e) => U.toast(
        GSP.failure(e, 'Could not delete these records'), true))
      .finally(() => {
        GSP.loader.hide();
        btn.innerHTML = original; btn.disabled = false;
      });
  }

  function deleteSelected(btn) {
    const ids = Array.from(state.selected).map(Number);
    if (!ids.length) {
      U.toast('Tick the records you want to delete first', true);
      return;
    }
    runDelete(btn, { ids: ids },
      'Delete ' + ids.length + ' selected record'
      + (ids.length === 1 ? '' : 's') + '?\n\n'
      + 'They will be removed from the register and from every dashboard '
      + 'total. This cannot be undone from here.');
  }

  function deleteAllMatching(btn) {
    runDelete(btn, { all_matching: true },
      'Delete ALL ' + state.count.toLocaleString('en-IN')
      + ' records matching the current filter?\n\n'
      + 'This is every page, not just the rows you can see. They will be '
      + 'removed from the register and from every dashboard total, and this '
      + 'cannot be undone from here.');
  }

  /* ── editing ────────────────────────────────────────────────────────── */

  function noteChange(id, field, raw) {
    const row = state.rows.find((r) => String(r.id) === String(id));
    if (!row) return;

    const value = typeof raw === 'string' ? raw.trim() : raw;
    const original = row[field] === null || row[field] === undefined
      ? '' : String(row[field]);

    state.dirty[id] = state.dirty[id] || {};
    if (String(value) === original) {
      // Typed back to what it was — that is not a change, and leaving it in
      // the set would make the Submit bar lie about how much is pending.
      delete state.dirty[id][field];
      if (!Object.keys(state.dirty[id]).length) delete state.dirty[id];
    } else {
      state.dirty[id][field] = value;
    }
    renderSubmitBar();
  }

  function wireEditing() {
    const body = $('gspTblBody');

    // Always-on controls (the Coll. No. User's single column).
    function edited(event) {
      const input = event.target.closest('.gsp-edit-input');
      if (!input) return;
      noteChange(input.dataset.id, input.dataset.field, input.value);
      input.classList.toggle('gsp-dirty',
        Boolean(state.dirty[input.dataset.id]
          && input.dataset.field in state.dirty[input.dataset.id]));
      const tr = input.closest('tr');
      if (tr) tr.classList.toggle('gsp-row-dirty', Boolean(state.dirty[input.dataset.id]));
    }

    body.addEventListener('input', edited);
    // A <select> fires 'input' in every browser this runs on, but 'change' is
    // the event a dropdown is specified to fire. Both land on the same
    // handler, which is idempotent.
    body.addEventListener('change', edited);

    // Edit and Documents, from a table row or a card alike.
    function clicked(event) {
      const docs = event.target.closest('[data-docs]');
      if (docs) { openDocsModal(docs.dataset.docs); return; }
      if (!hasRowActions) return;
      const button = event.target.closest('[data-edit]');
      if (!button) return;
      openEditModal(button.dataset.edit);
    }
    body.addEventListener('click', clicked);
    const cards = $('gspCards');
    if (cards) cards.addEventListener('click', clicked);
  }

  /* ── the edit modal ─────────────────────────────────────────────────── */

  // The row being edited, and what it looked like when the modal opened —
  // the comparison that decides what is actually sent. Add mode uses the same
  // pair with an empty row, so "what changed" and "what was filled in" are
  // literally the same calculation.
  let editing = null;
  let mode = 'edit';

  function fieldId(field) { return 'gspEdit_' + field; }

  /** The value to put in an input, from a serialized row. */
  function inputValue(column, value) {
    if (value === null || value === undefined) return '';
    // DRF serializes a date as YYYY-MM-DD, which is what <input type="date">
    // requires; anything with a time on it is trimmed to the same shape.
    if (column.type === 'date') return String(value).substring(0, 10);
    return String(value);
  }

  /**
   * Build the form once, from the same column list the grid and the export
   * read. Thirty-five fields is a long form, so free text spans the grid and
   * the rest sit two across, in sheet order — the order of the register the
   * user was just looking at.
   */
  function buildEditForm() {
    const mount = $('gspEditFields');
    if (!mount) return;
    closeCombo();

    mount.innerHTML = editColumns.map((column) => {
      const id = fieldId(column.field);
      let control;
      if (isComputed(column)) {
        // Worked out, never typed — see recalc().
        control = '<input id="' + id + '" name="' + U.esc(column.field)
          + '" class="form-input gsp-calc-input" type="text" readonly tabindex="-1"'
          + ' placeholder="Calculated automatically">';
      } else if (selectFields[column.field]) {
        // Must be one of a master's values (Currency): a dropdown, filled by
        // loadSelects and re-filled per row by setFieldValue.
        control = '<select id="' + id + '" name="' + U.esc(column.field)
          + '" class="form-input gsp-master-select"></select>';
      } else if (collSelect && column.field === collField) {
        // Filled per row by setFieldValue, which is where the current value
        // is known and therefore where the option list has to be built.
        control = '<select id="' + id + '" name="' + U.esc(column.field)
          + '" class="form-input gsp-coll-select"></select>';
      } else if (comboFields[column.field]) {
        // Country, UoM, Vendor: a searchable list that still takes a typed
        // value — see the combo section below.
        control = '<div class="gsp-combo">'
          + '<input id="' + id + '" name="' + U.esc(column.field)
          + '" class="form-input gsp-combo-input" type="text" autocomplete="off"'
          + ' role="combobox" aria-autocomplete="list" aria-expanded="false"'
          + ' aria-controls="' + id + '_menu" placeholder="Search or choose…">'
          + '<button type="button" class="gsp-combo-caret" tabindex="-1"'
          + ' aria-label="Show the list"><i class="fas fa-chevron-down"></i></button>'
          + '<ul class="gsp-combo-menu" id="' + id + '_menu" role="listbox" hidden></ul>'
          + '</div>';
      } else if (column.type === 'longtext') {
        control = '<textarea id="' + id + '" name="' + U.esc(column.field)
          + '" class="form-textarea" rows="2"></textarea>';
      } else {
        // A field with a master (Category Head, Vendor) suggests its names
        // as you type, from a <datalist> loadDatalists fills.
        const listId = (cfg.datalists || {})[column.field]
          ? ' list="gspDl_' + U.esc(column.field) + '"' : '';
        control = '<input id="' + id + '" name="' + U.esc(column.field)
          + '" class="form-input" type="' + inputType(column) + '"'
          + (column.type === 'decimal' ? ' step="any"' : '')
          + listId + ' autocomplete="off">';
      }

      const hint = column.field === 'exch_rate' && cfg.fxUrl
        ? '<span class="gsp-fx-hint" id="gspFxHint">Fetched for the Currency on the PO Date</span>'
        : column.field === 'month' && COLUMN.po_date
          ? '<span class="gsp-fx-hint">Set from the PO Date — change it if you need to</span>'
          : '';

      return '<div class="form-field' + (column.type === 'longtext' ? ' span-2' : '')
        + (isComputed(column) ? ' gsp-calc-field' : '')
        + '" data-field="' + U.esc(column.field) + '">'
        + '<label class="form-label" for="' + id + '">'
        + U.esc(column.header)
        + (isComputed(column) ? ' <i class="fas fa-calculator" title="Calculated automatically"></i>' : '')
        + '</label>' + control + hint
        + '<span class="form-error" data-err="' + U.esc(column.field)
        + '"></span></div>';
    }).join('');
  }

  /* ── master dropdowns (Currency) ─────────────────────────────────── */

  const selectFields = Object.assign({}, cfg.selects || {});
  const selectOptions = {};

  /** The <option>s for one master dropdown, with `current` selected. A
      stored value the master no longer holds is offered back as itself, so
      opening a row never silently changes it. */
  function selectOptionsHtml(field, current) {
    const value = current === null || current === undefined ? '' : String(current);
    const options = selectOptions[field] || [];
    let html = '<option value="">— choose —</option>';
    if (value && !options.some((o) => o.value === value)) {
      html += '<option value="' + U.esc(value) + '" selected>' + U.esc(value)
        + ' — not in the master</option>';
    }
    return html + options.map((o) =>
      '<option value="' + U.esc(o.value) + '"' + (o.value === value ? ' selected' : '')
      + '>' + U.esc(o.label || o.value) + '</option>').join('');
  }

  function loadSelects() {
    Object.keys(selectFields).forEach((field) => {
      U.api(selectFields[field]).then((data) => {
        selectOptions[field] = (data && data.results) || [];
        const el = document.getElementById(fieldId(field));
        if (el) {
          const keep = el.value;
          el.innerHTML = selectOptionsHtml(field, keep);
          el.value = keep;
        }
      }).catch(() => { U.toast('Could not load the ' + field + ' list', true); });
    });
  }

  /* ── searchable dropdowns (Country, UoM, Vendor) ─────────────────────
     A text input with a filtered list under it: type to narrow, arrow keys
     and Enter (or a click) to choose. The list is a convenience, not a rule
     — a value that is not on it is kept as typed, as the upload keeps it.

     The menu is position: fixed, placed from the input's rectangle, because
     the modal body scrolls and the modal clips its overflow: a menu inside
     that flow would be cut off at the bottom of the card. */

  const comboFields = Object.assign({}, cfg.combos || {});
  const comboOptions = {};
  const COMBO_LIMIT = 150;
  let combo = null;                 // { input, menu, items, active }

  function loadCombos() {
    Object.keys(comboFields).forEach((field) => {
      U.api(comboFields[field])
        .then((data) => {
          comboOptions[field] = (data && data.results) || [];
          if (combo && combo.input.name === field) renderCombo();
        })
        .catch(() => { comboOptions[field] = []; /* typing still works */ });
    });
  }

  /** Starts-with matches first, then the rest that contain the term. */
  function comboMatches(field, term) {
    const all = comboOptions[field] || [];
    const needle = term.trim().toLowerCase();
    if (!needle) return all;
    const starts = [];
    const within = [];
    all.forEach((o) => {
      const value = o.value.toLowerCase();
      if (value.startsWith(needle)) starts.push(o);
      else if (value.includes(needle)
               || (o.label || '').toLowerCase().includes(needle)) within.push(o);
    });
    return starts.concat(within);
  }

  function marked(text, term) {
    const needle = term.trim().toLowerCase();
    const at = needle ? text.toLowerCase().indexOf(needle) : -1;
    if (at < 0) return U.esc(text);
    return U.esc(text.slice(0, at)) + '<mark>'
      + U.esc(text.slice(at, at + needle.length)) + '</mark>'
      + U.esc(text.slice(at + needle.length));
  }

  function placeCombo() {
    if (!combo) return;
    const box = combo.input.getBoundingClientRect();
    const menu = combo.menu;
    const below = window.innerHeight - box.bottom;
    const up = below < 220 && box.top > below;
    menu.style.left = box.left + 'px';
    menu.style.width = box.width + 'px';
    menu.style.maxHeight = Math.max(140, Math.min(260, (up ? box.top : below) - 12)) + 'px';
    menu.style.top = up ? '' : (box.bottom + 4) + 'px';
    menu.style.bottom = up ? (window.innerHeight - box.top + 4) + 'px' : '';
  }

  function renderCombo() {
    if (!combo) return;
    const field = combo.input.name;
    const term = combo.input.value;
    const loaded = Object.prototype.hasOwnProperty.call(comboOptions, field);
    const found = comboMatches(field, term);
    combo.items = found.slice(0, COMBO_LIMIT);
    const current = term.trim().toLowerCase();
    combo.active = Math.max(0, combo.items.findIndex(
      (o) => o.value.toLowerCase() === current));

    let html = combo.items.map((o, i) =>
      '<li role="option" class="gsp-combo-opt' + (i === combo.active ? ' is-active' : '')
      + '" data-i="' + i + '" aria-selected="' + (i === combo.active) + '">'
      + '<span>' + marked(o.value, term) + '</span>'
      + (o.label ? '<small>' + marked(o.label, term) + '</small>' : '')
      + '</li>').join('');
    if (found.length > COMBO_LIMIT) {
      html += '<li class="gsp-combo-note">' + (found.length - COMBO_LIMIT)
        + ' more — keep typing to narrow the list</li>';
    }
    if (!combo.items.length) {
      html = '<li class="gsp-combo-note">' + (!loaded ? 'Loading…'
        : term.trim() ? 'Not in the list — “' + U.esc(term.trim())
                        + '” will be saved as typed'
        : 'Nothing to choose from yet') + '</li>';
    }
    combo.menu.innerHTML = html;
    combo.menu.hidden = false;
    combo.input.setAttribute('aria-expanded', 'true');
    placeCombo();
    const on = combo.menu.querySelector('.is-active');
    if (on) on.scrollIntoView({ block: 'nearest' });
  }

  function openCombo(input) {
    if (combo && combo.input !== input) closeCombo();
    if (!combo) {
      combo = { input: input, menu: input.parentNode.querySelector('.gsp-combo-menu'),
                items: [], active: 0 };
      input.parentNode.classList.add('is-open');
    }
    renderCombo();
  }

  function closeCombo() {
    if (!combo) return;
    combo.menu.hidden = true;
    combo.menu.innerHTML = '';
    combo.input.setAttribute('aria-expanded', 'false');
    combo.input.parentNode.classList.remove('is-open');
    combo = null;
  }

  function moveCombo(step) {
    if (!combo || !combo.items.length) return;
    combo.active = (combo.active + step + combo.items.length) % combo.items.length;
    combo.menu.querySelectorAll('.gsp-combo-opt').forEach((li, i) => {
      li.classList.toggle('is-active', i === combo.active);
      li.setAttribute('aria-selected', String(i === combo.active));
    });
    const on = combo.menu.querySelector('.is-active');
    if (on) on.scrollIntoView({ block: 'nearest' });
  }

  function pickCombo(index) {
    if (!combo || !combo.items[index]) return;
    const input = combo.input;
    input.value = combo.items[index].value;
    closeCombo();
    // Through the form's own listeners, so the dirty count, the Month and
    // the Currency follow exactly as if it had been typed.
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function wireCombos() {
    const mount = $('gspEditFields');
    if (!mount || !Object.keys(comboFields).length) return;
    loadCombos();

    mount.addEventListener('input', (event) => {
      if (event.isTrusted && event.target.classList.contains('gsp-combo-input')) {
        openCombo(event.target);
      }
    });
    mount.addEventListener('click', (event) => {
      const caret = event.target.closest('.gsp-combo-caret');
      if (caret) {
        const input = caret.parentNode.querySelector('.gsp-combo-input');
        if (combo && combo.input === input) { closeCombo(); return; }
        input.focus();
        openCombo(input);
        return;
      }
      if (event.target.classList.contains('gsp-combo-input')) openCombo(event.target);
    });
    // mousedown, not click: a click would blur the input first and close
    // the menu before the choice landed.
    mount.addEventListener('mousedown', (event) => {
      const option = event.target.closest('.gsp-combo-opt');
      if (option) { event.preventDefault(); pickCombo(Number(option.dataset.i)); return; }
      if (event.target.closest('.gsp-combo-menu, .gsp-combo-caret')) event.preventDefault();
    });
    mount.addEventListener('keydown', (event) => {
      const input = event.target;
      if (!input.classList.contains('gsp-combo-input')) return;
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (!combo) openCombo(input);
        else moveCombo(event.key === 'ArrowDown' ? 1 : -1);
      } else if (event.key === 'Enter' && combo) {
        event.preventDefault();
        if (combo.items.length) pickCombo(combo.active); else closeCombo();
      } else if (event.key === 'Escape' && combo) {
        // Closes the list, not the whole card.
        event.stopPropagation();
        closeCombo();
      } else if (event.key === 'Tab') {
        closeCombo();
      }
    });
    mount.addEventListener('focusout', (event) => {
      if (combo && event.target === combo.input) closeCombo();
    });
    // A fixed menu does not scroll with the card, so it follows it instead.
    const body = mount.closest('.lmodal-body');
    if (body) body.addEventListener('scroll', placeCombo, { passive: true });
    window.addEventListener('resize', placeCombo);
  }

  /* ── live derived figures ────────────────────────────────────────────
     The same arithmetic as services/subsidiaries_pricing.py, so the card
     shows what the save will store. The server works it out again on save;
     nothing computed here is sent. Subsidiaries also fetches the PO Date's
     exchange rate (fxUrl); Domestic's rate is typed, and 1 for INR. */

  const calcEnabled = editColumns.some(isComputed);
  const fxEnabled = Boolean(cfg.fxUrl) && calcEnabled;
  let fxTimer = null;
  let fxAsked = '';

  // The two sheets spell this one column differently.
  const NEGOTIATE_INR = COLUMN.negotiate_rate_in_inr
    ? 'negotiate_rate_in_inr' : 'negotiate_rate_inr';

  // Month follows the PO Date while it is the date's own month (or blank);
  // once someone types a different Month, it is theirs and is left alone.
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  /** "2026-05-05" -> "May-26", as the sheets write the Month column. */
  function monthText(iso) {
    const m = /^(\d{4})-(\d{2})-\d{2}/.exec(String(iso || ''));
    return m ? MONTHS[Number(m[2]) - 1] + '-' + m[1].slice(2) : '';
  }

  let monthAuto = true;

  function syncMonth() {
    const month = document.getElementById(fieldId('month'));
    const date = document.getElementById(fieldId('po_date'));
    if (!month || !date || !monthAuto) return;
    const text = monthText(date.value);
    if (text) month.value = text;
  }

  /** Is the Month what the PO Date would make it (or blank)? Then it may
      keep following the date. */
  function monthFollowsDate() {
    const month = document.getElementById(fieldId('month'));
    const date = document.getElementById(fieldId('po_date'));
    if (!month || !date) return false;
    const typed = month.value.trim();
    return !typed || typed.toLowerCase() === monthText(date.value).toLowerCase();
  }

  function num(field) {
    const el = document.getElementById(fieldId(field));
    if (!el || el.value.trim() === '') return null;
    const n = Number(el.value);
    return Number.isFinite(n) ? n : null;
  }

  function putCalc(field, value, digits) {
    const el = document.getElementById(fieldId(field));
    if (!el) return;
    el.value = value === null ? '' : value.toFixed(digits);
  }

  /** The value a field had when the card opened, as a number. */
  function storedNum(field) {
    const value = editing && editing.row ? editing.row[field] : null;
    if (value === null || value === undefined || value === '') return null;
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }

  function recalc() {
    if (!calcEnabled) return;
    const qty = num('order_qty');
    const negotiated = num('negotiate_rate');
    const mul = (a, b) => (a === null || b === null ? null : a * b);

    // Order Qty × Negotiate Rate; with either blank, the figure the row
    // already carries stands — the server's rule too.
    const orderValue = qty !== null && negotiated !== null
      ? qty * negotiated : storedNum('total_order_value');
    putCalc('total_order_value', orderValue, 4);

    let rate = num('exch_rate');
    if (rate === null && !fxEnabled) {
      // Domestic: a blank rate on an INR row is 1.
      const currency = (document.getElementById(fieldId('currency')) || {}).value || '';
      if (currency.trim().toUpperCase() === 'INR') rate = 1;
    }
    // No rate: an older row keeps the INR figures it was uploaded with, as
    // the server does — nothing is blanked until there is a rate to use.
    if (rate === null) return;
    const initialInr = mul(num('initial_rate'), rate);
    const negotiateInr = mul(negotiated, rate);
    const orderInr = mul(orderValue, rate);
    const perUnit = initialInr === null || negotiateInr === null
      ? null : initialInr - negotiateInr;
    const saving = mul(perUnit, qty);
    const percent = saving === null || !orderInr ? null : saving / orderInr * 100;
    putCalc('initial_rate_inr', initialInr, 4);
    putCalc(NEGOTIATE_INR, negotiateInr, 4);
    putCalc('total_order_value_inr', orderInr, 4);
    putCalc('saving_per_unit_inr', perUnit, 4);
    putCalc('total_saving_inr', saving, 4);
    putCalc('saving_in_percent', percent, 2);
  }

  function fxHint(text, tone) {
    const el = $('gspFxHint');
    if (!el) return;
    el.textContent = text;
    el.className = 'gsp-fx-hint' + (tone ? ' is-' + tone : '');
  }

  /** Fetch the PO Date's rate for the chosen Currency into Exch. Rate. */
  function fetchRate() {
    if (!fxEnabled) return;
    const currency = (document.getElementById(fieldId('currency')) || {}).value || '';
    const date = (document.getElementById(fieldId('po_date')) || {}).value || '';
    const rateEl = document.getElementById(fieldId('exch_rate'));
    if (!rateEl || !currency) { fxHint('Fetched for the Currency on the PO Date'); return; }
    if (currency.toUpperCase() === 'INR') {
      rateEl.value = '1';
      fxHint('INR — always 1', 'ok');
      recalc();
      return;
    }
    if (!date) { fxHint('Enter the PO Date to fetch the ' + currency + ' rate'); return; }

    const ask = currency + '|' + date;
    fxAsked = ask;
    fxHint('Fetching the ' + currency + ' rate for ' + U.dateText(date) + '…', 'busy');
    U.api(cfg.fxUrl + '?' + new URLSearchParams({ currency: currency, date: date }))
      .then((data) => {
        if (fxAsked !== ask) return;          // a newer choice has superseded it
        rateEl.value = data.rate;
        fxHint('1 ' + currency + ' = ₹' + data.rate + ' on ' + U.dateText(date), 'ok');
        recalc();
        renderEditDirty();
      })
      .catch((e) => {
        if (fxAsked !== ask) return;
        fxHint(GSP.failure(e, 'No rate available — enter Exch. Rate by hand'), 'bad');
      });
  }

  /**
   * Choosing a Country fills in a blank Currency from the Currency Master —
   * Germany -> EUR — when the master names exactly one currency for it.
   */
  function currencyForCountry(country) {
    const options = selectOptions.currency || [];
    const needle = String(country || '').trim().toLowerCase();
    if (!needle) return '';
    const hits = options.filter((o) => String(o.country || '').trim().toLowerCase() === needle);
    return hits.length === 1 ? hits[0].value : '';
  }

  function onFormInput(event) {
    if (!editing) return;
    const field = event.target && event.target.name;

    if (field === 'month') monthAuto = monthFollowsDate();
    if (field === 'po_date') { syncMonth(); renderEditDirty(); }

    if (field === 'country' && event.type === 'change') {
      const currency = document.getElementById(fieldId('currency'));
      const code = currency && !currency.value ? currencyForCountry(event.target.value) : '';
      if (code) {
        setFieldValue(COLUMN.currency, code);
        currency.dispatchEvent(new Event('change', { bubbles: true }));
      }
    }

    if (fxEnabled && (field === 'currency' || field === 'po_date')) {
      clearTimeout(fxTimer);
      fxTimer = setTimeout(fetchRate, 250);
    }
    recalc();
  }

  /**
   * Put one value into its control.
   *
   * The Coll. No. dropdown has to be rebuilt rather than merely assigned: a
   * <select> silently refuses a value it holds no option for, which would
   * read back as "cleared" and post an empty Coll. No. over a perfectly good
   * one. collOptionsHtml always includes the current value for exactly that
   * reason.
   */
  function setFieldValue(column, value) {
    const el = document.getElementById(fieldId(column.field));
    if (!el) return;
    const text = inputValue(column, value);
    if (selectFields[column.field]) {
      el.innerHTML = selectOptionsHtml(column.field, text);
      el.value = text;
      return;
    }
    if (collSelect && column.field === collField) {
      el.innerHTML = collOptionsHtml(text);
      el.value = text;
      return;
    }
    el.value = text;
  }

  function clearEditErrors() {
    const form = $('gspEditForm');
    if (!form) return;
    form.querySelectorAll('.form-input, .form-textarea').forEach((el) => {
      el.classList.remove('error');
    });
    form.querySelectorAll('.form-error').forEach((el) => { el.textContent = ''; });
  }

  function showEditErrors(errors) {
    const form = $('gspEditForm');
    if (!form || !errors) return;
    Object.keys(errors).forEach((field) => {
      const el = document.getElementById(fieldId(field));
      if (el) el.classList.add('error');
      const slot = form.querySelector('[data-err="' + field + '"]');
      if (slot) {
        const message = errors[field];
        slot.textContent = Array.isArray(message) ? message[0] : message;
      }
    });
    const first = form.querySelector('.form-input.error, .form-textarea.error');
    if (first) first.focus();
  }

  /** Every field whose input no longer matches the row it was filled from.
      In add mode the row is empty, so this reads "everything filled in". */
  function editChanges() {
    const changed = {};
    if (!editing) return changed;
    editColumns.forEach((column) => {
      if (isComputed(column)) return;         // worked out on save, never sent
      const el = document.getElementById(fieldId(column.field));
      if (!el) return;
      const now = el.value.trim();
      if (now !== inputValue(column, editing.row[column.field])) {
        changed[column.field] = now;
      }
    });
    return changed;
  }

  function renderEditDirty() {
    const box = $('gspEditDirty');
    if (!box) return;
    const count = Object.keys(editChanges()).length;
    const noun = count === 1 ? ' field' : ' fields';
    const files = pendingFiles.length
      ? ' · ' + pendingFiles.length + ' file' + (pendingFiles.length === 1 ? '' : 's')
        + ' to attach' : '';
    if (mode === 'add') {
      box.textContent = (count ? count + noun + ' filled in'
                               : 'Nothing filled in yet') + files;
    } else {
      box.textContent = (count ? count + noun + ' changed' : 'No changes yet') + files;
    }
    box.classList.toggle('is-dirty', count > 0 || pendingFiles.length > 0);
  }

  /** Narrow a 35-field form to the field someone is looking for. */
  function filterEditFields(term) {
    const needle = term.trim().toLowerCase();
    $('gspEditFields').querySelectorAll('.form-field').forEach((box) => {
      const label = box.querySelector('.form-label');
      box.hidden = Boolean(needle)
        && !(label && label.textContent.toLowerCase().includes(needle));
    });
  }

  /**
   * Show the card. Everything role- or mode-specific is settled here, so
   * openAddModal and openEditModal differ only in what they put in it.
   */
  function showModal(look) {
    $('gspEditIcon').className = 'fas ' + look.icon;
    $('gspEditTitle').textContent = look.title;
    $('gspEditSubtitle').textContent = look.subtitle;
    $('gspEditSaveIcon').className = 'fas ' + look.saveIcon;
    $('gspEditSaveLabel').textContent = look.saveLabel;

    const search = $('gspEditFilter');
    if (search) { search.value = ''; filterEditFields(''); }

    renderEditDirty();
    $('gspEditOverlay').classList.add('open');
    document.body.style.overflow = 'hidden';

    const first = $('gspEditFields').querySelector(
      '.form-input:not([readonly]), .form-textarea');
    if (first) first.focus();
  }

  /**
   * Add Record — the same form, opened empty.
   *
   * No field is compulsory, for the reason the upload gives: neither sheet
   * has a column that is reliably filled in, so a form that insisted on one
   * would refuse rows the business considers valid. The server refuses an
   * entirely empty row, and so does saveRecord below.
   */
  function openAddModal() {
    if (!canCreate) return;

    mode = 'add';
    // An empty row, so editChanges() reads "everything filled in" without a
    // second code path.
    editing = { id: null, row: {} };
    clearEditErrors();

    editColumns.forEach((column) => setFieldValue(column, ''));
    resetAttachments([]);
    fxAsked = '';
    fxHint('Fetched for the Currency on the PO Date');
    monthAuto = true;

    showModal({
      icon: 'fa-plus',
      title: 'Add ' + (cfg.recordNoun || 'Record'),
      subtitle: 'Fill in what you know — every field is optional, and the '
                + 'rest can be corrected later.',
      saveIcon: 'fa-plus',
      saveLabel: 'Add Record',
    });
  }

  function openEditModal(id) {
    const row = state.rows.find((r) => String(r.id) === String(id));
    if (!row) { U.toast('That row is no longer on this page', true); return; }

    mode = 'edit';
    editing = { id: row.id, row: row };
    clearEditErrors();

    editColumns.forEach((column) => setFieldValue(column, row[column.field]));
    resetAttachments(row.attachments || []);
    monthAuto = monthFollowsDate();
    // The stored rate is kept unless the Currency or PO Date is changed.
    fxAsked = '';
    fxHint(row.currency && row.exch_rate
      ? 'Rate for ' + row.currency + ' on the PO Date — changes if you change either'
      : 'Fetched for the Currency on the PO Date');
    recalc();

    // Name the row by the columns people actually identify it by, falling
    // back through them so the header is never just "Edit Record".
    const naming = ['po_no', 'pr_no', 'vendor', 'country', 'product_name',
                    'client'];
    const named = naming
      .map((f) => row[f])
      .filter((v) => v !== null && v !== undefined && v !== '')[0];

    showModal({
      icon: 'fa-pencil-alt',
      title: 'Edit Record #' + row.id,
      subtitle: named ? 'Editing: ' + named : 'Update this row',
      saveIcon: 'fa-save',
      saveLabel: 'Save Changes',
    });
  }

  function closeEditModal() {
    closeCombo();
    const overlay = $('gspEditOverlay');
    if (overlay) overlay.classList.remove('open');
    document.body.style.overflow = '';
    editing = null;
    pendingFiles = [];
    clearPendingUrls();
  }

  /** Add and Save share everything but the endpoint and the wording. */
  function saveRecord(btn) {
    if (!editing) return;

    const adding = mode === 'add';
    const values = editChanges();

    if (!Object.keys(values).length) {
      if (adding) {
        U.toast('Fill in at least one field before adding a record', true);
        return;
      }
      if (pendingFiles.length) {
        // Only files to add — no row write needed.
        uploadPending(editing.id, btn).then(() => { closeEditModal(); load(); });
        return;
      }
      U.toast('Nothing changed — the values are as they were');
      closeEditModal();
      return;
    }

    clearEditErrors();
    const original = btn.innerHTML;
    btn.innerHTML = '<span class="gs-spinner"></span> '
      + (adding ? 'Adding…' : 'Saving…');
    btn.disabled = true;
    GSP.loader.show({
      title: adding ? 'Adding the record…' : 'Saving the record…',
      icon: 'fa-floppy-disk', delay: 200,
    });

    const request = adding
      ? U.api(cfg.createUrl, {
          method: 'POST', body: JSON.stringify({ row: values }),
        })
      : U.api(cfg.saveUrl, {
          method: 'POST',
          body: JSON.stringify({
            updates: [Object.assign({ id: editing.id }, values)],
          }),
        });

    const rowId = editing.id;
    request
      .then((data) => {
        // The row exists now — attach its files against its id.
        if (pendingFiles.length) return uploadPending(adding ? data.id : rowId).then(() => data);
        return data;
      })
      .then((data) => {
        U.toast(data.message || (adding ? 'Record added' : 'Record saved'));
        closeEditModal();
        // Both registers sort by PO Date descending, so a new row is rarely
        // on the page the user happened to be on. Go back to the first page
        // after an add, so what they just created is somewhere they can see.
        if (adding) state.page = 1;
        load();
      })
      .catch((e) => {
        // Field-level messages land against their inputs; the summary toasts.
        if (e.body && e.body.errors) showEditErrors(e.body.errors);
        U.toast(GSP.failure(e, adding ? 'Could not add this record'
                                       : 'Could not save this record'), true);
      })
      .finally(() => {
        GSP.loader.hide();
        btn.innerHTML = original; btn.disabled = false;
      });
  }

  /* ── attachments (Subsidiaries) ─────────────────────────────────────
     Two lists: what is already stored against the row (preview, download,
     remove — removal is immediate), and what has been picked but not sent
     (preview from the browser's own copy, remove). Picked files go up after
     the row is saved, against its id, so an Add can carry them too. */

  let pendingFiles = [];
  let savedFiles = [];
  let pendingUrls = [];

  const ATTACH_MAX_FILES = 10;                  // matches ATTACHMENT_MAX_COUNT
  const ATTACH_MAX_BYTES = 15 * 1024 * 1024;    // matches ATTACHMENT_MAX_BYTES
  const PREVIEWABLE = ['.pdf', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.txt'];
  const IMAGES = ['.png', '.jpg', '.jpeg', '.gif', '.webp'];

  const extOf = (name) => (name.indexOf('.') >= 0
    ? '.' + name.split('.').pop().toLowerCase() : '');

  function sizeText(bytes) {
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return Math.round(bytes / 1024) + ' KB';
    return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
  }

  function iconFor(name) {
    const ext = extOf(name).slice(1);
    if (ext === 'pdf') return 'fa-file-pdf';
    if (['doc', 'docx'].indexOf(ext) >= 0) return 'fa-file-word';
    if (['xls', 'xlsx', 'csv'].indexOf(ext) >= 0) return 'fa-file-excel';
    if (['ppt', 'pptx'].indexOf(ext) >= 0) return 'fa-file-powerpoint';
    if (ext === 'zip') return 'fa-file-zipper';
    if (['msg', 'eml'].indexOf(ext) >= 0) return 'fa-envelope';
    if (IMAGES.indexOf('.' + ext) >= 0) return 'fa-file-image';
    if (ext === 'txt') return 'fa-file-lines';
    return 'fa-file';
  }

  function viewer() {
    return window.prtDocViewer || { open: function () {} };
  }

  function resetAttachments(saved) {
    if (!hasAttachments) return;
    pendingFiles = [];
    savedFiles = (saved || []).slice();
    const input = $('gspDocs');
    if (input) input.value = '';
    renderSaved();
    renderPending();
  }

  function renderSaved() {
    const list = $('gspAttachSaved');
    if (!list) return;
    if (!savedFiles.length) {
      list.innerHTML = mode === 'edit'
        ? '<li class="gsp-attach-none">No attachments on this record yet.</li>' : '';
      return;
    }
    list.innerHTML = savedFiles.map((f) =>
      '<li><i class="fas ' + U.esc(f.icon) + ' prt-doc-icon"></i>'
      + '<span class="prt-doc-name" title="' + U.esc(f.name) + '">' + U.esc(f.name) + '</span>'
      + '<small>' + U.esc(f.size) + '</small>'
      + '<span class="prt-doc-actions">'
      + (f.previewable
          ? '<button type="button" class="prt-doc-act" data-peek-saved="' + f.id
            + '" title="Preview"><i class="fas fa-eye"></i></button>'
          : '<button type="button" class="prt-doc-act is-off" disabled '
            + 'title="This type cannot be previewed in the browser">'
            + '<i class="fas fa-eye-slash"></i></button>')
      + '<a class="prt-doc-act" href="' + U.esc(f.download_url) + '" title="Download">'
      + '<i class="fas fa-file-arrow-down"></i></a>'
      + '<button type="button" class="prt-doc-act gsp-attach-del" data-del-saved="'
      + f.id + '" title="Remove"><i class="fas fa-trash"></i></button>'
      + '</span></li>').join('');
  }

  function clearPendingUrls() {
    pendingUrls.forEach((u) => URL.revokeObjectURL(u));
    pendingUrls = [];
  }

  function renderPending() {
    const list = $('gspDocList');
    const label = $('gspDocLabel');
    if (!list) return;
    clearPendingUrls();
    renderEditDirty();

    if (!pendingFiles.length) {
      list.innerHTML = '';
      if (label) label.textContent = 'Click or drag & drop — you can select several files';
      return;
    }
    const total = pendingFiles.reduce((n, f) => n + f.size, 0);
    if (label) {
      label.textContent = pendingFiles.length + ' file'
        + (pendingFiles.length === 1 ? '' : 's') + ' selected — ' + sizeText(total);
    }

    list.innerHTML = '';
    pendingFiles.forEach((file, index) => {
      const row = document.createElement('li');
      const oversize = file.size > ATTACH_MAX_BYTES;
      if (oversize) row.className = 'is-bad';

      const thumb = document.createElement('span');
      thumb.className = 'prt-doc-thumb';
      if (IMAGES.indexOf(extOf(file.name)) >= 0) {
        const url = URL.createObjectURL(file);
        pendingUrls.push(url);
        const img = document.createElement('img');
        img.src = url;
        img.alt = '';
        thumb.appendChild(img);
      } else {
        thumb.innerHTML = '<i class="fas ' + iconFor(file.name) + '"></i>';
      }

      const name = document.createElement('span');
      name.className = 'prt-doc-name';
      name.textContent = file.name;           // the user's text, never HTML
      name.title = file.name;

      const meta = document.createElement('em');
      meta.textContent = oversize
        ? sizeText(file.size) + ' — over 15 MB, will be refused' : sizeText(file.size);

      const peek = document.createElement('button');
      peek.type = 'button';
      if (PREVIEWABLE.indexOf(extOf(file.name)) >= 0) {
        peek.className = 'prt-doc-act';
        peek.innerHTML = '<i class="fas fa-eye"></i>';
        peek.title = 'Preview ' + file.name;
        peek.addEventListener('click', () => viewer().open({
          name: file.name, url: URL.createObjectURL(file),
          isImage: IMAGES.indexOf(extOf(file.name)) >= 0, revoke: true, opener: peek,
        }));
      } else {
        peek.className = 'prt-doc-act is-off';
        peek.disabled = true;
        peek.innerHTML = '<i class="fas fa-eye-slash"></i>';
        peek.title = extOf(file.name) + ' files cannot be previewed in the browser';
      }

      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'prt-doc-remove';
      remove.innerHTML = '<i class="fas fa-xmark"></i>';
      remove.title = 'Remove ' + file.name;
      remove.addEventListener('click', () => {
        pendingFiles.splice(index, 1);
        renderPending();
      });

      row.appendChild(thumb);
      row.appendChild(name);
      row.appendChild(meta);
      row.appendChild(peek);
      row.appendChild(remove);
      list.appendChild(row);
    });

    if (savedFiles.length + pendingFiles.length > ATTACH_MAX_FILES) {
      const note = document.createElement('li');
      note.className = 'over';
      note.innerHTML = '<i class="fas fa-triangle-exclamation"></i><span>A record holds at most '
        + ATTACH_MAX_FILES + ' attachments — the extra files will not be saved.</span>';
      list.appendChild(note);
    }
  }

  function addFiles(files) {
    Array.prototype.slice.call(files || []).forEach((f) => {
      const already = pendingFiles.some((c) => c.name === f.name && c.size === f.size
        && c.lastModified === f.lastModified);
      if (!already) pendingFiles.push(f);
    });
    renderPending();
  }

  /** Send the picked files for one row. Resolves either way; problems toast. */
  function uploadPending(rowId, btn) {
    if (!pendingFiles.length || !rowId) return Promise.resolve();
    const form = new FormData();
    pendingFiles.forEach((f) => form.append('files', f));
    const original = btn ? btn.innerHTML : null;
    if (btn) { btn.innerHTML = '<span class="gs-spinner"></span> Uploading…'; btn.disabled = true; }
    return fetch(cfg.attachUrl.replace('/0/', '/' + rowId + '/'), {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-CSRFToken': U.csrfToken() },
      body: form,
    })
      .then((r) => r.json().then((d) => ({ ok: r.ok, data: d })))
      .then((res) => {
        if (!res.ok) throw new Error(res.data.message || 'The files were not saved');
        pendingFiles = [];
        const n = res.data.saved || 0;
        if (n) U.toast(n + ' attachment' + (n === 1 ? '' : 's') + ' saved');
        (res.data.problems || []).forEach((p) => U.toast(p, true));
      })
      .catch((e) => U.toast(e.message || 'The files were not saved', true))
      .finally(() => { if (btn) { btn.innerHTML = original; btn.disabled = false; } });
  }

  function wireAttachments() {
    if (!hasAttachments || !$('gspAttach')) return;
    const input = $('gspDocs');
    const zone = $('gspDocZone');
    zone.addEventListener('click', () => input.click());
    input.addEventListener('change', () => { addFiles(input.files); input.value = ''; });
    ['dragenter', 'dragover'].forEach((name) => zone.addEventListener(name, (e) => {
      e.preventDefault(); zone.classList.add('is-over');
    }));
    ['dragleave', 'drop'].forEach((name) => zone.addEventListener(name, (e) => {
      e.preventDefault(); zone.classList.remove('is-over');
    }));
    zone.addEventListener('drop', (e) => {
      if (e.dataTransfer && e.dataTransfer.files.length) addFiles(e.dataTransfer.files);
    });

    $('gspAttachSaved').addEventListener('click', (event) => {
      const peek = event.target.closest('[data-peek-saved]');
      if (peek) {
        const f = savedFiles.find((x) => String(x.id) === peek.dataset.peekSaved);
        if (f) viewer().open({ name: f.name, url: f.preview_url, download: f.download_url,
                               isImage: f.is_image, opener: peek });
        return;
      }
      const del = event.target.closest('[data-del-saved]');
      if (!del) return;
      const f = savedFiles.find((x) => String(x.id) === del.dataset.delSaved);
      if (!f || !window.confirm('Remove “' + f.name + '” from this record?')) return;
      U.api(cfg.attachDeleteUrl.replace('/0/', '/' + f.id + '/'), { method: 'POST', body: '{}' })
        .then(() => {
          savedFiles = savedFiles.filter((x) => x.id !== f.id);
          if (editing && editing.row && editing.row.attachments) {
            editing.row.attachments = savedFiles.slice();
          }
          renderSaved();
          U.toast('Attachment removed');
          load();
        })
        .catch((e) => U.toast(GSP.failure(e, 'Could not remove the attachment'), true));
    });
    window.addEventListener('pagehide', clearPendingUrls);
  }

  /** The <datalist>s behind the Category Head and Vendor inputs. */
  function loadDatalists() {
    Object.keys(cfg.datalists || {}).forEach((field) => {
      U.api(cfg.datalists[field]).then((data) => {
        let list = document.getElementById('gspDl_' + field);
        if (!list) {
          list = document.createElement('datalist');
          list.id = 'gspDl_' + field;
          document.body.appendChild(list);
        }
        list.innerHTML = ((data && data.results) || []).map((o) =>
          '<option value="' + U.esc(o.name) + '"></option>').join('');
      }).catch(() => { /* free text still works */ });
    });
  }

  function wireEditModal() {
    if (!hasRecordModal || !$('gspEditOverlay')) return;
    wireAttachments();
    loadDatalists();

    buildEditForm();
    loadSelects();
    wireCombos();

    $('gspEditSave').addEventListener('click', function () { saveRecord(this); });
    $('gspEditCancel').addEventListener('click', closeEditModal);
    $('gspEditClose').addEventListener('click', closeEditModal);

    const addBtn = $('gspAddBtn');
    if (addBtn && canCreate) addBtn.addEventListener('click', openAddModal);

    // The backdrop, not the card.
    $('gspEditOverlay').addEventListener('click', function (event) {
      if (event.target === this) closeEditModal();
    });

    document.addEventListener('keydown', function (event) {
      // An open attachment preview takes the Escape for itself.
      const peek = $('docViewer');
      if (peek && !peek.hidden) return;
      if (event.key === 'Escape'
          && $('gspEditOverlay').classList.contains('open')) closeEditModal();
    });

    const form = $('gspEditForm');
    function formEdited(event) {
      const el = event.target;
      if (el.classList.contains('error')) {
        el.classList.remove('error');
        const slot = form.querySelector('[data-err="' + el.name + '"]');
        if (slot) slot.textContent = '';
      }
      if (el.id !== 'gspEditFilter') renderEditDirty();
    }
    form.addEventListener('input', formEdited);
    // The Coll. No. dropdown, for the same reason the grid listens to both.
    form.addEventListener('change', formEdited);
    // Subsidiaries: the rate and the INR figures follow what is typed.
    form.addEventListener('input', onFormInput);
    form.addEventListener('change', onFormInput);

    const search = $('gspEditFilter');
    if (search) {
      search.addEventListener('input', function () { filterEditFields(this.value); });
    }
  }

  /* ── the submit bar ─────────────────────────────────────────────────── */

  function pendingCount() {
    return Object.keys(state.dirty).length;
  }

  function renderSubmitBar() {
    const bar = $('gspSubmitBar');
    if (!bar) return;
    const rows = pendingCount();
    bar.hidden = rows === 0;
    const info = $('gspSubmitInfo');
    if (info) {
      const fields = Object.values(state.dirty)
        .reduce((total, change) => total + Object.keys(change).length, 0);
      info.innerHTML = '<strong>' + fields + '</strong> unsaved change'
        + (fields === 1 ? '' : 's') + ' across <strong>' + rows
        + '</strong> row' + (rows === 1 ? '' : 's') + '.';
    }
  }

  function submit(btn) {
    const updates = Object.keys(state.dirty).map((id) =>
      Object.assign({ id: Number(id) }, state.dirty[id]));
    if (!updates.length) return;

    const original = btn.innerHTML;
    btn.innerHTML = '<span class="gs-spinner"></span> Saving…';
    btn.disabled = true;
    GSP.loader.show({
      title: 'Saving your changes…',
      sub: updates.length + ' row' + (updates.length === 1 ? '' : 's')
        + ' to update.',
      icon: 'fa-floppy-disk', delay: 200,
    });

    U.api(cfg.saveUrl, { method: 'POST', body: JSON.stringify({ updates: updates }) })
      .then((data) => {
        state.dirty = {};
        renderSubmitBar();
        U.toast(data.message
          || (data.saved + ' row' + (data.saved === 1 ? '' : 's') + ' saved'));
        load();
      })
      .catch((e) => U.toast(GSP.failure(e, 'Could not save your changes'), true))
      .finally(() => {
        GSP.loader.hide();
        btn.innerHTML = original; btn.disabled = false;
      });
  }

  function discard() {
    state.dirty = {};
    renderSubmitBar();
    renderBody();
    U.toast('Changes discarded');
  }

  /* ── loading ────────────────────────────────────────────────────────── */

  function load() {
    const body = $('gspTblBody');
    body.innerHTML = '<tr><td class="gs-loading" colspan="' + colCount()
      + '">' + GSP.dots('Loading records…') + '</td></tr>';
    const cardMount = $('gspCards');
    if (cardMount) {
      cardMount.innerHTML = '<div class="gs-loading gsp-rec-empty">'
        + GSP.dots('Loading records…') + '</div>';
    }

    const url = cfg.rowsUrl + '?' + GSP.queryString(state);

    return U.api(url).then((data) => {
      state.rows = data.results || [];
      state.count = data.count || 0;

      // A page reload drops pending edits for rows that are no longer on it —
      // they were never sent, and pretending otherwise would be worse.
      const visible = new Set(state.rows.map((r) => String(r.id)));
      Object.keys(state.dirty).forEach((id) => {
        if (!visible.has(String(id))) delete state.dirty[id];
      });

      renderHead();
      renderBody();
      renderCards();
      renderSubmitBar();
      renderSelectBar();

      $('gspRecordCount').textContent = state.count
        ? state.count.toLocaleString('en-IN') + ' record'
          + (state.count === 1 ? '' : 's')
        : 'No records';

      renderTotals(data.totals || {});
      renderLeaseCards(data.totals || {});
      U.renderPagination({
        page: state.page, pageSize: state.pageSize, count: state.count,
      }, (page) => { state.page = page; load(); });
    }).catch((e) => {
      const message = U.esc(GSP.failure(e, 'Could not load these records.'));
      body.innerHTML = '<tr><td class="gs-empty" colspan="' + colCount()
        + '"><i class="fas fa-triangle-exclamation"></i>' + message + '</td></tr>';
      if (cardMount) {
        cardMount.innerHTML = '<div class="gs-empty gsp-rec-empty">'
          + '<i class="fas fa-triangle-exclamation"></i>' + message + '</div>';
      }
    });
  }

  /**
   * Footer totals over the whole filtered set, not the visible page.
   *
   * Same three figures as the dashboard cards, and the same formula — a
   * Coll. No. User has no dashboard, so this row is where they see what their
   * own records add up to.
   */
  function renderTotals(totals) {
    const mount = $('gspTotals');
    if (!mount) return;
    // Abbreviated for the same reason the dashboard cards are — this strip is
    // read at a glance, and ₹4,82,15,300.00 is not. The exact figure is on
    // the title of each one, and every cell in the grid below is still exact.
    const figure = (label, short, exact) =>
      '<span title="' + U.esc(label + ': ' + exact) + '">'
      + '<span class="gs-kpi-label">' + label + '</span> '
      + '<strong>' + short + '</strong></span>';

    mount.innerHTML = ''
      + figure('Total Order Value', GSP.moneyShort(totals.total_order_value),
               GSP.money(totals.total_order_value))
      + figure('Total Saving', GSP.moneyShort(totals.total_saving),
               GSP.money(totals.total_saving))
      + figure('Saving in %', GSP.percent(totals.saving_in_percent),
               GSP.percent(totals.saving_in_percent));
  }

  /* ── the lease summary tiles ────────────────────────────────────────── */

  // What each tile last showed, by label, so a filter change counts from the
  // old figure to the new one rather than from zero.
  const shown = {};

  function tileText(format, value) {
    return format === 'count'
      ? Math.round(Number(value || 0)).toLocaleString('en-IN')
      : GSP.moneyShort(value);
  }

  /**
   * The dashboard's lease cards — Total Lease Value, Annual Rental, Gross
   * Cost, Stamping, Active Leases … — over whatever the grid's filters and
   * search leave in scope, plus the three figures in the header.
   */
  function renderLeaseCards(totals) {
    const mount = $('gspLeaseCards');
    if (!mount || !cfg.extraCards) return;
    const leases = Number(totals.row_count || 0);
    const extra = totals.extra || {};

    const tiles = cfg.extraCards.map((card) => {
      const raw = card.key === 'row_count' ? totals.row_count : extra[card.key];
      return {
        label: card.label, icon: card.icon, tone: card.tone,
        format: card.format, raw: raw,
        exact: card.format === 'count'
          ? Number(raw || 0).toLocaleString('en-IN') : GSP.money(raw),
        hint: card.key === 'row_count'
          ? 'matching the filters'
          : (leases && card.format === 'money'
              ? '≈ ' + GSP.moneyShort(Number(raw || 0) / leases) + ' per lease'
              : ''),
      };
    });

    mount.innerHTML = tiles.map((t, i) => ''
      + '<div class="gs-kpi gsp-kpi-rich gsp-accent-' + t.tone + '" style="--i:' + i
      +   '" title="' + U.esc(t.label + ': ' + t.exact) + '">'
      +   '<span class="gs-kpi-icon gs-tone-' + t.tone + '"><i class="' + t.icon + '"></i></span>'
      +   '<span class="gs-kpi-body">'
      +     '<span class="gs-kpi-label">' + U.esc(t.label) + '</span>'
      +     '<span class="gs-kpi-value" data-tile="' + i + '">'
      +       U.esc(tileText(t.format, t.raw)) + '</span>'
      +     '<span class="gsp-kpi-exact">' + U.esc(t.exact) + '</span>'
      +     (t.hint ? '<span class="gsp-kpi-hint">' + U.esc(t.hint) + '</span>' : '')
      +   '</span>'
      + '</div>').join('');

    tiles.forEach((t, i) => {
      const to = Number(t.raw || 0);
      GSP.countUp(mount.querySelector('[data-tile="' + i + '"]'),
        shown[t.label] === undefined ? 0 : shown[t.label], to,
        (v) => tileText(t.format, v));
      shown[t.label] = to;
    });

    // Both registers list Total Lease Value first and Annual Rental second.
    const hero = (id, text) => { const el = $(id); if (el) el.textContent = text; };
    hero('gspHeroLeases', leases.toLocaleString('en-IN'));
    hero('gspHeroValue', tiles[0] ? tileText('money', tiles[0].raw) : '—');
    hero('gspHeroAnnual', tiles[1] ? tileText('money', tiles[1].raw) : '—');
  }

  /* ── the Financial Year pills ───────────────────────────────────────── */

  // The filter bar's Year dropdown as one pill per year. A pill sets the
  // dropdown too, and the dropdown lights the pills, so the two never
  // disagree about what is applied.
  function initQuickFilter() {
    const pills = $('gspQuickPills');
    if (!pills || !cfg.quickFilter) return;
    U.api(cfg.filtersUrl)
      .then((data) => {
        const values = (data && data[cfg.quickFilter]) || [];
        pills.insertAdjacentHTML('beforeend', values.map((value) =>
          '<button type="button" class="gsp-fy-pill" data-value="'
          + U.esc(value) + '">' + U.esc(value) + '</button>').join(''));
        $('gspQuickStrip').hidden = values.length < 2;
        syncQuickFilter();
      })
      .catch(() => { /* the Year dropdown still offers the same choice */ });

    pills.addEventListener('click', function (event) {
      const pill = event.target.closest('[data-value]');
      if (!pill) return;
      const value = pill.dataset.value;
      const chosen = state.filters[cfg.quickFilter] || [];
      if (!value || (chosen.length === 1 && chosen[0] === value)) {
        delete state.filters[cfg.quickFilter];
      } else {
        state.filters[cfg.quickFilter] = [value];
      }
      GSP.setFilter('gspFilters', cfg.quickFilter,
                    state.filters[cfg.quickFilter] || []);
      state.page = 1;
      syncQuickFilter();
      load();
    });
  }

  function syncQuickFilter() {
    const pills = $('gspQuickPills');
    if (!pills || !cfg.quickFilter) return;
    const chosen = state.filters[cfg.quickFilter] || [];
    pills.querySelectorAll('[data-value]').forEach((pill) => {
      const on = pill.dataset.value
        ? chosen.indexOf(pill.dataset.value) !== -1 : !chosen.length;
      pill.classList.toggle('is-on', on);
      pill.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  /* ── wiring ─────────────────────────────────────────────────────────── */

  document.addEventListener('DOMContentLoaded', function () {
    renderHead();
    wireEditing();
    wireSelection();
    wireEditModal();
    wireDocsModal();
    wireViewToggle();
    wireSortControl();

    // Fetched alongside the first page rather than before it: the grid is
    // useful without the Coll. No. names, and loadCollOptions redraws what it
    // needs to once they land.
    loadCollOptions();
    initQuickFilter();

    GSP.buildFilters({
      mountId: 'gspFilters',
      filters: cfg.filters,
      optionsUrl: cfg.filtersUrl,
      onChange: function (name, value) {
        state.filters[name] = value;
        state.page = 1;
        syncQuickFilter();
        load();
      },
    });

    load();

    const search = $('gspSearch');
    const clear = $('gspSearchClear');
    search.addEventListener('input', debounce(function () {
      state.search = this.value.trim();
      state.page = 1;
      clear.hidden = !this.value;
      load();
    }, 300));

    clear.addEventListener('click', function () {
      search.value = '';
      clear.hidden = true;
      state.search = '';
      state.page = 1;
      load();
    });

    $('gspPerPage').addEventListener('change', function () {
      state.pageSize = parseInt(this.value, 10) || 50;
      state.page = 1;
      load();
    });

    $('gspResetBtn').addEventListener('click', function () {
      state.filters = {};
      state.search = '';
      state.ordering = '';
      state.page = 1;
      search.value = '';
      clear.hidden = true;
      GSP.resetFilters('gspFilters');
      syncQuickFilter();
      syncSortControl();
      load();
    });

    $('gspRefreshBtn').addEventListener('click', () => load());

    const submitBtn = $('gspSubmitBtn');
    if (submitBtn) submitBtn.addEventListener('click', () => submit(submitBtn));
    const discardBtn = $('gspDiscardBtn');
    if (discardBtn) discardBtn.addEventListener('click', discard);

    const deleteBtn = $('gspDeleteBtn');
    if (deleteBtn) deleteBtn.addEventListener('click', () => deleteSelected(deleteBtn));
    const deleteAllBtn = $('gspDeleteAllBtn');
    if (deleteAllBtn) {
      deleteAllBtn.addEventListener('click', () => deleteAllMatching(deleteAllBtn));
    }
    const clearSelBtn = $('gspSelectClearBtn');
    if (clearSelBtn) {
      clearSelBtn.addEventListener('click', function () {
        state.selected.clear();
        renderBody();
        renderCards();
        renderSelectBar();
      });
    }

    // Leaving with unsaved edits is almost always a mistake; the browser's
    // own prompt is the only one that reliably interrupts a navigation.
    window.addEventListener('beforeunload', function (event) {
      if (!pendingCount()) return undefined;
      event.preventDefault();
      event.returnValue = '';
      return '';
    });

    if (cfg.canUpload) {
      GSP.initUpload({
        uploadUrl: cfg.uploadUrl,
        confirmUrl: cfg.confirmUrl,
        cancelUrl: cfg.cancelUrl,
        columns: cfg.columns,
        requiredFields: cfg.requiredFields || [],
        previewFields: cfg.previewFields,
        onImported: load,
        onShowList: load,
      });
    }
  });

  function debounce(fn, ms) {
    let timer;
    return function () {
      const args = arguments;
      clearTimeout(timer);
      timer = setTimeout(() => fn.apply(this, args), ms);
    };
  }
})();
