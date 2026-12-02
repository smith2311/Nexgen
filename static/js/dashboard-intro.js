/* ───────────────────────────────────────────────────────────────────────────
   Dashboard intro — the post-login underwater whirlpool. It plays on the
   sign-in page after signing out too, and opens onto the login card there.

   Two stacked canvases inside #dbi:
     • water  — the deep-water backdrop, surface light rays and the glowing
                eye, redrawn whole every frame (cheap: a few gradients).
     • vortex — particles, bubbles and spiral arms. Instead of clearing, each
                frame erases a fraction of the last one (destination-out), so
                every moving thing leaves a fading streak: that is what makes
                the spin read as water rather than dots.

   Timeline (ms): 0 sink in → spin builds to TOP_SPEED_AT → OPEN_AT the
   whirlpool opens from the centre (CSS mask on .dbi) and the dashboard rises
   through it, and once it has opened OPEN_FOR ms the overlay is removed. Any click or key skips
   straight to the opening. A page loaded in a background tab waits to be seen (WAIT_HIDDEN).
   ─────────────────────────────────────────────────────────────────────────── */
(function () {
    'use strict';

    var root = document.getElementById('dbi');
    if (!root) return;

    var reduceMotion = window.matchMedia &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduceMotion) { finish(); return; }

    var waterCanvas = root.querySelector('[data-dbi-water]');
    var vortexCanvas = root.querySelector('[data-dbi-vortex]');
    var water = waterCanvas.getContext('2d');
    var vortex = vortexCanvas.getContext('2d');
    if (!water || !vortex) { finish(); return; }

    var TOP_SPEED_AT = 2300;
    var OPEN_AT = 3000;
    var OPEN_FOR = 1100;
    var WAIT_HIDDEN = 10000;   // a background tab brought into view within this still plays the intro

    var W = 0, H = 0, CX = 0, CY = 0, R = 0, DPR = 1;
    var particles = [];
    var bubbles = [];
    var rays = [];
    var start = 0;
    var last = 0;
    var openAt = OPEN_AT;
    var opening = false;
    var raf = 0;

    document.body.classList.add('dbi-active');

    // ── Setup ────────────────────────────────────────────────────────────
    function resize() {
        DPR = Math.min(window.devicePixelRatio || 1, 1.75);
        W = window.innerWidth;
        H = window.innerHeight;
        CX = W / 2;
        CY = H / 2;
        R = Math.hypot(W, H) / 2;
        [waterCanvas, vortexCanvas].forEach(function (c) {
            c.width = Math.round(W * DPR);
            c.height = Math.round(H * DPR);
        });
        water.setTransform(DPR, 0, 0, DPR, 0, 0);
        vortex.setTransform(DPR, 0, 0, DPR, 0, 0);
    }

    function rand(a, b) { return a + Math.random() * (b - a); }

    // Particle colours: Meril blue through cyan to near-white foam.
    var HUES = [
        [0, 118, 200], [0, 160, 220], [0, 181, 226],
        [95, 212, 245], [170, 236, 255], [230, 250, 255]
    ];

    function spawnParticle(p, anywhere) {
        p = p || {};
        // Bias towards the rim when respawning so the flow keeps feeding in.
        p.r = anywhere ? Math.sqrt(Math.random()) * R * 1.05 : rand(R * 0.75, R * 1.1);
        p.a = rand(0, Math.PI * 2);
        p.w = rand(0.6, 1.8);                  // line width
        p.k = rand(0.75, 1.25);                // personal speed factor
        var c = HUES[(Math.random() * HUES.length) | 0];
        p.c = c;
        p.o = rand(0.25, 0.85);                // opacity
        p.px = CX + Math.cos(p.a) * p.r;
        p.py = CY + Math.sin(p.a) * p.r * 0.86;
        return p;
    }

    function spawnBubble(b, anywhere) {
        b = b || {};
        b.r = anywhere ? rand(R * 0.2, R) : rand(R * 0.7, R * 1.05);
        b.a = rand(0, Math.PI * 2);
        b.s = rand(1.5, 5.5);                  // radius in px
        b.k = rand(0.35, 0.7);                 // bubbles lag the current
        b.wob = rand(0, Math.PI * 2);
        return b;
    }

    function build() {
        var count = Math.round(Math.min(1100, Math.max(380, (W * H) / 1500)));
        particles = [];
        for (var i = 0; i < count; i++) particles.push(spawnParticle(null, true));
        bubbles = [];
        var bc = Math.round(count / 22);
        for (var j = 0; j < bc; j++) bubbles.push(spawnBubble(null, true));
        rays = [];
        for (var k = 0; k < 7; k++) {
            rays.push({
                x: rand(-0.1, 1.1),
                w: rand(0.04, 0.14),
                tilt: rand(-0.35, 0.35),
                o: rand(0.05, 0.13),
                ph: rand(0, Math.PI * 2),
                sp: rand(0.25, 0.6)
            });
        }
    }

    // ── Easing ───────────────────────────────────────────────────────────
    function clamp01(x) { return x < 0 ? 0 : x > 1 ? 1 : x; }
    function easeInOutCubic(x) { return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; }
    function easeInCubic(x) { return x * x * x; }

    // ── Drawing ──────────────────────────────────────────────────────────
    function drawWater(t, spin) {
        var g = water.createRadialGradient(CX, CY * 0.8, 0, CX, CY, R * 1.1);
        g.addColorStop(0, '#0a5a96');
        g.addColorStop(0.35, '#043a68');
        g.addColorStop(0.75, '#021d38');
        g.addColorStop(1, '#010a16');
        water.globalCompositeOperation = 'source-over';
        water.fillStyle = g;
        water.fillRect(0, 0, W, H);

        // Light from the surface, swaying.
        water.globalCompositeOperation = 'lighter';
        var ts = t / 1000;
        for (var i = 0; i < rays.length; i++) {
            var ray = rays[i];
            var sway = Math.sin(ts * ray.sp + ray.ph) * 0.06;
            var x0 = (ray.x + sway) * W;
            var half = ray.w * W * 0.5;
            var dx = (ray.tilt + sway) * H;
            var lg = water.createLinearGradient(0, 0, 0, H * 0.9);
            var o = ray.o * (0.7 + 0.3 * Math.sin(ts * 1.7 + ray.ph));
            lg.addColorStop(0, 'rgba(150, 225, 255,' + o + ')');
            lg.addColorStop(1, 'rgba(150, 225, 255, 0)');
            water.fillStyle = lg;
            water.beginPath();
            water.moveTo(x0 - half * 0.4, 0);
            water.lineTo(x0 + half * 0.4, 0);
            water.lineTo(x0 + dx + half, H * 0.9);
            water.lineTo(x0 + dx - half, H * 0.9);
            water.closePath();
            water.fill();
        }

        // The eye: a bright ring around a dark throat, tightening with the spin.
        var eye = R * (0.16 - 0.06 * spin);
        var ring = water.createRadialGradient(CX, CY, eye * 0.2, CX, CY, eye * 3.2);
        ring.addColorStop(0, 'rgba(0, 0, 0, 0)');
        ring.addColorStop(0.28, 'rgba(0, 181, 226,' + (0.10 + 0.25 * spin) + ')');
        ring.addColorStop(0.45, 'rgba(120, 225, 255,' + (0.05 + 0.12 * spin) + ')');
        ring.addColorStop(1, 'rgba(0, 0, 0, 0)');
        water.fillStyle = ring;
        water.fillRect(0, 0, W, H);

        water.globalCompositeOperation = 'source-over';
        var throat = water.createRadialGradient(CX, CY, 0, CX, CY, eye);
        throat.addColorStop(0, 'rgba(1, 8, 18,' + (0.55 + 0.35 * spin) + ')');
        throat.addColorStop(1, 'rgba(1, 8, 18, 0)');
        water.fillStyle = throat;
        water.fillRect(CX - eye, CY - eye, eye * 2, eye * 2);

        // Vignette.
        var v = water.createRadialGradient(CX, CY, R * 0.55, CX, CY, R * 1.05);
        v.addColorStop(0, 'rgba(0, 0, 0, 0)');
        v.addColorStop(1, 'rgba(0, 4, 10, 0.65)');
        water.fillStyle = v;
        water.fillRect(0, 0, W, H);
    }

    function drawSpiralArms(t, spin, alpha) {
        var arms = 4;
        var rot = t * 0.0011 * (0.4 + spin * 2.2);
        vortex.lineCap = 'round';
        for (var a = 0; a < arms; a++) {
            var off = rot + (a / arms) * Math.PI * 2;
            vortex.beginPath();
            for (var s = 0; s <= 60; s++) {
                var u = s / 60;
                // Logarithmic spiral, flattened a little for perspective.
                var rr = R * 0.05 * Math.exp(u * 3.1);
                var th = off + u * Math.PI * 2.6;
                var x = CX + Math.cos(th) * rr;
                var y = CY + Math.sin(th) * rr * 0.86;
                if (s === 0) vortex.moveTo(x, y); else vortex.lineTo(x, y);
            }
            vortex.strokeStyle = 'rgba(140, 225, 255,' + (0.05 * alpha) + ')';
            vortex.lineWidth = 10 + spin * 14;
            vortex.stroke();
            vortex.strokeStyle = 'rgba(210, 245, 255,' + (0.09 * alpha) + ')';
            vortex.lineWidth = 1.2;
            vortex.stroke();
        }
    }

    function step(now) {
        if (!start) { start = now; last = now; }
        var t = now - start;
        var dt = Math.min(48, now - last) / 16.667;   // frames at 60 fps
        last = now;

        if (!opening && t >= openAt) beginOpening();

        // Spin builds from a lazy drift to a full whirlpool.
        var spin = easeInOutCubic(clamp01(t / TOP_SPEED_AT));
        var openT = opening ? clamp01((t - openAt) / OPEN_FOR) : 0;
        var fling = easeInCubic(openT);

        drawWater(t, spin);

        // Fade last frame's strokes rather than clearing: the trails.
        vortex.globalCompositeOperation = 'destination-out';
        vortex.fillStyle = 'rgba(0, 0, 0,' + (0.16 + 0.1 * (1 - spin)) + ')';
        vortex.fillRect(0, 0, W, H);
        vortex.globalCompositeOperation = 'lighter';

        drawSpiralArms(t, spin, 1 - openT);

        var omega = 0.004 + spin * 0.022;       // base angular speed
        var inflow = 0.25 + spin * 2.4;          // px/frame drawn inward
        var i, p;
        for (i = 0; i < particles.length; i++) {
            p = particles[i];
            // Inner water turns faster — roughly conserved angular momentum.
            var near = 1 + (R * 0.22) / (p.r + 24);
            p.a += omega * near * p.k * dt;
            if (opening) {
                p.r += (6 + p.r * 0.06) * fling * dt;   // thrown out as it opens
            } else {
                p.r -= inflow * near * 0.5 * p.k * dt;
            }
            if (p.r < R * 0.035 || p.r > R * 1.2) {
                if (opening) { p.o *= 0.9; }
                else { spawnParticle(p, false); continue; }
            }
            var x = CX + Math.cos(p.a) * p.r;
            var y = CY + Math.sin(p.a) * p.r * 0.86;
            var depth = clamp01(1 - p.r / R);      // brighter near the eye...
            var throat = clamp01((p.r - R * 0.04) / (R * 0.14)); // ...then swallowed by it
            var o = p.o * (0.35 + 0.65 * depth) * throat * (0.4 + 0.6 * spin) * (1 - openT * 0.8);
            vortex.strokeStyle = 'rgba(' + p.c[0] + ',' + p.c[1] + ',' + p.c[2] + ',' + o + ')';
            vortex.lineWidth = p.w * (0.8 + depth * 0.8);
            vortex.beginPath();
            vortex.moveTo(p.px, p.py);
            vortex.lineTo(x, y);
            vortex.stroke();
            p.px = x;
            p.py = y;
        }

        // Bubbles: glassy rings that wobble as the current drags them round.
        // Drawn on the water canvas, which is repainted every frame, so they
        // stay crisp instead of smearing into chains like the streaks do.
        water.globalCompositeOperation = 'source-over';
        for (i = 0; i < bubbles.length; i++) {
            var b = bubbles[i];
            var bn = 1 + (R * 0.22) / (b.r + 24);
            b.a += omega * bn * b.k * dt;
            b.wob += 0.08 * dt;
            if (opening) {
                b.r += (4 + b.r * 0.05) * fling * dt;
            } else {
                b.r -= inflow * bn * 0.35 * b.k * dt;
                if (b.r < R * 0.05) { spawnBubble(b, false); }
            }
            var bx = CX + Math.cos(b.a) * b.r + Math.sin(b.wob) * 2.5;
            var by = CY + Math.sin(b.a) * b.r * 0.86 - Math.cos(b.wob) * 1.5;
            var shrink = clamp01(b.r / (R * 0.4));
            var size = b.s * (0.45 + 0.55 * shrink);
            var ba = (0.25 + 0.45 * spin) * (1 - openT);
            water.strokeStyle = 'rgba(200, 245, 255,' + ba + ')';
            water.lineWidth = 0.9;
            water.beginPath();
            water.arc(bx, by, size, 0, Math.PI * 2);
            water.stroke();
            water.fillStyle = 'rgba(255, 255, 255,' + (ba * 0.9) + ')';
            water.beginPath();
            water.arc(bx - size * 0.35, by - size * 0.35, size * 0.28, 0, Math.PI * 2);
            water.fill();
        }

        if (opening) {
            // The hole races out from the centre past the corners.
            var hole = -90 + easeInOutCubic(openT) * (R + 210);   // from fully solid (-feather, as in the CSS)
            root.style.setProperty('--dbi-hole', hole.toFixed(1) + 'px');
        }

        if (t >= openAt + OPEN_FOR) { finish(); return; }
        raf = requestAnimationFrame(step);
    }

    function beginOpening() {
        if (opening) return;
        opening = true;
        root.classList.add('is-opening');
        document.body.classList.add('dbi-revealing');
    }

    function skip() {
        if (opening || !start) return;
        // Jump to the opening from wherever we are.
        openAt = performance.now() - start;
    }

    function finish() {
        cancelAnimationFrame(raf);
        window.removeEventListener('resize', onResize);
        document.removeEventListener('keydown', skip);
        document.body.classList.add('dbi-revealing');
        if (root && root.parentNode) root.parentNode.removeChild(root);
        // Let the dashboard's own rise transition finish before tidying up.
        setTimeout(function () {
            document.body.classList.remove('dbi-active', 'dbi-revealing');
        }, 1200);
    }

    var resizeTimer = 0;
    function onResize() {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(function () { resize(); build(); }, 120);
    }

    function play() {
        root.classList.add('is-surfacing');
        raf = requestAnimationFrame(step);
    }

    resize();
    build();
    root.addEventListener('click', skip);
    document.addEventListener('keydown', skip);
    window.addEventListener('resize', onResize);

    // The sign-in may land here in a background tab — say the user switched away while Zoho finished.
    // Don't play to nobody: wait for the tab to come into view, and play then if that's within
    // WAIT_HIDDEN; any later and the moment has passed, so the dashboard just shows.
    if (document.hidden) {
        var loadedAt = performance.now();
        var onVisible = function () {
            if (document.hidden) return;
            document.removeEventListener('visibilitychange', onVisible);
            if (performance.now() - loadedAt <= WAIT_HIDDEN) play(); else finish();
        };
        document.addEventListener('visibilitychange', onVisible);
    } else {
        play();
    }
})();
