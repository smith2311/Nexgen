"""3PL consignment — stock ledger, consumption and lot expiry.

Stock is never stored. It is replayed, in date order, from two sources that
never overwrite each other:

  * shipment lines (the current copy of every delivery note, from uploads)
    bring stock in; lines marked RETURN take it out;
  * consumption entries (typed on the dashboard) take out what was used in
    surgery, and returns marked on the dashboard what a hospital handed back.

A marked return is the early word of a return the 3PL report will show later:
the RETURN line that report brings for the same hospital, product, lot and
serial, dated on or after the mark, settles it instead of taking the units out
a second time (match_returns).

A new upload can therefore only add or correct shipments — consumption is a
separate table that no upload touches, so the balance carries over.

Every lot keeps the identity  shipped − out − used = on hand,  where "out" is
a return, or a serial that was shipped on to another hospital. Nothing is
clamped at zero: a negative on-hand figure is a real gap in the data and is
shown as one.

Shipping ageing — how long the stock on hand has been at the hospital — is
read from the same replay. A serial ages from the day it arrived; units
without a serial are kept as arrival batches and leave first in, first out,
so what is left is always the most recently shipped.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.apps import apps
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from . import audit
from .models import Consignee, Consumption, LotExpiry, ShipmentLine, StockReturn

EXPIRY_SOON_DAYS = 90
EXPIRY_URGENT_DAYS = 30
# Shipping-age buckets: (upper limit in days, label); None = no upper limit.
AGE_BUCKETS = [(30, "0–30"), (60, "31–60"), (90, "61–90"), (180, "91–180"), (None, "180+")]


@dataclass
class LotStock:
    """One lot of one product at one hospital (display-name group)."""

    hospital: str
    item_code: str
    lot: str
    item_description: str = ""
    country: str = ""
    shipped: int = 0
    out: int = 0
    used: int = 0
    loose: int = 0  # units without a serial number on hand (may go negative)
    serials: dict = field(default_factory=dict)  # serial → date it arrived here
    first_in: date = None
    batches: list = field(default_factory=list)  # [arrival date, units] of loose units on hand, oldest first

    @property
    def on_hand(self):
        return len(self.serials) + self.loose

    def take(self, qty):
        """Loose units leave first in, first out."""
        while qty > 0 and self.batches:
            batch = self.batches[0]
            gone = min(qty, batch[1])
            batch[1] -= gone
            qty -= gone
            if not batch[1]:
                self.batches.pop(0)

    def holdings(self):
        """(arrival date, units) for everything on hand: each serial, and each batch of loose units."""
        return [(when, 1) for when in self.serials.values()] + [(when, qty) for when, qty in self.batches]


@dataclass
class Move:
    """One change to a hospital's stock: kind is "in", "used" or "out" (returned, or shipped on)."""

    when: date
    hospital: str
    kind: str
    qty: int
    item_code: str = ""
    item_description: str = ""
    lot: str = ""
    serial: str = ""
    ref: str = ""  # delivery note, the consumption entry's id, or "Marked return N"


@dataclass
class Ledger:
    lots: dict  # (hospital, item_code, lot) → LotStock
    moves: list  # Move records, in date order
    consumed_serials: set  # (hospital, serial)
    conflicts: list  # consumption entries that no longer match stock
    settled: dict = field(default_factory=dict)  # marked return id → [[delivery note, units]] on 3PL reports
    gone: set = field(default_factory=set)  # marked returns of a serial a later upload moved elsewhere

    def for_hospital(self, hospital):
        return [s for (h, _, _), s in self.lots.items() if h == hospital]


def _sort_key(event):
    when, rank, tiebreak, _kind, _obj = event
    return (when, rank, tiebreak)


def _dn_key(line):
    dn = line.delivery_note
    return (0, int(dn), "", line.row_number) if dn.isdigit() else (1, 0, dn, line.row_number)


def match_returns(lines, returns):
    """Settle marked returns against the RETURN lines of 3PL reports, so the units go out once.

    A marked return is settled by RETURN lines of the same hospital, product,
    lot and serial dated on or after it, oldest first. Returns (settled:
    marked return id → [[delivery note, units]], absorbed: line id → units of
    that line a marked return already took out).
    """
    pool = defaultdict(list)  # (hospital, item, lot, serial) → [[line, units not yet matched]]
    for ln in sorted((ln for ln in lines if ln.is_return), key=lambda ln: (ln.ship_date, _dn_key(ln))):
        pool[(ln.consignee.display_name, ln.item_code, ln.lot, ln.serial_number)].append([ln, ln.quantity])
    settled, absorbed = {}, defaultdict(int)
    for mark in sorted(returns, key=lambda r: (r.return_date, r.id)):
        want = mark.quantity
        for slot in pool.get((mark.consignee.display_name, mark.item_code, mark.lot, mark.serial_number), ()):
            line, left = slot
            if want <= 0:
                break
            if left <= 0 or line.ship_date < mark.return_date:
                continue
            take = min(want, left)
            slot[1] -= take
            want -= take
            absorbed[line.id] += take
            settled.setdefault(mark.id, []).append([line.delivery_note, take])
    return settled, dict(absorbed)


def build_ledger(lines, consumptions, until=None, returns=()):
    """Replay shipments, consumption and marked returns up to and including `until` (all when None).

    lines: ShipmentLine with consignee loaded; consumptions and returns: the
    non-void Consumption and StockReturn entries, with consignee loaded.
    """
    settled, absorbed = match_returns(lines, returns)
    events = [(ln.ship_date, 0, _dn_key(ln), "line", ln) for ln in lines]
    events += [(c.consumption_date, 1, (0, c.id, "", 0), "use", c) for c in consumptions]
    # After the day's lines, so a unit can go back on the day it arrived.
    events += [(r.return_date, 2, (0, r.id, "", 0), "return", r) for r in returns]
    events.sort(key=_sort_key)

    lots = {}
    moves = []
    where = {}  # serial → lot key where it is on hand now
    consumed = set()
    conflicts = []
    gone = set()

    def stock(hospital, obj):
        key = (hospital, obj.item_code, obj.lot)
        if key not in lots:
            lots[key] = LotStock(hospital, obj.item_code, obj.lot, obj.item_description, obj.consignee.country)
        return lots[key]

    def move(when, hospital, kind, qty, obj, ref):
        moves.append(Move(when, hospital, kind, qty, obj.item_code, obj.item_description, obj.lot,
                          obj.serial_number, ref))

    def leave(serial, when, obj, ref):
        """The serial left wherever it was on hand (shipped on, or returned)."""
        key = where.pop(serial, None)
        if key:
            lot = lots[key]
            lot.serials.pop(serial, None)
            lot.out += 1
            move(when, key[0], "out", 1, obj, ref)

    for when, _rank, _tie, kind, obj in events:
        if until and when > until:
            break
        hospital = obj.consignee.display_name
        lot = stock(hospital, obj)
        if kind == "line":
            ref = obj.delivery_note
        elif kind == "use":
            ref = str(obj.id)
        else:
            ref = f"Marked return {obj.id}"
        if kind == "line" and not obj.is_return:
            lot.shipped += obj.quantity
            lot.first_in = min(filter(None, (lot.first_in, when)))
            move(when, hospital, "in", obj.quantity, obj, ref)
            if obj.serial_number:
                leave(obj.serial_number, when, obj, ref)
                where[obj.serial_number] = (hospital, obj.item_code, obj.lot)
                lot.serials[obj.serial_number] = when
            else:
                lot.loose += obj.quantity
                lot.batches.append([when, obj.quantity])
        elif kind == "line":  # a return on a 3PL report
            if obj.serial_number:
                leave(obj.serial_number, when, obj, ref)  # nothing to do if a marked return took it already
            else:
                qty = obj.quantity - absorbed.get(obj.id, 0)
                if qty:
                    lot.out += qty
                    lot.loose -= qty
                    lot.take(qty)
                    move(when, hospital, "out", qty, obj, ref)
        elif kind == "return":  # marked on the dashboard
            if obj.serial_number:
                if where.get(obj.serial_number) == (hospital, obj.item_code, obj.lot):
                    leave(obj.serial_number, when, obj, ref)
                elif obj.id not in settled:
                    gone.add(obj.id)
            else:
                lot.out += obj.quantity
                lot.loose -= obj.quantity
                lot.take(obj.quantity)
                move(when, hospital, "out", obj.quantity, obj, ref)
        else:  # consumption
            lot.used += obj.quantity
            move(when, hospital, "used", obj.quantity, obj, ref)
            if obj.serial_number and lot.serials.pop(obj.serial_number, None):
                where.pop(obj.serial_number, None)
                consumed.add((hospital, obj.serial_number))
            else:
                if obj.serial_number:
                    # Valid when entered, but a later upload moved the serial
                    # elsewhere. Keep the identity and surface the gap.
                    conflicts.append(obj)
                lot.loose -= obj.quantity
                lot.take(obj.quantity)
    return Ledger(lots, moves, consumed, conflicts, settled, gone)


# ── Shipping ageing ──────────────────────────────────────────────────────────
def age_bucket(days):
    """Index into AGE_BUCKETS for an age in days."""
    return next(i for i, (limit, _) in enumerate(AGE_BUCKETS) if limit is None or days <= limit)


def lot_ageing(lot, today=None):
    """How long a lot's stock on hand has been at the hospital.

    oldest_in: arrival of its oldest unit on hand; age_days: that unit's age;
    avg_age_days: the unit-weighted mean; buckets: units per AGE_BUCKETS.
    """
    today = today or timezone.localdate()
    held = lot.holdings()
    units = sum(qty for _, qty in held)
    buckets = [0] * len(AGE_BUCKETS)
    total = 0
    for when, qty in held:
        days = max((today - when).days, 0)
        buckets[age_bucket(days)] += qty
        total += days * qty
    oldest = min((when for when, _ in held), default=None)
    return {
        "oldest_in": oldest,
        "age_days": max((today - oldest).days, 0) if oldest else None,
        "avg_age_days": round(total / units) if units else None,
        "buckets": buckets,
    }


def current_ledger(until=None, consignee_filter=None, without=None):
    """The ledger of the latest data. `without`: a Consumption or StockReturn left out (the one being edited)."""
    lines = ShipmentLine.objects.filter(is_current=True).select_related("consignee")
    consumptions = Consumption.objects.filter(voided=False).select_related("consignee")
    returns = StockReturn.objects.filter(voided=False).select_related("consignee")
    if consignee_filter is not None:
        lines = lines.filter(consignee__in=consignee_filter)
        consumptions = consumptions.filter(consignee__in=consignee_filter)
        returns = returns.filter(consignee__in=consignee_filter)
    if isinstance(without, Consumption):
        consumptions = consumptions.exclude(pk=without.pk)
    elif isinstance(without, StockReturn):
        returns = returns.exclude(pk=without.pk)
    return build_ledger(list(lines), list(consumptions), until, list(returns))


# ── Monthly balance ──────────────────────────────────────────────────────────
def month_bounds(month):
    """'2026-10' → (date(2026,10,1), date(2026,10,31)); falsy → (None, None) = all time."""
    if not month:
        return None, None
    year, mon = (int(x) for x in month.split("-"))
    start = date(year, mon, 1)
    end = (date(year + mon // 12, mon % 12 + 1, 1)) - timedelta(days=1)
    return start, end


def monthly_balance(ledger, month, hospitals=None):
    """Per hospital: opening + added − used − out = closing for one month (or all time)."""
    start, end = month_bounds(month)
    rows = defaultdict(lambda: {"opening": 0, "added": 0, "used": 0, "out": 0})
    sign = {"in": 1, "used": -1, "out": -1}
    column = {"in": "added", "used": "used", "out": "out"}
    for m in ledger.moves:
        if hospitals is not None and m.hospital not in hospitals:
            continue
        row = rows[m.hospital]
        if start and m.when < start:
            row["opening"] += sign[m.kind] * m.qty
        elif not end or m.when <= end:
            row[column[m.kind]] += m.qty
    out = []
    for hospital, row in rows.items():
        row["closing"] = row["opening"] + row["added"] - row["used"] - row["out"]
        if any(row.values()):
            out.append({"hospital": hospital, **row})
    return sorted(out, key=lambda r: r["hospital"].casefold())


# ── Expiry ───────────────────────────────────────────────────────────────────
def expiry_map():
    return {(e.item_code, e.lot): e.expiry_date for e in LotExpiry.objects.all()}


def expiry_tier(expiry, today=None):
    if not expiry:
        return ""
    days = (expiry - (today or timezone.localdate())).days
    if days < 0:
        return "expired"
    if days <= EXPIRY_URGENT_DAYS:
        return "urgent"
    if days <= EXPIRY_SOON_DAYS:
        return "soon"
    return "ok"


def save_lot_expiry(item_code, lot, expiry, source, user=None):
    """Upsert a lot's expiry. A hand-entered date is not overwritten by a label scan."""
    existing = LotExpiry.objects.filter(item_code=item_code, lot=lot).first()
    if existing and source == "label" and existing.source == "manual":
        return existing
    obj, _ = LotExpiry.objects.update_or_create(
        item_code=item_code,
        lot=lot,
        defaults={"expiry_date": expiry, "source": source, "updated_by": user},
    )
    return obj


def set_lot_expiry(data, user):
    item_code = str(data.get("item_code") or "").strip()
    lot = str(data.get("lot") or "").strip()
    if not item_code or not lot:
        raise ValueError("Product and lot are required.")
    raw = str(data.get("expiry_date") or "").strip()
    if not raw:
        LotExpiry.objects.filter(item_code=item_code, lot=lot).delete()
        return None
    try:
        expiry = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError("Expiry date must be a date (YYYY-MM-DD).") from exc
    return save_lot_expiry(item_code, lot, expiry, "manual", user)


# ── Consumption ──────────────────────────────────────────────────────────────
def _text(data, key, limit):
    return " ".join(str(data.get(key) or "").split())[:limit]


def _group_consignee(hospital):
    """The consignee row a new entry hangs on: the group's busiest spelling."""
    rows = list(Consignee.objects.select_for_update().filter(display_name=hospital))
    if not rows:
        raise ValueError(f"No 3PL hospital called {hospital!r}.")
    counts = {
        c["consignee"]: c["n"]
        for c in ShipmentLine.objects.filter(consignee__in=rows, is_current=True)
        .values("consignee")
        .annotate(n=Count("id"))
    }
    return max(rows, key=lambda c: (counts.get(c.id, 0), -c.id))


def _check_take(data, date_key, date_word, without=None):
    """Check units leaving a hospital's stock — used in surgery, or handed back — against the ledger.

    `without`: the entry being edited, left out of the replay so its own units
    count as on hand. Returns (consignee, lot, serial, quantity, date).
    """
    hospital = _text(data, "hospital", 255)
    item_code = _text(data, "item_code", 50)
    lot_code = _text(data, "lot", 100)
    serial = _text(data, "serial_number", 100)
    if not hospital or not item_code:
        raise ValueError("Choose the hospital and the product.")
    consignee = _group_consignee(hospital)  # also locks the group against a parallel entry

    try:
        quantity = int(data.get("quantity") or 1)
    except (TypeError, ValueError) as exc:
        raise ValueError("Quantity must be a whole number.") from exc
    if quantity < 1:
        raise ValueError("Quantity must be at least 1.")
    try:
        when = date.fromisoformat(str(data.get(date_key) or ""))
    except ValueError as exc:
        raise ValueError(f"Enter the {date_word}.") from exc
    if when > timezone.localdate():
        raise ValueError(f"The {date_word} cannot be in the future.")

    ledger = current_ledger(without=without)
    lot = ledger.lots.get((hospital, item_code, lot_code))
    if lot is None or not lot.shipped:
        raise ValueError(f"Lot {lot_code or '(none)'} of this product was never shipped to {hospital}.")
    if lot.first_in > timezone.localdate():
        raise ValueError(f"Lot {lot_code} is not at {hospital} yet: its delivery note is dated "
                         f"{lot.first_in:%d.%m.%Y}, after today. Correct the note's ship date, or record "
                         "this on or after that day.")
    if when < lot.first_in:
        raise ValueError(f"Lot {lot_code} first reached {hospital} on {lot.first_in:%d.%m.%Y} — "
                         f"the {date_word} cannot be earlier.")
    if serial:
        if serial not in lot.serials:
            raise ValueError(f"Serial {serial} is not on hand at {hospital}.")
        if when < lot.serials[serial]:
            raise ValueError(f"Serial {serial} reached {hospital} on {lot.serials[serial]:%d.%m.%Y} — "
                             f"the {date_word} cannot be earlier.")
        quantity = 1
    elif lot.loose < quantity:
        if lot.serials and lot.loose <= 0:
            raise ValueError("This lot is tracked by serial number — choose the serial number.")
        raise ValueError(f"Only {max(lot.loose, 0)} unit(s) of lot {lot_code} on hand at {hospital}.")
    return consignee, lot, serial, quantity, when


def _user(user):
    return user if getattr(user, "is_authenticated", False) else None


@transaction.atomic
def record_consumption(data, user, upload=None):
    """Validate a surgery-use entry against current stock and save it (`upload`: the usage sheet it came from)."""
    consignee, lot, serial, quantity, used_on = _check_take(data, "consumption_date", "surgery date")
    label = str(data.get("label_data") or "").strip()[:2000]
    entry = Consumption.objects.create(
        consignee=consignee,
        item_code=lot.item_code,
        item_description=lot.item_description,
        lot=lot.lot,
        serial_number=serial,
        quantity=quantity,
        consumption_date=used_on,
        patient_reference=_text(data, "patient_reference", 100),
        label_data=label,
        notes=_text(data, "notes", 500),
        upload=upload,
        recorded_by=_user(user),
    )
    label_expiry = str(data.get("label_expiry") or "")
    if label and label_expiry:
        try:
            save_lot_expiry(lot.item_code, lot.lot, date.fromisoformat(label_expiry), "label", entry.recorded_by)
        except ValueError:
            pass  # an unreadable expiry on the label never blocks the entry itself
    return entry


@transaction.atomic
def record_return(data, user):
    """Mark units a hospital handed back, checked against its stock like a surgery use."""
    consignee, lot, serial, quantity, returned_on = _check_take(data, "return_date", "return date")
    return StockReturn.objects.create(
        consignee=consignee,
        item_code=lot.item_code,
        item_description=lot.item_description,
        lot=lot.lot,
        serial_number=serial,
        quantity=quantity,
        return_date=returned_on,
        reason=_text(data, "reason", 500),
        label_data=str(data.get("label_data") or "").strip()[:2000],
        recorded_by=_user(user),
    )


@transaction.atomic
def edit_entry(entry, data, user):
    """A 3PL admin's change to a surgery use or a marked return, checked against stock again.

    The date, quantity, serial and the free text can change; the hospital,
    product and lot cannot (void the entry and record it again for that).
    Returns the changes, field → [before, after].
    """
    if entry.voided:
        raise ValueError("A voided entry cannot be edited.")
    is_use = isinstance(entry, Consumption)
    date_key = "consumption_date" if is_use else "return_date"
    texts = {"patient_reference": 100, "notes": 500} if is_use else {"reason": 500}
    check = {
        "hospital": entry.consignee.display_name,
        "item_code": entry.item_code,
        "lot": entry.lot,
        "serial_number": data.get("serial_number", entry.serial_number),
        "quantity": data.get("quantity", entry.quantity),
        date_key: data.get(date_key, getattr(entry, date_key).isoformat()),
    }
    _, _, serial, quantity, when = _check_take(
        check, date_key, "surgery date" if is_use else "return date", without=entry
    )
    after = {
        date_key: when,
        "quantity": quantity,
        "serial_number": serial,
        **{f: _text(data, f, limit) if f in data else getattr(entry, f) for f, limit in texts.items()},
    }
    changes = audit.diff({f: getattr(entry, f) for f in after}, after)
    if not changes:
        raise ValueError("Nothing was changed.")
    for f, value in after.items():
        setattr(entry, f, value)
    entry.edited_by = _user(user)
    entry.edited_at = timezone.now()
    entry.save()
    return changes


@transaction.atomic
def void_entry(entry, reason, user):
    """Void a surgery use or a marked return: its units go back into stock; the entry stays on record."""
    reason = " ".join(str(reason or "").split())[:255]
    if entry.voided:
        raise ValueError("This entry is already voided.")
    if not reason:
        raise ValueError("Give a reason for voiding the entry.")
    entry.voided = True
    entry.void_reason = reason
    entry.voided_by = _user(user)
    entry.voided_at = timezone.now()
    entry.save(update_fields=["voided", "void_reason", "voided_by", "voided_at"])
    return entry


def product_name(item_code):
    """What a product is called: as the 3PL reports name it, else as the GTIN master does."""
    name = (
        ShipmentLine.objects.filter(item_code=item_code)
        .exclude(item_description="")
        .order_by("-ship_date", "-id")
        .values_list("item_description", flat=True)
        .first()
    )
    if name:
        return name
    # Products not shipped yet: Product Scanning keeps the GTIN → SAP material master.
    try:
        master = apps.get_model("product_scanning", "GTINMaterialMapping")
    except LookupError:
        return ""
    row = master.objects.filter(gtin_code=item_code).values("material_description", "product_desc").first()
    return (row and (row["material_description"] or row["product_desc"])) or ""


def parse_label(raw):
    """GS1 label scan → product / description / lot / serial / expiry. Rule-based only, no OpenAI call."""
    from . import gs1

    raw = str(raw or "").strip()
    if not raw:
        raise ValueError("Scan or paste the label first.")
    parsed = gs1.parse(raw)
    item_code = parsed.get("gtin_code") or ""
    if not item_code:
        raise ValueError("No product code (GTIN) in that scan — scan the label's square or long barcode.")
    lot = parsed.get("batch_number") or ""
    try:
        expiry = date.fromisoformat(parsed.get("expiry_date") or "").isoformat()
    except ValueError:
        expiry = ""
    # A barcode without the expiry (AI 17) still has one if this lot was seen before.
    if not expiry and lot:
        known = LotExpiry.objects.filter(item_code=item_code, lot=lot).values_list("expiry_date", flat=True).first()
        expiry = known.isoformat() if known else ""
    return {
        "item_code": item_code,
        "item_description": product_name(item_code),
        "lot": lot,
        "serial_number": parsed.get("serial_number") or "",
        "expiry_date": expiry,
        "raw": raw,
    }


def _name(user):
    return (user.get_full_name() or user.username) if user else ""


def _entry_stamps(e):
    return {
        "recorded_by": _name(e.recorded_by),
        "recorded_at": e.recorded_at.isoformat(),
        "edited_by": _name(e.edited_by),
        "edited_at": e.edited_at.isoformat() if e.edited_at else "",
        "voided": e.voided,
        "void_reason": e.void_reason,
        "voided_by": _name(e.voided_by),
    }


def consumption_row(c):
    return {
        "id": c.id,
        "consumption_date": c.consumption_date.isoformat(),
        "hospital": c.consignee.display_name,
        "country": c.consignee.country,
        "item_code": c.item_code,
        "item_description": c.item_description,
        "lot": c.lot,
        "serial_number": c.serial_number,
        "quantity": c.quantity,
        "patient_reference": c.patient_reference,
        "label_data": c.label_data,
        "notes": c.notes,
        **_entry_stamps(c),
    }


def return_row(r, ledger=None):
    """A marked return, with how much of it a 3PL report has shown since (`ledger` says)."""
    on_report = (ledger.settled.get(r.id, []) if ledger else [])
    return {
        "id": r.id,
        "return_date": r.return_date.isoformat(),
        "hospital": r.consignee.display_name,
        "country": r.consignee.country,
        "item_code": r.item_code,
        "item_description": r.item_description,
        "lot": r.lot,
        "serial_number": r.serial_number,
        "quantity": r.quantity,
        "reason": r.reason,
        "label_data": r.label_data,
        "on_report": sum(units for _, units in on_report),
        "report_notes": sorted({dn for dn, _ in on_report}),
        "gone": bool(ledger and r.id in ledger.gone),
        **_entry_stamps(r),
    }
