/* Pivot cell drill-down — "how is this total made up?"
 *
 * Clicking a GST / EINV / EWB figure asks the server for the documents behind
 * it and lists them: invoice number, counterparty, amount, and the total. The
 * coordinates come off the row (data-level says how many of the five grouping
 * levels pin it), so a detail cell, a section band and the grand total all use
 * the same path with progressively fewer filters.
 */
(function () {
    'use strict';

    var LEVELS = ['entity', 'segment', 'gstr1', 'reason', 'doctype'];
    var PARAMS = ['EntityGstin', 'Segment', 'Gstr1Section', 'ReasonRemark', 'DocumentType'];

    var table = document.getElementById('rcPivot');
    var overlay = document.getElementById('rcCellOverlay');
    if (!table || !overlay) { return; }

    var body = document.getElementById('rcCellBody');
    var crumbs = document.getElementById('rcCellCrumbs');
    var foot = document.getElementById('rcCellFoot');
    var countEl = document.getElementById('rcCellCount');
    var totalGstEl = document.getElementById('rcCellTotalGst');
    var totalEinvEl = document.getElementById('rcCellTotalEinv');
    var totalEwbEl = document.getElementById('rcCellTotalEwb');
    var unverifiedEwbWrap = document.getElementById('rcCellUnverifiedEwbWrap');
    var unverifiedEwbEl = document.getElementById('rcCellUnverifiedEwb');
    var exportEl = document.getElementById('rcCellExport');
    var titleEl = document.getElementById('rcCellTitle');
    var request = 0;
    var exportUrl = '';

    var EM_DASH = '—';

    // Is there an unverified EWB amount worth warning about? The server says
    // so outright with ``has_unverified_ewb``; the string beside it is a
    // formatted figure ("12,34,567", or an em dash for zero) and must never
    // be used to answer this -- testing it against '0' is what made the
    // banner appear on every cell, since zero formats as "—", not "0".
    function hasUnverifiedEwb(data) {
        if (typeof data.has_unverified_ewb === 'boolean') {
            return data.has_unverified_ewb;
        }
        var total = data.unverified_ewb_total;
        return !!total && total !== '0' && total !== EM_DASH;
    }

    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function close() {
        overlay.hidden = true;
        document.body.style.overflow = '';
    }

    function open() {
        overlay.hidden = false;
        document.body.style.overflow = 'hidden';
    }

    function buildUrl(row, column) {
        var query = new URLSearchParams(table.dataset.query || '');
        query.set('column', column);
        var level = parseInt(row.dataset.level || '0', 10);
        for (var i = 0; i < level && i < LEVELS.length; i++) {
            // Set even when empty: an empty value means "match the blank
            // group", while omitting the key means "do not filter on it".
            query.set(PARAMS[i], row.dataset[LEVELS[i]] || '');
        }
        return table.dataset.cellUrl + '?' + query.toString();
    }

    function render(data) {
        if (!data.rows.length) {
            body.innerHTML = '<p class="rc-cell-msg">No documents behind this figure.</p>';
            foot.hidden = true;
            return;
        }
        var html = '';
        // Ask the server's flag, not the formatted figure: zero comes back
        // from ``rupees`` as an em dash, so a string test showed this on
        // every cell. Fall back to the old test only for a cached response
        // served before the flag existed.
        if (hasUnverifiedEwb(data)) {
            html += '<div class="rc-cell-warning"><strong>' + esc(data.unverified_ewb_total) +
                ' of this EWB total has no live e-way bill.</strong> ' +
                'Those rows carry an amount but their bill was cancelled on the portal, is not ' +
                'generated yet, or is missing its number or date. The filed report counts them, ' +
                'so they are included above — check the EWB evidence column before filing.</div>';
        }
        html += '<table class="rc-cell-table"><thead><tr>' +
            '<th>GST invoice / document no.</th><th>Party</th>' +
            '<th class="rc-num">GST</th><th class="rc-num">E-Invoice</th>' +
            '<th class="rc-num">EWB amount in file</th><th>EWB evidence</th></tr></thead><tbody>';
        data.rows.forEach(function (row) {
            html += '<tr><td class="rc-cell-no">' + esc(row.number) + '</td>' +
                '<td>' + esc(row.party) + '</td>' +
                '<td class="rc-num">' + esc(row.GST) + '</td>' +
                '<td class="rc-num">' + esc(row.EINV) + '</td>' +
                '<td class="rc-num">' + esc(row.EWB) + '</td>' +
                '<td class="rc-cell-evidence">' + esc(row.ewb_evidence || 'No EWB evidence details') + '</td></tr>';
        });
        html += '</tbody></table>';
        if (data.truncated) {
            html += '<p class="rc-cell-msg">Showing the largest ' + data.shown +
                ' of ' + data.documents + ' documents. The total below is for all of them.</p>';
        }
        body.innerHTML = html;
        countEl.textContent = data.documents + (data.documents === 1 ? ' document' : ' documents');
        var totals = data.source_totals || {};
        totalGstEl.textContent = totals.GST || '0';
        totalEinvEl.textContent = totals.EINV || '0';
        totalEwbEl.textContent = totals.EWB || '0';
        if (unverifiedEwbWrap && unverifiedEwbEl) {
            unverifiedEwbEl.textContent = data.unverified_ewb_total || EM_DASH;
            unverifiedEwbWrap.hidden = !hasUnverifiedEwb(data);
        }
        foot.hidden = false;
    }

    table.addEventListener('click', function (event) {
        var cell = event.target.closest('td.rc-drill');
        if (!cell) { return; }
        var row = cell.closest('tr');
        if (!row || row.dataset.level === undefined) { return; }

        var column = cell.dataset.col;
        exportUrl = buildUrl(row, column).replace(
            table.dataset.cellUrl, table.dataset.cellExportUrl);
        titleEl.textContent = column.toUpperCase() + ' — document breakdown';
        crumbs.textContent = '';
        body.innerHTML = '<p class="rc-cell-msg">Loading…</p>';
        foot.hidden = true;
        open();

        var ticket = ++request;
        fetch(buildUrl(row, column), {headers: {'X-Requested-With': 'XMLHttpRequest'}})
            .then(function (response) {
                if (!response.ok) { throw new Error('HTTP ' + response.status); }
                return response.json();
            })
            .then(function (data) {
                if (ticket !== request) { return; }   // a later click won
                titleEl.textContent = data.column + ' — document breakdown';
                crumbs.textContent = (data.crumbs || []).join('  →  ') || 'All filtered documents';
                render(data);
            })
            .catch(function () {
                if (ticket !== request) { return; }
                body.innerHTML = '<p class="rc-cell-msg rc-cell-err">Could not load the breakdown.</p>';
                foot.hidden = true;
            });
    });

    document.getElementById('rcCellClose').addEventListener('click', close);
    exportEl.addEventListener('click', function () {
        if (exportUrl) { window.location.href = exportUrl; }
    });
    overlay.addEventListener('click', function (event) {
        if (event.target === overlay) { close(); }
    });
    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape' && !overlay.hidden) { close(); }
    });
}());
