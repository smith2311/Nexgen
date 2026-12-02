/*
 * recon_jobs.js — background exports and the job progress panel.
 *
 * An export is no longer downloaded inside one long request. The page asks
 * the server to start it (POST api/exports/start/), shows this panel — which
 * covers the page so nothing else can be started — and polls for progress:
 * "12,000 of 38,000 rows · about 40 s left", or its place in the queue. When
 * the file is ready it downloads by itself; "Download again" stays offered.
 *
 * The job runs on the server, not in the tab. Leaving the page does not stop
 * it, and on the next page that loads this script the panel comes back
 * (GET api/jobs/active/) — still running, or with the finished file.
 *
 * Also exported: ReconJobs.progressLines(job), used by the upload screen
 * (recon.js) to word its own lock panel the same way.
 */
(function () {
    'use strict';

    var POLL_MS = 1000;
    var panel = document.getElementById('rcJobPanel');
    var base = (panel && panel.dataset.base) || '/reconciliation/';
    var whole = new Intl.NumberFormat('en-IN');
    var timer = null;
    var current = null;
    var rate = null;          // {done, at} — first sample, for the time estimate
    var reloadOnClose = false;
    // A file downloads by itself only when the person asked for it on this
    // page, or watched it being built here. A file finished while they were
    // away is offered with a Download button — opening a page must never
    // start a download on its own.
    var autoDownload = false;

    function $(id) { return document.getElementById(id); }

    function csrf() {
        var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return match ? decodeURIComponent(match[1]) : '';
    }

    function api(url, body) {
        var init = { credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } };
        if (body !== undefined) {
            init.method = 'POST';
            init.headers['Content-Type'] = 'application/json';
            init.headers['X-CSRFToken'] = csrf();
            init.body = JSON.stringify(body);
        }
        return fetch(url, init).then(function (response) {
            return response.json().catch(function () {
                return { ok: false, error: 'The server did not answer. Please try again.' };
            }).then(function (data) {
                if (!response.ok || data.ok === false) {
                    throw new Error(data.error || 'Something went wrong. Please try again.');
                }
                return data;
            });
        });
    }

    function seconds(value) {
        if (value < 60) { return 'about ' + Math.max(5, Math.round(value / 5) * 5) + ' s left'; }
        var minutes = Math.round(value / 60);
        return 'about ' + minutes + ' min left';
    }

    // ── wording, shared with the upload screen ─────────────────────────────
    function progressLines(job, sample) {
        var lines = { count: '', eta: '', queue: '' };
        if (job.state === 'queued') {
            lines.queue = job.queue_position
                ? 'Waiting for a free slot — ' + job.queue_position + ' job' +
                  (job.queue_position === 1 ? '' : 's') + ' ahead of yours.'
                : 'Starting…';
            return lines;
        }
        if (job.total) {
            var percent = Math.min(100, Math.round(job.done / job.total * 100));
            lines.count = whole.format(job.done) + ' of ' + whole.format(job.total) +
                ' (' + percent + '%)';
            if (sample && job.done > sample.done && job.done < job.total) {
                var elapsed = (Date.now() - sample.at) / 1000;
                var perSecond = (job.done - sample.done) / elapsed;
                if (perSecond > 0) { lines.eta = seconds((job.total - job.done) / perSecond); }
            }
        }
        return lines;
    }

    // ── the panel ──────────────────────────────────────────────────────────
    function lockPage(locked) {
        document.querySelectorAll('.rc-app').forEach(function (app) { app.inert = locked; });
        document.body.classList.toggle('rc-job-running', locked);
    }

    function show(title) {
        if (!panel) { return; }
        $('rcJobTitle').textContent = title;
        $('rcJobMessage').textContent = '';
        $('rcJobMessage').className = 'rc-job-message';
        $('rcJobDownload').hidden = true;
        $('rcJobClose').hidden = true;
        $('rcJobCancel').hidden = false;
        $('rcJobCancel').disabled = false;
        $('rcJobSpinner').hidden = false;
        panel.hidden = false;
        lockPage(true);
    }

    function hide() {
        clearInterval(timer);
        timer = null;
        current = null;
        rate = null;
        autoDownload = false;
        if (panel) { panel.hidden = true; }
        lockPage(false);
    }

    function render(job) {
        var percent = job.state === 'done' ? 100 : (job.state === 'queued' ? 0 : job.percent || 0);
        $('rcJobBar').style.width = percent + '%';
        $('rcJobBar').classList.toggle('rc-job-bar--error', job.state === 'error');
        $('rcJobPhase').textContent = job.phase || '';
        if (job.state === 'running' && job.total && !rate) { rate = { done: job.done, at: Date.now() }; }
        var lines = progressLines(job, rate);
        $('rcJobCount').textContent = lines.count;
        $('rcJobEta').textContent = lines.eta;
        $('rcJobQueue').textContent = lines.queue;
        $('rcJobQueue').hidden = !lines.queue;
    }

    function finish(job) {
        clearInterval(timer);
        timer = null;
        $('rcJobSpinner').hidden = true;
        $('rcJobCancel').hidden = true;
        $('rcJobClose').hidden = false;
        lockPage(false);
        var message = $('rcJobMessage');
        if (job.state === 'done' && job.download_url) {
            var starting = autoDownload && !job.downloaded;
            $('rcJobTitle').textContent = 'Your file is ready';
            message.textContent = (job.message || '') +
                (starting ? ' The download has started.' : ' Click Download to save it.');
            message.className = 'rc-job-message rc-job-message--ok';
            var link = $('rcJobDownload');
            link.href = job.download_url;
            link.lastChild.textContent = starting ? ' Download again' : ' Download';
            link.hidden = false;
            if (starting) { link.click(); }
        } else if (job.type === 'import' && job.state === 'done') {
            $('rcJobTitle').textContent = 'Finished';
            message.textContent = (job.message || 'The job has finished.') +
                ' Reload the page to see the result.';
            message.className = 'rc-job-message rc-job-message--ok';
            reloadOnClose = true;
        } else {
            $('rcJobTitle').textContent = job.phase === 'Cancelled' ? 'Cancelled' : 'Could not finish';
            message.textContent = job.message || 'The job did not finish.';
            message.className = 'rc-job-message rc-job-message--bad';
        }
    }

    function statusUrl(job) {
        return job.type === 'import'
            ? base + 'api/job/' + job.id + '/'
            : base + 'api/exports/' + job.id + '/';
    }

    function watch(job) {
        current = job;
        // Still being built: it finishes in front of them, so it may download.
        if (job.state !== 'done') { autoDownload = true; }
        render(job);
        if (job.state === 'done' || job.state === 'error') { finish(job); return; }
        clearInterval(timer);
        timer = setInterval(function () {
            api(statusUrl(current)).then(function (data) {
                current = data.job;
                render(current);
                if (current.state === 'done' || current.state === 'error') { finish(current); }
            }).catch(function (error) {
                clearInterval(timer);
                finish({ state: 'error', phase: 'Failed', message: error.message, type: current.type });
            });
        }, POLL_MS);
    }

    function titleFor(job) {
        if (job.type === 'import') {
            return { read: 'Reading your file', import: 'Importing your file',
                     rerun: 'Re-running the rules' }[job.kind] || 'Working';
        }
        return 'Preparing your ' + (job.label || 'export').toLowerCase() +
            (job.format === 'pdf' ? ' (PDF)' : ' (Excel)');
    }

    function startExport(options) {
        if (!panel) { return Promise.reject(new Error('This page cannot start an export.')); }
        autoDownload = true;            // they just asked for it
        show('Preparing your export');
        $('rcJobPhase').textContent = 'Checking the selection…';
        $('rcJobCount').textContent = '';
        $('rcJobEta').textContent = '';
        $('rcJobQueue').hidden = true;
        $('rcJobBar').style.width = '0%';
        return api(base + 'api/exports/start/', {
            kind: options.kind,
            format: options.format || 'excel',
            query: options.query || ''
        }).then(function (data) {
            $('rcJobTitle').textContent = titleFor(data.job);
            watch(data.job);
            return data.job;
        }).catch(function (error) {
            finish({ state: 'error', phase: 'Failed', message: error.message, type: 'export' });
            throw error;
        });
    }

    if (panel) {
        $('rcJobCancel').addEventListener('click', function () {
            if (!current) { return; }
            var button = this;
            button.disabled = true;
            var url = current.type === 'import'
                ? base + 'api/job/' + current.id + '/cancel/'
                : base + 'api/exports/' + current.id + '/cancel/';
            api(url, {}).then(function (data) {
                $('rcJobPhase').textContent = data.message;
            }).catch(function (error) {
                button.disabled = false;
                $('rcJobMessage').textContent = error.message;
            });
        });
        $('rcJobClose').addEventListener('click', function () {
            if (reloadOnClose) { window.location.reload(); return; }
            hide();
        });

        // Links — and form buttons, whose query is the form's fields — that
        // should build in the background instead of downloading in the request.
        document.addEventListener('click', function (event) {
            var el = event.target.closest('[data-background-export]');
            if (!el) { return; }
            event.preventDefault();
            var query;
            if (el.tagName === 'A') {
                query = new URL(el.href, window.location.href).search;
            } else {
                var params = new URLSearchParams(new FormData(el.form));
                query = '?' + params.toString();
            }
            var format = new URLSearchParams(query).get('format') || 'excel';
            startExport({ kind: el.dataset.backgroundExport, format: format, query: query })
                .catch(function () {});
        });

        // Bring the panel back for a job started earlier — on this page or another.
        // The upload screen draws its own panel for uploads it started itself.
        api(base + 'api/jobs/active/').then(function (data) {
            var job = data.job;
            if (!job || current) { return; }
            show(titleFor(job));
            if (job.type === 'import' && (job.kind === 'rerun')) { $('rcJobCancel').hidden = true; }
            watch(job);
        }).catch(function () { /* the panel is a convenience */ });
    }

    window.ReconJobs = {
        startExport: startExport,
        progressLines: progressLines,
        busy: function () { return !!timer; }
    };
}());
