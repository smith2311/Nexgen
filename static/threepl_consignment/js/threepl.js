/* threepl.js — 3PL Consignment
 *
 * Uploads the 3PL Shipments Report and draws what it holds. The Tracker tab
 * is the status board: country → salesperson → account, what each has in
 * stock and which document is still pending at which stage —
 *     shipped → delivered (proof of delivery) → used (usage form / PO) → invoiced (sales invoice).
 * The other tabs: Overview, Hospitals, Shipments, Consumption, Uploads.
 * Every number comes from GET /3pl-consignment/api/dashboard/, re-asked
 * whenever a filter changes, so the server is the only place the arithmetic
 * lives. `upload=<id>` on that call shows one past upload exactly as it
 * arrived; without it the page shows the latest copy of every delivery note.
 *
 * Documents come in at their stage: a proof of delivery on a delivery note
 * (manual entry, a report's POD FILE column, the note's dialog); a usage form
 * / PO and a sales invoice on a hospital's day of use (Record consumption, a
 * Usage sheet, the account and day dialogs).
 */
(function () {
    'use strict';

    const API = '/3pl-consignment/api';
    const UNASSIGNED = '__none__';
    const TABS = ['tracker', 'overview', 'hospitals', 'ageing', 'shipments', 'consumption', 'uploads'];
    // Shipping-age buckets (days), as threepl_stock.AGE_BUCKETS: ≤30, ≤60, ≤90, ≤180, more.
    const AGE_LIMITS = [30, 60, 90, 180];
    // The documents of the flow, by stage.
    const DOCS = {
        dn: { step: 1, short: 'DN', label: 'Delivery note (3PL)', noun: 'delivery note from the 3PL', icon: 'fa-file-alt' },
        pod: { step: 2, short: 'POD', label: 'Proof of delivery', noun: 'proof of delivery', icon: 'fa-file-signature' },
        usage: { step: 3, short: 'FORM/PO', label: 'Usage form / PO', noun: 'usage form / PO', icon: 'fa-clipboard-check' },
        invoice: { step: 4, short: 'INV', label: 'Sales invoice', noun: 'sales invoice', icon: 'fa-file-invoice-dollar' },
    };
    // MeriTrack's accent tokens, handed out to countries in order of volume.
    const COUNTRY_COLOURS = ['--tpl-primary', '--tpl-teal', '--tpl-purple', '--tpl-orange', '--tpl-success',
                             '--tpl-secondary', '--tpl-danger', '--tpl-warning-dark', '--tpl-info', '--tpl-purple-dark'];
    const STATUS = {
        on_loan: ['badge-green', 'At hospital'],
        consumed: ['badge-purple', 'Used in surgery'],
        moved: ['badge-gray', 'Moved on'],
        returned: ['badge-orange', 'Returned'],
        lot_stock: ['badge-blue', 'Lot in stock'],
        lot_empty: ['badge-gray', 'None left in lot'],
        lot_short: ['badge-red', 'Lot short'],
    };

    const app = document.getElementById('tplApp');
    if (!app) return;
    const CSRF = app.dataset.csrf;
    const $id = (id) => document.getElementById(id);

    const state = {
        tab: null,
        upload: '',
        country: '',
        consignee: '',
        salesperson: '',
        q: '',
        dateFrom: '',
        dateTo: '',
        status: '',
        month: null,  // null → the server picks the latest month with activity
        showVoided: false,
        ledger: 'use',  // Use & returns: which list shows
        ageAll: false,  // Ageing: every product, not just the first AGE_FIRST
        mode: 'bulk',  // Uploads tab: 'bulk' (Excel) or 'manual'
        board: 'pending',  // Tracker: 'pending' or 'all'
        stage: null,  // Tracker: pod | usage | invoice — only what is waiting for that document
        salesWho: null,  // Salespeople dialog: whose accounts to pick out
        ageSort: 'age',  // Ageing: age | avg | on_hand | product
        ageBucket: null,  // Ageing: only products with units in this bucket
        ageOpen: new Set(),  // Ageing: products whose holdings are shown
        account: null,  // hospital whose account dialog is open
        data: null,
        colours: {},
        open: new Set(),
    };
    let linesTable = null;
    let loadSeq = 0;

    // ── Helpers ─────────────────────────────────────────────────────────
    function esc(value) {
        if (value === null || value === undefined) return '';
        return String(value).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    }
    const fmt = (n) => (n || 0).toLocaleString();
    const plural = (n, word) => `${fmt(n)} ${word}${n === 1 ? '' : 's'}`;
    function fmtDate(iso) {
        if (!iso) return '—';
        const [y, m, d] = iso.slice(0, 10).split('-');
        return `${d}.${m}.${y}`;
    }
    function fmtStamp(iso) {
        return new Date(iso).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' });
    }
    function fmtMonth(ym) {
        const [y, m] = ym.split('-');
        return new Date(Number(y), Number(m) - 1, 1).toLocaleDateString('en-GB', { month: 'short', year: '2-digit' });
    }
    const statusLabel = (status) => (STATUS[status] || ['', status])[1];
    // Lines without a serial show their lot's position at the hospital:
    // a short badge, and the count underneath.
    const LOT_BADGE = { lot_stock: 'In stock', lot_empty: 'None left', lot_short: 'Short' };
    function lotDetail(r) {
        if (r.status === 'lot_stock' || r.status === 'lot_empty') return `${fmt(r.lot_left)} left in lot`;
        if (r.status === 'lot_short') return `${fmt(-r.lot_left)} more out than in`;
        return '';
    }
    function lineStatusText(r) {
        return LOT_BADGE[r.status] ? `${LOT_BADGE[r.status]} · ${lotDetail(r)}` : '';
    }
    function statusHint(r) {
        if (r.status === 'lot_stock' || r.status === 'lot_empty') {
            return `No serial number — counted per lot. Units of lot ${r.lot || '—'} still at ${r.consignee}: ${r.lot_left}`;
        }
        if (r.status === 'lot_short') return 'More of this lot has been used or returned than was shipped here — check the data.';
        return '';
    }
    const countryLabel = (name) => name || 'Unassigned';
    // A small toast of the page's own: bottom-centre, auto-dismissing,
    // at most four at a time.
    const TOAST_ICONS = { success: 'fa-circle-check', error: 'fa-circle-exclamation',
                          warning: 'fa-triangle-exclamation', info: 'fa-circle-info' };
    let toastHost = null;
    function toast(message, type) {
        if (!message) return;
        const kind = TOAST_ICONS[type] ? type : 'info';
        if (!toastHost) {
            toastHost = document.createElement('div');
            toastHost.className = 'tpl-toast-host';
            toastHost.setAttribute('role', 'status');
            toastHost.setAttribute('aria-live', 'polite');
            document.body.appendChild(toastHost);
        }
        const el = document.createElement('div');
        el.className = `tpl-toast tpl-toast-${kind}`;
        el.innerHTML = `<i class="fas ${TOAST_ICONS[kind]}" aria-hidden="true"></i><span></span>
            <button type="button" class="tpl-toast-close" aria-label="Dismiss">&#x2715;</button>`;
        el.querySelector('span').textContent = message;
        toastHost.appendChild(el);
        const dismiss = () => {
            clearTimeout(timer);
            el.classList.add('tpl-toast-out');
            setTimeout(() => el.remove(), 240);
        };
        const timer = setTimeout(dismiss, kind === 'error' ? 6000 : 3800);
        el.querySelector('button').addEventListener('click', dismiss);
        while (toastHost.children.length > 4) toastHost.firstElementChild.remove();
    }
    function colourOf(country) {
        return country ? `var(${state.colours[country] || '--tpl-gray-500'})` : 'var(--tpl-gray-400)';
    }
    function isoPill(iso2, country) {
        return `<span class="tpl-iso" style="--tpl-c:${colourOf(country)}" title="${esc(countryLabel(country))}">${esc(iso2 || '??')}</span>`;
    }
    function debounce(fn, ms) {
        let t;
        return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
    }
    const filtersActive = () => Boolean(state.country || state.consignee || state.salesperson || state.q || state.dateFrom || state.dateTo);
    function fmtSize(bytes) {
        if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
        return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
    }
    const fileIcon = (typeOrName) => (/pdf/i.test(typeOrName || '') ? 'fa-file-pdf' : 'fa-file-image');
    const salesLabel = (name) => name || 'No salesperson';
    function initials(name) {
        const parts = (name || '').split(/\s+/).filter(Boolean);
        return parts.length ? (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase() : '?';
    }
    // A delivery note number that opens its dialog.
    function dnLink(dn) {
        return `<button type="button" class="tpl-link tpl-dn-link" data-dn="${esc(dn)}" title="Open delivery note ${esc(dn)}">${esc(dn)}</button>`;
    }
    // A stage's document: green when on file, grey while pending.
    function docChip(kind, n) {
        const d = DOCS[kind];
        return `<span class="tpl-doc${n ? ' is-on' : ''}" title="${d.label}: ${n ? plural(n, 'file') + ' on file' : 'pending'}">${n ? '<i class="fas fa-check"></i> ' : ''}${d.short}</span>`;
    }
    // Shipping age: green while fresh, red once it has been out half a year.
    const ageTier = (days) => { const i = AGE_LIMITS.findIndex((limit) => days <= limit); return i < 0 ? AGE_LIMITS.length : i; };
    function ageBadge(days, title) {
        if (days === null || days === undefined) return '<span class="tpl-muted">—</span>';
        return `<span class="tpl-age tpl-age-${ageTier(days)}"${title ? ` title="${esc(title)}"` : ''}>${fmt(days)} d</span>`;
    }
    function lotAgeTitle(r) {
        if (r.age_days === null || r.age_days === undefined) return '';
        return `Oldest unit on hand shipped ${fmtDate(r.oldest_in)} — ${r.age_days} days out · average ${r.avg_age_days} days`;
    }
    const dayKey = (hospital, date) => `${hospital}|${date}`;
    const dayDocs = (hospital, date) => ((state.data && state.data.day_documents) || {})[dayKey(hospital, date)] || { usage: 0, invoice: 0 };

    // ── Data ────────────────────────────────────────────────────────────
    async function load() {
        const seq = ++loadSeq;
        const params = new URLSearchParams();
        if (state.upload) params.set('upload', state.upload);
        if (state.country) params.set('country', state.country);
        if (state.consignee) params.set('consignee', state.consignee);
        if (state.salesperson) params.set('salesperson', state.salesperson);
        if (state.q) params.set('q', state.q);
        if (state.dateFrom) params.set('date_from', state.dateFrom);
        if (state.dateTo) params.set('date_to', state.dateTo);
        if (state.month !== null) params.set('month', state.month);
        let data;
        setLoading(true);
        try {
            const resp = await fetch(`${API}/dashboard/?${params}`, { credentials: 'same-origin' });
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            data = await resp.json();
        } catch (err) {
            if (seq === loadSeq) { setLoading(false); toast('Could not load 3PL shipments — ' + err.message, 'error'); }
            return;
        }
        if (seq !== loadSeq) return;  // a newer filter change already won
        setLoading(false);
        state.data = data;
        state.month = data.balance.month;
        render();
    }

    // The bar under the toolbar runs while the server is asked; see threepl.css.
    function setLoading(on) {
        app.classList.toggle('is-loading', on);
        $id('tplShell').classList.toggle('is-loading', on);
    }

    function render() {
        const d = state.data;
        // Colours follow the first country order seen so they never shuffle while filtering.
        d.countries.forEach((c) => {
            if (c.country && !state.colours[c.country]) {
                state.colours[c.country] = COUNTRY_COLOURS[Object.keys(state.colours).length % COUNTRY_COLOURS.length];
            }
        });
        if (!state.tab) state.tab = TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : (d.has_data ? 'tracker' : 'uploads');

        renderViewing(d.viewing_upload);
        renderNotice(d);
        renderHistory(d.uploads);
        renderManualOptions(d);
        $id('tplAuditItem').hidden = !d.is_admin;
        $id('tplCountUploads').textContent = d.uploads.length || '';
        $id('tplCountHospitals').textContent = d.has_data ? d.consignees.length : '';
        $id('tplCountShipments').textContent = d.has_data ? fmt(d.lines.length) : '';
        $id('tplCountConsumption').textContent = d.has_data ? fmt(d.consumption.filter((c) => !c.voided).length + (d.returns || []).filter((r) => !r.voided).length) || '' : '';
        $id('tplCountTracker').textContent = d.tracker && d.tracker.flow.pending ? fmt(d.tracker.flow.pending) : '';
        $id('tplKpis').hidden = !d.has_data;
        if (d.has_data) {
            renderKpis(d.kpis);
            renderFilters(d);
            renderTracker(d);
            renderAgeing(d);
            renderCountries(d.countries);
            renderMonthly(d.monthly);
            renderProducts(d.consignees);
            renderConsignees(d.consignees);
            renderStatusTabs(d);
            renderConsumption(d);
        }
        updateReportLinks();
        showTab(state.tab);
    }

    // ── Tabs ────────────────────────────────────────────────────────────
    function showTab(tab) {
        state.tab = tab;
        const hasData = state.data && state.data.has_data;
        const dataTab = tab !== 'uploads';
        document.querySelectorAll('.tpl-tabs [data-tab]').forEach((b) => {
            const on = b.dataset.tab === tab;
            b.classList.toggle('active', on);
            b.setAttribute('aria-selected', String(on));
        });
        document.querySelectorAll('.tpl-pane').forEach((p) => { p.hidden = p.dataset.pane !== tab || (dataTab && !hasData); });
        $id('tplFilters').hidden = !(dataTab && hasData);
        $id('tplNoData').hidden = !(dataTab && !hasData);
        if (tab !== 'uploads') stopCamera('tplMnCam');
        showNotice(tab);
        if (tab === 'shipments' && hasData) renderLines();
        $id('tplConsumptionOff').hidden = !(state.data && !state.data.consumption_enabled);
        $id('tplTrackerOff').hidden = !(state.data && !state.data.tracker);
        $id('tplAgeOff').hidden = !(state.data && !state.data.ageing);
        if (history.replaceState) history.replaceState(null, '', '#' + tab);
    }

    // A tab picked from far down the page starts at its top, under the pinned toolbar.
    function toShell() {
        const top = $id('tplShellMark').getBoundingClientRect().top + window.scrollY - NAVBAR - 8;
        if (window.scrollY > top) window.scrollTo({ top, behavior: 'smooth' });
        const active = document.querySelector('.tpl-tabs .dash-tab.active');
        if (active && active.scrollIntoView) active.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }

    // ── Reports and Masters menus ───────────────────────────────────────
    // Fixed to the viewport, under their button: the header clips anything that overflows it.
    function toggleMenu(btn) {
        const menu = $id(btn.getAttribute('aria-controls'));
        const wasOpen = !menu.hidden;
        closeMenus();
        if (wasOpen) return;
        const r = btn.getBoundingClientRect();
        menu.style.top = `${Math.round(r.bottom + 8)}px`;
        menu.style.right = `${Math.max(12, Math.round(window.innerWidth - r.right))}px`;
        menu.hidden = false;
        btn.setAttribute('aria-expanded', 'true');
        menu.querySelector('[role=menuitem]').focus();
    }
    // The button whose menu was open, so Escape can hand focus back to it.
    function closeMenus() {
        let opener = null;
        document.querySelectorAll('.tpl-menu-btn[aria-expanded="true"]').forEach((btn) => {
            $id(btn.getAttribute('aria-controls')).hidden = true;
            btn.setAttribute('aria-expanded', 'false');
            opener = btn;
        });
        return opener;
    }

    // ── Banners ─────────────────────────────────────────────────────────
    function renderViewing(u) {
        const box = $id('tplViewing');
        box.hidden = !u;
        if (!u) return;
        box.innerHTML = `
            <i class="fas fa-history"></i>
            <span>Viewing a past upload: <strong>${esc(u.filename)}</strong> · uploaded ${esc(fmtStamp(u.uploaded_at))}${u.uploaded_by ? ' by ' + esc(u.uploaded_by) : ''}
            · ${plural(u.rows_imported, 'line')}${u.first_ship_date ? ` · ships ${fmtDate(u.first_ship_date)} → ${fmtDate(u.last_ship_date)}` : ''}</span>
            <button type="button" class="tpl-btn btn-primary btn-sm" data-tpl="latest"><i class="fas fa-layer-group"></i> Back to latest data</button>`;
    }

    // Each note shows on the tabs it is about, not across the whole page.
    const NOTICE_TABS = { countries: ['tracker', 'overview', 'hospitals'], conflicts: ['consumption'] };
    let notices = {};
    function renderNotice(d) {
        const n = d.has_any_upload ? d.kpis.unassigned_consignees : 0;
        const conflicts = d.has_any_upload ? d.kpis.conflicts || 0 : 0;
        notices = {};
        if (conflicts) {
            notices.conflicts = `${plural(conflicts, 'surgery entry')} no longer ${conflicts === 1 ? 'matches' : 'match'} stock after the latest upload — its serial was shipped elsewhere. Check it below and void it if it is wrong.`;
        }
        if (n) {
            notices.countries = `${plural(n, 'consignee')} ${n === 1 ? 'has' : 'have'} no country yet and show as <em>Unassigned</em>.
                <button type="button" class="tpl-link" data-tpl="open-consignees">Assign countries <i class="fas fa-arrow-right"></i></button>`;
        }
        $id('tplCountriesBadge').hidden = !n;
        $id('tplCountriesBadge').textContent = n || '';
        $id('tplMastersDot').hidden = !n;
        showNotice(state.tab);
    }
    function showNotice(tab) {
        const box = $id('tplNotice');
        const parts = Object.entries(notices).filter(([key]) => NOTICE_TABS[key].includes(tab)).map(([, html]) => `<span>${html}</span>`);
        box.hidden = !parts.length;
        box.innerHTML = parts.length ? `<i class="fas fa-map-marker-alt"></i><div class="tpl-notice-lines">${parts.join('')}</div>` : '';
    }

    // ── KPIs & filters ──────────────────────────────────────────────────
    function renderKpis(k) {
        const cards = [
            ['tpl-k-blue', 'fa-hospital', k.consignees, 'Hospitals'],
            ['tpl-k-orange', 'fa-truck', k.units, 'Units shipped'],
            ['tpl-k-violet', 'fa-procedures', k.used, 'Used in surgery'],
            ['tpl-k-green', 'fa-boxes', k.on_hand, 'On hand now'],
            [k.expiring_lots ? 'tpl-k-red' : 'tpl-k-teal', 'fa-hourglass-half', k.expiring_lots, 'Lots expiring ≤ 90 days'],
        ];
        $id('tplKpis').innerHTML = cards.map(([cls, icon, value, label]) => `
            <div class="tpl-kpi ${cls}">
                <span class="tpl-kpi-icon"><i class="fas ${icon}"></i></span>
                <span class="tpl-kpi-body"><span class="tpl-kpi-val">${fmt(value)}</span><span class="tpl-kpi-lbl">${label}</span></span>
            </div>`).join('');
    }

    function renderFilters(d) {
        const country = $id('tplCountry');
        country.innerHTML = '<option value="">All countries</option>' + d.countries.map((c) => {
            const value = c.country || UNASSIGNED;
            return `<option value="${esc(value)}"${value === state.country ? ' selected' : ''}>${esc(countryLabel(c.country))} (${fmt(c.units)})</option>`;
        }).join('');
        const names = new Set(d.consignees.map((c) => c.name));
        if (state.consignee) names.add(state.consignee);
        $id('tplConsignee').innerHTML = '<option value="">All hospitals</option>' +
            [...names].sort((a, b) => a.localeCompare(b)).map((n) =>
                `<option value="${esc(n)}"${n === state.consignee ? ' selected' : ''}>${esc(n)}</option>`).join('');
        const people = d.salesperson_options || [];
        $id('tplSales').innerHTML = '<option value="">All salespeople</option>' +
            people.map((n) => `<option value="${esc(n)}"${n === state.salesperson ? ' selected' : ''}>${esc(n)}</option>`).join('') +
            (d.has_unassigned_salesperson ? `<option value="${UNASSIGNED}"${state.salesperson === UNASSIGNED ? ' selected' : ''}>No salesperson</option>` : '');
        $id('tplReset').hidden = !filtersActive();
        country.classList.toggle('is-set', Boolean(state.country));
        $id('tplConsignee').classList.toggle('is-set', Boolean(state.consignee));
        $id('tplSales').classList.toggle('is-set', Boolean(state.salesperson));
        const dated = Boolean(state.dateFrom || state.dateTo);
        document.querySelector('.tpl-range').classList.toggle('is-set', dated);
        // The search box stays in sight on a phone; the count is of what folds away.
        const folded = [state.country, state.consignee, state.salesperson, dated].filter(Boolean).length;
        $id('tplFilterN').textContent = folded;
        $id('tplFilterN').hidden = !folded;
    }

    // ── Overview ────────────────────────────────────────────────────────
    function renderCountries(countries) {
        const max = Math.max(1, ...countries.map((c) => c.units));
        $id('tplCountries').innerHTML = countries.map((c) => {
            const value = c.country || UNASSIGNED;
            const active = state.country === value;
            return `
            <button type="button" class="tpl-country${active ? ' is-active' : ''}${c.country ? '' : ' is-unassigned'}"
                    data-country="${esc(value)}" style="--tpl-c:${colourOf(c.country)}" aria-pressed="${active}">
                <span class="tpl-country-head">
                    ${isoPill(c.iso2, c.country)}
                    <span class="tpl-country-name">${esc(countryLabel(c.country))}</span>
                    ${active ? '<i class="fas fa-check-circle tpl-country-on" title="Filtering by this country"></i>' : ''}
                </span>
                <span class="tpl-country-units"><b>${fmt(c.units)}</b> units</span>
                <span class="tpl-country-track"><span style="width:${(c.units / max * 100).toFixed(1)}%"></span></span>
                <span class="tpl-country-meta">${plural(c.consignees, 'hospital')} · ${fmt(c.shipments)} DNs · <span class="tpl-good">${fmt(c.on_hand)} on hand</span></span>
                ${(() => {
                    const board = state.data.tracker && state.data.tracker.countries.find((x) => x.country === c.country);
                    if (!board) return '';
                    return `<span class="tpl-country-foot">${board.heads.length ? `<span><i class="fas fa-crown"></i> ${esc(board.heads.join(', '))}</span>` : '<span></span>'}
                        <span class="tpl-pend${board.pending ? '' : ' is-clear'}">${board.pending ? fmt(board.pending) + ' pending' : '<i class="fas fa-check"></i> Up to date'}</span></span>`;
                })()}
            </button>`;
        }).join('') || '<div class="tpl-muted">No shipments match these filters.</div>';
    }

    function renderMonthly(months) {
        const box = $id('tplMonthly');
        if (!months.length) { box.innerHTML = '<div class="tpl-muted">No shipments in range.</div>'; return; }
        const max = Math.max(1, ...months.map((m) => m.units));
        box.innerHTML = months.map((m) => `
            <div class="tpl-month" title="${fmtMonth(m.month)}: ${fmt(m.units)} units">
                <span class="tpl-month-val">${fmt(m.units)}</span>
                <span class="tpl-month-bar" style="height:${Math.max(3, m.units / max * 100).toFixed(1)}%"></span>
                <span class="tpl-month-lbl">${fmtMonth(m.month)}</span>
            </div>`).join('');
    }

    function renderProducts(consignees) {
        const totals = new Map();
        consignees.forEach((c) => c.products.forEach((p) => {
            const t = totals.get(p.item_code) || { name: p.item_description || p.item_code, units: 0 };
            t.units += p.units;
            totals.set(p.item_code, t);
        }));
        const top = [...totals.values()].filter((p) => p.units).sort((a, b) => b.units - a.units).slice(0, 8);
        const box = $id('tplProducts');
        if (!top.length) { box.innerHTML = '<div class="tpl-muted">No products in range.</div>'; return; }
        const max = top[0].units;
        box.innerHTML = top.map((p) => `
            <div class="tpl-bar-row">
                <span class="tpl-bar-lbl" title="${esc(p.name)}">${esc(p.name)}</span>
                <span class="tpl-bar-track"><span class="tpl-bar-fill" style="width:${(p.units / max * 100).toFixed(1)}%"></span></span>
                <span class="tpl-bar-val">${fmt(p.units)}</span>
            </div>`).join('');
    }

    // ── Hospitals ───────────────────────────────────────────────────────
    function renderConsignees(consignees) {
        $id('tplConsignees').innerHTML = consignees.map((c, i) => {
            const open = state.open.has(c.name);
            const bodyId = `tplCons${i}`;
            return `
            <article class="tpl-cons${open ? ' is-open' : ''}" style="--tpl-c:${colourOf(c.country)}">
                <button type="button" class="tpl-cons-head" data-cons="${esc(c.name)}" aria-expanded="${open}" aria-controls="${bodyId}">
                    ${isoPill(c.iso2, c.country)}
                    <span class="tpl-cons-name"><strong>${esc(c.name)}</strong><small>${esc(countryLabel(c.country))}${c.salesperson ? ` · <i class="fas fa-user-tie"></i> ${esc(c.salesperson)}` : ''}</small></span>
                    <span class="tpl-cons-metric"><b>${fmt(c.shipped_total)}</b><small>shipped</small></span>
                    <span class="tpl-cons-metric tpl-used"><b>${fmt(c.used)}</b><small>used</small></span>
                    <span class="tpl-cons-metric tpl-good"><b${c.on_hand < 0 ? ' class="tpl-neg"' : ''}>${fmt(c.on_hand)}</b><small>on hand</small></span>
                    <span class="tpl-cons-metric tpl-cons-date"><b>${fmtDate(c.last_ship_date)}</b><small>last shipped</small></span>
                    <i class="fas fa-chevron-down tpl-cons-chev" aria-hidden="true"></i>
                </button>
                <div class="tpl-cons-body" id="${bodyId}"${open ? '' : ' hidden'}>${open ? consigneeBody(c) : ''}</div>
            </article>`;
        }).join('') || '<div class="card tpl-muted">No hospitals match these filters.</div>';
    }

    function expiryCell(row) {
        const tier = row.expiry_tier;
        const cls = { expired: 'badge-red', urgent: 'badge-orange', soon: 'badge-yellow' }[tier];
        const label = row.expiry_date ? fmtDate(row.expiry_date) : 'Set';
        const inner = cls ? `<span class="badge ${cls}">${tier === 'expired' ? 'Expired ' : ''}${label}</span>`
            : (row.expiry_date ? label : '<span class="tpl-muted">Set expiry</span>');
        return `<button type="button" class="tpl-exp" data-expiry="${esc(row.item_code)}" data-expiry-lot="${esc(row.lot)}"
                    data-expiry-name="${esc(row.item_description)}" data-expiry-date="${esc(row.expiry_date || '')}"
                    title="Change this lot's expiry">${inner} <i class="fas fa-pen"></i></button>`;
    }

    function consigneeBody(c) {
        const canUse = state.data.consumption_enabled;
        const rows = c.stock.map((r) => `
            <tr class="${r.on_hand <= 0 ? 'tpl-row-empty' : ''}">
                <td><div class="tpl-prod">${esc(r.item_description)}</div><div class="tpl-code">${esc(r.item_code)}</div></td>
                <td class="tpl-wrap"><b>${esc(r.lot) || '—'}</b>${r.serials.length ? `<div class="tpl-chips">${r.serials.map((sn) => `<span class="tpl-chip" title="${esc(sn)} · ${fmt(r.serial_ages[sn])} days out">${esc(sn)}</span>`).join('')}</div>` : ''}</td>
                <td class="tpl-nowrap">${expiryCell(r)}</td>
                <td class="tpl-nowrap">${ageBadge(r.age_days, lotAgeTitle(r))}</td>
                <td class="tpl-num">${fmt(r.shipped)}</td>
                <td class="tpl-num tpl-used">${r.used ? '−' + fmt(r.used) : '0'}</td>
                <td class="tpl-num tpl-muted">${r.out ? '−' + fmt(r.out) : '0'}</td>
                <td class="tpl-num"><b class="${r.on_hand < 0 ? 'tpl-neg' : ''}">${fmt(r.on_hand)}</b></td>
                <td class="tpl-nowrap">${canUse && r.on_hand > 0 ? `<button type="button" class="tpl-btn btn-sm tpl-use-btn" data-use-hospital="${esc(c.name)}" data-use-item="${esc(r.item_code)}" data-use-lot="${esc(r.lot)}" title="Record a surgery use from this lot"><i class="fas fa-minus"></i> Use</button>` : ''}</td>
            </tr>`).join('');
        const notes = c.deliveries.map((d) => `
            <tr>
                <td class="tpl-nowrap">${fmtDate(d.ship_date)}</td>
                <td class="tpl-nowrap">${dnLink(d.delivery_note)} ${docChip('dn', d.dn)}${d.is_return ? '' : docChip('pod', d.pod)}<span class="tpl-sub">${esc(d.shipment_id)}</span></td>
                <td>${d.salesperson ? esc(d.salesperson) : '<span class="tpl-muted">—</span>'}</td>
                <td class="tpl-num">${fmt(d.units)}${d.is_return ? ' <span class="badge badge-orange">Return</span>' : ''}</td>
            </tr>`).join('');
        const codes = c.ship_to_codes.length ? `Ship-to code ${c.ship_to_codes.map(esc).join(', ')} · ` : '';
        const names = c.ship_to_descs.length > 1 || c.ship_to_descs[0] !== c.name ? `In the report as ${c.ship_to_descs.map(esc).join(' · ')} · ` : '';
        return `
            <p class="tpl-cons-meta">${codes}${names}first shipped ${fmtDate(c.first_ship_date)}</p>
            <div class="table-responsive-wrap tpl-stock-wrap"><table class="tpl-table tpl-mini tpl-stock">
                <thead><tr><th>Product</th><th>Lot / serials on hand</th><th>Expiry</th><th title="Days since the oldest unit on hand was shipped">Days out</th><th class="tpl-num">Shipped</th>
                    <th class="tpl-num">Used</th><th class="tpl-num">Returned / moved</th><th class="tpl-num">On hand</th><th></th></tr></thead>
                <tbody>${rows || '<tr><td colspan="9" class="tpl-muted">No stock movements.</td></tr>'}</tbody></table></div>
            <details class="tpl-dn">
                <summary>${plural(c.deliveries.length, 'delivery note')}</summary>
                <div class="table-responsive-wrap"><table class="tpl-table tpl-mini">
                    <thead><tr><th>Date</th><th>Delivery note</th><th>Salesperson</th><th class="tpl-num">Units</th></tr></thead>
                    <tbody>${notes}</tbody></table></div>
            </details>`;
    }

    function toggleConsignee(button) {
        const name = button.dataset.cons;
        const card = button.closest('.tpl-cons');
        const body = card.querySelector('.tpl-cons-body');
        const open = !state.open.has(name);
        if (open) state.open.add(name); else state.open.delete(name);
        card.classList.toggle('is-open', open);
        button.setAttribute('aria-expanded', String(open));
        if (open) {
            const c = state.data.consignees.find((x) => x.name === name);
            body.innerHTML = c ? consigneeBody(c) : '';
        }
        body.hidden = !open;
    }

    // ── Ageing ──────────────────────────────────────────────────────────
    // Days since shipped for the stock still at the hospitals, by product.
    // A bucket card narrows the table to products with units in that band.
    function renderAgeing(d) {
        const a = d.ageing;
        if (!a) {
            ['tplAgeStrip', 'tplAgeHead', 'tplAgeRows'].forEach((id) => { $id(id).innerHTML = ''; });
            return;
        }
        const total = a.buckets.reduce((sum, n) => sum + n, 0) || 1;
        $id('tplAgeStrip').innerHTML = `
            <div class="tpl-age-total">
                <span class="tpl-flow-lbl">On hand now</span>
                <span class="tpl-flow-val">${fmt(a.on_hand)}</span>
                <span class="tpl-flow-sub">${a.avg_age_days === null ? 'nothing on hand' : `average ${fmt(a.avg_age_days)} days out`}</span>
            </div>` + a.labels.map((label, i) => `
            <button type="button" class="tpl-age-card tpl-age-c${i}${state.ageBucket === i ? ' is-active' : ''}" data-age-bucket="${i}" aria-pressed="${state.ageBucket === i}" title="Show the products with units ${label} days out">
                <span class="tpl-flow-lbl">${label} days</span>
                <span class="tpl-flow-val">${fmt(a.buckets[i])}</span>
                <span class="tpl-age-share"><span style="width:${(a.buckets[i] / total * 100).toFixed(1)}%"></span></span>
                <span class="tpl-flow-sub">${Math.round(a.buckets[i] / total * 100)}% of units</span>
            </button>`).join('');
        $id('tplAgeClear').hidden = state.ageBucket === null;
        renderAgeTable(a);
    }

    const AGE_SORTS = {
        age: (x, y) => (y.age_days || 0) - (x.age_days || 0),
        avg: (x, y) => (y.avg_age_days || 0) - (x.avg_age_days || 0),
        on_hand: (x, y) => y.on_hand - x.on_hand,
        product: (x, y) => (x.item_description || '').localeCompare(y.item_description || ''),
    };

    function renderAgeTable(a) {
        const sortTh = (key, label, cls) => `<th class="${cls || ''}"><button type="button" class="tpl-sort${state.ageSort === key ? ' is-on' : ''}" data-age-sort="${key}">${label}${state.ageSort === key ? ' <i class="fas fa-sort-down"></i>' : ''}</button></th>`;
        $id('tplAgeHead').innerHTML = `<tr>${sortTh('product', 'Product')}${sortTh('on_hand', 'On hand', 'tpl-num')}${sortTh('age', 'Oldest', 'tpl-num')}${sortTh('avg', 'Average', 'tpl-num')}
            ${a.labels.map((label, i) => `<th class="tpl-num tpl-age-h tpl-age-c${i}">${label} d</th>`).join('')}</tr>`;
        let rows = a.products.slice();
        if (state.ageBucket !== null) rows = rows.filter((p) => p.buckets[state.ageBucket]);
        rows.sort(AGE_SORTS[state.ageSort]);
        const cols = 4 + a.labels.length;
        const hidden = state.ageAll ? 0 : Math.max(rows.length - AGE_FIRST, 0);
        if (hidden) rows = rows.slice(0, AGE_FIRST);
        $id('tplAgeRows').innerHTML = rows.map((p) => {
            const open = state.ageOpen.has(p.item_code);
            const cells = p.buckets.map((n, i) => `<td class="tpl-num tpl-age-cell${n ? ` tpl-age-c${i} has-units` : ''}">${n ? fmt(n) : '<span class="tpl-muted">·</span>'}</td>`).join('');
            return `
            <tr class="tpl-age-row${open ? ' is-open' : ''}">
                <td><button type="button" class="tpl-age-prod" data-age-open="${esc(p.item_code)}" aria-expanded="${open}">
                    <i class="fas fa-chevron-right"></i>
                    <span><span class="tpl-prod">${esc(p.item_description || p.item_code)}</span>
                    <span class="tpl-code">${esc(p.item_code)} · ${plural(p.holdings.length, 'lot')}</span></span></button></td>
                <td class="tpl-num"><b>${fmt(p.on_hand)}</b></td>
                <td class="tpl-num">${ageBadge(p.age_days)}</td>
                <td class="tpl-num">${p.avg_age_days === null ? '—' : fmt(p.avg_age_days) + ' d'}</td>
                ${cells}
            </tr>${open ? `<tr class="tpl-age-detail"><td colspan="${cols}">${ageHoldings(p)}</td></tr>` : ''}`;
        }).join('') + (hidden ? `<tr class="tpl-more-row"><td colspan="${cols}"><button type="button" class="tpl-btn btn-outline btn-sm" data-age-all>Show the other ${plural(hidden, 'product')}</button></td></tr>` : '')
            || `<tr><td colspan="${cols}" class="tpl-muted">${state.ageBucket !== null ? 'No product has stock in this age band.' : 'Nothing on hand in this view.'}</td></tr>`;
    }

    const AGE_FIRST = 25;  // products shown before "show the other …"

    // Where a product's units are: each hospital and lot, oldest first.
    function ageHoldings(p) {
        return `<table class="tpl-table tpl-mini tpl-age-holdings">
            <thead><tr><th>Hospital</th><th>Lot</th><th>Serials · days out</th><th class="tpl-num">On hand</th><th>Oldest shipped</th><th class="tpl-num">Days out</th></tr></thead>
            <tbody>${p.holdings.map((h) => `
                <tr><td><div class="tpl-hosp">${isoPill(h.iso2, h.country)}<span>${esc(h.hospital)}</span></div></td>
                    <td class="tpl-nowrap"><b>${esc(h.lot) || '—'}</b></td>
                    <td class="tpl-wrap">${h.serials.length
                        ? h.serials.map((s) => `<span class="tpl-chip tpl-age-chip tpl-age-c${ageTier(s.days)}">${esc(s.serial)} · ${fmt(s.days)} d</span>`).join('')
                        : '<span class="tpl-muted">Lot-tracked</span>'}</td>
                    <td class="tpl-num">${fmt(h.on_hand)}</td>
                    <td class="tpl-nowrap">${fmtDate(h.oldest_in)}</td>
                    <td class="tpl-num">${ageBadge(h.age_days, h.avg_age_days !== null ? `Average ${h.avg_age_days} days` : '')}</td></tr>`).join('')}</tbody></table>`;
    }

    // ── Shipments ───────────────────────────────────────────────────────
    function renderStatusTabs(d) {
        const counts = d.status_counts || {};
        if (state.status && !counts[state.status]) state.status = '';
        const pill = (value, label, n) => `
            <button type="button" class="filter-tab${state.status === value ? ' active' : ''}" data-status="${value}">
                ${label} <span class="tpl-pill-n">${fmt(n)}</span></button>`;
        $id('tplStatusTabs').innerHTML = pill('', 'All', d.lines.length) +
            Object.keys(STATUS).filter((s) => counts[s]).map((s) => pill(s, STATUS[s][1], counts[s])).join('');
    }

    function visibleLines() {
        const lines = state.data ? state.data.lines : [];
        return state.status ? lines.filter((l) => l.status === state.status) : lines;
    }

    function renderLines() {
        const rows = visibleLines();
        if (linesTable) {
            linesTable.clear().rows.add(rows).draw(false);
            linesTable.columns.adjust();
            return;
        }
        linesTable = $('#tplLines').DataTable({
            data: rows,
            order: [[0, 'desc']],
            pageLength: 25,
            deferRender: true,
            autoWidth: false,
            // The filter bar's search already reaches every column (server-side),
            // so the table carries no second search box.
            searching: false,
            layout: { topStart: null, topEnd: null, bottomStart: ['pageLength', 'info'], bottomEnd: 'paging' },
            language: { lengthMenu: 'Show _MENU_ per page', emptyTable: 'No shipment lines match.' },
            columns: [
                { data: 'ship_date', className: 'tpl-nowrap', render: (v, type) => type === 'display' ? fmtDate(v) : v },
                { data: 'delivery_note', className: 'tpl-dn-col', render: (v, type, r) => type === 'display'
                    ? `<span class="tpl-dn-line">${dnLink(v)} ${docChip('dn', r.dn)}${r.is_return ? '' : docChip('pod', r.pod)}</span>` +
                      `<span class="tpl-sub">${esc(r.shipment_id)}${r.is_return ? ' <span class="badge badge-orange">Return</span>' : ''}` +
                      `${r.salesperson ? ` · <span class="tpl-nowrap"><i class="fas fa-user-tie"></i> ${esc(r.salesperson)}</span>` : ''}</span>`
                    : `${v} ${r.shipment_id} ${r.salesperson || ''}` },
                { data: 'consignee', render: (v, type, r) => type === 'display'
                    ? `<div class="tpl-hosp">${isoPill(r.iso2, r.country)}<span>${esc(v)}<span class="tpl-sub">${esc(countryLabel(r.country))}</span></span></div>`
                    : `${v} ${countryLabel(r.country)}` },
                { data: 'item_description', render: (v, type, r) => type === 'display' ? `<div class="tpl-prod">${esc(v)}</div><div class="tpl-code">${esc(r.item_code)}</div>` : `${v} ${r.item_code}` },
                { data: 'lot', className: 'tpl-nowrap', render: (v, type) => type === 'display' ? esc(v) || '—' : v },
                { data: 'serial_number', className: 'tpl-nowrap', render: (v, type) => type === 'display' ? (v ? `<span class="tpl-code">${esc(v)}</span>` : '—') : v },
                { data: 'quantity', className: 'dt-right' },
                // Days since shipped while still out; -1 sorts lines no longer there to the bottom.
                { data: 'age_days', className: 'tpl-nowrap', render: (v, type) => (type === 'display' ? ageBadge(v) : (v === null ? -1 : v)) },
                { data: 'status', className: 'tpl-nowrap', render: (v, type, r) => {
                    const [cls, label] = STATUS[v] || ['badge-gray', v];
                    if (type !== 'display') return label;
                    const badge = `<span class="badge ${cls}" title="${esc(statusHint(r))}">${esc(LOT_BADGE[v] || label)}</span>`;
                    return LOT_BADGE[v] ? `${badge}<span class="tpl-sub">${esc(lotDetail(r))}</span>` : badge;
                } },
            ],
        });
    }

    function exportCsv() {
        const rows = visibleLines();
        const head = ['Ship date', 'Delivery note', 'Shipment ID', 'Country', 'Hospital / consignee', 'Name in 3PL report',
                      'Item', 'Item description', 'Lot', 'Serial', 'Qty', 'Days out', 'Status', 'Salesperson', 'Delivery note files', 'Proof of delivery files'];
        const cell = (v) => {
            const s = String(v === null || v === undefined ? '' : v);
            return /[",\n;]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
        };
        const body = rows.map((r) => [fmtDate(r.ship_date), r.delivery_note, r.shipment_id, countryLabel(r.country), r.consignee,
            r.ship_to_desc, r.item_code, r.item_description, r.lot, r.serial_number, r.quantity, r.age_days,
            lineStatusText(r) || statusLabel(r.status), r.salesperson, r.dn, r.is_return ? '' : r.pod].map(cell).join(','));
        // Leading BOM so Excel opens accented hospital names correctly.
        const blob = new Blob(['﻿' + [head.join(','), ...body].join('\r\n')], { type: 'text/csv;charset=utf-8' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `3pl_shipments_${new Date().toISOString().slice(0, 10)}.csv`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }

    // ── Consumption ─────────────────────────────────────────────────────
    function monthLabel(ym) {
        if (!ym) return 'All time';
        const [y, m] = ym.split('-');
        return new Date(Number(y), Number(m) - 1, 1).toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });
    }

    function renderConsumption(d) {
        const b = d.balance;
        $id('tplMonth').innerHTML = b.months.map((m) => `<option value="${m}"${m === b.month ? ' selected' : ''}>${monthLabel(m)}</option>`).join('') +
            `<option value=""${b.month ? '' : ' selected'}>All time</option>`;
        $id('tplBalanceTitle').textContent = `Stock balance, ${monthLabel(b.month)}`;
        const totals = { opening: 0, added: 0, used: 0, out: 0, closing: 0 };
        b.rows.forEach((r) => Object.keys(totals).forEach((k) => { totals[k] += r[k]; }));
        $id('tplBalanceTotals').innerHTML = `<span>${fmt(totals.opening)} opening</span><span class="is-in">+${fmt(totals.added)} added</span>
            <span class="is-used">−${fmt(totals.used)} used</span><span class="is-out">−${fmt(totals.out)} returned or moved</span>
            <span class="is-closing">${fmt(totals.closing)} closing</span>`;
        const cell = (n, sign) => `<td class="tpl-num">${n ? sign + fmt(n) : '<span class="tpl-muted">0</span>'}</td>`;
        $id('tplBalanceRows').innerHTML = b.rows.map((r) => `
            <tr>
                <td><div class="tpl-hosp">${isoPill(r.iso2, r.country)}<span>${esc(r.hospital)}</span></div></td>
                <td class="tpl-num">${fmt(r.opening)}</td>${cell(r.added, '+')}${cell(r.used, '−')}${cell(r.out, '−')}
                <td class="tpl-num"><b class="${r.closing < 0 ? 'tpl-neg' : ''}">${fmt(r.closing)}</b></td>
            </tr>`).join('') + (b.rows.length ? `
            <tr class="tpl-total"><td>All hospitals</td><td class="tpl-num">${fmt(totals.opening)}</td>
                <td class="tpl-num">+${fmt(totals.added)}</td><td class="tpl-num">−${fmt(totals.used)}</td>
                <td class="tpl-num">−${fmt(totals.out)}</td><td class="tpl-num"><b>${fmt(totals.closing)}</b></td></tr>`
            : '<tr><td colspan="6" class="tpl-muted">No stock movement in this period.</td></tr>');
        renderUses();
    }

    // Surgery use or returns: one list at a time.
    function setLedger(kind) {
        state.ledger = kind;
        document.querySelectorAll('[data-ledger]').forEach((b) => {
            const on = b.dataset.ledger === kind;
            b.classList.toggle('is-active', on);
            b.setAttribute('aria-pressed', String(on));
        });
        document.querySelectorAll('[data-ledger-pane]').forEach((p) => { p.hidden = p.dataset.ledgerPane !== kind; });
    }

    function renderUses() {
        const d = state.data;
        const month = state.month || '';
        const inMonth = (day) => !month || day.startsWith(month);
        const count = (n) => (n ? fmt(n) : '');
        $id('tplUseCount').textContent = count(d.consumption.filter((c) => !c.voided && inMonth(c.consumption_date)).length);
        $id('tplReturnCount').textContent = count((d.returns || []).filter((r) => !r.voided && inMonth(r.return_date)).length);
        const rows = d.consumption.filter((c) => (state.showVoided || !c.voided) && inMonth(c.consumption_date));
        $id('tplUseRows').innerHTML = rows.map((c) => `
            <tr class="${c.voided ? 'tpl-voided' : ''}">
                <td class="tpl-nowrap">${fmtDate(c.consumption_date)}</td>
                <td><div class="tpl-hosp">${isoPill('', c.country)}<span>${esc(c.hospital)}</span></div></td>
                <td><div class="tpl-prod">${esc(c.item_description)}</div><div class="tpl-code">${esc(c.item_code)}</div></td>
                <td class="tpl-nowrap"><b>${esc(c.lot) || '—'}</b>${c.serial_number ? `<span class="tpl-sub tpl-code">${esc(c.serial_number)}</span>` : ''}
                    ${c.label_data ? '<span class="tpl-sub"><i class="fas fa-barcode"></i> label scanned</span>' : ''}</td>
                <td class="tpl-num tpl-used"><b>−${fmt(c.quantity)}</b></td>
                <td>${esc(c.patient_reference) || '<span class="tpl-muted">—</span>'}${c.notes ? `<span class="tpl-sub">${esc(c.notes)}</span>` : ''}</td>
                <td class="tpl-nowrap">${c.voided ? '' : (() => {
                    const docs = dayDocs(c.hospital, c.consumption_date);
                    return `<button type="button" class="tpl-doc-pair" data-usage-day="${esc(c.hospital)}|${c.consumption_date}" title="This day's usage form / PO and sales invoice">${docChip('usage', docs.usage)}${docChip('invoice', docs.invoice)}</button>`;
                })()}</td>
                <td class="tpl-nowrap">${recordedCell(c)}</td>
                <td class="tpl-nowrap">${entryActions('use', c)}</td>
            </tr>`).join('') || `<tr><td colspan="9" class="tpl-muted">No surgery use recorded${month ? ' in ' + monthLabel(month) : ''}.
                ${d.consumption_enabled ? '<button type="button" class="tpl-link" data-tpl="record">Record the first one</button>' : ''}</td></tr>`;
        renderReturns();
    }

    function recordedCell(c) {
        return `${esc(c.recorded_by || '—')}<span class="tpl-sub">${esc(fmtStamp(c.recorded_at))}</span>` +
            (c.edited_at ? `<span class="tpl-sub" title="Changed by a 3PL admin — see the audit log"><i class="fas fa-pen"></i> ${esc(c.edited_by || '—')} · ${esc(fmtStamp(c.edited_at))}</span>` : '');
    }

    // Void for everyone; Edit for 3PL admins.
    function entryActions(kind, c) {
        if (c.voided) return `<span class="badge badge-gray" title="${esc(c.void_reason)}">Voided</span><span class="tpl-sub">${esc(c.void_reason)}</span>`;
        const ref = `${kind}|${c.id}`;
        return (state.data.is_admin ? `<button type="button" class="tpl-btn btn-ghost btn-sm" data-edit-entry="${ref}" title="Change this entry (3PL admin)"><i class="fas fa-pen"></i> Edit</button>` : '') +
            `<button type="button" class="tpl-btn btn-ghost btn-sm" data-void="${ref}" title="Void this entry and put the stock back"><i class="fas fa-undo"></i> Void</button>`;
    }

    // Marked returns, and whether a 3PL report has shown them since.
    function reportCell(r) {
        if (r.voided) return '';
        if (r.on_report >= r.quantity) return `<span class="badge badge-green" title="The 3PL report's RETURN line settled it — counted once">On DN ${esc(r.report_notes.join(', '))}</span>`;
        if (r.on_report) return `<span class="badge badge-orange">${fmt(r.on_report)} of ${fmt(r.quantity)} on DN ${esc(r.report_notes.join(', '))}</span>`;
        if (r.gone) return '<span class="badge badge-red" title="A later upload moved this serial elsewhere">Serial moved since</span>';
        return '<span class="badge badge-gray">Awaiting 3PL report</span>';
    }

    function renderReturns() {
        const d = state.data;
        const month = state.month || '';
        const rows = (d.returns || []).filter((r) => (state.showVoided || !r.voided) && (!month || r.return_date.startsWith(month)));
        $id('tplReturnRows').innerHTML = rows.map((r) => `
            <tr class="${r.voided ? 'tpl-voided' : ''}">
                <td class="tpl-nowrap">${fmtDate(r.return_date)}</td>
                <td><div class="tpl-hosp">${isoPill('', r.country)}<span>${esc(r.hospital)}</span></div></td>
                <td><div class="tpl-prod">${esc(r.item_description)}</div><div class="tpl-code">${esc(r.item_code)}</div></td>
                <td class="tpl-nowrap"><b>${esc(r.lot) || '—'}</b>${r.serial_number ? `<span class="tpl-sub tpl-code">${esc(r.serial_number)}</span>` : ''}
                    ${r.label_data ? '<span class="tpl-sub"><i class="fas fa-barcode"></i> label scanned</span>' : ''}</td>
                <td class="tpl-num"><b>−${fmt(r.quantity)}</b></td>
                <td>${esc(r.reason) || '<span class="tpl-muted">—</span>'}</td>
                <td class="tpl-nowrap">${reportCell(r)}</td>
                <td class="tpl-nowrap">${recordedCell(r)}</td>
                <td class="tpl-nowrap">${entryActions('return', r)}</td>
            </tr>`).join('') || `<tr><td colspan="9" class="tpl-muted">No returns marked${month ? ' in ' + monthLabel(month) : ''}.
                ${d.consumption_enabled ? '<button type="button" class="tpl-link" data-tpl="mark-return">Mark one</button>' : ''}</td></tr>`;
    }

    // ── Edit a submitted use or return (3PL admins) ─────────────────────
    let editing = null;
    function openEdit(ref) {
        editing = findEntry(ref);
        if (!editing) return;
        const c = editing.entry;
        const isUse = editing.kind === 'use';
        $id('tplEditForm').reset();
        $id('tplEditTitleText').textContent = isUse ? 'Edit surgery use' : 'Edit return';
        $id('tplEditWhat').textContent = `${c.hospital} · ${c.item_description} · lot ${c.lot || '—'}`;
        $id('tplEditDateLabel').textContent = isUse ? 'Surgery date' : 'Return date';
        $id('tplEditDate').value = editing.date;
        $id('tplEditDate').max = today();
        $id('tplEditQty').value = c.quantity;
        // The entry's own serial, and any other of the lot still on hand.
        const lot = stockFor(c.hospital).find((l) => l.item_code === c.item_code && l.lot === c.lot);
        const serials = [...new Set([c.serial_number, ...((lot && lot.serials) || [])].filter(Boolean))];
        $id('tplEditSerialWrap').hidden = !serials.length;
        $id('tplEditSerial').innerHTML = (!c.serial_number || (lot && lot.loose > 0) ? '<option value="">No serial (lot-tracked unit)</option>' : '') +
            serials.map((sn) => `<option value="${esc(sn)}"${sn === c.serial_number ? ' selected' : ''}>${esc(sn)}</option>`).join('');
        $id('tplEditPatientWrap').hidden = !isUse;
        $id('tplEditPatient').value = isUse ? c.patient_reference : '';
        $id('tplEditNotesLabel').textContent = isUse ? 'Notes' : 'Reason';
        $id('tplEditNotes').value = isUse ? c.notes : c.reason;
        syncEditQty();
        formError('tplEditError', '');
        openModal('tplEditModal');
        setTimeout(() => $id('tplEditDate').focus(), 50);
    }

    function syncEditQty() {
        const serial = $id('tplEditSerial').value;
        $id('tplEditQty').disabled = Boolean(serial);
        if (serial) $id('tplEditQty').value = 1;
    }

    async function saveEdit(e) {
        e.preventDefault();
        const isUse = editing.kind === 'use';
        const payload = {
            [isUse ? 'consumption_date' : 'return_date']: $id('tplEditDate').value,
            quantity: parseInt($id('tplEditQty').value, 10) || 1,
            serial_number: $id('tplEditSerialWrap').hidden ? editing.entry.serial_number : $id('tplEditSerial').value,
            [isUse ? 'notes' : 'reason']: $id('tplEditNotes').value,
        };
        if (isUse) payload.patient_reference = $id('tplEditPatient').value;
        const button = $id('tplEditSave');
        button.disabled = true;
        try {
            await postJson(`${API}/${ENTRY_API[editing.kind]}/${editing.entry.id}/`, payload, 'PATCH');
            closeModals();
            toast('Entry changed — the change is in the audit log', 'success');
            await load();
        } catch (err) {
            formError('tplEditError', err.message);
        } finally {
            button.disabled = false;
        }
    }

    function updateReportLinks() {
        const scope = new URLSearchParams();
        if (state.country) scope.set('country', state.country);
        if (state.consignee) scope.set('consignee', state.consignee);
        const withMonth = new URLSearchParams(scope);
        // No month chosen yet: the one the Use & returns balance shows.
        const month = state.month !== null ? state.month : ((state.data && state.data.balance && state.data.balance.month) || '');
        if (month) withMonth.set('month', month);
        $id('tplInventoryXlsx').href = `${API}/reports/inventory/?${scope}`;
        $id('tplUsageXlsx').href = `${API}/reports/usage/?${withMonth}`;
        $id('tplMonthlyPdf').href = `${API}/reports/monthly/?${withMonth}`;
        $id('tplAgeingXlsx').href = `${API}/reports/ageing/?${scope}`;
        document.querySelectorAll('[data-month-label]').forEach((el) => { el.textContent = monthLabel(month); });
    }

    // ── Dialogs ─────────────────────────────────────────────────────────
    // Dialogs stack: a delivery note opened from an account sits on top of
    // it, and closing it goes back to the account.
    let modalZ = 0;
    function openModal(id) {
        const m = $id(id);
        modalZ = Math.max(modalZ, parseInt(getComputedStyle(m).zIndex, 10) || 1000) + 1;
        m.style.zIndex = modalZ;
        m.classList.add('active');
    }
    const isOpen = (id) => $id(id).classList.contains('active');
    function closeTopModal() {
        const open = [...document.querySelectorAll('.modal-overlay.active')];
        if (!open.length) return;
        open.sort((a, b) => (parseInt(b.style.zIndex, 10) || 0) - (parseInt(a.style.zIndex, 10) || 0))[0].classList.remove('active');
    }
    function closeModals() {
        document.querySelectorAll('.modal-overlay.active').forEach((m) => m.classList.remove('active'));
    }
    function formError(id, message) {
        const box = $id(id);
        box.hidden = !message;
        box.textContent = message || '';
    }
    async function postJson(url, payload, method = 'POST') {
        const resp = await fetch(url, {
            method, credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF },
            body: JSON.stringify(payload),
        });
        const body = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(body.error || body.detail || `HTTP ${resp.status}`);
        return body;
    }

    // kind: 'use' (used in surgery) or 'return' (handed back by the hospital) — one dialog for both.
    const use = { label: '', labelExpiry: '', kind: 'use' };
    const USE_KINDS = {
        use: { title: 'Record consumption', date: 'Surgery date', qty: 'Quantity used', notes: 'Notes',
               save: 'Deduct from stock', serial: 'Choose the serial used…', icon: 'fa-minus-circle' },
        return: { title: 'Mark returned', date: 'Return date', qty: 'Quantity returned', notes: 'Reason',
                  save: 'Mark returned', serial: 'Choose the serial returned…', icon: 'fa-undo-alt' },
    };

    function setUseKind(kind) {
        use.kind = kind;
        const k = USE_KINDS[kind];
        document.querySelectorAll('[data-use-kind]').forEach((b) => {
            const on = b.dataset.useKind === kind;
            b.classList.toggle('is-active', on);
            b.setAttribute('aria-pressed', String(on));
        });
        $id('tplUseTitleText').textContent = k.title;
        const icon = $id('tplUseTitle').querySelector('i');
        icon.className = `fas ${k.icon}`;
        icon.style.color = kind === 'return' ? 'var(--tpl-warning-dark)' : 'var(--tpl-danger)';
        $id('tplUseSave').className = `tpl-btn ${kind === 'return' ? 'btn-warning' : 'btn-danger'}`;
        $id('tplUseDateLabel').textContent = k.date;
        $id('tplUseQtyLabel').textContent = k.qty;
        $id('tplUseNotesLabel').textContent = k.notes;
        $id('tplUseNotes').placeholder = kind === 'return' ? 'e.g. surgery cancelled, wrong size' : 'Optional';
        $id('tplUseSaveText').textContent = k.save;
        $id('tplUseModal').querySelectorAll('[data-use-only]').forEach((el) => { el.hidden = kind !== 'use'; });
        $id('tplUseModal').querySelectorAll('[data-return-only]').forEach((el) => { el.hidden = kind !== 'return'; });
        fillSerials($id('tplUseSerial').value);
    }
    const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    const stockFor = (hospital) => (state.data.stock_index.find((h) => h.hospital === hospital) || { lots: [] }).lots;
    const lotKey = (l) => `${l.item_code}|${l.lot}`;

    function openUse(preset, kind = 'use') {
        const d = state.data;
        if (!d || !d.consumption_enabled) { toast('Go back to the latest data to record consumption', 'warning'); return; }
        if (!d.stock_index.length) { toast('Nothing on hand to deduct from yet', 'warning'); return; }
        $id('tplUseForm').reset();
        use.label = '';
        use.labelExpiry = '';
        $id('tplUseScanHint').textContent = 'Fills in product, lot, serial and expiry. Optional — you can also pick them below.';
        $id('tplUseDate').value = today();
        $id('tplUseDate').max = today();
        const hospital = (preset && preset.hospital) || state.consignee || (d.stock_index.length === 1 ? d.stock_index[0].hospital : '');
        $id('tplUseHospital').innerHTML = '<option value="">Choose the hospital…</option>' + d.stock_index.map((h) =>
            `<option value="${esc(h.hospital)}"${h.hospital === hospital ? ' selected' : ''}>${esc(h.hospital)}${h.country ? ' · ' + esc(h.country) : ''}</option>`).join('');
        fillLots(preset ? `${preset.item}|${preset.lot}` : '');
        setUseKind(kind);
        formError('tplUseError', '');
        syncUseDocsHint();
        openModal('tplUseModal');
        setTimeout(() => (preset ? $id('tplUsePatient') : $id('tplUseScan')).focus(), 50);
    }

    // Another use on the same day may already have brought that day's documents.
    function syncUseDocsHint() {
        const hospital = $id('tplUseHospital').value;
        const date = $id('tplUseDate').value;
        const docs = hospital && date ? dayDocs(hospital, date) : { usage: 0, invoice: 0 };
        const on = ['usage', 'invoice'].filter((k) => docs[k]).map((k) => DOCS[k].noun);
        $id('tplUseDocsHint').innerHTML = on.length
            ? `<i class="fas fa-check-circle tpl-good"></i> Already on file for this day: ${esc(on.join(' and '))}. Attach only what is missing.`
            : 'Both are per hospital per day. Optional now — the day stays pending on the Tracker until they are attached.';
    }

    function fillLots(selected) {
        const lots = stockFor($id('tplUseHospital').value);
        $id('tplUseLot').innerHTML = (lots.length ? '<option value="">Choose product and lot…</option>' : '<option value="">Choose the hospital first</option>') +
            lots.map((l) => `<option value="${esc(lotKey(l))}"${lotKey(l) === selected ? ' selected' : ''}>${esc(l.item_description)} · lot ${esc(l.lot || '—')} · ${fmt(l.on_hand)} on hand${l.expiry_date ? ' · exp ' + fmtDate(l.expiry_date) : ''}</option>`).join('');
        fillSerials('');
    }

    function currentLot() {
        const key = $id('tplUseLot').value;
        return stockFor($id('tplUseHospital').value).find((l) => lotKey(l) === key) || null;
    }

    function fillSerials(selected) {
        const lot = currentLot();
        const serials = lot ? lot.serials : [];
        $id('tplUseSerialWrap').hidden = !serials.length;
        $id('tplUseSerial').innerHTML = (lot && lot.loose > 0 ? '<option value="">No serial (lot-tracked unit)</option>' : `<option value="">${USE_KINDS[use.kind].serial}</option>`) +
            serials.map((sn) => `<option value="${esc(sn)}"${sn === selected ? ' selected' : ''}>${esc(sn)}</option>`).join('');
        syncQty();
    }

    function syncQty() {
        const lot = currentLot();
        const serial = $id('tplUseSerial').value;
        const qty = $id('tplUseQty');
        qty.disabled = Boolean(serial);
        if (serial) qty.value = 1;
        qty.max = lot ? Math.max(lot.loose, 1) : '';
        renderPreview();
    }

    function renderPreview() {
        const lot = currentLot();
        const box = $id('tplUsePreview');
        if (!lot) { box.innerHTML = ''; return; }
        const qty = Math.max(1, parseInt($id('tplUseQty').value, 10) || 1);
        const after = lot.on_hand - qty;
        box.innerHTML = `<span>${esc(lot.item_description)} · lot ${esc(lot.lot || '—')} at ${esc($id('tplUseHospital').value)}</span>
            <span class="tpl-preview-math"><b>${fmt(lot.on_hand)}</b> on hand <span class="tpl-used">− ${fmt(qty)}</span> = <b class="${after < 0 ? 'tpl-neg' : ''}">${fmt(after)}</b></span>`;
    }

    async function applyScan(raw) {
        if (!raw.trim()) return;
        const hint = $id('tplUseScanHint');
        try {
            const p = await postJson(`${API}/label/`, { raw });
            use.label = raw;
            use.labelExpiry = p.expiry_date || '';
            // Find the hospital(s) holding this lot — prefer the chosen one.
            const matches = state.data.stock_index.filter((h) => h.lots.some((l) => l.item_code === p.item_code && l.lot === p.lot
                && (!p.serial_number || l.serials.includes(p.serial_number) || l.loose > 0)));
            let hospital = $id('tplUseHospital').value;
            if (!matches.some((h) => h.hospital === hospital)) hospital = matches.length === 1 ? matches[0].hospital : hospital;
            if (!matches.length) {
                hint.innerHTML = `<span class="tpl-warn-text">Read ${esc(p.item_code)} · lot ${esc(p.lot || '?')}${p.serial_number ? ' · ' + esc(p.serial_number) : ''} — no hospital has this on hand.</span>`;
                return;
            }
            $id('tplUseHospital').value = hospital;
            fillLots(`${p.item_code}|${p.lot}`);
            const lot = currentLot();
            if (lot && p.serial_number && lot.serials.includes(p.serial_number)) {
                $id('tplUseSerial').value = p.serial_number;
                syncQty();
            }
            hint.innerHTML = `<i class="fas fa-check-circle tpl-good"></i> Read ${esc(p.item_code)} · lot ${esc(p.lot)}${p.serial_number ? ' · serial ' + esc(p.serial_number) : ''}${p.expiry_date ? ' · exp ' + fmtDate(p.expiry_date) : ''}${matches.length > 1 && !hospital ? ' — choose which hospital' : ''}`;
            $id('tplUsePatient').focus();
        } catch (err) {
            hint.innerHTML = `<span class="tpl-warn-text">${esc(err.message)} <span class="tpl-mono">${esc(raw)}</span></span>`;
        }
    }

    async function saveUse(e) {
        e.preventDefault();
        const lot = currentLot();
        if (!$id('tplUseHospital').value || !lot) { formError('tplUseError', 'Choose the hospital and the product/lot that was used.'); return; }
        if (lot.serials.length && lot.loose <= 0 && !$id('tplUseSerial').value) { formError('tplUseError', 'Choose the serial number that was used.'); return; }
        if (use.kind === 'return') { await saveReturn(lot); return; }
        const payload = {
            hospital: $id('tplUseHospital').value,
            item_code: lot.item_code,
            lot: lot.lot,
            serial_number: $id('tplUseSerial').value,
            quantity: parseInt($id('tplUseQty').value, 10) || 1,
            consumption_date: $id('tplUseDate').value,
            patient_reference: $id('tplUsePatient').value,
            notes: $id('tplUseNotes').value,
            label_data: use.label,
            label_expiry: use.labelExpiry,
        };
        const button = $id('tplUseSave');
        button.disabled = true;
        // That day's usage form / PO and sales invoice travel with the entry when chosen.
        const usageFiles = [...$id('tplUseFormFile').files];
        const invoiceFiles = [...$id('tplUseInvoiceFile').files];
        try {
            let body;
            if (usageFiles.length || invoiceFiles.length) {
                const fd = new FormData();
                fd.append('payload', JSON.stringify(payload));
                usageFiles.forEach((f) => fd.append('usage_files', f));
                invoiceFiles.forEach((f) => fd.append('invoice_files', f));
                body = await postForm(`${API}/consumption/`, fd);
            } else {
                body = await postJson(`${API}/consumption/`, payload);
            }
            $id('tplUseModal').classList.remove('active');
            setLedger('use');
            toast(`Deducted ${fmt(body.entry.quantity)} × ${body.entry.item_description} at ${body.entry.hospital}` +
                  (body.documents ? ` · ${plural(body.documents, 'document')} attached` : ''), 'success');
            await load();
        } catch (err) {
            formError('tplUseError', err.message);
        } finally {
            button.disabled = false;
        }
    }

    async function saveReturn(lot) {
        const payload = {
            hospital: $id('tplUseHospital').value,
            item_code: lot.item_code,
            lot: lot.lot,
            serial_number: $id('tplUseSerial').value,
            quantity: parseInt($id('tplUseQty').value, 10) || 1,
            return_date: $id('tplUseDate').value,
            reason: $id('tplUseNotes').value,
            label_data: use.label,
        };
        const button = $id('tplUseSave');
        button.disabled = true;
        try {
            const body = await postJson(`${API}/returns/`, payload);
            $id('tplUseModal').classList.remove('active');
            setLedger('return');
            toast(`Marked returned: ${fmt(body.entry.quantity)} × ${body.entry.item_description} from ${body.entry.hospital}`, 'success');
            await load();
        } catch (err) {
            formError('tplUseError', err.message);
        } finally {
            button.disabled = false;
        }
    }

    // A use or a marked return; `ref` is "use|id" or "return|id".
    const ENTRY_API = { use: 'consumption', return: 'returns' };
    function findEntry(ref) {
        const [kind, id] = ref.split('|');
        const list = kind === 'use' ? state.data.consumption : state.data.returns;
        const entry = list.find((c) => String(c.id) === id);
        return entry ? { kind, entry, date: kind === 'use' ? entry.consumption_date : entry.return_date } : null;
    }

    let voiding = null;
    function openVoid(ref) {
        voiding = findEntry(ref);
        if (!voiding) return;
        const c = voiding.entry;
        $id('tplVoidForm').reset();
        $id('tplVoidWhat').textContent = `${fmtDate(voiding.date)} · ${c.hospital} · ${c.quantity} × ${c.item_description} (lot ${c.lot || '—'}). ` +
            (voiding.kind === 'use' ? 'The unit goes back into stock' : 'The units count as at the hospital again') + '; the entry stays on record as voided.';
        formError('tplVoidError', '');
        openModal('tplVoidModal');
        setTimeout(() => $id('tplVoidReason').focus(), 50);
    }
    async function saveVoid(e) {
        e.preventDefault();
        const reason = $id('tplVoidReason').value.trim();
        if (!reason) { formError('tplVoidError', 'Give a reason for voiding the entry.'); return; }
        try {
            await postJson(`${API}/${ENTRY_API[voiding.kind]}/${voiding.entry.id}/void/`, { reason });
            closeModals();
            toast(voiding.kind === 'use' ? 'Use voided — the unit is back in stock' : 'Return voided — the units count as at the hospital again', 'success');
            await load();
        } catch (err) {
            formError('tplVoidError', err.message);
        }
    }

    let expiryLot = null;
    function openExpiry(el) {
        expiryLot = { item_code: el.dataset.expiry, lot: el.dataset.expiryLot };
        $id('tplExpiryWhat').textContent = `${el.dataset.expiryName} · lot ${el.dataset.expiryLot}. Applies to every unit of this lot, at every hospital.`;
        $id('tplExpiryDate').value = el.dataset.expiryDate || '';
        formError('tplExpiryError', '');
        openModal('tplExpiryModal');
    }
    async function saveExpiry(value) {
        try {
            await postJson(`${API}/lot-expiry/`, { ...expiryLot, expiry_date: value });
            closeModals();
            toast(value ? `Expiry set to ${fmtDate(value)}` : 'Expiry cleared', 'success');
            await load();
        } catch (err) {
            formError('tplExpiryError', err.message);
        }
    }

    // ── Uploads ─────────────────────────────────────────────────────────
    function pickFile() { $id('tplFile').click(); }

    // One drop: a Shipments Report or a Usage sheet, plus the documents the
    // sheet names (proofs of delivery; usage forms / POs and sales invoices).
    async function upload(fileList) {
        const files = [...(fileList || [])];
        if (!files.length) return;
        const sheets = files.filter((f) => /\.(xlsx|xlsm)$/i.test(f.name));
        const docs = files.filter((f) => !/\.(xlsx|xlsm)$/i.test(f.name));
        if (sheets.length !== 1) {
            toast(sheets.length ? 'Drop one sheet at a time' : 'Add the .xlsx sheet — documents come in with the sheet that names them', 'error');
            $id('tplFile').value = '';
            return;
        }
        const file = sheets[0];
        const drop = $id('tplDrop');
        const label = $id('tplDropFile');
        drop.classList.add('is-busy');
        label.hidden = false;
        label.innerHTML = `<i class="fas fa-spinner fa-spin"></i> Reading <strong>${esc(file.name)}</strong>${docs.length ? ` and ${plural(docs.length, 'document')}` : ''}…`;
        const fd = new FormData();
        fd.append('file', file);
        docs.forEach((f) => fd.append('files', f));
        try {
            const body = await postForm(`${API}/upload/`, fd);
            showUploadResult(body);
            const u = body.upload;
            const what = body.kind === 'usage' ? `${plural(body.recorded, 'use')} recorded` : `${plural(u.rows_imported, 'line')} imported`;
            toast(`${what} from ${u.filename}`, u.rows_skipped ? 'warning' : 'success');
            state.upload = '';  // land on the latest data, which now includes this file
            await load();
        } catch (err) {
            showUploadResult(null, err.status ? err.message : 'Network error during upload — ' + err.message);
            toast(err.status ? err.message : 'Network error during upload', 'error');
        } finally {
            drop.classList.remove('is-busy');
            label.hidden = true;
            $id('tplFile').value = '';
        }
    }

    function showUploadResult(body, error) {
        const box = $id('tplUploadResult');
        box.hidden = false;
        if (error) {
            box.className = 'tpl-upload-result is-error';
            box.innerHTML = `<i class="fas fa-times-circle"></i> ${esc(error)}`;
            return;
        }
        const u = body.upload;
        const errors = body.errors || [];
        const hard = errors.filter((e) => !e.warning).length;
        box.className = 'tpl-upload-result ' + (u.rows_skipped || hard ? 'is-warn' : 'is-ok');
        const docs = body.documents ? ` · ${plural(body.documents, 'document')} attached` : '';
        const summary = body.kind === 'usage'
            ? `${plural(body.recorded, 'use')} recorded${body.already_on_file ? `, ${fmt(body.already_on_file)} already on file` : ''}${u.rows_skipped ? `, <b>${fmt(u.rows_skipped)} skipped</b>` : ''}${docs}.`
            : `${plural(u.rows_imported, 'line')} imported, ${fmt(u.delivery_notes_new)} new and ${fmt(u.delivery_notes_replaced)} updated delivery notes${u.rows_skipped ? `, <b>${fmt(u.rows_skipped)} skipped</b>` : ''}${docs}.`;
        let html = `
            <div class="tpl-result-line">
                <i class="fas ${u.rows_skipped || hard ? 'fa-exclamation-triangle' : 'fa-check-circle'}"></i>
                <span><strong>${esc(u.filename)}</strong> — ${summary}</span>
                <button type="button" class="tpl-btn btn-primary btn-sm" data-goto="tracker">Open the Tracker <i class="fas fa-arrow-right"></i></button>
            </div>`;
        if (errors.length) {
            html += `<details class="tpl-result-errors"${hard ? ' open' : ''}><summary>${plural(errors.length, 'note')} to check</summary><ul>` +
                errors.slice(0, 200).map((e) => `<li class="${e.warning ? 'is-warning' : ''}">${e.row ? `Row ${e.row}: ` : ''}${esc(e.message)}</li>`).join('') +
                '</ul></details>';
        }
        box.innerHTML = html;
    }

    const SOURCE_ICON = { manual: 'fa-keyboard', usage: 'fa-procedures', excel: 'fa-file-excel' };

    function renderHistory(uploads) {
        const body = $id('tplHistory');
        if (!uploads.length) {
            body.innerHTML = '<tr><td colspan="6" class="tpl-muted">No uploads yet — the first one will appear here.</td></tr>';
            return;
        }
        const viewing = String(state.upload);
        body.innerHTML = uploads.map((u) => {
            const usage = u.source === 'usage';
            let current;
            if (usage) current = '<span class="badge badge-purple">Surgery use</span>';
            else if (u.current_lines === null || u.current_lines === undefined) current = '';
            else if (!u.rows_imported) current = '<span class="badge badge-gray">Nothing imported</span>';
            else if (u.current_lines >= u.rows_imported) current = '<span class="badge badge-green">All current</span>';
            else if (!u.current_lines) current = '<span class="badge badge-gray">Superseded</span>';
            else current = `<span class="badge badge-blue">${fmt(u.current_lines)} of ${fmt(u.rows_imported)}</span>`;
            const isViewing = viewing === String(u.id);
            let download = '<span class="tpl-btn btn-ghost btn-sm tpl-nofile" title="Original file not kept — uploaded before files were stored"><i class="fas fa-download"></i></span>';
            if (u.source === 'manual') download = '';
            else if (u.has_file) download = `<a class="tpl-btn btn-ghost btn-sm" href="${API}/uploads/${u.id}/file/" title="Download the original file"><i class="fas fa-download"></i></a>`;
            let view = `<button type="button" class="tpl-btn btn-outline btn-sm" data-view-upload="${u.id}"${u.rows_imported ? '' : ' disabled'}><i class="fas fa-eye"></i> View</button>`;
            if (isViewing) view = '<button type="button" class="tpl-btn btn-gray btn-sm" data-tpl="latest">Close</button>';
            else if (usage) view = '';
            const contents = usage
                ? `${plural(u.rows_imported, 'use')} recorded${u.rows_skipped ? ` <span class="tpl-warn-text">· ${fmt(u.rows_skipped)} skipped</span>` : ''}`
                : `${plural(u.rows_imported, 'line')}${u.rows_skipped ? ` <span class="tpl-warn-text">· ${fmt(u.rows_skipped)} skipped</span>` : ''}
                   <span class="tpl-sub">${fmt(u.delivery_notes_new)} new · ${fmt(u.delivery_notes_replaced)} updated DNs</span>`;
            return `
            <tr class="${isViewing ? 'is-viewing' : ''}">
                <td><div class="tpl-prod tpl-file is-${esc(u.source)}" title="${esc(u.filename)}"><i class="fas ${SOURCE_ICON[u.source] || 'fa-file-excel'}"></i><span>${esc(u.filename)}</span></div>
                    ${u.error_count ? `<span class="tpl-sub tpl-warn-text">${plural(u.error_count, 'note')} to check</span>` : ''}</td>
                <td class="tpl-nowrap">${esc(fmtStamp(u.uploaded_at))}<span class="tpl-sub">${esc(u.uploaded_by || '—')}</span></td>
                <td class="tpl-nowrap">${u.first_ship_date ? `${fmtDate(u.first_ship_date)} → ${fmtDate(u.last_ship_date)}` : '—'}</td>
                <td class="tpl-nowrap">${contents}</td>
                <td>${current}</td>
                <td class="tpl-nowrap tpl-actions">${view} ${download}
                    <button type="button" class="tpl-btn btn-ghost btn-sm tpl-del-btn" data-del-upload="${u.id}" title="Delete this upload and everything it brought in" aria-label="Delete ${esc(u.filename)}"><i class="fas fa-trash-alt"></i></button></td>
            </tr>`;
        }).join('');
    }

    // ── Email reminders ─────────────────────────────────────────────────
    // One email per person: a salesperson gets their own pending documents,
    // a country head their whole country. The server picks who gets what.
    let remind = null;

    async function openReminders(only) {
        remind = null;
        $id('tplRemindGo').disabled = true;
        $id('tplRemindTest').hidden = true;
        formError('tplRemindError', '');
        $id('tplRemindBody').innerHTML = '<p class="tpl-muted"><i class="fas fa-spinner fa-spin"></i> Gathering what is pending…</p>';
        openModal('tplRemindModal');
        try {
            const resp = await fetch(`${API}/reminders/`, { credentials: 'same-origin' });
            const body = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(body.error || body.detail || `HTTP ${resp.status}`);
            remind = body;
            const wanted = only ? only.toLowerCase() : null;
            remind.chosen = new Set(body.recipients.filter((r) => !wanted || r.name.toLowerCase() === wanted).map((r) => r.key));
            renderReminders();
        } catch (err) {
            $id('tplRemindBody').innerHTML = '';
            formError('tplRemindError', err.message);
        }
    }

    function renderReminders() {
        const { recipients, chosen, test_recipient: test } = remind;
        const testBox = $id('tplRemindTest');
        testBox.hidden = !test;
        testBox.innerHTML = test ? `<i class="fas fa-flask"></i><span>Test mode — every reminder goes to <b>${esc(test)}</b></span>` : '';
        if (!recipients.length) {
            $id('tplRemindBody').innerHTML = `<div class="empty-state tpl-board-empty"><i class="fas fa-check-circle"></i>
                <p><strong>Nothing pending</strong></p><p>There is nobody to remind.</p></div>`;
            updateRemindButton();
            return;
        }
        const chips = (c) => ['dn', 'pod', 'usage', 'invoice'].filter((k) => c[k])
            .map((k) => `<span class="tpl-pend" title="${DOCS[k].label} pending">${DOCS[k].short} <b>${fmt(c[k])}</b></span>`).join('');
        const all = recipients.every((r) => chosen.has(r.key));
        $id('tplRemindBody').innerHTML = `
            <table class="tpl-remind-table">
                <thead><tr>
                    <th><input type="checkbox" data-remind-all aria-label="Everyone"${all ? ' checked' : ''}></th>
                    <th>Who</th><th>Covers</th><th>Pending</th><th></th>
                </tr></thead>
                <tbody>${recipients.map((r) => `
                    <tr class="${chosen.has(r.key) ? 'is-on' : ''}">
                        <td><input type="checkbox" data-remind-key="${esc(r.key)}" aria-label="${esc(r.name)}"${chosen.has(r.key) ? ' checked' : ''}></td>
                        <td><strong>${esc(r.name)}</strong> <span class="tpl-role tpl-role-${r.role}">${esc(r.role_label)}</span>
                            <small class="tpl-sub">${esc(r.email || 'No email on file')}</small></td>
                        <td>${r.countries.map((c) => esc(countryLabel(c))).join(', ')}<small class="tpl-sub">${plural(r.accounts, 'account')}</small></td>
                        <td><span class="tpl-acc-chips">${chips(r.counts)}</span></td>
                        <td><a class="tpl-btn btn-ghost btn-sm" href="${API}/reminders/email/?key=${encodeURIComponent(r.key)}" target="_blank" rel="noopener" title="See the email"><i class="fas fa-eye"></i></a></td>
                    </tr>`).join('')}</tbody>
            </table>`;
        updateRemindButton();
    }

    function updateRemindButton() {
        const n = remind ? remind.chosen.size : 0;
        const button = $id('tplRemindGo');
        button.disabled = !n;
        button.innerHTML = `<i class="fas fa-paper-plane"></i> Send${n ? ' ' + plural(n, 'reminder') : ''}`;
    }

    function toggleRemind(el) {
        if (!remind) return;
        if (el.matches('[data-remind-all]')) {
            remind.chosen = new Set(el.checked ? remind.recipients.map((r) => r.key) : []);
        } else if (el.checked) remind.chosen.add(el.dataset.remindKey);
        else remind.chosen.delete(el.dataset.remindKey);
        renderReminders();
    }

    async function sendReminders() {
        if (!remind || !remind.chosen.size) return;
        const button = $id('tplRemindGo');
        button.disabled = true;
        button.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Sending…';
        formError('tplRemindError', '');
        try {
            const body = await postJson(`${API}/reminders/`, { keys: [...remind.chosen] });
            const where = body.test_recipient ? ` to ${body.test_recipient}` : '';
            const problems = [...body.failed.map((f) => `${f.name}: ${f.error}`), ...body.skipped.map((s) => `${s.name}: ${s.reason}`)];
            if (body.sent.length) toast(`${plural(body.sent.length, 'reminder')} sent${where}`, 'success');
            if (problems.length) {
                formError('tplRemindError', `Not sent — ${problems.join(' · ')}`);
                updateRemindButton();
            } else {
                $id('tplRemindModal').classList.remove('active');
            }
        } catch (err) {
            formError('tplRemindError', err.message);
            updateRemindButton();
        }
    }

    // ── Deleting an upload ──────────────────────────────────────────────
    // The server works out what the upload brought in — lines, notes no other
    // upload has, documents, uses — and what an older upload restores; the
    // dialog shows that before anything is deleted.
    let deleting = null;

    async function openDeleteUpload(id) {
        deleting = null;
        $id('tplDelUploadGo').disabled = true;
        formError('tplDelUploadError', '');
        $id('tplDelUploadBody').innerHTML = '<p class="tpl-muted"><i class="fas fa-spinner fa-spin"></i> Working out what it would remove…</p>';
        openModal('tplDelUploadModal');
        try {
            const resp = await fetch(`${API}/uploads/${id}/impact/`, { credentials: 'same-origin' });
            const impact = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(impact.error || impact.detail || `HTTP ${resp.status}`);
            deleting = impact;
            renderDeleteImpact(impact);
            $id('tplDelUploadGo').disabled = false;
        } catch (err) {
            $id('tplDelUploadBody').innerHTML = '';
            formError('tplDelUploadError', err.message);
        }
    }

    function renderDeleteImpact(p) {
        const u = p.upload;
        const items = [];
        if (p.lines) items.push(`<li><b>${plural(p.lines, 'shipment line')}</b> from ${plural(p.notes, 'delivery note')}</li>`);
        if (p.notes_removed) {
            items.push(`<li><b>${plural(p.notes_removed, 'delivery note')}</b> removed completely — no other upload has them${p.documents ? `, with ${plural(p.documents, 'document')} and their salesperson` : ''}</li>`);
        }
        if (p.notes_restored) {
            items.push(`<li><b>${plural(p.notes_restored, 'delivery note')}</b> go back to the copy in ${p.restored_from.map((r) => `<b>${esc(r.filename)}</b>`).join(', ')}</li>`);
        }
        if (p.uses) items.push(`<li><b>${plural(p.uses, 'surgery use')}</b> it recorded — their stock comes back</li>`);
        $id('tplDelUploadBody').innerHTML = `
            <p class="tpl-modal-intro"><b>${esc(u.filename)}</b> · uploaded ${esc(fmtStamp(u.uploaded_at))}${u.uploaded_by ? ' by ' + esc(u.uploaded_by) : ''}</p>
            <p>Deleting it removes everything it brought in:</p>
            <ul class="tpl-del-list">${items.join('') || '<li>Nothing else — it imported no lines.</li>'}</ul>
            ${p.uses_at_risk ? `<div class="tpl-form-error"><i class="fas fa-exclamation-triangle"></i>${plural(p.uses_at_risk, 'surgery use')} recorded against this stock will no longer have it. They show as gaps until they are voided or the shipments are uploaded again.</div>` : ''}
            <p class="tpl-muted">This cannot be undone, and the original file goes too — download it first if you may need it again.</p>`;
    }

    async function confirmDeleteUpload() {
        if (!deleting) return;
        const button = $id('tplDelUploadGo');
        button.disabled = true;
        const id = deleting.upload.id;
        try {
            const body = await postForm(`${API}/uploads/${id}/`, null, 'DELETE');
            $id('tplDelUploadModal').classList.remove('active');
            toast(`${body.upload.filename} deleted`, 'success');
            if (String(state.upload) === String(id)) state.upload = '';
            await load();
        } catch (err) {
            formError('tplDelUploadError', err.message);
            button.disabled = false;
        }
    }

    function viewUpload(id) {
        state.upload = id ? String(id) : '';
        state.open.clear();
        if (state.tab === 'uploads') state.tab = 'overview';
        load();
        window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    // ── Manual entry ────────────────────────────────────────────────────
    // One delivery note typed in by hand. The server loads it exactly like a
    // one-note upload, so it shows up in the history and replaces (or is
    // later replaced by) the same note from a report.
    const MAX_FILES = 10;
    const MAX_FILE_BYTES = 10 * 1024 * 1024;
    // names: item code → description, as label scans return them for products not shipped yet.
    const manual = { docs: { dn: [], pod: [] }, pickKind: 'dn', lastScan: { raw: '', at: 0 }, names: {}, editing: null };

    function setMode(mode) {
        state.mode = mode;
        if (mode !== 'manual') stopCamera('tplMnCam');
        document.querySelectorAll('[data-mode]').forEach((b) => {
            const on = b.dataset.mode === mode;
            b.classList.toggle('is-active', on);
            b.setAttribute('aria-pressed', String(on));
        });
        document.querySelectorAll('[data-mode-pane]').forEach((p) => { p.hidden = p.dataset.modePane !== mode; });
        if (mode === 'manual' && !$id('tplMnLines').children.length) addLine();
        // A note dated tomorrow puts stock at the hospital that is not there yet.
        if (mode === 'manual') $id('tplMnDate').max = today();
    }

    function openManual() {
        showTab('uploads');
        setMode('manual');
        setTimeout(() => $id('tplMnDn').focus(), 50);
    }

    function renderManualOptions(d) {
        $id('tplSalesList').innerHTML = (d.salespeople || []).filter((p) => p.is_active).map((p) =>
            `<option value="${esc(p.name)}">${esc([p.role === 'head' ? 'Country head' : 'Sales rep', p.country].filter(Boolean).join(' · '))}</option>`).join('');
        $id('tplShipToList').innerHTML = (d.ship_to_options || []).map((o) =>
            `<option value="${esc(o.ship_to_desc)}">${o.display_name !== o.ship_to_desc ? esc(o.display_name) : ''}</option>`).join('');
        $id('tplMnFiles').accept = d.document_accept || '';
        $id('tplDocFiles').accept = d.document_accept || '';
        $id('tplUseFormFile').accept = d.document_accept || '';
        $id('tplUseInvoiceFile').accept = d.document_accept || '';
    }

    function fillShipToCode() {
        const value = $id('tplMnShipTo').value.trim();
        const match = (state.data.ship_to_options || []).find((o) => o.ship_to_desc === value);
        if (match && match.ship_to_code && !$id('tplMnShipCode').value.trim()) $id('tplMnShipCode').value = match.ship_to_code;
    }

    function addLine(prefill) {
        const p = prefill || {};
        const tr = document.createElement('tr');
        tr.innerHTML = `
            <td><input type="text" class="tpl-in tpl-mono" data-f="item_code" maxlength="50" value="${esc(p.item_code)}" aria-label="Item code (GTIN)"></td>
            <td><input type="text" class="tpl-in tpl-mn-desc" data-f="item_description" maxlength="255" value="${esc(p.item_description)}" aria-label="Description"></td>
            <td><input type="text" class="tpl-in" data-f="lot" maxlength="100" value="${esc(p.lot)}" aria-label="Lot"></td>
            <td><input type="text" class="tpl-in tpl-mono" data-f="serial_number" maxlength="100" value="${esc(p.serial_number)}" aria-label="Serial number"></td>
            <td><input type="number" class="tpl-in tpl-mn-qty" data-f="quantity" min="1" step="1" value="${esc(p.quantity || 1)}" aria-label="Quantity"></td>
            <td><input type="date" class="tpl-in" data-f="expiry_date" value="${esc(p.expiry_date)}" aria-label="Expiry date"></td>
            <td><button type="button" class="tpl-btn btn-ghost btn-sm" data-remove-line title="Remove this line" aria-label="Remove this line"><i class="fas fa-times"></i></button></td>`;
        $id('tplMnLines').appendChild(tr);
        syncLine(tr);
        return tr;
    }

    function lineValues(tr) {
        const v = {};
        tr.querySelectorAll('[data-f]').forEach((input) => { v[input.dataset.f] = input.value.trim(); });
        return v;
    }
    const lineIsBlank = (v) => !(v.item_code || v.item_description || v.lot || v.serial_number);
    // The table's columns, in order — a paste from Excel fills them left to right.
    const LINE_FIELDS = ['item_code', 'item_description', 'lot', 'serial_number', 'quantity', 'expiry_date'];

    // 31.07.2028, 31/07/28, 2028-07-31 → 2028-07-31 (European day-first, as the reports are).
    function toIsoDate(text) {
        const s = String(text || '').trim();
        let m = s.match(/^(\d{4})-(\d{1,2})-(\d{1,2})/);
        if (m) return `${m[1]}-${m[2].padStart(2, '0')}-${m[3].padStart(2, '0')}`;
        m = s.match(/^(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})$/);
        if (m) return `${m[3].length === 2 ? '20' + m[3] : m[3]}-${m[2].padStart(2, '0')}-${m[1].padStart(2, '0')}`;
        return '';
    }

    function setLineValue(tr, field, value) {
        let v = String(value === null || value === undefined ? '' : value).trim();
        if (field === 'expiry_date') v = toIsoDate(v);
        // Excel shows a GTIN-12/13 without the leading zeros of its GTIN-14.
        else if (field === 'item_code' && /^\d{12,13}$/.test(v)) v = v.padStart(14, '0');
        else if (field === 'quantity') v = String(parseInt(v.replace(/[^\d]/g, ''), 10) || 1);
        if (field === 'item_code') delete tr.dataset.scanned;
        tr.querySelector(`[data-f=${field}]`).value = v;
    }

    function updateLineCount() {
        const lines = [...$id('tplMnLines').children].map(lineValues).filter((v) => !lineIsBlank(v));
        const units = lines.reduce((sum, v) => sum + (v.serial_number ? 1 : (parseInt(v.quantity, 10) || 0)), 0);
        $id('tplMnCount').textContent = lines.length ? `${plural(lines.length, 'line')} · ${plural(units, 'unit')}` : '';
        $id('tplMnClearLines').hidden = lines.length < 2;
    }

    function showItemsResult(html, kind) {
        const box = $id('tplMnItemsResult');
        box.hidden = !html;
        box.className = `tpl-items-result is-${kind || 'ok'}`;
        box.innerHTML = html || '';
    }

    // Import: the server reads the item list; the rows land in the table for review, nothing is saved yet.
    async function importItems(file) {
        $id('tplMnItemsFile').value = '';
        if (!file) return;
        const fd = new FormData();
        fd.append('file', file);
        showItemsResult(`<i class="fas fa-spinner fa-spin"></i> Reading <b>${esc(file.name)}</b>…`, 'busy');
        try {
            const body = await postForm(`${API}/manual-items/`, fd);
            const blanks = [...$id('tplMnLines').children].filter((tr) => lineIsBlank(lineValues(tr)));
            body.lines.forEach((line) => {
                const tr = blanks.shift() || addLine();
                LINE_FIELDS.forEach((f) => setLineValue(tr, f, line[f]));
                syncLine(tr);
            });
            updateLineCount();
            const skipped = body.errors.length ? `
                <details><summary>${plural(body.errors.length, 'row')} skipped</summary><ul>${body.errors.map((e) =>
                    `<li>Row ${e.row}: ${esc(e.message)}</li>`).join('')}</ul></details>` : '';
            showItemsResult(`<i class="fas ${body.lines.length ? 'fa-check-circle' : 'fa-exclamation-triangle'}"></i>
                ${plural(body.lines.length, 'line')} added from <b>${esc(file.name)}</b>${body.lines.length ? ' — check them, then save.' : '.'}${skipped}`,
                body.errors.length || !body.lines.length ? 'warn' : 'ok');
        } catch (err) {
            showItemsResult(`<i class="fas fa-times-circle"></i> ${esc(err.message)}`, 'error');
        }
    }

    // Paste: rows copied from Excel fill the table like a spreadsheet, from the cell pasted into.
    function pasteLines(e) {
        const input = e.target.closest('[data-f]');
        if (!input) return;
        const text = (e.clipboardData || window.clipboardData).getData('text') || '';
        if (!/[\t\n]/.test(text.trim())) return;  // one value: an ordinary paste
        e.preventDefault();
        let rows = text.replace(/\r/g, '').split('\n').filter((r) => r.trim() !== '').map((r) => r.split('\t'));
        // A header row copied along ("ITEM", "Item code"…) is not a line.
        if (rows.length && /^[a-z\s()/.-]+$/i.test((rows[0][0] || '').trim()) && /item|gtin|product|code/i.test(rows[0][0])) rows = rows.slice(1);
        const start = LINE_FIELDS.indexOf(input.dataset.f);
        let tr = input.closest('tr');
        rows.forEach((cells, i) => {
            if (i > 0) tr = tr.nextElementSibling || addLine();
            cells.forEach((value, j) => {
                const field = LINE_FIELDS[start + j];
                if (field) setLineValue(tr, field, value);
            });
            syncLine(tr);
        });
        updateLineCount();
        showItemsResult(`<i class="fas fa-paste"></i> ${plural(rows.length, 'row')} pasted — check them, then save.`, 'ok');
    }

    function syncLine(tr) {
        // A serial number is one unit.
        const serial = tr.querySelector('[data-f=serial_number]').value.trim();
        const qty = tr.querySelector('[data-f=quantity]');
        if (serial) qty.value = 1;
        qty.disabled = Boolean(serial);
        // Fill the description of a product seen before — but never over one typed by hand.
        const desc = tr.querySelector('[data-f=item_description]');
        const code = tr.querySelector('[data-f=item_code]').value.trim();
        const known = (state.data && state.data.known_products || {})[code] || manual.names[code] || '';
        if (!desc.value.trim() || desc.value === desc.dataset.auto) {
            desc.value = known;
            desc.dataset.auto = known;
        }
        // A label carries no description, so a scanned line may go without one.
        desc.placeholder = tr.dataset.scanned ? 'Optional — not on the label' : '';
        updateLineCount();
    }

    function removeLine(button) {
        button.closest('tr').remove();
        if (!$id('tplMnLines').children.length) addLine();
        updateLineCount();
    }

    function clearLines() {
        if (!window.confirm('Remove every item line from this entry?')) return;
        $id('tplMnLines').innerHTML = '';
        addLine();
        showItemsResult('');
    }

    async function scanToLine(raw) {
        raw = raw.trim();
        // Enter and the field's change event both arrive for one scan.
        if (!raw || (raw === manual.lastScan.raw && Date.now() - manual.lastScan.at < 1500)) return;
        manual.lastScan = { raw, at: Date.now() };
        const hint = $id('tplMnScanHint');
        try {
            const p = await postJson(`${API}/label/`, { raw });
            if (p.item_description) manual.names[p.item_code] = p.item_description;
            const rows = [...$id('tplMnLines').children];
            // The same lot-tracked product scanned again is one more unit, not a new line.
            const same = !p.serial_number && rows.find((tr) => {
                const v = lineValues(tr);
                return v.item_code === p.item_code && v.lot === p.lot && !v.serial_number;
            });
            if (same) {
                const qty = same.querySelector('[data-f=quantity]');
                qty.value = (parseInt(qty.value, 10) || 0) + 1;
            } else {
                const tr = rows.find((row) => lineIsBlank(lineValues(row))) || addLine();
                const put = (f, value) => { if (value) tr.querySelector(`[data-f=${f}]`).value = value; };
                tr.dataset.scanned = '1';
                put('item_code', p.item_code);
                put('lot', p.lot);
                put('serial_number', p.serial_number);
                put('expiry_date', p.expiry_date);
                syncLine(tr);
            }
            hint.innerHTML = `<i class="fas fa-check-circle tpl-good"></i> Added ${esc(p.item_code)}${p.lot ? ' · lot ' + esc(p.lot) : ''}${p.serial_number ? ' · serial ' + esc(p.serial_number) : ''}${p.expiry_date ? ' · exp ' + fmtDate(p.expiry_date) : ''}`;
        } catch (err) {
            hint.innerHTML = `<span class="tpl-warn-text">${esc(err.message)} <span class="tpl-mono">${esc(raw)}</span></span>`;
        }
    }

    // ── Tables on a phone ───────────────────────────────────────────────
    // Below 640px each row is shown as a card (threepl.css); every cell carries
    // its column's name as data-label, so the card can say what each value is.
    // Tables are drawn and redrawn all the time (filters, paging, dialogs), so
    // a watcher labels whatever appears rather than each render remembering to.
    function labelTables() {
        document.querySelectorAll('.tpl-page table').forEach((table) => {
            const head = table.tHead && table.tHead.rows[table.tHead.rows.length - 1];
            if (!head) return;
            const names = [];
            [...head.cells].forEach((th) => {
                for (let i = 0; i < (th.colSpan || 1); i += 1) names.push(th.textContent.replace(/\s+/g, ' ').replace(/\s*\*$/, '').trim());
            });
            [...table.tBodies].forEach((tbody) => [...tbody.rows].forEach((tr) => {
                let col = 0;
                [...tr.cells].forEach((td) => {
                    if ((td.colSpan || 1) === 1 && td.dataset.label === undefined) td.dataset.label = names[col] || '';
                    col += td.colSpan || 1;
                });
            }));
        });
    }
    // A table narrower than it needs shows its rows as cards (.is-stacked), two
    // abreast where there is room (.is-paired) — on a phone, a tablet, or a
    // desktop with the sidebar open alike. What it needs is measured on an
    // unseen copy, so the page never shifts while it is measured.
    const PAIR_FROM = 600;  // px of room before cards go two a row
    function fitTables() {
        document.querySelectorAll('.tpl-page table').forEach((table) => {
            // Hidden, or folded away: fitted once it shows.
            if (!table.getClientRects().length || table.closest('details:not([open])')) return;
            const box = table.parentElement;
            const probe = table.cloneNode(true);
            probe.classList.remove('is-stacked', 'is-paired');
            // The copy must not take part in the page: no ids, no names (a radio group would lose its choice).
            [probe, ...probe.querySelectorAll('[id], [name]')].forEach((el) => { el.removeAttribute('id'); el.removeAttribute('name'); });
            probe.style.cssText = 'position:absolute;visibility:hidden;pointer-events:none;left:0;top:0;width:min-content !important;';
            box.appendChild(probe);
            const needs = probe.offsetWidth;
            probe.remove();
            const pad = getComputedStyle(box);
            const room = box.clientWidth - parseFloat(pad.paddingLeft) - parseFloat(pad.paddingRight);
            const stack = needs > room + 1;
            table.classList.toggle('is-stacked', stack);
            table.classList.toggle('is-paired', stack && room >= PAIR_FROM);
        });
    }

    let tableWork = false;
    function queueTables() {
        if (tableWork) return;
        tableWork = true;
        requestAnimationFrame(() => { tableWork = false; labelTables(); fitTables(); });
    }
    // Rows drawn, a tab or dialog shown — but not this code's own marks on the tables.
    new MutationObserver((records) => {
        if (records.some((r) => r.type === 'childList' ? ![...r.addedNodes, ...r.removedNodes].every((n) => n.nodeName === 'TABLE' && n.style.visibility === 'hidden')
            : r.target.nodeName !== 'TABLE')) queueTables();
    }).observe(document.querySelector('.tpl-page'), { childList: true, subtree: true, attributes: true, attributeFilter: ['hidden', 'class', 'open'] });
    window.addEventListener('resize', queueTables);

    // ── Phone camera (camera.js) ────────────────────────────────────────
    // Each scan box has a Camera button beside it. On the delivery note the
    // camera stays open for item after item; for a use or a return it closes
    // at the first label. Either way a read goes where a gun's scan goes.
    const CAMS = {
        tplMnScan: { mount: 'tplMnCam', hint: 'tplMnScanHint', keepOpen: true, read: (raw) => scanToLine(raw) },
        tplUseScan: { mount: 'tplUseCam', hint: 'tplUseScanHint', keepOpen: false, read: (raw) => applyScan(raw) },
    };

    function setCamButton(btn, on) {
        btn.setAttribute('aria-pressed', String(on));
        btn.classList.toggle('is-on', on);
        btn.querySelector('span').textContent = on ? 'Stop camera' : 'Camera';
    }

    function toggleCamera(btn) {
        if (btn.getAttribute('aria-pressed') === 'true') { window.TplCamera.stop(); return; }
        const c = CAMS[btn.dataset.cam];
        setCamButton(btn, true);
        window.TplCamera.start({ mount: $id(c.mount), keepOpen: c.keepOpen, onRead: c.read, onStop: () => setCamButton(btn, false) })
            .catch((err) => { $id(c.hint).innerHTML = `<span class="tpl-warn-text">${esc(err.message)}</span>`; });
    }

    // Close the camera if it is open in `mountId` (any, when omitted).
    function stopCamera(mountId) {
        const open = window.TplCamera.activeMount();
        if (open && (!mountId || open.id === mountId)) window.TplCamera.stop();
    }

    // A gun types the next code straight after Enter, so the box is emptied now, not when the reply is back.
    function takeScan(input) {
        const raw = input.value;
        input.value = '';
        scanToLine(raw);
    }

    // A gun types wherever the cursor is. A GS1 label that lands in another box
    // (the item code cell, the delivery note…) is taken back out and scanned.
    // In the item code cell a bare (01) GTIN counts too; elsewhere it must carry
    // a second element, so a typed number never gets mistaken for a label.
    function isLabel(text, itemCell) {
        const m = text.replace(/^\][A-Za-z]\d/, '').match(/^(?:\(01\)|01)\d{14}(.*)$/s);
        return Boolean(m && (itemCell || /^(?:\(\d{2,4}\)|\x1d?\d{2}).+/s.test(m[1])));
    }

    function catchStrayScan(input) {
        if (input.id === 'tplMnScan' || !['text', 'email', 'tel'].includes(input.type)) return;
        const before = input.dataset.before || '';
        if (!input.value.startsWith(before)) return;
        const raw = input.value.slice(before.length).trim();
        if (!isLabel(raw, input.dataset.f === 'item_code')) return;
        input.value = before;
        const tr = input.closest('#tplMnLines tr');
        if (tr) syncLine(tr);
        // Scans that follow go where they belong.
        $id('tplMnScan').focus();
        scanToLine(raw);
    }

    // The note's two uploads, each with its own drop: the 3PL's delivery note and the proof of delivery.
    function addFiles(list, kind) {
        const accept = ((state.data && state.data.document_accept) || '').split(',').filter(Boolean);
        const files = manual.docs[kind];
        for (const f of list) {
            const ext = '.' + f.name.split('.').pop().toLowerCase();
            if (accept.length && !accept.includes(ext)) { toast(`${f.name}: attach a PDF or a photo`, 'error'); continue; }
            if (f.size > MAX_FILE_BYTES) { toast(`${f.name} is larger than 10 MB`, 'error'); continue; }
            if (files.length >= MAX_FILES) { toast(`Attach at most ${MAX_FILES} files`, 'warning'); break; }
            files.push(f);
        }
        renderFiles();
    }

    function renderFiles() {
        Object.entries(manual.docs).forEach(([kind, files]) => {
            document.querySelector(`[data-mn-list="${kind}"]`).innerHTML = files.map((f, i) => `
                <li><i class="fas ${fileIcon(f.type || f.name)}"></i><span class="tpl-file-name">${esc(f.name)}</span><small>${fmtSize(f.size)}</small>
                    <button type="button" class="tpl-link tpl-danger-link" data-remove-file="${kind}|${i}" title="Remove" aria-label="Remove ${esc(f.name)}"><i class="fas fa-times"></i></button></li>`).join('');
            document.querySelector(`[data-mn-drop="${kind}"]`).classList.toggle('has-files', files.length > 0);
        });
    }

    // ── Editing a note on file (3PL admins) ─────────────────────────────
    // The note's own form, filled from the copy on file; saving replaces that copy.
    const SAVE_NOTE = '<i class="fas fa-save"></i> Save delivery';
    function editNote() {
        const d = dnOpen;
        closeModals();
        showTab('uploads');
        setMode('manual');
        clearManualExtras();
        const form = $id('tplManualForm');
        const set = (name, value) => { form.querySelector(`[name=${name}]`).value = value || ''; };
        ['delivery_note', 'shipment_id', 'ship_date', 'company', 'ship_to_desc', 'ship_to_code'].forEach((f) => set(f, d[f]));
        ['salesperson_name', 'salesperson_email', 'salesperson_phone'].forEach((f) => set(f, d.salesperson[f]));
        $id('tplMnLines').innerHTML = '';
        d.lines.forEach((l) => addLine(l));
        updateLineCount();
        manual.editing = d.delivery_note;
        $id('tplMnDn').readOnly = true;
        $id('tplMnEditingText').textContent = `Editing delivery note ${d.delivery_note}. Saving replaces the copy on file; its documents stay attached, and the change goes in the audit log.`;
        $id('tplMnEditing').hidden = false;
        $id('tplMnSave').innerHTML = '<i class="fas fa-save"></i> Save changes';
        toShell();
    }

    function stopEditingNote() {
        manual.editing = null;
        $id('tplMnDn').readOnly = false;
        $id('tplMnEditing').hidden = true;
        $id('tplMnSave').innerHTML = SAVE_NOTE;
    }

    function clearManualExtras() {
        stopCamera('tplMnCam');
        stopEditingNote();
        $id('tplMnLines').innerHTML = '';
        addLine();
        showItemsResult('');
        manual.docs = { dn: [], pod: [] };
        renderFiles();
        $id('tplMnReplaceWrap').hidden = true;
        $id('tplMnReplace').checked = false;
        formError('tplMnError', '');
        $id('tplMnScanHint').textContent = 'Fills product, lot, serial and expiry — or type the lines below.';
    }

    async function saveManual(e) {
        e.preventDefault();
        const payload = {
            lines: [...$id('tplMnLines').children].map((tr) => ({ ...lineValues(tr), scanned: Boolean(tr.dataset.scanned) }))
                .filter((v) => !lineIsBlank(v)),
            replace: $id('tplMnReplace').checked || Boolean(manual.editing),
        };
        $id('tplManualForm').querySelectorAll('input[name]').forEach((input) => { payload[input.name] = input.value.trim(); });
        if (!payload.lines.length) { formError('tplMnError', 'Add at least one item.'); return; }
        const fd = new FormData();
        fd.append('payload', JSON.stringify(payload));
        Object.entries(manual.docs).forEach(([kind, files]) => files.forEach((f) => fd.append(`${kind}_files`, f)));
        const button = $id('tplMnSave');
        button.disabled = true;
        formError('tplMnError', '');
        try {
            const resp = await fetch(`${API}/manual/`, {
                method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': CSRF }, body: fd,
            });
            const body = await resp.json().catch(() => ({}));
            if (resp.status === 409 && body.exists) {
                // Saving over a note on file has to be asked for — and only a 3PL admin may.
                $id('tplMnReplaceText').textContent = `Replace delivery note ${payload.delivery_note} on file with this entry`;
                $id('tplMnReplaceWrap').hidden = !body.can_replace;
                formError('tplMnError', body.error);
                return;
            }
            if (!resp.ok) throw new Error(body.error || body.detail || `HTTP ${resp.status}`);
            showManualResult(body, payload.delivery_note);
            toast(`Delivery note ${payload.delivery_note} ${manual.editing ? 'changed' : 'saved'}`, 'success');
            $id('tplManualForm').reset();
            state.upload = '';  // land on the latest data, which now includes this note
            await load();
        } catch (err) {
            formError('tplMnError', err.message);
        } finally {
            button.disabled = false;
        }
    }

    function showManualResult(body, dn) {
        const u = body.upload;
        const box = $id('tplUploadResult');
        box.hidden = false;
        box.className = 'tpl-upload-result is-ok';
        box.innerHTML = `
            <div class="tpl-result-line">
                <i class="fas fa-check-circle"></i>
                <span><strong>Delivery note ${esc(dn)}</strong> — ${plural(u.rows_imported, 'line')} saved${u.delivery_notes_replaced ? ', replacing the copy on file' : ''}${body.documents ? ` · proof of delivery attached` : ' · proof of delivery pending'}.</span>
                <button type="button" class="tpl-btn btn-outline btn-sm" data-dn="${esc(dn)}"><i class="fas fa-file-invoice"></i> Open</button>
                <button type="button" class="tpl-btn btn-primary btn-sm" data-goto="overview">View dashboard <i class="fas fa-arrow-right"></i></button>
            </div>`;
    }

    // ── Audit log (3PL admins) ──────────────────────────────────────────
    const auditLog = { rows: [], more: false, actions: false };
    const AUDIT_FIELDS = {
        consumption_date: 'Surgery date', return_date: 'Return date', quantity: 'Quantity', serial_number: 'Serial',
        patient_reference: 'Patient / case ref', notes: 'Notes', reason: 'Reason', expiry_date: 'Expiry',
        display_name: 'Display name', country: 'Country', shipment_id: 'Shipment ID', ship_date: 'Ship date',
        hospital: 'Hospital', ship_to_code: 'Ship-to code', company: 'Company', lines: 'Lines',
    };

    async function openAudit() {
        openModal('tplAuditModal');
        await loadAudit(false);
    }

    async function loadAudit(older) {
        const params = new URLSearchParams();
        [['q', 'tplAuditQ'], ['action', 'tplAuditAction'], ['from', 'tplAuditFrom'], ['to', 'tplAuditTo']].forEach(([key, id]) => {
            const value = $id(id).value.trim();
            if (value) params.set(key, value);
        });
        if (older && auditLog.rows.length) params.set('before', auditLog.rows[auditLog.rows.length - 1].id);
        else $id('tplAuditRows').innerHTML = '<tr><td colspan="5" class="tpl-muted"><i class="fas fa-spinner fa-spin"></i> Loading…</td></tr>';
        try {
            const resp = await fetch(`${API}/audit/?${params}`, { credentials: 'same-origin' });
            const body = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(body.error || body.detail || `HTTP ${resp.status}`);
            if (!auditLog.actions) {
                $id('tplAuditAction').innerHTML = '<option value="">Every action</option>' +
                    body.actions.map((a) => `<option value="${esc(a.value)}">${esc(a.label)}</option>`).join('');
                auditLog.actions = true;
            }
            auditLog.rows = older ? auditLog.rows.concat(body.entries) : body.entries;
            auditLog.more = body.more;
            renderAudit();
        } catch (err) {
            $id('tplAuditRows').innerHTML = `<tr><td colspan="5" class="tpl-warn-text">${esc(err.message)}</td></tr>`;
        }
    }

    function auditValue(v) {
        if (v === null || v === undefined || v === '') return '<span class="tpl-muted">—</span>';
        return esc(/^\d{4}-\d{2}-\d{2}$/.test(String(v)) ? fmtDate(v) : v);
    }

    function auditBadge(action) {
        if (/voided|deleted|removed/.test(action)) return 'badge-red';
        if (/edited|changed|expiry/.test(action)) return 'badge-orange';
        if (action === 'report_exported') return 'badge-gray';
        return 'badge-blue';
    }

    function renderAudit() {
        $id('tplAuditRows').innerHTML = auditLog.rows.map((e) => {
            const changes = Object.entries(e.changes || {}).map(([field, [before, after]]) =>
                `<li><b>${esc(AUDIT_FIELDS[field] || field)}</b>: ${auditValue(before)} <i class="fas fa-arrow-right"></i> ${auditValue(after)}</li>`).join('');
            return `<tr>
                <td class="tpl-nowrap">${esc(fmtStamp(e.at))}</td>
                <td class="tpl-nowrap">${esc(e.user || '—')}</td>
                <td class="tpl-nowrap"><span class="badge ${auditBadge(e.action)}">${esc(e.action_label)}</span></td>
                <td>${esc(e.target)}</td>
                <td>${esc(e.summary)}${changes ? `<ul class="tpl-audit-changes">${changes}</ul>` : ''}</td>
            </tr>`;
        }).join('') || '<tr><td colspan="5" class="tpl-muted">Nothing in the log matches.</td></tr>';
        $id('tplAuditMore').hidden = !auditLog.more;
    }

    // ── Documents (shared by every dialog) ──────────────────────────────
    // An "attach" button names its target; the one hidden picker carries it.
    // A proof of delivery goes on a delivery note; a usage form / PO or sales
    // invoice on one or more days of use at a hospital.
    let attachTarget = null;

    function attachAttrs(target) {
        return target.dn ? `data-attach-dn="${esc(target.dn)}"`
            : `data-attach-hospital="${esc(target.hospital)}"${target.date ? ` data-attach-date="${target.date}"` : ''}`;
    }

    function pickDocs(target) {
        attachTarget = target;
        const input = $id('tplDocFiles');
        input.value = '';
        input.click();
    }

    async function postForm(url, fd, method) {
        const resp = await fetch(url, { method: method || 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': CSRF }, body: fd });
        const body = await resp.json().catch(() => ({}));
        if (!resp.ok) {
            const err = new Error(body.error || body.detail || `HTTP ${resp.status}`);
            err.status = resp.status;
            err.body = body;
            throw err;
        }
        return body;
    }

    async function uploadDocs(fileList) {
        const files = [...fileList];  // read before the input is cleared
        $id('tplDocFiles').value = '';
        const t = attachTarget;
        if (!files.length || !t) return;
        const fd = new FormData();
        fd.append('kind', t.kind);
        if (t.dn) fd.append('delivery_note', t.dn);
        else {
            fd.append('hospital', t.hospital);
            t.dates.forEach((d) => fd.append('usage_date', d));
        }
        files.forEach((f) => fd.append('files', f));
        try {
            const body = await postForm(`${API}/documents/`, fd);
            const where = t.dn ? `delivery note ${t.dn}` : (t.dates.length > 1 ? plural(t.dates.length, 'day') : fmtDate(t.dates[0]));
            toast(`${DOCS[t.kind].label} attached to ${where}${body.skipped ? ` — ${plural(body.skipped, 'file')} already on file` : ''}`, 'success');
            await refreshAfterDocs();
        } catch (err) {
            toast('Could not attach — ' + err.message, 'error');
        }
    }

    async function deleteDocument(id, filename) {
        if (!window.confirm(`Remove ${filename}? It goes back to pending if it was the only one.`)) return;
        try {
            await postForm(`${API}/documents/${id}/`, null, 'DELETE');
            toast('Document removed', 'success');
            await refreshAfterDocs();
        } catch (err) {
            toast('Could not remove — ' + err.message, 'error');
        }
    }

    // Whatever is open shows the change, and the board recounts.
    async function refreshAfterDocs() {
        await load();
        if (dnOpen && isOpen('tplDnModal')) openDn(dnOpen.delivery_note, true);
        if (dayOpen && isOpen('tplUsageModal')) openUsageDay(dayOpen.hospital, dayOpen.date, true);
    }

    function docList(docs) {
        if (!docs.length) return '<p class="tpl-muted">Nothing on file yet.</p>';
        return `<ul class="tpl-files">${docs.map((c) => `
            <li><i class="fas ${fileIcon(c.content_type)}"></i>
                <a class="tpl-file-name" href="${API}/documents/${c.id}/file/" target="_blank" rel="noopener">${esc(c.filename)}</a>
                <small>${fmtSize(c.size)} · ${esc(fmtStamp(c.uploaded_at))}${c.uploaded_by ? ' · ' + esc(c.uploaded_by) : ''}</small>
                <button type="button" class="tpl-link tpl-danger-link" data-del-doc="${c.id}" data-del-name="${esc(c.filename)}" title="Remove" aria-label="Remove ${esc(c.filename)}"><i class="fas fa-trash-alt"></i></button></li>`).join('')}</ul>`;
    }

    // One stage's document in a dialog: its files, and the button to add one.
    function docSection(kind, docs, target) {
        const d = DOCS[kind];
        return `
            <section class="tpl-dn-sec tpl-doc-sec">
                <h3><span class="tpl-step-no">${d.step}</span> ${d.label}
                    ${docs.length ? '<span class="badge badge-green">On file</span>' : '<span class="badge badge-yellow">Pending</span>'}</h3>
                ${docList(docs)}
                <button type="button" class="tpl-btn btn-outline btn-sm" data-attach="${kind}" ${attachAttrs(target)}><i class="fas fa-upload"></i> Attach ${d.noun}</button>
            </section>`;
    }

    // A table cell for one document: open it when on file, attach it when pending.
    function docCell(kind, n, target) {
        const d = DOCS[kind];
        if (n) {
            const open = target.dn ? `data-dn="${esc(target.dn)}"` : `data-usage-day="${esc(target.hospital)}|${target.date}"`;
            return `<button type="button" class="tpl-doc is-on tpl-doc-btn" ${open} title="${d.label}: ${plural(n, 'file')} on file — open"><i class="fas fa-check"></i> ${d.short}</button>`;
        }
        return `<button type="button" class="tpl-attach" data-attach="${kind}" ${attachAttrs(target)} title="Attach the ${d.noun}"><i class="fas fa-upload"></i> ${d.short}</button>`;
    }

    // ── Delivery note dialog ────────────────────────────────────────────
    let dnOpen = null;  // the note as last fetched

    async function openDn(dn, keep) {
        if (!keep) {
            dnOpen = null;
            $id('tplDnNumber').textContent = dn;
            $id('tplDnBody').innerHTML = '<p class="tpl-muted"><i class="fas fa-spinner fa-spin"></i> Loading…</p>';
            openModal('tplDnModal');
        }
        const params = new URLSearchParams({ dn });
        if (state.upload) params.set('upload', state.upload);
        try {
            const resp = await fetch(`${API}/delivery-note/?${params}`, { credentials: 'same-origin' });
            const body = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(body.error || body.detail || `HTTP ${resp.status}`);
            renderDn(body);
        } catch (err) {
            $id('tplDnBody').innerHTML = `<p class="tpl-warn-text">${esc(err.message)}</p>`;
        }
    }

    function renderDn(d) {
        dnOpen = d;
        const sp = d.salesperson;
        const account = d.account_salesperson || {};
        const source = d.upload
            ? `${d.upload.source === 'manual' ? 'Manual entry' : esc(d.upload.filename)}<span class="tpl-sub">${esc(fmtStamp(d.upload.uploaded_at))}${d.upload.uploaded_by ? ' · ' + esc(d.upload.uploaded_by) : ''}</span>`
            : '—';
        const facts = [
            ['Ship date', fmtDate(d.ship_date)],
            ['Shipment ID', esc(d.shipment_id) + (d.is_return ? ' <span class="badge badge-orange">Return</span>' : '')],
            ['Hospital', `<span class="tpl-hosp">${isoPill(d.iso2, d.country)}<span>${esc(d.hospital)}${d.ship_to_desc !== d.hospital ? `<span class="tpl-sub">${esc(d.ship_to_desc)}</span>` : ''}</span></span>`],
            ['Ship-to code', esc(d.ship_to_code) || '—'],
            ['Company', esc(d.company) || '—'],
            ['Entered by', source],
        ];
        const lines = d.lines.map((l) => `
            <tr><td><div class="tpl-prod">${esc(l.item_description)}</div><div class="tpl-code">${esc(l.item_code)}</div></td>
                <td class="tpl-nowrap">${esc(l.lot) || '—'}</td>
                <td class="tpl-nowrap">${l.serial_number ? `<span class="tpl-code">${esc(l.serial_number)}</span>` : '—'}</td>
                <td class="tpl-nowrap">${fmtDate(l.expiry_date)}</td>
                <td class="tpl-num">${fmt(l.quantity)}</td></tr>`).join('');
        const inherits = !sp.salesperson_name && account.name
            ? `<p class="tpl-muted tpl-inherit"><i class="fas fa-level-up-alt"></i> Names nobody, so it counts in <b>${esc(account.name)}</b>'s bucket — the account's salesperson.</p>` : '';
        $id('tplDnBody').innerHTML = `
            ${d.is_current ? '' : '<div class="tpl-viewing"><i class="fas fa-history"></i><span>The copy in the upload you are viewing — a later upload replaced it.</span></div>'}
            <dl class="tpl-dn-facts">${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join('')}</dl>
            ${state.data && state.data.is_admin && d.is_current && d.upload && d.upload.source === 'manual'
                ? '<p class="tpl-dn-edit"><button type="button" class="tpl-btn btn-outline btn-sm" data-edit-dn><i class="fas fa-pen"></i> Edit this delivery note</button></p>' : ''}
            <div class="tpl-doc-pair-secs">${docSection('dn', d.documents.dn, { dn: d.delivery_note })}${d.is_return ? '' : docSection('pod', d.documents.pod, { dn: d.delivery_note })}</div>
            <section class="tpl-dn-sec">
                <h3><i class="fas fa-user-tie"></i> Salesperson responsible</h3>
                <form id="tplDnSales" class="tpl-grid tpl-dn-sales" novalidate>
                    <div class="form-group"><label for="tplDnSalesName">Name</label><input type="text" id="tplDnSalesName" name="salesperson_name" list="tplSalesList" maxlength="150" value="${esc(sp.salesperson_name)}" placeholder="${esc(account.name || '')}"></div>
                    <div class="form-group"><label for="tplDnSalesEmail">E-mail</label><input type="email" id="tplDnSalesEmail" name="salesperson_email" maxlength="254" value="${esc(sp.salesperson_email)}"></div>
                    <div class="form-group"><label for="tplDnSalesPhone">Phone</label><input type="tel" id="tplDnSalesPhone" name="salesperson_phone" maxlength="50" value="${esc(sp.salesperson_phone)}"></div>
                    <div class="tpl-dn-sales-act"><button type="submit" class="tpl-btn btn-primary btn-sm"><i class="fas fa-check"></i> Save</button></div>
                </form>
                ${inherits}
                <div id="tplDnError" class="tpl-form-error" role="alert" hidden></div>
            </section>
            <section class="tpl-dn-sec">
                <h3><i class="fas fa-boxes"></i> ${plural(d.lines.length, 'line')} · ${plural(d.units, 'unit')}</h3>
                <div class="table-responsive-wrap"><table class="tpl-table tpl-mini">
                    <thead><tr><th>Product</th><th>Lot</th><th>Serial</th><th>Expiry</th><th class="tpl-num">Qty</th></tr></thead>
                    <tbody>${lines}</tbody></table></div>
            </section>`;
        $id('tplDnSales').addEventListener('submit', saveDnSales);
    }

    async function saveDnSales(e) {
        e.preventDefault();
        const payload = { delivery_note: dnOpen.delivery_note };
        e.target.querySelectorAll('input[name]').forEach((input) => { payload[input.name] = input.value.trim(); });
        try {
            renderDn(await postJson(`${API}/delivery-note/`, payload));
            toast('Salesperson saved', 'success');
            load();
        } catch (err) {
            formError('tplDnError', err.message);
        }
    }

    // ── Day-of-use dialog ───────────────────────────────────────────────
    let dayOpen = null;  // {hospital, date} as last fetched

    async function openUsageDay(hospital, date, keep) {
        if (!keep) {
            dayOpen = null;
            $id('tplUsageWhat').textContent = `· ${hospital} · ${fmtDate(date)}`;
            $id('tplUsageBody').innerHTML = '<p class="tpl-muted"><i class="fas fa-spinner fa-spin"></i> Loading…</p>';
            openModal('tplUsageModal');
        }
        try {
            const resp = await fetch(`${API}/usage-day/?${new URLSearchParams({ hospital, date })}`, { credentials: 'same-origin' });
            const body = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(body.error || body.detail || `HTTP ${resp.status}`);
            renderUsageDay(body);
        } catch (err) {
            $id('tplUsageBody').innerHTML = `<p class="tpl-warn-text">${esc(err.message)}</p>`;
        }
    }

    function renderUsageDay(u) {
        dayOpen = { hospital: u.hospital, date: u.date };
        const target = { hospital: u.hospital, date: u.date };
        const rows = u.entries.map((c) => `
            <tr><td><div class="tpl-prod">${esc(c.item_description)}</div><div class="tpl-code">${esc(c.item_code)}</div></td>
                <td class="tpl-nowrap"><b>${esc(c.lot) || '—'}</b>${c.serial_number ? `<span class="tpl-sub tpl-code">${esc(c.serial_number)}</span>` : ''}</td>
                <td class="tpl-num">${fmt(c.quantity)}</td>
                <td>${esc(c.patient_reference) || '<span class="tpl-muted">—</span>'}</td></tr>`).join('');
        $id('tplUsageBody').innerHTML = `
            <section class="tpl-dn-sec">
                <h3><i class="fas fa-procedures"></i> ${plural(u.units, 'unit')} used</h3>
                <div class="table-responsive-wrap"><table class="tpl-table tpl-mini">
                    <thead><tr><th>Product</th><th>Lot / serial</th><th class="tpl-num">Qty</th><th>Patient / case ref</th></tr></thead>
                    <tbody>${rows}</tbody></table></div>
            </section>
            ${docSection('usage', u.documents.usage, target)}
            ${docSection('invoice', u.documents.invoice, target)}`;
    }

    // ── Tracker ─────────────────────────────────────────────────────────
    function renderTracker(d) {
        const t = d.tracker;
        if (!t) {
            $id('tplFlow').innerHTML = '';
            $id('tplBoard').innerHTML = '';
            return;
        }
        renderFlow(t.flow);
        renderBoard(t);
        if (state.account && isOpen('tplAccountModal')) renderAccount();
    }

    // The flow strip: one card per stage. A stage card narrows the board to
    // what is still missing there; "Shipped" leads to the Uploads tab.
    const STAGES = [
        { label: 'Shipped', icon: 'fa-truck', sub: 'with the 3PL delivery note', kind: 'dn', done: 'with_dn', of: 'notes' },
        { label: 'Delivered', icon: DOCS.pod.icon, sub: 'with proof of delivery', kind: 'pod', done: 'delivered', of: 'notes' },
        { label: 'Used', icon: DOCS.usage.icon, sub: 'days with usage form / PO', kind: 'usage', done: 'used', of: 'days' },
        { label: 'Invoiced', icon: DOCS.invoice.icon, sub: 'days with sales invoice', kind: 'invoice', done: 'invoiced', of: 'days' },
    ];
    const percent = (done, total) => (total ? Math.round(done / total * 100) : 100);

    function renderFlow(f) {
        const cards = STAGES.map((s) => {
            if (!s.kind) {
                return `
                <button type="button" class="tpl-flow-step" data-goto="uploads" title="Upload a Shipments Report or enter a delivery">
                    <span class="tpl-flow-icon"><i class="fas ${s.icon}"></i></span>
                    <span class="tpl-flow-body"><span class="tpl-flow-lbl">${s.label}</span>
                        <span class="tpl-flow-val">${fmt(f.notes)}</span><span class="tpl-flow-sub">${s.sub}</span>
                        <span class="tpl-flow-go">Add shipments <i class="fas fa-arrow-right"></i></span></span>
                </button>`;
            }
            const active = state.stage === s.kind;
            const pending = f[s.kind];
            return `
            <button type="button" class="tpl-flow-step is-stage${active ? ' is-active' : ''}" data-stage="${s.kind}" aria-pressed="${active}"
                    title="${active ? 'Show every stage again' : `Show only what is waiting for its ${DOCS[s.kind].noun}`}">
                <span class="tpl-flow-icon"><i class="fas ${s.icon}"></i><span class="tpl-step-no">${DOCS[s.kind].step}</span></span>
                <span class="tpl-flow-body">
                    <span class="tpl-flow-lbl">${s.label}</span>
                    <span class="tpl-flow-val">${fmt(f[s.done])}<small> / ${fmt(f[s.of])}</small></span>
                    <span class="tpl-flow-sub">${s.sub}</span>
                    <span class="tpl-flow-bar"><span style="width:${percent(f[s.done], f[s.of])}%"></span></span>
                    <span class="tpl-flow-pending${pending ? '' : ' is-clear'}">${pending ? fmt(pending) + ' pending' : '<i class="fas fa-check"></i> all on file'}</span>
                </span>
            </button>`;
        });
        cards.push(`
            <div class="tpl-flow-step tpl-flow-stock">
                <span class="tpl-flow-icon"><i class="fas fa-boxes"></i></span>
                <span class="tpl-flow-body"><span class="tpl-flow-lbl">In stock now</span>
                    <span class="tpl-flow-val">${fmt(f.on_hand)}</span><span class="tpl-flow-sub">${plural(f.lots, 'lot')} at the hospitals</span>
                    <button type="button" class="tpl-flow-go" data-goto="ageing">See ageing <i class="fas fa-arrow-right"></i></button></span>
            </div>`);
        $id('tplFlow').innerHTML = cards.join('<i class="fas fa-chevron-right tpl-flow-arrow" aria-hidden="true"></i>');
        const note = $id('tplStageNote');
        note.hidden = !state.stage;
        note.innerHTML = state.stage ? `<i class="fas fa-filter"></i> Waiting for the <b>${DOCS[state.stage].noun}</b>
            <button type="button" class="tpl-link" data-stage="${state.stage}">All stages <i class="fas fa-times"></i></button>` : '';
    }

    // Documents on file out of those the flow asks for, as a ring.
    function ring(c) {
        if (!c.required) return '';
        const p = percent(c.done, c.required);
        return `<span class="tpl-ring${p === 100 ? ' is-done' : ''}" style="--p:${p}" title="${fmt(c.done)} of ${fmt(c.required)} documents on file"><span>${p}<small>%</small></span></span>`;
    }

    function pendChips(c, compact) {
        const kinds = state.stage ? [state.stage] : ['dn', 'pod', 'usage', 'invoice'];
        const chips = kinds.filter((k) => c[k]).map((k) =>
            `<span class="tpl-pend" title="${DOCS[k].label} pending">${DOCS[k].short} <b>${fmt(c[k])}</b></span>`).join('');
        return chips || `<span class="tpl-pend is-clear"><i class="fas fa-check"></i>${compact ? '' : ' Up to date'}</span>`;
    }

    function renderBoard(t) {
        const pendingOnly = state.board === 'pending';
        const keep = (a) => (state.stage ? a[state.stage] > 0 : !pendingOnly || a.pending > 0);
        document.querySelectorAll('[data-board]').forEach((b) => b.classList.toggle('active', b.dataset.board === state.board));
        const html = t.countries.map((c) => {
            const people = c.salespeople.map((p) => {
                const accounts = p.accounts.filter(keep);
                if (!accounts.length) return '';
                const contact = [p.email, p.phone].filter(Boolean).map(esc).join(' · ');
                return `
                <article class="tpl-sp${p.name ? '' : ' is-none'}">
                    <header class="tpl-sp-head">
                        <span class="tpl-avatar">${p.name ? esc(initials(p.name)) : '<i class="fas fa-user-slash"></i>'}</span>
                        <span class="tpl-sp-name"><strong>${esc(salesLabel(p.name))}${p.role === 'head' ? ' <span class="tpl-role">Country head</span>' : ''}</strong>
                            <small>${contact || (p.name ? '' : 'Open an account to give it a salesperson')}</small></span>
                        ${ring(p)}
                        ${p.name && p.pending ? `<button type="button" class="tpl-sp-remind" data-remind="${esc(p.name)}" title="Email ${esc(p.name)} what is pending" aria-label="Email ${esc(p.name)} what is pending"><i class="fas fa-envelope"></i></button>` : ''}
                    </header>
                    <div class="tpl-sp-chips">${pendChips(p)}<span class="tpl-stock-chip" title="Units on hand at these accounts"><i class="fas fa-boxes"></i> ${fmt(p.on_hand)}</span></div>
                    <ul class="tpl-acc-list">${accounts.map((a) => `
                        <li><button type="button" class="tpl-acc" data-account="${esc(a.hospital)}">
                            <span class="tpl-acc-name">${esc(a.hospital)}</span>
                            <span class="tpl-acc-chips">${pendChips(a, true)}</span>
                            <span class="tpl-acc-stock" title="On hand now"><i class="fas fa-boxes"></i> ${fmt(a.on_hand)}</span>
                            <i class="fas fa-chevron-right tpl-acc-go" aria-hidden="true"></i>
                        </button></li>`).join('')}</ul>
                </article>`;
            }).join('');
            if (!people.trim()) return '';
            const named = c.salespeople.filter((p) => p.name).length;
            const heads = (c.heads || []).length
                ? `<span class="tpl-bc-heads" title="Country head"><i class="fas fa-crown"></i> ${c.heads.map(esc).join(', ')}</span>` : '';
            const done = percent(c.done, c.required);
            return `
            <section class="tpl-bc" style="--tpl-c:${colourOf(c.country)}">
                <header class="tpl-bc-head">
                    ${isoPill(c.iso2, c.country)}
                    <h3>${esc(countryLabel(c.country))}</h3>
                    ${heads}
                    <span class="tpl-bc-meta">${fmt(named)} ${named === 1 ? 'salesperson' : 'salespeople'} · ${fmt(c.on_hand)} on hand</span>
                    <span class="tpl-bc-progress" title="${done}% of documents on file"><span style="width:${done}%"></span></span>
                    <span class="tpl-bc-pending${c.pending ? '' : ' is-clear'}">${c.pending ? fmt(c.pending) + ' pending' : '<i class="fas fa-check"></i> Up to date'}</span>
                </header>
                <div class="tpl-sp-grid">${people}</div>
            </section>`;
        }).join('');
        let empty = ['Nothing in this view', 'No accounts match these filters.'];
        if (state.stage) empty = ['Nothing waiting here', `Every item in view has its ${DOCS[state.stage].noun}.`];
        else if (pendingOnly) empty = ['Nothing pending', 'Every delivery has its proof of delivery, and every day of use its usage form / PO and sales invoice.'];
        $id('tplBoard').innerHTML = html || `
            <div class="card empty-state tpl-board-empty"><i class="fas fa-check-circle"></i>
                <p><strong>${empty[0]}</strong></p><p>${empty[1]}</p></div>`;
    }

    // ── Account dialog ──────────────────────────────────────────────────
    // An account may sit in more than one bucket (a note naming someone
    // else); the dialog gathers all of it.
    function accountData(hospital) {
        const out = { hospital, notes: [], usage: [], on_hand: 0, lots: 0, country: '', iso2: '' };
        const t = state.data && state.data.tracker;
        (t ? t.countries : []).forEach((c) => c.salespeople.forEach((p) => p.accounts.forEach((a) => {
            if (a.hospital !== hospital) return;
            out.notes.push(...a.note_rows);
            out.usage.push(...a.day_rows);
            out.on_hand += a.on_hand;
            out.lots += a.lots;
            out.country = c.country;
            out.iso2 = c.iso2;
        })));
        out.notes.sort((x, y) => (y.pending.length - x.pending.length) || y.ship_date.localeCompare(x.ship_date));
        out.usage.sort((x, y) => (y.pending.length - x.pending.length) || y.date.localeCompare(x.date));
        const owner = t && t.accounts[hospital];
        out.salesperson = owner && owner.name ? owner : null;
        out.stock = ((state.data.stock_index || []).find((h) => h.hospital === hospital) || { lots: [] }).lots;
        return out;
    }

    function openAccount(hospital) {
        state.account = hospital;
        state.accountDays = new Set();
        renderAccount();
        openModal('tplAccountModal');
    }

    function renderAccount() {
        const a = accountData(state.account);
        const sp = a.salesperson;
        state.accountDays = new Set([...state.accountDays].filter((d) => a.usage.some((u) => u.date === d)));
        $id('tplAccountName').textContent = a.hospital;
        const notes = a.notes.map((n) => `
            <tr class="${n.pending.length ? 'is-pending' : ''}">
                <td class="tpl-nowrap">${dnLink(n.delivery_note)}<span class="tpl-sub">${esc(n.shipment_id)}</span></td>
                <td class="tpl-nowrap">${fmtDate(n.ship_date)}</td>
                <td class="tpl-num">${fmt(n.units)}</td>
                <td>${esc(n.salesperson) || '<span class="tpl-muted">—</span>'}</td>
                <td class="tpl-nowrap">${docCell('dn', n.dn, { dn: n.delivery_note })}</td>
                <td class="tpl-nowrap">${n.is_return ? '<span class="badge badge-orange">Return</span>' : docCell('pod', n.pod, { dn: n.delivery_note })}</td>
            </tr>`).join('');
        const days = a.usage.map((u) => `
            <tr class="${u.pending.length ? 'is-pending' : ''}">
                <td class="tpl-pick"><input type="checkbox" class="tpl-day-pick" data-day="${u.date}"${state.accountDays.has(u.date) ? ' checked' : ''} aria-label="Select ${fmtDate(u.date)}"></td>
                <td class="tpl-nowrap"><button type="button" class="tpl-link" data-usage-day="${esc(a.hospital)}|${u.date}">${fmtDate(u.date)}</button></td>
                <td>${plural(u.units, 'unit')}<span class="tpl-sub">${esc(u.products.slice(0, 3).join(' · '))}${u.products.length > 3 ? ' …' : ''}</span></td>
                <td class="tpl-nowrap">${docCell('usage', u.usage_docs, { hospital: a.hospital, date: u.date })}</td>
                <td class="tpl-nowrap">${docCell('invoice', u.invoice_docs, { hospital: a.hospital, date: u.date })}</td>
            </tr>`).join('');
        const stock = a.stock.map((l) => `
            <tr><td><div class="tpl-prod">${esc(l.item_description)}</div><div class="tpl-code">${esc(l.item_code)}</div></td>
                <td class="tpl-wrap"><b>${esc(l.lot) || '—'}</b>${l.serials.length ? `<div class="tpl-chips">${l.serials.map((sn) => `<span class="tpl-chip">${esc(sn)}</span>`).join('')}</div>` : ''}</td>
                <td class="tpl-nowrap">${fmtDate(l.expiry_date)}</td>
                <td class="tpl-nowrap">${ageBadge(l.age_days, lotAgeTitle(l))}</td>
                <td class="tpl-num"><b>${fmt(l.on_hand)}</b></td></tr>`).join('');
        const picked = state.accountDays.size;
        $id('tplAccountBody').innerHTML = `
            <div class="tpl-acc-head">
                ${isoPill(a.iso2, a.country)}<span>${esc(countryLabel(a.country))}</span>
                <span class="tpl-acc-sp"><i class="fas fa-user-tie"></i> ${sp ? `<b>${esc(sp.name)}</b>${sp.email ? ' · ' + esc(sp.email) : ''}${sp.phone ? ' · ' + esc(sp.phone) : ''}
                    <span class="badge ${sp.source === 'master' ? 'badge-green' : 'badge-blue'} tpl-src" title="${sp.source === 'master' ? 'Assigned in the salesperson master' : 'Read from the delivery notes — not assigned in the master'}">${sp.source === 'master' ? `Assigned${sp.since ? ' from ' + fmtDate(sp.since) : ''}` : 'From delivery notes'}</span>` : '<span class="tpl-warn-text">No salesperson</span>'}
                    <button type="button" class="tpl-link" data-tpl="account-sales">${sp ? 'Change' : 'Assign'}</button></span>
                <span class="tpl-acc-hold"><i class="fas fa-boxes"></i> <b>${fmt(a.on_hand)}</b> on hand in ${plural(a.lots, 'lot')}</span>
            </div>
            <form id="tplAccSales" class="tpl-acc-sales" novalidate hidden>
                <div class="tpl-grid tpl-dn-sales">
                    <div class="form-group"><label for="tplAccSalesName">Name</label><input type="text" id="tplAccSalesName" name="salesperson_name" list="tplSalesList" maxlength="150" value="${esc(sp ? sp.name : '')}"></div>
                    <div class="form-group"><label for="tplAccSalesEmail">E-mail</label><input type="email" id="tplAccSalesEmail" name="salesperson_email" maxlength="254" value="${esc(sp ? sp.email : '')}"></div>
                    <div class="form-group"><label for="tplAccSalesPhone">Phone</label><input type="tel" id="tplAccSalesPhone" name="salesperson_phone" maxlength="50" value="${esc(sp ? sp.phone : '')}"></div>
                    <div class="tpl-dn-sales-act"><button type="submit" class="tpl-btn btn-primary btn-sm"><i class="fas fa-check"></i> Save</button></div>
                </div>
                <label class="form-check"><input type="checkbox" id="tplAccOverwrite"> Also replace it on delivery notes that name someone else</label>
                <div id="tplAccError" class="tpl-form-error" role="alert" hidden></div>
            </form>

            <section class="tpl-dn-sec">
                <h3><i class="fas fa-truck"></i> Deliveries <span class="tpl-step-hint">① delivery note (3PL) → ② proof of delivery</span></h3>
                ${notes ? `<div class="table-responsive-wrap"><table class="tpl-table tpl-mini tpl-flow-table">
                    <thead><tr><th>Delivery note</th><th>Shipped</th><th class="tpl-num">Units</th><th>Salesperson</th><th>① Delivery note (3PL)</th><th>② Proof of delivery</th></tr></thead>
                    <tbody>${notes}</tbody></table></div>` : '<p class="tpl-muted">No deliveries in this view.</p>'}
            </section>

            <section class="tpl-dn-sec">
                <h3><i class="fas fa-procedures"></i> Days of use <span class="tpl-step-hint">③ usage form / PO → ④ sales invoice</span></h3>
                ${days ? `
                <div class="tpl-pick-bar${picked ? ' is-on' : ''}">
                    <span>${picked ? `${plural(picked, 'day')} selected` : 'Tick days to attach one file to all of them'}</span>
                    <button type="button" class="tpl-btn btn-outline btn-sm" data-attach="usage" data-attach-hospital="${esc(a.hospital)}"${picked ? '' : ' disabled'}><i class="fas ${DOCS.usage.icon}"></i> Usage form / PO</button>
                    <button type="button" class="tpl-btn btn-outline btn-sm" data-attach="invoice" data-attach-hospital="${esc(a.hospital)}"${picked ? '' : ' disabled'}><i class="fas ${DOCS.invoice.icon}"></i> Sales invoice</button>
                </div>
                <div class="table-responsive-wrap"><table class="tpl-table tpl-mini tpl-flow-table">
                    <thead><tr><th class="tpl-pick"><input type="checkbox" id="tplDayAll" aria-label="Select every day"${picked && picked === a.usage.length ? ' checked' : ''}></th>
                        <th>Day</th><th>Used</th><th>③ Usage form / PO</th><th>④ Sales invoice</th></tr></thead>
                    <tbody>${days}</tbody></table></div>` : '<p class="tpl-muted">No surgery use in this view.</p>'}
            </section>

            <section class="tpl-dn-sec">
                <h3><i class="fas fa-boxes"></i> In stock now</h3>
                ${stock ? `<div class="table-responsive-wrap"><table class="tpl-table tpl-mini">
                    <thead><tr><th>Product</th><th>Lot / serials</th><th>Expiry</th><th>Days out</th><th class="tpl-num">On hand</th></tr></thead>
                    <tbody>${stock}</tbody></table></div>` : '<p class="tpl-muted">Nothing on hand.</p>'}
            </section>`;
        $id('tplAccSales').addEventListener('submit', saveAccountSales);
    }

    function pickDays(dates, on) {
        dates.forEach((d) => (on ? state.accountDays.add(d) : state.accountDays.delete(d)));
        renderAccount();
    }

    async function saveAccountSales(e) {
        e.preventDefault();
        const payload = { hospital: state.account, overwrite: $id('tplAccOverwrite').checked };
        e.target.querySelectorAll('input[name]').forEach((input) => { payload[input.name] = input.value.trim(); });
        if (!payload.salesperson_name) { formError('tplAccError', 'Enter the salesperson\'s name.'); return; }
        try {
            const body = await postJson(`${API}/account-salesperson/`, payload);
            toast(`${state.account} now belongs to ${payload.salesperson_name}` +
                  (body.cleared ? ` · ${plural(body.cleared, 'delivery note')} follow the account` : ''), 'success');
            await load();
        } catch (err) {
            formError('tplAccError', err.message);
        }
    }

    // ── Salesperson master ──────────────────────────────────────────────
    // People (who covers which country) and Accounts (who owns which
    // hospital). Optional: the board reads the delivery notes without it.
    let salesMaster = null;

    async function openSalespeople() {
        state.salesWho = null;
        openModal('tplSalesModal');
        showSalesTab('people');
        formError('tplSalesError', '');
        try {
            const resp = await fetch(`${API}/salespeople/`, { credentials: 'same-origin' });
            const body = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(body.error || body.detail || `HTTP ${resp.status}`);
            renderSalesMaster(body);
        } catch (err) {
            formError('tplSalesError', 'Could not load the master — ' + err.message);
        }
    }

    function showSalesTab(tab) {
        document.querySelectorAll('[data-sales-tab]').forEach((b) => {
            if (!b.classList.contains('tpl-mode-btn')) return;
            const on = b.dataset.salesTab === tab;
            b.classList.toggle('is-active', on);
            b.setAttribute('aria-pressed', String(on));
        });
        document.querySelectorAll('[data-sales-pane]').forEach((p) => { p.hidden = p.dataset.salesPane !== tab; });
    }

    function renderSalesMaster(m) {
        salesMaster = m;
        $id('tplSalesCountPeople').textContent = m.salespeople.length || '';
        $id('tplSalesCountAccounts').textContent = m.accounts.length || '';
        $id('tplSalesCountryList').innerHTML = m.countries.map((c) => `<option value="${esc(c)}">`).join('');
        const roles = (value) => `<select class="tpl-in" name="role" aria-label="Role">${m.roles.map((r) =>
            `<option value="${r.value}"${r.value === value ? ' selected' : ''}>${esc(r.label)}</option>`).join('')}</select>`;
        const row = (p) => `
            <tr data-sales-id="${p ? p.id : ''}" class="${p ? (p.is_active ? '' : 'is-inactive') : 'tpl-sales-new'}">
                <td><div class="tpl-sales-who">${p ? `<span class="tpl-avatar tpl-avatar-sm">${esc(initials(p.name))}</span>` : '<span class="tpl-avatar tpl-avatar-sm is-new"><i class="fas fa-plus"></i></span>'}
                    <input type="text" class="tpl-in" name="name" maxlength="150" value="${esc(p ? p.name : '')}" placeholder="${p ? '' : 'Add a salesperson…'}" aria-label="Name"></div></td>
                <td>${roles(p ? p.role : 'rep')}</td>
                <td><input type="text" class="tpl-in" name="country" list="tplSalesCountryList" maxlength="100" value="${esc(p ? p.country : '')}" aria-label="Country"></td>
                <td><input type="email" class="tpl-in" name="email" maxlength="254" value="${esc(p ? p.email : '')}" aria-label="E-mail"></td>
                <td><input type="tel" class="tpl-in tpl-in-sm" name="phone" maxlength="50" value="${esc(p ? p.phone : '')}" aria-label="Phone"></td>
                <td class="tpl-num">${p ? (p.accounts ? `<button type="button" class="tpl-link" data-sales-who="${esc(p.name)}" title="See their accounts">${fmt(p.accounts)}</button>` : '<span class="tpl-muted">0</span>') : ''}</td>
                <td><input type="checkbox" name="is_active"${!p || p.is_active ? ' checked' : ''} aria-label="Active"></td>
                <td><button type="button" class="tpl-btn btn-primary btn-sm" data-sales-save>${p ? '<i class="fas fa-check"></i> Save' : '<i class="fas fa-plus"></i> Add'}</button></td>
            </tr>`;
        $id('tplSalesRows').innerHTML = row(null) + m.salespeople.map(row).join('');

        const choices = (current) => '<option value="">— Not assigned —</option>' + m.salespeople
            .filter((p) => p.is_active || p.name === current)
            .map((p) => `<option value="${p.id}"${p.name === current ? ' selected' : ''}>${esc(p.name)}${p.country ? ' · ' + esc(p.country) : ''}${p.role === 'head' ? ' · head' : ''}</option>`).join('');
        const SOURCE = { master: ['badge-green', 'Assigned'], notes: ['badge-blue', 'From notes'] };
        $id('tplAccountRows').innerHTML = m.accounts.map((a) => {
            const [cls, label] = SOURCE[a.source] || ['badge-gray', 'Nobody'];
            const earlier = a.history.slice(1).map((h) => `${h.salesperson || 'nobody'} from ${fmtDate(h.since)}`).join(' · ');
            const dim = state.salesWho && a.salesperson !== state.salesWho;
            return `
            <tr class="${dim ? 'is-dim' : ''}">
                <td><div class="tpl-hosp">${isoPill(a.iso2, a.country)}<span>${esc(a.hospital)}<span class="tpl-sub">${esc(countryLabel(a.country))}</span></span></div></td>
                <td><div class="tpl-assign"><select class="tpl-in" data-assign="${esc(a.hospital)}" aria-label="Salesperson of ${esc(a.hospital)}">${choices(a.salesperson)}</select>
                    <span class="badge ${cls} tpl-src">${label}</span></div></td>
                <td class="tpl-nowrap">${a.since ? fmtDate(a.since) : '<span class="tpl-muted">—</span>'}</td>
                <td class="tpl-wrap">${earlier ? esc(earlier) : '<span class="tpl-muted">—</span>'}</td>
            </tr>`;
        }).join('') || '<tr><td colspan="4" class="tpl-muted">Upload a Shipments Report first.</td></tr>';
    }

    async function saveSalesperson(tr) {
        const payload = { id: tr.dataset.salesId || null };
        tr.querySelectorAll('[name]').forEach((input) => { payload[input.name] = input.type === 'checkbox' ? input.checked : input.value.trim(); });
        if (!payload.name) { formError('tplSalesError', 'Enter the salesperson\'s name.'); return; }
        try {
            renderSalesMaster(await postJson(`${API}/salespeople/`, payload));
            formError('tplSalesError', '');
            toast(`${payload.name} saved`, 'success');
            load();
        } catch (err) {
            formError('tplSalesError', err.message);
        }
    }

    async function assignAccount(select) {
        try {
            renderSalesMaster(await postJson(`${API}/salespeople/assign/`, { hospital: select.dataset.assign, salesperson_id: select.value || null }));
            formError('tplSalesError', '');
            const who = select.value ? select.options[select.selectedIndex].text.split(' · ')[0] : 'nobody';
            toast(`${select.dataset.assign} → ${who}`, 'success');
            load();
        } catch (err) {
            formError('tplSalesError', err.message);
        }
    }

    // A name picked from the master fills in its e-mail and phone (only into empty fields).
    function fillFromMaster(input) {
        const form = input.closest('form');
        const known = ((state.data && state.data.salespeople) || [])
            .find((p) => p.name.toLowerCase() === input.value.trim().toLowerCase());
        if (!form || !known) return;
        input.value = known.name;
        [['salesperson_email', known.email], ['salesperson_phone', known.phone]].forEach(([field, value]) => {
            const box = form.querySelector(`[name=${field}]`);
            if (box && value && !box.value.trim()) box.value = value;
        });
    }

    // ── Consignee → country mapping ─────────────────────────────────────
    async function openConsignees() {
        $id('tplConsigneeModal').classList.add('active');
        try {
            const resp = await fetch(`${API}/consignees/`, { credentials: 'same-origin' });
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            const body = await resp.json();
            $id('tplCountryList').innerHTML = body.country_options.map(([name]) => `<option value="${esc(name)}">`).join('');
            renderConsigneeRows(body.consignees);
        } catch (err) {
            $id('tplConsigneeRows').innerHTML = `<tr><td colspan="4" class="tpl-warn-text">Could not load consignees — ${esc(err.message)}</td></tr>`;
        }
    }

    function closeConsignees() {
        $id('tplConsigneeModal').classList.remove('active');
    }

    function renderConsigneeRows(rows) {
        $id('tplNameList').innerHTML = [...new Set(rows.map((r) => r.display_name))].map((n) => `<option value="${esc(n)}">`).join('');
        if (!rows.length) {
            $id('tplConsigneeRows').innerHTML = '<tr><td colspan="4" class="tpl-muted">Upload a Shipments Report first.</td></tr>';
            return;
        }
        $id('tplConsigneeRows').innerHTML = rows.map((r) => {
            let tag = '<span class="badge badge-yellow">Auto</span>';
            if (!r.country) tag = '<span class="badge badge-red">Missing</span>';
            else if (r.country_confirmed) tag = '<span class="badge badge-green">Confirmed</span>';
            const similar = r.similar_to ? `
                <div class="tpl-similar"><i class="fas fa-lightbulb"></i> Looks like <strong>${esc(r.similar_to)}</strong>
                <button type="button" class="tpl-link" data-merge="${esc(r.similar_to)}">Merge</button></div>` : '';
            return `
            <tr data-id="${r.id}">
                <td>
                    <div class="tpl-prod">${esc(r.ship_to_desc)}</div>
                    <div class="tpl-sub">${r.ship_to_code ? esc(r.ship_to_code) + ' · ' : ''}${fmt(r.units)} units</div>
                    ${similar}
                </td>
                <td><input type="text" class="tpl-in" name="display_name" list="tplNameList" value="${esc(r.display_name)}" aria-label="Group as"></td>
                <td>
                    <input type="text" class="tpl-in" name="country" list="tplCountryList" value="${esc(r.country)}"
                           placeholder="${esc(r.suggested_country || 'Choose country')}" aria-label="Country">
                    <div class="tpl-tag">${tag}</div>
                </td>
                <td><button type="button" class="tpl-btn btn-primary btn-sm" data-save="${r.id}"><i class="fas fa-check"></i> Save</button></td>
            </tr>`;
        }).join('');
    }

    async function saveConsignee(row) {
        const button = row.querySelector('[data-save]');
        const payload = {
            display_name: row.querySelector('[name=display_name]').value.trim(),
            country: row.querySelector('[name=country]').value.trim(),
        };
        if (!payload.display_name) { toast('Group-as name cannot be empty', 'error'); return; }
        button.disabled = true;
        try {
            const resp = await fetch(`${API}/consignees/${row.dataset.id}/`, {
                method: 'PATCH', credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF },
                body: JSON.stringify(payload),
            });
            const body = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(body.error || body.detail || `HTTP ${resp.status}`);
            renderConsigneeRows(body.consignees);
            toast(`Saved ${payload.display_name}`, 'success');
            load();
        } catch (err) {
            toast('Could not save — ' + err.message, 'error');
            button.disabled = false;
        }
    }

    // ── Events ──────────────────────────────────────────────────────────
    const fileInput = $id('tplFile');
    const drop = $id('tplDrop');
    fileInput.addEventListener('change', () => upload(fileInput.files));
    drop.addEventListener('click', (e) => { if (!e.target.closest('a')) pickFile(); });
    drop.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pickFile(); }
    });
    drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('dragover'); });
    drop.addEventListener('dragleave', () => drop.classList.remove('dragover'));
    drop.addEventListener('drop', (e) => {
        e.preventDefault();
        drop.classList.remove('dragover');
        upload(e.dataTransfer.files);
    });

    const CLICKS = [
        ['[data-tpl]', (el) => {
            const what = el.dataset.tpl;
            if (what === 'upload') { showTab('uploads'); setMode('bulk'); pickFile(); }
            else if (what === 'manual') openManual();
            else if (what === 'add-line') addLine().querySelector('input').focus();
            else if (what === 'import-items') $id('tplMnItemsFile').click();
            else if (what === 'clear-lines') clearLines();
            else if (what === 'account-sales') { $id('tplAccSales').hidden = !$id('tplAccSales').hidden; $id('tplAccSalesName').focus(); }
            else if (what === 'record') openUse(null);
            else if (what === 'mark-return') openUse(null, 'return');
            else if (what === 'open-audit') openAudit();
            else if (what === 'cancel-edit') $id('tplManualForm').reset();
            else if (what === 'open-consignees') openConsignees();
            else if (what === 'open-salespeople') openSalespeople();
            else if (what === 'open-reminders') openReminders(null);
            else if (what === 'close-consignees') closeConsignees();
            else if (what === 'close-modal') el.closest('.modal-overlay').classList.remove('active');
            else if (what === 'latest') viewUpload('');
        }],
        ['.tpl-tabs [data-tab]', (el) => { showTab(el.dataset.tab); toShell(); }],
        ['[data-goto]', (el) => { showTab(el.dataset.goto); toShell(); }],
        ['.tpl-menu-btn', toggleMenu],
        ['#tplFilterToggle', (el) => {
            const open = !$id('tplFilters').classList.contains('is-open');
            $id('tplFilters').classList.toggle('is-open', open);
            el.setAttribute('aria-expanded', String(open));
        }],
        ['[data-mode]', (el) => setMode(el.dataset.mode)],
        ['[data-use-kind]', (el) => setUseKind(el.dataset.useKind)],
        ['[data-cam]', toggleCamera],
        ['[data-ledger]', (el) => setLedger(el.dataset.ledger)],
        ['[data-age-all]', () => { state.ageAll = true; renderAgeTable(state.data.ageing); }],
        ['[data-edit-entry]', (el) => openEdit(el.dataset.editEntry)],
        ['[data-edit-dn]', editNote],
        ['#tplAuditMore', () => loadAudit(true)],
        ['[data-board]', (el) => { state.board = el.dataset.board; renderBoard(state.data.tracker); }],
        ['[data-account]', (el) => openAccount(el.dataset.account)],
        ['[data-stage]', (el) => {
            state.stage = state.stage === el.dataset.stage ? null : el.dataset.stage;  // the active stage again: all stages
            renderTracker(state.data);
        }],
        ['[data-sales-who]', (el) => {
            state.salesWho = el.dataset.salesWho;
            renderSalesMaster(salesMaster);
            showSalesTab('accounts');
        }],
        ['[data-sales-tab]', (el) => {
            state.salesWho = null;
            if (salesMaster) renderSalesMaster(salesMaster);
            showSalesTab(el.dataset.salesTab);
        }],
        ['[data-sales-save]', (el) => saveSalesperson(el.closest('tr'))],
        ['[data-age-sort]', (el) => { state.ageSort = el.dataset.ageSort; renderAgeTable(state.data.ageing); }],
        ['[data-age-bucket]', (el) => {
            const i = Number(el.dataset.ageBucket);
            state.ageBucket = state.ageBucket === i ? null : i;  // the active band again shows every age
            renderAgeing(state.data);
        }],
        ['[data-age-open]', (el) => {
            const code = el.dataset.ageOpen;
            if (state.ageOpen.has(code)) state.ageOpen.delete(code); else state.ageOpen.add(code);
            renderAgeTable(state.data.ageing);
        }],
        ['[data-attach]', (el) => {
            const kind = el.dataset.attach;
            if (el.dataset.attachDn) { pickDocs({ kind, dn: el.dataset.attachDn }); return; }
            const dates = el.dataset.attachDate ? [el.dataset.attachDate] : [...state.accountDays];
            if (!dates.length) { toast('Tick the days this document covers', 'warning'); return; }
            pickDocs({ kind, hospital: el.dataset.attachHospital, dates });
        }],
        ['[data-usage-day]', (el) => {
            const at = el.dataset.usageDay.lastIndexOf('|');
            openUsageDay(el.dataset.usageDay.slice(0, at), el.dataset.usageDay.slice(at + 1));
        }],
        ['[data-del-doc]', (el) => deleteDocument(el.dataset.delDoc, el.dataset.delName)],
        ['[data-dn]', (el) => openDn(el.dataset.dn)],
        ['[data-remove-line]', removeLine],
        ['[data-remove-file]', (el) => {
            const [kind, i] = el.dataset.removeFile.split('|');
            manual.docs[kind].splice(Number(i), 1);
            renderFiles();
        }],
        ['[data-view-upload]', (el) => viewUpload(el.dataset.viewUpload)],
        ['[data-del-upload]', (el) => openDeleteUpload(el.dataset.delUpload)],
        ['[data-remind]', (el) => openReminders(el.dataset.remind)],
        ['.tpl-country[data-country]', (el) => {
            // Clicking the active country again clears the filter.
            state.country = state.country === el.dataset.country ? '' : el.dataset.country;
            state.consignee = '';
            load();
        }],
        ['[data-use-hospital]', (el) => openUse({ hospital: el.dataset.useHospital, item: el.dataset.useItem, lot: el.dataset.useLot })],
        ['[data-void]', (el) => openVoid(el.dataset.void)],
        ['[data-expiry]', openExpiry],
        ['[data-cons]', toggleConsignee],
        ['#tplStatusTabs [data-status]', (el) => {
            state.status = el.dataset.status;
            document.querySelectorAll('#tplStatusTabs .filter-tab').forEach((b) => b.classList.toggle('active', b === el));
            renderLines();
        }],
        ['[data-merge]', (el) => {
            const row = el.closest('tr');
            row.querySelector('[name=display_name]').value = el.dataset.merge;
            saveConsignee(row);
        }],
        ['[data-save]', (el) => saveConsignee(el.closest('tr'))],
    ];
    document.addEventListener('click', (e) => {
        if (!e.target.closest('.tpl-menu, .tpl-menu-btn')) closeMenus();
        else if (e.target.closest('.tpl-menu [role=menuitem]')) closeMenus();
        for (const [selector, handler] of CLICKS) {
            const el = e.target.closest(selector);
            if (el) { handler(el); return; }
        }
    });

    document.querySelectorAll('.modal-overlay').forEach((m) => m.addEventListener('click', (e) => {
        if (e.target === m) m.classList.remove('active');
    }));
    document.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape') return;
        const opener = closeMenus();
        if (opener) { opener.focus(); return; }
        closeTopModal();
    });
    window.addEventListener('resize', closeMenus);
    window.addEventListener('scroll', closeMenus, { passive: true });

    // The toolbar is pinned by CSS (position: sticky); this only tells it when it is,
    // so it can cast its shadow over the page scrolling beneath it.
    const NAVBAR = 70;
    if ('IntersectionObserver' in window) {
        new IntersectionObserver(([entry]) => {
            $id('tplShell').classList.toggle('is-stuck', !entry.isIntersecting && entry.boundingClientRect.top < NAVBAR + 1);
        }, { rootMargin: `-${NAVBAR + 1}px 0px 0px 0px` }).observe($id('tplShellMark'));
    }
    // Days ticked in the account dialog: one usage form / PO or invoice for all of them.
    document.addEventListener('change', (e) => {
        if (e.target.matches('.tpl-day-pick')) pickDays([e.target.dataset.day], e.target.checked);
        else if (e.target.matches('[data-remind-key], [data-remind-all]')) toggleRemind(e.target);
        else if (e.target.matches('select[data-assign]')) assignAccount(e.target);
        else if (e.target.name === 'salesperson_name') fillFromMaster(e.target);
        else if (e.target.id === 'tplDayAll') {
            pickDays([...document.querySelectorAll('.tpl-day-pick')].map((i) => i.dataset.day), e.target.checked);
        }
    });
    $id('tplDocFiles').addEventListener('change', (e) => uploadDocs(e.target.files));

    $id('tplUseForm').addEventListener('submit', saveUse);
    // However the use / return dialog closes — Cancel, the cross, Escape, a save — its camera goes with it.
    new MutationObserver(() => { if (!$id('tplUseModal').classList.contains('active')) stopCamera('tplUseCam'); })
        .observe($id('tplUseModal'), { attributes: true, attributeFilter: ['class'] });
    // The camera needs a secure page and a browser that can open one; the scanner gun works everywhere.
    document.querySelectorAll('[data-cam]').forEach((btn) => { btn.hidden = !window.TplCamera.supported(); });
    $id('tplEditForm').addEventListener('submit', saveEdit);
    $id('tplEditSerial').addEventListener('change', syncEditQty);
    $id('tplAuditFilters').addEventListener('submit', (e) => { e.preventDefault(); loadAudit(false); });
    $id('tplAuditQ').addEventListener('input', debounce(() => loadAudit(false), 300));
    ['tplAuditAction', 'tplAuditFrom', 'tplAuditTo'].forEach((id) => $id(id).addEventListener('change', () => loadAudit(false)));
    $id('tplUseHospital').addEventListener('change', () => fillLots(''));
    $id('tplUseLot').addEventListener('change', () => fillSerials(''));
    $id('tplUseSerial').addEventListener('change', syncQty);
    $id('tplUseQty').addEventListener('input', renderPreview);
    // A barcode scanner types the code and presses Enter. The box empties at once, ready for the
    // next scan; the hint shows what was read, and the entry keeps the label itself.
    const takeUseScan = (input) => { const raw = input.value; input.value = ''; applyScan(raw); };
    $id('tplUseScan').addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); takeUseScan(e.target); }
    });
    $id('tplUseScan').addEventListener('change', (e) => takeUseScan(e.target));
    $id('tplVoidForm').addEventListener('submit', saveVoid);
    $id('tplExpiryForm').addEventListener('submit', (e) => { e.preventDefault(); saveExpiry($id('tplExpiryDate').value); });
    $id('tplExpiryClear').addEventListener('click', () => saveExpiry(''));
    $id('tplMonth').addEventListener('change', (e) => { state.month = e.target.value; load(); });
    $id('tplShowVoided').addEventListener('change', (e) => { state.showVoided = e.target.checked; renderUses(); });

    $id('tplSearch').addEventListener('input', debounce((e) => { state.q = e.target.value.trim(); load(); }, 300));
    $id('tplCountry').addEventListener('change', (e) => { state.country = e.target.value; state.consignee = ''; load(); });
    $id('tplConsignee').addEventListener('change', (e) => { state.consignee = e.target.value; load(); });
    $id('tplSales').addEventListener('change', (e) => { state.salesperson = e.target.value; load(); });
    $id('tplFrom').addEventListener('change', (e) => { state.dateFrom = e.target.value; load(); });
    $id('tplTo').addEventListener('change', (e) => { state.dateTo = e.target.value; load(); });
    $id('tplReset').addEventListener('click', () => {
        Object.assign(state, { country: '', consignee: '', salesperson: '', q: '', dateFrom: '', dateTo: '' });
        $id('tplSearch').value = '';
        $id('tplFrom').value = '';
        $id('tplTo').value = '';
        load();
    });
    $id('tplExport').addEventListener('click', exportCsv);
    $id('tplAgeClear').addEventListener('click', () => { state.ageBucket = null; renderAgeing(state.data); });
    $id('tplDelUploadGo').addEventListener('click', confirmDeleteUpload);
    $id('tplRemindGo').addEventListener('click', sendReminders);

    const manualForm = $id('tplManualForm');
    manualForm.addEventListener('submit', saveManual);
    // Clear resets the inputs itself; the lines and files are ours to reset.
    manualForm.addEventListener('reset', () => setTimeout(clearManualExtras, 0));
    // A barcode scanner ends with Enter — that must not save a half-filled note.
    manualForm.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && e.target.tagName === 'INPUT') { e.preventDefault(); catchStrayScan(e.target); }
    });
    // A gun set to end with Tab, or a label pasted into a box, arrives as a change instead.
    manualForm.addEventListener('change', (e) => { if (e.target.tagName === 'INPUT') catchStrayScan(e.target); });
    manualForm.addEventListener('focusin', (e) => { if (e.target.tagName === 'INPUT') e.target.dataset.before = e.target.value; });
    $id('tplMnLines').addEventListener('input', (e) => {
        const tr = e.target.closest('tr');
        if (!tr) return;
        // An item code typed over a scanned one is no longer the label's.
        if (e.target.dataset.f === 'item_code') delete tr.dataset.scanned;
        syncLine(tr);
    });
    $id('tplMnLines').addEventListener('paste', pasteLines);
    $id('tplMnItemsFile').addEventListener('change', (e) => importItems(e.target.files[0]));
    $id('tplMnDn').addEventListener('input', () => { $id('tplMnReplaceWrap').hidden = true; $id('tplMnReplace').checked = false; });
    $id('tplMnShipTo').addEventListener('change', fillShipToCode);
    $id('tplMnScan').addEventListener('keydown', (e) => { if (e.key === 'Enter') takeScan(e.target); });
    $id('tplMnScan').addEventListener('change', (e) => takeScan(e.target));
    // Two drops share one picker; the drop clicked says which document the files are.
    document.querySelectorAll('[data-mn-drop]').forEach((zone) => {
        const pick = () => { manual.pickKind = zone.dataset.mnDrop; $id('tplMnFiles').click(); };
        zone.addEventListener('click', pick);
        zone.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); }
        });
        zone.addEventListener('dragover', (e) => { e.preventDefault(); zone.classList.add('dragover'); });
        zone.addEventListener('dragleave', () => zone.classList.remove('dragover'));
        zone.addEventListener('drop', (e) => {
            e.preventDefault();
            zone.classList.remove('dragover');
            addFiles(e.dataTransfer.files, zone.dataset.mnDrop);
        });
    });
    $id('tplMnFiles').addEventListener('change', (e) => { addFiles(e.target.files, manual.pickKind || 'pod'); e.target.value = ''; });
    $id('tplUseHospital').addEventListener('change', syncUseDocsHint);
    $id('tplUseDate').addEventListener('change', syncUseDocsHint);

    setMode(state.mode);
    load();
})();
