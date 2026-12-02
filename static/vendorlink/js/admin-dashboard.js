/* VendorLink Admin Console — the overview's one chart.
 *
 * Everything else on the page is plain HTML (meter lists, status rows, tables),
 * which is deliberate: a bar needs a canvas, a ratio does not, and HTML bars
 * stay readable with scripting off and print correctly.
 *
 * The chart here is a grouped column chart of four monthly counts. Design notes
 * that are easy to undo by accident:
 *
 *   - ONE y-axis. All four series are counts of things, so they share a scale
 *     and their heights are comparable. Never add a second axis here: two
 *     scales on one plot invent a correlation the data does not contain.
 *   - Colour follows the SERIES, not its rank, and the slots are fixed. Hiding
 *     a series via the legend must not repaint the others, which is why each
 *     dataset carries its own colour rather than taking one from a cycling
 *     array.
 *   - The palette is the validated set in admin-dashboard.css. It is read from
 *     the CSS custom properties so there is exactly one place to change it.
 *   - Ticks are integers only. These are counts; a y-axis labelled 2.5 RFIs is
 *     nonsense.
 */
(function () {
    'use strict';

    var canvas = document.getElementById('vdActivity');
    if (!canvas || typeof Chart === 'undefined') { return; }

    var labelsEl = document.getElementById('vdLabels');
    var seriesEl = document.getElementById('vdSeries');
    if (!labelsEl || !seriesEl) { return; }

    var labels, series;
    try {
        labels = JSON.parse(labelsEl.textContent);
        series = JSON.parse(seriesEl.textContent);
    } catch (e) { return; }
    if (!labels.length || !series.length) { return; }

    var css = getComputedStyle(document.querySelector('.vlad') || document.documentElement);
    var token = function (name, fallback) {
        return (css.getPropertyValue(name) || '').trim() || fallback;
    };

    var INK = token('--vd-ink-2', '#5d6e77');
    var MUTED = token('--vd-muted', '#8a9aa2');
    var GRID = token('--vd-line', '#e3ebef');
    var SURFACE = token('--vd-card', '#ffffff');

    var datasets = series.map(function (s) {
        var colour = token('--vd-s' + s.slot, '#0a9aa8');
        return {
            label: s.label,
            data: s.data,
            backgroundColor: colour,
            hoverBackgroundColor: colour,
            // 2px of surface around each bar, so adjacent fills never blur
            // into one block.
            borderColor: SURFACE,
            borderWidth: { top: 0, right: 1, bottom: 0, left: 1 },
            // Rounded data-end only; the baseline end stays square so a short
            // bar is not inflated by its own corner radius.
            borderRadius: { topLeft: 4, topRight: 4, bottomLeft: 0, bottomRight: 0 },
            borderSkipped: 'bottom',
            // Thin marks, but not needles: four series across nine month
            // groups is dense, so the group takes most of its slot and the
            // breathing room goes between months rather than inside them.
            barPercentage: 0.9,
            categoryPercentage: 0.84,
            maxBarThickness: 28
        };
    });

    new Chart(canvas, {
        type: 'bar',
        data: { labels: labels, datasets: datasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: window.matchMedia('(prefers-reduced-motion: reduce)').matches
                ? false : { duration: 420 },
            layout: { padding: { top: 4 } },
            interaction: { mode: 'index', intersect: false },
            plugins: {
                // The page renders its own legend in HTML, with each series'
                // running total beside it — more useful than Chart.js's, and it
                // survives with scripting off.
                legend: { display: false },
                tooltip: {
                    backgroundColor: '#0b1f29',
                    titleColor: '#ffffff',
                    bodyColor: '#e3ebef',
                    borderColor: 'rgba(255,255,255,.14)',
                    borderWidth: 1,
                    padding: 10,
                    cornerRadius: 8,
                    titleFont: { size: 12, weight: '700' },
                    bodyFont: { size: 12 },
                    displayColors: true,
                    boxWidth: 9,
                    boxHeight: 9,
                    boxPadding: 4,
                    callbacks: {
                        label: function (ctx) {
                            return ' ' + ctx.dataset.label + ': ' + ctx.parsed.y;
                        }
                    }
                }
            },
            scales: {
                x: {
                    grid: { display: false, drawBorder: false },
                    border: { color: GRID },
                    ticks: {
                        color: MUTED,
                        font: { size: 11 },
                        maxRotation: 0,
                        autoSkipPadding: 12
                    }
                },
                y: {
                    beginAtZero: true,
                    grid: { color: GRID, drawBorder: false, drawTicks: false },
                    border: { display: false },
                    ticks: {
                        color: MUTED,
                        font: { size: 11 },
                        padding: 8,
                        // Counts are whole numbers; drop any fractional tick
                        // Chart.js would otherwise generate on a small range.
                        precision: 0,
                        callback: function (value) {
                            return Number.isInteger(value) ? value : null;
                        }
                    }
                }
            }
        }
    });
}());
