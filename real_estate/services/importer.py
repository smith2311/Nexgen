"""Excel import: parse, validate, stage a preview, then commit.

Follows the logistics upload/preview/confirm flow — a token in the session holds
the parsed rows between the preview and the confirm, so the file is read once
and the user commits exactly what they were shown.

Validation is per row. One bad row never stops the rest: it is marked with its
own error messages, shown in red in the preview, and skipped on commit.
"""
import secrets
from datetime import date
from decimal import Decimal

from django.db import DatabaseError, transaction
from django.db.models import Q

from .. import constants as C
from ..models import (
    RealEstateAuditLog, RealEstateMaster, RealEstatePayment,
)
from . import audit, excel

SESSION_KEY_MASTER = 're_import_master'
SESSION_KEY_PAYMENT = 're_import_payment'

# Rows held in the session for the preview. The session is cookie-backed in
# some deployments, so a 20k-row file must not be parked in it wholesale.
MAX_PREVIEW_ROWS = 2000


def _serialisable(value):
    if isinstance(value, date):
        return value.isoformat()
    if value is None:
        return None
    return str(value)


# Session storage is JSON, so everything comes back as a string. These put the
# types back before the values reach a model, keyed off the same column specs
# that parsed them. Without this, a DateField would be handed "2026-08-01" and a
# blank optional choice would be handed None — the first only works by accident,
# the second violates NOT NULL on a blank=True CharField.
_TEXTUAL_KINDS = {'text', 'choice', 'amount_or_text'}


def _restore(data, columns):
    """Session-round-tripped row data back to real Python types."""
    spec = {c['key']: c for c in columns}
    out = {}

    for key, value in data.items():
        col = spec.get(key)
        if col is None:                       # vendor_id, added during validation
            out[key] = value
            continue

        kind = col['kind']
        if kind == 'date':
            out[key] = date.fromisoformat(value) if value else None
        elif kind == 'decimal':
            out[key] = Decimal(value) if value not in (None, '') else None
        elif kind in _TEXTUAL_KINDS:
            # A blank optional column must be '' rather than None: these all map
            # to CharFields declared blank=True, not null=True.
            out[key] = '' if value is None else value
        else:
            out[key] = value

    # A column absent from the sheet entirely never reached `data`. Fill the
    # textual ones so the model does not fall back to None.
    for col in columns:
        if col['kind'] in _TEXTUAL_KINDS and col['key'] not in out:
            out[col['key']] = ''

    return out


# ─────────────────────────────────────────────
# MASTER
# ─────────────────────────────────────────────
def _existing_master_keys(rows):
    """``{(country, city, landlord) lowercased: Sr. No.}`` for the file's countries.

    One query for the whole file. Each row used to run its own three-way
    __iexact lookup — no index can serve that, so a 2,000-row preview was 2,000
    sequential scans of the master. Narrowed to the countries the file names;
    the lowest Sr. No. wins where the table already holds a duplicate.
    """
    countries = {str(r['data'].get('country', '')) for r in rows} - {''}
    if not countries:
        return {}
    match_country = Q()
    for country in countries:
        match_country |= Q(country__iexact=country)
    existing = {}
    for pk, country, city, landlord in (
            RealEstateMaster.objects.filter(match_country).order_by('pk')
            .values_list('pk', 'country', 'city', 'landlord_vendor')):
        existing.setdefault(
            ((country or '').lower(), (city or '').lower(), (landlord or '').lower()), pk)
    return existing


def validate_master_rows(rows):
    """Add cross-row and cross-table checks on top of the per-cell parsing."""
    existing = _existing_master_keys(rows)
    # Duplicates *within the file* are as much a problem as duplicates against
    # the table, and only this pass can see them.
    seen = {}
    for row in rows:
        d = row['data']
        key = (str(d.get('country', '')).lower(),
               str(d.get('city', '')).lower(),
               str(d.get('landlord_vendor', '')).lower())

        if not all(key):
            row['status'] = 'error' if row['errors'] else 'ok'
            continue

        if key in seen:
            row['errors'].append(
                'duplicate of row {} in this file (same country, city and '
                'landlord)'.format(seen[key]))
        else:
            seen[key] = row['row_no']

        match = existing.get(key)
        if match is not None:
            # Naming the existing row matters: "already exists" alone leaves a
            # user re-uploading the same file and getting the same silence.
            row['errors'].append(
                'already in the Real Estate Master as Sr. No. {} — edit that '
                'row instead, or change the country, city or landlord'
                .format(match))

        row['status'] = 'error' if row['errors'] else 'ok'
    return rows


def parse_master(file_obj):
    rows, error = excel.read_sheet(file_obj, excel.MASTER_COLUMNS, max_rows=MAX_PREVIEW_ROWS)
    if error:
        return None, error
    if not rows:
        return None, 'No data rows found below the header.'
    if len(rows) > MAX_PREVIEW_ROWS:
        # read_sheet stops one row past the limit, so the count is not known.
        return None, ('This file has more than {} rows. Please split it into '
                      'files of {} rows or fewer.'.format(MAX_PREVIEW_ROWS, MAX_PREVIEW_ROWS))
    return validate_master_rows(rows), None


def _db_message(exc):
    """The useful sentence out of a database error, without the SQL dump."""
    text = str(exc).strip()
    for line in text.splitlines():
        line = line.strip()
        if line and not line.upper().startswith(('LINE ', 'HINT:', 'CONTEXT:')):
            return line[:200]
    return text[:200]


@transaction.atomic
def commit_master(rows, user, filename=''):
    """Insert the valid rows.

    Each row gets its own savepoint. Validation cannot anticipate every
    constraint the database enforces, and without a savepoint a single
    unexpected rejection aborted the whole transaction — the user lost the good
    rows too and saw only a 500. Now the bad row is reported and the rest land.
    """
    imported = skipped = 0
    failures = []

    for row in rows:
        if row.get('status') != 'ok':
            skipped += 1
            continue

        d = _restore(row['data'], excel.MASTER_COLUMNS)
        try:
            with transaction.atomic():
                RealEstateMaster(created_by=user, updated_by=user, **d).save()
            imported += 1
        except (DatabaseError, ValueError, TypeError) as exc:
            skipped += 1
            failures.append({'row_no': row.get('row_no'),
                             'error': _db_message(exc)})

    audit.log(
        RealEstateAuditLog.ENTITY_PROPERTY, RealEstateAuditLog.ACTION_IMPORT,
        user, filename=filename,
        counts={'imported': imported, 'skipped': skipped,
                'failed': len(failures)},
        notes='Bulk import into Real Estate Master',
        object_label='{} properties'.format(imported))

    return {'imported': imported, 'skipped': skipped, 'failures': failures}


# ─────────────────────────────────────────────
# PAYMENTS
# ─────────────────────────────────────────────
def validate_payment_rows(rows):
    """Resolve the vendor to a property and check invoice-number uniqueness.

    Vendor is a strict foreign key, so a name the Real Estate Master does not
    know is a row error rather than something to create on the fly. That is the
    trade for keeping the tracker and the master in step: the fix is to add the
    property first, and the preview says exactly that.
    """
    # One query for every vendor named in the file, rather than one per row.
    names = {str(r['data'].get('vendor', '')).strip() for r in rows}
    names.discard('')
    known = {}
    for prop in RealEstateMaster.objects.filter(landlord_vendor__in=names):
        known.setdefault(prop.landlord_vendor.strip().lower(), []).append(prop)

    existing = set(
        RealEstatePayment.objects
        .filter(invoice_no__in={str(r['data'].get('invoice_no', '')).strip()
                                for r in rows})
        .values_list('vendor_id', 'invoice_no'))

    seen = {}
    for row in rows:
        d = row['data']
        vendor = str(d.get('vendor', '')).strip()
        matches = known.get(vendor.lower(), [])

        if not vendor:
            pass  # already reported as a missing required field
        elif not matches:
            row['errors'].append(
                'vendor "{}" is not in the Real Estate Master — add the '
                'property first'.format(vendor[:40]))
        elif len(matches) > 1:
            # Narrow by country and city before giving up; the same landlord can
            # legitimately hold properties in several cities.
            narrowed = [p for p in matches
                        if p.country.lower() == str(d.get('country', '')).lower()
                        and p.city.lower() == str(d.get('city', '')).lower()]
            if len(narrowed) == 1:
                d['vendor_id'] = narrowed[0].pk
            else:
                row['errors'].append(
                    'vendor "{}" matches {} properties — set Country and City '
                    'to identify which'.format(vendor[:40], len(matches)))
        else:
            d['vendor_id'] = matches[0].pk

        prop_id = d.get('vendor_id')
        invoice_no = str(d.get('invoice_no', '')).strip()

        if prop_id and invoice_no:
            key = (prop_id, invoice_no)
            if key in seen:
                row['errors'].append(
                    'duplicate invoice number in this file (row {})'.format(seen[key]))
            else:
                seen[key] = row['row_no']
            if key in existing:
                row['errors'].append(
                    'invoice "{}" already recorded for this vendor'.format(
                        invoice_no[:30]))

        # A payment date before the invoice date is a typo, not a payment.
        inv, paid = d.get('invoice_date'), d.get('payment_date')
        if inv and paid and paid < inv:
            row['errors'].append('Payment Date is before Invoice Date')

        row['status'] = 'error' if row['errors'] else 'ok'
    return rows


def parse_payments(file_obj):
    rows, error = excel.read_sheet(file_obj, excel.PAYMENT_COLUMNS, max_rows=MAX_PREVIEW_ROWS)
    if error:
        return None, error
    if not rows:
        return None, 'No data rows found below the header.'
    if len(rows) > MAX_PREVIEW_ROWS:
        # read_sheet stops one row past the limit, so the count is not known.
        return None, ('This file has more than {} rows. Please split it into '
                      'files of {} rows or fewer.'.format(MAX_PREVIEW_ROWS, MAX_PREVIEW_ROWS))
    return validate_payment_rows(rows), None


@transaction.atomic
def commit_payments(rows, user, filename=''):
    """Insert the valid invoices. Per-row savepoints, as in commit_master."""
    imported = skipped = 0
    failures = []

    for row in rows:
        if row.get('status') != 'ok':
            skipped += 1
            continue

        d = _restore(row['data'], excel.PAYMENT_COLUMNS)
        d.pop('vendor', None)          # resolved to vendor_id during validation
        d.pop('total_due', None)       # recalculated by the model

        try:
            with transaction.atomic():
                RealEstatePayment(
                    vendor_id=d.pop('vendor_id'),
                    payment_status=(d.pop('payment_status', None)
                                    or C.STATUS_PENDING),
                    created_by=user, updated_by=user,
                    **d).save()        # save() recalculates total_due + status
            imported += 1
        except (DatabaseError, ValueError, TypeError, KeyError) as exc:
            skipped += 1
            failures.append({'row_no': row.get('row_no'),
                             'error': _db_message(exc)})

    audit.log(
        RealEstateAuditLog.ENTITY_PAYMENT, RealEstateAuditLog.ACTION_IMPORT,
        user, filename=filename,
        counts={'imported': imported, 'skipped': skipped,
                'failed': len(failures)},
        notes='Bulk import into Payment Tracker',
        object_label='{} invoices'.format(imported))

    return {'imported': imported, 'skipped': skipped, 'failures': failures}


# ─────────────────────────────────────────────
# SESSION STAGING
# ─────────────────────────────────────────────
def stage(request, key, rows, filename):
    """Park a parsed preview under a fresh token."""
    token = secrets.token_urlsafe(16)
    request.session[key] = {
        'token': token,
        'filename': filename,
        'rows': [{'row_no': r['row_no'],
                  'data': {k: _serialisable(v) for k, v in r['data'].items()},
                  'errors': r['errors'],
                  'status': r['status']} for r in rows],
    }
    request.session.modified = True
    return token


def staged(request, key, token):
    """(rows, filename, error) for a token, or an explanation of why not."""
    preview = request.session.get(key)
    if not preview:
        return None, '', 'The preview has expired. Please upload the file again.'
    if preview.get('token') != token:
        return None, '', 'This preview no longer matches. Please upload again.'
    return preview['rows'], preview.get('filename', ''), None


def clear(request, key):
    request.session.pop(key, None)
    request.session.modified = True


def summarise(rows):
    ok = sum(1 for r in rows if r.get('status') == 'ok')
    return {'total': len(rows), 'valid': ok, 'invalid': len(rows) - ok}
