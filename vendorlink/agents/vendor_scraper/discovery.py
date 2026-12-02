"""AI vendor discovery — a sourcing brief in, candidate 3PL vendors out.

Two model calls, deliberately separate:

1. :func:`extract_intent` turns a free-text brief (plus any RFQ documents) into
   a normalised intent object. Chat Completions with a strict ``json_schema``,
   ``temperature=0`` — the same shape every other extraction in this module
   uses.
2. :func:`discover_vendors` browses the web for companies matching that intent.
   This is the one place in the repo that uses the Responses API and the
   ``web_search`` tool, which is why it is isolated here behind its own client:
   browsing takes minutes, so it needs a timeout of its own rather than the
   SDK's ten-minute default.

Nothing in this module writes a :class:`~vendorlink.models.Vendor`, creates a
login or sends mail. It produces candidates; a reviewer decides.
"""

import json
import logging
import os
import re
from html import unescape

from django.utils.html import strip_tags
from django.utils import timezone

from ..shared.openai_client import DEFAULT_MODEL, _get_client
from ...capabilities import active_capabilities
from ...utils import canonical_country, continent_choices, continent_name, continent_of

logger = logging.getLogger(__name__)

#: Discovery uses the same OPENAI_VENDORLINK_MODEL as every other VendorLink
#: AI feature. Keeping one setting prevents evaluation, reports and sourcing
#: from silently using different models.
SEARCH_MODEL = DEFAULT_MODEL

#: Seconds. A browsing run over ~20 companies is slow but not unbounded; the
#: SDK's 600s default would hold a worker thread for ten minutes on a hang.
SEARCH_TIMEOUT = 300
INTENT_TIMEOUT = 90

#: How many candidates to ask for. The reviewer scans these by hand, so more is
#: not better past roughly a screenful.
MAX_RESULTS = 20

AI_UNAVAILABLE = (
    "AI client is not configured — set TEST_OPENAI_API_KEY and install the openai package."
)


def ai_configured():
    """Whether an AI call can be attempted at all. Views check this first."""
    return bool(os.getenv("TEST_OPENAI_API_KEY"))


# ── step 1: what is actually being asked for ────────────────────────────────

INTENT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "service_type", "country", "continent", "region",
        "cargo_type", "special_requirements", "keywords",
    ],
    "properties": {
        "service_type": {
            "type": "string",
            "description": "The logistics service being sourced, e.g. '3PL Warehousing', "
                           "'Cold Chain Storage', 'Fulfilment'. Empty string if not stated.",
        },
        "country": {
            "type": "string",
            "description": "Country name in full, e.g. 'Germany'. Empty string if not stated.",
        },
        "continent": {
            "type": "string",
            "description": "Continent name, e.g. 'Europe'. Empty string if not stated.",
        },
        "region": {
            "type": "string",
            "description": "Sub-region or city area if the brief narrows it, e.g. "
                           "'Western Europe', 'Bavaria'. Empty string otherwise.",
        },
        "cargo_type": {
            "type": "string",
            "description": "What is being stored or moved, e.g. 'Pharmaceutical', "
                           "'Medical devices'. Empty string if not stated.",
        },
        "special_requirements": {
            "type": "array",
            "description": "Certifications, temperature ranges, licences and similar "
                           "hard requirements stated in the brief. Empty array if none.",
            "items": {"type": "string"},
        },
        "keywords": {
            "type": "array",
            "description": "Two to five search phrases that would find suitable vendors, "
                           "each combining service, place and any certification.",
            "items": {"type": "string"},
        },
    },
}

INTENT_SYSTEM = (
    "You normalise 3PL sourcing briefs for Meril Life Sciences, a medical-device "
    "manufacturer. Extract only what the brief actually states. Never invent a "
    "country, certification or requirement that is not there — an empty string or "
    "an empty array is the correct answer when something is not mentioned."
)


def extract_intent(brief, service_type="", country="", documents_text="", documents_images=None):
    """Normalise a brief into the structured intent the search step consumes.

    ``documents_text`` and ``documents_images`` are the extracted text and
    images attached to the selected request.
    Raises ``RuntimeError`` when the AI client is unavailable.
    """
    client = _get_client()
    if client is None:
        raise RuntimeError(AI_UNAVAILABLE)

    payload = {
        "brief": brief or "",
        "stated_service_type": service_type or "",
        "stated_country": country or "",
        "attached_documents": documents_text or "",
    }
    user_content = (
        "Extract the sourcing intent from this request. Read the attached images "
        "as part of the request requirements.\n\n"
        + json.dumps(payload, indent=2, default=str)
    )
    content = [{"type": "text", "text": user_content}]
    content.extend(documents_images or [])
    response = client.with_options(timeout=INTENT_TIMEOUT).chat.completions.create(
        model=DEFAULT_MODEL,
        temperature=0,
        messages=[
            {"role": "system", "content": INTENT_SYSTEM},
            {"role": "user", "content": content},
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "sourcing_intent",
                "strict": True,
                "schema": INTENT_SCHEMA,
            },
        },
    )
    intent = json.loads(response.choices[0].message.content or "{}")

    # The operator's own picks beat the model's reading of the prose: they chose
    # them from the country master, so they are already canonical.
    if country:
        intent["country"] = country
    if service_type:
        intent["service_type"] = service_type
    intent["country"] = canonical_country(intent.get("country") or "") or intent.get("country") or ""
    intent["continent"] = continent_code(intent.get("continent"), intent.get("country"))
    return intent


def request_brief(vendor_request):
    """A plain-text sourcing brief from all structured request fields."""
    country = canonical_country(vendor_request.country)
    continent = continent_name(continent_of(country))

    def clean(value):
        return strip_tags(unescape(value or "")).strip()

    details = [
        ("Request reference", vendor_request.reference_id),
        ("Request subject", vendor_request.subject),
        ("Country", country),
        ("Continent", continent),
        ("Introductory requirements", clean(vendor_request.intro_message)),
        ("Request header", clean(vendor_request.header_message)),
        ("Scope of work", clean(vendor_request.scope_of_work)),
        ("Product verticals / operations", vendor_request.product_verticals),
        (
            "Warehouse space (sqm)",
            _range(vendor_request.warehouse_space_from, vendor_request.warehouse_space_to),
        ),
        (
            "Storage temperature (°C)",
            _range(vendor_request.storage_temp_from, vendor_request.storage_temp_to),
        ),
        (
            "Monthly shipments",
            _range(vendor_request.monthly_shipment_from, vendor_request.monthly_shipment_to),
        ),
        ("Inbound volume", _range(vendor_request.inbound_from, vendor_request.inbound_to)),
        ("Outbound volume", _range(vendor_request.outbound_from, vendor_request.outbound_to)),
        ("Additional notes", clean(vendor_request.footer_message)),
    ]
    return "\n".join(f"{label}: {value}" for label, value in details if value)


def _range(start, end):
    if start and end:
        return f"{start} to {end}"
    return start or end or ""


def request_attachments_content(attachments):
    """Extract every stored request attachment for the intent model.

    The existing request form accepts at most ten files and 10 MB per file.
    Discovery reads them one at a time, so it can cover that whole set while
    retaining the extractor's per-file and combined text limits.
    """
    from django.core.files.uploadedfile import SimpleUploadedFile

    from ..shared import gptfiles

    text_blocks = []
    image_parts = []
    notes = []
    text_budget = gptfiles.TOTAL_CHARS

    for stored in attachments:
        name = stored.original_name or os.path.basename(stored.file.name)
        try:
            with stored.file.open("rb") as source:
                blob = source.read(gptfiles.MAX_BYTES_PER_FILE + 1)
        except OSError as exc:
            raise ValueError(f"Could not read request attachment {name}: {exc}") from exc
        upload = SimpleUploadedFile(name=name, content=blob)
        extracted, errors = gptfiles.collect([upload])
        if errors:
            raise ValueError(f"Could not read request attachment {name}: {'; '.join(errors)}")

        text, images = gptfiles.as_prompt_parts(extracted)
        if text:
            if len(text) > text_budget:
                text = text[:text_budget]
                notes.append(
                    f"Attachment text was limited to {gptfiles.TOTAL_CHARS:,} characters "
                    "across this request."
                )
            text_blocks.append(text)
            text_budget -= len(text)
        for image in images:
            image_parts.append(image)
            text_blocks.append(f"Attached image for visual review: {name}.")
            notes.append(f"{name}: image content was supplied to the AI for visual analysis.")

    return "\n\n".join(text_blocks), image_parts, notes


def continent_code(value, country=""):
    """A continent *code* from whatever is to hand.

    The rest of the module filters on codes ("EU"), while the model is asked
    for a readable name ("Europe"); storing whichever arrived first would make
    the column unfilterable. The country wins when known, because it comes from
    the country master rather than from prose.
    """
    from_country = continent_of(country) if country else ""
    if from_country:
        return from_country
    text = (value or "").strip()
    if not text:
        return ""
    if len(text) == 2 and text.isalpha():
        return text.upper()
    for code, label in continent_choices(blank_label=""):
        if code and label.casefold() == text.casefold():
            return code
    return ""


# ── step 2: find companies that match it ────────────────────────────────────

VENDOR_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["vendors"],
    "properties": {
        "vendors": {
            "type": "array",
            "description": f"Up to {MAX_RESULTS} real companies, best match first.",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "company_name", "contact_person", "contact_number", "email",
                    "website", "country", "services_offered", "certifications",
                    "ai_confidence_score", "ai_rationale", "source_url",
                ],
                "properties": {
                    "company_name": {"type": "string", "description": "Registered trading name."},
                    "contact_person": {
                        "type": "string",
                        "description": "Named contact if one is published. Empty string if not — never guess a name.",
                    },
                    "contact_number": {
                        "type": "string",
                        "description": "Published phone number in international format. Empty string if not published.",
                    },
                    "email": {
                        "type": "string",
                        "description": "Published contact email. Empty string if not published — never construct one.",
                    },
                    "website": {"type": "string", "description": "Company website, absolute https URL."},
                    "country": {"type": "string", "description": "Country the facility is in, in full."},
                    "services_offered": {
                        "type": "array",
                        "description": "Services this company actually advertises.",
                        "items": {"type": "string"},
                    },
                    "certifications": {
                        "type": "array",
                        "description": "Certifications evidenced on their own site, e.g. 'GDP', 'ISO 13485'.",
                        "items": {"type": "string"},
                    },
                    "ai_confidence_score": {
                        "type": "integer",
                        "description": "0-100: how certain you are this company is real, operates in the "
                                       "requested country, and provides the requested service. Score low "
                                       "when details came from a directory rather than the company's own site.",
                    },
                    "ai_rationale": {
                        "type": "string",
                        "description": "One sentence on why this company fits the brief.",
                    },
                    "source_url": {
                        "type": "string",
                        "description": "The page the details were read from.",
                    },
                },
            },
        },
    },
}

SEARCH_SYSTEM = (
    "You find real third-party logistics providers for Meril Life Sciences using web "
    "search. Every company you return must exist and must be findable at the URL you "
    "cite — you are building a shortlist a procurement team will contact, so a "
    "plausible-sounding invention is worse than a short list. Only report contact "
    "details that are actually published; leave a field empty rather than guessing it. "
    "Prefer the company's own website over directories, and score confidence down when "
    "you could not reach the company's own site."
)


def discover_vendors(intent, limit=MAX_RESULTS):
    """Browse for vendors matching ``intent``. Returns a list of dicts.

    Raises ``RuntimeError`` when the AI client is unavailable.
    """
    client = _get_client()
    if client is None:
        raise RuntimeError(AI_UNAVAILABLE)

    wanted = {
        "service_type": intent.get("service_type") or "3PL warehousing",
        "country": intent.get("country") or "",
        "continent": intent.get("continent") or "",
        "region": intent.get("region") or "",
        "cargo_type": intent.get("cargo_type") or "",
        "special_requirements": intent.get("special_requirements") or [],
        "keywords": intent.get("keywords") or [],
    }
    response = client.with_options(timeout=SEARCH_TIMEOUT).responses.create(
        model=SEARCH_MODEL,
        tools=[{"type": "web_search"}],
        input=[
            {"role": "system", "content": SEARCH_SYSTEM},
            {
                "role": "user",
                "content": (
                    f"Search the web and return up to {limit} logistics providers matching "
                    f"this sourcing brief. Use the company's own website for contact details "
                    f"wherever you can reach it.\n\n"
                    + json.dumps(wanted, indent=2, default=str)
                ),
            },
        ],
        text={
            "format": {
                "type": "json_schema",
                "name": "discovered_vendors",
                "strict": True,
                "schema": VENDOR_SCHEMA,
            },
        },
    )
    return _parse_vendors(response, intent, limit)


def _parse_vendors(response, intent, limit):
    """Pull the vendor list out of a Responses result and clean each row.

    Defensive on purpose: this is the only model output in the module that is
    not covered by an existing in-repo precedent, so a shape change should
    produce an empty list and a logged warning rather than a 500.
    """
    raw = getattr(response, "output_text", "") or ""
    try:
        parsed = json.loads(raw) if raw else {}
    except ValueError:
        logger.warning("discovery: model returned non-JSON output (%d chars)", len(raw))
        return []
    rows = parsed.get("vendors") if isinstance(parsed, dict) else None
    if not isinstance(rows, list):
        logger.warning("discovery: no 'vendors' list in model output")
        return []

    cleaned, seen = [], set()
    fallback_country = intent.get("country") or ""
    for row in rows[: limit * 2]:
        vendor = _clean_vendor(row, fallback_country)
        if vendor is None:
            continue
        # One row per company. The model occasionally returns a group and a
        # subsidiary under the same name and site.
        key = (vendor["company_name"].casefold(), vendor["website"].casefold())
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(vendor)
        if len(cleaned) >= limit:
            break
    cleaned.sort(key=lambda v: v["ai_confidence_score"], reverse=True)
    return cleaned


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def _clean_vendor(row, fallback_country):
    """Coerce one model row into our field shape, or None if unusable."""
    if not isinstance(row, dict):
        return None
    name = _text(row.get("company_name"))
    if not name:
        return None

    website = _text(row.get("website"))
    if website and not website.lower().startswith(("http://", "https://")):
        website = "https://" + website

    email = _text(row.get("email")).lower()
    if email and not _EMAIL_RE.match(email):
        email = ""

    country = canonical_country(_text(row.get("country"))) or _text(row.get("country")) or fallback_country

    try:
        score = int(row.get("ai_confidence_score") or 0)
    except (TypeError, ValueError):
        score = 0

    return {
        "company_name": name[:200],
        "contact_person": _text(row.get("contact_person"))[:150],
        "contact_number": _text(row.get("contact_number"))[:40],
        "email": email[:254],
        "website": website[:300],
        "country": country[:100],
        "continent": continent_code("", country)[:60],
        "services_offered": _str_list(row.get("services_offered")),
        "certifications": _str_list(row.get("certifications")),
        "ai_confidence_score": max(0, min(100, score)),
        "ai_rationale": _text(row.get("ai_rationale")),
        "source_url": _text(row.get("source_url"))[:500],
    }


def _text(value):
    return str(value).strip() if value is not None else ""


def _str_list(value):
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        text = _text(item)
        if text and text not in out:
            out.append(text)
    return out[:20]


# ── mapping discovered services onto the capability master ──────────────────

#: Keyword fragments that imply a capability. Matched case-insensitively
#: against the discovered services and certifications. The right-hand side is a
#: capability ``code``; codes that are not in the master at call time are
#: dropped, so an admin removing a capability cannot break the mapping and an
#: admin adding one is simply not auto-matched until a phrase is added here.
CAPABILITY_HINTS = {
    "gdp_certification": ("gdp", "good distribution practice"),
    "iso_certification": ("iso 9001", "iso 13485", "iso14001", "iso 14001", "iso"),
    "temperature_capability": ("cold chain", "cold-chain", "temperature", "refrigerat",
                               "2-8", "2–8", "chilled", "frozen", "ambient control"),
    "bonded_warehouse": ("bonded", "free trade zone", "free zone", "ftz", "customs warehouse"),
    "customs_clearance": ("customs clearance", "customs broker", "brokerage", "cha", "clearing agent"),
    "last_mile_distribution": ("last mile", "last-mile", "final mile", "courier", "distribution network"),
    "regulatory_support": ("regulatory", "mdr", "ce mark", "compliance support"),
    "sfdc_integration": ("salesforce", "sfdc"),
    "edi_capability": ("edi", "electronic data interchange", "api integration"),
    "medtech_healthcare_experience": ("medical device", "medtech", "med-tech", "healthcare",
                                      "pharmaceutical", "pharma", "life science"),
}


def _mentions(haystack, hint):
    """Whole-token match for ``hint`` inside ``haystack``.

    Substring matching is wrong here: the short codes ("edi", "iso", "gdp",
    "cha") appear inside ordinary words, and plain ``in`` mapped "medical
    device logistics" onto EDI capability via the "edi" in "m-edi-cal".
    Boundaries are non-alphanumeric so "2-8" still matches "2-8°C" and "cold
    chain" still matches "cold chain storage".
    """
    pattern = rf"(?<![a-z0-9]){re.escape(hint)}(?![a-z0-9])"
    return re.search(pattern, haystack) is not None


def map_capability_codes(services, certifications):
    """Capability codes implied by discovered free text.

    Resolved against the live master every call — the capability list is
    admin-editable at runtime, so a hardcoded set would silently rot.
    """
    haystack = " | ".join(list(services or []) + list(certifications or [])).casefold()
    if not haystack.strip():
        return []
    available = {c.code for c in active_capabilities()}
    return [
        code for code, hints in CAPABILITY_HINTS.items()
        if code in available and any(_mentions(haystack, hint) for hint in hints)
    ]


# ── RFQ documents ───────────────────────────────────────────────────────────

def documents_text(files):
    """Extract text from uploaded RFQ files. Returns ``(text, notes)``.

    Delegates to :mod:`vendorlink.agents.shared.gptfiles`, which is the module's existing
    extractor. There is no OCR anywhere in the repo, so a scanned PDF yields
    nothing — that fact is returned in ``notes`` rather than passing silently,
    because searching on less than the user supplied looks identical to
    searching on all of it.
    """
    from ..shared import gptfiles

    if not files:
        return "", []
    attachments, errors = gptfiles.collect(files)
    notes = list(errors or [])
    blocks = []
    for attachment in attachments:
        if attachment.kind == "image":
            notes.append(f"{attachment.name}: images are not read for discovery.")
            continue
        text = (attachment.text or "").strip()
        if not text:
            notes.append(f"{attachment.name}: no readable text (a scanned document needs OCR, which this platform does not have).")
            continue
        if attachment.truncated:
            notes.append(f"{attachment.name}: only the first part was read — the file is long.")
        notes.extend(attachment.notes or [])
        blocks.append(f"--- {attachment.name} ---\n{text}")
    return "\n\n".join(blocks), notes


# ── the background run ──────────────────────────────────────────────────────

def start_run(run):
    """Run discovery for ``run`` in the background; the browser polls the row.

    On the Celery worker when one answers, else a thread here — see
    core/background.dispatch.
    """
    from core.background import dispatch

    from ...tasks import discovery_run_task

    dispatch(discovery_run_task, run.pk)


def execute_run(run_id):
    """Do the work for one run and persist the outcome. Safe to call directly."""
    from ...models import VendorDiscoveryRun

    run = VendorDiscoveryRun.objects.filter(pk=run_id).first()
    if run is None:
        return
    VendorDiscoveryRun.objects.filter(pk=run.pk).update(
        status=VendorDiscoveryRun.STATUS_RUNNING,
        started_at=timezone.now(),
        error="",
    )
    try:
        images = []
        if run.request_id:
            _, images, _ = request_attachments_content(
                run.request.attachments.order_by("pk")
            )
        intent = extract_intent(
            brief=run.brief,
            service_type=run.service_type,
            country=run.country,
            documents_text=run.documents_text,
            documents_images=images,
        )
        vendors = discover_vendors(intent)
        VendorDiscoveryRun.objects.filter(pk=run.pk).update(
            status=VendorDiscoveryRun.STATUS_DONE,
            intent_json=json.dumps(intent, default=str),
            results_json=json.dumps(vendors, default=str),
            continent=intent.get("continent") or run.continent,
            model_used=f"{DEFAULT_MODEL} + {SEARCH_MODEL}",
            finished_at=timezone.now(),
            error="",
        )
    except Exception as exc:
        logger.exception("discovery run %s failed", run.pk)
        VendorDiscoveryRun.objects.filter(pk=run.pk).update(
            status=VendorDiscoveryRun.STATUS_FAILED,
            error=_user_facing_error(exc),
            finished_at=timezone.now(),
        )


def _user_facing_error(exc):
    """Turn an SDK exception into something a procurement user can act on."""
    name = type(exc).__name__
    text = str(exc)
    if "credit" in text.lower() or "insufficient_quota" in text or name == "RateLimitError":
        return ("The AI account has no credits remaining, so discovery could not run. "
                "Ask IT to top up the OpenAI billing account, then try again.")
    if name in ("APITimeoutError", "APIConnectionError"):
        return "The AI service did not respond in time. Try again in a few minutes."
    if name == "AuthenticationError":
        return "The AI service rejected the configured key. Ask IT to check TEST_OPENAI_API_KEY."
    if text == AI_UNAVAILABLE:
        return "AI features are not configured on this environment."
    return f"Discovery failed: {text[:300]}"
