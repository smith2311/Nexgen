/* ───────────────────────────────────────────────────────────────────────────
   Sign-in illustration (templates/main/_login_stage.html, main/login.html).

   NexGen's story, without words: four areas of Meril's work (stock scanning,
   shipping, finance, approvals) each send their work along a path into the
   NexGen platform, which pulses as it takes each one in and sends the
   result on to a live dashboard: its bars and line move, and a tick pops as
   the work completes. Each area also has a small life of its own: a scanner
   beam, a truck on the road, an invoice being checked, an approval.

   Plain SVG moved from one requestAnimationFrame loop: no library, nothing
   fetched. It stops when the picture is scrolled out of view or the tab is
   hidden, and the "Pause animation" button stops it for good (remembered for
   the next visit). People who ask their device for reduced motion get a
   still picture.
   ─────────────────────────────────────────────────────────────────────────── */
(function () {
    'use strict';

    var svg = document.getElementById('nxStage');
    if (!svg || !svg.querySelector) return;
    var NS = 'http://www.w3.org/2000/svg';
    var COLORS = ['#5fd4f5', '#4aa8ff', '#a08cff', '#3fd3b6'];
    var KEY = 'nexgen-login-motion';

    function $(sel) { return svg.querySelector(sel); }
    function all(sel) { return Array.prototype.slice.call(svg.querySelectorAll(sel)); }
    function rand(a, b) { return a + Math.random() * (b - a); }
    function ease(t) { return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2; }

    var srcs = all('.nx-src');
    var base = srcs.map(function (g) { return [+g.getAttribute('data-x'), +g.getAttribute('data-y')]; });
    var inPaths = all('.nx-in'), outPath = $('.nx-out');
    var flows = all('.nx-flow');
    var beam = $('.nx-beam'), beamGlow = $('.nx-beam-glow'), road = $('.nx-road'), truck = $('.nx-truck');
    var docCheck = $('.nx-doc-check'), ring = $('.nx-ring');
    var glow = $('.nx-core-glow'), dot = $('.nx-core-dot'), coreBeam = $('.nx-core-beam');
    var orbitDots = all('.nx-orbit-dot');
    var bars = all('.nx-bar'), line = $('.nx-line'), area = $('.nx-area'), done = $('.nx-done');
    var layer = $('.nx-packets');
    if (!outPath || !layer || inPaths.length !== srcs.length) return;

    var inLen = inPaths.map(function (p) { return p.getTotalLength(); });
    var outLen = outPath.getTotalLength();

    // ── State ────────────────────────────────────────────────────────────
    var t = 0, last = 0, raf = 0;
    var packets = [];                                  // {g, path, len, t, dur, out, color}
    var born = [];                                     // new this frame: joined to packets at the next step
    var nextAt = srcs.map(function (s, i) { return 0.4 + i * 0.9; });
    var pulse = 0, pop = 0, popT = 0;
    var heights = bars.map(function (b) { return +b.getAttribute('height'); });
    var targets = heights.slice();
    var series = [124, 112, 118, 100, 106];           // the line's y values, left to right
    var BAR_FOOT = 202, BAR_MAX = 58, LINE_X = [536, 573, 610, 647, 684];

    function packet(path, len, color, out) {
        var g = document.createElementNS(NS, 'g');
        var halo = document.createElementNS(NS, 'circle');
        halo.setAttribute('r', '9');
        halo.setAttribute('fill', color);
        halo.setAttribute('fill-opacity', '0.22');
        var core = document.createElementNS(NS, 'circle');
        core.setAttribute('r', '3.6');
        core.setAttribute('fill', '#ffffff');
        core.setAttribute('stroke', color);
        core.setAttribute('stroke-width', '1.6');
        g.appendChild(halo);
        g.appendChild(core);
        g.setAttribute('opacity', '0');
        layer.appendChild(g);
        var p = { g: g, path: path, len: len, t: 0, dur: out ? rand(1.3, 1.7) : rand(2.1, 2.8), out: out, color: color };
        born.push(p);
        return p;
    }

    // A piece of work reaches the dashboard: the numbers move, and a tick pops
    function landed() {
        targets = targets.map(function () { return rand(0.3, 1) * BAR_MAX; });
        series.shift();
        series.push(rand(96, 130));
        pop = 1;
        popT = 0;
    }

    function drawLine() {
        var pts = series.map(function (y, i) { return LINE_X[i] + ',' + y.toFixed(1); }).join(' ');
        line.setAttribute('points', pts);
        if (area) area.setAttribute('points', pts + ' 684,134 536,134');
    }

    // ── One frame ────────────────────────────────────────────────────────
    function step(dt) {
        t += dt;
        if (born.length) { packets = packets.concat(born); born = []; }

        // The areas float gently, each in its own time
        srcs.forEach(function (g, i) {
            g.setAttribute('transform', 'translate(' + base[i][0] + ' ' + (base[i][1] + Math.sin(t * 1.1 + i * 1.7) * 3).toFixed(2) + ')');
        });
        // Work flowing along the paths
        flows.forEach(function (f) { f.style.strokeDashoffset = (-(t * 16) % 1000).toFixed(1); });

        // Scanning: a beam sweeping the barcode
        var by = (18 + (0.5 + 0.5 * Math.sin(t * 2.4)) * 20).toFixed(1);
        [beam, beamGlow].forEach(function (l) { if (l) { l.setAttribute('y1', by); l.setAttribute('y2', by); } });
        // Shipping: the road running under a gently rocking truck
        if (road) road.style.strokeDashoffset = (-(t * 22) % 9).toFixed(1);
        if (truck) truck.setAttribute('transform', 'translate(0 ' + (Math.sin(t * 9) * 0.5).toFixed(2) + ')');
        // Finance: the invoice's tick drawn again every few seconds
        if (docCheck) {
            var c = (t % 3.2) / 3.2;
            docCheck.style.strokeDashoffset = (c < 0.35 ? 1 - ease(c / 0.35) : 0).toFixed(3);
        }
        // Approvals: a ring spreading from the tick
        if (ring) {
            var r = (t % 2.4) / 2.4;
            ring.setAttribute('r', (7 + r * 9).toFixed(2));
            ring.setAttribute('stroke-opacity', (0.8 * (1 - r)).toFixed(3));
        }

        // New work leaves each area now and then
        srcs.forEach(function (s, i) {
            if (t >= nextAt[i]) {
                packet(inPaths[i], inLen[i], COLORS[i], false);
                nextAt[i] = t + rand(2.6, 4.4);
            }
        });
        // Packets travel; into the core, then on to the dashboard
        packets = packets.filter(function (p) {
            p.t += dt / p.dur;
            if (p.t >= 1) {
                layer.removeChild(p.g);
                if (p.out) landed();
                else { pulse = 1; packet(outPath, outLen, p.color, true); }
                return false;
            }
            var pt = p.path.getPointAtLength(p.len * ease(p.t));
            var fade = Math.min(1, p.t * 8, (1 - p.t) * 8);
            p.g.setAttribute('transform', 'translate(' + pt.x.toFixed(1) + ' ' + pt.y.toFixed(1) + ')');
            p.g.setAttribute('opacity', fade.toFixed(2));
            return true;
        });

        // The core: a steady glow, brighter as work arrives
        pulse *= Math.exp(-dt * 2.6);
        if (glow) glow.setAttribute('opacity', (0.75 + 0.15 * Math.sin(t * 1.6) + 0.35 * pulse).toFixed(3));
        if (dot) dot.setAttribute('r', (4.5 + 2.5 * pulse).toFixed(2));
        if (coreBeam) coreBeam.setAttribute('opacity', (0.28 + 0.12 * Math.sin(t * 1.3) + 0.5 * pulse).toFixed(3));
        orbitDots.forEach(function (d, i) {
            var a = t * 0.7 + i * 2.094;
            var x = 360 + Math.cos(a) * 92, y = 166 + Math.sin(a) * 28;
            d.setAttribute('cx', x.toFixed(1));
            d.setAttribute('cy', y.toFixed(1));
            d.setAttribute('opacity', (Math.sin(a) > 0 ? 1 : 0.35).toFixed(2));   // dimmer behind the core
        });

        // The dashboard: bars ease to their new values, the line follows
        bars.forEach(function (b, i) {
            heights[i] += (targets[i] - heights[i]) * Math.min(1, dt * 3.5);
            b.setAttribute('y', (BAR_FOOT - heights[i]).toFixed(1));
            b.setAttribute('height', heights[i].toFixed(1));
        });
        drawLine();
        if (done) {
            popT += dt;
            pop *= Math.exp(-dt * 3);
            var s = 1 + 0.35 * pop * Math.cos(popT * 9);
            done.setAttribute('transform', 'translate(696 66) scale(' + s.toFixed(3) + ') translate(-696 -66)');
        }
    }

    // ── Running, pausing, and the still picture ──────────────────────────
    var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var paused = reduce, onScreen = true;
    try { if (localStorage.getItem(KEY) === 'off') paused = true; } catch (e) { /* storage blocked: just play */ }

    function frame(now) {
        raf = 0;
        var dt = last ? Math.min(0.1, (now - last) / 1000) : 0;
        last = now;
        step(dt);
        if (!paused && onScreen && !document.hidden) raf = requestAnimationFrame(frame);
    }
    function play() {
        if (raf || paused || !onScreen || document.hidden) return;
        last = 0;
        raf = requestAnimationFrame(frame);
    }
    function halt() {
        if (raf) cancelAnimationFrame(raf);
        raf = 0;
    }

    // The button: Pause / Play, remembered for next time
    var btn = document.getElementById('nxPause');
    function label() {
        if (!btn) return;
        btn.setAttribute('aria-pressed', paused ? 'true' : 'false');
        var text = btn.querySelector('.nx-pause-text');
        if (text) text.textContent = paused ? 'Play animation' : 'Pause animation';
        btn.classList.toggle('is-paused', paused);
    }
    if (btn) {
        btn.hidden = false;
        btn.addEventListener('click', function () {
            paused = !paused;
            try { localStorage.setItem(KEY, paused ? 'off' : 'on'); } catch (e) { /* not remembered */ }
            label();
            // The honeycomb behind the page (login-field.js) pauses with the picture
            document.dispatchEvent(new CustomEvent('nx-motion', { detail: { paused: paused } }));
            if (paused) halt(); else play();
        });
        label();
    }

    // Out of view (scrolled away on a phone), or a hidden tab: no frames
    if (window.IntersectionObserver) {
        new IntersectionObserver(function (entries) {
            onScreen = entries[0].isIntersecting;
            if (onScreen) play(); else halt();
        }).observe(svg);
    }
    document.addEventListener('visibilitychange', function () { if (document.hidden) halt(); else play(); });

    // The still picture (and the first frame): a moment with work in flight, so it reads without motion
    t = 2.6;
    nextAt = nextAt.map(function (x, i) { return t + 0.5 + i * 0.9; });
    [[inPaths[0], inLen[0], COLORS[0], false, 0.55], [inPaths[2], inLen[2], COLORS[2], false, 0.3],
     [outPath, outLen, COLORS[1], true, 0.5]].forEach(function (a) {
        packet(a[0], a[1], a[2], a[3]).t = a[4];
    });
    step(0);
    play();
})();
