/* ═══════════════════════════════════════════════════════════════════════
   gsp_dashboard.js — the Domestic and Subsidiaries Purchase dashboards.

   One script for both. They ask the same questions of differently shaped
   sheets, so the difference between them is data — which dimensions may be
   grouped by, and which panels the page starts with — and both arrive in
   GSP_DASH from views_pages.

   THREE THINGS THIS PAGE DOES DIFFERENTLY FROM THE ONE IT REPLACED

   1. Filtering is a button, not a row of dropdowns, and it applies on Apply.
      The inline controls were invisible to the people using this screen, and
      because they applied on every tick there was no way to build a
      multi-dimension selection without reloading on the way. GSP.filterModal
      holds the ticks as a draft; this file holds the applied copy.

   2. Charts do not draw until something is applied. The three cards do —
      they are the headline anyone wants before they start narrowing, and a
      page that shows nothing at all on arrival reads as broken. "Show all
      data" applies an empty filter, so the whole picture is one click away
      rather than unreachable.

   3. Every panel is configured independently — dimension, metric, chart
      type, ordering, cap — and either follows the page filter or carries its
      own. Each panel therefore fetches its own data from the panel endpoint,
      which is why that endpoint returns every metric on every group: moving
      a panel from order value to saving, or from a pie to a table, is a
      redraw rather than another request.

   The layout is remembered in this browser only. It is a per-person view of
   a shared register, not a shared configuration — one person rearranging
   their charts must not rearrange everybody's.

   Chart.js is loaded from the same CDN as the Grocery dashboard so the two
   share one cached copy. If it fails to load, the cards, the tables and every
   figure on the page are still correct — only the drawn charts fall back to a
   message.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  if (typeof GSP_DASH === 'undefined') return;

  const U = window.GSUtil;
  const cfg = GSP_DASH;
  const $ = (id) => document.getElementById(id);

  const hasChart = () => typeof Chart !== 'undefined';

  // The livelier treatment — cards that count up, gradient charts that drill
  // into the page filter on click, panels that expand and download. Started
  // on the ORIX and MIZZO lease dashboards; the purchase dashboards opt in
  // with ``rich: true`` in GSP_DASH. The data and endpoints are the same.

  const RICH = Boolean(cfg.rich) || String(cfg.variant || '').startsWith('lease-');

  // Nobody who has asked their system for less motion gets count-ups,
  // staggered bars or rings that fill.
  const CALM = Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);

  // Order value, saving and saving % are what a purchase register is about.
  // A register that is not one — the Real Estate portfolio — sets
  // ``savings: false``: the three purchase cards and the table's Saving in %
  // column go, and its cards come wholly from cfg.extraCards.
  const SAVINGS = cfg.savings !== false;

  // A filter that shares its name with a panel's dimension is what lets a
  // clicked bar become a page filter. Quarter and MLA No. have no filter of
  // their own, so their panels do not offer the click.
  const filterByName = {};
  cfg.filters.forEach((f) => { filterByName[f.name] = f; });

  /* ── palette ────────────────────────────────────────────────────────── */

  // The Grocery module's CSS tokens, so the charts belong to the same design
  // system as the tables around them.
  const COLOR = {
    blue: '#0076c8', teal: '#00c2a8', green: '#10b981',
    amber: '#f59e0b', red: '#ef4444', purple: '#8b5cf6',
    slate: '#64748b', navy: '#0b1f3a',
  };
  const SERIES = [COLOR.blue, COLOR.teal, COLOR.amber, COLOR.purple,
                  COLOR.green, COLOR.red, COLOR.slate, COLOR.navy];

  /* ── lookups from the server's own lists ────────────────────────────── */

  const dimensionByName = {};
  cfg.dimensions.forEach((d) => { dimensionByName[d.name] = d; });

  const metricByName = {};
  cfg.metrics.forEach((m) => { metricByName[m.name] = m; });

  const chartByName = {};
  cfg.chartTypes.forEach((c) => { chartByName[c.name] = c; });

  /* ── state ──────────────────────────────────────────────────────────── */

  const STORE_KEY = 'gsp.dashboard.' + cfg.variant + '.v1';

  const state = {
    // The applied page filter, as { name: [values] }.
    filters: {},
    // Has anything been applied yet? The charts wait for this — see the note
    // at the top. "Show all data" sets it with an empty filter.
    applied: false,
    panels: [],
  };

  // Live Chart.js instances, by panel id, so a redraw destroys its
  // predecessor rather than stacking canvases.
  const charts = {};

  // The rows each panel last drew, by panel id — what a click on a bar or a
  // table row is resolved against.
  const drawn = {};

  // The number each card last showed, by label, so a filter change counts
  // from the old figure to the new one rather than from zero.
  const shown = {};

  let picker = null;
  let nextId = 1;

  /* ── panel configs ──────────────────────────────────────────────────── */

  function freshId() {
    return 'p' + (nextId++);
  }

  /**
   * A panel config with every field present and legal.
   *
   * Anything unrecognised falls back rather than throwing: these objects come
   * out of localStorage, which may hold a layout saved before a dimension was
   * renamed or a chart type retired. A stale layout should degrade to a
   * working panel, not to a broken page.
   */
  function normalise(raw) {
    const dimension = dimensionByName[raw.dimension]
      ? raw.dimension : cfg.dimensions[0].name;
    const spec = dimensionByName[dimension];
    return {
      id: raw.id || freshId(),
      title: raw.title || spec.label,
      dimension: dimension,
      metric: metricByName[raw.metric] ? raw.metric : 'value',
      chart: chartByName[raw.chart] ? raw.chart : 'column',
      order: raw.order || spec.order || 'value',
      limit: raw.limit === null || raw.limit === undefined
        ? null : Number(raw.limit),
      wide: Boolean(raw.wide),
      scope: raw.scope === 'own' ? 'own' : 'global',
      filters: raw.filters && typeof raw.filters === 'object' ? raw.filters : {},
    };
  }

  function defaultPanels() {
    nextId = 1;
    return cfg.defaultPanels.map((p) => normalise({ ...p }));
  }

  function loadPanels() {
    let saved = null;
    try {
      saved = JSON.parse(window.localStorage.getItem(STORE_KEY) || 'null');
    } catch (e) {
      // A private window, blocked site data, or something else's key at this
      // name. The default layout is a perfectly good answer.
      saved = null;
    }
    if (!saved || !Array.isArray(saved.panels) || !saved.panels.length) {
      return defaultPanels();
    }
    // Keep ids climbing past anything restored, or a new panel would collide
    // with a saved one.
    saved.panels.forEach((p) => {
      const n = Number.parseInt(String(p.id || '').replace(/\D/g, ''), 10);
      if (n && n >= nextId) nextId = n + 1;
    });
    return saved.panels.map(normalise);
  }

  function savePanels() {
    try {
      window.localStorage.setItem(STORE_KEY,
        JSON.stringify({ panels: state.panels }));
    } catch (e) {
      // Nothing to do and nothing worth saying — the layout simply will not
      // survive a reload, and every chart on the page still works.
    }
  }

  const panelById = (id) => state.panels.find((p) => p.id === id) || null;

  /* ── filters ────────────────────────────────────────────────────────── */

  /**
   * Plus whatever the host page adds to every request — on Real Estate, the
   * Live / Uploaded / All switch. Optional: GSP itself sets no baseQuery.
   */
  function withBase(query) {
    const extra = typeof cfg.baseQuery === 'function' ? cfg.baseQuery() : '';
    return [query, extra].filter(Boolean).join('&');
  }

  /** The query string one panel should be fetched with. */
  function panelQuery(panel) {
    const filters = panel.scope === 'own' ? panel.filters : state.filters;
    return withBase(GSP.queryString({ filters: filters }));
  }

  function countFilters(filters) {
    return Object.keys(filters || {})
      .reduce((n, key) => n + (filters[key] || []).length, 0);
  }

  const plural = (n) => (n === 1 ? '' : 's');

  // The icon on each per-dimension filter card. Anything not listed — a
  // dimension added later — gets the plain filter icon rather than nothing.
  const FILTER_ICONS = {
    month: 'fa-calendar-days', year: 'fa-calendar', client: 'fa-building',
    amended_head: 'fa-layer-group', vendor: 'fa-truck', vendor_name: 'fa-truck',
    coll_no: 'fa-user-tie', country: 'fa-globe', product_name: 'fa-box',
    lessee_name: 'fa-user', type: 'fa-tags', make: 'fa-industry',
    asset: 'fa-laptop', payment_released: 'fa-money-check-dollar',
  };

  /** One card per filter dimension — drawn once. */
  function renderFilterCards() {
    $('gspFilterGrid').insertAdjacentHTML('beforeend', cfg.filters.map((spec) =>
      '<button type="button" class="gsp-filter-btn" data-filter-dim="'
      + U.esc(spec.name) + '">'
      + '<span class="gsp-filter-btn-icon"><i class="fas '
      +   (spec.icon || FILTER_ICONS[spec.name] || 'fa-filter') + '"></i></span>'
      + '<span class="gsp-filter-btn-text">'
      +   '<strong>' + U.esc(spec.label) + '</strong>'
      +   '<small data-hint="1">All</small>'
      + '</span>'
      + '<span class="gsp-filter-btn-count" data-count="1" hidden>0</span>'
      + '</button>').join(''));
  }

  /** What each dimension card says: All, the one value, or how many. */
  function filterHint(name, values) {
    const n = values.length;
    if (!n) return 'All';
    if (n === 1) return picker ? picker.label(name, values[0]) : values[0];
    return n + ' selected';
  }

  function syncFilterCards() {
    cfg.filters.forEach((spec) => {
      const card = $('gspFilterGrid')
        .querySelector('[data-filter-dim="' + spec.name + '"]');
      if (!card) return;
      const values = state.filters[spec.name] || [];
      const n = values.length;
      card.classList.toggle('is-on', n > 0);
      const count = card.querySelector('[data-count]');
      count.hidden = n === 0;
      count.textContent = n;
      const hint = card.querySelector('[data-hint]');
      hint.textContent = filterHint(spec.name, values);
      hint.title = n ? values.map((v) =>
        (picker ? picker.label(spec.name, v) : v)).join(', ') : '';
    });
  }

  function renderFilterBar() {
    const n = countFilters(state.filters);
    syncQuickFilter();
    syncFilterCards();

    // Chips: one per applied value, each removable on its own. Seeing and
    // dropping one filter should not mean reopening the modal.
    const chips = $('gspFilterChips');
    if (!n) {
      chips.innerHTML = state.applied
        ? '<span class="gsp-chip-none">No filters — showing every record</span>'
        : '';
      return;
    }
    chips.innerHTML = cfg.filters.map((spec) => {
      const values = state.filters[spec.name] || [];
      return values.map((value) =>
        '<span class="gsp-chip"><span class="gsp-chip-dim">'
        + U.esc(spec.label) + '</span>'
        + U.esc(picker ? picker.label(spec.name, value) : value)
        + '<button type="button" class="gsp-chip-x" data-drop="'
        + U.esc(spec.name) + '" data-value="' + U.esc(value)
        + '" title="Remove this filter">&times;</button></span>').join('');
    }).join('');
  }

  /**
   * Refetch the cards and every panel under the page loader.
   *
   * The loader waits a quarter of a second before it shows, so a quick
   * answer changes the page without a curtain flashing over it; a slow one —
   * a big register, several panels — gets the Logistics Performance loader
   * rather than a page that looks as if the click did nothing.
   */
  function refreshAll(title) {
    const count = state.applied ? state.panels.length : 0;
    return GSP.loader.during(Promise.all([loadCards(), loadAllPanels()]), {
      title: title || 'Building your dashboard…',
      sub: count
        ? 'Fetching the totals and ' + count + ' chart'
          + plural(count) + ' for this selection.'
        : 'Fetching the totals for this selection.',
      icon: 'fa-chart-pie',
      delay: 250,
    });
  }

  function applyFilters(filters) {
    state.filters = filters || {};
    state.applied = true;
    renderFilterBar();
    showPanels();
    return refreshAll();
  }

  function dropOneFilter(name, value) {
    const left = (state.filters[name] || []).filter((v) => v !== value);
    if (left.length) state.filters[name] = left;
    else delete state.filters[name];
    renderFilterBar();
    return refreshAll('Updating the dashboard…');
  }

  function showAll() {
    applyFilters({});
    U.toast('Showing every record in scope');
  }

  /**
   * A click on a bar, slice or table row: filter the page to that one value,
   * or — clicked again — drop it. Only panels that follow the page filter
   * drill, since a panel with its own filter is deliberately detached from
   * the page's.
   */
  function canDrill(panel) {
    return RICH && panel.scope !== 'own' && Boolean(filterByName[panel.dimension]);
  }

  function drill(panel, index) {
    const name = (drawn[panel.id] || [])[index]?.name;
    if (name === null || name === undefined || name === '') {
      return;
    }
    const value = String(name);
    const spec = filterByName[panel.dimension];
    const next = { ...state.filters };
    const current = next[panel.dimension] || [];

    if (current.length === 1 && current[0] === value) {
      delete next[panel.dimension];
      U.toast(spec.label + ' filter removed');
    } else {
      next[panel.dimension] = [value];
      U.toast('Filtered to ' + spec.label + ': '
        + (picker ? picker.label(panel.dimension, value) : value));
    }
    applyFilters(next);
  }

  /* ── the three cards ────────────────────────────────────────────────── */

  /**
   * Total Order Value, Total Saving, Saving in %.
   *
   * Shown from the first load, filtered or not — see the note at the top.
   * The money tiles read as magnitudes (₹4.82 Cr) with the exact figure on
   * the title: a card is read at a glance, and eight digits are not.
   */
  function renderCards(cards) {
    const tiles = !SAVINGS ? [] : [
      { label: 'Total Order Value',
        value: GSP.moneyShort(cards.total_order_value),
        exact: GSP.money(cards.total_order_value),
        icon: 'fas fa-indian-rupee-sign', tone: 'blue' },
      { label: 'Total Saving',
        value: GSP.moneyShort(cards.total_saving),
        exact: GSP.money(cards.total_saving),
        icon: 'fas fa-piggy-bank', tone: 'green' },
      { label: 'Saving in %', value: GSP.percent(cards.saving_in_percent),
        exact: GSP.percent(cards.saving_in_percent),
        icon: 'fas fa-percent',
        // Amber below 5%: the number is the point of the dashboard, so a weak
        // one should not look the same as a strong one.
        tone: savingTone(cards.saving_in_percent) },
    ];

    // The lease dashboards add their own cards after these three — Total
    // Lease Value, Annual Rental, Stamping … — each summing one column the
    // server totalled in the same query. "row_count" is the record count the
    // primary cards already carry.
    if (SAVINGS) {
      tiles[0].raw = cards.total_order_value;
      tiles[1].raw = cards.total_saving;
      tiles[2].raw = cards.saving_in_percent;
      tiles[0].format = tiles[1].format = 'money';
      tiles[2].format = 'percent';
    }

    const leases = num(cards.row_count);
    (cfg.extraCards || []).forEach((card) => {
      const raw = card.key === 'row_count'
        ? cards.row_count : cards.extra?.[card.key];
      tiles.push({
        label: card.label,
        value: shortValue(card.format, raw),
        exact: formatValue(card.format, raw),
        icon: card.icon, tone: card.tone,
        raw: raw, format: card.format,
        // What one lease carries on average — the figure the total alone
        // hides, and the one a renewal conversation starts from.
        hint: extraCardHint(card, raw, leases),
      });
    });

    if (!RICH) {
      $('gspCards').innerHTML = tiles.map((t) => `
        <div class="gs-kpi">
          <span class="gs-kpi-icon gs-tone-${t.tone}"><i class="${t.icon}"></i></span>
          <span class="gs-kpi-body">
            <span class="gs-kpi-value" title="${U.esc(t.exact)}">${U.esc(t.value)}</span>
            <span class="gs-kpi-label">${U.esc(t.label)}</span>
          </span>
        </div>`).join('');
    } else {
      $('gspCards').innerHTML = tiles.map((t, i) => `
        <div class="gs-kpi gsp-kpi-rich gsp-accent-${t.tone}" style="--i:${i}"
             title="${U.esc(t.label)}: ${U.esc(t.exact)}">
          <span class="gs-kpi-icon gs-tone-${t.tone}"><i class="${t.icon}"></i></span>
          <span class="gs-kpi-body">
            <span class="gs-kpi-label">${U.esc(t.label)}</span>
            <span class="gs-kpi-value" data-tile="${i}">${U.esc(t.value)}</span>
            <span class="gsp-kpi-exact">${U.esc(t.exact)}</span>
            ${t.hint ? `<span class="gsp-kpi-hint">${U.esc(t.hint)}</span>` : ''}
          </span>
        </div>`).join('');

      tiles.forEach((t, i) => {
        if (t.raw === null || t.raw === undefined) return;
        const el = $('gspCards').querySelector('[data-tile="' + i + '"]');
        const to = num(t.raw);
        GSP.countUp(el, shown[t.label] === undefined ? 0 : shown[t.label], to,
          (v) => shortValue(t.format, t.format === 'count' ? Math.round(v) : v));
        shown[t.label] = to;
      });
    }

    const rows = $('gspRowCount');
    if (rows) rows.textContent = (cards.row_count || 0).toLocaleString('en-IN');
    setHeroStat('gspHeroLeases', leases.toLocaleString('en-IN'));
    // The purchase dashboards' header figures.
    setHeroStat('gspHeroRows', leases.toLocaleString('en-IN'));
    setHeroStat('gspHeroValue', GSP.moneyShort(cards.total_order_value));
    setHeroStat('gspHeroSaving', GSP.percent(cards.saving_in_percent));
  }

  function savingTone(percent) {
    if (percent === null) return 'slate';
    return Number(percent) >= 5 ? 'teal' : 'amber';
  }

  function extraCardHint(card, raw, leases) {
    if (card.key === 'row_count') return 'in the current selection';
    return leases && card.format === 'money'
      ? '≈ ' + GSP.moneyShort(num(raw) / leases) + ' per lease' : '';
  }

  /** One of the live figures in the lease page header, if it has them. */
  function setHeroStat(id, text) {
    const el = $(id);
    if (el) el.textContent = text;
  }

  function loadCards() {
    const query = withBase(GSP.queryString({ filters: state.filters }));
    return U.api(cfg.cardsUrl + (query ? '?' + query : ''))
      .then((data) => {
        $('gspAsOf').textContent = 'as of ' + U.dateText(data.as_of);
        renderCards(data.cards);
        if (data.timeline) renderLifecycle(data.timeline);
        showError(null);
      })
      .catch((e) => {
        $('gspCards').innerHTML = '';
        showError(U.errorMessage(e, 'Could not load the totals.'));
      });
  }

  /**
   * The lease lifecycle strip: one box per stage (how many leases reached
   * it, how many are still waiting) with the average days between stages on
   * the arrows. Recalculated with the cards, so it follows the page filter.
   */
  // PO → Invoice → Delivery → Payment, in the order lease.py lists them.
  const STAGE_ICONS = ['fa-file-signature', 'fa-file-invoice', 'fa-truck-fast',
                       'fa-money-check-dollar'];
  const RING = 2 * Math.PI * 20;   // circumference of the r=20 progress ring

  function stageState(total, reached, pending) {
    if (!total || !reached) return ' is-empty';
    return pending ? ' is-partial' : ' is-done';
  }

  function gapArrow(gap) {
    if (!gap) return '';
    const days = gap.avg_days === null ? '—' : U.esc(String(gap.avg_days)) + ' d';
    return '<div class="gsp-stage-gap" title="Average over '
      + num(gap.samples).toLocaleString('en-IN') + ' lease(s) with both dates">'
      + '<span class="gsp-gap-line"><i class="fas fa-chevron-right"></i></span>'
      + '<span class="gsp-gap-chip"><i class="fas fa-clock"></i> '
      +   days
      + '</span>'
      + '<small>avg</small></div>';
  }

  function renderLifecycle(timeline) {
    const host = $('gspLifecycle');
    if (!host) return;
    const total = timeline.total || 0;
    const stages = timeline.stages || [];
    const gaps = timeline.gaps || [];

    const track = $('gspLifecycleTrack');
    track.innerHTML = stages.map((stage, i) => {
      const reached = num(stage.reached);
      const share = total ? Math.round(reached / total * 100) : 0;
      const state = stageState(total, reached, stage.pending);
      const box = ''
        + '<div class="gsp-stage' + state + '" style="--i:' + i + '" title="'
        +   reached.toLocaleString('en-IN') + ' of ' + total.toLocaleString('en-IN')
        +   ' lease(s) have reached “' + U.esc(stage.label) + '”">'
        +   '<div class="gsp-ring">'
        +     '<svg viewBox="0 0 48 48" aria-hidden="true">'
        +       '<circle class="gsp-ring-bg" cx="24" cy="24" r="20"></circle>'
        +       '<circle class="gsp-ring-fg" cx="24" cy="24" r="20"'
        +         ' stroke-dasharray="' + RING.toFixed(2) + '"'
        +         ' stroke-dashoffset="' + RING.toFixed(2) + '"'
        +         ' data-offset="' + (RING * (1 - share / 100)).toFixed(2) + '"></circle>'
        +     '</svg>'
        +     '<i class="fas ' + (STAGE_ICONS[i] || 'fa-circle-check') + '"></i>'
        +   '</div>'
        +   '<div class="gsp-stage-text">'
        +     '<div class="gsp-stage-label">' + U.esc(stage.label) + '</div>'
        +     '<div class="gsp-stage-count">' + reached.toLocaleString('en-IN')
        +       '<small> / ' + total.toLocaleString('en-IN') + '</small></div>'
        +     '<div class="gsp-stage-meta">'
        +       '<span class="gsp-stage-pct">' + share + '%</span>'
        +       '<span class="gsp-stage-pending">'
        +         (stage.pending
                    ? num(stage.pending).toLocaleString('en-IN') + ' pending'
                    : 'All reached')
        +       '</span>'
        +     '</div>'
        +   '</div>'
        + '</div>';
      return box + gapArrow(gaps[i]);
    }).join('');
    host.hidden = false;

    // Fill the rings once they are on the page, so the transition runs from
    // empty to the share rather than arriving already drawn.
    const rings = track.querySelectorAll('.gsp-ring-fg');
    track.getBoundingClientRect();   // forces the layout the transition starts from
    rings.forEach((ring) => { ring.style.strokeDashoffset = ring.dataset.offset; });

    // End to end: how many leases are fully through, and how long PO to
    // payment takes on average — the two things the strip is read for.
    const last = stages[stages.length - 1];
    const done = last && total ? Math.round(num(last.reached) / total * 100) : null;
    const known = gaps.filter((g) => g.avg_days !== null);
    const days = known.length === gaps.length && gaps.length
      ? known.reduce((sum, g) => sum + Number(g.avg_days), 0) : null;

    const chip = $('gspLifecycleChip');
    if (chip) {
      chip.hidden = done === null;
      chip.innerHTML = '<i class="fas fa-circle-check"></i> '
        + done + '% ' + U.esc(last ? last.label.toLowerCase() : '');
    }
    setHeroStat('gspHeroDone', done === null ? '—' : done + '%');
    setHeroStat('gspHeroDays', days === null ? '—' : Math.round(days) + ' days');
  }

  /* ── the Financial Year quick selector ─────────────────────────────── */

  // The same filter the Filters modal offers under cfg.quickFilter ("year"),
  // as a row of pills under the filter card — every year visible, one click
  // each. Choosing a year applies it, which draws the charts exactly as
  // Apply in the modal would; the pill already chosen, clicked again, goes
  // back to every year.
  function initQuickFilter() {
    const pills = $('gspQuickPills');
    if (!pills || !cfg.quickFilter) return;
    U.api(cfg.filtersUrl)
      .then((data) => {
        const values = data[cfg.quickFilter] || [];
        pills.insertAdjacentHTML('beforeend', values.map((value) =>
          '<button type="button" class="gsp-fy-pill" data-value="'
          + U.esc(value) + '">' + U.esc(value) + '</button>').join(''));
        // One year or none is not a choice worth a row of its own.
        $('gspQuickStrip').hidden = values.length < 2;
        syncQuickFilter();
      })
      .catch(() => { /* the Filters modal still offers the same choice */ });

    pills.addEventListener('click', function (event) {
      const pill = event.target.closest('[data-value]');
      if (!pill) return;
      const value = pill.dataset.value;
      const chosen = state.filters[cfg.quickFilter] || [];
      const next = { ...state.filters };
      if (!value || (chosen.length === 1 && chosen[0] === value)) {
        delete next[cfg.quickFilter];
      } else {
        next[cfg.quickFilter] = [value];
      }
      applyFilters(next);
    });
  }

  function syncQuickFilter() {
    const pills = $('gspQuickPills');
    if (!pills || !cfg.quickFilter) return;
    // Several years picked in the modal light up together; "All years" is
    // lit only when no year is chosen at all.
    const chosen = state.filters[cfg.quickFilter] || [];
    pills.querySelectorAll('[data-value]').forEach((pill) => {
      const on = pill.dataset.value
        ? chosen.includes(pill.dataset.value) : !chosen.length;
      pill.classList.toggle('is-on', on);
      pill.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  function showError(message) {
    const box = $('gspError');
    if (!message) { box.hidden = true; return; }
    $('gspErrorText').textContent = message;
    box.hidden = false;
  }

  /* ── panel chrome ───────────────────────────────────────────────────── */

  /**
   * What a group is called on screen. A ``name_only`` dimension (the Real
   * Estate Country and State) shows the looked-up name alone, falling back
   * to the id it carries in ``name``; anything else keeps "code — name".
   * ``name`` itself is untouched, since it is what a click filters on.
   */
  function groupText(panel, row) {
    if (dimensionByName[panel.dimension]?.name_only) {
      return row.label || row.name;
    }
    return row.label ? row.name + ' — ' + row.label : row.name;
  }

  function metricSeries(panel) {
    const type = chartByName[panel.chart];
    // ``short`` on a metric renames its series — the portfolio's "value"
    // is rent, not order value.
    const both = [
      { key: 'value', label: metricByName.value?.short || 'Total Order Value',
        color: COLOR.blue, format: metricByName.value?.format || 'money' },
      { key: 'saving', label: 'Total Saving', color: COLOR.green,
        format: 'money' },
    ];
    switch (panel.metric) {
      case 'saving':
        return [both[1]];
      case 'both':
        // A pie cannot show two series at once. Rather than draw something
        // meaningless it shows the first — and the panel's subtitle says so,
        // so the reader is not left wondering where the second went.
        return type?.multi ? both : [both[0]];
      case 'percent':
        return [{ key: 'saving_in_percent', label: 'Saving in %',
                  color: COLOR.amber, format: 'percent' }];
      case 'rows':
        return [{ key: 'rows', label: metricByName.rows?.short || 'Records',
                  color: COLOR.purple, format: 'count' }];
      default: {
        // A register-specific sum (the lease dashboards' quarterly rental,
        // lease value …) — the panel endpoint returns it on every group
        // under the metric's ``series`` key.
        const extra = metricByName[panel.metric];
        if (extra?.extra) {
          return [{ key: extra.series, label: extra.label, color: COLOR.navy,
                    format: extra.format || 'money' }];
        }
        return [both[0]];
      }
    }
  }

  const num = (v) => Number(v || 0);

  function formatValue(format, value) {
    if (format === 'percent') return GSP.percent(value);
    if (format === 'count') return num(value).toLocaleString('en-IN');
    return GSP.money(value);
  }

  function shortValue(format, value) {
    if (format === 'percent') return GSP.percent(value);
    if (format === 'count') return num(value).toLocaleString('en-IN');
    return GSP.moneyShort(value);
  }

  /** What the panel is showing, in one line under its heading. */
  function panelSubtitle(panel, data) {
    const series = metricSeries(panel);
    const bits = [
      series.map((s) => s.label).join(' & '),
      'by ' + dimensionByName[panel.dimension]?.label,
    ];

    if (panel.limit && data && data.group_count > panel.limit) {
      bits.push('top ' + panel.limit + ' of '
        + data.group_count.toLocaleString('en-IN'));
    }
    if (panel.scope === 'own') {
      const n = countFilters(panel.filters);
      bits.push(n ? 'own filter · ' + n + ' value' + plural(n)
                  : 'own filter · unfiltered');
    }
    if (panel.metric === 'both' && !chartByName[panel.chart]?.multi) {
      bits.push('order value only — a ' + panel.chart
        + ' shows one series');
    }
    return bits.join(' · ');
  }

  function renderPanels() {
    const mount = $('gspPanels');
    mount.innerHTML = state.panels.map((panel) => {
      const type = chartByName[panel.chart] || {};
      return ''
        + '<div class="gs-panel gsp-panel' + (panel.wide ? ' gs-chart-wide' : '')
        +   '" data-panel="' + panel.id + '">'
        +   '<div class="gs-panel-hdr gsp-panel-hdr">'
        +     '<div class="gsp-panel-heading">'
        +       '<i class="fas ' + U.esc(type.icon || 'fa-chart-simple') + '"></i>'
        +       '<span class="gsp-panel-name">' + U.esc(panel.title) + '</span>'
        +       (panel.scope === 'own'
                  ? '<span class="gsp-panel-badge" title="This panel does not'
                    + ' follow the page filters"><i class="fas fa-filter"></i>'
                    + ' own filter</span>'
                  : '')
        +     '</div>'
        +     '<div class="gsp-panel-acts">'
        +       (RICH
                  ? '<button type="button" class="gsp-panel-icon" data-act="xlsx"'
                    + ' title="Download this chart\'s data as Excel">'
                    + '<i class="fas fa-file-excel"></i></button>'
                  : '')
        +       (RICH
                  ? '<button type="button" class="gsp-panel-icon" data-act="expand"'
                    + ' title="Expand this chart">'
                    + '<i class="fas fa-expand"></i></button>'
                  : '')
        +       '<button type="button" class="gsp-panel-icon" data-act="config"'
        +         ' title="Change what this chart shows">'
        +         '<i class="fas fa-sliders"></i></button>'
        +     '</div>'
        +   '</div>'
        +   '<div class="gsp-panel-sub" data-sub="1"></div>'
        +   '<div class="gs-panel-body gsp-panel-body">'
        +     '<div class="gsp-panel-loading">' + GSP.dots('Loading chart…') + '</div>'
        +   '</div>'
        +   (RICH ? '<div class="gsp-panel-insight" data-insight="1" hidden></div>' : '')
        + '</div>';
    }).join('');
  }

  const panelEl = (id) =>
    $('gspPanels').querySelector('[data-panel="' + id + '"]');

  /* ── drawing ────────────────────────────────────────────────────────── */

  function destroyChart(id) {
    if (charts[id]) { charts[id].destroy(); delete charts[id]; }
  }

  function emptyBody(panel, icon, message) {
    return '<div class="gs-chart-empty"><i class="fas ' + icon + '"></i>'
      + '<p>' + U.esc(message) + '</p></div>';
  }

  function nameCell(row) {
    return '<td class="gsp-breakdown-name">' + (row.label
        ? U.esc(row.label)
        : '<span class="gs-cell-muted">Not in the User Master</span>')
      + '</td>';
  }

  /** A panel drawn as a table — figures people read out, not shapes. */
  function renderTable(panel, rows) {
    const series = metricSeries(panel);
    // Coll. No. is the one dimension that carries a second, human name.
    const nameOnly = Boolean(dimensionByName[panel.dimension]?.name_only);
    const named = !nameOnly && rows.some((r) => r.label);
    const head = ''
      + '<th>' + U.esc(dimensionByName[panel.dimension]?.label) + '</th>'
      + (named ? '<th>Name</th>' : '')
      + '<th class="gs-cell-num" style="width:100px">'
      +   U.esc(metricByName.rows?.short || 'Records') + '</th>'
      + series.filter((s) => s.key !== 'rows')
          .map((s) => '<th class="gs-cell-num" style="width:160px">'
            + U.esc(s.label) + '</th>').join('')
      + (SAVINGS ? '<th class="gs-cell-num" style="width:110px">Saving in %</th>' : '');

    const drills = canDrill(panel);
    const body = rows.map((row, i) => ''
      + (drills
          ? '<tr class="gsp-drill-row" data-drill="' + i + '" title="Filter the '
            + 'dashboard to this ' + U.esc(filterByName[panel.dimension].label) + '">'
          : '<tr>')
      +   '<td class="gs-cell-code">'
      +     U.esc(nameOnly ? groupText(panel, row) : row.name) + '</td>'
      +   (named ? nameCell(row) : '')
      +   '<td class="gs-cell-num">' + num(row.rows).toLocaleString('en-IN') + '</td>'
      +   series.filter((s) => s.key !== 'rows')
            .map((s) => '<td class="gs-cell-num" title="'
              + U.esc(formatValue(s.format, row[s.key])) + '">'
              + shortValue(s.format, row[s.key]) + '</td>').join('')
      +   (SAVINGS ? '<td class="gs-cell-num">' + GSP.percent(row.saving_in_percent) + '</td>' : '')
      + '</tr>').join('');

    return '<div class="gs-tbl-wrap gsp-panel-tbl">'
      + '<table class="gs-tbl"><thead><tr>' + head + '</tr></thead>'
      + '<tbody>' + body + '</tbody></table></div>';
  }

  function chartConfig(panel, rows) {
    const config = baseChartConfig(panel, rows);
    return RICH ? richen(config, panel, rows) : config;
  }

  /** A bar's fill: the series colour, fading toward the axis it grows from. */
  function barGradient(chart, color, horizontal) {
    const area = chart.chartArea;
    if (!area) return color;
    const g = horizontal
      ? chart.ctx.createLinearGradient(area.left, 0, area.right, 0)
      : chart.ctx.createLinearGradient(0, area.bottom, 0, area.top);
    g.addColorStop(0, color + '88');
    g.addColorStop(1, color);
    return g;
  }

  /** An area's fill: the series colour under the line, gone by the axis. */
  function areaGradient(chart, color) {
    const area = chart.chartArea;
    if (!area) return color + '22';
    const g = chart.ctx.createLinearGradient(0, area.top, 0, area.bottom);
    g.addColorStop(0, color + '55');
    g.addColorStop(1, color + '00');
    return g;
  }

  /** The total in the hole of a doughnut — what the slices are shares of. */
  function centreTotal(text, caption) {
    return {
      id: 'gspCentreTotal',
      afterDatasetsDraw: function (chart) {
        const arc = chart.getDatasetMeta(0).data[0];
        if (!arc) return;
        const ctx = chart.ctx;
        ctx.save();
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillStyle = COLOR.navy;
        ctx.font = '700 17px "Helvetica Neue", Arial, sans-serif';
        ctx.fillText(text, arc.x, arc.y - 8);
        ctx.fillStyle = '#9ca3af';
        ctx.font = '600 10px "Helvetica Neue", Arial, sans-serif';
        ctx.fillText(caption.toUpperCase(), arc.x, arc.y + 11);
        ctx.restore();
      },
    };
  }

  /**
   * The lease dashboards' look on top of the plain config: gradient bars,
   * a dark tooltip, softer grid lines, a staggered entrance, a total in the
   * doughnut — and, where the panel can drill, a pointer and a click that
   * filters the page to the bar under it.
   */
  function richen(config, panel, rows) {
    const options = config.options;
    const series = metricSeries(panel);
    const format = series[0].format;
    const horizontal = panel.chart === 'bar';
    const round = config.type === 'pie' || config.type === 'doughnut';

    options.animation = CALM ? false : {
      duration: 750,
      easing: 'easeOutQuart',
      delay: (ctx) => (ctx.type === 'data' && ctx.mode === 'default'
        ? Math.min(ctx.dataIndex, 20) * 30 : 0),
    };

    Object.assign(options.plugins.tooltip, {
      backgroundColor: 'rgba(11, 31, 58, 0.94)',
      titleColor: '#ffffff',
      bodyColor: '#e2e8f0',
      titleFont: { weight: '600', size: 12 },
      bodyFont: { size: 12 },
      padding: 10,
      cornerRadius: 8,
      boxPadding: 4,
      caretSize: 6,
    });

    if (round) {
      config.data.datasets.forEach((ds) => {
        ds.borderWidth = 2;
        ds.borderColor = '#ffffff';
        ds.hoverOffset = 12;
      });
      if (config.type === 'doughnut' && format !== 'percent') {
        const total = rows.reduce((sum, r) => sum + num(r[series[0].key]), 0);
        options.cutout = '64%';
        config.plugins = [centreTotal(shortValue(format, total), 'Total')];
      }
      options.layout = { padding: 8 };
    } else {
      config.data.datasets.forEach((ds) => {
        const color = ds.borderColor;
        if (config.type === 'bar') {
          ds.backgroundColor = (ctx) => barGradient(ctx.chart, color, horizontal);
          ds.hoverBackgroundColor = color;
          ds.borderRadius = 7;
          ds.borderSkipped = false;
          ds.maxBarThickness = 46;
        } else {
          ds.borderWidth = 2.5;
          ds.pointRadius = 3.5;
          ds.pointHoverRadius = 6;
          ds.pointBackgroundColor = '#ffffff';
          ds.pointBorderWidth = 2;
          if (panel.chart === 'area') {
            ds.backgroundColor = (ctx) => areaGradient(ctx.chart, color);
          }
        }
      });
      Object.keys(options.scales || {}).forEach((axis) => {
        const scale = options.scales[axis];
        scale.grid = { color: 'rgba(11, 31, 58, 0.06)', drawTicks: false };
        scale.border = { display: false };
        scale.ticks = { padding: 6, color: '#64748b', ...scale.ticks };
      });
      options.interaction = { mode: 'index', intersect: false };
    }

    if (canDrill(panel)) {
      options.onHover = function (event, elements) {
        const canvas = event.native?.target;
        if (canvas) canvas.style.cursor = elements.length ? 'pointer' : 'default';
      };
      options.onClick = function (event, elements) {
        if (elements.length) drill(panel, elements[0].index);
      };
    }
    return config;
  }

  /** The figure under a tooltip: y on a column, x on a bar, the value on a pie. */
  function parsedValue(parsed) {
    const y = parsed?.y;
    if (y !== undefined && y !== null) return y;
    const x = parsed?.x;
    if (x !== undefined && x !== null) return x;
    return parsed;
  }

  /** Where a chart's legend sits — see the note in baseChartConfig. */
  function legendPosition(chart) {
    if (chart !== 'pie' && chart !== 'doughnut') return 'top';
    return window.matchMedia?.('(max-width: 640px)').matches ? 'bottom' : 'right';
  }

  function baseChartConfig(panel, rows) {
    const series = metricSeries(panel);
    const labels = rows.map((r) => groupText(panel, r));
    const format = series[0].format;

    const tooltip = {
      callbacks: {
        label: function (context) {
          const value = parsedValue(context.parsed);
          const name = context.dataset.label || context.label;
          return name + ': ' + formatValue(format, value);
        },
      },
    };

    const base = {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          display: series.length > 1 || panel.chart === 'pie'
                   || panel.chart === 'doughnut',
          // Beside a pie on a wide panel; under it on a narrow screen, where
          // a side legend would squeeze the pie to a sliver.
          position: legendPosition(panel.chart),
          labels: { boxWidth: 12, font: { size: 11 } },
        },
        tooltip: tooltip,
      },
    };

    const valueTick = { callback: (v) => shortValue(format, v) };

    // Long names — vendors especially — are clipped on the axis; the tooltip
    // still carries the whole thing.
    const nameTick = {
      font: { size: 10 },
      callback: function (value) {
        const label = this.getLabelForValue(value);
        return label.length > 22 ? label.slice(0, 21) + '…' : label;
      },
    };

    if (panel.chart === 'pie' || panel.chart === 'doughnut') {
      return {
        type: panel.chart,
        data: {
          labels: labels,
          datasets: [{
            data: rows.map((r) => num(r[series[0].key])),
            backgroundColor: SERIES, borderWidth: 0,
          }],
        },
        options: {
          ...base,
          cutout: panel.chart === 'doughnut' ? '58%' : undefined,
        },
      };
    }

    const horizontal = panel.chart === 'bar';
    const line = panel.chart === 'line' || panel.chart === 'area';

    return {
      type: line ? 'line' : 'bar',
      data: {
        labels: labels,
        datasets: series.map((s) => ({
          label: s.label,
          data: rows.map((r) => num(r[s.key])),
          borderColor: s.color,
          // Only an area (a kind of line) is tinted; lines and bars are solid.
          backgroundColor: panel.chart === 'area' ? s.color + '22' : s.color,
          fill: panel.chart === 'area',
          tension: line ? 0.3 : undefined,
          pointRadius: line ? 3 : undefined,
          borderRadius: line ? undefined : 6,
        })),
      },
      options: {
        ...base,
        indexAxis: horizontal ? 'y' : 'x',
        scales: horizontal
          ? { x: { beginAtZero: true, ticks: valueTick }, y: { ticks: nameTick } }
          : { y: { beginAtZero: true, ticks: valueTick },
              x: { ticks: { maxRotation: 40, minRotation: 0, ...nameTick } } },
      },
    };
  }

  function drawPanel(panel, data) {
    const el = panelEl(panel.id);
    if (!el) return;

    const sub = el.querySelector('[data-sub]');
    if (sub) sub.textContent = panelSubtitle(panel, data);

    const body = el.querySelector('.gsp-panel-body');
    const rows = data?.rows || [];
    destroyChart(panel.id);
    drawn[panel.id] = rows;
    renderInsight(panel, el, rows, data);

    if (!rows.length) {
      body.innerHTML = emptyBody(panel, 'fa-inbox',
        'Nothing to show for this selection.');
      return;
    }

    if (panel.chart === 'table') {
      body.innerHTML = renderTable(panel, rows);
      return;
    }

    if (!hasChart()) {
      body.innerHTML = emptyBody(panel, 'fa-triangle-exclamation',
        'The chart library could not load. Switch this panel to a table to '
        + 'read the figures.');
      return;
    }

    body.innerHTML = '<div class="gs-chart-box"><canvas></canvas></div>';
    charts[panel.id] = new Chart(body.querySelector('canvas'),
                                 chartConfig(panel, rows));
  }

  /**
   * One line under a lease panel saying what it shows at a glance — which
   * group leads, and by how much of what is on screen — plus, where the
   * panel drills, how to use it. A percentage metric has no total to take a
   * share of, so it names the highest instead.
   */
  function renderInsight(panel, el, rows, data) {
    const box = el.querySelector('[data-insight]');
    if (!box) return;
    if (!rows.length) { box.hidden = true; return; }

    const s = metricSeries(panel)[0];
    const values = rows.map((r) => num(r[s.key]));
    let top = 0;
    values.forEach((v, i) => { if (v > values[top]) top = i; });
    const lead = insightLead(s, rows, values[top], groupText(panel, rows[top]), data);

    box.innerHTML = '<span class="gsp-insight-lead"><i class="fas fa-lightbulb"></i> '
      + lead + '</span>'
      + (canDrill(panel)
          ? '<span class="gsp-insight-hint"><i class="fas fa-hand-pointer"></i> '
            + 'Click a ' + markNoun(panel.chart) + ' to filter by it</span>'
            + 'Click a ' + markNoun(panel.chart) + ' to filter by it</span>'
          : '');
    box.hidden = false;
  }

  /** The leading group and its figure — or its share of what is shown. */
  function insightLead(s, rows, value, topName, data) {
    const name = '<strong>' + U.esc(topName) + '</strong>';
    if (s.format === 'percent') {
      return name + ' is highest at ' + GSP.percent(value);
    }
    const total = rows.reduce((sum, r) => sum + num(r[s.key]), 0);
    let lead = name + ' leads with ' + U.esc(shortValue(s.format, value));
    if (rows.length > 1 && total) {
      lead += ' — ' + Math.round(value / total * 100) + '% of '
        + U.esc(shortValue(s.format, total));
      if (data?.group_count > rows.length) lead += ' shown';
    }
    return lead;
  }

  /** What a reader clicks in each kind of panel. */
  function markNoun(chart) {
    if (chart === 'table') return 'row';
    if (chart === 'pie' || chart === 'doughnut') return 'slice';
    if (chart === 'line' || chart === 'area') return 'point';
    return 'bar';
  }

  /** The leading group and its figure — or its share of what is shown. */
  function insightLead(s, rows, value, topName, data) {
    const name = '<strong>' + U.esc(topName) + '</strong>';
    if (s.format === 'percent') {
      return name + ' is highest at ' + GSP.percent(value);
    }
    const total = rows.reduce((sum, r) => sum + num(r[s.key]), 0);
    let lead = name + ' leads with ' + U.esc(shortValue(s.format, value));
    if (rows.length > 1 && total) {
      lead += ' — ' + Math.round(value / total * 100) + '% of '
        + U.esc(shortValue(s.format, total));
      if (data?.group_count > rows.length) lead += ' shown';
    }
    return lead;
  }

  /** What a reader clicks in each kind of panel. */
  function markNoun(chart) {
    if (chart === 'table') return 'row';
    if (chart === 'pie' || chart === 'doughnut') return 'slice';
    if (chart === 'line' || chart === 'area') return 'point';
    return 'bar';
  }

  /* ── expand and download ── */

  function toggleExpand(el, force) {
    const on = force === undefined ? !el.classList.contains('is-expanded') : force;
    el.classList.toggle('is-expanded', on);
    document.body.classList.toggle('gsp-locked', on
      || Boolean($('gspPanels').querySelector('.is-expanded')));
    const button = el.querySelector('[data-act="expand"]');
    if (button) {
      button.title = on ? 'Back to the dashboard' : 'Expand this chart';
      button.querySelector('i').className = 'fas ' + (on ? 'fa-compress' : 'fa-expand');
    }
    const chart = charts[el.dataset.panel];
    if (chart) window.requestAnimationFrame(() => chart.resize());
  }

  /** The filter a panel was drawn with, as "Label: a, b" lines. */
  function filterLines(panel) {
    const filters = panel.scope === 'own' ? panel.filters : state.filters;
    const lines = cfg.filters
      .filter((spec) => (filters[spec.name] || []).length)
      .map((spec) => spec.label + ': ' + filters[spec.name]
        .map((v) => (picker ? picker.label(spec.name, v) : v)).join(', '));
    return lines.length ? lines : ['None — every record in scope'];
  }

  /**
   * The chart's figures as an Excel workbook: a short header saying what
   * the panel is and which filter it was drawn with, then one row per group
   * with the exact numbers — not the ₹4.8 Cr the axis shows — and a total.
   *
   * Built in the browser from the rows the panel already fetched, so the
   * file is exactly what is on screen. SheetJS comes from the same cdnjs
   * copy the Material Rework pages load; without it the same table goes out
   * as CSV, which Excel opens just as well.
   */
  function downloadExcel(panel) {
    const rows = drawn[panel.id];
    if (!rows?.length) { U.toast('Nothing to download yet', true); return; }

    const series = metricSeries(panel);
    const dimension = dimensionByName[panel.dimension]?.label || 'Group';
    const named = rows.some((r) => r.label);
    const register = document.querySelector('.lm-header-title h1')
      ?.textContent || 'Lease';

    const head = [dimension].concat(named ? ['Name'] : [], ['Records'],
      series.map((s) => s.label + (s.format === 'percent' ? ' (%)' : '')));
    const body = rows.map((r) => [String(r.name === null ? '' : r.name)]
      .concat(named ? [r.label || ''] : [], [num(r.rows)],
        series.map((s) => (r[s.key] === null || r[s.key] === undefined
          ? null : Number(r[s.key])))));
    // A total per column, except a percentage, which does not add up.
    const total = ['Total'].concat(named ? [''] : [],
      [rows.reduce((sum, r) => sum + num(r.rows), 0)],
      series.map((s) => (s.format === 'percent' ? null
        : rows.reduce((sum, r) => sum + num(r[s.key]), 0))));

    const intro = [
      [register.trim() + ' — ' + panel.title],
      [series.map((s) => s.label).join(' & ') + ' by ' + dimension],
    ].concat(filterLines(panel).map((line, i) => [(i ? '' : 'Filters: ') + line]),
      [['Downloaded: ' + new Date().toLocaleString('en-IN')], []]);

    const name = (register.trim() + ' ' + panel.title)
      .replace(/[^\w\- ]+/g, '').trim().replace(/\s+/g, '_') || 'chart';

    if (typeof XLSX === 'undefined') {
      const csv = intro.concat([head], body, [total]).map((line) => line
        .map((cell) => {
          const text = cell === null || cell === undefined ? '' : String(cell);
          return /[",\n]/.test(text) ? '"' + text.replaceAll('"', '""') + '"' : text;
        }).join(',')).join('\r\n');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob(['﻿' + csv],
        { type: 'text/csv;charset=utf-8' }));
      link.download = name + '.csv';
      document.body.appendChild(link);
      link.click();
      link.remove();
      U.toast('Downloaded as CSV — the Excel library did not load');
      return;
    }

    const sheet = XLSX.utils.aoa_to_sheet(intro.concat([head], body, [total]));

    // Money to two places with separators, counts whole, percentages to two
    // places — so the file reads like the register rather than raw floats.
    const first = intro.length + 1;               // the first data row
    const last = first + body.length;             // the total row
    const lead = named ? 2 : 1;
    const formats = ['#,##0'].concat(series.map((s) => excelFormat(s.format)));
    formats.forEach((z, offset) => {
      const col = XLSX.utils.encode_col(lead + offset);
      for (let row = first; row <= last; row += 1) {
        const cell = sheet[col + (row + 1)];
        if (cell?.t === 'n') cell.z = z;
      }
    });
    sheet['!cols'] = head.map((h, i) => ({
      wch: Math.min(48, Math.max(12, h.length + 2,
        ...body.map((r) => String(r[i] === null ? '' : r[i]).length + 2))),
    }));

    const book = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(book, sheet,
      (panel.title || 'Chart').replace(/[\\/?*[\]:]/g, '').slice(0, 31) || 'Chart');
    XLSX.writeFile(book, name + '.xlsx');
    U.toast('Chart data downloaded');
  }

  /** An Excel number format for a series' figures. */
  function excelFormat(format) {
    if (format === 'percent') return '0.00';
    return format === 'count' ? '#,##0' : '#,##0.00';
  }

  function loadPanel(panel) {
    const el = panelEl(panel.id);
    if (!el) return Promise.resolve();

    const params = new URLSearchParams(panelQuery(panel));
    params.set('dimension', panel.dimension);
    params.set('order', panel.order);
    params.set('limit', panel.limit === null ? 'all' : String(panel.limit));

    return U.api(cfg.panelUrl + '?' + params.toString())
      .then((data) => drawPanel(panel, data))
      .catch((e) => {
        const body = el.querySelector('.gsp-panel-body');
        if (body) {
          body.innerHTML = emptyBody(panel, 'fa-triangle-exclamation',
            GSP.failure(e, 'Could not load this chart.'));
        }
      });
  }

  function loadAllPanels() {
    if (!state.applied) return Promise.resolve();
    return Promise.all(state.panels.map(loadPanel));
  }

  function showPanels() {
    $('gspGate').hidden = state.applied;
    $('gspPanelsWrap').hidden = !state.applied;
  }

  function rebuild() {
    renderPanels();
    loadAllPanels().catch(() => { /* each panel shows its own error */ });
  }

  /* ── the panel card ─────────────────────────────────────────────────── */

  // The panel being configured, and whether it is new — a new one is only
  // added to the layout on Save, so Cancel leaves no empty chart behind.
  let editing = null;
  let adding = false;

  function fillSelect(id, items, value) {
    const el = $(id);
    el.innerHTML = items.map((item) =>
      '<option value="' + U.esc(item.value) + '"'
      + (String(item.value) === String(value) ? ' selected' : '') + '>'
      + U.esc(item.label) + '</option>').join('');
  }

  function renderTypePicker(chosen) {
    $('gspPanelChart').innerHTML = cfg.chartTypes.map((type) =>
      '<button type="button" class="gsp-type'
      + (type.name === chosen ? ' is-on' : '') + '" data-type="'
      + U.esc(type.name) + '" title="' + U.esc(type.label) + '">'
      + '<i class="fas ' + U.esc(type.icon) + '"></i>'
      + '<span>' + U.esc(type.label) + '</span></button>').join('');
  }

  function renderOwnFilterSummary() {
    const n = countFilters(editing.filters);
    $('gspPanelOwnSummary').textContent = n
      ? n + ' value' + plural(n) + ' selected for this panel'
      : 'Nothing selected — this panel would show everything.';
  }

  function syncScopeUi() {
    const own = $('gspPanelForm')
      .querySelector('input[name="gspPanelScope"]:checked').value === 'own';
    $('gspPanelOwnFilters').hidden = !own;
  }

  function openPanelModal(panel, isNew) {
    editing = {
      ...panel,
      filters: structuredClone(panel.filters || {}),
    };
    adding = Boolean(isNew);

    $('gspPanelTitle').textContent = isNew ? 'Add a chart' : 'Chart settings';
    $('gspPanelSubtitle').textContent = isNew
      ? 'Choose what the new panel shows.'
      : 'Change what this panel shows. Nothing else on the page is affected.';
    $('gspPanelSaveLabel').textContent = isNew ? 'Add chart' : 'Save chart';
    $('gspPanelRemove').hidden = Boolean(isNew) || state.panels.length <= 1;

    $('gspPanelName').value = editing.title;

    fillSelect('gspPanelDimension',
      cfg.dimensions.map((d) => ({ value: d.name, label: d.label })),
      editing.dimension);
    fillSelect('gspPanelMetric',
      cfg.metrics.map((m) => ({ value: m.name, label: m.label })),
      editing.metric);
    fillSelect('gspPanelOrder',
      cfg.orders.map((o) => ({ value: o.name, label: o.label })),
      editing.order === 'chrono' ? 'value' : editing.order);
    fillSelect('gspPanelLimit',
      cfg.limits.map((n) => ({
        value: n === null ? 'all' : n,
        label: n === null ? 'All groups' : 'Top ' + n,
      })),
      editing.limit === null ? 'all' : editing.limit);

    renderTypePicker(editing.chart);

    const form = $('gspPanelForm');
    form.querySelector('input[name="gspPanelWide"][value="'
      + (editing.wide ? 'full' : 'half') + '"]').checked = true;
    form.querySelector('input[name="gspPanelScope"][value="'
      + editing.scope + '"]').checked = true;
    syncScopeUi();
    renderOwnFilterSummary();

    $('gspPanelModal').classList.add('open');
    document.body.style.overflow = 'hidden';
  }

  function closePanelModal() {
    $('gspPanelModal').classList.remove('open');
    document.body.style.overflow = '';
    editing = null;
  }

  function readPanelModal() {
    const form = $('gspPanelForm');
    const dimension = $('gspPanelDimension').value;
    const spec = dimensionByName[dimension] || {};
    const rawLimit = $('gspPanelLimit').value;
    return normalise({
      id: editing.id,
      title: $('gspPanelName').value.trim() || spec.label,
      dimension: dimension,
      metric: $('gspPanelMetric').value,
      chart: editing.chart,
      // Month keeps its chronological ordering unless the user has deliberately
      // picked another — an alphabetical month axis is the bug this dimension
      // has a special ordering for in the first place.
      order: spec.order === 'chrono' && $('gspPanelOrder').value === 'value'
        ? 'chrono' : $('gspPanelOrder').value,
      limit: rawLimit === 'all' ? null : Number(rawLimit),
      wide: form.querySelector('input[name="gspPanelWide"]:checked').value === 'full',
      scope: form.querySelector('input[name="gspPanelScope"]:checked').value,
      filters: editing.filters,
    });
  }

  function savePanel() {
    const updated = readPanelModal();
    if (adding) {
      state.panels.push(updated);
    } else {
      state.panels = state.panels.map((p) => p.id === updated.id ? updated : p);
    }
    savePanels();
    closePanelModal();
    renderPanels();
    // Only the panel that changed needs refetching — but a new one and a
    // width change both reflow the grid, so the cheap thing is to redraw all
    // of them from data they mostly already have.
    loadAllPanels().catch(() => { /* each panel shows its own error */ });
    U.toast(adding ? 'Chart added' : 'Chart updated');
  }

  function removePanel() {
    if (!editing) return;
    if (!window.confirm('Remove “' + editing.title + '” from this dashboard?')) {
      return;
    }
    destroyChart(editing.id);
    state.panels = state.panels.filter((p) => p.id !== editing.id);
    savePanels();
    closePanelModal();
    rebuild();
    U.toast('Chart removed');
  }

  /* ── wiring ─────────────────────────────────────────────────────────── */

  document.addEventListener('DOMContentLoaded', function () {
    picker = GSP.filterModal({
      filters: cfg.filters,
      optionsUrl: cfg.filtersUrl,
    });

    state.panels = loadPanels();
    renderPanels();
    showPanels();
    renderFilterCards();
    renderFilterBar();
    loadCards();
    initQuickFilter();

    /* the page filter */

    // ``focus`` is the dimension a per-dimension card was clicked for; the
    // modal opens on it, with the others still a click away on the left.
    function openPageFilter(focus) {
      if (!picker) return;
      const spec = focus ? filterByName[focus] : null;
      picker.open(state.filters, applyFilters, {
        title: spec ? spec.label + ' filter' : 'Dashboard filters',
        subtitle: 'Tick what you want to see, then Apply. Every chart that '
                  + 'follows the page filter will be rebuilt.',
        focus: focus || null,
      });
    }

    // The per-dimension filter cards — see _dashboard_body.html.
    $('gspFilterGrid').addEventListener('click', function (event) {
      const card = event.target.closest('[data-filter-dim]');
      if (!card) return;
      openPageFilter(card.dataset.filterDim);
    });

    $('gspFilterChips').addEventListener('click', function (event) {
      const x = event.target.closest('[data-drop]');
      if (!x) return;
      dropOneFilter(x.dataset.drop, x.dataset.value);
    });

    $('gspGateAllBtn').addEventListener('click', showAll);

    $('gspRefreshBtn').addEventListener('click', function () {
      refreshAll('Refreshing the dashboard…')
        .then(() => U.toast('Dashboard refreshed'));
    });

    // A host page whose baseQuery has changed asks for a redraw this way.
    document.addEventListener('gsp:reload', function () {
      refreshAll('Updating the dashboard…');
    });

    /* panels */

    $('gspPanels').addEventListener('click', function (event) {
      const host = event.target.closest('[data-panel]');
      const panel = host && panelById(host.dataset.panel);
      if (!panel) return;

      const button = event.target.closest('[data-act]');
      if (button) {
        const act = button.dataset.act;
        if (act === 'config') {
          if (host.classList.contains('is-expanded')) toggleExpand(host, false);
          openPanelModal(panel, false);
        } else if (act === 'expand') {
          toggleExpand(host);
        } else if (act === 'xlsx') {
          downloadExcel(panel);
        }
        return;
      }

      // A table panel drills from its rows; a drawn chart drills through
      // Chart.js's own onClick.
      const row = event.target.closest('[data-drill]');
      if (row && canDrill(panel)) drill(panel, Number(row.dataset.drill));
    });

    // A click on the dimmed backdrop around an expanded panel closes it.
    // The backdrop is the panel's own shadow, so the click lands on the
    // document outside the panel's box.
    document.addEventListener('click', function (event) {
      const open = $('gspPanels').querySelector('.is-expanded');
      if (open && !open.contains(event.target)
          && !event.target.closest('.lmodal-overlay, .gsp-fm-overlay')) {
        toggleExpand(open, false);
      }
    });

    $('gspAddPanelBtn').addEventListener('click', function () {
      const first = cfg.dimensions[0];
      openPanelModal(normalise({
        id: freshId(),
        title: '',
        dimension: first.name,
        metric: 'value',
        chart: 'column',
        order: first.order,
        limit: 10,
      }), true);
    });

    $('gspResetLayoutBtn').addEventListener('click', function () {
      if (!window.confirm('Put the charts back the way they started? Your '
                          + 'own layout for this dashboard will be lost.')) {
        return;
      }
      Object.keys(charts).forEach(destroyChart);
      state.panels = defaultPanels();
      savePanels();
      rebuild();
      U.toast('Layout reset');
    });

    /* the panel card */

    $('gspPanelChart').addEventListener('click', function (event) {
      const button = event.target.closest('[data-type]');
      if (!button || !editing) return;
      editing.chart = button.dataset.type;
      renderTypePicker(editing.chart);
    });

    $('gspPanelForm').addEventListener('change', function (event) {
      if (event.target.name === 'gspPanelScope') syncScopeUi();
      // Retitling is the user's business, but a panel still carrying the old
      // dimension's name as its heading is just confusing — so an untouched
      // heading follows the dimension.
      if (event.target.id === 'gspPanelDimension' && editing) {
        const spec = dimensionByName[$('gspPanelDimension').value] || {};
        const old = dimensionByName[editing.dimension] || {};
        const name = $('gspPanelName');
        if (!name.value.trim() || name.value.trim() === old.label) {
          name.value = spec.label;
        }
        editing.dimension = spec.name;
        // And the ordering control offers what the new dimension supports.
        fillSelect('gspPanelOrder',
          cfg.orders.map((o) => ({ value: o.name, label: o.label })),
          $('gspPanelOrder').value);
      }
    });

    $('gspPanelFilterBtn').addEventListener('click', function () {
      if (!picker || !editing) return;
      picker.open(editing.filters, function (filters) {
        editing.filters = filters;
        renderOwnFilterSummary();
      }, {
        title: 'Filters for “' + ($('gspPanelName').value.trim()
          || 'this chart') + '”',
        subtitle: 'These apply to this panel only. The rest of the dashboard '
                  + 'keeps the page filters.',
      });
    });

    $('gspPanelSave').addEventListener('click', savePanel);
    $('gspPanelRemove').addEventListener('click', removePanel);
    $('gspPanelCancel').addEventListener('click', closePanelModal);
    $('gspPanelClose').addEventListener('click', closePanelModal);

    $('gspPanelModal').addEventListener('click', function (event) {
      if (event.target === this) closePanelModal();
    });

    document.addEventListener('keydown', function (event) {
      if (event.key !== 'Escape') return;
      if ($('gspPanelModal').classList.contains('open')) {
        closePanelModal();
        return;
      }
      const open = $('gspPanels').querySelector('.is-expanded');
      if (open) toggleExpand(open, false);
    });
  });
})();
