"""Branch transfer picking, inbound scanning, and ZVA05 auto-assign.

Three secondary scanning modes that share the outbound parser but have their own
matching rules:

**Branch transfer** picks stock against a transfer plan using an MB52 stock
extract. Unlike outbound, the plan specifies only a SKU and a quantity — the
batch is chosen by the picker, so matching is on material alone and the engine's
job is to allocate from available stock rather than to verify a batch.

**Inbound scanning** is the destination-plant half of the same move.
Its expected quantity is what the sender actually *picked*, not what the plan
asked for: a line planned for 5 that shipped 3 leaves the receiver expecting 3,
and measuring against the plan would report a permanent phantom shortfall. What
is still outstanding at the end is stock lost in transit.

**ZVA05** assigns scans against open sales-order lines, again on material only.
It exists for the case where deliveries have not been created yet.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Iterable, Mapping, Protocol, Sequence

from .barcode import (
    UNKNOWN as UNKNOWN_MATERIAL,
    EntityProfile,
    ParsedBarcode,
    PositionalRule,
    parse_barcode,
)
from .validation import clean


class ReasonCode:
    """Outcomes shared by both transfer modes."""

    OK = "OK"
    UNPARSEABLE = "UNPARSEABLE"
    NO_PLAN_DATA = "NO_PLAN_DATA"
    MATERIAL_NOT_IN_PLAN = "MATERIAL_NOT_IN_PLAN"
    LINE_FULFILLED = "LINE_FULFILLED"
    NO_STOCK = "NO_STOCK"
    DUPLICATE_SERIAL = "DUPLICATE_SERIAL"
    OUT_OF_FOCUS = "OUT_OF_FOCUS"
    #: Inbound only: the material is on the plan, but the sending plant never
    #: picked any of it — so nothing should be arriving. Distinct from
    #: LINE_FULFILLED (dispatched and already fully booked in) because the
    #: operator needs to know whether to chase the sender or their own count.
    NOTHING_DISPATCHED = "NOTHING_DISPATCHED"
    #: Inbound only: more units arrived than were dispatched.
    OVER_RECEIVED = "OVER_RECEIVED"
    #: Branch transfer only: there is stock, but none of it may leave under this
    #: plan's dispatch mode. Deliberately distinct from NO_STOCK — the fix is to
    #: get a dispatch approval or pick a different batch, not to chase a
    #: replenishment that has already happened.
    EXPIRED_STOCK = "EXPIRED_STOCK"
    #: Branch transfer only: the line is already complete and this unit would
    #: over-pick it. Previously these came back as LINE_FULFILLED, which reads
    #: as "nothing left to do" rather than "stop, you are packing one too many".
    OVERPICK = "OVERPICK"


@dataclass
class TransferOutcome:
    accepted: bool
    reason_code: str
    message: str
    parsed: ParsedBarcode | None = None
    line_key: str = ""
    batch: str = ""
    location: str = ""

    @property
    def audio_cue(self) -> str:
        return "match" if self.accepted else ("duplicate" if self.reason_code == ReasonCode.DUPLICATE_SERIAL else "mismatch")

    @property
    def status(self) -> str:
        """Log vocabulary, matching ``outbound.STATUS_*`` and ``ScanLog``.

        Kept as literals rather than importing either, so this module stays free
        of Django and of the outbound engine. Both transfer consoles write into
        the one shared audit table, so they must agree on these four words.
        """
        if self.accepted:
            return "success"
        if self.reason_code == ReasonCode.DUPLICATE_SERIAL:
            return "duplicate"
        if self.reason_code == ReasonCode.NOTHING_DISPATCHED:
            # The scan is fine and the goods are real — it is the sender's
            # paperwork that is wrong. A warning, not an operator error.
            return "warning"
        return "error"


class TransferLineLike(Protocol):
    sku_code: str
    quantity: Decimal | float
    picked_qty: Decimal | float
    #: Advisory only — see ``assign_transfer_batches``. Absent on plain test
    #: doubles, so the engine reads it with ``getattr(..., "")``.
    assigned_batch: str


def _qty(value) -> float:
    return float(value or 0)


# ─── Dispatch mode and shelf life ────────────────────────────────────────────
#: The two ways a branch transfer leaves the building.
#:
#: There was no mode vocabulary here before: ``BranchTransferLine.mode`` is a
#: free-text column copied verbatim from the plan's "Mode" header, and the SAP
#: path writes the literal ``"BT"`` into it. So these are read off that text
#: rather than stored — nothing has to be migrated, and a plan uploaded before
#: this existed keeps working.
#:
#: Damage is deliberately absent. It was never a transfer mode in this codebase
#: (``Entity.damage_storage_location`` is a storage location, and
#: ``ValidationRow.STOCK_DAMAGE`` belongs to the validator), and a damaged-stock
#: movement is not a branch transfer.
MODE_EXPORT = "EXPORT"
MODE_DOMESTIC = "DOMESTIC"
MODE_UNKNOWN = ""

TRANSFER_MODES = (
    (MODE_EXPORT, "Export"),
    (MODE_DOMESTIC, "Domestic"),
)

#: How long the product is saleable in each market, in years from manufacture.
#:
#: The same item is registered for a shorter life abroad than at home, so a
#: batch can be perfectly good for a domestic transfer and unsendable on an
#: export one. This is the rule that makes expiry a *mode* question rather than
#: a property of the batch.
#:
#: NOTE FOR REVIEW: 5 and 10 are what the 07 Oct spec gave ("Export = 5yr only,
#: Domestic allows 10yr"). If the real rule is instead a minimum *remaining*
#: life at dispatch, change :func:`lot_expires_on` — the call sites do not
#: assume which it is.
SHELF_LIFE_YEARS = {
    MODE_EXPORT: 5,
    MODE_DOMESTIC: 10,
}

_EXPORT_HINTS = ("export", "exp ", "expo", "overseas", "international")
_DOMESTIC_HINTS = ("domestic", "dom ", "local", "inland", "home")

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d.%m.%Y",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
    "%d.%m.%y",
    "%d/%m/%y",
)


def normalise_mode(value: object) -> str:
    """Read a free-text plan ``Mode`` as one of :data:`TRANSFER_MODES`.

    Returns :data:`MODE_UNKNOWN` for anything it cannot place — including the
    ``"BT"`` that every SAP-sourced plan line carries. Unknown means "no shelf
    life rule applies", not "block it": a rule invented from an unreadable
    column would stop lorries over a spreadsheet header.
    """
    text = str(value or "").strip().lower()
    if not text:
        return MODE_UNKNOWN
    if text in ("export", "exports", "ex"):
        return MODE_EXPORT
    if text in ("domestic", "dom", "local"):
        return MODE_DOMESTIC
    padded = f" {text} "
    if any(hint in padded for hint in _EXPORT_HINTS):
        return MODE_EXPORT
    if any(hint in padded for hint in _DOMESTIC_HINTS):
        return MODE_DOMESTIC
    return MODE_UNKNOWN


def plan_mode(lines: Sequence[TransferLineLike]) -> str:
    """The one mode a plan is being picked under, if its lines agree.

    Mixed or unreadable modes give :data:`MODE_UNKNOWN`, which switches the
    shelf-life rule off rather than applying the stricter of the two to lines
    that never asked for it.
    """
    modes = {normalise_mode(getattr(line, "mode", "")) for line in lines}
    modes.discard(MODE_UNKNOWN)
    return modes.pop() if len(modes) == 1 else MODE_UNKNOWN


def parse_stock_date(value: object) -> date | None:
    """A date out of whatever the stock extract wrote into the cell."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text or text in ("-", "00.00.0000", "0000-00-00"):
        return None
    text = text.split("T")[0].split(" ")[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _add_years(when: date, years: int) -> date:
    """``when`` plus whole years, stepping 29 February back to the 28th."""
    try:
        return when.replace(year=when.year + years)
    except ValueError:
        return when.replace(year=when.year + years, day=28)


def lot_expires_on(lot: "StockLot", mode: str) -> date | None:
    """When this lot stops being sendable under ``mode``.

    The earlier of two dates, when both are known: the shelf-life date SAP
    printed (SLED/BBD), and manufacture plus the market's registered life. The
    second is the one that makes an export stricter than a domestic move on the
    very same batch. ``None`` means the file gave nothing to judge by.
    """
    candidates = []
    printed = parse_stock_date(lot.expiry)
    if printed is not None:
        candidates.append(printed)
    made = parse_stock_date(lot.mfg_date)
    years = SHELF_LIFE_YEARS.get(mode)
    if made is not None and years:
        candidates.append(_add_years(made, years))
    return min(candidates) if candidates else None


def lot_is_sendable(lot: "StockLot", mode: str, on: date | None = None) -> bool:
    """Whether ``lot`` may leave under ``mode``, as at ``on`` (default today)."""
    if not mode:
        return True
    expires = lot_expires_on(lot, mode)
    if expires is None:
        return True
    return expires > (on or date.today())


# ─── Branch transfer ─────────────────────────────────────────────────────────
@dataclass
class StockLot:
    """One MB52 row: unrestricted stock of a material in a batch at a location."""

    material: str
    batch: str
    qty: float
    location: str = ""
    plant: str = ""
    description: str = ""
    #: As printed by SAP (SLED/BBD) and as manufactured, both free text because
    #: the extracts disagree about the format. Read through
    #: :func:`parse_stock_date`, never directly.
    expiry: str = ""
    mfg_date: str = ""
    consumed: float = 0.0

    @property
    def available(self) -> float:
        return max(self.qty - self.consumed, 0)


@dataclass
class StockPool:
    """Available stock, indexed by material.

    Lots are consumed nearest-location-first so a picker isn't sent across the
    warehouse while closer stock sits available.
    """

    lots: dict[str, list[StockLot]] = field(default_factory=dict)
    location_priority: Sequence[str] = ()
    #: The plan's dispatch mode, which decides how long a batch stays sendable.
    #: Empty switches the shelf-life rule off entirely — see
    #: :func:`normalise_mode`.
    dispatch_mode: str = MODE_UNKNOWN
    #: The day the rule is judged against. Injected so a test is not at the
    #: mercy of the calendar, and so a plan can later be judged against its
    #: dispatch date rather than today.
    as_of: date | None = None

    def sendable(self, lot: StockLot) -> bool:
        return lot_is_sendable(lot, self.dispatch_mode, self.as_of)

    @classmethod
    def from_records(
        cls,
        records: Iterable[Mapping[str, object]],
        location_priority: Sequence[str] = (),
        dispatch_mode: str = MODE_UNKNOWN,
        as_of: date | None = None,
    ) -> "StockPool":
        pool = cls(
            location_priority=[clean(loc) for loc in location_priority],
            dispatch_mode=dispatch_mode,
            as_of=as_of,
        )
        for record in records:
            material = clean(record.get("material"))
            qty = float(record.get("qty") or 0)
            if not material or qty <= 0:
                continue
            pool.lots.setdefault(material, []).append(
                StockLot(
                    material=material,
                    batch=clean(record.get("batch")),
                    qty=qty,
                    location=clean(record.get("location")),
                    plant=clean(record.get("plant")),
                    description=str(record.get("description") or ""),
                    expiry=str(record.get("expiry") or ""),
                    mfg_date=str(record.get("mfg_date") or ""),
                )
            )
        return pool

    def available_for(self, material: str, sendable_only: bool = False) -> float:
        """Units on hand; with ``sendable_only``, only those the mode allows out.

        Both numbers are needed at the scan: "none at all" and "plenty, but all
        of it too old to export" are different problems with different fixes,
        and reporting the second as the first sends someone to look for a
        replenishment that already arrived.
        """
        lots = self.lots.get(clean(material), ())
        return sum(
            lot.available for lot in lots if not sendable_only or self.sendable(lot)
        )

    def take(
        self, material: str, batch: str = "", units: float = 1.0, force: bool = False
    ) -> StockLot | None:
        """Consume ``units`` of a material, preferring an explicit batch.

        Lots the dispatch mode has aged out are skipped unless ``force``, which
        is the override an authorised dispatch uses to send them anyway.
        """
        lots = [
            lot for lot in self.lots.get(clean(material), ())
            if lot.available > 0 and (force or self.sendable(lot))
        ]
        if not lots:
            return None

        def rank(lot: StockLot) -> tuple[int, int]:
            batch_rank = 0 if (batch and lot.batch == clean(batch)) else 1
            if self.location_priority:
                try:
                    location_rank = self.location_priority.index(lot.location)
                except ValueError:
                    location_rank = 999
            else:
                location_rank = 0
            return batch_rank, location_rank

        lots.sort(key=rank)
        chosen = lots[0]
        chosen.consumed += min(units, chosen.available)
        return chosen


def _transfer_line_key(line: TransferLineLike, material: str) -> str:
    return str(getattr(line, "pk", "") or getattr(line, "unique_number", "") or material)


@dataclass(frozen=True)
class AllocationPart:
    """One draw against the stock report: this much, of this batch, from this shelf."""

    batch: str
    location: str
    qty: float
    plant: str = ""


@dataclass(frozen=True)
class Allocation:
    """Where a line's quantity comes from — possibly more than one batch and shelf.

    ``parts`` is the whole answer, in the order a picker should take them:
    highest-priority location first, and only then the next one for whatever is
    left. ``batch`` and ``location`` are the first part, kept as plain fields
    because everything that predates splitting — the scan engine's
    recommended-batch note, ``assign_transfer_batches``, the line's own
    ``assigned_batch`` column — wants a single answer, and the first draw is
    the honest one to give it.

    ``shortfall`` is what the stock report could not cover at all. It is kept
    rather than inferred because "nothing assigned" means two different things
    — auto-assign has not run, or it ran and there was no stock — and a picker
    needs to be told which.
    """

    batch: str
    location: str = ""
    parts: tuple[AllocationPart, ...] = ()
    shortfall: float = 0.0

    @property
    def allocated(self) -> float:
        return sum(part.qty for part in self.parts)


def assign_transfer_allocations(
    pool: StockPool,
    lines: Sequence[TransferLineLike],
    *,
    adjusted_qty: Mapping[str, float] | None = None,
) -> dict[str, Allocation]:
    """Allocate every open plan line from the stock report, location by location.

    For each line, stock of its material is drawn from the highest-priority
    storage location first, and only the remainder from the next — so a line
    needing 10 where FG02 holds 6 gets 6 from FG02 and 4 from FG01, rather than
    all 10 from FG01 because FG01 happened to be the first single shelf that
    could cover it (which is what the legacy port did, and why FG02 drained
    more slowly than the priority list said it should). Within a location, the
    batch with the earliest known expiry goes first; past that, the batch that
    covers what is left with the least to spare, so a big batch is not broken
    into for a small line.

    Three limits apply:

    * **Only listed locations.** When the entity has a priority list, stock
      anywhere else is not a candidate at all. Unlisted locations used to sort
      last and still be used — run against plant 3044's real stock, that
      allocated from SR01 and EXP1, stores nobody meant to pick from.
    * **The sending plant.** A stock report can cover several plants; a line
      that names its sender draws only from that plant's stock when the report
      has any. If the codes never line up, the plant is not used to filter,
      rather than assigning nothing.
    * **Shelf life.** Lots the dispatch mode has aged out are not offered — see
      :meth:`StockPool.sendable`.

    A line already carrying ``assigned_batch`` is reserved: its batch's stock
    is drawn first, so no new line is recommended the same physical units. The
    caller decides which lines keep theirs (a manual override, a line already
    picked) by clearing ``assigned_batch`` on the rest before calling.

    Every line appears in the result. One with no stock at all comes back with
    no parts and its whole quantity as the shortfall, rather than being left
    out, so the caller can tell "no stock" from "not processed".
    """
    allocator = _TransferAllocator(pool, adjusted_qty or {})
    assigned: dict[str, Allocation] = {}
    for line in lines:
        allocator.reserve_existing_batch(line, assigned)
    for line in lines:
        allocator.assign_open_line(line, assigned)
    return assigned


class _TransferAllocator:
    """Mutable, per-run stock view used to allocate plan lines in two passes."""

    def __init__(self, pool: StockPool, adjusted_qty: Mapping[str, float]):
        self.pool = pool
        self.adjusted_qty = adjusted_qty
        self.priority = [clean(loc) for loc in pool.location_priority]
        self.virtual = self._build_virtual_stock()

    def _build_virtual_stock(self):
        # A fresh structure, so allocation never mutates the caller's pool.
        virtual: dict[str, list[dict]] = {}
        for material, lots in self.pool.lots.items():
            slots: dict[tuple[str, str, str], dict] = {}
            for lot in lots:
                location = clean(lot.location)
                if self.priority and location not in self.priority:
                    continue
                if not self.pool.sendable(lot):
                    continue
                key = (clean(lot.batch), location, clean(lot.plant))
                slot = slots.setdefault(key, {
                    "batch": clean(lot.batch),
                    "location": location,
                    "plant": clean(lot.plant),
                    "qty": 0.0,
                    "expiry": parse_stock_date(lot.expiry),
                })
                slot["qty"] += lot.available
            virtual[material] = list(slots.values())
        return virtual

    def _pending(self, line: TransferLineLike, key: str) -> float:
        default = max(_qty(line.quantity) - _qty(getattr(line, "picked_qty", 0)), 0)
        return self.adjusted_qty.get(key, default)

    def _candidate_slots(self, material: str, plant: str, batch: str = "") -> list[dict]:
        slots = [slot for slot in self.virtual.get(material, ()) if slot["qty"] > 0]
        if batch:
            slots = [slot for slot in slots if slot["batch"] == batch]
        if plant:
            same_plant = [slot for slot in slots if slot["plant"] == plant]
            if same_plant:
                slots = same_plant
        return slots

    def _location_rank(self, location: str) -> int:
        try:
            return self.priority.index(clean(location))
        except ValueError:
            return len(self.priority)

    @staticmethod
    def _slot_order(slot: dict, remaining: float):
        covers = slot["qty"] >= remaining
        return (
            slot["expiry"] or date.max,
            0 if covers else 1,
            slot["qty"] if covers else -slot["qty"],
            slot["batch"],
        )

    def _draw(
        self, material: str, plant: str, need: float, batch: str = "",
    ) -> tuple[list[AllocationPart], float]:
        parts: list[AllocationPart] = []
        remaining = need
        slots = self._candidate_slots(material, plant, batch)
        locations = sorted(
            {slot["location"] for slot in slots}, key=self._location_rank,
        )
        for location in locations:
            here = [slot for slot in slots if slot["location"] == location and slot["qty"] > 0]
            remaining = self._draw_from_location(here, parts, remaining)
            if remaining <= 0:
                break
        return parts, max(remaining, 0.0)

    def _draw_from_location(self, here, parts, remaining):
        while remaining > 0 and here:
            # Earliest expiry first; then the tightest batch that covers what
            # remains; then simply the biggest.
            here.sort(key=lambda slot: self._slot_order(slot, remaining))
            slot = here[0]
            take = min(remaining, slot["qty"])
            slot["qty"] -= take
            remaining -= take
            parts.append(AllocationPart(
                slot["batch"], slot["location"], take, slot["plant"],
            ))
            here = [slot for slot in here if slot["qty"] > 0]
        return remaining

    @staticmethod
    def _as_allocation(parts, shortfall, fallback_batch=""):
        first = parts[0] if parts else None
        return Allocation(
            batch=first.batch if first else fallback_batch,
            location=first.location if first else "",
            parts=tuple(parts),
            shortfall=shortfall,
        )

    def reserve_existing_batch(self, line: TransferLineLike, assigned: dict[str, Allocation]):
        material = clean(line.sku_code)
        key = _transfer_line_key(line, material)
        existing_batch = clean(getattr(line, "assigned_batch", "") or "")
        if not existing_batch:
            return
        need = self._pending(line, key)
        parts, remaining = self._draw(
            material, clean(getattr(line, "node_code", "") or ""), need,
            batch=existing_batch,
        )
        if remaining > 0:
            # A manually-selected batch is preserved even when the report
            # does not contain it; that is not a system-diagnosed shortfall.
            parts.append(AllocationPart(
                existing_batch,
                clean(getattr(line, "assigned_location", "") or ""),
                remaining,
            ))
        assigned[key] = self._as_allocation(parts, 0.0, existing_batch)

    def assign_open_line(self, line: TransferLineLike, assigned: dict[str, Allocation]):
        material = clean(line.sku_code)
        key = _transfer_line_key(line, material)
        if key in assigned:
            return
        need = self._pending(line, key)
        if need <= 0:
            assigned[key] = Allocation(batch="")
            return
        parts, shortfall = self._draw(
            material, clean(getattr(line, "node_code", "") or ""), need,
        )
        assigned[key] = self._as_allocation(parts, shortfall)


def assign_transfer_batches(
    pool: StockPool,
    lines: Sequence[TransferLineLike],
    *,
    adjusted_qty: Mapping[str, float] | None = None,
) -> dict[str, str]:
    """Just the batch per line — :func:`assign_transfer_allocations` without the shelf.

    Kept because every existing caller and test wants the plain mapping, and
    widening the return type in place would have broken them all for the sake
    of one new column.
    """
    return {
        key: allocation.batch
        for key, allocation in assign_transfer_allocations(
            pool, lines, adjusted_qty=adjusted_qty
        ).items()
        if allocation.batch
    }


def process_transfer_scan(
    raw: str,
    profile: EntityProfile,
    lines: Sequence[TransferLineLike],
    pool: StockPool | None = None,
    *,
    existing_serials: Iterable[str] = (),
    material_master: Mapping[str, Mapping[str, object]] | None = None,
    positional_rules: Mapping[int, Sequence[PositionalRule]] | None = None,
    force_send: bool = False,
) -> TransferOutcome:
    """Allocate one scan against a branch-transfer plan.

    Matching is on material only — the plan does not name a batch, so whichever
    batch the picker physically has is the correct one, provided stock exists.
    A line carrying a recommended ``assigned_batch`` (see
    ``assign_transfer_batches``) still accepts a different batch; it only adds
    a note to the message so the operator knows they deviated from the plan.

    ``force_send`` is the authorised override for the shelf-life rule. It lets
    stock the dispatch mode has aged out go anyway, and says so in the message
    so the carton's own audit trail records that someone chose to.
    """
    if not lines:
        return TransferOutcome(False, ReasonCode.NO_PLAN_DATA, "No transfer plan loaded.")

    parsed = parse_barcode(raw, profile, material_master, positional_rules)

    # "Ask material" (#4): the picker presents a bare material code rather than
    # a barcode, and the console answers with which batch and location to take.
    #
    # `parse_barcode` expects GS1 or positional input, so a bare code yields the
    # placeholder material "UNKNOWN" and the line lookup below fails — which is
    # what "batch assignment on ask material is broken" was. The "UNKNOWN" in
    # that rejection is the parser's placeholder, not anything the picker typed.
    #
    # Narrow on purpose, and deliberately not a loosening of barcode parsing: it
    # runs only when the parse produced no usable material, and it accepts the
    # input only if it exactly names a line on THIS plan, so an unparseable
    # smudge still cannot become a pick. Everything after this point — priority,
    # stock, focus mode, cartons, the duplicate guard — is the ordinary path.
    #
    # Consistent with the rest of the engine rather than a special case: BT
    # matching is material-only by design (see this function's docstring), so
    # admitting a material by name is the same question asked a different way.
    if not parsed.is_valid or not parsed.material or parsed.material == UNKNOWN_MATERIAL:
        asked = clean(raw)
        if asked and any(clean(line.sku_code) == asked for line in lines):
            parsed = replace(
                parsed, material=asked, is_valid=True, error="", strategy="ask_material",
            )
        else:
            return TransferOutcome(
                False, ReasonCode.UNPARSEABLE, parsed.error or "Barcode could not be read.", parsed
            )

    serials = {s for s in existing_serials if s}
    if parsed.serial:
        identity = f"{clean(parsed.batch)}{clean(parsed.serial)}"
        if identity in serials:
            return TransferOutcome(
                False, ReasonCode.DUPLICATE_SERIAL, f"Serial {parsed.serial} is already picked.", parsed
            )

    material = clean(parsed.material)
    plan_lines = [line for line in lines if clean(line.sku_code) == material]
    if not plan_lines:
        return TransferOutcome(
            False, ReasonCode.MATERIAL_NOT_IN_PLAN, f"{material} is not on this transfer plan.", parsed
        )

    open_lines = [line for line in plan_lines if _qty(line.picked_qty) < _qty(line.quantity)]
    if not open_lines:
        # Say the numbers. "All planned quantity is already picked" reads as
        # "nothing left to do" and the picker moves on holding an extra unit;
        # what they need to hear is that this one would be one too many, and
        # that the carton must not take it.
        required = sum(_qty(line.quantity) for line in plan_lines)
        picked = sum(_qty(line.picked_qty) for line in plan_lines)
        return TransferOutcome(
            False,
            ReasonCode.OVERPICK,
            f"Excess quantity — {material} is already complete "
            f"({picked:g} of {required:g} picked). Do not pack this one.",
            parsed,
        )

    lot = None
    expired_override = False
    if pool is not None:
        if pool.available_for(material) <= 0:
            return TransferOutcome(
                False, ReasonCode.NO_STOCK, f"No unrestricted stock available for {material}.", parsed
            )
        if pool.dispatch_mode and pool.available_for(material, sendable_only=True) <= 0:
            # There IS stock — it is simply too old to leave under this mode.
            # Sending someone to look for more would waste the trip, so the
            # message names the real obstacle and the way past it.
            if not force_send:
                years = SHELF_LIFE_YEARS.get(pool.dispatch_mode)
                limit = f" ({years}-year shelf life)" if years else ""
                return TransferOutcome(
                    False,
                    ReasonCode.EXPIRED_STOCK,
                    f"{material} is in stock, but no batch is within the "
                    f"{pool.dispatch_mode.title()} shelf life{limit}. "
                    "A force-send approval is needed to dispatch it.",
                    parsed,
                )
            expired_override = True
        lot = pool.take(material, parsed.batch, force=force_send)

    line = open_lines[0]
    message = f"Picked against {material}."
    if expired_override:
        message += " Force-sent: outside the shelf life for this dispatch mode."

    # What the picker physically has wins over what the pool drew down.
    #
    # `pool.take` prefers the scanned batch but falls back to the
    # highest-priority lot when that batch is not in the dump — so reading the
    # batch off the lot silently rewrote a scanned batch into a different one.
    # The export is a "carton-level pick list — what physically goes on the
    # pallet", so that made the pallet paperwork disagree with the pallet.
    #
    # It also disarmed the deviation note below: `picked_batch` had already
    # been replaced by the recommendation's own lot, so a picker who took a
    # different batch was never told.
    #
    # The lot still supplies the LOCATION — that is the pool's answer to
    # "where do I fetch it from", which the barcode cannot know. An ask-material
    # pick carries no batch of its own, so it falls through to the lot as
    # before, which is the whole point of asking.
    # `UNKNOWN` is the parser's placeholder for "no batch in this barcode", not
    # a batch — an ask-material pick and a barcode with no AI (10) both carry
    # it, and treating it as scanned would stamp the literal "UNKNOWN" onto the
    # pick list in place of the lot the pool actually chose.
    scanned_batch = "" if clean(parsed.batch) == UNKNOWN_MATERIAL else parsed.batch
    picked_batch = clean(scanned_batch) or clean(lot.batch if lot else "")
    recommended = clean(getattr(line, "assigned_batch", "") or "")
    if recommended and picked_batch and picked_batch != recommended:
        message += f" Note: recommended batch was {recommended}."

    return TransferOutcome(
        accepted=True,
        reason_code=ReasonCode.OK,
        message=message,
        parsed=parsed,
        line_key=_transfer_line_key(line, material),
        batch=(scanned_batch or (lot.batch if lot else "")),
        location=(lot.location if lot else ""),
    )


# ─── ZVA05 auto-assign ───────────────────────────────────────────────────────
@dataclass
class OrderLine:
    """One open sales-order line from a ZVA05 extract."""

    material: str
    required_qty: float
    customer: str = ""
    sales_document: str = ""
    item_no: str = ""
    scanned_qty: float = 0.0
    raw_data: dict = field(default_factory=dict)

    @property
    def focus_key(self) -> str:
        """Groups lines the way the operator focuses them: per customer order."""
        return f"{self.customer} - {self.sales_document}".strip(" -")

    @property
    def pending_qty(self) -> float:
        return max(self.required_qty - self.scanned_qty, 0)


@dataclass
class Zva05State:
    lines: list[OrderLine] = field(default_factory=list)
    focus_key: str = ""
    #: material|batch|serial identities already recorded.
    seen: set[str] = field(default_factory=set)

    @classmethod
    def from_records(cls, records: Iterable[Mapping[str, object]]) -> "Zva05State":
        state = cls()
        for record in records:
            state.lines.append(
                OrderLine(
                    material=clean(record.get("material")),
                    required_qty=float(record.get("required_qty") or 0),
                    customer=str(record.get("customer") or ""),
                    sales_document=str(record.get("sales_document") or ""),
                    item_no=str(record.get("item_no") or ""),
                    raw_data=dict(record.get("raw_data") or {}),
                )
            )
        return state

    def focus_groups(self) -> list[str]:
        seen: list[str] = []
        for line in self.lines:
            if line.focus_key not in seen:
                seen.append(line.focus_key)
        return seen


def process_zva05_scan(
    raw: str,
    profile: EntityProfile,
    state: Zva05State,
    material_master: Mapping[str, Mapping[str, object]] | None = None,
    positional_rules: Mapping[int, Sequence[PositionalRule]] | None = None,
) -> TransferOutcome:
    """Assign one scan to an open order line, matching on material only."""
    if not state.lines:
        return TransferOutcome(False, ReasonCode.NO_PLAN_DATA, "No ZVA05 data loaded.")

    parsed = parse_barcode(raw, profile, material_master, positional_rules)
    if not parsed.is_valid or not parsed.material:
        return TransferOutcome(
            False, ReasonCode.UNPARSEABLE, parsed.error or "Barcode could not be read.", parsed
        )

    material = clean(parsed.material)
    if parsed.serial:
        identity = f"{material}|{clean(parsed.batch)}|{clean(parsed.serial)}"
        if identity in state.seen:
            return TransferOutcome(
                False, ReasonCode.DUPLICATE_SERIAL, f"Serial {parsed.serial} is already assigned.", parsed
            )

    candidates = [
        line
        for line in state.lines
        if line.material == material
        and line.pending_qty > 0
        and (not state.focus_key or line.focus_key == state.focus_key)
    ]
    if not candidates:
        in_scope = any(line.material == material for line in state.lines)
        if in_scope and state.focus_key:
            message = f"{material} is not open on the focused order."
            code = ReasonCode.OUT_OF_FOCUS
        elif in_scope:
            message = f"All ordered quantity for {material} is already assigned."
            code = ReasonCode.LINE_FULFILLED
        else:
            message = f"{material} is not in the ZVA05 extract."
            code = ReasonCode.MATERIAL_NOT_IN_PLAN
        return TransferOutcome(False, code, message, parsed)

    line = candidates[0]
    line.scanned_qty += 1
    if parsed.serial:
        state.seen.add(f"{material}|{clean(parsed.batch)}|{clean(parsed.serial)}")

    return TransferOutcome(
        accepted=True,
        reason_code=ReasonCode.OK,
        message=f"Assigned to {line.focus_key or material}.",
        parsed=parsed,
        line_key=f"{line.sales_document}/{line.item_no}",
        batch=parsed.batch,
    )


# ─── Inbound scanning (branch transfer, destination side) ────────────────────
@dataclass
class InboundLine:
    """One plan line as the destination plant sees it."""

    material: str
    #: What the sending plant actually picked — the receiver's expected quantity.
    dispatched_qty: float
    received_qty: float = 0.0
    receiving_node: str = ""
    unique_number: str = ""
    line_id: object = None

    @property
    def focus_key(self) -> str:
        """Receiving groups by destination plant, not by customer."""
        return self.receiving_node

    @property
    def pending_qty(self) -> float:
        return max(self.dispatched_qty - self.received_qty, 0)


@dataclass
class InboundState:
    lines: list[InboundLine] = field(default_factory=list)
    focus_key: str = ""
    #: material|batch|serial identities already booked in.
    seen: set[str] = field(default_factory=set)

    @classmethod
    def from_records(cls, records: Iterable[Mapping[str, object]]) -> "InboundState":
        state = cls()
        for record in records:
            state.lines.append(
                InboundLine(
                    material=clean(record.get("material")),
                    dispatched_qty=_qty(record.get("dispatched_qty")),
                    received_qty=_qty(record.get("received_qty")),
                    receiving_node=str(record.get("receiving_node") or ""),
                    unique_number=str(record.get("unique_number") or ""),
                    line_id=record.get("line_id"),
                )
            )
        return state

    def focus_groups(self) -> list[str]:
        seen: list[str] = []
        for line in self.lines:
            if line.focus_key not in seen:
                seen.append(line.focus_key)
        return seen


def process_inbound_scan(
    raw: str,
    profile: EntityProfile,
    state: InboundState,
    material_master: Mapping[str, Mapping[str, object]] | None = None,
    positional_rules: Mapping[int, Sequence[PositionalRule]] | None = None,
) -> TransferOutcome:
    """Book one arriving unit in against what the sending plant dispatched.

    Material-only matching, like the picking side — the plan never dictated a
    batch, so whatever batch physically turns up is the right one.
    """
    if not state.lines:
        return TransferOutcome(False, ReasonCode.NO_PLAN_DATA, "No dispatched plan loaded.")

    parsed = parse_barcode(raw, profile, material_master, positional_rules)
    if not parsed.is_valid or not parsed.material:
        return TransferOutcome(
            False, ReasonCode.UNPARSEABLE, parsed.error or "Barcode could not be read.", parsed
        )

    material = clean(parsed.material)
    identity = f"{material}|{clean(parsed.batch)}|{clean(parsed.serial)}"
    if parsed.serial and identity in state.seen:
        return TransferOutcome(
            False, ReasonCode.DUPLICATE_SERIAL, f"Serial {parsed.serial} is already received.", parsed
        )

    in_focus = [
        line for line in state.lines
        if not state.focus_key or line.focus_key == state.focus_key
    ]
    same_material = [line for line in in_focus if line.material == material]
    candidates = [line for line in same_material if line.pending_qty > 0]

    if not candidates:
        # Ordered most-specific first, so the message names the real problem
        # rather than a generic "not expected".
        if not same_material and any(line.material == material for line in state.lines):
            code = ReasonCode.OUT_OF_FOCUS
            message = f"{material} is not inbound to the focused plant."
        elif not same_material:
            code = ReasonCode.MATERIAL_NOT_IN_PLAN
            message = f"{material} is not on this transfer."
        elif all(line.dispatched_qty <= 0 for line in same_material):
            code = ReasonCode.NOTHING_DISPATCHED
            message = f"{material} is on the plan but the sending plant never dispatched any."
        else:
            code = ReasonCode.OVER_RECEIVED
            message = f"All dispatched units of {material} are already received."
        return TransferOutcome(False, code, message, parsed)

    line = candidates[0]
    line.received_qty += 1
    if parsed.serial:
        state.seen.add(identity)

    return TransferOutcome(
        accepted=True,
        reason_code=ReasonCode.OK,
        message=f"Received into {line.receiving_node or 'destination'}.",
        parsed=parsed,
        line_key=str(line.line_id or line.unique_number or material),
        batch=parsed.batch,
    )


__all__ = [
    "OrderLine",
    "ReasonCode",
    "InboundLine",
    "InboundState",
    "StockLot",
    "StockPool",
    "TransferOutcome",
    "Zva05State",
    "assign_transfer_batches",
    "process_inbound_scan",
    "process_transfer_scan",
    "process_zva05_scan",
]
