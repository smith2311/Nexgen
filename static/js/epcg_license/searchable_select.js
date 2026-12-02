/* ═══════════════════════════════════════════════════════════════════════
   searchable_select.js — turns <select data-searchable> into a type-to-filter
   dropdown.

   The original <select> stays in the form (hidden) and keeps its name, so
   what is posted does not change: picking an option here just sets the
   select's value. An option may carry data-search="…" with extra words to
   match on (a port's state and category, say) beyond its visible label.
═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  // The one floating list that is open, if any (see place() below). Kept here
  // so a single scroll / resize listener serves every select on the page.
  var openFloating = null;
  function follow() { if (openFloating) { openFloating(); } }
  window.addEventListener('scroll', follow, true);
  window.addEventListener('resize', follow);

  function enhance(select) {
    if (select.dataset.ssReady) { return; }
    select.dataset.ssReady = '1';

    var wrap = document.createElement('div');
    wrap.className = 'ss-wrap';
    var input = document.createElement('input');
    input.type = 'text';
    input.className = select.className + ' ss-input';
    input.autocomplete = 'off';
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-expanded', 'false');
    input.setAttribute('aria-label', select.getAttribute('aria-label') || 'Search');
    input.placeholder = select.dataset.placeholder || 'Type to search…';
    input.disabled = select.disabled;
    var list = document.createElement('ul');
    list.className = 'ss-list';
    list.setAttribute('role', 'listbox');

    select.parentNode.insertBefore(wrap, select);
    wrap.appendChild(input);
    wrap.appendChild(list);
    wrap.appendChild(select);
    select.hidden = true;

    var options = Array.prototype.filter.call(select.options, function (o) { return o.value; })
      .map(function (o) {
        return { value: o.value, label: o.textContent.trim(),
                 hay: (o.textContent + ' ' + (o.dataset.search || '')).toLowerCase() };
      });
    var active = -1;

    // Inside a scrolling grid the list would be clipped by the table's
    // overflow, so there it floats above the page instead, anchored to the
    // input and flipped upwards when there is no room below.
    var floating = !!select.closest('.wf-tbl-wrap');
    function place() {
      if (!floating) { return; }
      var r = input.getBoundingClientRect();
      var below = window.innerHeight - r.bottom;
      list.style.position = 'fixed';
      list.style.left = r.left + 'px';
      list.style.right = 'auto';
      list.style.width = Math.max(r.width, 260) + 'px';
      if (below < 260 && r.top > below) {
        list.style.top = 'auto';
        list.style.bottom = (window.innerHeight - r.top + 4) + 'px';
      } else {
        list.style.bottom = 'auto';
        list.style.top = (r.bottom + 4) + 'px';
      }
      openFloating = place;
    }

    function selectedLabel() {
      var o = select.options[select.selectedIndex];
      return o && o.value ? o.textContent.trim() : '';
    }

    function render(term) {
      var q = (term || '').toLowerCase().trim();
      var hits = options.filter(function (o) { return !q || o.hay.indexOf(q) !== -1; });
      list.innerHTML = '';
      if (!hits.length) {
        var none = document.createElement('li');
        none.className = 'ss-empty';
        none.textContent = 'No match';
        list.appendChild(none);
      }
      hits.forEach(function (o) {
        var li = document.createElement('li');
        li.className = 'ss-opt' + (o.value === select.value ? ' is-selected' : '');
        li.setAttribute('role', 'option');
        li.dataset.value = o.value;
        li.textContent = o.label;
        list.appendChild(li);
      });
      active = -1;
    }

    function open() {
      render('');
      place();
      wrap.classList.add('open');
      input.setAttribute('aria-expanded', 'true');
      input.select();
    }

    function close() {
      if (openFloating === place) { openFloating = null; }
      wrap.classList.remove('open');
      input.setAttribute('aria-expanded', 'false');
      input.value = selectedLabel();
    }

    function choose(value) {
      select.value = value;
      select.dispatchEvent(new Event('change', { bubbles: true }));
      close();
    }

    function highlight(i) {
      var items = list.querySelectorAll('.ss-opt');
      if (!items.length) { return; }
      active = (i + items.length) % items.length;
      items.forEach(function (li, n) { li.classList.toggle('is-active', n === active); });
      items[active].scrollIntoView({ block: 'nearest' });
    }

    input.value = selectedLabel();
    input.addEventListener('focus', open);
    input.addEventListener('input', function () {
      place();
      wrap.classList.add('open');
      render(input.value);
    });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') { e.preventDefault(); highlight(active + 1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); highlight(active - 1); }
      else if (e.key === 'Enter') {
        var items = list.querySelectorAll('.ss-opt');
        var pick = items[active] || (items.length === 1 ? items[0] : null);
        if (pick) { e.preventDefault(); choose(pick.dataset.value); }
      } else if (e.key === 'Escape') { close(); input.blur(); }
    });
    // mousedown, not click: it fires before the input's blur closes the list.
    list.addEventListener('mousedown', function (e) {
      var li = e.target.closest('.ss-opt');
      if (li) { e.preventDefault(); choose(li.dataset.value); }
    });
    input.addEventListener('blur', close);
  }

  function init() {
    document.querySelectorAll('select[data-searchable]').forEach(enhance);
  }

  // For selects added after load, such as a new grid row.
  window.epcgSearchableSelect = enhance;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
