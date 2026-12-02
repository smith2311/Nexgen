"""Aggregates for the portfolio half of the Real Estate dashboard.

The in-memory twin of global_service_procurement/services/analytics.py: the
same cards / panel / filter-options payloads, so gsp_dashboard.js draws them
unchanged, but computed over the list portfolio_source.fetch_rows() returns
rather than a queryset. A few hundred rows, so a pass in Python per panel is
cheaper than anything clever.

Every group carries every metric (rent, properties, area), as the GSP panel
endpoint does, so switching a panel's metric or chart type is a redraw in the
browser rather than another request. ``saving`` and ``saving_in_percent`` are
present but empty only because the script's row shape has them; the page
turns those columns off.

``lookups`` is portfolio_source.fetch_lookups(): ``{"country": {id: name},
"state": {id: name}}``. A dimension or filter with a ``lookup`` carries the
name as each group's ``label`` while ``name`` stays the id, because the id is
what a click or a ticked box filters on.
"""
import re
from collections import Counter
from datetime import timedelta

from django.utils import timezone

from .. import constants as C

_BUCKET_ORDER = {label: i for i, (_k, label, *_rest) in enumerate(C.LEASE_BUCKETS)}


def _natural(value):
    """Ids and years by number, buckets in bucket order, the rest by name."""
    text = str(value or '')
    if text in _BUCKET_ORDER:
        return (0, _BUCKET_ORDER[text], '')
    if text.isdigit():
        return (1, int(text), '')
    return (2, 0, text.casefold())


def _money(value):
    return '{:.2f}'.format(value or 0)


# ─────────────────────────────────────────────
# FILTERS
# ─────────────────────────────────────────────
def _values(params, name):
    raw = params.getlist(name) if hasattr(params, 'getlist') else [params.get(name)]
    seen, out = set(), []
    for value in raw:
        value = (value or '').strip()
        if value and value.casefold() not in seen:
            seen.add(value.casefold())
            out.append(value)
    return out


def apply_filters(rows, params, filters):
    """OR within one filter, AND across filters; case-insensitive."""
    for spec in filters:
        wanted = {v.casefold() for v in _values(params, spec['name'])}
        if not wanted:
            continue
        blank = (spec.get('blank_label') or '').casefold()
        field = spec['field']
        rows = [r for r in rows
                if (r[field] or '').casefold() in wanted
                or (blank and not r[field] and blank in wanted)]
    return rows


# ─────────────────────────────────────────────
# CARDS
# ─────────────────────────────────────────────
def cards(rows):
    today = timezone.localdate()
    horizon = today + timedelta(days=365)
    live = [r for r in rows if r['agreement_status'].casefold() == 'live']
    return {
        'row_count': len(rows),
        # Read only by a GSP page that keeps its purchase cards; this one
        # turns them off.
        'total_order_value': '0', 'total_saving': '0', 'saving_in_percent': None,
        'extra': {
            'live': len(live),
            'expiring_12m': sum(1 for r in live if r['end_date']
                                and today <= r['end_date'] <= horizon),
            'live_past_end': sum(1 for r in live if r['end_date']
                                 and r['end_date'] < today),
            'rent': _money(sum(r['rent'] for r in rows)),
            'area': _money(sum(r['area'] for r in rows)),
            'countries': len({r['country'] for r in rows if r['country']}),
        },
    }


# ─────────────────────────────────────────────
# PANELS
# ─────────────────────────────────────────────
def _groups(rows, dimension):
    field = dimension['field']
    blank_label = dimension.get('blank_label')
    groups = {}
    for r in rows:
        name = r[field] or blank_label
        if not name:
            # A blank is a data-quality gap, not a group — as on GSP.
            continue
        g = groups.setdefault(name, {'name': name, 'rows': 0, 'value': 0.0,
                                     'area': 0.0})
        g['rows'] += 1
        g['value'] += r['rent']
        g['area'] += r['area']
    return list(groups.values())


def _sort(groups, order):
    if order == 'chrono':
        groups.sort(key=lambda g: _natural(g['name']))
    elif order == 'name':
        groups.sort(key=lambda g: str(g.get('label') or g['name']).casefold())
    else:
        metric = 'rows' if order == 'rows' else 'value'
        groups.sort(key=lambda g: (-g[metric], _natural(g['name'])))
    return groups


def panel(rows, dimension, order=None, limit=None, lookups=None):
    order = order or dimension.get('order') or 'value'
    names = (lookups or {}).get(dimension.get('lookup'), {})
    groups = _groups(rows, dimension)
    for g in groups:
        g['label'] = names.get(g['name'], '')
    groups = _sort(groups, order)
    shown = groups[:limit] if limit else groups
    return {
        'dimension': dimension['name'],
        'label': dimension['label'],
        'order': order,
        'limit': limit,
        'rows': [{
            'name': g['name'],
            'label': g['label'],
            'value': _money(g['value']),
            'area': _money(g['area']),
            'rows': g['rows'],
            'saving': '0',
            'saving_in_percent': None,
        } for g in shown],
        'cards': cards(rows),
        'group_count': len(groups),
    }


def filter_options(rows, filters, lookups=None):
    """Distinct values per filter over the unfiltered register.

    A looked-up filter is sorted by name and its names go in ``labels``, the
    key the GSP filter popup reads them from; the values stay ids.

    A filter with a ``parent`` also gets ``parents[name]``: the parent filter's
    name and ``{value: parent value}`` from the master (``<lookup>_parent``),
    so the popup can list only the States of the Countries ticked. A value the
    master does not link takes the parent value most of its rows carry, which
    is how a Country gets its Region: the country master has none.
    """
    fields = {f['name']: f['field'] for f in filters}
    out, labels, parents = {}, {}, {}
    for spec in filters:
        field = spec['field']
        names = (lookups or {}).get(spec.get('lookup'), {})
        values = sorted({r[field] for r in rows if r[field]},
                        key=lambda v: _natural(names.get(v, v)))
        if spec.get('blank_label') and any(not r[field] for r in rows):
            values.append(spec['blank_label'])
        out[spec['name']] = values
        named = {v: names[v] for v in values if v in names}
        if named:
            labels[spec['name']] = named
        if spec.get('parent'):
            links = (lookups or {}).get(spec.get('lookup', '') + '_parent', {})
            seen = {}
            parent_field = fields[spec['parent']]
            for r in rows:
                if r[field] and r[parent_field]:
                    seen.setdefault(r[field], Counter())[r[parent_field]] += 1
            parents[spec['name']] = {
                'filter': spec['parent'],
                'values': {v: links[v] if v in links else seen[v].most_common(1)[0][0]
                           for v in values if v in links or v in seen},
            }
    out['labels'] = labels
    out['parents'] = parents
    return out


# ─────────────────────────────────────────────
# LIVE TABLE
# ─────────────────────────────────────────────
# Fields that arrive as ids and have a master to name them.
_NAMED_FIELDS = ('country', 'state', 'division')


def table_rows(rows, lookups=None):
    """The register as the Live Data table shows it: country, state and
    division as names (an id no master knows stays the id), dates as ISO
    text. New dicts, so the cached rows are left untouched."""
    lookups = lookups or {}
    out = []
    for r in rows:
        row = dict(r)
        for field in _NAMED_FIELDS:
            row[field] = lookups.get(field, {}).get(r[field], r[field])
        for field in ('start_date', 'end_date'):
            row[field] = r[field].isoformat() if r[field] else ''
        out.append(row)
    return out


def _search_text(value):
    """A value as the Live Data search sees it: JSON's ``1234.0`` reaches
    the page as ``1234``, so a whole float is matched without its ``.0``."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _text_key(value):
    """Case-blind, with runs of digits compared as numbers (``A2`` < ``A10``),
    as the page's localeCompare(..., {numeric: true}) orders them."""
    parts = re.split(r'(\d+)', str(value or '').casefold())
    return [int(p) if i % 2 else p for i, p in enumerate(parts)]


def _number_key(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def filter_table_rows(rows, columns, search='', filters=None, sort='',
                      direction='asc'):
    """``table_rows`` narrowed and ordered exactly as re_live.js does it, so
    the Live Data export holds the rows the page is showing.

    ``search`` is matched against every column's value; ``filters`` is
    ``{column key: [ticked values]}`` and an empty list means that column is
    not filtered; ``sort`` must be a column key or the order is left alone.
    """
    needle = (search or '').strip().casefold()
    active = {k: set(v) for k, v in (filters or {}).items() if v}

    def keep(row):
        if needle:
            text = ' '.join(_search_text(row.get(c['key'])) for c in columns
                            if row.get(c['key']) is not None).casefold()
            if needle not in text:
                return False
        return all((row.get(k) or '') in values for k, values in active.items())

    out = [r for r in rows if keep(r)]
    col = next((c for c in columns if c['key'] == sort), None)
    if col:
        numeric = col.get('type') in ('num', 'money')
        out.sort(key=lambda r: (_number_key if numeric else _text_key)(r.get(col['key'])),
                 reverse=direction == 'desc')
    return out
