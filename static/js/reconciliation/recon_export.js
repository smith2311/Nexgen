(function () {
    'use strict';
    var modal = document.getElementById('rcExportChoice');
    if (!modal) { return; }
    var form = document.getElementById('rcExportChoiceForm');
    var vertical = document.getElementById('rcExportVertical');
    var location = document.getElementById('rcExportLocation');
    var status = document.getElementById('rcExportChoiceStatus');
    var button = document.getElementById('rcExportChoiceDownload');
    var cancel = document.getElementById('rcExportChoiceCancel');
    var source, locations = [], generation = 0, busy = false;
    function fill(select, entries, label) {
        select.replaceChildren(new Option(label, ''));
        entries.forEach(function (entry) { select.add(new Option(entry.label, entry.value)); });
    }
    vertical.addEventListener('change', function () {
        fill(location, locations.filter(function (item) { return !vertical.value || item.vertical === vertical.value; }), 'All matching locations');
    });
    form.addEventListener('change', function () {
        button.textContent = form.elements.format.value === 'pdf' ? 'Download PDF' : 'Download Excel';
    });
    cancel.addEventListener('click', function () { modal.close(); });
    modal.addEventListener('cancel', function (event) { if (busy) { event.preventDefault(); } });
    window.ReconExportChoice = { open: function (url) {
        source = new URL(url, window.location.href);
        var mine = ++generation;
        form.reset();
        fill(vertical, [], 'All matching verticals');
        fill(location, [], 'All matching locations');
        status.textContent = 'Loading matching locations…';
        button.disabled = true;
        button.textContent = 'Download Excel';
        modal.showModal();
        var options = new URL(modal.dataset.optionsUrl, window.location.href);
        options.search = source.search;
        fetch(options, { credentials: 'same-origin' }).then(function (response) {
            if (!response.ok) { throw new Error('Could not load export options. Please try again.'); }
            return response.json();
        }).then(function (data) {
            if (mine !== generation) { return; }
            locations = data.locations || [];
            var codes = Array.from(new Set(locations.map(function (item) { return item.vertical; }))).filter(Boolean).sort();
            fill(vertical, codes.map(function (code) { return { value: code, label: code }; }), 'All matching verticals');
            fill(location, locations, 'All matching locations');
            status.textContent = 'Each PDF location starts on a new page. Large locations continue across additional pages.' +
                (data.pdf_row_limit ? ' A PDF holds up to ' + Number(data.pdf_row_limit).toLocaleString('en-IN') +
                 ' documents; Excel has no limit.' : '');
            button.disabled = false;
        }).catch(function (error) { if (mine === generation) { status.textContent = error.message; } });
    } };
    // The file is built in the background (recon_jobs.js): the dialog closes
    // and the job panel shows "X of Y" until the download starts by itself.
    function kindOf(url) {
        if (/\/export\/summary\//.test(url.pathname)) { return 'summary'; }
        if (/\/export\/classification-trace\//.test(url.pathname)) { return 'trace'; }
        return 'records';
    }
    form.addEventListener('submit', function (event) {
        event.preventDefault();
        if (busy || button.disabled) { return; }
        var url = new URL(source);
        url.searchParams.set('format', form.elements.format.value);
        url.searchParams.set('export_vertical', vertical.value);
        url.searchParams.set('export_location', location.value);
        if (!window.ReconJobs) {
            status.textContent = 'Reload the page and try again.';
            return;
        }
        modal.close();
        window.ReconJobs.startExport({
            kind: kindOf(url),
            format: form.elements.format.value,
            query: url.search
        }).catch(function () { /* the panel shows the reason */ });
    });
}());
