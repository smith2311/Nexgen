/* ───────────────────────────────────────────────────────────────────────────
   Dashboard backdrop — slow ribbons of light in deep water.

   Two ribbons cross the page, each a fan of fine lines that share one
   undulating centre path and spread apart and together along it, so the
   band twists like silk in a current. The soft glows drifting behind them
   are plain CSS (.bd-glow), animated by the compositor, not drawn here.
   Everything moves slowly enough to read as atmosphere, never as motion
   competing with the cards.

   Kept light on purpose: 30 fps at 1x resolution, flat-colour strokes (the
   edge fade is a CSS mask), and each ribbon drawn in three strokes. If a machine still averages over 8 ms a frame, the animation
   stops and leaves a still frame.

   The ribbons lean a few pixels toward the cursor (parallax only). Stops
   while the tab is hidden; reduced motion gets a single still frame.
   ─────────────────────────────────────────────────────────────────────────── */
(function () {
    'use strict';

    var root = document.getElementById('bd');
    var canvas = document.getElementById('bd-canvas');
    if (!root || !canvas) return;

    document.body.classList.add('bd-on');

    var ctx = canvas.getContext('2d');
    if (!ctx) return;

    var reduceMotion = window.matchMedia &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    var W = 0, H = 0, DPR = 1;
    var raf = 0, t0 = 0;
    var px = 0, py = 0, tpx = 0, tpy = 0;      // parallax, eased

    // y: centre height (fraction of H); amp: swell; lines: strands in the fan;
    // spread: how far the fan opens (px); speed: drift; tint: strand colour.
    var RIBBONS = [
        { y: 0.34, amp: 0.10, lines: 26, spread: 70, speed: 0.045, phase: 0.0,
          tint: [95, 212, 245], alpha: 0.16, depth: 1.0 },
        { y: 0.70, amp: 0.08, lines: 20, spread: 56, speed: -0.032, phase: 2.4,
          tint: [0, 160, 220], alpha: 0.13, depth: 0.6 }
    ];

    var FRAME_MS = 1000 / 30;                 // the motion is slow: 30 fps is plenty
    var BANDS = 3;                            // strands stroked per ribbon, grouped by brightness

    function resize() {
        // 1x is enough: the glows are soft and the strands are 1px lines.
        DPR = 1;
        W = window.innerWidth;
        H = window.innerHeight;
        canvas.width = W;
        canvas.height = H;
        ctx.setTransform(DPR, 0, 0, DPR, 0, 0);

        // Everything that only depends on the viewport size is built here,
        // once, rather than every frame.
        RIBBONS.forEach(function (rb) {
            // A flat colour: the fade at the left and right edges is a CSS
            // mask on the canvas, done by the compositor rather than per pixel.
            rb.color = 'rgb(' + rb.tint.join(',') + ')';
            rb.steps = Math.max(32, Math.round(W / 30));
            rb.xs = new Float32Array(rb.steps + 1);
            rb.cy = new Float32Array(rb.steps + 1);
            rb.op = new Float32Array(rb.steps + 1);
        });
    }

    function drawRibbon(rb, t) {
        var steps = rb.steps;
        var baseY = rb.y * H + py * rb.depth;
        var amp = rb.amp * H;
        var tt = t * rb.speed;
        var s, u, k;

        // The shared centre path and how open the fan is, computed once and
        // reused by every strand.
        for (s = 0; s <= steps; s++) {
            u = s / steps;
            k = u * Math.PI * 2;
            rb.xs[s] = u * (W + 80) - 40 + px * rb.depth;
            rb.cy[s] = baseY +
                Math.sin(k * 1.1 + tt * 6.0 + rb.phase) * amp +
                Math.sin(k * 2.3 - tt * 4.2 + rb.phase * 1.7) * amp * 0.35;
            // The fan opens and closes along the ribbon — the twist.
            rb.op[s] = (Math.sin(k * 1.6 + tt * 5.0 + rb.phase) * 0.75 + 0.25) * rb.spread;
        }

        ctx.strokeStyle = rb.color;
        ctx.lineWidth = 1;

        // Strands near the middle of the fan are brighter; strands of similar
        // brightness share one stroke, so a ribbon costs BANDS strokes.
        for (var band = 0; band < BANDS; band++) {
            var mid = (band + 0.5) / BANDS * 0.5;      // the band's typical |f|
            ctx.globalAlpha = rb.alpha * (1 - mid * 1.3) + 0.02;
            ctx.beginPath();
            for (var l = 0; l < rb.lines; l++) {
                var f = l / (rb.lines - 1) - 0.5;      // -0.5 … 0.5 across the fan
                if (Math.min(BANDS - 1, Math.floor(Math.abs(f) * 2 * BANDS)) !== band) continue;
                var x0 = rb.xs[0], y0 = rb.cy[0] + f * rb.op[0];
                ctx.moveTo(x0, y0);
                // Curve through the midpoints so fewer steps still read smooth.
                for (s = 1; s < steps; s++) {
                    var x1 = rb.xs[s], y1 = rb.cy[s] + f * rb.op[s];
                    var x2 = rb.xs[s + 1], y2 = rb.cy[s + 1] + f * rb.op[s + 1];
                    ctx.quadraticCurveTo(x1, y1, (x1 + x2) / 2, (y1 + y2) / 2);
                }
                ctx.lineTo(rb.xs[steps], rb.cy[steps] + f * rb.op[steps]);
            }
            ctx.stroke();
        }
        ctx.globalAlpha = 1;
    }

    function draw(t) {
        ctx.clearRect(0, 0, W, H);
        for (var i = 0; i < RIBBONS.length; i++) drawRibbon(RIBBONS[i], t);
    }

    var lastDraw = 0, drawCost = 0, drawn = 0, tooSlow = false;

    function frame(now) {
        raf = requestAnimationFrame(frame);
        if (now - lastDraw < FRAME_MS - 1) return;
        lastDraw = now;
        if (!t0) t0 = now;
        px += (tpx - px) * 0.08;
        py += (tpy - py) * 0.08;

        var c0 = performance.now();
        draw((now - t0) / 1000);
        drawCost += performance.now() - c0;

        // A machine that can't draw this cheaply keeps a still frame instead.
        if (++drawn === 60) {
            if (drawCost / drawn > 8) { tooSlow = true; stop(); }
            drawn = 0;
            drawCost = 0;
        }
    }

    function start() { if (!raf && !tooSlow) raf = requestAnimationFrame(frame); }
    function stop() { cancelAnimationFrame(raf); raf = 0; }

    resize();

    if (reduceMotion) {
        draw(0);
        window.addEventListener('resize', function () { resize(); draw(0); });
        return;
    }

    var resizeTimer = 0;
    window.addEventListener('resize', function () {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(resize, 150);
    });
    window.addEventListener('pointermove', function (e) {
        tpx = (e.clientX / W - 0.5) * 24;
        tpy = (e.clientY / H - 0.5) * 18;
    }, { passive: true });
    document.addEventListener('visibilitychange', function () {
        if (document.hidden) stop(); else start();
    });
    start();
})();
