/* ───────────────────────────────────────────────────────────────────────────
   Sign-in page: the honeycomb that answers the pointer (main/login.html).

   A faint honeycomb lies across the page, the shape of the NexGen core in the
   illustration. Under the mouse its cells light up in a deep Meril blue, a fading
   trail follows the pointer, and a click or a tap sends a ripple out across
   it. Left alone, now and then a cell flickers, like data ticking over. On a
   touch screen, with no pointer to follow, a ripple rises from somewhere
   every few seconds instead.

   One full-screen WebGL 1 shader draws all of it: the honeycomb is worked out
   per pixel, so there is no geometry to build, and nothing is fetched. The
   plain CSS grid underneath (body::before) is what shows without WebGL, on a
   machine that can't keep up, when the device asks for reduced motion, or
   while the canvas fades in. "Pause animation" freezes it with the picture.
   ?fx=on skips the hardware and speed checks (for headless screenshots).
   ─────────────────────────────────────────────────────────────────────────── */
(function () {
    'use strict';

    var canvas = document.getElementById('nxField');
    if (!canvas) return;
    var forced = new URLSearchParams(window.location.search).get('fx') === 'on';
    if (!forced && window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

    var gl = null;
    try {
        gl = canvas.getContext('webgl', {
            alpha: true, premultipliedAlpha: true, antialias: false, depth: false, stencil: false,
            preserveDrawingBuffer: false, powerPreference: 'low-power', failIfMajorPerformanceCaveat: !forced
        });
    } catch (e) { gl = null; }
    if (!gl) return;

    var TRAIL = 10, RIPPLES = 4, CELL = 34;     // cell: px from one hexagon's centre to the next, across
    var root = document.documentElement;

    var VS = 'attribute vec2 aPos; void main(){ gl_Position = vec4(aPos, 0.0, 1.0); }';
    var FS = [
        '#ifdef GL_FRAGMENT_PRECISION_HIGH\nprecision highp float;\n#else\nprecision mediump float;\n#endif',
        'uniform vec2 uRes; uniform vec2 uDev; uniform float uTime; uniform float uCell;',
        'uniform vec3 uMouse;',                                     // x, y, how strongly it lights (0 when away)
        'uniform vec3 uTrail[' + TRAIL + '];',                        // x, y, weight
        'uniform vec4 uRipple[' + RIPPLES + '];',                     // x, y, age in seconds, 1 if live
        'float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }',
        // Distance from a hexagon's centre: 0.5 on its edge
        'float hexDist(vec2 p){ p = abs(p); return max(dot(p, vec2(0.5, 0.8660254)), p.x); }',
        'void main(){',
        '  vec2 p = vec2(gl_FragCoord.x, uDev.y - gl_FragCoord.y) * (uRes / uDev);',
        '  vec2 uv = p / uCell;',
        '  vec2 r = vec2(1.0, 1.7320508), h = r * 0.5;',
        '  vec2 a = mod(uv, r) - h, b = mod(uv - h, r) - h;',
        '  vec2 gv = dot(a, a) < dot(b, b) ? a : b;',               // this pixel, from its cell's centre
        '  vec2 id = uv - gv;',                                     // the cell's centre, in cells
        '  vec2 c = id * uCell;',                                   // ... in pixels
        '  float e = hexDist(gv);',
        '  float px = 1.0 / uCell;',
        '  float edge = smoothstep(0.5 - 1.6 * px, 0.5 - 0.35 * px, e);',
        // How lit the cell is: under the pointer, along its trail, on a passing ripple, or a stray flicker
        '  float lit = 0.0;',
        '  vec2 d = c - uMouse.xy;',
        '  lit += uMouse.z * 0.85 * exp(-dot(d, d) / (2.0 * 85.0 * 85.0));',
        '  for (int i = 0; i < ' + TRAIL + '; i++) {',
        '    vec2 q = c - uTrail[i].xy;',
        '    lit += uTrail[i].z * 0.32 * exp(-dot(q, q) / (2.0 * 52.0 * 52.0));',
        '  }',
        // A click's ripple: its own brighter ring, so it reads clearly over the dark glow
        '  float rip = 0.0;',
        '  for (int i = 0; i < ' + RIPPLES + '; i++) {',
        '    vec4 rp = uRipple[i];',
        '    if (rp.w > 0.5) {',
        '      float ring = length(c - rp.xy) - rp.z * 420.0;',
        '      rip += exp(-ring * ring / (2.0 * 38.0 * 38.0)) * max(0.0, 1.0 - rp.z / 1.8) * 0.9;',
        '    }',
        '  }',
        '  rip = min(rip, 1.0);',
        '  float n = hash(id);',
        '  lit += step(0.95, n) * pow(max(0.0, sin(uTime * 0.55 + n * 60.0)), 24.0) * 0.4;',
        '  lit = min(lit, 1.0);',
        // Fade toward the screen's edges, as the CSS grid does
        '  vec2 m = (p / uRes - vec2(0.36, 0.46)) / vec2(0.78, 0.74);',
        '  float fade = 1.0 - smoothstep(0.25, 1.0, length(m));',
        // The resting grid a cool blue-grey; lit cells a deep Meril blue, never bright cyan
        '  vec3 rest = vec3(0.30, 0.55, 0.85), glow = vec3(0.08, 0.40, 0.86);',
        '  float line = edge * (0.035 + 0.30 * lit + 0.70 * rip) * (0.35 + 0.65 * fade);',
        '  float fill = (1.0 - edge) * (lit * 0.07 + rip * 0.13) * smoothstep(0.5, 0.0, e);',
        '  float core = (lit * 0.10 + rip * 0.30) * exp(-e * e * 70.0);',   // a soft point at a lit cell's centre
        '  vec2 g = p - uMouse.xy;',
        '  float spot = uMouse.z * 0.05 * exp(-dot(g, g) / (2.0 * 200.0 * 200.0));',
        '  float alpha = clamp(line + fill + core + spot, 0.0, 1.0);',
        '  vec3 col = mix(rest, glow, clamp(lit * 1.6 + spot * 8.0, 0.0, 1.0));',
        '  col = mix(col, vec3(0.30, 0.58, 0.95), clamp(core * 2.0, 0.0, 1.0));',
        '  col = mix(col, vec3(0.37, 0.80, 1.00), clamp(rip * 1.4, 0.0, 1.0));',   // the ripple: a brighter blue
        '  gl_FragColor = vec4(col * alpha, alpha);',
        '}'
    ].join('\n');

    function shader(type, src) {
        var s = gl.createShader(type);
        gl.shaderSource(s, src);
        gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) || 'shader');
        return s;
    }

    var prog, u = {}, W = 0, H = 0, DPR = 1;
    try {
        prog = gl.createProgram();
        gl.attachShader(prog, shader(gl.VERTEX_SHADER, VS));
        gl.attachShader(prog, shader(gl.FRAGMENT_SHADER, FS));
        gl.linkProgram(prog);
        if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error('link');
        gl.useProgram(prog);
        ['uRes', 'uDev', 'uTime', 'uCell', 'uMouse', 'uTrail[0]', 'uRipple[0]'].forEach(function (n) { u[n] = gl.getUniformLocation(prog, n); });
        var buf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, buf);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
        var loc = gl.getAttribLocation(prog, 'aPos');
        gl.enableVertexAttribArray(loc);
        gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    } catch (e) {
        return;   // the CSS grid stays
    }

    function resize() {
        W = window.innerWidth;
        H = window.innerHeight;
        DPR = Math.min(window.devicePixelRatio || 1, 1.25);   // a soft field: no need for every device pixel
        canvas.width = Math.round(W * DPR);
        canvas.height = Math.round(H * DPR);
        gl.viewport(0, 0, canvas.width, canvas.height);
    }

    // ── The pointer, its trail, and ripples ──────────────────────────────
    var mouse = { x: -9999, y: -9999, s: 0, ts: 0, tx: -9999, ty: -9999 };
    var trail = [];                      // {x, y, w}
    var ripples = [];                    // {x, y, age}
    var lastTrail = { x: -9999, y: -9999 };
    var touchOnly = !(window.matchMedia && window.matchMedia('(pointer: fine)').matches);
    var nextAuto = 1.2;

    window.addEventListener('pointermove', function (e) {
        if (e.pointerType === 'touch') return;
        mouse.tx = e.clientX;
        mouse.ty = e.clientY;
        if (mouse.x < -1000) { mouse.x = mouse.tx; mouse.y = mouse.ty; }
        mouse.ts = 1;
        if (Math.hypot(e.clientX - lastTrail.x, e.clientY - lastTrail.y) > 26) {
            trail.unshift({ x: e.clientX, y: e.clientY, w: 1 });
            if (trail.length > TRAIL) trail.pop();
            lastTrail = { x: e.clientX, y: e.clientY };
        }
        wake();
    }, { passive: true });
    document.documentElement.addEventListener('pointerleave', function () { mouse.ts = 0; });
    window.addEventListener('blur', function () { mouse.ts = 0; });
    window.addEventListener('pointerdown', function (e) { ripple(e.clientX, e.clientY); }, { passive: true });

    function ripple(x, y) {
        ripples.unshift({ x: x, y: y, age: 0 });
        if (ripples.length > RIPPLES) ripples.pop();
        wake();
    }

    // ── Frames ───────────────────────────────────────────────────────────
    var raf = 0, last = 0, clock = 0, paused = false, stopped = false;
    var trailBuf = new Float32Array(TRAIL * 3), rippleBuf = new Float32Array(RIPPLES * 4);

    function draw() {
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.uniform2f(u.uRes, W, H);
        gl.uniform2f(u.uDev, canvas.width, canvas.height);
        gl.uniform1f(u.uTime, clock % 1000);
        gl.uniform1f(u.uCell, W < 600 ? CELL * 0.8 : CELL);
        gl.uniform3f(u.uMouse, mouse.x, mouse.y, mouse.s);
        trailBuf.fill(0);
        trail.forEach(function (t, i) { trailBuf[i * 3] = t.x; trailBuf[i * 3 + 1] = t.y; trailBuf[i * 3 + 2] = t.w; });
        gl.uniform3fv(u['uTrail[0]'], trailBuf);
        rippleBuf.fill(0);
        ripples.forEach(function (r, i) { rippleBuf.set([r.x, r.y, r.age, 1], i * 4); });
        gl.uniform4fv(u['uRipple[0]'], rippleBuf);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
    }

    function step(dt) {
        clock += dt;
        var k = Math.min(1, dt * 10);
        mouse.x += (mouse.tx - mouse.x) * k;
        mouse.y += (mouse.ty - mouse.y) * k;
        mouse.s += (mouse.ts - mouse.s) * Math.min(1, dt * 4);
        trail.forEach(function (t) { t.w *= Math.exp(-dt * 3.2); });
        trail = trail.filter(function (t) { return t.w > 0.02; });
        ripples.forEach(function (r) { r.age += dt; });
        ripples = ripples.filter(function (r) { return r.age < 1.8; });
        // No pointer to follow on a touch screen: a ripple of its own now and then
        if (touchOnly && clock > nextAuto) {
            ripple(W * (0.15 + Math.random() * 0.7), H * (0.15 + Math.random() * 0.6));
            nextAuto = clock + 5 + Math.random() * 3;
        }
    }

    // Speed: after a second's warm-up, 60 frames; a median over 34 ms hands back to the CSS grid
    var samples = [], warm = 0, judged = forced;
    function judge(dt) {
        if (judged || dt > 0.25) return;
        warm += dt;
        if (warm < 1) return;
        samples.push(dt * 1000);
        if (samples.length < 60) return;
        judged = true;
        samples.sort(function (a, b) { return a - b; });
        if (samples[30] > 34) stop();
    }

    function frame(now) {
        raf = 0;
        if (stopped) return;
        var dt = last ? Math.min(0.1, (now - last) / 1000) : 0;
        last = now;
        try {
            step(dt);
            draw();
        } catch (e) { stop(); return; }
        if (!root.classList.contains('nx-field-live')) root.classList.add('nx-field-live');
        judge(dt);
        if (!paused && !document.hidden) raf = requestAnimationFrame(frame);
    }

    function wake() {
        if (raf || paused || stopped || document.hidden) return;
        last = 0;
        raf = requestAnimationFrame(frame);
    }

    function stop() {
        stopped = true;
        if (raf) cancelAnimationFrame(raf);
        root.classList.remove('nx-field-live');
        setTimeout(function () {
            var lose = gl.getExtension('WEBGL_lose_context');
            if (lose) lose.loseContext();
        }, 900);
    }

    var resizeTimer = 0;
    window.addEventListener('resize', function () {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(function () { resize(); if (paused) draw(); }, 100);
    });
    document.addEventListener('visibilitychange', function () { if (!document.hidden) wake(); });
    canvas.addEventListener('webglcontextlost', function (e) { e.preventDefault(); stop(); });

    // "Pause animation" (login-stage.js) freezes this too, remembered the same way
    try { paused = localStorage.getItem('nexgen-login-motion') === 'off'; } catch (e) { /* storage blocked */ }
    document.addEventListener('nx-motion', function (e) {
        paused = !!(e.detail && e.detail.paused);
        if (!paused) wake();
    });

    resize();
    if (paused) {
        clock = 3;
        draw();
        root.classList.add('nx-field-live');
    } else {
        wake();
    }
})();
