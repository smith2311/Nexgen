/* Checkbox-dropdown filter (.vlx-multi).
 *
 * Progressive enhancement only. The checkboxes carry the field name
 * themselves, so the form submits ?country=India&country=Germany with no
 * hidden inputs and no script. All this adds is open/close, the button
 * summary, a type-ahead over long option lists, and clear-all.
 *
 * With the script blocked the panel never gets its `hidden` attribute set, so
 * the options are simply visible inline and the form still filters correctly.
 * That is the deliberate failure mode — a filter you cannot submit is the bug
 * this screen already had.
 *
 * Markup contract:
 *   <div class="vlx-multi" data-vl-multi data-vl-multi-label="Countries">
 *     <button class="vlx-multi__btn" data-vl-multi-btn aria-expanded="false">…
 *     <div class="vlx-multi__panel" data-vl-multi-panel>
 *       <input data-vl-multi-search>                  (optional)
 *       <li class="vlx-multi__opt" data-vl-multi-opt data-search="india">
 *         <label><input type="checkbox" name="country" value="India"><span>India</span>
 *       <button data-vl-multi-clear>
 */
(function () {
    'use strict';

    function boxes(root) {
        return Array.prototype.slice.call(
            root.querySelectorAll('input[type="checkbox"]')
        );
    }

    function sync(root) {
        var btn = root.querySelector('[data-vl-multi-btn]');
        if (!btn) { return; }
        var label = root.getAttribute('data-vl-multi-label') || 'All';
        var all = boxes(root);
        var picked = all.filter(function (b) { return b.checked; });
        var text = btn.querySelector('[data-vl-multi-text]');
        var count = btn.querySelector('[data-vl-multi-count]');

        /* One selection names itself — "India" is more useful than "1
         * selected". Beyond that the names stop fitting, so it becomes a
         * count and the panel carries the detail. */
        if (text) {
            text.textContent = picked.length === 1
                ? (picked[0].getAttribute('data-label') || picked[0].value)
                : label;
        }
        if (count) {
            count.textContent = picked.length;
            count.hidden = picked.length < 2;
        }
        root.classList.toggle('is-active', picked.length > 0);
    }

    function close(root) {
        var panel = root.querySelector('[data-vl-multi-panel]');
        var btn = root.querySelector('[data-vl-multi-btn]');
        if (panel) { panel.hidden = true; }
        if (btn) { btn.setAttribute('aria-expanded', 'false'); }
    }

    function closeAll(except) {
        document.querySelectorAll('[data-vl-multi]').forEach(function (root) {
            if (root !== except) { close(root); }
        });
    }

    function init(root) {
        var btn = root.querySelector('[data-vl-multi-btn]');
        var panel = root.querySelector('[data-vl-multi-panel]');
        if (!btn || !panel) { return; }

        panel.hidden = true;
        sync(root);

        btn.addEventListener('click', function (ev) {
            ev.preventDefault();
            var opening = panel.hidden;
            closeAll(root);
            panel.hidden = !opening;
            btn.setAttribute('aria-expanded', opening ? 'true' : 'false');
            if (opening) {
                var search = panel.querySelector('[data-vl-multi-search]');
                if (search) { search.focus(); }
            }
        });

        root.addEventListener('change', function (ev) {
            if (ev.target && ev.target.type === 'checkbox') { sync(root); }
        });

        var search = panel.querySelector('[data-vl-multi-search]');
        if (search) {
            search.addEventListener('input', function () {
                var term = search.value.trim().toLowerCase();
                var shown = 0;
                panel.querySelectorAll('[data-vl-multi-opt]').forEach(function (opt) {
                    /* A hidden option keeps its checked state — filtering the
                     * list must never silently drop a selection the user has
                     * already made. */
                    var hit = !term || (opt.getAttribute('data-search') || '').indexOf(term) !== -1;
                    opt.hidden = !hit;
                    if (hit) { shown++; }
                });
                var empty = panel.querySelector('[data-vl-multi-empty]');
                if (empty) { empty.hidden = shown > 0; }
            });
        }

        var clear = panel.querySelector('[data-vl-multi-clear]');
        if (clear) {
            clear.addEventListener('click', function (ev) {
                ev.preventDefault();
                boxes(root).forEach(function (b) { b.checked = false; });
                sync(root);
            });
        }

        /* Escape closes and returns focus to the button, so keyboard users are
         * not left inside a panel with no way out. */
        root.addEventListener('keydown', function (ev) {
            if (ev.key === 'Escape' && !panel.hidden) {
                ev.stopPropagation();
                close(root);
                btn.focus();
            }
        });
    }

    function start() {
        document.querySelectorAll('[data-vl-multi]').forEach(init);
        document.addEventListener('click', function (ev) {
            if (!ev.target.closest || !ev.target.closest('[data-vl-multi]')) { closeAll(null); }
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', start);
    } else {
        start();
    }
}());
