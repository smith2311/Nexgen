/* ═══════════════════════════════════════════════════════════════════════
   GST Reconciliation — records screen.

   Everything on this page is one of three things: a filter, a row action, or
   the upload. The filters live in one object, and every read of the server
   goes through load() with that object serialised — which is why the grid,
   the export and "Remove filtered" can never end up looking at different
   sets of records.

   The upload is a two-step job with a polled progress bar. The server does
   the work in a worker thread and writes real counts into a job row; this
   file asks for them every 600ms and stops when the job reaches a terminal
   state. No guessing, no animation pretending to be progress.
   ═══════════════════════════════════════════════════════════════════════ */
(function () {
    'use strict';

    var cfg = JSON.parse(document.getElementById('rcConfig').textContent);
    var options = JSON.parse(document.getElementById('rcFilterOptions').textContent);
    var pendingJob = JSON.parse(document.getElementById('rcPendingJobRaw').textContent);

    var POLL_MS = 600;

    // The only import mode there is. Append was retired because re-uploading a
    // month duplicated every document already stored, so the server pins each
    // upload and confirm to upsert regardless of what is posted
    // (ReconImportJob.MODE_UPSERT, see reconciliation/views.py). The screen no
    // longer offers a choice; this constant is what goes on the wire, so the
    // request shape the API expects is unchanged.
    var IMPORT_MODE = 'upsert';
    var money = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2, minimumFractionDigits: 2 });
    var whole = new Intl.NumberFormat('en-IN');

    var state = {
        filters: { q: '', vendor: '', date_from: '', date_to: '',
                   financial_year: '', month: '', upload_year: '', upload_month: '',
                   upload_from: '', upload_to: '',
                   reason: '', presence: '', health: '', section: '', status: '',
                   cancelled: '' },
        sort: 'DocumentNumber',
        dir: 'asc',
        page: 1,
        pageSize: cfg.pageSize,
        pages: 1,
        rows: [],
        job: null,
        jobTimer: null,
        previewPage: 1,
        previewPages: 1,
        drawer: null
    };

    // ── tiny helpers ─────────────────────────────────────────────────────

    function $(id) { return document.getElementById(id); }
    function on(el, ev, fn) { if (el) el.addEventListener(ev, fn); }

    function esc(value) {
        if (value === null || value === undefined) { return ''; }
        return String(value).replace(/[&<>"']/g, function (ch) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
        });
    }

    function csrf() {
        var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return match ? decodeURIComponent(match[1]) : '';
    }

    function api(url, opts) {
        opts = opts || {};
        var init = {
            method: opts.method || 'GET',
            headers: {
                'Accept': 'application/json',
                'X-Requested-With': 'XMLHttpRequest'
            },
            credentials: 'same-origin'
        };
        if (opts.body !== undefined) {
            init.headers['Content-Type'] = 'application/json';
            init.body = JSON.stringify(opts.body);
        }
        if (init.method !== 'GET') { init.headers['X-CSRFToken'] = csrf(); }
        if (opts.form) { init.body = opts.form; init.headers['X-CSRFToken'] = csrf(); }

        return fetch(url, init).then(function (response) {
            return response.json().catch(function () {
                // A 500 renders Django's HTML error page, which is not JSON.
                // Say what actually happened rather than "unexpected token <".
                throw new Error('The server returned an unexpected response (' +
                                response.status + ').');
            }).then(function (data) {
                if (!response.ok || data.ok === false) {
                    throw new Error(data.error || ('Request failed (' + response.status + ').'));
                }
                return data;
            });
        });
    }

    function toast(message, kind) {
        kind = kind || 'ok';
        var icons = { ok: 'fa-circle-check', warn: 'fa-triangle-exclamation',
                      bad: 'fa-circle-exclamation' };
        var el = document.createElement('div');
        el.className = 'rc-toast ' + kind;
        el.innerHTML = '<i class="fas ' + icons[kind] + '"></i><div>' + esc(message) +
                       '</div><button type="button" aria-label="Dismiss">' +
                       '<i class="fas fa-xmark"></i></button>';
        el.querySelector('button').addEventListener('click', function () { el.remove(); });
        $('rcToasts').appendChild(el);
        setTimeout(function () { el.remove(); }, kind === 'bad' ? 12000 : 6000);
    }

    function fmtMoney(value) {
        if (value === null || value === undefined || value === 0) {
            return '<span class="text-slate-400 font-mono">&mdash;</span>';
        }
        var text = money.format(value);
        return value < 0
            ? '<span class="text-rose-600 font-semibold">' + text + '</span>'
            : text;
    }

    function fmtDate(iso) {
        if (!iso) { return '<span class="text-slate-400 font-mono">&mdash;</span>'; }
        var parts = iso.split('-');
        return parts[2] + '-' + parts[1] + '-' + parts[0];
    }

    // G / E / W — which of the three sources carries this document. A letter
    // is coloured when the source has it and ghosted when it does not, so the
    // shape of the cell reads at a glance down a column of 50 rows.
    var SOURCE_ON = { G: 'text-brand-600 font-bold',
                      E: 'text-emerald-600 font-bold',
                      W: 'text-amber-600 font-bold' };

    function glyph(presence) {
        var p = presence || '---';
        var letters = ['G', 'E', 'W'].map(function (letter, index) {
            var on = p.indexOf(letter) >= 0;
            return (index ? '<span class="text-slate-300">|</span>' : '') +
                   '<span class="' + (on ? SOURCE_ON[letter] : 'text-slate-300') +
                   '">' + letter + '</span>';
        }).join('');
        return '<span class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded ' +
               'bg-slate-100 text-xs font-mono border border-slate-200">' +
               letters + '</span>';
    }

    // Tinted ground + a dot, per the design. Health decides the hue; an
    // unrecognised health falls back to slate rather than losing the chip.
    var CHIP_TONE = {
        ok:   'bg-emerald-50 text-emerald-700 border-emerald-200/80',
        warn: 'bg-amber-50 text-amber-700 border-amber-200/80',
        bad:  'bg-rose-50 text-rose-700 border-rose-200/80',
        idle: 'bg-slate-100 text-slate-700 border-slate-200'
    };
    var CHIP_DOT = {
        ok: 'bg-emerald-500', warn: 'bg-amber-500',
        bad: 'bg-rose-500', idle: 'bg-slate-400'
    };

    function chip(text, health) {
        if (!text) { return '<span class="text-slate-400 font-mono">&mdash;</span>'; }
        var key = CHIP_TONE[health] ? health : 'idle';
        return '<span class="inline-flex items-center px-2.5 py-0.5 rounded-md ' +
               'text-xs font-medium border ' + CHIP_TONE[key] + '" title="' +
               esc(text) + '"><span class="w-1.5 h-1.5 rounded-full mr-1.5 ' +
               CHIP_DOT[key] + '"></span>' + esc(text) + '</span>';
    }

    function verifiedEwb(row) {
        if (row.Health !== 'ok' || !row.EwbNumber || !row.EWBDocumentDate ||
                String(row.EWBDocumentStatus || '').toLowerCase() !== 'completed') {
            return '';
        }
        var label = 'Verified EWB — bill ' + row.EwbNumber + '; date ' +
            fmtDate(row.EWBDocumentDate) + '; status Completed';
        return '<span class="mb-1 inline-flex max-w-full items-center gap-1.5 rounded-md ' +
            'border border-emerald-300 bg-emerald-100 px-2.5 py-1 text-xs font-semibold ' +
            'text-emerald-800" title="' + esc(label) + '">' +
            '<span class="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-600"></span>' +
            esc(label) + '</span><br>';
    }

    // ── filter option lists ──────────────────────────────────────────────

    function fillSelect(select, rows, allLabel) {
        if (!select) { return; }
        var keep = select.value;
        select.innerHTML = '';
        select.appendChild(new Option(allLabel, ''));
        rows.forEach(function (row) {
            select.appendChild(new Option(
                (row.label || row.value) + '  (' + whole.format(row.count) + ')', row.value));
        });
        if (keep) { select.value = keep; }
    }

    function applyOptions(data) {
        options = data;
        fillSelect($('rcVendor'), data.vendors, 'All verticals');
        fillSelect($('rcReason'), data.reasons, 'All remarks');
        fillSelect($('rcPresence'), data.presence, 'All');
        fillSelect($('rcSection'), data.sections, 'All sections');
    }

    function refreshOptions() {
        api(cfg.urls.filters).then(function (data) { applyOptions(data.options); })
            .catch(function () { /* the lists are a convenience; stale is fine */ });
    }

    // ── the grid ─────────────────────────────────────────────────────────

    function query() {
        var params = new URLSearchParams();
        Object.keys(state.filters).forEach(function (key) {
            if (state.filters[key]) { params.set(key, state.filters[key]); }
        });
        params.set('sort', state.sort);
        params.set('dir', state.dir);
        params.set('page', state.page);
        params.set('page_size', state.pageSize);
        return params;
    }

    function readFilters() {
        state.filters.q = $('rcSearch').value.trim();
        state.filters.vendor = $('rcVendor').value;
        state.filters.financial_year = $('rcFinancialYear').value;
        state.filters.month = $('rcMonth').value;
        state.filters.upload_year = $('rcUploadYear').value;
        state.filters.upload_month = $('rcUploadMonth').value;
        state.filters.date_from = $('rcFrom').value;
        state.filters.date_to = $('rcTo').value;
        state.filters.upload_from = $('rcUploadFrom').value;
        state.filters.upload_to = $('rcUploadTo').value;
        state.filters.reason = $('rcReason').value;
        state.filters.presence = $('rcPresence').value;
        state.filters.health = $('rcHealth').value;
        state.filters.section = $('rcSection').value;
        state.filters.status = $('rcStatus').value;
    }

    var loadToken = 0;

    function load(resetPage) {
        if (resetPage) { state.page = 1; }
        var token = ++loadToken;
        $('rcBusy').hidden = false;

        api(cfg.urls.records + '?' + query().toString()).then(function (data) {
            // A slow first request must not overwrite a fast second one.
            if (token !== loadToken) { return; }
            state.rows = data.rows;
            state.pages = data.pages;
            state.page = data.page;
            renderRows(data);
            renderCounts(data);
        }).catch(function (err) {
            if (token === loadToken) { toast(err.message, 'bad'); }
        }).finally(function () {
            if (token === loadToken) { $('rcBusy').hidden = true; }
        });
    }

    // Anything the filters could not use. The server decides the wording so
    // the grid, the filing summary and the month-wise page all say the same
    // thing; this only paints it. textContent, never innerHTML, for the text.
    function renderNotices(notices) {
        var host = $('rcFilterNotices');
        if (!host) { return; }
        host.textContent = '';
        (notices || []).forEach(function (notice) {
            var info = notice.tone === 'info';
            var el = document.createElement('div');
            el.className = 'rc-users-banner rc-users-banner-' + (info ? 'info' : 'warn');
            el.setAttribute('role', 'status');
            var icon = document.createElement('i');
            icon.className = 'fas ' + (info ? 'fa-circle-info' : 'fa-triangle-exclamation');
            icon.setAttribute('aria-hidden', 'true');
            var text = document.createElement('span');
            text.textContent = notice.text;
            el.appendChild(icon);
            el.appendChild(text);
            host.appendChild(el);
        });
    }

    function renderCounts(data) {
        renderNotices(data.notices);
        $('rcCount').textContent = data.filtered === data.total
            ? whole.format(data.total) + ' records'
            : whole.format(data.filtered) + ' of ' + whole.format(data.total);

        $('rcFilterSummary').textContent = data.describe.length
            ? data.describe.join(' · ') : 'Active records';

        var from = data.filtered === 0 ? 0 : (data.page - 1) * data.page_size + 1;
        var to = Math.min(data.page * data.page_size, data.filtered);
        $('rcPagerInfo').textContent = data.filtered === 0
            ? 'Nothing to show'
            : 'Showing ' + whole.format(from) + '–' + whole.format(to) +
              ' of ' + whole.format(data.filtered);
        $('rcPage').textContent = data.page + ' / ' + data.pages;

        $('rcFirst').disabled = $('rcPrev').disabled = data.page <= 1;
        $('rcLast').disabled = $('rcNext').disabled = data.page >= data.pages;

        // Export is a plain navigation, so an empty result would show the
        // server's JSON refusal as a bare page. Easier to not offer it.
        $('rcExport').disabled = data.filtered === 0;
        $('rcPreviewExport').disabled = data.filtered === 0;
        if ($('rcRemoveFiltered')) { $('rcRemoveFiltered').disabled = !data.narrowed; }

        document.querySelectorAll('#rcTable thead th.rc-sortable').forEach(function (th) {
            var active = th.dataset.sort === data.sort;
            th.classList.toggle('rc-sorted', active);
            th.querySelector('i').className = active
                ? 'fas fa-sort-' + (data.dir === 'desc' ? 'down' : 'up')
                : 'fas fa-sort';
        });
    }

    function rowHtml(row) {
        var actions = '<div class="flex items-center justify-end gap-1 text-slate-400 ' +
            'group-hover:text-slate-600">' +
            '<button type="button" class="p-1 rounded hover:bg-slate-100 transition hover:text-brand-600" data-open="' +
            row.id + '" title="Edit every field"><svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path d="M15.232 5.232l3.536 3.536m-2.036-5.036a2.5 2.5 0 113.536 3.536L6.5 21.036H3v-3.572L16.732 3.732z" stroke-linecap="round" stroke-linejoin="round" stroke-width="2"></path></svg></button>';
        if (cfg.perms.edit) {
            actions += row.IsDeleted
                ? '<button type="button" class="p-1 rounded hover:bg-slate-100 transition hover:text-emerald-600" data-restore="' +
                  row.id + '" title="Restore"><svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" stroke-linecap="round" stroke-linejoin="round" stroke-width="2"></path></svg></button>'
                : '<button type="button" class="p-1 rounded hover:bg-slate-100 transition hover:text-rose-600" data-remove="' +
                  row.id + '" title="Remove"><svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" stroke-linecap="round" stroke-linejoin="round" stroke-width="2"></path></svg></button>';
        }
        actions += '</div>';

        var remark = verifiedEwb(row) + chip(row.ReasonRemark, row.Health) +
            (row.ManualReason
                ? ' <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs ' +
                  'font-medium border bg-brand-50 text-brand-700 border-brand-200">pinned</span>'
                : '') +
            (row.IsDeleted
                ? ' <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs ' +
                  'font-medium border bg-rose-50 text-rose-700 border-rose-200/80">removed</span>'
                : '');

        var gap = (row.MaxGap && Math.abs(row.MaxGap) > 0.5)
            ? '<span class="font-semibold text-rose-600 tabular-nums">' +
              money.format(row.MaxGap) + '</span>'
            : '<span class="text-slate-400 font-mono">&mdash;</span>';

        // Clicking an amount — or the document number itself — opens the
        // read-only detail modal, not the editor: the question behind "why is
        // this number what it is" is never "let me change it". The number is
        // included because that is the first cell a reader looks at; forcing
        // them to find an amount cell to drill in reads as a hidden affordance.
        function amount(value) {
            return '<button type="button" class="tabular-nums font-medium ' +
                   'text-slate-800 hover:text-brand-600 hover:underline ' +
                   'underline-offset-2 transition" data-doc="' + row.id + '">' +
                   fmtMoney(value) + '</button>';
        }

        return '<tr class="hover:bg-slate-50/80 transition group' +
                (row.IsDeleted ? ' rc-row-removed' : '') + '">' +
            '<td class="py-2.5 pl-4 pr-2 text-center">' + glyph(row.Presence) + '</td>' +
            '<td class="py-2.5 px-3 whitespace-nowrap">' +
                '<button type="button" class="font-semibold text-slate-900 tabular-nums ' +
                'hover:text-brand-600 hover:underline underline-offset-2 transition" ' +
                'data-doc="' + row.id + '">' + esc(row.DocumentNumber) + '</button></td>' +
            '<td class="py-2.5 px-3"><span class="inline-flex items-center px-2 py-0.5 ' +
                'rounded-full text-xs font-medium bg-slate-100 text-slate-700">' +
                esc(row.DocumentType) + '</span></td>' +
            '<td class="py-2.5 px-3 font-medium text-slate-800"><span title="' +
                esc(row.party) + '">' + esc(row.party) + '</span></td>' +
            '<td class="py-2.5 px-3 text-center text-slate-500 font-mono whitespace-nowrap">' +
                fmtDate(row.GstDocumentDate) + '</td>' +
            '<td class="py-2.5 px-3 text-right whitespace-nowrap">' + amount(row.gst) + '</td>' +
            '<td class="py-2.5 px-3 text-right whitespace-nowrap">' + amount(row.einv) + '</td>' +
            '<td class="py-2.5 px-3 text-right whitespace-nowrap">' + amount(row.ewb) + '</td>' +
            '<td class="py-2.5 px-3 text-center whitespace-nowrap">' + gap + '</td>' +
            '<td class="py-2.5 px-3">' + remark + '</td>' +
            '<td class="py-2.5 px-3 text-slate-600 max-w-[180px] truncate" title="' +
                esc(row.UploadedBy || row.CreatedBy || 'Not recorded') + '">' +
                esc(row.UploadedBy || row.CreatedBy || '\u2014') + '</td>' +
            '<td class="py-2.5 pr-4 pl-2 text-right">' + actions + '</td></tr>';
    }

    function renderRows(data) {
        var body = $('rcBody');
        body.innerHTML = data.rows.map(rowHtml).join('');
        var empty = data.rows.length === 0;
        $('rcEmpty').hidden = !empty;
        $('rcTable').hidden = empty;
        $('rcEmptyHint').textContent = data.narrowed
            ? 'No document matches these filters. Try widening them, or click "Show all".'
            : 'Upload a reconciliation export above to begin.';
    }

    // ── row actions ──────────────────────────────────────────────────────

    function recordUrl(id, action) {
        return cfg.urls.recordBase + id + '/' + (action ? action + '/' : '');
    }

    on($('rcBody'), 'click', function (event) {
        var doc = event.target.closest('[data-doc]');
        if (doc) { openDocument(doc.dataset.doc); return; }

        var open = event.target.closest('[data-open]');
        if (open) { openDrawer(open.dataset.open); return; }

        var remove = event.target.closest('[data-remove]');
        if (remove) {
            window.ReconUI.confirm(
                'This is a soft delete. You can restore the document from the Record status filter.',
                { title: 'Remove this document?', confirmLabel: 'Remove document' }
            ).then(function (confirmed) {
                if (!confirmed) { return; }
                api(recordUrl(remove.dataset.remove, 'delete'), { method: 'POST', body: {} })
                    .then(function (data) { toast(data.message); load(); refreshOptions(); })
                    .catch(function (err) { toast(err.message, 'bad'); });
            });
            return;
        }

        var restore = event.target.closest('[data-restore]');
        if (restore) {
            api(recordUrl(restore.dataset.restore, 'restore'), { method: 'POST', body: {} })
                .then(function (data) { toast(data.message); load(); refreshOptions(); })
                .catch(function (err) { toast(err.message, 'bad'); });
        }
    });

    // ── the document detail modal ────────────────────────────────────────
    //
    // Everything shown here comes from one call, and the verdict half of it is
    // generated by the classifier itself — the rule that fired and the sentence
    // behind it. Nothing in this file decides why a row says what it says.

    var docState = { id: null, panels: [] };

    function sourceCard(source) {
        var state, tone;
        if (!source.present) {
            state = 'Not present';
            tone = 'idle';
        } else if (!source.applicable) {
            state = 'Present, not compared';
            tone = 'info';
        } else {
            state = 'Compared';
            tone = 'ok';
        }
        var figure = source.taxable === null || source.taxable === undefined
            ? '<span class="rc-dash">NA</span>'
            : money.format(source.taxable);

        return '<div class="rc-src ' + (source.present ? '' : 'rc-src-absent') + '">' +
            '<div class="rc-src-head">' + esc(source.label) +
            '<span class="rc-chip ' + tone + '">' + state + '</span></div>' +
            '<div class="rc-src-value">' + figure + '</div>' +
            '<div class="rc-src-note">taxable value</div>' +
            '</div>';
    }

    function fieldRow(field) {
        return '<div class="rc-doc-field' + (field.empty ? ' rc-doc-empty' : '') + '">' +
            '<dt>' + esc(field.column) + '</dt>' +
            '<dd>' + esc(field.value) + '</dd></div>';
    }

    function renderPanels() {
        var showEmpty = $('rcDocShowEmpty').checked;
        var shown = 0, total = 0;

        $('rcDocPanels').innerHTML = docState.panels.map(function (panel) {
            var fields = panel.fields.filter(function (f) {
                total += 1;
                return showEmpty || !f.empty;
            });
            shown += fields.length;
            if (!fields.length) { return ''; }
            return '<section class="rc-doc-panel rc-panel-' + esc(panel.key) + '">' +
                '<h3>' + esc(panel.label) +
                '<span class="rc-doc-n">' + fields.length + '</span></h3>' +
                '<dl class="rc-doc-fields">' + fields.map(fieldRow).join('') + '</dl>' +
                '</section>';
        }).join('');

        $('rcDocFieldCount').textContent =
            whole.format(shown) + ' of ' + whole.format(total) + ' source columns shown';
    }

    function openDocument(id) {
        api(recordUrl(id, 'document')).then(function (data) {
            var v = data.verdict;
            docState = { id: id, panels: data.panels };

            $('rcDocNumber').textContent = data.record.DocumentNumber || '(no number)';
            $('rcDocType').textContent = data.record.DocumentType || 'NA';
            $('rcDocParty').textContent =
                [data.record.EntityGstin, data.record.party].filter(Boolean).join('  \u00b7  ');

            var remark = $('rcVerdictRemark');
            remark.className = 'rc-chip ' + (v.health || 'idle');
            remark.textContent = v.remark || 'NA';
            $('rcVerdictMap').innerHTML = glyph(v.presence);

            var tags = [];
            if (v.segment) { tags.push(v.segment); }
            if (v.section) { tags.push(v.section); }
            if (v.billing_code) { tags.push('Billing type ' + v.billing_code); }
            if (v.manual) { tags.push('pinned by hand'); }
            $('rcVerdictTags').innerHTML = tags.map(function (t) {
                return '<span class="rc-chip idle">' + esc(t) + '</span>';
            }).join('');

            $('rcVerdictWhy').textContent = v.why || '';

            $('rcVerdictSources').innerHTML = v.sources.map(sourceCard).join('');

            // The arithmetic, spelled out — this is the line that answers
            // "why is this a mismatch" or "why is this not one".
            var math;
            if (v.compared.length < 2) {
                math = v.compared.length === 1
                    ? 'Only ' + v.compared[0] + ' carries a comparable value, so there is ' +
                      'nothing to disagree with.'
                    : 'No source carries a comparable taxable value.';
            } else {
                math = 'Compared ' + v.compared.join(', ') + ' on taxable value: they differ ' +
                    'by ' + money.format(v.gap || 0) + ', and the tolerance is ' +
                    money.format(v.tolerance) + ' \u2014 ' +
                    (v.matched ? 'a match.' : 'a mismatch.');
            }
            $('rcVerdictMath').textContent = math;

            var bt = v.billing_type;
            $('rcVerdictBilling').textContent = bt
                ? 'Billing type ' + bt.code + ' (' + bt.description + ') expects ' +
                  bt.doc_type + ', and requires ' +
                  [bt.gst ? 'GST' : null, bt.einv ? 'E-Invoice' : null,
                   bt.ewb ? 'E-Way Bill' : null].filter(Boolean).join(' + ') + '.'
                : (v.billing_code
                    ? 'Billing type ' + v.billing_code + ' is not in the master, so the ' +
                      'generic rules applied.'
                    : 'This document carries no billing-type code, so the generic rules applied.');

            $('rcDocAudit').innerHTML =
                '<div><dt>Imported by</dt><dd>' + esc(data.audit.CreatedBy) + '</dd></div>' +
                '<div><dt>Source file</dt><dd>' + esc(data.audit.SourceFile) + '</dd></div>' +
                '<div><dt>Reconciled by upload</dt><dd>' +
                    esc(data.audit.ReconciledByUpload || '—') + '</dd></div>' +
                '<div><dt>Reconciled at</dt><dd>' +
                    esc(data.audit.ReconciledAt || '—') + '</dd></div>' +
                '<div><dt>Rule</dt><dd>' + esc(v.rule_id || 'NA') + '</dd></div>';

            renderPanels();
            $('rcDocBody').scrollTop = 0;
            $('rcDocModal').hidden = false;
            document.body.style.overflow = 'hidden';
        }).catch(function (err) { toast(err.message, 'bad'); });
    }

    function closeDocument() {
        $('rcDocModal').hidden = true;
        document.body.style.overflow = '';
    }

    document.querySelectorAll('[data-doc-close]').forEach(function (el) {
        on(el, 'click', closeDocument);
    });
    on($('rcDocModal'), 'click', function (event) {
        if (event.target === $('rcDocModal')) { closeDocument(); }
    });
    on($('rcDocShowEmpty'), 'change', renderPanels);
    on($('rcDocEdit'), 'click', function () {
        var id = docState.id;
        closeDocument();
        openDrawer(id);
    });

    // ── the edit drawer ──────────────────────────────────────────────────

    function openDrawer(id) {
        api(recordUrl(id)).then(function (data) {
            state.drawer = { id: id, groups: data.groups };
            $('rcDrawerTitle').textContent = data.record.DocumentNumber || '(no number)';
            $('rcDrawerSub').textContent =
                [data.record.DocumentType, data.record.EntityGstin, data.record.party]
                    .filter(Boolean).join(' · ');

            buildTabs(data.groups);
            buildFields(data.groups);

            $('rcManual').checked = data.classification.ManualReason;
            $('rcReasonRemark').value = data.classification.ReasonRemark;
            $('rcSegment').value = data.classification.Segment;
            $('rcGstr1Section').value = data.classification.Gstr1Section;
            $('rcHealthField').value = data.classification.Health || 'ok';
            syncPin();

            $('rcAudit').innerHTML =
                '<div><dt>Imported by</dt><dd>' + esc(data.audit.CreatedBy || '—') + '</dd></div>' +
                '<div><dt>Source file</dt><dd>' + esc(data.audit.SourceFile || '—') + '</dd></div>' +
                '<div><dt>Last updated</dt><dd>' +
                    esc((data.audit.UpdatedAt || '').replace('T', ' ').slice(0, 19) || '—') +
                '</dd></div>' +
                '<div><dt>Reconciled by upload</dt><dd>' +
                    esc(data.audit.ReconciledByUpload || '—') + '</dd></div>';

            $('rcDrawerHint').textContent =
                data.groups.reduce(function (n, g) { return n + g.fields.length; }, 0) +
                ' source columns, exactly as the export spells them.';

            $('rcDrawerHost').hidden = false;
            document.body.style.overflow = 'hidden';
            selectTab(data.groups[0].name);
        }).catch(function (err) { toast(err.message, 'bad'); });
    }

    function buildTabs(groups) {
        var labels = {
            Document: 'Document', GST: 'GSTR-1', EINV: 'E-Invoice',
            EWB: 'E-Way Bill', Comparison: 'Comparison', Other: 'Other'
        };
        var tabs = groups.map(function (group) {
            return '<button type="button" class="rc-tab" role="tab" data-tab="' +
                   esc(group.name) + '" title="' + esc(group.label) +
                   '" aria-selected="false">' + esc(labels[group.name] || group.name) +
                   '<span class="rc-tab-n">' + group.fields.length + '</span></button>';
        });
        tabs.push('<button type="button" class="rc-tab" role="tab" data-tab="__class" ' +
                  'aria-selected="false">Classification</button>');
        $('rcDrawerTabs').innerHTML = tabs.join('');
    }

    function buildFields(groups) {
        $('rcDrawerGroups').innerHTML = groups.map(function (group) {
            var inputs = group.fields.map(function (field) {
                return '<div class="rc-field"><label for="ef_' + esc(field.column) + '">' +
                       esc(field.column) + '</label>' +
                       '<input type="text" class="rc-input" id="ef_' + esc(field.column) +
                       '" data-column="' + esc(field.column) + '" value="' +
                       esc(field.value) + '"></div>';
            }).join('');
            return '<div data-group="' + esc(group.name) + '" hidden>' +
                   '<p class="rc-kpi-hint" style="margin:0 0 12px">' + esc(group.label) + '</p>' +
                   '<div class="rc-field-grid">' + inputs + '</div></div>';
        }).join('');
    }

    function selectTab(name) {
        document.querySelectorAll('#rcDrawerTabs .rc-tab').forEach(function (tab) {
            tab.setAttribute('aria-selected', String(tab.dataset.tab === name));
        });
        document.querySelectorAll('#rcDrawerGroups [data-group]').forEach(function (panel) {
            panel.hidden = panel.dataset.group !== name;
        });
        $('rcDrawerClassification').hidden = name !== '__class';
        $('rcDrawerBody').scrollTop = 0;
    }

    function syncPin() {
        var pinned = $('rcManual').checked;
        ['rcReasonRemark', 'rcSegment', 'rcGstr1Section', 'rcHealthField'].forEach(function (id) {
            $(id).disabled = !pinned;
        });
    }

    on($('rcDrawerTabs'), 'click', function (event) {
        var tab = event.target.closest('[data-tab]');
        if (tab) { selectTab(tab.dataset.tab); }
    });
    on($('rcManual'), 'change', syncPin);

    function closeDrawer() {
        $('rcDrawerHost').hidden = true;
        document.body.style.overflow = '';
        state.drawer = null;
    }

    document.querySelectorAll('[data-rc-close]').forEach(function (el) {
        on(el, 'click', closeDrawer);
    });

    on($('rcDrawerSave'), 'click', function () {
        if (!state.drawer) { return; }
        var fields = {};
        document.querySelectorAll('#rcDrawerGroups [data-column]').forEach(function (input) {
            fields[input.dataset.column] = input.value;
        });
        var payload = {
            fields: fields,
            classification: {
                ManualReason: $('rcManual').checked,
                ReasonRemark: $('rcReasonRemark').value,
                Segment: $('rcSegment').value,
                Gstr1Section: $('rcGstr1Section').value,
                Health: $('rcHealthField').value
            }
        };
        var button = $('rcDrawerSave');
        button.disabled = true;
        api(recordUrl(state.drawer.id, 'save'), { method: 'POST', body: payload })
            .then(function (data) {
                toast(data.message);
                closeDrawer();
                load();
                refreshOptions();
            })
            .catch(function (err) { toast(err.message, 'bad'); })
            .finally(function () { button.disabled = false; });
    });

    // ── add record ───────────────────────────────────────────────────────

    on($('rcAdd'), 'click', function () { $('rcAddModal').hidden = false; });
    document.querySelectorAll('[data-rc-close-add]').forEach(function (el) {
        on(el, 'click', function () { $('rcAddModal').hidden = true; });
    });

    on($('rcSaveNew'), 'click', function () {
        var payload = {
            DocumentNumber: $('nDoc').value.trim(),
            DocumentType: $('nType').value,
            EntityGstin: $('nEntity').value.trim(),
            GSTBillToTradeName: $('nParty').value.trim(),
            GstDocumentDate: $('nGstDate').value,
            GSTDocumentValue: $('nGstVal').value.trim(),
            EINVIrn: $('nIrn').value.trim(),
            EINVDocumentValue: $('nEinvVal').value.trim(),
            EwbNumber: $('nEwbNo').value.trim(),
            EWBDocumentValue: $('nEwbVal').value.trim(),
            GSTHsnOrSacCode: $('nHsn').value.trim(),
            GSTCustom1: $('nBillingType').value.trim()
        };
        api(cfg.urls.recordCreate, { method: 'POST', body: payload })
            .then(function (data) {
                toast(data.message);
                $('rcAddModal').hidden = true;
                ['nDoc', 'nEntity', 'nParty', 'nGstDate', 'nGstVal', 'nIrn',
                 'nEinvVal', 'nEwbNo', 'nEwbVal', 'nHsn', 'nBillingType']
                    .forEach(function (id) { $(id).value = ''; });
                load();
                refreshOptions();
            })
            .catch(function (err) { toast(err.message, 'bad'); });
    });

    // ── upload ───────────────────────────────────────────────────────────

    var chosenFile = null;

    function showStep(step) {
        ['rcUploadStep', 'rcProgressStep', 'rcPreviewStep'].forEach(function (id) {
            var el = $(id);
            if (el) { el.hidden = id !== step; }
        });
    }

    // The lock panel covers the page while a job runs, so it carries the
    // progress itself: phase, bar, "X of Y (n%)", time left, queue place.
    var lockSample = null;
    function setLockProgress(job) {
        if (!$('rcUploadLockBar')) { return; }
        if (!lockSample || lockSample.id !== job.id) { lockSample = { id: job.id, done: null, at: 0 }; }
        if (job.state === 'running' && job.total && lockSample.done === null) {
            lockSample.done = job.done;
            lockSample.at = Date.now();
        }
        var lines = window.ReconJobs
            ? window.ReconJobs.progressLines(job, lockSample.done === null ? null : lockSample)
            : { count: job.total ? whole.format(job.done) + ' of ' + whole.format(job.total) : '',
                eta: '', queue: '' };
        $('rcUploadLockPhase').textContent = job.phase || '';
        $('rcUploadLockBar').style.width = (job.state === 'queued' ? 0 : job.percent) + '%';
        $('rcUploadLockCount').textContent = lines.count;
        $('rcUploadLockEta').textContent = lines.eta;
        $('rcUploadLockQueue').textContent = lines.queue;
        $('rcUploadLockQueue').hidden = !lines.queue;
    }

    function setProgress(job) {
        var bar = $('rcBar');
        bar.style.width = job.percent + '%';
        bar.classList.toggle('rc-bar-error', job.state === 'error');
        $('rcProgressCount').textContent = job.total
            ? whole.format(job.done) + ' of ' + whole.format(job.total)
            : 'Working…';
        $('rcProgressPhase').textContent = job.phase || '';
        setLockProgress(job);
    }

    var uploadLocked = false;
    function setUploadLock(locked, message) {
        uploadLocked = locked;
        var lock = $('rcUploadLock');
        if (!lock) { return; }
        lock.hidden = !locked;
        if (message) { $('rcUploadLockText').textContent = message; }
        if (!locked) {
            lockSample = null;
            if ($('rcUploadLockBar')) {
                $('rcUploadLockBar').style.width = '0%';
                ['rcUploadLockPhase', 'rcUploadLockCount', 'rcUploadLockEta'].forEach(function (id) {
                    $(id).textContent = '';
                });
                $('rcUploadLockQueue').hidden = true;
            }
        }
        document.documentElement.setAttribute('aria-busy', locked ? 'true' : 'false');
    }
    window.addEventListener('beforeunload', function (event) {
        if (!uploadLocked) { return; }
        event.preventDefault();
        event.returnValue = 'The reconciliation file is still being processed.';
    });

    // The progress screen's Cancel button. Offered only for an upload being
    // read or imported — a rule re-run has no safe point to stop at.
    // The same button sits inside the lock panel, which covers the page.
    var cancelRunning = $('rcCancelRunning');
    var cancelButtons = [cancelRunning, $('rcUploadLockCancel')].filter(Boolean);

    function showCancel(job) {
        var running = job && (job.state === 'queued' || job.state === 'running') &&
            (job.kind === 'read' || job.kind === 'import');
        cancelButtons.forEach(function (button) {
            button.hidden = !running;
            if (running) { button.dataset.jobId = job.id; }
        });
    }

    cancelButtons.forEach(function (button) {
        on(button, 'click', function () {
            var id = button.dataset.jobId;
            if (!id || button.disabled) { return; }
            cancelButtons.forEach(function (b) { b.disabled = true; });
            api(cfg.urls.jobBase + id + '/cancel/', { method: 'POST', body: {} })
                .then(function (data) {
                    toast(data.message);
                    if ($('rcUploadLockPhase')) { $('rcUploadLockPhase').textContent = data.message; }
                })
                .catch(function (err) {
                    cancelButtons.forEach(function (b) { b.disabled = false; });
                    toast(err.message, 'bad');
                });
        });
    });

    function pollJob(id, onDone) {
        clearInterval(state.jobTimer);
        cancelButtons.forEach(function (button) { button.disabled = false; });
        state.jobTimer = setInterval(function () {
            api(cfg.urls.jobBase + id + '/').then(function (data) {
                var job = data.job;
                setProgress(job);
                showCancel(job);
                if (job.state === 'done' || job.state === 'error') {
                    clearInterval(state.jobTimer);
                    showCancel(null);
                    if (job.phase === 'Cancelled') {
                        // The job discarded its own stage, so there is no
                        // preview to go back to — start again from the file.
                        toast(job.message);
                        state.job = null;
                        pickFile(null);
                        setUploadLock(false);
                        showStep('rcUploadStep');
                        return;
                    }
                    onDone(job);
                }
            }).catch(function (err) {
                clearInterval(state.jobTimer);
                showCancel(null);
                toast(err.message, 'bad');
                setUploadLock(false);
                showStep('rcUploadStep');
            });
        }, POLL_MS);
    }

    function selectedUploadVerticals() {
        return Array.prototype.slice.call(document.querySelectorAll('.rc-upload-vertical'))
            .filter(function (input) { return input.type === 'hidden' || input.checked; })
            .map(function (input) { return input.value; })
            .filter(Boolean);
    }

    function availableUploadVerticals() {
        return Array.prototype.slice.call(document.querySelectorAll('.rc-upload-vertical'))
            .map(function (input) { return input.value; })
            .filter(Boolean);
    }

    function refreshUploadScope() {
        var selected = selectedUploadVerticals();
        var summary = $('rcUploadVerticalSummary');
        var help = $('rcUploadVerticalHelp');
        if (summary) {
            summary.querySelector('span').textContent = selected.length
                ? selected.length + ' vertical' + (selected.length === 1 ? '' : 's') + ' selected'
                : 'All assigned verticals';
        }
        if (help) {
            help.textContent = selected.length
                ? selected.join(', ') + ' will be imported; all other dump rows will be skipped.'
                : 'No vertical selected — all verticals assigned to your account will be imported.';
        }
        $('rcRead').disabled = !chosenFile || !availableUploadVerticals().length;
    }

    // Who uploaded the data now on screen. Rendered by the server on page
    // load; rewritten here when an import finishes so the person who just
    // confirmed one sees their own name without reloading. The job payload
    // carries the name and role, so this never has to guess at either.
    function showLastUpload(job) {
        var box = $('rcLastUpload');
        if (!box || !job || !job.uploader) { return; }
        $('rcLastUploadName').textContent = job.uploader;
        var role = $('rcLastUploadRole');
        role.textContent = job.uploader_role || '';
        role.hidden = !job.uploader_role;
        var at = $('rcLastUploadAt');
        at.textContent = job.uploaded_at ? '· ' + job.uploaded_at : '';
        at.hidden = !job.uploaded_at;
        box.hidden = false;
    }

    function showUploadSummary(job, announce) {
        var summary = job.summary;
        if (!summary || summary.file_total === undefined) { return; }
        var host = $('rcUploadResultsList');
        var key = String(summary.read_job_id || job.id);
        var card = host.querySelector('[data-upload-id="' + key + '"]');
        if (!card) {
            card = document.createElement('article');
            card.className = 'rc-upload-result';
            card.dataset.uploadId = key;
            host.prepend(card);
        }
        var complete = summary.committed === true;
        var counters = complete ? [
            ['File records', summary.file_total], ['Added', summary.added],
            ['Updated', summary.updated], ['Reclassified', summary.reclassified],
            ['Unchanged', summary.unchanged], ['Skipped', summary.skipped]
        ] : [['File records', summary.file_total], ['Selected', summary.selected],
             ['Outside selected verticals', summary.skipped_vertical]];
        var details = [];
        Object.keys(summary.update_reasons || {}).forEach(function (reason) {
            details.push(reason + ': ' + summary.update_reasons[reason].toLocaleString('en-IN'));
        });
        [['skipped_vertical', 'Outside selected verticals'], ['skipped_duplicates', 'Duplicate rows (last occurrence used)'],
         ['skipped_manual', 'Manually pinned records kept'], ['superseded_existing', 'Older stored duplicates archived'],
         ['skipped_out_of_scope', 'Refused - belongs to another vertical']]
            .forEach(function (pair) {
                if (summary[pair[0]]) { details.push(pair[1] + ': ' + summary[pair[0]].toLocaleString('en-IN')); }
            });
        // Name the refused rows, so the person knows what to fix rather than
        // only that something was left out. The server caps the list.
        (summary.out_of_scope_rows || []).forEach(function (row) {
            details.push((row.document || '(no number)') + ' - ' + row.reason);
        });
        // A file naming a vertical or state with no GSTIN is refused before
        // anything is staged; list each one to add to the Vertical Master.
        var unregistered = summary.unregistered || {};
        (unregistered.verticals || []).forEach(function (entry) {
            details.push('New vertical ' + entry.code + ' - add it with a GSTIN (' +
                         Number(entry.rows).toLocaleString('en-IN') + ' rows)');
        });
        (unregistered.states || []).forEach(function (entry) {
            details.push('New state ' + entry.state + ' in ' + entry.code +
                         ' - add its GSTIN (' + Number(entry.rows).toLocaleString('en-IN') + ' rows)');
        });
        (unregistered.no_state || []).forEach(function (entry) {
            details.push(entry.code + ' rows with no state in the vertical name (' +
                         Number(entry.rows).toLocaleString('en-IN') + ' rows)');
        });
        card.innerHTML = '<header><strong>' + esc(job.filename || 'Uploaded file') + '</strong><span>' +
            esc(complete ? 'Import complete' : job.state === 'error' ? 'Not imported' : 'Preview ready - awaiting confirmation') +
            '</span></header><p>' + esc([job.uploader, job.uploaded_at].filter(Boolean).join(' · ')) + '</p>' +
            '<dl>' + counters.map(function (item) {
                return '<div><dt>' + esc(item[0]) + '</dt><dd>' + Number(item[1] || 0).toLocaleString('en-IN') + '</dd></div>';
            }).join('') + '</dl>' + (details.length ? '<ul>' + details.map(function (detail) {
                return '<li>' + esc(detail) + '</li>';
            }).join('') + '</ul>' : '') + (complete ? '<p>Reclassified is part of Updated. File records = Added + Updated + Unchanged + Skipped.</p>' :
                '<p>' + esc(job.message || 'No records have been saved yet.') + '</p>');
        $('rcUploadResults').hidden = false;
        if (announce && complete) { card.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }
    }
    var savedSummaries = $('rcUploadSummaries');
    if (savedSummaries) {
        JSON.parse(savedSummaries.textContent || '[]').reverse().forEach(function (job) { showUploadSummary(job, false); });
    }

    function pickFile(file) {
        // Picking a file is the user choosing; an older staged one stops being
        // relevant the moment they do.
        if (file && $('rcResume')) { $('rcResume').hidden = true; }
        chosenFile = file;
        $('rcFileName').hidden = !file;
        $('rcFileName').textContent = file ? file.name : '';
        refreshUploadScope();
    }

    if (cfg.perms.import) {
        document.querySelectorAll('.rc-upload-vertical').forEach(function (input) {
            on(input, 'change', refreshUploadScope);
        });
        on($('rcUploadSelectAll'), 'click', function () {
            document.querySelectorAll('.rc-upload-vertical[type="checkbox"]').forEach(function (input) {
                input.checked = true;
            });
            refreshUploadScope();
        });
        on($('rcUploadClearAll'), 'click', function () {
            document.querySelectorAll('.rc-upload-vertical[type="checkbox"]').forEach(function (input) {
                input.checked = false;
            });
            refreshUploadScope();
        });
        refreshUploadScope();
        on($('rcPick'), 'click', function () { $('rcFile').click(); });
        on($('rcFile'), 'change', function (e) { pickFile(e.target.files[0] || null); });

        var drop = $('rcDrop');
        ['dragenter', 'dragover'].forEach(function (ev) {
            on(drop, ev, function (e) { e.preventDefault(); drop.classList.add('rc-drag'); });
        });
        ['dragleave', 'drop'].forEach(function (ev) {
            on(drop, ev, function (e) { e.preventDefault(); drop.classList.remove('rc-drag'); });
        });
        on(drop, 'drop', function (e) {
            if (e.dataTransfer.files.length) { pickFile(e.dataTransfer.files[0]); }
        });

        on($('rcRead'), 'click', function () {
            if (!chosenFile) { return; }
            var selectedVerticals = selectedUploadVerticals();
            var form = new FormData();
            form.append('mode', IMPORT_MODE);
            selectedVerticals.forEach(function (vertical) {
                form.append('verticals', vertical);
            });

            showStep('rcProgressStep');
            setUploadLock(true, 'Uploading and reading the file. Do not reload or leave this page.');
            setProgress({ id: 'upload', percent: 0, done: 0, total: 0, phase: 'Uploading…', state: 'running' });

            // The file goes up in 25 MB pieces with a byte-level bar; the
            // upload call then names the assembled file by its id. Pages
            // without the helper fall back to sending the file whole.
            var sending = window.ChunkedUpload && cfg.urls.uploadChunk
                ? window.ChunkedUpload.send(chosenFile, {
                    url: cfg.urls.uploadChunk,
                    onProgress: function (sent, total) {
                        var fmt = window.ChunkedUpload.formatBytes;
                        var percent = total ? Math.floor(sent / total * 100) : 100;
                        setProgress({ id: 'upload', percent: percent, done: 0, total: 0, state: 'running',
                                      phase: 'Uploading ' + fmt(sent) + ' of ' + fmt(total) +
                                             ' (' + percent + '%)' });
                    }
                }).then(function (uploadId) { form.append('upload_id', uploadId); })
                : Promise.resolve(form.append('file', chosenFile));

            sending.then(function () {
                setProgress({ id: 'upload', percent: 100, done: 0, total: 0, state: 'running',
                              phase: 'Upload complete — reading the file…' });
                return api(cfg.urls.upload, { method: 'POST', form: form });
            }).then(function (data) {
                state.job = data.job;
                pollJob(data.job.id, function (job) {
                    showUploadSummary(job, true);
                    if (job.state === 'error') {
                        toast(job.message, 'bad');
                        setUploadLock(false);
                        showStep('rcUploadStep');
                        return;
                    }
                    state.job = job;
                    state.previewPage = 1;
                    loadPreview();
                });
            }).catch(function (err) {
                toast(err.message, 'bad');
                setUploadLock(false);
                showStep('rcUploadStep');
            });
        });

        on($('rcConfirm'), 'click', function () {
            // One import per click. A double-click used to send two confirms;
            // the server now refuses the second, but it should never be sent.
            var confirmButton = $('rcConfirm');
            if (!state.job || confirmButton.disabled) { return; }
            confirmButton.disabled = true;
            showStep('rcProgressStep');
            setUploadLock(true, 'Importing and matching documents. Do not reload or leave this page.');
            setProgress({ percent: 2, done: 0, total: state.job.row_count,
                          phase: 'Starting…', state: 'running' });

            api(cfg.urls.jobBase + state.job.id + '/confirm/',
                { method: 'POST', body: { mode: IMPORT_MODE } }).then(function (data) {
                pollJob(data.job.id, function (job) {
                    confirmButton.disabled = false;
                    showUploadSummary(job, true);
                    if (job.state === 'error') {
                        toast(job.message, 'bad');
                        setUploadLock(false);
                        // The stage survives a failed import on purpose — the
                        // whole batch is one transaction, so nothing was
                        // written and Confirm can simply be pressed again.
                        state.job = job;
                        showStep('rcPreviewStep');
                        return;
                    }
                    toast(job.message);
                    state.job = null;
                    chosenFile = null;
                    pickFile(null);
                    showStep('rcUploadStep');
                    showLastUpload(job);
                    load(true);
                    refreshOptions();
                    setUploadLock(false);
                });
            }).catch(function (err) {
                confirmButton.disabled = false;
                toast(err.message, 'bad');
                setUploadLock(false);
                showStep('rcPreviewStep');
            });
        });

        on($('rcDiscard'), 'click', function () {
            if (!state.job) { showStep('rcUploadStep'); return; }
            api(cfg.urls.jobBase + state.job.id + '/cancel/', { method: 'POST', body: {} })
                .then(function (data) {
                    toast(data.message);
                    state.job = null;
                    pickFile(null);
                    showStep('rcUploadStep');
                    setUploadLock(false);
                })
                .catch(function (err) { toast(err.message, 'bad'); });
        });

        on($('rcResumeOpen'), 'click', function () {
            if (!state.job) { return; }
            $('rcResume').hidden = true;
            state.previewPage = 1;
            loadPreview();
        });

        on($('rcResumeDiscard'), 'click', function () {
            if (!state.job) { $('rcResume').hidden = true; return; }
            api(cfg.urls.jobBase + state.job.id + '/cancel/', { method: 'POST', body: {} })
                .then(function (data) {
                    toast(data.message);
                    state.job = null;
                    $('rcResume').hidden = true;
                })
                .catch(function (err) { toast(err.message, 'bad'); });
        });

        on($('rcPreviewFull'), 'click', function () {
            if (!state.job) { return; }
            window.ReconPreview.open({
                url: cfg.urls.jobBase + state.job.id + '/preview/full/',
                title: 'Staged file — every column'
                // No download: nothing has been written yet, and the file the
                // user already has on disk is the one they uploaded.
            });
        });

        on($('rcPrevPreview'), 'click', function () {
            if (state.previewPage > 1) { state.previewPage -= 1; loadPreview(); }
        });
        on($('rcNextPreview'), 'click', function () {
            if (state.previewPage < state.previewPages) { state.previewPage += 1; loadPreview(); }
        });

        on($('rcRerun'), 'click', function (event) {
            // This control starts an in-page background job. Never allow a
            // surrounding form or a stale browser default to navigate to the
            // JSON endpoint and strand the user on its raw response.
            event.preventDefault();
            event.stopPropagation();
            window.ReconUI.confirm(
                'Records pinned by hand keep their remark. Every other record in your vertical scope will be re-classified.',
                { title: 'Re-run reason rules?', confirmLabel: 'Re-run rules' }
            ).then(function (confirmed) {
                if (!confirmed) { return; }
                var rerunButton = $('rcRerun');
                rerunButton.disabled = true;
                rerunButton.setAttribute('aria-busy', 'true');
                showStep('rcProgressStep');
                setUploadLock(true, 'Re-running reconciliation rules. Do not reload or leave this page.');
                setProgress({ percent: 2, done: 0, total: 0, phase: 'Starting…', state: 'running' });
                api(cfg.urls.rerun, { method: 'POST', body: {} }).then(function (data) {
                    pollJob(data.job.id, function (job) {
                        toast(job.message, job.state === 'error' ? 'bad' : 'ok');
                        showStep('rcUploadStep');
                        load();
                        refreshOptions();
                        setUploadLock(false);
                        rerunButton.disabled = false;
                        rerunButton.removeAttribute('aria-busy');
                    });
                }).catch(function (err) {
                    toast(err.message, 'bad');
                    setUploadLock(false);
                    showStep('rcUploadStep');
                    rerunButton.disabled = false;
                    rerunButton.removeAttribute('aria-busy');
                });
            });
        });

        on($('rcRemoveFiltered'), 'click', function () {
            readFilters();
            var described = $('rcFilterSummary').textContent;
            window.ReconUI.confirm(
                'Soft-delete every record matching ' + described +
                '. This affects only the current filtered vertical scope and can be undone.',
                { title: 'Remove filtered records?', confirmLabel: 'Remove records' }
            ).then(function (confirmed) {
                if (!confirmed) { return; }
                api(cfg.urls.removeFiltered, { method: 'POST', body: state.filters })
                    .then(function (data) { toast(data.message); load(); refreshOptions(); })
                    .catch(function (err) { toast(err.message, 'bad'); });
            });
        });
    }

    function loadPreview() {
        api(cfg.urls.jobBase + state.job.id + '/preview/?page=' + state.previewPage)
            .then(function (data) {
                state.previewPages = data.pages;
                var job = data.job;
                $('rcPreviewTitle').textContent =
                    whole.format(job.row_count) + ' rows read from ' + job.filename;
                $('rcPreviewSub').textContent =
                    job.matched_headers + ' of ' + job.known_columns +
                    ' known columns matched. ' + job.message;
                $('rcPreviewBody').innerHTML = data.rows.map(function (row) {
                    return '<tr>' +
                        '<td class="py-2.5 pl-4 pr-2 text-center">' +
                            glyph(row.Presence) + '</td>' +
                        '<td class="py-2.5 px-3 font-semibold text-slate-900 tabular-nums">' +
                            esc(row.DocumentNumber) + '</td>' +
                        '<td class="py-2.5 px-3"><span class="inline-flex items-center ' +
                            'px-2 py-0.5 rounded-full text-xs font-medium bg-slate-100 ' +
                            'text-slate-700">' + esc(row.DocumentType) + '</span></td>' +
                        '<td class="py-2.5 px-3 font-medium text-slate-800">' +
                            esc(row.party) + '</td>' +
                        '<td class="py-2.5 px-3 text-right tabular-nums">' +
                            fmtMoney(row.gst) + '</td>' +
                        '<td class="py-2.5 px-3 text-right tabular-nums">' +
                            fmtMoney(row.einv) + '</td>' +
                        '<td class="py-2.5 px-3 text-right tabular-nums">' +
                            fmtMoney(row.ewb) + '</td>' +
                        '<td class="py-2.5 pr-4 pl-3">' +
                            chip(row.ReasonRemark, row.Health) + '</td></tr>';
                }).join('');
                $('rcPreviewPage').textContent = data.page + ' / ' + data.pages;
                $('rcPrevPreview').disabled = data.page <= 1;
                $('rcNextPreview').disabled = data.page >= data.pages;
                showStep('rcPreviewStep');
                setUploadLock(false);
            })
            .catch(function (err) {
                toast(err.message, 'bad');
                setUploadLock(false);
                showStep('rcUploadStep');
            });
    }

    // ── filter wiring ────────────────────────────────────────────────────

    var searchTimer = null;
    on($('rcSearch'), 'input', function () {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(function () { readFilters(); load(true); }, 300);
    });

    ['rcVendor', 'rcFinancialYear', 'rcMonth', 'rcUploadYear', 'rcUploadMonth',
     'rcFrom', 'rcTo', 'rcUploadFrom', 'rcUploadTo', 'rcReason',
     'rcPresence', 'rcHealth', 'rcSection', 'rcStatus'].forEach(function (id) {
        on($(id), 'change', function () { readFilters(); load(true); });
    });

    on($('rcReset'), 'click', function () {
        ['rcSearch', 'rcFrom', 'rcTo', 'rcUploadFrom', 'rcUploadTo', 'rcUploadYear']
            .forEach(function (id) { $(id).value = ''; });
        ['rcVendor', 'rcFinancialYear', 'rcMonth', 'rcUploadMonth',
         'rcReason', 'rcPresence', 'rcHealth', 'rcSection', 'rcStatus']
            .forEach(function (id) { $(id).value = ''; });
        state.filters.cancelled = '';
        readFilters();
        load(true);
    });

    document.querySelectorAll('#rcTable thead th.rc-sortable').forEach(function (th) {
        on(th, 'click', function () {
            var column = th.dataset.sort;
            if (state.sort === column) {
                state.dir = state.dir === 'asc' ? 'desc' : 'asc';
            } else {
                state.sort = column;
                state.dir = 'asc';
            }
            load(true);
        });
    });

    on($('rcPageSize'), 'change', function () {
        state.pageSize = parseInt($('rcPageSize').value, 10);
        load(true);
    });
    on($('rcFirst'), 'click', function () { state.page = 1; load(); });
    on($('rcPrev'), 'click', function () { state.page = Math.max(1, state.page - 1); load(); });
    on($('rcNext'), 'click', function () {
        state.page = Math.min(state.pages, state.page + 1); load();
    });
    on($('rcLast'), 'click', function () { state.page = state.pages; load(); });

    on($('rcExport'), 'click', function () {
        readFilters();
        window.ReconExportChoice.open(cfg.urls.exportRecords + '?' + query().toString());
    });

    on($('rcPreviewExport'), 'click', function () {
        readFilters();
        var params = query().toString();
        window.ReconPreview.open({
            url: cfg.urls.exportPreview + '?' + params,
            downloadUrl: cfg.urls.exportRecords + '?' + params,
            title: 'Records export'
        });
    });

    document.addEventListener('keydown', function (event) {
        if (event.key !== 'Escape') { return; }
        // Topmost first: the drawer can be opened from the detail modal.
        if (!$('rcDrawerHost').hidden) { closeDrawer(); }
        else if (!$('rcDocModal').hidden) { closeDocument(); }
        else if (!$('rcAddModal').hidden) { $('rcAddModal').hidden = true; }
    });

    // ── go ───────────────────────────────────────────────────────────────

    if (cfg.perms.view) { applyOptions(options); }
    var initial = new URLSearchParams(window.location.search);
    var inputMap = { q: 'rcSearch', vendor: 'rcVendor', date_from: 'rcFrom',
        date_to: 'rcTo', financial_year: 'rcFinancialYear', month: 'rcMonth',
        upload_year: 'rcUploadYear', upload_month: 'rcUploadMonth',
        upload_from: 'rcUploadFrom', upload_to: 'rcUploadTo', reason: 'rcReason',
        presence: 'rcPresence', health: 'rcHealth', section: 'rcSection',
        status: 'rcStatus' };
    Object.keys(inputMap).forEach(function (key) {
        if (initial.has(key) && $(inputMap[key])) { $(inputMap[key]).value = initial.get(key); }
    });
    if (cfg.perms.view) {
        readFilters();
        load();
    }

    // A staged file from an earlier visit is OFFERED, never opened. Opening it
    // put a workbook the user had not chosen this session in front of them,
    // which is indistinguishable from the module importing something by itself.
    if (pendingJob && pendingJob.has_stage && $('rcResume')) {
        state.job = pendingJob;
        $('rcResumeName').textContent =
            pendingJob.filename + ' · ' + whole.format(pendingJob.row_count) + ' rows';
        $('rcResume').hidden = false;
    }
}());
