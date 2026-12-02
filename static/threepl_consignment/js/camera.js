/*
 * 3PL Consignment — reading a label with the phone's camera.
 *
 * Built on SA Product Scanning's camera set-up (static/js/qr_scanning_form.js):
 * html5-qrcode on the back camera, the browser's own BarcodeDetector where it
 * has one, the same barcode formats, its check against junk reads, two
 * matching reads before a CODE_128 counts, and pinch to zoom. Copied, not
 * shared: this file and its copy of the library (../vendor/html5-qrcode.min.js)
 * belong to 3PL alone, so a change to SA's scanner never changes this one.
 *
 *   TplCamera.start({ mount, onRead, keepOpen, onStop }) → Promise
 *       Opens the camera inside `mount` (an empty element) and hands each
 *       label it reads to onRead(text). keepOpen: carry on after a read (a
 *       delivery note's many items) or stop at the first (one use, one return).
 *       Rejects with a message fit to show when the camera cannot start.
 *   TplCamera.stop()          closes the camera and lets go of it
 *   TplCamera.activeMount()   the element the camera is open in, or null
 *   TplCamera.supported()     whether this browser can open a camera at all
 */
(function () {
    'use strict';

    const LIB = document.currentScript.dataset.lib;
    // A label stays in view for many frames: it counts again only after it has been out of sight this long.
    const SAME_LABEL_GAP = 1500;
    let libLoading = null;
    let session = null;

    function loadLib() {
        if (window.Html5Qrcode) return Promise.resolve();
        if (!libLoading) {
            libLoading = new Promise((resolve, reject) => {
                const script = document.createElement('script');
                script.src = LIB;
                script.onload = resolve;
                script.onerror = () => {
                    libLoading = null;
                    reject(new Error('The camera scanner did not load — check the connection and try again.'));
                };
                document.head.appendChild(script);
            });
        }
        return libLoading;
    }

    // As SA's normalizeScanText, except the GS1 separator (GS, \x1d) stays: 3PL's label parser splits fields on it.
    function clean(text) {
        return String(text || '')
            .replace(/[\u0000-\u001C\u001E\u001F\u007F]/g, '')
            .replace(/^\](C1|d2|e0|Q3|J4)/i, '')
            .trim();
    }

    // SA's isValidBarcodeScan: drop the half-reads and noise a moving camera produces.
    function looksReal(text, format) {
        if (!text) return false;
        if (format === 'CODE_128') {
            if (text.length < 4) return false;
            const special = (text.match(/[#:,]/g) || []).length;
            const alphaNum = (text.match(/[a-zA-Z0-9]/g) || []).length;
            if (special > alphaNum * 0.6 && alphaNum < 3) return false;
            if (/[#:,]{3,}/.test(text)) return false;
        } else if (text.length < 8) {
            return false;
        }
        if (format && (format.includes('EAN') || format.includes('UPC')) && !/^\d+$/.test(text)) return false;
        return true;
    }

    // SA's CODE_128 buffer: two identical reads in a row, so one misread frame never counts.
    function confirmed(s, text) {
        const buf = s.code128;
        clearTimeout(buf.timer);
        if (buf.text === text && ++buf.count >= 2) {
            buf.text = null;
            buf.count = 0;
            return true;
        }
        if (buf.text !== text) {
            buf.text = text;
            buf.count = 1;
        }
        buf.timer = setTimeout(() => { buf.text = null; buf.count = 0; }, 2000);
        return false;
    }

    function say(s, message, kind) {
        const status = s.mount.querySelector('.tpl-cam-status');
        if (!status) return;
        status.textContent = message;
        status.className = `tpl-cam-status${kind ? ' is-' + kind : ''}`;
    }

    function onDecode(s, decoded, result) {
        if (s.stopped) return;
        const text = clean(decoded);
        const format = (result && result.result && result.result.format && result.result.format.formatName) || '';
        if (!looksReal(text, format)) return;
        if (format === 'CODE_128' && !confirmed(s, text)) return;
        const now = Date.now();
        if (text === s.seen.text && now - s.seen.at < SAME_LABEL_GAP) {
            s.seen.at = now;  // still the same label in view
            return;
        }
        s.seen = { text, at: now };
        s.reads += 1;
        if (navigator.vibrate) navigator.vibrate(60);
        s.mount.classList.remove('is-read');
        void s.mount.offsetWidth;  // restart the flash
        s.mount.classList.add('is-read');
        const { onRead, keepOpen } = s.opts;
        if (keepOpen) {
            say(s, `${s.reads} label${s.reads === 1 ? '' : 's'} read. Move it out of view, then show the next one.`, 'ok');
        } else {
            stop();
        }
        onRead(text);
    }

    // ── Pinch to zoom (SA's initPinchZoom), where the camera can zoom ──
    function videoTrack(s) {
        const video = s.mount.querySelector('video');
        const stream = video && video.srcObject;
        const tracks = stream && stream.getVideoTracks ? stream.getVideoTracks() : [];
        return tracks.length ? tracks[0] : null;
    }

    function pinchZoom(s) {
        const video = s.mount.querySelector('video');
        const track = videoTrack(s);
        const caps = track && track.getCapabilities ? track.getCapabilities() : {};
        if (!video || !caps || caps.zoom === undefined) return;
        const z = { min: Number(caps.zoom.min || 1), max: Number(caps.zoom.max || 1), step: Number(caps.zoom.step || 0.1) };
        z.current = Number((track.getSettings && track.getSettings().zoom) || z.min);
        const clamp = (v) => Math.min(z.max, Math.max(z.min, v));
        const gap = (a, b) => Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
        let start = null;
        let applying = false;
        video.style.touchAction = 'none';
        s.zoomHandlers = {
            touchstart: (e) => { if (e.touches.length === 2) start = { gap: gap(e.touches[0], e.touches[1]), zoom: z.current }; },
            touchmove: (e) => {
                if (!start || e.touches.length !== 2) return;
                e.preventDefault();
                const target = clamp(Math.round(start.zoom * gap(e.touches[0], e.touches[1]) / start.gap / z.step) * z.step);
                if (applying || Math.abs(target - z.current) < z.step / 2) return;
                applying = true;
                track.applyConstraints({ advanced: [{ zoom: target }] })
                    .then(() => { z.current = target; })
                    .catch(() => {})
                    .finally(() => { applying = false; });
            },
            touchend: (e) => { if (e.touches.length < 2) start = null; },
        };
        s.zoomHandlers.touchcancel = s.zoomHandlers.touchend;
        Object.entries(s.zoomHandlers).forEach(([type, fn]) => video.addEventListener(type, fn, { passive: type !== 'touchmove' }));
        s.zoomVideo = video;
    }

    // The light, where the camera has one.
    function torch(s) {
        let feature = null;
        try {
            feature = s.scanner.getRunningTrackCameraCapabilities().torchFeature();
        } catch (err) {
            return;
        }
        if (!feature || !feature.isSupported()) return;
        const btn = s.mount.querySelector('[data-cam-torch]');
        btn.hidden = false;
        btn.addEventListener('click', () => {
            const on = !feature.value();
            feature.apply(on).then(() => btn.setAttribute('aria-pressed', String(on))).catch(() => {});
        });
    }

    function friendly(err) {
        const name = err && err.name;
        if (name === 'NotAllowedError' || /permission/i.test(String(err))) {
            return new Error('Camera access was refused. Allow the camera for this site in the browser settings, then tap Camera again.');
        }
        if (name === 'NotFoundError' || name === 'OverconstrainedError') {
            return new Error('No camera was found on this device — use the scanner gun or type the code.');
        }
        if (name === 'NotReadableError') {
            return new Error('The camera is in use by another app. Close it, then tap Camera again.');
        }
        return new Error(`The camera did not start: ${(err && err.message) || err}`);
    }

    function supported() {
        return Boolean(window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
    }

    async function start(opts) {
        await stop();
        const mount = opts.mount;
        const s = session = {
            opts, mount, scanner: null, stopped: false, reads: 0,
            seen: { text: '', at: 0 }, code128: { text: null, count: 0, timer: null },
        };
        const readerId = `${mount.id}Reader`;
        mount.innerHTML = `
            <div class="tpl-cam-view" id="${readerId}"></div>
            <div class="tpl-cam-bar">
                <span class="tpl-cam-status" role="status" aria-live="polite">Starting the camera…</span>
                <button type="button" class="tpl-btn btn-ghost btn-sm" data-cam-torch aria-pressed="false" hidden><i class="fas fa-lightbulb"></i> Light</button>
            </div>`;
        mount.hidden = false;
        try {
            if (!window.isSecureContext) throw new Error('The camera works only on the secure (https://) address of this site.');
            if (!supported()) throw new Error('This browser cannot open the camera — use the scanner gun or type the code.');
            await loadLib();
            if (s.stopped) return;
            const F = window.Html5QrcodeSupportedFormats;
            s.scanner = new window.Html5Qrcode(readerId, {
                verbose: false,
                experimentalFeatures: { useBarCodeDetectorIfSupported: true },
                formatsToSupport: [
                    F.DATA_MATRIX, F.QR_CODE, F.PDF_417, F.AZTEC,  // GS1 DataMatrix first: most medical device labels
                    F.CODE_128, F.CODE_39, F.CODE_93, F.EAN_13, F.EAN_8, F.UPC_A, F.UPC_E, F.ITF, F.CODABAR,
                ],
            });
            await s.scanner.start(
                { facingMode: 'environment' },
                {
                    fps: 30,
                    aspectRatio: 1.0,
                    disableFlip: false,
                    // Wide enough for a GS1-128 barcode, tall enough for a DataMatrix.
                    qrbox: (w, h) => {
                        const side = Math.min(w, h);
                        return { width: Math.max(80, Math.floor(Math.min(w * 0.86, side))), height: Math.max(80, Math.floor(side * 0.62)) };
                    },
                },
                (text, result) => onDecode(s, text, result),
                () => {},  // a frame with nothing readable in it: carry on
            ).catch((err) => { throw friendly(err); });
        } catch (err) {
            if (session === s) await stop();
            throw err;
        }
        if (s.stopped) {
            // Stopped while the camera was still starting: let go of it now that it has.
            try { await s.scanner.stop(); s.scanner.clear(); } catch (err) { /* already stopped */ }
            return;
        }
        pinchZoom(s);
        torch(s);
        say(s, opts.keepOpen
            ? 'Point at the label’s square code or barcode. Each label read adds a line.'
            : 'Point at the label’s square code or barcode.');
    }

    async function stop() {
        const s = session;
        if (!s) return;
        session = null;
        s.stopped = true;
        clearTimeout(s.code128.timer);
        if (s.zoomVideo && s.zoomHandlers) {
            Object.entries(s.zoomHandlers).forEach(([type, fn]) => s.zoomVideo.removeEventListener(type, fn));
        }
        if (s.scanner) {
            try {
                if (s.scanner.isScanning) await s.scanner.stop();
                s.scanner.clear();
            } catch (err) {
                // already stopped
            }
        }
        s.mount.hidden = true;
        s.mount.classList.remove('is-read');
        s.mount.innerHTML = '';
        if (s.opts.onStop) s.opts.onStop();
    }

    // A camera left running in a hidden tab keeps the phone's camera light on.
    document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); });

    window.TplCamera = { start, stop, supported, activeMount: () => (session ? session.mount : null) };
})();
