/*
 * resizable_panel.js — Material Rework side panels can be widened.
 *
 * Every `.slide-panel` (the ticket / batch / user panels that slide in from
 * the right) gets:
 *   - a grab bar on its left edge: drag it left to widen the panel, right to
 *     narrow it (double-click toggles full width);
 *   - an expand / restore button next to the close button.
 *
 * The chosen width is remembered per page in this browser. On phones and
 * small tablets the panels are already full width, so nothing is added there.
 */
(function () {
    'use strict';

    var MIN_WIDTH = 380;
    var SMALL_SCREEN = window.matchMedia('(max-width: 768px)');
    var STORAGE_KEY = 'mr-panel-width:' + window.location.pathname;

    function maxWidth() { return Math.max(MIN_WIDTH, window.innerWidth - 24); }

    function remember(width) {
        try { window.localStorage.setItem(STORAGE_KEY, String(Math.round(width))); } catch (ignore) { /* private mode */ }
    }
    function remembered() {
        try { return parseInt(window.localStorage.getItem(STORAGE_KEY), 10) || 0; } catch (ignore) { return 0; }
    }

    function addStyles() {
        if (document.getElementById('mrPanelResizeStyles')) { return; }
        var style = document.createElement('style');
        style.id = 'mrPanelResizeStyles';
        style.textContent =
            '.slide-panel.mr-resizable{position:relative;}' +
            '.mr-panel-grip{position:absolute;left:0;top:0;bottom:0;width:10px;cursor:ew-resize;z-index:5;' +
            'display:flex;align-items:center;justify-content:center;touch-action:none;}' +
            '.mr-panel-grip::after{content:"";width:4px;height:48px;border-radius:4px;background:#cbd5e1;transition:background .15s;}' +
            '.mr-panel-grip:hover::after,.mr-panel-grip:focus-visible::after,.mr-panel-grip.dragging::after{background:#0076c8;}' +
            '.mr-panel-grip:focus-visible{outline:2px solid #0076c8;outline-offset:-2px;}' +
            '.mr-panel-actions{display:flex;align-items:center;gap:4px;}' +
            '.mr-panel-expand{background:none;border:none;color:#6b7280;cursor:pointer;padding:5px 8px;border-radius:5px;font-size:.95rem;}' +
            '.mr-panel-expand:hover{background:#f3f4f6;color:#0076c8;}' +
            'body.mr-panel-dragging{cursor:ew-resize;user-select:none;}' +
            '.slide-panel.mr-resized{animation:none;}';
        document.head.appendChild(style);
    }

    function enhance(panel) {
        if (panel.dataset.mrResizable) { return; }
        panel.dataset.mrResizable = '1';
        panel.classList.add('mr-resizable');
        var defaultWidth = 0;            // the page's own width, measured on first open

        function setWidth(width, save) {
            var clamped = Math.min(maxWidth(), Math.max(MIN_WIDTH, width));
            panel.style.maxWidth = 'none';
            panel.style.width = clamped + 'px';
            panel.classList.add('mr-resized');
            if (save) { remember(clamped); }
            syncButton();
            return clamped;
        }
        function isFull() { return panel.getBoundingClientRect().width >= maxWidth() - 4; }

        // ── grab bar on the left edge ────────────────────────────────────
        var grip = document.createElement('div');
        grip.className = 'mr-panel-grip';
        grip.setAttribute('role', 'separator');
        grip.setAttribute('aria-orientation', 'vertical');
        grip.setAttribute('aria-label', 'Resize panel: drag, or use the left and right arrow keys');
        grip.title = 'Drag to resize (double-click for full width)';
        grip.tabIndex = 0;
        panel.insertBefore(grip, panel.firstChild);

        grip.addEventListener('pointerdown', function (event) {
            if (event.button !== 0) { return; }
            event.preventDefault();
            if (!defaultWidth) { defaultWidth = panel.getBoundingClientRect().width; }
            grip.setPointerCapture(event.pointerId);
            grip.classList.add('dragging');
            document.body.classList.add('mr-panel-dragging');
        });
        grip.addEventListener('pointermove', function (event) {
            if (!grip.classList.contains('dragging')) { return; }
            setWidth(panel.getBoundingClientRect().right - event.clientX, false);
        });
        function endDrag(event) {
            if (!grip.classList.contains('dragging')) { return; }
            grip.classList.remove('dragging');
            document.body.classList.remove('mr-panel-dragging');
            if (grip.hasPointerCapture && grip.hasPointerCapture(event.pointerId)) {
                grip.releasePointerCapture(event.pointerId);
            }
            remember(panel.getBoundingClientRect().width);
        }
        grip.addEventListener('pointerup', endDrag);
        grip.addEventListener('pointercancel', endDrag);
        grip.addEventListener('dblclick', toggleFull);
        grip.addEventListener('keydown', function (event) {
            var step = event.shiftKey ? 120 : 40;
            var now = panel.getBoundingClientRect().width;
            if (event.key === 'ArrowLeft') { event.preventDefault(); setWidth(now + step, true); }
            if (event.key === 'ArrowRight') { event.preventDefault(); setWidth(now - step, true); }
        });

        // ── expand / restore button beside the close button ──────────────
        var expand = document.createElement('button');
        expand.type = 'button';
        expand.className = 'mr-panel-expand';
        var close = panel.querySelector('.panel-close');
        if (close && close.parentNode) {
            var actions = document.createElement('div');
            actions.className = 'mr-panel-actions';
            close.parentNode.insertBefore(actions, close);
            actions.appendChild(expand);
            actions.appendChild(close);
        }

        function syncButton() {
            var full = isFull();
            expand.innerHTML = full ? '<i class="fas fa-compress"></i>' : '<i class="fas fa-expand"></i>';
            expand.title = full ? 'Restore panel width' : 'Expand panel to full width';
            expand.setAttribute('aria-label', expand.title);
        }
        function toggleFull() {
            if (!defaultWidth) { defaultWidth = panel.getBoundingClientRect().width; }
            if (isFull()) { setWidth(defaultWidth || MIN_WIDTH, true); } else { setWidth(maxWidth(), true); }
        }
        expand.addEventListener('click', toggleFull);
        syncButton();

        // Bring back the width chosen last time on this page.
        var saved = remembered();
        if (saved) { setWidth(saved, false); }

        window.addEventListener('resize', function () {
            if (panel.classList.contains('mr-resized') && panel.getBoundingClientRect().width > maxWidth()) {
                setWidth(maxWidth(), false);
            } else {
                syncButton();
            }
        });
    }

    function init() {
        if (SMALL_SCREEN.matches) { return; }
        addStyles();
        document.querySelectorAll('.slide-panel').forEach(enhance);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
}());
