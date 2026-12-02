/* Filter, tab and paging without a page load.
 *
 * Inside an element marked data-mv-swap (it must have an id), a link whose
 * href is a query string ("?state=pending", "?page=3" — the same screen with
 * different filters) and a GET form fetch that URL and replace only the
 * element, instead of navigating. A full navigation reloaded the page and put
 * the operator back at the top of it, above the upload form or the filter bar
 * they were working under, on every tab click.
 *
 * The URL is still pushed, so Back, Refresh and a copied link land on the same
 * filters. Links to another page (View, Resume) and links marked
 * data-mv-no-swap navigate as normal. Any failure — network, a redirect to the
 * login page, a response without the element — falls back to navigating to the
 * URL, which is what the link did before; with JavaScript off nothing here runs
 * and they are ordinary links and forms.
 *
 * Handlers that datatable.js delegates from document (row links, confirms,
 * async row deletes) work on swapped-in markup as they are. A page script that
 * holds references into the panel registers with mvPanels.onSwap(id, fn): fn
 * runs once now and again after every swap.
 *
 * Loaded without defer, ahead of the page's inline scripts that call it.
 */
(function () {
    'use strict';
    var inits = {};
    var inflight = {};

    function run(id) {
        (inits[id] || []).forEach(function (fn) { fn(); });
    }

    function load(id, url, push) {
        var current = document.getElementById(id);
        if (!current) { window.location.href = url; return; }
        if (inflight[id]) { inflight[id].abort(); }
        var controller = new AbortController();
        inflight[id] = controller;
        current.setAttribute('aria-busy', 'true');
        current.style.opacity = '0.55';
        fetch(url, {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            credentials: 'same-origin',
            signal: controller.signal
        }).then(function (response) {
            if (!response.ok) { throw new Error('HTTP ' + response.status); }
            return response.text();
        }).then(function (html) {
            var fresh = new DOMParser().parseFromString(html, 'text/html').getElementById(id);
            if (!fresh) { throw new Error('No #' + id + ' in the response'); }
            var x = window.scrollX, y = window.scrollY;
            current.replaceWith(document.importNode(fresh, true));
            window.scrollTo(x, y);
            if (push) { window.history.pushState({ mvPanel: id }, '', url); }
            run(id);
            document.dispatchEvent(new CustomEvent('mv:panel-swapped', { detail: { id: id, url: url } }));
        }).catch(function (err) {
            if (err && err.name === 'AbortError') { return; }
            window.location.href = url;
        }).finally(function () {
            if (inflight[id] === controller) { delete inflight[id]; }
        });
    }

    function plainClick(e) {
        return e.button === 0 && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey;
    }

    document.addEventListener('click', function (e) {
        if (e.defaultPrevented || !plainClick(e)) { return; }
        var link = e.target.closest('[data-mv-swap] a[href^="?"]');
        if (!link || link.target || link.hasAttribute('data-mv-no-swap')) { return; }
        var panel = link.closest('[data-mv-swap]');
        if (!panel.id) { return; }
        e.preventDefault();
        load(panel.id, link.href, true);
    });

    document.addEventListener('submit', function (e) {
        var form = e.target.closest('[data-mv-swap] form');
        if (!form || (form.getAttribute('method') || 'get').toLowerCase() !== 'get') { return; }
        if (form.hasAttribute('data-mv-no-swap')) { return; }
        var panel = form.closest('[data-mv-swap]');
        if (!panel.id) { return; }
        e.preventDefault();
        var query = new URLSearchParams(new FormData(form)).toString();
        var path = form.getAttribute('action') || window.location.pathname;
        load(panel.id, path + (query ? '?' + query : ''), true);
    });

    /* Marked so Back to an entry this script made reloads that panel, and a
       hash change or another script's history entry does not. */
    window.addEventListener('popstate', function (e) {
        var id = e.state && e.state.mvPanel;
        if (id && document.getElementById(id)) { load(id, window.location.href, false); }
    });

    /* A GET form marked data-mv-autosubmit applies its dropdowns and dates as
       soon as they change; requestSubmit fires the submit event above, so it
       swaps rather than navigates. Text inputs are left to Enter / the
       button, so typing does not refetch per keystroke. */
    document.addEventListener('change', function (e) {
        var form = e.target.form;
        if (!form || !form.hasAttribute('data-mv-autosubmit')) { return; }
        if (e.target.tagName === 'SELECT' || e.target.type === 'date') { form.requestSubmit(); }
    });

    /* The entry the page was first loaded as, so Back to it swaps the panel
       too. Included after the panel's markup, so it is already in the DOM. */
    var first = document.querySelector('[data-mv-swap][id]');
    if (first && !(window.history.state && window.history.state.mvPanel)) {
        window.history.replaceState({ mvPanel: first.id }, '');
    }

    window.mvPanels = {
        /* Runs fn now and again after every swap of panel `id`. */
        onSwap: function (id, fn) {
            (inits[id] = inits[id] || []).push(fn);
            fn();
        },
        /* Re-fetch the current URL into panel `id` — after an action that
           changed what the server would render there. */
        reload: function (id) { load(id, window.location.href, false); },
        load: load
    };
})();
