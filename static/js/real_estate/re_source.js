/* ═══════════════════════════════════════════════════════════════════════
   re_source.js — the All / Live / Uploaded switch on the Real Estate
   dashboard's Property Portfolio.

   The portfolio endpoints read ``source``: "live" is the RealEstateHandler.ashx
   register, "uploaded" the Real Estate Master table, nothing is both merged.
   gsp_dashboard.js adds this file's query() to every cards and panel request
   (GSP_DASH.baseQuery) and redraws on a "gsp:reload" event.

   Loaded before gsp_dashboard.js, so the first request already carries the
   remembered choice.
═══════════════════════════════════════════════════════════════════════ */
window.RESource = (function () {
  'use strict';

  var KEY = 're_dashboard_source';
  var CHOICES = ['all', 'live', 'uploaded'];

  function stored() {
    try {
      var saved = localStorage.getItem(KEY);
      return CHOICES.indexOf(saved) > -1 ? saved : 'all';
    } catch (e) {
      return 'all';    // private window or blocked storage
    }
  }

  var value = stored();

  function paint() {
    document.querySelectorAll('[data-source]').forEach(function (b) {
      var on = b.dataset.source === value;
      b.classList.toggle('is-active', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
  }

  function set(next) {
    if (CHOICES.indexOf(next) === -1 || next === value) { return; }
    value = next;
    try { localStorage.setItem(KEY, value); } catch (e) { /* ignore */ }
    paint();
    document.dispatchEvent(new CustomEvent('gsp:reload'));
  }

  document.addEventListener('DOMContentLoaded', function () {
    paint();
    document.querySelectorAll('[data-source]').forEach(function (b) {
      b.addEventListener('click', function () { set(b.dataset.source); });
    });
  });

  return {
    value: function () { return value; },
    query: function () { return value === 'all' ? '' : 'source=' + value; },
  };
})();
