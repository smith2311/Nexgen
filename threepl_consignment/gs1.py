"""GS1 label parsing for 3PL Consignment's "scan the product label" field.

The deterministic half of MeriTrack's hybrid GS1 parser (meritrack/
gs1_parser_openai.py), copied rather than imported so this app does not reach
into MeriTrack: the AI table, FNC1 / parenthesised formats, the no-FNC1
boundary heuristics and the regex fallback. The OpenAI enrichment is left out
— 3PL never used it; a label scan must not call out to a model.

    parse(raw) → {"gtin_code", "batch_number", "serial_number", "expiry_date", …}
"""

import logging
import re
from datetime import datetime

logger = logging.getLogger(__name__)

# GS1 Application Identifier table
# length > 0  → fixed-length value (chars after AI)
# length == -1 → variable-length; terminated by FNC1 or end-of-string
GS1_AI = {
    # --- Identification ---
    "00": ("sscc", 18, False),
    "01": ("gtin_code", 14, False),
    "02": ("gtin_contained", 14, False),
    # --- Dates (YYMMDD) ---
    "11": ("production_date", 6, True),
    "12": ("due_date", 6, True),
    "13": ("packaging_date", 6, True),
    "15": ("best_before_date", 6, True),
    "16": ("sell_by_date", 6, True),
    "17": ("expiry_date", 6, True),
    # --- Batch / Serial ---
    "10": ("batch_number", -1, False),
    "20": ("variant", 2, False),
    "21": ("serial_number", -1, False),
    "22": ("secondary_data", -1, False),
    # --- Additional product IDs ---
    "240": ("additional_id", -1, False),
    "241": ("customer_part", -1, False),
    "242": ("mto_variant", -1, False),
    "243": ("packaging_component", -1, False),
    "250": ("secondary_serial", -1, False),
    "251": ("source_entity", -1, False),
    # --- Quantity / measure ---
    "30": ("quantity", -1, False),
    "3100": ("net_weight_kg", 6, False),
    "3101": ("net_weight_kg", 6, False),
    "3102": ("net_weight_kg", 6, False),
    "3103": ("net_weight_kg", 6, False),
    "3104": ("net_weight_kg", 6, False),
    "3105": ("net_weight_kg", 6, False),
    "310": ("net_weight_kg", 6, False),
    "311": ("length_m", 6, False),
    "314": ("area_m2", 6, False),
    "315": ("volume_l", 6, False),
    "316": ("volume_m3", 6, False),
    # --- Orders / shipment ---
    "400": ("purchase_order", -1, False),
    "401": ("consignment_number", -1, False),
    "402": ("shipment_id", 17, False),
    "403": ("routing_code", -1, False),
    # --- Locations ---
    "410": ("ship_to_location", 13, False),
    "411": ("bill_to_location", 13, False),
    "412": ("purchased_from", 13, False),
    "413": ("ship_for_location", 13, False),
    "414": ("physical_location", 13, False),
    "420": ("ship_to_postal", -1, False),
    "421": ("ship_to_postal_iso", -1, False),
    # --- Special ---
    "7001": ("nato_stock_number", 13, False),
    "7003": ("expiry_time", 10, False),
    "8001": ("roll_products", 14, False),
    "8003": ("grai", -1, False),
    "8004": ("giai", -1, False),
    "8005": ("price_per_unit", 6, False),
    "8006": ("itip", 18, False),
    "8007": ("iban", -1, False),
    "8018": ("gsrn", 18, False),
    "8020": ("payment_ref", -1, False),
    "8200": ("product_url", -1, False),
    # --- Internal company use (90-99) ---
    **{str(i): (f"internal_{i}", -1, False) for i in range(90, 100)},
}

# Sort keys longest-first so we always try the longest match first
_AI_KEYS_SORTED = sorted(GS1_AI.keys(), key=len, reverse=True)

FNC1 = chr(29)  # ASCII Group Separator
FNC1_ALIASES = ["\x1d", "\u001d", "<GS>", "[GS]", "{FNC1}", "<FNC1>"]

# Variable-length AIs treated as heuristic split points when FNC1 is missing
_VARIABLE_AI_BOUNDARIES = frozenset({"21", "10", "22", "240", "241", "250", "251", "30"})


def _normalise(raw: str) -> str:
    """Normalise FNC1 variants and strip known scanner prefixes."""
    s = raw
    for alias in FNC1_ALIASES:
        s = s.replace(alias, FNC1)
    # Strip common scanner symbol IDs / AIM reader prefixes
    s = re.sub(r"^\](d2|C1|e0|Q3)", "", s.strip())
    return s


def _convert_date(date_str: str) -> str:
    """YYMMDD → YYYY-MM-DD. '00' day means last day of month per GS1 spec."""
    if not date_str or len(date_str) != 6 or not date_str.isdigit():
        return date_str
    yy, mm, dd = int(date_str[:2]), int(date_str[2:4]), int(date_str[4:6])
    now = datetime.now()
    # GS1 century: yy ≤ (current_yy + 50) % 100 → 2000s, else 1900s
    current_yy = now.year % 100
    yyyy = 2000 + yy if yy <= (current_yy + 50) % 100 else 1900 + yy
    # GS1 'day 00' = last day of that month
    if dd == 0:
        import calendar

        dd = calendar.monthrange(yyyy, mm)[1]
    try:
        datetime(yyyy, mm, dd)
        return f"{yyyy:04d}-{mm:02d}-{dd:02d}"
    except ValueError:
        return date_str


def _clean_token(value: str) -> str:
    """Remove control chars and surrounding spaces from extracted GS1 token values."""
    if value is None:
        return value
    return re.sub(r"[\x00-\x1F\x7F]", "", str(value)).strip()


def _find_ai_boundary(data: str, start_pos: int, current_ai: str = "") -> int | None:
    """
    Best-effort split point for variable-length AIs when scanner dropped FNC1.

    Strategy (two-pass, priority order):
    1. Variable-length AI boundary (e.g. AI 21 serial after AI 10 batch) — most
       semantically reliable; return the EARLIEST match found.
    2. Fixed-length AI boundary (all-digit value follows) — used only when no
       variable-length boundary was found.  Primary identifiers (00/01/02) are
       excluded from fixed-length detection because they always START a GS1
       message and never appear mid-string; including them causes false positives
       (e.g. the "00" inside "L25A006" matches AI-00/SSCC and truncates the batch).

    Typical no-FNC1 GS1 DataMatrix UDI sequence:
        01{14}17{6}10{batch}21{serial}
    Without FNC1, AI 10 (batch) would otherwise consume '21{serial}' as part of
    the batch value — this function detects the '21' boundary and stops it there.

    IMPORTANT: Serial number (AI 21) is always the last field in GS1 UDI DataMatrix
    barcodes. When no FNC1 is present, the serial must consume everything to
    end-of-string. Returning a boundary for AI 21 causes false splits when the
    sequence digits in a serial happen to match a GS1 AI (e.g. "10" in
    "CS32EFG69105" is mistaken for the Lot/Batch AI, "20" in "CS44EFG82021" for
    the Variant AI, "30" in "CM19EFG72306" for the Quantity AI).
    """
    # Serial number is always last — never split it further.
    if current_ai == "21":
        return None

    # Primary GS1 identifiers never appear as mid-string boundaries.
    _PRIMARY_EXCLUDES = frozenset({"00", "01", "02"})

    n = len(data)

    # Pass 1 — variable-length AI boundaries (semantically preferred)
    for i in range(start_pos + 1, n):
        for key in _VARIABLE_AI_BOUNDARIES:
            if key == current_ai:
                continue
            if not data.startswith(key, i):
                continue
            if i > start_pos and (i + len(key)) < n:
                logger.debug(f"GS1 heuristic boundary (variable) before AI({key}) at pos {i}")
                return i

    # Pass 2 — fixed-length AI boundaries (fallback when no variable boundary found)
    for i in range(start_pos + 1, n):
        for key in _AI_KEYS_SORTED:
            if key in _PRIMARY_EXCLUDES:
                continue  # never mid-string boundaries; cause false positives
            if not data.startswith(key, i):
                continue
            field, length, _ = GS1_AI[key]
            if length <= 0:
                continue  # variable-length: handled in pass 1
            val_start = i + len(key)
            val_end = val_start + length
            if val_end > n:
                continue
            if data[val_start:val_end].isdigit():
                logger.debug(f"GS1 heuristic boundary (fixed) before AI({key})/{field} at pos {i}")
                return i

    return None


def _parse_gs1(raw: str) -> dict:
    """
    Strict GS1 AI parser.
    Handles both:
      • Concatenated format:  011234567890123417250630\x1d10BATCH\x1d21SERIAL
      • Parenthesised format: (01)12345678901234(17)250630(10)BATCH(21)SERIAL
    """
    result = {}
    data = _normalise(raw)

    # ---- parenthesised format detection ----
    if re.search(r"\(\d{2,4}\)", data):
        # Replace (AI) with FNC1 + AI so the sequential parser handles it uniformly
        data = re.sub(r"\((\d{2,4})\)", lambda m: FNC1 + m.group(1), data)
        # Ensure it starts with FNC1 if the first token was a parens AI
        if not data.startswith(FNC1):
            data = FNC1 + data

    # ---- sequential parser ----
    pos = 0
    n = len(data)

    while pos < n:
        # skip separator
        if data[pos] == FNC1:
            pos += 1
            continue

        # find matching AI (longest-first)
        ai = None
        for key in _AI_KEYS_SORTED:
            end = pos + len(key)
            if end <= n and data[pos:end] == key:
                ai = key
                pos = end
                break

        if ai is None:
            # Not a known AI — could be a plain barcode
            remaining = data[pos:]
            if remaining.isdigit() and len(remaining) in {8, 12, 13, 14}:
                result.setdefault("gtin_code", remaining)
                logger.info(f"GS1 plain barcode: {remaining}")
            elif remaining:
                logger.debug(f"GS1 parser: unrecognised segment at {pos}: {data[pos:pos+10]!r}")
                pos += 1
            break

        field, length, is_date = GS1_AI[ai]

        if length > 0:
            value = data[pos : pos + length]
            pos += length
        else:
            end_pos = data.find(FNC1, pos)
            if end_pos == -1:
                # Scanner may drop FNC1 separators in CODE128 streams.
                # Try to split before a plausible AI boundary (fixed or variable-length).
                boundary = _find_ai_boundary(data, pos, current_ai=ai)
                if boundary is not None:
                    value = data[pos:boundary]
                    pos = boundary
                else:
                    value = data[pos:]
                    pos = n
            else:
                value = data[pos:end_pos]
                pos = end_pos  # will skip FNC1 on next iteration

        value = _clean_token(value)

        if is_date:
            value = _convert_date(value)

        result[field] = value
        logger.debug(f"GS1 AI({ai}) → {field}: {value!r}")

    logger.info(f"GS1 parsed: {result}")
    return result


_REGEX_AI = [
    ("gtin_code", r"(?:01|GTIN[:\s]*)(\d{8,14})"),
    ("serial_number", r"(?:21|S/N[:\s]*|Serial[:\s]*)([A-Z0-9\-]{4,30})"),
    ("batch_number", r"(?:10|Batch[:\s]*|Lot[:\s]*)([A-Z0-9\-]{2,20})"),
    ("expiry_date", r"(?:17|Exp[:\s]*)(\d{6})"),
    ("production_date", r"(?:11|Prod[:\s]*)(\d{6})"),
    ("best_before_date", r"(?:15|BB[:\s]*)(\d{6})"),
    ("quantity", r"(?:30|Qty[:\s]*)(\d{1,6})"),
]


def _regex_fallback(raw: str) -> dict:
    result = {}
    for field, pattern in _REGEX_AI:
        m = re.search(pattern, raw, re.IGNORECASE)
        if m:
            val = m.group(1)
            if "date" in field:
                val = _convert_date(val)
            result[field] = val
    # plain barcode?
    if not result and re.match(r"^\d{8,14}$", raw.strip()):
        result["gtin_code"] = raw.strip()
    if not result:
        result["raw_data"] = raw
    return result


def parse(raw: str) -> dict:
    """Raw scan string → parsed fields, with the original kept as raw_data."""
    if not raw:
        return {}
    try:
        result = _parse_gs1(raw)
    except Exception as exc:  # a malformed scan must never break the form
        logger.warning("GS1 parse failed: %s", exc)
        result = {}
    if not result:
        result = _regex_fallback(raw)
    result["raw_data"] = raw
    return result
