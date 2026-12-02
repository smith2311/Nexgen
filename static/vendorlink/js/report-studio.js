(function () {
    'use strict';
    var search = document.getElementById('reportSearch');
    if (search) {
        var panel = search.closest('.vlx-ba-panel');
        var rows = Array.from(panel.querySelectorAll('tbody tr'));
        var status = document.getElementById('reportSearchCount');
        search.addEventListener('input', function () {
            var query = search.value.trim().toLocaleLowerCase();
            var visible = 0;
            rows.forEach(function (row) {
                row.hidden = !row.textContent.toLocaleLowerCase().includes(query);
                if (!row.hidden) visible++;
            });
            status.textContent = visible + ' of ' + rows.length + ' requests';
        });
    }
    ['repSpend', 'repVolume'].forEach(function (id) {
        var canvas = document.getElementById(id);
        if (!canvas || typeof Chart === 'undefined') return;
        var chart = Chart.getChart(canvas);
        if (!chart) return;
        canvas.setAttribute('role', 'img');
        canvas.setAttribute('aria-label', id === 'repSpend' ? 'Monthly awarded value and lowest quotes. Exact figures are in the month by month table.' : 'Monthly requests and bids. Exact counts are in the month by month table.');
        var tools = document.createElement('div');
        tools.className = 'report-chart-tools vlx-rep-noprint';
        tools.setAttribute('role', 'group');
        tools.setAttribute('aria-label', 'Chart display');
        ['Bars', 'Lines'].forEach(function (label, index) {
            var button = document.createElement('button');
            button.type = 'button'; button.textContent = label;
            button.setAttribute('aria-pressed', String(!index));
            button.addEventListener('click', function () {
                chart.data.datasets.forEach(function (dataset) {
                    dataset.type = index ? 'line' : 'bar';
                    dataset.tension = .25; dataset.pointRadius = 4;
                });
                tools.querySelectorAll('button').forEach(function (item) { item.setAttribute('aria-pressed', String(item === button)); });
                chart.update();
            });
            tools.appendChild(button);
        });
        canvas.parentElement.before(tools);
        if (id === 'repVolume') {
            chart.data.datasets.forEach(function (dataset) { dataset.type = 'bar'; dataset.yAxisID = 'y'; });
            delete chart.options.scales.y1;
            chart.options.scales.y.title.text = 'Count';
            chart.update();
        }
    });
    if (typeof Chart !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        document.querySelectorAll('.report-studio canvas').forEach(function (canvas) {
            var chart = Chart.getChart(canvas);
            if (chart) { chart.options.animation = false; chart.update('none'); }
        });
    }
}());
