/*
 * dashboard.js: the Sales Revenue Reconciliation upload form.
 * Shows the chosen file name on each drop zone, refuses an oversized file
 * before it is uploaded, and says so while the reconciliation is running.
 */
(function () {
    'use strict';

    var form = document.getElementById('revenueRunForm');
    if (!form) { return; }
    var maxBytes = (parseInt(form.dataset.maxMb, 10) || 25) * 1024 * 1024;

    function describe(file) {
        var size = file.size < 1024 * 1024
            ? Math.max(1, Math.round(file.size / 1024)) + ' KB'
            : (file.size / (1024 * 1024)).toFixed(1) + ' MB';
        return file.name + ' · ' + size;
    }

    form.querySelectorAll('[data-drop]').forEach(function (drop) {
        var input = drop.querySelector('input[type="file"]');
        var label = drop.querySelector('[data-file-name]');
        input.addEventListener('change', function () {
            var file = input.files[0];
            drop.classList.remove('has-error');
            if (!file) {
                drop.classList.remove('is-filled');
                label.textContent = 'Choose an .xlsx or .csv file';
                return;
            }
            if (file.size > maxBytes) {
                input.value = '';
                drop.classList.remove('is-filled');
                drop.classList.add('has-error');
                label.textContent = 'That file is over ' + (maxBytes / (1024 * 1024)) + ' MB. Split it by month.';
                return;
            }
            drop.classList.add('is-filled');
            label.textContent = describe(file);
        });
    });

    form.addEventListener('submit', function (event) {
        var missing = Array.prototype.some.call(
            form.querySelectorAll('input[type="file"]'),
            function (input) { return !input.files.length; });
        if (missing) {
            event.preventDefault();
            form.querySelectorAll('[data-drop]').forEach(function (drop) {
                if (!drop.querySelector('input').files.length) { drop.classList.add('has-error'); }
            });
            return;
        }
        var button = document.getElementById('revenueRunBtn');
        var note = document.getElementById('revenueRunNote');
        button.disabled = true;
        button.lastChild.textContent = ' Reconciling…';
        if (note) { note.hidden = false; }
    });
}());
