/* ═══════════════════════════════════════════════════════════════════════
   re_common.js — helpers shared by every Real Estate screen.

   Mirrors grocery_common.js (window.GSUtil) so the two modules format a number,
   a date or a badge the same way. Everything a screen displays goes through
   here; that is the only way to stop one amount rendering three different ways
   on three panels.
═══════════════════════════════════════════════════════════════════════ */
window.REUtil = (function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };

  function esc(value) {
    if (value === null || value === undefined) { return ''; }
    return String(value).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;',
               '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function csrfToken() {
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }

  /** fetch + JSON + CSRF. Throws an Error carrying .status and .body. */
  async function api(url, options) {
    var opts = Object.assign({ headers: {} }, options || {});
    opts.credentials = 'same-origin';
    opts.headers['X-Requested-With'] = 'XMLHttpRequest';

    if (opts.method && opts.method !== 'GET') {
      opts.headers['X-CSRFToken'] = csrfToken();
      // FormData sets its own multipart boundary — forcing JSON here would
      // corrupt every file upload.
      if (!(opts.body instanceof FormData)) {
        opts.headers['Content-Type'] = 'application/json';
      }
    }

    var response = await fetch(url, opts);
    if (response.status === 204) { return null; }

    var body = null;
    try { body = await response.json(); } catch (e) { /* empty or non-JSON */ }

    if (!response.ok) {
      var err = new Error('request failed');
      err.status = response.status;
      err.body = body;
      throw err;
    }
    return body;
  }

  /** Pull a readable message out of an error body. Never "[object Object]". */
  function errorMessage(err, fallback) {
    if (err && err.status === 403) {
      return (err.body && err.body.message)
        || 'You do not have permission to do that.';
    }
    if (err && err.status === 401) {
      return 'Your session has expired. Please sign in again.';
    }
    var body = err && err.body;
    if (!body) { return fallback || 'Something went wrong. Please try again.'; }
    if (body.message) { return body.message; }
    if (body.detail) { return body.detail; }
    return fallback || 'Something went wrong.';
  }

  /** Per-field errors from a validation response, or an empty object. */
  function fieldErrors(err) {
    return (err && err.body && err.body.errors) || {};
  }

  var toastTimer = null;
  function toast(message, isError) {
    var el = $('reToast');
    if (!el) { return; }
    el.querySelector('.toast-msg').textContent = message;
    el.querySelector('i').className =
      isError ? 'fas fa-circle-exclamation' : 'fas fa-check-circle';
    el.style.background = isError ? '#ef4444' : '';
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.remove('show'); }, 3800);
  }

  /* ── formatting ──────────────────────────────────────────────────────── */

  var num = function (v) {
    return (v === null || v === undefined || v === '') ? null : Number(v);
  };

  function int(value) {
    var n = num(value);
    return n === null ? '—' : n.toLocaleString('en-IN');
  }

  /**
   * Thousand separators and exactly two decimals, as specified.
   * Deliberately does NOT prepend a symbol: amounts in this module are always
   * shown next to their currency code, and a rupee sign on a EUR figure would
   * be worse than no sign at all.
   */
  function amount(value) {
    var n = num(value);
    if (n === null) { return '—'; }
    return n.toLocaleString('en-IN', { minimumFractionDigits: 2,
                                       maximumFractionDigits: 2 });
  }

  /** Amount plus its currency code, the module's standard money rendering. */
  function money(value, currency) {
    var n = num(value);
    if (n === null) { return '<span class="re-cell-muted">—</span>'; }
    var code = currency ? '<span class="re-cur">' + esc(currency) + '</span>' : '';
    return amount(n) + code;
  }

  /** Compact form for chart axes, where full precision will not fit. */
  function amountShort(value) {
    var n = num(value);
    if (n === null) { return '—'; }
    var abs = Math.abs(n);
    var sign = n < 0 ? '-' : '';
    if (abs >= 1e7) { return sign + (abs / 1e7).toFixed(2) + ' Cr'; }
    if (abs >= 1e5) { return sign + (abs / 1e5).toFixed(2) + ' L'; }
    if (abs >= 1e3) { return sign + (abs / 1e3).toFixed(1) + 'k'; }
    return sign + abs.toFixed(0);
  }

  function pct(value, dp) {
    var n = num(value);
    return n === null ? '—' : n.toFixed(dp === undefined ? 1 : dp) + '%';
  }

  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  /**
   * DD-MMM-YYYY — the module's display format everywhere.
   * Parsed manually rather than with `new Date(iso)`: that constructor reads a
   * bare "2026-08-27" as UTC midnight, which renders as the 26th for anyone
   * west of Greenwich. A lease expiry must not shift by a day per timezone.
   */
  function dateText(value) {
    if (!value) { return '—'; }
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value));
    if (m) {
      return m[3] + '-' + MONTHS[Number(m[2]) - 1] + '-' + m[1];
    }
    var d = new Date(value);
    if (isNaN(d)) { return esc(value); }
    return String(d.getDate()).padStart(2, '0') + '-' +
           MONTHS[d.getMonth()] + '-' + d.getFullYear();
  }

  function today() {
    var d = new Date();
    return d.getFullYear() + '-' +
           String(d.getMonth() + 1).padStart(2, '0') + '-' +
           String(d.getDate()).padStart(2, '0');
  }

  function badge(label, tone) {
    if (!label) { return '<span class="re-cell-muted">—</span>'; }
    return '<span class="re-badge re-badge-' + esc(tone || 'muted') + '">' +
           esc(label) + '</span>';
  }

  /** Append query params to a URL, skipping empty ones. */
  function withParams(url, params) {
    if (!url) { return '#'; }
    var pairs = [];
    Object.keys(params || {}).forEach(function (k) {
      var v = params[k];
      if (v === null || v === undefined || v === '') { return; }
      if (Array.isArray(v)) {
        if (!v.length) { return; }
        v = v.join(',');
      }
      pairs.push(encodeURIComponent(k) + '=' + encodeURIComponent(v));
    });
    if (!pairs.length) { return url; }
    return url + (url.indexOf('?') === -1 ? '?' : '&') + pairs.join('&');
  }

  /* Keeps the caller's `this`: input handlers read this.value, and passing
     null made that throw in strict mode — search on Uploaded Data and the
     Payment Tracker silently never filtered. */
  function debounce(fn, ms) {
    var t;
    return function () {
      var ctx = this, args = arguments;
      clearTimeout(t);
      t = setTimeout(function () { fn.apply(ctx, args); }, ms);
    };
  }

  /** Read a |json_script block by id. */
  function readJson(id) {
    var el = $(id);
    if (!el) { return null; }
    try { return JSON.parse(el.textContent); } catch (e) { return null; }
  }

  /* ── options + pagination ────────────────────────────────────────────── */

  function optionsHtml(values, selected, placeholder) {
    var html = placeholder
      ? '<option value="">' + esc(placeholder) + '</option>' : '';
    (values || []).forEach(function (v) {
      var value = (v && typeof v === 'object') ? v.value : v;
      var label = (v && typeof v === 'object') ? v.label : v;
      html += '<option value="' + esc(value) + '"' +
              (String(value) === String(selected) ? ' selected' : '') + '>' +
              esc(label) + '</option>';
    });
    return html;
  }

  /**
   * Render a pager into `container`. onGo(page) is called for a real change.
   * Windowed to five numbers so a 400-page list does not render 400 buttons.
   */
  function pagination(container, meta, onGo) {
    if (!container) { return; }
    var total = Math.max(1, meta.pages || 1);
    if (total <= 1) { container.innerHTML = ''; return; }

    var html = '<button class="re-pagi-btn" data-page="' + (meta.page - 1) + '"' +
               (meta.page <= 1 ? ' disabled' : '') + '>‹</button>';
    var start = Math.max(1, meta.page - 2);
    var end = Math.min(total, start + 4);
    start = Math.max(1, Math.min(start, end - 4));

    for (var p = start; p <= end; p++) {
      html += '<button class="re-pagi-btn' +
              (p === meta.page ? ' is-active' : '') +
              '" data-page="' + p + '">' + p + '</button>';
    }
    html += '<button class="re-pagi-btn" data-page="' + (meta.page + 1) + '"' +
            (meta.page >= total ? ' disabled' : '') + '>›</button>';

    container.innerHTML = html;
    container.querySelectorAll('[data-page]').forEach(function (b) {
      b.addEventListener('click', function () {
        var p = parseInt(b.dataset.page, 10);
        if (p >= 1 && p <= total && p !== meta.page) { onGo(p); }
      });
    });
  }

  /* ── multi-select ────────────────────────────────────────────────────── */

  /**
   * Turn a container into a checkbox dropdown.
   * Returns { value(), set(list), setOptions(list) }.
   */
  function multiSelect(root, label, values, onChange) {
    var selected = [];
    var options = values || [];
    var open = false;

    function summary() {
      if (!selected.length) { return esc(label); }
      if (selected.length === 1) { return esc(selected[0]); }
      return esc(label) + ' <span class="re-multi-count">' + selected.length + '</span>';
    }

    function render() {
      root.innerHTML =
        '<button type="button" class="re-multi-toggle">' +
        '<span class="re-multi-sum">' + summary() + '</span>' +
        '<i class="fas fa-chevron-down re-chevron"></i></button>' +
        (open
          ? '<div class="re-multi-menu">' +
            (options.length
              ? options.map(function (o) {
                  return '<label class="re-multi-opt"><input type="checkbox" value="' +
                         esc(o) + '"' + (selected.indexOf(o) > -1 ? ' checked' : '') +
                         '>' + esc(o) + '</label>';
                }).join('')
              : '<div class="re-multi-opt re-cell-muted">Nothing to choose from</div>') +
            '<div class="re-multi-actions">' +
            '<button type="button" class="re-link-btn" data-act="all">Select all</button>' +
            '<button type="button" class="re-link-btn" data-act="none">Clear</button>' +
            '</div></div>'
          : '');

      root.querySelector('.re-multi-toggle').addEventListener('click', function (e) {
        e.stopPropagation();
        open = !open;
        render();
      });

      if (!open) { return; }

      var menu = root.querySelector('.re-multi-menu');
      menu.addEventListener('click', function (e) { e.stopPropagation(); });

      menu.querySelectorAll('input[type=checkbox]').forEach(function (box) {
        box.addEventListener('change', function () {
          if (box.checked) {
            if (selected.indexOf(box.value) === -1) { selected.push(box.value); }
          } else {
            selected = selected.filter(function (v) { return v !== box.value; });
          }
          root.querySelector('.re-multi-sum').innerHTML = summary();
          onChange(selected.slice());
        });
      });

      menu.querySelectorAll('[data-act]').forEach(function (b) {
        b.addEventListener('click', function () {
          selected = b.dataset.act === 'all' ? options.slice() : [];
          render();
          onChange(selected.slice());
        });
      });
    }

    // One document listener per control, closing it on any outside click.
    document.addEventListener('click', function () {
      if (open) { open = false; render(); }
    });

    render();

    return {
      value: function () { return selected.slice(); },
      set: function (list) { selected = (list || []).slice(); render(); },
      setOptions: function (list) {
        options = list || [];
        // Drop anything no longer offered, so a stale selection cannot filter
        // the table down to nothing with no visible cause.
        selected = selected.filter(function (v) { return options.indexOf(v) > -1; });
        render();
      },
    };
  }

  return {
    $: $, esc: esc, api: api, csrfToken: csrfToken,
    errorMessage: errorMessage, fieldErrors: fieldErrors, toast: toast,
    num: num, int: int, amount: amount, money: money, amountShort: amountShort,
    pct: pct, dateText: dateText, today: today, badge: badge,
    withParams: withParams, debounce: debounce, readJson: readJson,
    optionsHtml: optionsHtml, pagination: pagination, multiSelect: multiSelect,
  };
})();
