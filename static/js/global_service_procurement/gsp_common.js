/* ═══════════════════════════════════════════════════════════════════════
   gsp_common.js — helpers shared by every Global Service Procurement screen.

   Loaded after js/grocery_stock/grocery_common.js, whose GSUtil this module
   reuses wholesale: fetch-with-CSRF, the toast, the pagination widget and —
   the reason it matters most — the number, money and date formatters. A
   rupee figure has to read the same on the Grocery dashboard and this one,
   and the only way to be sure of that is for both to call the same function.

   What this file adds is what Grocery has no equivalent of:

     * formatters for the two new cell shapes — a percentage and a rupee
       amount rendered from a decimal string
     * the filter bar — searchable multi-select dropdowns fed from a
       distinct-values endpoint
     * the upload controller, which drives the shared Bulk Upload / Import
       Preview tabs for all three uploads in this module
═══════════════════════════════════════════════════════════════════════ */
window.GSP = (function () {
  'use strict';

  const U = window.GSUtil;
  const $ = (id) => document.getElementById(id);

  /* ── formatting ─────────────────────────────────────────────────────── */

  /** A rupee amount. Decimals arrive from DRF as strings, deliberately. */
  function money(value) {
    if (value === null || value === undefined || value === '') return '—';
    return '₹' + U.money(value);
  }

  /**
   * A percentage, two decimals, as the specification's card formula states.
   * null means "there was nothing to divide by" — a dash, not 0.00%, because
   * zero saving on zero spend is not zero percent, it is undefined.
   */
  function percent(value) {
    if (value === null || value === undefined || value === '') return '—';
    return Number(value).toFixed(2) + '%';
  }

  /**
   * An approximate magnitude in Indian units: 1.23 Cr / 4.56 L / 78.9 K.
   *
   * Used for every summary figure on the two dashboards — the cards, the
   * breakdown tables, the chart axes — because ₹12,34,56,789.00 and
   * ₹1,23,45,678.90 are the same shape at a glance and different numbers,
   * and a card exists to be read at a glance. The exact figure is never
   * thrown away: every caller puts it on the element's title, so the full
   * value is one hover away, and the grid, the export and the edit form
   * still show it in full.
   *
   * Crore and lakh rather than millions and billions: the sheets, the people
   * reading them and the currency are all Indian.
   *
   * Two decimals, with trailing zeros dropped — "2 Cr" rather than "2.00 Cr",
   * "1.5 L" rather than "1.50 L" — so the precision shown is the precision
   * that carries information.
   */
  function trimZeros(value) {
    return value.toFixed(2).replace(/\.?0+$/, '');
  }

  function compact(value) {
    const n = Number(value);
    if (value === null || value === undefined || value === '' || isNaN(n)) {
      return '—';
    }
    const sign = n < 0 ? '-' : '';
    const abs = Math.abs(n);
    if (abs >= 1e7) return sign + trimZeros(abs / 1e7) + ' Cr';
    if (abs >= 1e5) return sign + trimZeros(abs / 1e5) + ' L';
    if (abs >= 1e3) return sign + trimZeros(abs / 1e3) + ' K';
    // Below a thousand there is nothing to abbreviate, and rounding ₹850.75
    // to "₹851" would lose the only digits it has.
    return sign + abs.toLocaleString('en-IN', { maximumFractionDigits: 2 });
  }

  /** A rupee amount, abbreviated. The companion to money(), which is exact. */
  function moneyShort(value) {
    if (value === null || value === undefined || value === '') return '—';
    const n = Number(value);
    if (isNaN(n)) return '—';
    return '₹' + compact(n);
  }

  /**
   * One grid cell, formatted for its column type.
   *
   * Long free text is clipped with the full value on the title attribute
   * rather than wrapped: a 500-character Short Text would otherwise make one
   * row as tall as a screen.
   */
  function cell(column, value) {
    if (value === null || value === undefined || value === '') {
      return '<span class="gs-cell-muted">—</span>';
    }
    switch (column.type) {
      case 'date':
        return U.dateText(value);
      case 'decimal':
        // "Saving in %" is a decimal column but reads as a percentage.
        return column.field === 'saving_in_percent'
          ? percent(value) : U.money(value);
      case 'int':
        return U.esc(value);
      case 'longtext': {
        const text = String(value);
        return '<span class="gsp-cell-clip" title="' + U.esc(text) + '">'
          + U.esc(text) + '</span>';
      }
      default:
        return U.esc(value);
    }
  }

  /** Right-align the numeric columns, as the Grocery tables do. */
  function alignClass(column) {
    return ['decimal', 'int'].includes(column.type) ? 'gs-cell-num' : '';
  }

  /* ── filter bar ─────────────────────────────────────────────────────── */

  // How many options one open menu draws before asking for a search term.
  const LIST_LIMIT = 200;

  // Every control on the page, so opening one closes the rest and a click
  // anywhere else closes them all. One document listener, not one per
  // dropdown.
  const allFilters = [];

  function closeOthers(except) {
    allFilters.forEach((c) => { if (c.el !== except) c.close(); });
  }

  document.addEventListener('click', () => closeOthers(null));
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeOthers(null);
  });

  /**
   * One searchable checkbox dropdown.
   *
   * The dimensions people filter on here are long lists typed by hand — a
   * Vendor column runs to hundreds of distinct names — so a plain <select>
   * asked the user to scroll for the one they wanted and then allowed only
   * one of them. This control searches, ticks as many as are wanted, and
   * reports the whole selection at once.
   *
   * Options arrive after the control is drawn (the /filters/ endpoint is a
   * separate request), so the list is rendered on open rather than up front:
   * five dropdowns of a thousand values each would put five thousand
   * checkboxes in the document for the sake of the handful anyone opens.
   *
   * LABELS
   * A value may carry a second, human name — Coll. No. "HKP" is Hetal Keyur
   * Patel — which the endpoint sends in a parallel ``labels`` map. The name
   * is shown beside the code and is searchable, so the Coll. No. filter can
   * be found by typing either half of it. Only the code is ever selected,
   * announced or put on the query string: the register stores codes, and a
   * link saved today must keep working after somebody is renamed.
   */
  function multiFilter(spec, onChange) {
    const root = document.createElement('div');
    root.className = 'gsp-ms';
    root.dataset.name = spec.name;

    let options = [];
    // value -> the human name beside it. Empty for every filter but Coll. No.
    let labels = {};
    let loaded = false;
    const selected = new Set();
    let open = false;
    let term = '';

    const nameFor = (value) => labels[value] || '';

    /** "HKP — Hetal Keyur Patel", or just "HKP". */
    function fullLabel(value) {
      const name = nameFor(value);
      return name ? value + ' — ' + name : String(value);
    }

    /** What the option reads: the name alone for a ``name_only`` spec. */
    function shownLabel(value) {
      const name = nameFor(value);
      return spec.name_only && name ? name : fullLabel(value);
    }

    // Selected values first, so a tick made before a search stays visible —
    // and can be un-ticked — when the search hides its neighbours.
    function matches() {
      const needle = term.toLowerCase();
      // Either half matches: "HKP" and "hetal" both find the same option.
      const hit = options.filter((o) =>
        !needle || fullLabel(o).toLowerCase().includes(needle));
      const chosen = hit.filter((o) => selected.has(o));
      return chosen.concat(hit.filter((o) => !selected.has(o)));
    }

    function summary() {
      if (!selected.size) return U.esc(spec.label) + ': all';
      if (selected.size === 1) {
        return U.esc(shownLabel(Array.from(selected)[0]));
      }
      return U.esc(spec.label) + ' <span class="gsp-ms-count">'
        + selected.size + '</span>';
    }

    function renderToggle() {
      root.querySelector('.gsp-ms-sum').innerHTML = summary();
      root.classList.toggle('gsp-ms-on', selected.size > 0);
    }

    function renderList() {
      const list = root.querySelector('.gsp-ms-list');
      if (!list) return;

      if (!options.length) {
        // Opened before the /filters/ request came back is not the same as
        // opened on a column with no values in it.
        list.innerHTML = '<div class="gsp-ms-note">'
          + (loaded ? 'Nothing to choose from.' : 'Loading…') + '</div>';
        return;
      }

      const hits = matches();
      // A thousand <label>s is a slow menu nobody reads to the end of. Show
      // a workable page of them and say how to reach the rest.
      const shown = hits.slice(0, LIST_LIMIT);
      list.innerHTML = (shown.length
        ? shown.map((o) => {
            const name = nameFor(o);
            // The code stays the first thing on the line — it is what the
            // sheet, the grid and the export all say — with the name after
            // it in the muted second voice.
            const text = spec.name_only && name
              ? '<span>' + U.esc(name) + '</span>'
              : name
              ? '<span class="gsp-ms-code">' + U.esc(o) + '</span>'
                + '<span class="gsp-ms-name">' + U.esc(name) + '</span>'
              : '<span>' + U.esc(o) + '</span>';
            return '<label class="gsp-ms-opt" title="' + U.esc(fullLabel(o))
              + '"><input type="checkbox" value="' + U.esc(o) + '"'
              + (selected.has(o) ? ' checked' : '') + '>' + text + '</label>';
          }).join('')
        : '<div class="gsp-ms-note">No match for “' + U.esc(term) + '”.</div>')
        + (hits.length > shown.length
          ? '<div class="gsp-ms-note">' + (hits.length - shown.length)
            + ' more — keep typing to narrow the list.</div>'
          : '');

      const act = root.querySelector('[data-act="all"]');
      if (act) {
        act.textContent = term ? 'Select ' + hits.length + ' matching'
                               : 'Select all';
        act.disabled = !hits.length;
      }
    }

    function setOpen(next) {
      open = next;
      root.classList.toggle('gsp-ms-open', open);
      root.querySelector('.gsp-ms-menu').hidden = !open;
      if (!open) return;
      renderList();
      const search = root.querySelector('.gsp-ms-search input');
      if (search) search.focus();
    }

    root.innerHTML = ''
      + '<button type="button" class="gsp-ms-toggle">'
      +   '<span class="gsp-ms-sum">' + summary() + '</span>'
      +   '<i class="fas fa-chevron-down gsp-ms-chev"></i>'
      + '</button>'
      + '<div class="gsp-ms-menu" hidden>'
      +   '<div class="gsp-ms-search"><i class="fas fa-search"></i>'
      +     '<input type="text" autocomplete="off" placeholder="Search '
      +       U.esc(spec.label) + '…"></div>'
      +   '<div class="gsp-ms-list"></div>'
      +   '<div class="gsp-ms-actions">'
      +     '<button type="button" class="gsp-ms-link" data-act="all">Select all</button>'
      +     '<button type="button" class="gsp-ms-link" data-act="none">Clear</button>'
      +   '</div>'
      + '</div>';

    // Ticking three boxes is one thought, not three reloads. The change is
    // announced once the ticking stops.
    const announce = U.debounce(() => onChange(spec.name, Array.from(selected)), 280);

    function apply() {
      renderToggle();
      announce();
    }

    root.querySelector('.gsp-ms-toggle').addEventListener('click', (event) => {
      event.stopPropagation();
      closeOthers(root);
      setOpen(!open);
    });

    const menu = root.querySelector('.gsp-ms-menu');
    menu.addEventListener('click', (event) => event.stopPropagation());

    menu.querySelector('.gsp-ms-search input').addEventListener('input', function () {
      term = this.value.trim();
      renderList();
    });

    menu.addEventListener('change', (event) => {
      const box = event.target.closest('input[type="checkbox"]');
      if (!box) return;
      if (box.checked) selected.add(box.value); else selected.delete(box.value);
      apply();
    });

    menu.querySelectorAll('[data-act]').forEach((button) => {
      button.addEventListener('click', () => {
        if (button.dataset.act === 'none') {
          selected.clear();
          term = '';
          const search = menu.querySelector('.gsp-ms-search input');
          if (search) search.value = '';
        } else {
          // With a search active this ticks the matches, which is what the
          // button says it will do — see renderList.
          matches().forEach((o) => selected.add(o));
        }
        renderList();
        apply();
      });
    });

    return {
      el: root,
      name: spec.name,
      close: () => { if (open) setOpen(false); },
      setOptions(values, names) {
        options = values || [];
        labels = names || {};
        loaded = true;
        // A selection made before the names arrived is still shown as a bare
        // code on the toggle until this redraws it.
        renderToggle();
        if (open) renderList();
      },
      clear() {
        if (!selected.size) return false;
        selected.clear();
        term = '';
        const search = root.querySelector('.gsp-ms-search input');
        if (search) search.value = '';
        renderToggle();
        if (open) renderList();
        return true;
      },
      /** Replace the selection from outside — the lease Year pills — without
          announcing it: the caller has already put it in its state. */
      set(values) {
        selected.clear();
        (values || []).forEach((v) => selected.add(String(v)));
        renderToggle();
        if (open) renderList();
      },
    };
  }

  /**
   * Build the filter bar — Month / Client / Head / Vendor / Coll. No. on the
   * Domestic screens, Month / Country / Vendor / Product Name on the
   * Subsidiaries ones — and keep ``state.filters`` in step with it.
   *
   * ``onChange(name, values)`` is handed an array. Every caller puts it
   * straight into state.filters, and GSP.queryString turns it into repeated
   * query parameters, which is what the API's _filter_values reads.
   *
   * Options come from the module's /filters/ endpoint, which returns the
   * distinct values within the caller's own scope — so a Coll. No. User's
   * Vendor list is their vendors, not everyone's.
   */
  function buildFilters(opts) {
    const mount = $(opts.mountId);
    if (!mount) return;

    mount.innerHTML = '';
    const controls = opts.filters.map((f) => {
      const control = multiFilter(f, opts.onChange);
      mount.appendChild(control.el);
      allFilters.push(control);
      return control;
    });
    // resetFilters() finds them again through the mount.
    mount._gspFilters = controls;

    U.api(opts.optionsUrl).then((data) => {
      // ``labels`` is the reserved key the endpoint puts the human names in —
      // see analytics.filter_options. Absent for every filter that has none.
      const labels = (data && data.labels) || {};
      controls.forEach((control) => {
        control.setOptions((data && data[control.name]) || [],
                           labels[control.name] || {});
      });
    }).catch(() => {
      // A filter bar that could not load its options still works as an
      // "all" — the grid below it is unaffected, so this is not worth a
      // toast. The controls are told so anyway, or an opened menu would sit
      // on "Loading…" for the life of the page.
      controls.forEach((control) => control.setOptions([]));
    });
  }

  /** Set one dropdown in a bar to `values`. Returns nothing: the caller reloads. */
  function setFilter(mountId, name, values) {
    const mount = $(mountId);
    (mount && mount._gspFilters || [])
      .filter((control) => control.name === name)
      .forEach((control) => control.set(values));
  }

  /** Clear every dropdown in a bar. Returns nothing: the caller reloads. */
  function resetFilters(mountId) {
    const mount = $(mountId);
    (mount && mount._gspFilters || []).forEach((control) => control.clear());
  }

  /* ═══ FILTER MODAL ════════════════════════════════════════════════════
     The dashboards' filter control: one button, one popup, one Apply.

     WHY THIS EXISTS ALONGSIDE buildFilters
     The inline dropdowns above (still used by the two register grids, where
     they work well against a table) turned out to be invisible to the people
     using the dashboards — nobody read a row of small buttons as "filters".
     This is the same selection expressed as something nobody can miss: a
     labelled button, a modal with the dimensions down one side and a
     searchable checkbox list down the other, and an explicit Apply.

     The explicit Apply is the substantive difference, not decoration. The
     inline controls applied on every tick, so there was no such thing as
     cancelling and no way to build a three-dimension selection without the
     page reloading twice on the way. Here the ticks are a draft until Apply,
     and Cancel genuinely cancels.

     ONE MODAL, MANY SELECTIONS
     The page filter and every panel's own filter share this one control. It
     is opened against a selection object and hands the applied copy back
     through a callback, so it holds no opinion about whose filter it is
     editing.

     cfg = { filters, optionsUrl }
  ═══════════════════════════════════════════════════════════════════════ */

  function filterModal(cfg) {
    const overlay = $('gspFilterModal');
    if (!overlay) return null;

    // Distinct values, fetched once and shared by every selection this
    // control edits — the page's and every panel's. Five panels each opening
    // the picker should not be five identical requests.
    let options = null;
    let labels = {};
    // { child: { filter: parent name, values: { value: parent value } } }
    // for a spec with a ``parent`` (Real Estate: State under Country).
    let parents = {};
    let loading = null;

    // The selection being edited, as { name: Set }, and where to send it.
    let draft = {};
    let onApply = null;
    let active = cfg.filters.length ? cfg.filters[0].name : null;
    let term = '';

    function specFor(name) {
      return cfg.filters.filter((f) => f.name === name)[0] || null;
    }

    function ensureOptions() {
      if (options) return Promise.resolve();
      if (loading) return loading;
      loading = U.api(cfg.optionsUrl).then((data) => {
        options = data || {};
        labels = (data && data.labels) || {};
        parents = (data && data.parents) || {};
      }).catch(() => {
        // An empty picker is still honest; the charts below are unaffected,
        // and the list says so rather than sitting on "Loading…" forever.
        options = {};
        labels = {};
        parents = {};
      });
      return loading;
    }

    /** The parent selection narrowing ``name``, or null when it is not. */
    function narrowedBy(name) {
      const link = parents[name];
      const picked = link && draft[link.filter];
      return picked && picked.size ? { link: link, picked: picked } : null;
    }

    // A child filter (State) lists only values whose parent (Country) is
    // ticked; with nothing ticked in the parent it lists everything.
    const valuesFor = (name) => {
      const all = (options && options[name]) || [];
      const narrow = narrowedBy(name);
      if (!narrow) return all;
      return all.filter((v) => narrow.picked.has(narrow.link.values[v]));
    };

    /** Drop child ticks the parent no longer allows (Country un-ticked). */
    function pruneChildren() {
      Object.keys(parents).forEach((name) => {
        if (!draft[name] || !narrowedBy(name)) return;
        const allowed = new Set(valuesFor(name));
        draft[name] = new Set(Array.from(draft[name]).filter((v) => allowed.has(v)));
      });
    }
    const nameFor = (name, value) => (labels[name] || {})[value] || '';

    function fullLabel(name, value) {
      const human = nameFor(name, value);
      return human ? value + ' — ' + human : String(value);
    }

    // A spec marked ``name_only`` (Buyer) shows the person, not the code: the
    // code is still what gets selected and sent, it is just not what is read.
    function shownLabel(name, value) {
      const spec = specFor(name);
      const human = nameFor(name, value);
      if (spec && spec.name_only && human) return human;
      return fullLabel(name, value);
    }

    const chosen = (name) => draft[name] || new Set();

    function totalChosen() {
      return Object.keys(draft).reduce((n, key) => n + draft[key].size, 0);
    }

    /* ── the dimension rail ── */

    function renderRail() {
      const rail = $('gspFmRail');
      rail.innerHTML = cfg.filters.map((spec) => {
        const count = chosen(spec.name).size;
        return '<button type="button" class="gsp-fm-tab'
          + (spec.name === active ? ' is-active' : '')
          + (count ? ' has-any' : '') + '" data-dim="' + U.esc(spec.name) + '">'
          + '<span>' + U.esc(spec.label) + '</span>'
          + (count ? '<span class="gsp-fm-tab-n">' + count + '</span>' : '')
          + '</button>';
      }).join('');
    }

    /* ── the value list ── */

    function matches() {
      const all = valuesFor(active);
      const needle = term.toLowerCase();
      // Either half of a labelled value matches: "HKP" and "hetal" both find
      // the same Coll. No.
      const hit = all.filter((v) =>
        !needle || fullLabel(active, v).toLowerCase().includes(needle));
      const picked = chosen(active);
      // Ticked first, so a tick made before a search stays visible — and can
      // be un-ticked — when the search hides its neighbours.
      return hit.filter((v) => picked.has(v))
        .concat(hit.filter((v) => !picked.has(v)));
    }

    // A dimension with thousands of distinct values is a menu nobody reads to
    // the end of. Show a workable page and say how to reach the rest.
    const LIST_CAP = 300;

    function renderList() {
      const list = $('gspFmList');
      const spec = specFor(active);
      if (!spec) { list.innerHTML = ''; return; }

      const search = $('gspFmSearch');
      if (search) search.placeholder = 'Search ' + spec.label + '…';

      if (options === null) {
        list.innerHTML = dots('Loading values…');
        return;
      }

      const all = valuesFor(active);
      const narrow = narrowedBy(active);
      const parentSpec = narrow && specFor(narrow.link.filter);
      const narrowNote = parentSpec
        ? '<div class="gsp-fm-note">Only the ' + U.esc(spec.label)
          + ' values of the ' + U.esc(parentSpec.label) + ' you ticked.</div>'
        : '';
      if (!all.length) {
        list.innerHTML = narrowNote
          ? narrowNote + '<div class="gsp-fm-note">No ' + U.esc(spec.label)
            + ' in your records for that ' + U.esc(parentSpec.label) + '.</div>'
          : '<div class="gsp-fm-note">No ' + U.esc(spec.label)
            + ' values in your records yet.</div>';
        return;
      }

      const hits = matches();
      const shown = hits.slice(0, LIST_CAP);
      const picked = chosen(active);

      list.innerHTML = narrowNote + (shown.length
        ? shown.map((value) => {
            const human = nameFor(active, value);
            const text = spec.name_only && human
              ? '<span>' + U.esc(human) + '</span>'
              : human
              ? '<span class="gsp-ms-code">' + U.esc(value) + '</span>'
                + '<span class="gsp-ms-name">' + U.esc(human) + '</span>'
              : '<span>' + U.esc(value) + '</span>';
            return '<label class="gsp-fm-opt" title="'
              + U.esc(fullLabel(active, value)) + '">'
              + '<input type="checkbox" class="gsp-chk" value="'
              + U.esc(value) + '"' + (picked.has(value) ? ' checked' : '')
              + '>' + text + '</label>';
          }).join('')
        : '<div class="gsp-fm-note">No ' + U.esc(spec.label)
          + ' matches “' + U.esc(term) + '”.</div>')
        + (hits.length > shown.length
          ? '<div class="gsp-fm-note">' + (hits.length - shown.length)
            + ' more — keep typing to narrow the list.</div>'
          : '');

      const all_ = $('gspFmSelectAll');
      if (all_) {
        all_.textContent = term ? 'Select ' + hits.length + ' matching'
                                : 'Select all ' + hits.length;
        all_.disabled = !hits.length;
      }
    }

    function renderFooter() {
      const n = totalChosen();
      const dims = Object.keys(draft).filter((k) => draft[k].size).length;
      $('gspFmCount').textContent = n
        ? n + ' value' + (n === 1 ? '' : 's') + ' across ' + dims
          + ' filter' + (dims === 1 ? '' : 's')
        : 'Nothing selected — the charts will cover every record';
    }

    function renderAll() {
      renderRail();
      renderList();
      renderFooter();
    }

    /* ── open / close ── */

    function close() {
      overlay.hidden = true;
      // This picker can be opened from on top of the panel settings card, so
      // it must not unlock the page's scroll while that card is still open.
      if (!document.querySelector('.lmodal-overlay.open')) {
        document.body.style.overflow = '';
      }
      onApply = null;
    }

    /**
     * Open the picker against a selection.
     *
     * ``selection`` is ``{name: [values]}`` and is copied, never mutated —
     * that copy is what makes Cancel a real cancel.
     */
    function open(selection, apply, look) {
      draft = {};
      cfg.filters.forEach((spec) => {
        draft[spec.name] = new Set((selection && selection[spec.name]) || []);
      });
      onApply = apply;
      term = '';
      const search = $('gspFmSearch');
      if (search) search.value = '';
      // Open on the dimension asked for (a per-dimension filter card), else
      // on the first that already carries a selection, so reopening lands
      // where the work is.
      const busy = cfg.filters.filter((s) => draft[s.name].size)[0];
      active = (look && look.focus && specFor(look.focus) ? look.focus : null)
        || (busy || cfg.filters[0] || {}).name || null;

      $('gspFmTitle').textContent = (look && look.title) || 'Filters';
      $('gspFmSub').textContent = (look && look.subtitle)
        || 'Tick what you want to see, then Apply.';

      overlay.hidden = false;
      document.body.style.overflow = 'hidden';
      renderAll();
      ensureOptions().then(renderAll);
      if (search) search.focus();
    }

    /* ── wiring, once ── */

    $('gspFmRail').addEventListener('click', function (event) {
      const tab = event.target.closest('[data-dim]');
      if (!tab) return;
      active = tab.dataset.dim;
      term = '';
      const search = $('gspFmSearch');
      if (search) search.value = '';
      renderAll();
    });

    $('gspFmList').addEventListener('change', function (event) {
      const box = event.target.closest('input[type="checkbox"]');
      if (!box) return;
      const set = draft[active] || (draft[active] = new Set());
      if (box.checked) set.add(box.value); else set.delete(box.value);
      renderRail();
      renderFooter();
    });

    $('gspFmSearch').addEventListener('input', function () {
      term = this.value.trim();
      renderList();
    });

    $('gspFmSelectAll').addEventListener('click', function () {
      const set = draft[active] || (draft[active] = new Set());
      // With a search active this ticks the matches, which is what the button
      // says it will do.
      matches().forEach((value) => set.add(value));
      renderAll();
    });

    $('gspFmClearOne').addEventListener('click', function () {
      draft[active] = new Set();
      renderAll();
    });

    $('gspFmClearAll').addEventListener('click', function () {
      Object.keys(draft).forEach((key) => { draft[key] = new Set(); });
      renderAll();
    });

    $('gspFmApply').addEventListener('click', function () {
      pruneChildren();
      const out = {};
      Object.keys(draft).forEach((key) => {
        if (draft[key].size) out[key] = Array.from(draft[key]);
      });
      const apply = onApply;
      close();
      if (apply) apply(out);
    });

    $('gspFmCancel').addEventListener('click', close);
    $('gspFmClose').addEventListener('click', close);

    overlay.addEventListener('click', function (event) {
      if (event.target === overlay) close();
    });

    // Capture, and the event stops here. The shared modal component also
    // listens for Escape on document and closes every .lmodal-overlay it
    // finds — which would take the panel settings card this picker was opened
    // from down with it. Capture guarantees this handler runs first whatever
    // order the scripts loaded in.
    document.addEventListener('keydown', function (event) {
      if (event.key !== 'Escape' || overlay.hidden) return;
      event.stopImmediatePropagation();
      close();
    }, true);

    return {
      open: open,
      close: close,
      /** "HKP — Hetal Keyur Patel" for a chip, once the names have loaded —
          or just the name, for a ``name_only`` filter such as Buyer. */
      label: shownLabel,
      /** The specs, so a caller can render chips without holding them too. */
      spec: specFor,
    };
  }

  /* ── query strings ──────────────────────────────────────────────────── */

  function queryString(state) {
    const params = new URLSearchParams();
    if (state.page) params.set('page', state.page);
    if (state.pageSize) params.set('page_size', state.pageSize);
    if (state.search) params.set('search', state.search);
    if (state.ordering) params.set('ordering', state.ordering);
    // A filter holds a list — the multi-select's whole selection — and each
    // value goes on the query string under the same name, which is how the
    // API reads it back. A bare string is still accepted: it is a selection
    // of one, and it is what a saved link from before the checkboxes holds.
    Object.keys(state.filters || {}).forEach((key) => {
      const value = state.filters[key];
      if (Array.isArray(value)) {
        value.forEach((one) => { if (one) params.append(key, one); });
      } else if (value) {
        params.set(key, value);
      }
    });
    return params.toString();
  }

  /* ═══ PAGE LOADER ═════════════════════════════════════════════════════
     The Logistics Performance upload loader — ring, title, indeterminate
     bar — for the waits in this module that leave nothing on screen moving:
     reading a workbook, writing the import, rebuilding a dashboard.

     The markup is built on first use, so no template has to carry it. The
     bar is indeterminate on purpose: each of these waits is one request
     that reports nothing until it returns, and a percentage would be
     invented.

     `delay` holds the loader back for that many milliseconds, so a request
     that answers quickly does not flash a curtain over the page. Calls
     nest: the loader stays up until every show() has had its hide().
  ═══════════════════════════════════════════════════════════════════════ */

  const loader = (function () {
    let el = null;
    let depth = 0;
    let timer = null;

    function build() {
      if (el) return el;
      el = document.createElement('div');
      el.className = 'gsp-loader';
      el.hidden = true;
      el.setAttribute('role', 'status');
      el.setAttribute('aria-live', 'polite');
      el.innerHTML = ''
        + '<div class="gsp-loader-card">'
        +   '<div class="gsp-loader-ring"><i class="fas fa-file-excel"></i></div>'
        +   '<div class="gsp-loader-title">Working…</div>'
        +   '<div class="gsp-loader-sub"></div>'
        +   '<div class="gsp-loader-bar"><span></span></div>'
        +   '<div class="gsp-loader-file"></div>'
        + '</div>';
      document.body.appendChild(el);
      return el;
    }

    function reveal() {
      timer = null;
      build().hidden = false;
      document.body.classList.add('gsp-locked');
    }

    /** opts = { title, sub, icon, file, delay } */
    function show(opts) {
      opts = opts || {};
      const node = build();
      node.querySelector('.gsp-loader-ring i').className =
        'fas ' + (opts.icon || 'fa-file-excel');
      node.querySelector('.gsp-loader-title').textContent =
        opts.title || 'Working…';
      node.querySelector('.gsp-loader-sub').textContent = opts.sub || '';
      node.querySelector('.gsp-loader-file').textContent = opts.file
        ? opts.file.name + '  ·  '
          + (opts.file.size / 1048576).toFixed(1) + ' MB'
        : '';

      depth += 1;
      if (!node.hidden || timer) return;
      if (opts.delay) timer = setTimeout(reveal, opts.delay);
      else reveal();
    }

    function hide() {
      depth = Math.max(0, depth - 1);
      if (depth) return;
      if (timer) { clearTimeout(timer); timer = null; }
      if (el) el.hidden = true;
      document.body.classList.remove('gsp-locked');
    }

    /** Show the loader for as long as `promise` is pending. */
    function during(promise, opts) {
      show(opts);
      return Promise.resolve(promise).finally(hide);
    }

    return { show: show, hide: hide, during: during };
  })();

  /**
   * Roll a figure in `el` from `from` to `to`, drawn by `render(value)` on
   * each frame — the lease cards' count-up. Anyone who has asked their
   * system for less motion gets the final figure straight away.
   */
  const calm = Boolean(window.matchMedia
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

  function countUp(el, from, to, render) {
    if (!el) return;
    if (calm || from === to || !isFinite(to)) {
      el.textContent = render(to);
      return;
    }
    const start = performance.now();
    const span = 850;
    function frame(now) {
      const t = Math.min(1, (now - start) / span);
      const eased = 1 - Math.pow(1 - t, 3);
      el.textContent = render(from + (to - from) * eased);
      if (t < 1) window.requestAnimationFrame(frame);
    }
    window.requestAnimationFrame(frame);
  }

  /** The Logistics Performance report's three-dot loader, as markup. */
  function dots(text) {
    return '<div class="gsp-dots-loader">'
      + '<div class="gsp-dots"><span></span><span></span><span></span></div>'
      + '<span>' + U.esc(text || 'Loading…') + '</span></div>';
  }

  /* ═══ UPLOAD CONTROLLER ═══════════════════════════════════════════════
     The Bulk Upload and Import Preview tabs, shared by all three uploads.

     Same two-step shape as the Grocery masters — parse to a preview, review,
     confirm — because that is what lets a 35-column file be rejected for a
     missing column before anything is written, and lets three bad rows be
     skipped without losing the other nine hundred.

     cfg = { uploadUrl, confirmUrl, cancelUrl, columns, previewFields,
             noun, onImported }
  ═══════════════════════════════════════════════════════════════════════ */

  function initUpload(cfg) {
    if (!$('dropZone') || typeof LogiTable === 'undefined') return null;

    const up = { preview: null, table: null };

    LogiTable.initDropZone({
      dropZoneId: 'dropZone',
      fileInputId: 'fileInput',
      onFile: takeFile,
    });

    buildSchemaTable();

    function takeFile(file) {
      LogiTable.handleFile(file, {
        nameId: 'fileSelectedName',
        sizeId: 'fileSelectedSize',
        rowId: 'fileSelectedRow',
        zoneId: 'dropZone',
        refId: 'uploadFileRef',
        onError: (msg) => U.toast(msg, true),
      });
    }

    /** The Column | Required | Description reference under the drop zone.
        Built from the same column list the server validates against, so it
        cannot describe a format the server would reject. */
    function buildSchemaTable() {
      const el = $('gspSchemaTable');
      if (!el) return;
      const head = '<div class="schema-row" style="background:var(--bg);'
        + 'font-size:11px;font-weight:600;text-transform:uppercase;'
        + 'letter-spacing:0.05em;color:var(--text-muted)">'
        + '<div>Column</div><div>Type</div><div>Notes</div></div>';

      const TYPE_NOTE = {
        date: 'Date — any common format, or an Excel date cell',
        decimal: 'Number — thousands separators and % signs are tolerated',
        int: 'Whole number',
        longtext: 'Free text',
        text: 'Text',
      };
      const TYPE_LABEL = {
        date: 'Date', decimal: 'Number', int: 'Number',
        longtext: 'Text', text: 'Text',
      };

      const rows = cfg.columns.map((column) => {
        const required = (cfg.requiredFields || []).includes(column.field);
        const badge = required
          ? '<span class="badge badge-red" style="font-size:10px">Required</span>'
          : '<span class="badge badge-blue" style="font-size:10px">'
            + U.esc(TYPE_LABEL[column.type] || 'Text') + '</span>';
        return '<div class="schema-row">'
          + '<div class="schema-col">' + U.esc(column.header) + '</div>'
          + '<div>' + badge + '</div>'
          + '<div class="schema-desc">'
          + U.esc(TYPE_NOTE[column.type] || 'Text')
          // A column-specific caveat — MIZZO's unnamed and repeated columns
          // carry one — goes under the type, not in place of it.
          + (column.note ? '<br><span class="gsp-schema-note">'
              + U.esc(column.note) + '</span>' : '')
          + '</div></div>';
      }).join('');

      el.insertAdjacentHTML('beforeend', head + rows);
    }

    /* ── tabs ── */

    function showTab(tabId) {
      document.querySelectorAll('.lm-tab-btn').forEach((b) => {
        b.classList.toggle('active', b.dataset.tab === tabId);
      });
      document.querySelectorAll('.lm-tab-content').forEach((c) => {
        c.classList.toggle('active', c.id === tabId);
      });
    }

    window.switchLmTab = function (tabId) {
      showTab(tabId);
      if (tabId === 'tab-list' && cfg.onShowList) cfg.onShowList();
    };

    window.onFileInput = function (input) {
      if (input.files[0]) takeFile(input.files[0]);
    };

    window.clearFile = function () {
      LogiTable.clearFile({
        rowId: 'fileSelectedRow', zoneId: 'dropZone',
        inputId: 'fileInput', refId: 'uploadFileRef',
      });
    };

    /* ── upload ── */

    window.submitUpload = function (btn) {
      const input = $('fileInput');
      const ref = $('uploadFileRef');
      const file = (input && input.files[0]) || (ref && ref._file) || null;
      if (!file) { U.toast('Please select a file first', true); return; }

      const form = new FormData();
      form.append('file', file);
      const original = btn.innerHTML;
      btn.innerHTML = '<span class="gs-spinner"></span> Checking the file…';
      btn.disabled = true;
      showFileError(null);
      loader.show({
        title: 'Reading your file…',
        sub: 'Every sheet is checked before anything is written. '
             + 'A large workbook can take a moment.',
        icon: 'fa-file-excel',
        file: file,
      });

      fetch(cfg.uploadUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'X-CSRFToken': U.csrfToken() },   // browser sets the boundary
        body: form,
      })
        .then((r) => r.json().then((d) => ({ ok: r.ok, data: d })))
        .then((res) => {
          if (!res.ok) throw new Error(res.data.message || 'Upload failed');
          up.preview = res.data;
          renderPreview(res.data);
          window.switchLmTab('tab-preview');
          U.toast('File checked — review before importing');
        })
        .catch((e) => {
          showFileError(e.message);
          U.toast('The file was not accepted', true);
        })
        .finally(() => {
          loader.hide();
          btn.innerHTML = original; btn.disabled = false;
        });
    };

    /**
     * A file-level rejection, shown where the file was chosen rather than as
     * a toast that disappears. A missing-column message is a list — one line
     * per column — and is the one error a user actually has to act on.
     */
    function showFileError(message) {
      const box = $('gspUploadError');
      if (!box) return;
      if (!message) { box.hidden = true; return; }
      const lines = String(message).split('\n').filter(Boolean);
      box.innerHTML = lines.length > 1
        ? '<i class="fas fa-circle-exclamation"></i><div><strong>'
          + U.esc(lines[0]) + '</strong><ul class="gsp-upload-errors">'
          + lines.slice(1).map((l) => '<li>' + U.esc(l) + '</li>').join('')
          + '</ul></div>'
        : '<i class="fas fa-circle-exclamation"></i><span>'
          + U.esc(message) + '</span>';
      box.hidden = false;
    }

    /* ── preview ── */

    const STATUS = {
      new: ['ok', 'fa-plus', 'Insert'],
      update: ['upd', 'fa-rotate', 'Update'],
      error: ['err', 'fa-times', 'Rejected'],
      duplicate: ['dup', 'fa-clone', 'Duplicate'],
      review: ['rev', 'fa-spell-check', 'Check'],
    };

    /* ── corrections ──
       One line per value a master does not know, each with a choice:
       a master name (the closest one preselected), add it to the master
       as typed, or skip the rows. Held here and sent with Confirm. */

    function renderCorrections(summary) {
      const box = $('gspCorrections');
      if (!box) return;
      const list = summary.corrections || [];
      up.corrections = {};
      if (!list.length) { box.hidden = true; box.innerHTML = ''; return; }

      const choices = summary.choices || {};
      box.innerHTML = '<div class="gsp-corr-hdr"><i class="fas fa-spell-check"></i>'
        + '<div><strong>' + list.length + ' value' + (list.length === 1 ? '' : 's')
        + ' not in the ' + U.esc(list[0].label) + '</strong>'
        + '<small>Choose the correct name for each — the rows are imported '
        + 'with your choice. “Skip” leaves them out, with the reason in the '
        + 'skipped-rows report.</small></div></div>'
        + '<div class="gsp-corr-list">' + list.map((c, i) => {
          const others = (choices[c.field] || [])
            .filter((n) => c.suggestions.indexOf(n) === -1);
          const opts = c.suggestions.map((n, j) =>
              '<option value="replace:' + U.esc(n) + '"' + (j === 0 ? ' selected' : '')
              + '>' + U.esc(n) + (j === 0 ? '  (suggested)' : '') + '</option>').join('')
            + (others.length ? '<optgroup label="Other ' + U.esc(c.header) + 's">'
              + others.map((n) => '<option value="replace:' + U.esc(n) + '">'
                + U.esc(n) + '</option>').join('') + '</optgroup>' : '')
            + '<option value="add">Add “' + U.esc(c.value) + '” as a new '
            + U.esc(c.header) + '</option>'
            + '<option value="skip"' + (c.suggestions.length ? '' : ' selected')
            + '>Skip these rows</option>';
          return '<div class="gsp-corr-row">'
            + '<div class="gsp-corr-typed"><span class="gsp-corr-bad">'
            + U.esc(c.value) + '</span><small>' + c.rows + ' row'
            + (c.rows === 1 ? '' : 's') + ' · e.g. row ' + c.first_rows.join(', ')
            + '</small></div>'
            + '<i class="fas fa-arrow-right gsp-corr-arrow"></i>'
            + '<select class="form-input gsp-corr-pick" data-corr="' + i + '">'
            + opts + '</select></div>';
        }).join('') + '</div>';
      box.hidden = false;

      function read() {
        up.corrections = {};
        box.querySelectorAll('[data-corr]').forEach((sel) => {
          const c = list[Number(sel.dataset.corr)];
          const v = sel.value;
          const choice = v === 'add' ? { action: 'add' }
                       : v === 'skip' ? { action: 'skip' }
                       : { action: 'replace', value: v.slice('replace:'.length) };
          (up.corrections[c.field] || (up.corrections[c.field] = {}))[c.value] = choice;
        });
        renderConfirmInfo(summary);
      }
      box.onchange = read;
      read();
    }

    /** How many "review" rows the current choices will import. */
    function reviewImported(summary) {
      let n = 0;
      (summary.corrections || []).forEach((c) => {
        const choice = ((up.corrections || {})[c.field] || {})[c.value];
        if (choice && choice.action !== 'skip') n += c.rows;
      });
      // A row can carry more than one unknown value; this is the per-value
      // count, which is exact for the one corrected column the registers have.
      return Math.min(n, summary.review || 0);
    }

    function renderConfirmInfo(summary) {
      const info = $('confirmInfo');
      if (!info) return;
      const fixed = reviewImported(summary);
      const skipped = (summary.error || 0) + (summary.duplicate || 0)
        + ((summary.review || 0) - fixed);
      info.innerHTML = '<strong>' + ((summary.new || 0) + fixed) + '</strong> to insert'
        + (fixed ? ' (' + fixed + ' corrected)' : '') + ' · '
        + '<strong>' + (summary.update || 0) + '</strong> to update · '
        + '<strong>' + skipped + '</strong> skipped'
        + (summary.duplicate ? ' (' + summary.duplicate + ' duplicate)' : '');
    }

    function reportUrl(token) {
      const btn = $('gspReportBtn');
      return btn && token ? btn.dataset.url.replace('TOKEN', token) : '';
    }

    /** After an import: what went in, what did not, and the report link —
        on the list tab, where the user lands, rather than in a toast. */
    function showResult(data) {
      const host = $('tab-list');
      if (!host) return;
      let box = $('gspImportResult');
      if (!box) {
        box = document.createElement('div');
        box.id = 'gspImportResult';
        box.className = 'gsp-import-result';
        host.insertBefore(box, host.firstChild);
      }
      const parts = [data.created + ' inserted', data.updated + ' updated'];
      if (data.corrected) parts.push(data.corrected + ' corrected');
      if (data.rejected) parts.push(data.rejected + ' rejected');
      if (data.duplicates) parts.push(data.duplicates + ' duplicate');
      if (data.not_corrected) parts.push(data.not_corrected + ' not corrected');
      if (data.masters_added) parts.push(data.masters_added + ' added to the master');
      const link = data.report_token
        ? ' <a class="btn btn-ghost btn-sm" href="' + U.esc(reportUrl(data.report_token))
          + '"><i class="fas fa-file-excel"></i> Download skipped rows with remarks</a>'
        : '';
      box.className = 'gsp-import-result' + (data.failed ? ' has-skips' : '');
      box.innerHTML = '<i class="fas ' + (data.failed ? 'fa-circle-info' : 'fa-circle-check')
        + '"></i><span><strong>Import finished:</strong> ' + U.esc(parts.join(' · '))
        + '.</span>' + link
        + '<button type="button" class="gsp-import-x" title="Dismiss">&times;</button>';
      box.hidden = false;
      box.querySelector('.gsp-import-x').onclick = () => { box.hidden = true; };
    }

    function statusBadge(row) {
      const info = STATUS[row.status] || STATUS.error;
      return '<span class="prev-status ' + info[0] + '">'
        + '<i class="fas ' + info[1] + '"></i> ' + info[2] + '</span>';
    }

    function renderPreview(data) {
      const rows = data.rows || [];
      const summary = data.summary || {};
      LogiTable.animateVal($('prevTotal'), summary.total || 0);
      LogiTable.animateVal($('prevNew'), summary.new || 0);
      LogiTable.animateVal($('prevUpdate'), summary.update || 0);
      LogiTable.animateVal($('prevError'), summary.error || 0);
      if ($('prevDuplicate')) LogiTable.animateVal($('prevDuplicate'), summary.duplicate || 0);
      if ($('prevReview')) LogiTable.animateVal($('prevReview'), summary.review || 0);
      renderCorrections(summary);

      const report = $('gspReportBtn');
      if (report) {
        const skips = (summary.error || 0) + (summary.duplicate || 0) + (summary.review || 0);
        report.hidden = !skips;
        report.href = reportUrl(data.token);
      }

      const note = $('gspPreviewNote');
      if (note) {
        const parts = [];
        if (data.truncated) {
          parts.push('Showing the first ' + data.preview_limit + ' of '
            + summary.total + ' rows. Confirming imports all of them.');
        }
        if ((summary.extra_columns || []).length) {
          parts.push('Ignored extra column(s): '
            + summary.extra_columns.join(', ') + '.');
        }
        note.textContent = parts.join(' ');
        note.hidden = !parts.length;
      }

      if (up.table) {
        up.table.setData(rows);
      } else {
        const dataColumns = cfg.previewFields.map((field) => {
          const column = cfg.columns.find((c) => c.field === field);
          return {
            key: field,
            label: column.header,
            width: '1fr',
            sortable: true,
            searchable: true,
            value: (r) => (r.values || {})[field] || '',
            render: (r) => {
              const value = (r.values || {})[field];
              return value === null || value === undefined || value === ''
                ? '<span class="tbl-sub">—</span>' : U.esc(String(value));
            },
          };
        });

        up.table = LogiTable.createDataTable({
          mount: 'previewBody',
          data: rows,
          pageSize: 15,
          perPage: [15, 25, 50, 100],
          search: true,
          rowClass: (r) => (STATUS[r.status] || STATUS.error)[0],
          filters: [
            { key: 'all', label: 'All', test: () => true },
            { key: 'new', label: 'Insert', test: (r) => r.status === 'new' },
            { key: 'upd', label: 'Update', test: (r) => r.status === 'update' },
            { key: 'err', label: 'Rejected', test: (r) => r.status === 'error' },
            { key: 'dup', label: 'Duplicate', test: (r) => r.status === 'duplicate' },
            { key: 'rev', label: 'Need correction', test: (r) => r.status === 'review' },
          ],
          columns: [
            { key: 'row', label: 'Row', width: '64px', sortable: true,
              value: (r) => r.row, className: 'prev-row-num' },
          ].concat(dataColumns, [
            { key: 'status', label: 'Action', width: '110px', sortable: true,
              value: (r) => r.status, render: statusBadge },
            { key: 'message', label: 'Remark', width: '1.8fr',
              sortable: true, searchable: true,
              value: (r) => r.message || '',
              render: (r) => {
                if (!r.message) return '<span class="tbl-sub">—</span>';
                const colour = r.status === 'error' ? 'var(--red)'
                  : r.status === 'duplicate' || r.status === 'review'
                    ? 'var(--amber, #b45309)' : 'var(--text-muted)';
                return '<span style="font-size:12px;color:' + colour + '">'
                  + U.esc(r.message) + '</span>';
              } },
          ]),
        });
      }

      renderConfirmInfo(summary);
    }

    /* ── confirm / cancel ── */

    window.confirmImport = function (btn) {
      if (!up.preview) {
        U.toast('No preview to import — upload a file first', true);
        return;
      }
      const original = btn.innerHTML;
      btn.innerHTML = '<span class="gs-spinner"></span> Importing…';
      btn.disabled = true;
      const summary = up.preview.summary || {};
      const writing = (summary.new || 0) + (summary.update || 0);
      loader.show({
        title: 'Importing rows…',
        sub: writing
          ? 'Writing ' + writing.toLocaleString('en-IN')
            + ' row' + (writing === 1 ? '' : 's') + ' to the register.'
          : 'Writing the checked rows to the register.',
        icon: 'fa-database',
      });

      U.api(cfg.confirmUrl, {
        method: 'POST',
        body: JSON.stringify({ token: up.preview.token,
                               corrections: up.corrections || {} }),
      })
        .then((data) => {
          U.toast(data.created + ' inserted · ' + data.updated + ' updated'
            + (data.failed ? ' · ' + data.failed + ' skipped' : ''));
          showResult(data);
          up.preview = null;
          window.clearFile();
          showTab('tab-list');
          if (cfg.onImported) cfg.onImported(data);
        })
        .catch((e) => U.toast(failure(e, 'Import failed'), true))
        .finally(() => {
          loader.hide();
          btn.innerHTML = original; btn.disabled = false;
        });
    };

    window.cancelImport = function () {
      up.preview = null;
      window.clearFile();
      // Fire and forget — dropping the server-side preview is housekeeping,
      // and the user has already moved on.
      U.api(cfg.cancelUrl, { method: 'POST', body: '{}' }).catch(() => {});
      window.switchLmTab('tab-upload');
      U.toast('Import cancelled');
    };

    return up;
  }

  /**
   * The message a GSP endpoint actually sent, else GSUtil's best effort.
   *
   * Every write endpoint in this module answers a refusal with
   * ``{success: false, message: "..."}`` and, where it can, per-field
   * ``errors``. GSUtil.errorMessage does not know that envelope and would
   * render it as "message: Nothing was saved — …", so the sentence written
   * for the user is preferred here and the generic walk kept as the fallback
   * for a 500 or a DRF ``detail``.
   */
  function failure(err, fallback) {
    const body = err && err.body;
    if (body && typeof body.message === 'string' && body.message) {
      return body.message;
    }
    return U.errorMessage(err, fallback);
  }

  return {
    money: money,
    moneyShort: moneyShort,
    percent: percent,
    failure: failure,
    compact: compact,
    cell: cell,
    alignClass: alignClass,
    buildFilters: buildFilters,
    resetFilters: resetFilters,
    setFilter: setFilter,
    filterModal: filterModal,
    queryString: queryString,
    initUpload: initUpload,
    loader: loader,
    dots: dots,
    countUp: countUp,
  };
})();
