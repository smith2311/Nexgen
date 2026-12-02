/* ═══════════════════════════════════════════════════════════════════════
   lp_common.js — helpers shared by the Logistics Performance dashboard and
   reports hub.

   Mirrors grocery_common.js (window.GSUtil) so the two modules format a
   number, a date or a percentage identically. Anything a screen displays goes
   through here, which is the only way to stop a rupee figure rendering three
   different ways on three panels.
═══════════════════════════════════════════════════════════════════════ */
window.LPUtil = (function () {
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
      opts.headers['Content-Type'] = 'application/json';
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

  /**
   * Pull a readable message out of an error body. A screen should never show
   * "[object Object]".
   */
  function errorMessage(err, fallback) {
    var body = err && err.body;
    if (err && err.status === 403) {
      return 'You do not have permission to view this dashboard.';
    }
    if (!body) { return fallback || 'Something went wrong. Please try again.'; }
    if (body.error && body.error.message) { return body.error.message; }
    if (body.detail) { return body.detail; }

    var parts = [];
    Object.keys(body).forEach(function (key) {
      var value = body[key];
      if (Array.isArray(value)) { parts.push(key + ': ' + value.join(' ')); }
      else if (typeof value === 'string') { parts.push(key + ': ' + value); }
    });
    return parts.length ? parts.join(' · ') : (fallback || 'Something went wrong.');
  }

  var toastTimer = null;
  function toast(message, isError) {
    var el = $('lpToast');
    if (!el) { return; }
    el.querySelector('.toast-msg').textContent = message;
    el.querySelector('i').className =
      isError ? 'fas fa-circle-exclamation' : 'fas fa-check-circle';
    el.style.background = isError ? '#ef4444' : '';
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.remove('show'); }, 3600);
  }

  /* ── formatting ────────────────────────────────────────────────────────
     Decimals arrive as JSON numbers but can arrive as strings from DRF, so
     parse at the point of display and never round-trip a float back.        */

  var num = function (v) {
    return (v === null || v === undefined || v === '') ? null : Number(v);
  };

  // en-IN gives 1,28,400 grouping, which is what the rest of the module shows.
  function int(value) {
    var n = num(value);
    return n === null ? '—' : n.toLocaleString('en-IN');
  }

  function money(value) {
    var n = num(value);
    if (n === null) { return '—'; }
    return '₹' + n.toLocaleString('en-IN', { minimumFractionDigits: 2,
                                             maximumFractionDigits: 2 });
  }

  /**
   * Rupees at dashboard scale. A freight bill runs to eight digits and would
   * blow out a KPI tile, so anything from a lakh up is abbreviated the way
   * Indian finance reads it — ₹4.２Cr, ₹18.6L — and only smaller figures keep
   * their full grouping.
   */
  function moneyShort(value) {
    var n = num(value);
    if (n === null) { return '—'; }
    var abs = Math.abs(n);
    var sign = n < 0 ? '-' : '';
    if (abs >= 1e7) { return sign + '₹' + (abs / 1e7).toFixed(2) + ' Cr'; }
    if (abs >= 1e5) { return sign + '₹' + (abs / 1e5).toFixed(2) + ' L'; }
    return sign + '₹' + abs.toLocaleString('en-IN', { maximumFractionDigits: 0 });
  }

  function qty(value) {
    var n = num(value);
    if (n === null) { return '—'; }
    return n.toLocaleString('en-IN', { minimumFractionDigits: 0,
                                       maximumFractionDigits: 3 });
  }

  function pct(value, dp) {
    var n = num(value);
    return n === null ? '—' : n.toFixed(dp === undefined ? 1 : dp) + '%';
  }

  function days(value) {
    var n = num(value);
    return n === null ? '—' : n.toFixed(1) + ' d';
  }

  function dateText(value) {
    if (!value) { return '—'; }
    var d = new Date(value);
    if (isNaN(d)) { return esc(value); }
    return d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short',
                                           year: 'numeric' });
  }

  function timeText(value) {
    if (!value) { return '—'; }
    var d = new Date(value);
    if (isNaN(d)) { return esc(value); }
    return d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });
  }

  /** Append query params to a URL, skipping empty ones. */
  function withParams(url, params) {
    if (!url) { return '#'; }
    var pairs = [];
    Object.keys(params || {}).forEach(function (k) {
      var v = params[k];
      if (v === null || v === undefined || v === '') { return; }
      pairs.push(encodeURIComponent(k) + '=' + encodeURIComponent(v));
    });
    if (!pairs.length) { return url; }
    return url + (url.indexOf('?') === -1 ? '?' : '&') + pairs.join('&');
  }

  function debounce(fn, ms) {
    var t;
    return function () {
      var args = arguments;
      clearTimeout(t);
      t = setTimeout(function () { fn.apply(null, args); }, ms);
    };
  }

  return {
    $: $, esc: esc, api: api, csrfToken: csrfToken, errorMessage: errorMessage,
    toast: toast, num: num, int: int, money: money, moneyShort: moneyShort,
    qty: qty, pct: pct, days: days, dateText: dateText, timeText: timeText,
    withParams: withParams, debounce: debounce,
  };
})();
