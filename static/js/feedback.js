/* ───────────────────────────────────────────────────────────────────────────
   Feedback & Support: the portal (#fbPortal, submit a ticket and follow your
   own) and the admin inbox (#fbInbox, every ticket, replies and status).
   Both talk to the DRF viewset at <data-api>/feedback/ (feedback_views.py);
   styles are static/css/feedback.css.

   ?ticket=<feedback id> opens that ticket on load: the notification emails
   link straight to the ticket they are about.
   ─────────────────────────────────────────────────────────────────────────── */
(function () {
    'use strict';

    var CAT_ICONS = {
        bug: 'fa-bug', feature: 'fa-lightbulb', ux: 'fa-palette',
        performance: 'fa-gauge-high', data: 'fa-database', other: 'fa-comment-dots'
    };
    var MAX_SHOT = 5 * 1024 * 1024;
    var ACTIVE = ['open', 'in_progress'];
    // Enter sends a reply where there is a keyboard; on a phone it is a new line.
    var ENTER_SENDS = !(window.matchMedia && window.matchMedia('(pointer: coarse)').matches);

    // ── Shared helpers ──────────────────────────────────────────────────────
    function $(sel, root) { return (root || document).querySelector(sel); }

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function initials(name) {
        return (name || '?').trim().split(/\s+/).slice(0, 2)
            .map(function (w) { return w.charAt(0); }).join('').toUpperCase() || '?';
    }

    function stamp(iso) {
        return new Date(iso).toLocaleString('en-IN', {
            day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit'
        });
    }

    function when(iso) {
        var s = (Date.now() - new Date(iso)) / 1000;
        if (s < 60) return 'Just now';
        if (s < 3600) return Math.floor(s / 60) + 'm ago';
        if (s < 86400) return Math.floor(s / 3600) + 'h ago';
        if (s < 604800) return Math.floor(s / 86400) + 'd ago';
        return new Date(iso).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' });
    }

    function size(bytes) {
        return bytes < 1024 * 1024 ? Math.max(1, Math.round(bytes / 1024)) + ' KB' : (bytes / 1048576).toFixed(1) + ' MB';
    }

    function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }

    // DRF's errors: {"detail": "…"} or {"field": ["…"]}.
    function errorText(err, fallback) {
        if (err && typeof err.detail === 'string') return err.detail;
        if (err && typeof err === 'object') {
            var key = Object.keys(err)[0];
            if (key) return [].concat(err[key])[0];
        }
        return fallback;
    }

    var toastTimer = 0;
    function toast(msg, isError) {
        var el = document.getElementById('fbToast');
        if (!el) return;
        el.className = 'fb-toast' + (isError ? ' is-error' : '');
        el.innerHTML = '<i class="fas ' + (isError ? 'fa-circle-exclamation' : 'fa-circle-check') + '" aria-hidden="true"></i><span></span>';
        el.lastChild.textContent = msg;
        void el.offsetWidth;   // restart the transition
        el.classList.add('is-on');
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function () { el.classList.remove('is-on'); }, 4200);
    }

    function api(root) {
        var base = root.dataset.api.replace(/\/$/, '') + '/feedback/';
        var token = root.dataset.csrf || '';

        function call(url, opts) {
            opts = opts || {};
            var headers = { 'X-CSRFToken': token, 'Accept': 'application/json' };
            var body = opts.body;
            if (body && !(body instanceof FormData)) {
                headers['Content-Type'] = 'application/json';
                body = JSON.stringify(body);
            }
            return fetch(url, { method: opts.method || 'GET', headers: headers, body: body, credentials: 'same-origin' })
                .then(function (res) {
                    return res.json().catch(function () { return {}; }).then(function (data) {
                        return res.ok ? data : Promise.reject(data);
                    });
                });
        }

        // Every page of a list. The API pages at 50; a list that stopped at the
        // first page would quietly leave tickets out.
        function list(query) {
            var rows = [];
            function page(url) {
                return call(url).then(function (data) {
                    if (Array.isArray(data)) return data;
                    rows = rows.concat(data.results || []);
                    if (!data.next) return rows;
                    var next = new URL(data.next, location.href);
                    return page(next.pathname + next.search);
                });
            }
            return page(base + (query || ''));
        }

        return {
            list: list,
            get: function (id) { return call(base + id + '/'); },
            create: function (form) { return call(base, { method: 'POST', body: form }); },
            reply: function (id, body) { return call(base + id + '/reply/', { method: 'POST', body: body }); },
            status: function (id, status) { return call(base + id + '/status/', { method: 'PATCH', body: { status: status } }); },
            markRead: function (id) { return call(base + id + '/mark_read/', { method: 'POST' }); }
        };
    }

    function catIcon(cat) {
        return '<span class="fb-cat-ico" data-cat="' + esc(cat) + '" aria-hidden="true"><i class="fas ' + (CAT_ICONS[cat] || 'fa-tag') + '"></i></span>';
    }
    function statusPill(t) { return '<span class="fb-pill fb-st-' + esc(t.status) + '">' + esc(t.status_display) + '</span>'; }
    function sevTag(t) { return '<span class="fb-sev-tag" data-sev="' + esc(t.severity) + '">' + esc(t.severity_display) + '</span>'; }

    function empty(icon, title, line) {
        return '<div class="fb-empty"><span class="fb-empty-ico"><i class="fas ' + icon + '" aria-hidden="true"></i></span>' +
            '<strong>' + esc(title) + '</strong>' + (line ? '<p>' + esc(line) + '</p>' : '') + '</div>';
    }

    function skeleton(n) {
        var out = '';
        for (var i = 0; i < n; i++) out += '<div class="fb-skel"></div>';
        return out;
    }

    // One message in a thread. side: 'right' or 'left'; tone: blue, team, note or plain.
    function message(m) {
        var cls = 'fb-msg is-' + m.side + (m.tone ? ' is-' + m.tone : '');
        return '<div class="' + cls + '">' +
            '<span class="fb-av" aria-hidden="true">' + esc(initials(m.name)) + '</span>' +
            '<div class="fb-msg-col">' +
                '<div class="fb-msg-who">' + esc(m.who) + '</div>' +
                '<div class="fb-bubble">' + esc(m.body) +
                    (m.image ? '<img class="fb-bubble-img" src="' + esc(m.image) + '" alt="Attached screenshot" data-zoom>' : '') +
                '</div>' +
                '<div class="fb-msg-time" title="' + esc(stamp(m.at)) + '">' + esc(when(m.at)) + '</div>' +
            '</div>' +
        '</div>';
    }

    function closingNote(t) {
        if (t.status === 'resolved') return '<div class="fb-thread-note"><i class="fas fa-circle-check" aria-hidden="true"></i> Marked resolved</div>';
        if (t.status === 'closed') return '<div class="fb-thread-note is-closed"><i class="fas fa-lock" aria-hidden="true"></i> Ticket closed</div>';
        return '';
    }

    // A reply box that grows with its text. onSend(text) returns a promise.
    function wireComposer(form, onSend) {
        var ta = form.querySelector('textarea');
        var btn = form.querySelector('.fb-send');
        function grow() { ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight + 2, 160) + 'px'; }
        ta.addEventListener('input', grow);
        ta.addEventListener('keydown', function (e) {
            if (ENTER_SENDS && e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
                e.preventDefault();
                if (form.requestSubmit) form.requestSubmit();
                else form.dispatchEvent(new Event('submit', { cancelable: true }));
            }
        });
        form.addEventListener('submit', function (e) {
            e.preventDefault();
            var text = ta.value.trim();
            if (!text || btn.disabled) return;
            btn.disabled = true;
            btn.innerHTML = '<i class="fas fa-circle-notch fa-spin" aria-hidden="true"></i>';
            onSend(text).then(function () {
                ta.value = '';
                grow();
            }, function () {}).then(function () {
                btn.disabled = false;
                btn.innerHTML = '<i class="fas fa-paper-plane" aria-hidden="true"></i>';
            });
        });
    }

    // Screenshots open full size; Escape or a click closes them.
    function wireLightbox() {
        var box = document.getElementById('fbLightbox');
        if (!box) return;
        var img = box.querySelector('img');
        document.addEventListener('click', function (e) {
            var src = e.target.closest && e.target.closest('[data-zoom]');
            if (!src) return;
            img.src = src.currentSrc || src.src;
            box.classList.add('is-open');
        });
        box.addEventListener('click', function () { box.classList.remove('is-open'); });
        document.addEventListener('keydown', function (e) { if (e.key === 'Escape') box.classList.remove('is-open'); });
    }

    function ticketFromUrl() {
        try { return new URLSearchParams(location.search).get('ticket'); } catch (e) { return null; }
    }

    // ═══ The portal ═════════════════════════════════════════════════════════
    function portal(root) {
        var A = api(root);
        var form = $('#fbForm', root);
        var mine = $('#fbMine', root);
        var list = $('#fbMineList', root);
        var head = $('#fbTvHead', root);
        var thread = $('#fbThread', root);
        var slot = $('#fbComposerSlot', root);
        var tickets = [];
        var openId = null;
        var narrow = window.matchMedia('(max-width: 900px)');

        // Phones and tablets: one pane at a time.
        function showPane(name) {
            root.querySelectorAll('[data-show]').forEach(function (tab) {
                var on = tab.dataset.show === name;
                tab.classList.toggle('is-active', on);
                tab.setAttribute('aria-selected', String(on));
            });
            root.querySelectorAll('[data-pane]').forEach(function (p) { p.classList.toggle('is-shown', p.dataset.pane === name); });
        }
        root.querySelectorAll('[data-show]').forEach(function (tab) {
            tab.addEventListener('click', function () { showPane(tab.dataset.show); });
        });

        // ── The screenshot: chosen, dropped or pasted ──
        var drop = $('#fbDrop', root);
        var input = $('#fbShot', root);
        var chosen = $('#fbShotChosen', root);
        var shot = null;
        var previewUrl = '';

        function setShot(file) {
            if (file && !/^image\//.test(file.type)) { toast('Attach an image: PNG, JPG or WebP.', true); file = null; }
            if (file && file.size > MAX_SHOT) { toast('That image is over 5 MB. Try a smaller one.', true); file = null; }
            if (previewUrl) { URL.revokeObjectURL(previewUrl); previewUrl = ''; }
            shot = file || null;
            input.value = '';
            drop.hidden = !!shot;
            chosen.hidden = !shot;
            if (!shot) { chosen.innerHTML = ''; return; }
            previewUrl = URL.createObjectURL(shot);
            chosen.innerHTML = '<img src="' + previewUrl + '" alt="">' +
                '<span class="fb-file-name">' + esc(shot.name || 'Pasted image') + '<span class="fb-file-size">' + size(shot.size) + '</span></span>' +
                '<button type="button" class="fb-icon-btn is-danger" data-clear-shot aria-label="Remove screenshot"><i class="fas fa-xmark" aria-hidden="true"></i></button>';
        }

        input.addEventListener('change', function () { setShot(input.files[0]); });
        drop.addEventListener('dragover', function (e) { e.preventDefault(); drop.classList.add('is-over'); });
        drop.addEventListener('dragleave', function () { drop.classList.remove('is-over'); });
        drop.addEventListener('drop', function (e) {
            e.preventDefault();
            drop.classList.remove('is-over');
            if (e.dataTransfer.files[0]) setShot(e.dataTransfer.files[0]);
        });
        chosen.addEventListener('click', function (e) { if (e.target.closest('[data-clear-shot]')) setShot(null); });
        // A screenshot pasted anywhere in the form: the quickest way from a Print Screen.
        form.addEventListener('paste', function (e) {
            var files = e.clipboardData && e.clipboardData.files;
            if (files && files.length && /^image\//.test(files[0].type)) { e.preventDefault(); setShot(files[0]); }
        });

        // ── Sending a ticket ──
        var submit = $('#fbSubmit', root);
        form.addEventListener('input', function (e) { e.target.classList.remove('is-invalid'); });
        form.addEventListener('submit', function (e) {
            e.preventDefault();
            var title = $('#fbTitle', form);
            var desc = $('#fbDescription', form);
            var missing = [title, desc].filter(function (f) { return !f.value.trim(); });
            missing.forEach(function (f) { f.classList.add('is-invalid'); });
            if (missing.length) {
                missing[0].focus();
                toast('Add a title and a description.', true);
                return;
            }

            var fd = new FormData();
            fd.append('title', title.value.trim());
            fd.append('description', desc.value.trim());
            fd.append('category', form.querySelector('[name="category"]:checked').value);
            fd.append('severity', form.querySelector('[name="severity"]:checked').value);
            fd.append('module', $('#fbModule', form).value);
            if (shot) fd.append('screenshot', shot, shot.name || 'screenshot.png');

            submit.disabled = true;
            submit.innerHTML = '<i class="fas fa-circle-notch fa-spin" aria-hidden="true"></i> Sending…';
            A.create(fd).then(function () {
                toast('Thanks, your ticket is in. Replies will show under My tickets.');
                form.reset();
                setShot(null);
                return load().then(function () { if (narrow.matches) showPane('mine'); });
            }, function (err) {
                toast(errorText(err, 'Could not send your ticket. Please try again.'), true);
            }).then(function () {
                submit.disabled = false;
                submit.innerHTML = '<i class="fas fa-paper-plane" aria-hidden="true"></i> Submit ticket';
            });
        });

        // ── My tickets ──
        function setCount(n) {
            root.querySelectorAll('[data-mine-count]').forEach(function (el) { el.textContent = n ? String(n) : ''; });
            var sub = $('#fbMineSub', root);
            if (sub) sub.textContent = n ? plural(n, 'ticket') : '';
        }

        function renderList() {
            setCount(tickets.length);
            if (!tickets.length) {
                list.innerHTML = empty('fa-inbox', 'No tickets yet', 'Tickets you submit appear here, with every reply from the team.');
                return;
            }
            list.innerHTML = tickets.map(function (t) {
                return '<button type="button" class="fb-row' + (t.id === openId ? ' is-active' : '') + '" data-id="' + t.id + '">' +
                    catIcon(t.category) +
                    '<span class="fb-row-main">' +
                        '<span class="fb-row-title">' + esc(t.title) + '</span>' +
                        '<span class="fb-row-meta"><span class="fb-id">' + esc(t.feedback_id) + '</span>' +
                        '<span>' + esc(t.module_display) + '</span><span>' + esc(when(t.submitted_at)) + '</span></span>' +
                    '</span>' +
                    '<span class="fb-row-side">' + statusPill(t) +
                        (t.reply_count ? '<span class="fb-replies"><i class="fas fa-comment" aria-hidden="true"></i> ' + t.reply_count + '<span class="fb-sr"> replies</span></span>' : '') +
                    '</span>' +
                '</button>';
            }).join('');
        }

        function load() {
            return A.list('?mine=1').then(function (rows) {
                tickets = rows;
                renderList();
            }, function () {
                list.innerHTML = empty('fa-triangle-exclamation', 'Could not load your tickets', 'Check your connection, then reload the page.');
            });
        }

        list.addEventListener('click', function (e) {
            var row = e.target.closest('.fb-row');
            if (row) open(Number(row.dataset.id));
        });
        $('[data-back]', mine).addEventListener('click', back);

        function back() {
            openId = null;
            mine.classList.remove('is-reading');
            renderList();
        }

        function open(id) {
            openId = id;
            mine.classList.add('is-reading');
            head.innerHTML = '<div class="fb-skel is-line"></div><div class="fb-skel is-line" style="max-width:40%"></div>';
            thread.innerHTML = '';
            slot.innerHTML = '';
            if (narrow.matches) { showPane('mine'); mine.scrollIntoView({ block: 'start', behavior: 'smooth' }); }
            return A.get(id).then(render, function () {
                toast('Could not open that ticket.', true);
                back();
            });
        }

        function render(t) {
            if (t.id !== openId) return;
            head.innerHTML = '<div class="fb-tv-title">' + esc(t.title) + '</div>' +
                '<div class="fb-tv-meta"><span class="fb-id">' + esc(t.feedback_id) + '</span>' + statusPill(t) + sevTag(t) +
                '<span>' + esc(t.module_display) + '</span></div>';

            var parts = [message({
                side: 'right', tone: 'blue', name: t.submitter_name, who: 'You · ' + t.category_display,
                body: t.description, image: t.screenshot_url, at: t.submitted_at
            })];
            (t.replies || []).forEach(function (r) {
                var own = r.replied_by === t.submitted_by;
                parts.push(message({
                    side: own ? 'right' : 'left', tone: own ? 'blue' : 'team', name: r.replied_by_name,
                    who: own ? 'You' : r.replied_by_name + ' · NexGen team', body: r.message, at: r.replied_at
                }));
            });
            parts.push(closingNote(t));
            thread.innerHTML = parts.join('');
            thread.scrollTop = thread.scrollHeight;

            if (t.status === 'closed') {
                slot.innerHTML = '<div class="fb-closed-note"><i class="fas fa-lock" aria-hidden="true"></i> This ticket is closed. If the problem comes back, submit a new ticket.</div>';
                return;
            }
            slot.innerHTML = '<form class="fb-composer"><div class="fb-composer-row">' +
                '<label class="fb-sr" for="fbReply">Follow-up message</label>' +
                '<textarea id="fbReply" class="fb-input" rows="1" maxlength="5000" placeholder="Add a follow-up…"></textarea>' +
                '<button type="submit" class="fb-send" aria-label="Send"><i class="fas fa-paper-plane" aria-hidden="true"></i></button>' +
                '</div></form>';
            wireComposer(slot.firstChild, function (text) {
                return A.reply(t.id, { message: text }).then(function () {
                    toast('Follow-up sent.');
                    open(t.id);
                    load();
                }, function (err) {
                    toast(errorText(err, 'Could not send your message.'), true);
                    return Promise.reject(err);
                });
            });
        }

        list.innerHTML = skeleton(4);
        load().then(function () {
            var wanted = ticketFromUrl();
            var t = wanted && tickets.filter(function (x) { return x.feedback_id === wanted || String(x.id) === wanted; })[0];
            if (t) open(t.id);
        });
    }

    // ═══ The inbox ══════════════════════════════════════════════════════════
    function inbox(root) {
        var A = api(root);
        var work = $('#fbWork', root);
        var listEl = $('#fbInboxList', root);
        var foot = $('#fbListFoot', root);
        var detail = $('#fbDetail', root);
        var viewSel = $('#fbView', root);
        var catSel = $('#fbCat', root);
        var search = $('#fbSearch', root);
        var statuses = JSON.parse($('#fbStatusChoices').textContent);
        var all = [];
        var view = 'all';
        var cat = '';
        var q = '';
        var openId = null;

        function inView(t) {
            if (view === 'unread') return !t.is_read_by_admin;
            if (view === 'critical') return t.severity === 'critical' && ACTIVE.indexOf(t.status) >= 0;
            return view === 'all' || t.status === view;
        }

        function matches(t) {
            if (!inView(t) || (cat && t.category !== cat)) return false;
            if (!q) return true;
            return [t.title, t.feedback_id, t.submitter_name, t.module_display].join(' ').toLowerCase().indexOf(q) >= 0;
        }

        // The four counts, from the same tickets the list shows.
        function renderCounts() {
            var n = { all: all.length, open: 0, critical: 0, unread: 0 };
            all.forEach(function (t) {
                if (t.status === 'open') n.open++;
                if (t.severity === 'critical' && ACTIVE.indexOf(t.status) >= 0) n.critical++;
                if (!t.is_read_by_admin) n.unread++;
            });
            root.querySelectorAll('[data-kpi]').forEach(function (el) { el.textContent = n[el.dataset.kpi]; });
            root.querySelectorAll('.fb-kpi').forEach(function (k) {
                var on = k.dataset.view === view;
                k.classList.toggle('is-active', on);
                k.setAttribute('aria-pressed', String(on));
            });
        }

        function renderList() {
            var rows = all.filter(matches);
            foot.textContent = rows.length === all.length ? plural(all.length, 'ticket') : rows.length + ' of ' + plural(all.length, 'ticket');
            if (!rows.length) {
                listEl.innerHTML = all.length
                    ? empty('fa-filter', 'Nothing matches', 'Try another view, or clear the search.')
                    : empty('fa-inbox', 'No tickets yet', 'Feedback from across NexGen lands here.');
                return;
            }
            listEl.innerHTML = rows.map(function (t) {
                var urgent = t.severity === 'high' || t.severity === 'critical';
                return '<button type="button" class="fb-row' + (t.id === openId ? ' is-active' : '') + (t.is_read_by_admin ? '' : ' is-unread') + '" data-id="' + t.id + '">' +
                    catIcon(t.category) +
                    '<span class="fb-row-main">' +
                        '<span class="fb-row-title">' + (t.is_read_by_admin ? '' : '<span class="fb-sr">Unread: </span>') + esc(t.title) + '</span>' +
                        '<span class="fb-row-meta"><span class="fb-id">' + esc(t.feedback_id) + '</span>' +
                        '<span>' + esc(t.submitter_name) + '</span><span>' + esc(when(t.submitted_at)) + '</span></span>' +
                    '</span>' +
                    '<span class="fb-row-side">' + statusPill(t) +
                        (urgent ? sevTag(t) : '') +
                        (t.reply_count ? '<span class="fb-replies"><i class="fas fa-comment" aria-hidden="true"></i> ' + t.reply_count + '<span class="fb-sr"> replies</span></span>' : '') +
                    '</span>' +
                '</button>';
            }).join('');
        }

        function setView(v) {
            view = v;
            viewSel.value = v;
            renderCounts();
            renderList();
        }

        function load() {
            return A.list().then(function (rows) {
                all = rows;
                renderCounts();
                renderList();
            }, function () {
                listEl.innerHTML = empty('fa-triangle-exclamation', 'Could not load tickets', 'Check your connection, then reload the page.');
            });
        }

        // Swap in a ticket fresh from the API (after a reply, a status change, a read).
        function remember(t) {
            for (var i = 0; i < all.length; i++) if (all[i].id === t.id) { all[i] = t; return; }
            all.unshift(t);
        }

        root.querySelectorAll('.fb-kpi').forEach(function (k) {
            k.addEventListener('click', function () { setView(k.dataset.view); });
        });
        viewSel.addEventListener('change', function () { setView(viewSel.value); });
        catSel.addEventListener('change', function () { cat = catSel.value; renderList(); });
        search.addEventListener('input', function () { q = search.value.trim().toLowerCase(); renderList(); });
        listEl.addEventListener('click', function (e) {
            var row = e.target.closest('.fb-row');
            if (row) open(Number(row.dataset.id));
        });

        function idle() {
            detail.innerHTML = empty('fa-envelope-open-text', 'Pick a ticket', 'Its description, screenshot and conversation open here.');
        }

        function back() {
            openId = null;
            work.classList.remove('is-reading');
            idle();
            renderList();
        }

        function open(id) {
            openId = id;
            renderList();
            work.classList.add('is-reading');
            detail.innerHTML = '<div class="fb-dh"><div class="fb-dh-main"><div class="fb-skel is-line"></div><div class="fb-skel is-line" style="max-width:40%"></div></div></div>' + skeleton(3);
            if (window.matchMedia('(max-width: 900px)').matches) work.scrollIntoView({ block: 'start', behavior: 'smooth' });
            return A.get(id).then(function (t) {
                remember(t);
                render(t);
                if (!t.is_read_by_admin) {
                    A.markRead(t.id).then(function () {
                        t.is_read_by_admin = true;
                        renderCounts();
                        renderList();
                    }, function () {});
                }
            }, function () {
                toast('Could not open that ticket.', true);
                back();
            });
        }

        // toEnd: after a reply, show the end of the conversation; on opening, the top (who, what, the screenshot).
        function render(t, toEnd) {
            if (t.id !== openId) return;
            var options = statuses.map(function (s) {
                return '<option value="' + esc(s[0]) + '"' + (s[0] === t.status ? ' selected' : '') + '>' + esc(s[1]) + '</option>';
            }).join('');
            var replies = (t.replies || []).map(function (r) {
                var fromUser = r.replied_by === t.submitted_by && !r.is_internal;
                return message({
                    side: fromUser ? 'left' : 'right',
                    tone: r.is_internal ? 'note' : (fromUser ? '' : 'blue'),
                    name: r.replied_by_name,
                    who: r.is_internal ? 'Internal note · ' + r.replied_by_name : r.replied_by_name + (fromUser ? '' : ' · NexGen team'),
                    body: r.message, at: r.replied_at
                });
            }).join('');

            detail.innerHTML =
                '<div class="fb-dh">' +
                    '<button type="button" class="fb-icon-btn fb-back-inbox" data-back aria-label="Back to tickets"><i class="fas fa-arrow-left" aria-hidden="true"></i></button>' +
                    '<div class="fb-dh-main">' +
                        '<div class="fb-dh-title">' + esc(t.title) + '</div>' +
                        '<div class="fb-tv-meta"><span class="fb-id">' + esc(t.feedback_id) + '</span>' + statusPill(t) + sevTag(t) +
                        '<span>' + esc(t.category_display) + '</span><span>' + esc(t.module_display) + '</span></div>' +
                    '</div>' +
                    '<label class="fb-sr" for="fbStatusSel">Status</label>' +
                    '<select id="fbStatusSel" class="fb-select fb-status-select">' + options + '</select>' +
                '</div>' +
                '<div class="fb-detail-scroll">' +
                    '<div class="fb-person">' +
                        '<span class="fb-av" aria-hidden="true">' + esc(initials(t.submitter_name)) + '</span>' +
                        '<div class="fb-person-main">' +
                            '<div class="fb-person-name">' + esc(t.submitter_name) + '</div>' +
                            '<div class="fb-person-sub"><span>' + esc(t.submitter_role_label) + '</span>' +
                            (t.submitter_email ? '<a href="mailto:' + esc(t.submitter_email) + '">' + esc(t.submitter_email) + '</a>' : '') +
                            '<span title="' + esc(stamp(t.submitted_at)) + '">' + esc(stamp(t.submitted_at)) + '</span></div>' +
                        '</div>' +
                    '</div>' +
                    '<div class="fb-section-label">Description</div>' +
                    '<div class="fb-desc">' + esc(t.description) + '</div>' +
                    (t.screenshot_url ? '<div class="fb-shot"><img src="' + esc(t.screenshot_url) + '" alt="Screenshot from ' + esc(t.submitter_name) + '" data-zoom></div>' : '') +
                    '<div class="fb-section-label">Conversation</div>' +
                    '<div class="fb-thread">' + (replies || '<p class="fb-hint" style="margin:0">No replies yet.</p>') + closingNote(t) + '</div>' +
                '</div>' +
                (t.status === 'closed'
                    ? '<div class="fb-closed-note"><span><i class="fas fa-lock" aria-hidden="true"></i> Closed. Reopen it to reply.</span>' +
                      '<button type="button" class="fb-btn fb-btn-primary" data-reopen><i class="fas fa-rotate-left" aria-hidden="true"></i> Reopen</button></div>'
                    : '<form class="fb-composer">' +
                        '<div class="fb-composer-row">' +
                            '<label class="fb-sr" for="fbReplyTa">Reply</label>' +
                            '<textarea id="fbReplyTa" class="fb-input" rows="1" maxlength="5000" placeholder="Reply to ' + esc(t.submitter_name) + '…"></textarea>' +
                            '<button type="submit" class="fb-send" aria-label="Send"><i class="fas fa-paper-plane" aria-hidden="true"></i></button>' +
                        '</div>' +
                        '<label class="fb-switch"><input type="checkbox" data-internal> Internal note, not sent to ' + esc(t.submitter_name) + '</label>' +
                      '</form>');

            var scroller = $('.fb-detail-scroll', detail);
            if (toEnd) scroller.scrollTop = scroller.scrollHeight;

            $('[data-back]', detail).addEventListener('click', back);
            $('#fbStatusSel', detail).addEventListener('change', function (e) { changeStatus(t, e.target); });
            var reopen = $('[data-reopen]', detail);
            if (reopen) reopen.addEventListener('click', function () { changeStatus(t, { value: 'open' }); });

            var composer = $('.fb-composer', detail);
            if (composer) {
                var internal = $('[data-internal]', composer);
                internal.addEventListener('change', function () {
                    composer.classList.toggle('is-note', internal.checked);
                    $('textarea', composer).placeholder = internal.checked ? 'A note for the team only…' : 'Reply to ' + t.submitter_name + '…';
                });
                wireComposer(composer, function (text) {
                    var note = internal.checked;
                    return A.reply(t.id, { message: text, is_internal: note }).then(function () {
                        toast(note ? 'Internal note saved.' : 'Reply sent to ' + t.submitter_name + '.');
                        return A.get(t.id).then(function (fresh) { remember(fresh); renderCounts(); renderList(); render(fresh, true); });
                    }, function (err) {
                        toast(errorText(err, 'Could not send the reply.'), true);
                        return Promise.reject(err);
                    });
                });
            }
        }

        // The answer is the whole ticket, so the heading, the list and the
        // reply box all follow the new status (closed hides the box, reopened brings it back).
        function changeStatus(t, select) {
            var wanted = select.value;
            A.status(t.id, wanted).then(function (fresh) {
                toast('Status set to ' + fresh.status_display + '.');
                remember(fresh);
                renderCounts();
                renderList();
                render(fresh);
            }, function (err) {
                toast(errorText(err, 'Could not change the status.'), true);
                if (select.tagName) select.value = t.status;
            });
        }

        listEl.innerHTML = skeleton(6);
        idle();
        load().then(function () {
            var wanted = ticketFromUrl();
            var t = wanted && all.filter(function (x) { return x.feedback_id === wanted || String(x.id) === wanted; })[0];
            if (t) open(t.id);
        });
        // New tickets arrive while the inbox is open; refresh while nothing is being read.
        setInterval(function () { if (!openId && !document.hidden) load(); }, 60000);
    }

    wireLightbox();
    var p = document.getElementById('fbPortal');
    if (p) portal(p);
    var i = document.getElementById('fbInbox');
    if (i) inbox(i);
})();
