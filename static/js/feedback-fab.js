/* ───────────────────────────────────────────────────────────────────────────
   The floating Feedback button steps aside (feedback-fab.css).

   Whenever a button, link or form field lies under the spot where the button
   sits, the button docks: it slides into a small tab at the screen edge. It
   comes back out on hover or keyboard focus. On a touch screen the first tap
   on the tab brings it out and the second opens the feedback page.

   The check hit-tests a grid of points over the button's home spot: where
   it is drawn, less its docking slide, so docking never undoes itself. That
   is wherever the page has put it (VendorLink moves it clear of its drawer
   with a transform; docking uses the separate translate property). It runs at most once a frame, after scrolling (any scroll
   box), resizing, DOM changes and finished transitions, and once a second
   as a safety net. That covers pinned bars and pop-ups too, so no app needs
   to know the button exists.
   ─────────────────────────────────────────────────────────────────────────── */
(function () {
    'use strict';

    var fab = document.querySelector('body > .fb-float-btn');
    if (!fab) return;

    var path = window.location.pathname;
    if (path.indexOf('/feedback') === 0 || path.indexOf('/product_scanning/feedback') === 0) {
        document.body.classList.add('page-feedback');
        return;
    }
    document.body.classList.add('has-fb-float');

    // Things a person clicks or types into. Not [onclick]: whole clickable
    // cards (the dashboard's app tiles) would keep it docked over every card.
    var CONTROL = 'a[href], button, input:not([type="hidden"]), select, textarea, summary, label[for],' +
        ' [role="button"], [role="link"], [role="tab"], [role="checkbox"], [role="switch"], [contenteditable="true"]';
    // Bigger than this is a container that happens to be a link, not a control.
    var MAX_W = 640, MAX_H = 240;
    var PEEK_MS = 4000;
    var SLIVER = 18;  // px of the docked button left showing at the screen edge

    // Where the button is drawn, less the docking slide (its current, possibly
    // mid-transition, translate, which is always in px).
    function homeRect() {
        var r = fab.getBoundingClientRect();
        var t = (getComputedStyle(fab).translate || 'none').split(' ');
        var dx = parseFloat(t[0]) || 0, dy = parseFloat(t[1]) || 0;
        return { left: r.left - dx, top: r.top - dy, right: r.right - dx, bottom: r.bottom - dy };
    }

    function controlAt(x, y) {
        var stack = document.elementsFromPoint(x, y);
        for (var i = 0; i < stack.length; i++) {
            var el = stack[i];
            if (el === fab || fab.contains(el)) continue;
            // The topmost thing under the button decides.
            var ctrl = el.closest(CONTROL);
            if (!ctrl || ctrl === fab) return false;
            var r = ctrl.getBoundingClientRect();
            return r.width <= MAX_W && r.height <= MAX_H;
        }
        return false;
    }

    function covered(r) {
        if (r.right - r.left < 1) return false;  // not shown (an app or print hides it)
        var vw = document.documentElement.clientWidth;
        var vh = document.documentElement.clientHeight;
        // A 5 × 3 grid, 3px in from the edges: no control wider than ~30px slips between the points.
        for (var row = 0; row < 3; row++) {
            var y = r.top + 3 + (r.bottom - r.top - 6) * row / 2;
            for (var col = 0; col < 5; col++) {
                var x = r.left + 3 + (r.right - r.left - 6) * col / 4;
                if (x < 0 || y < 0 || x >= vw || y >= vh) continue;
                if (controlAt(x, y)) return true;
            }
        }
        return false;
    }

    var queued = false;
    function check() {
        queued = false;
        if (document.hidden) return;
        var home = homeRect();
        var dock = covered(home);
        if (dock) {
            // Slide right until only SLIVER px show at the screen edge.
            var vw = document.documentElement.clientWidth;
            fab.style.setProperty('--fab-dock', Math.max(0, Math.round(vw - home.left - SLIVER)) + 'px');
        }
        if (dock !== fab.classList.contains('is-docked')) {
            fab.classList.toggle('is-docked', dock);
            if (!dock) fab.classList.remove('is-peeking');
        }
    }
    function queue() {
        if (queued) return;
        queued = true;
        requestAnimationFrame(check);
    }

    // Touch has no hover: the first tap on the tab brings the button out, the second opens feedback.
    var lastPointer = 'mouse', peekTimer = 0;
    fab.addEventListener('pointerdown', function (e) { lastPointer = e.pointerType || 'mouse'; });
    fab.addEventListener('click', function (e) {
        if (!fab.classList.contains('is-docked') || fab.classList.contains('is-peeking')) return;
        if (lastPointer !== 'touch' && lastPointer !== 'pen') return;
        e.preventDefault();
        fab.classList.add('is-peeking');
        clearTimeout(peekTimer);
        peekTimer = setTimeout(function () { fab.classList.remove('is-peeking'); }, PEEK_MS);
    });

    document.addEventListener('scroll', queue, { capture: true, passive: true });
    window.addEventListener('resize', queue);
    document.addEventListener('transitionend', queue, true);
    document.addEventListener('animationend', queue, true);
    document.addEventListener('visibilitychange', queue);
    // The button's own class flips are not news; anything else changing may move something under it.
    new MutationObserver(function (records) {
        for (var i = 0; i < records.length; i++) {
            if (records[i].target !== fab) { queue(); return; }
        }
    }).observe(document.body, {
        childList: true, subtree: true, attributes: true,
        attributeFilter: ['class', 'style', 'hidden', 'open']
    });
    setInterval(queue, 1000);
    queue();
})();
