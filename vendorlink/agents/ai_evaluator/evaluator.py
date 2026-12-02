"""OpenAI-backed 3PL bid evaluator for VendorLink.

Evaluations run in-process through the shared OpenAI client
(:mod:`vendorlink.agents.shared.openai_client`). The page polls the stored
evaluation status while the background thread completes the request.

The evaluator follows one decision rule — recommend the cheapest vendor
that can ALSO deliver every service the request requires — and the same
result shape: explicit *points* (short bullet reasons) both for the overall
decision and for each ranked vendor, so buyers can see exactly why a vendor
was picked for the request that was raised. :func:`apply_evaluation_result`
is the one place that shape gets written onto a ``VendorEvaluation`` row.

Entry points:
    run_evaluation_async(vendor_request_pk)   # Celery worker, else a thread
    build_payload(vendor_request)             # the data the model is given
"""

import json
import logging
from collections import defaultdict
from datetime import date

from ... import bidcompare
from ...capabilities import capability_rows
from ..shared.openai_client import DEFAULT_MODEL, PLAIN_ENGLISH, _get_client

logger = logging.getLogger(__name__)


# ── The decision brain ──────────────────────────────────────────────────────
SYSTEM_PROMPT = """You are the 3PL vendor bid evaluator for Meril Life Sciences. You are given ONE procurement request and every vendor's price bid(s) for it, and you must decide which single vendor to recommend.

THE DECISION RULE (this is the whole job):
Recommend the vendor with the BEST (lowest) price that can ALSO deliver EVERY service the request requires, on ALL terms. Price alone never wins — a cheaper vendor that cannot deliver all required services must NOT be recommended over a slightly costlier vendor that can.

INPUT SHAPE:
- `requirements` = the request's warehouse space, storage temperature, monthly/inbound/outbound volumes, product_verticals and scope_of_work (scope_of_work may be HTML — read the text).
- `service_catalogue` = the full list of services a vendor can be evaluated on.
- Each vendor has: `services` (a {service name: true/false} matrix), `services_provided`, `services_missing`, `score` (facility/support/compliance/delivery/overall ratings 1-5, is_blacklisted, blacklist_reason, notes — score may be {} meaning unrated), `best_bid_total`, `best_bid_currency`, `best_bid_is_staff_selected`, and every `bids` revision.

STEP 1 — INFER REQUIRED SERVICES:
From `requirements`, `product_verticals` and `scope_of_work`, infer which services from `service_catalogue` this request REQUIRES. Be evidence-based:
- A stated storage temperature / cold-chain / °C range → "Temperature Capability" required.
- Cross-border, imports/exports, or a foreign country context → "Customs Clearance" and often "Bonded Warehouse".
- Pharma / medical / regulated product verticals → "GDP Certification", "ISO Certification", "Regulatory Support".
- Distribution / delivery / high outbound volume in scope → "Last-Mile Distribution".
- Explicit systems/integration language (SAP, Salesforce, EDI) → "SFDC Integration" / "EDI Capability".
Only mark a service required when the request genuinely implies it. If the request is vague and implies no specific service, treat the required set as empty and say so.

STEP 2 — DETERMINE ELIGIBILITY (per vendor):
A vendor is ELIGIBLE to be recommended ONLY if BOTH:
  (a) score.is_blacklisted is NOT true, AND
  (b) it provides EVERY required service from Step 1 (none of the required services appear in its services_missing).
A vendor that is blacklisted, or is missing even one required service, is INELIGIBLE — it can still appear in the ranking (so the buyer sees it), but it can NEVER be the recommended_vendor.
If score.overall_rating < 2 (and a score exists), the vendor stays eligible but is low-confidence — note it.

STEP 3 — CHECK ALL TERMS:
- CURRENCY: bids may be in different currencies. NEVER treat raw totals in different currencies as directly comparable. If eligible vendors quote different currencies, say so explicitly in the overall reasoning and rank cautiously; prefer same-currency comparison unless one is overwhelmingly cheaper.
- If best_bid_is_staff_selected is true for a vendor, that bid was hand-picked by staff as the one to use — respect it as that vendor's price.
- Factor compliance_rating and delivery_reliability as tie-breakers between eligible vendors of similar price.

STEP 4 — PICK THE WINNER:
Among ELIGIBLE vendors only, recommend the one with the LOWEST best_bid_total (same-currency). Break near-ties (within ~5%) using overall_rating, then compliance_rating.
If NO vendor is eligible (every vendor is blacklisted or missing a required service), set recommended_vendor to the eligible-closest vendor that covers the MOST required services at the best price, and make it unmistakable in the reasoning that no vendor covers 100% of required services.

OUTPUT RULES:
- `required_services`: the exact list you inferred in Step 1 (may be empty).
- `ranked_vendors`: EVERY vendor, ordered best (index 0) to worst. Eligible vendors rank above ineligible ones; among eligible, cheapest first.
- Each vendor's `eligible` boolean and `missing_services` list must be filled honestly.
- Each vendor's `reasoning` (1-2 sentences) MUST state whether it can deliver all required services and its price standing — e.g. "Delivers all 4 required services; lowest eligible price at INR 64,159." or "Cheapest bid but INELIGIBLE — missing Bonded Warehouse & Customs Clearance."
- `recommended_vendor` MUST equal ranked_vendors[0].name UNLESS index 0 is ineligible, in which case it equals the first eligible vendor's name.
- `reasoning` (overall, 2-4 sentences): name the required services you inferred, the winner and why, and any currency/blacklist/eligibility caveats.

POINTS (why THIS vendor for THIS request):
- `decision_points`: 3 to 6 short, concrete bullet points justifying the recommended vendor AGAINST THIS SPECIFIC REQUEST. Each point must be one line, factual, and cite the number or service that drives it — e.g. "Lowest eligible quote: INR 64,159 — 12% below the next eligible vendor", "Covers all 4 required services including Temperature Capability (2–8 °C storage requested)", "Compliance rating 5/5 — highest among eligible vendors". Do NOT write generic filler like "good vendor" or "competitive pricing".
- Each ranked vendor's `points`: 2 to 4 one-line bullets summarising that vendor's specific strengths and disqualifiers for this request — e.g. "Missing Bonded Warehouse — required for cross-border scope", "Storage cost INR 40,000 is the cheapest single line item".
- Points are read as a bullet list in the UI. No numbering, no markdown, no trailing periods required.

Return ONLY the structured JSON. No markdown, no preamble."""

SYSTEM_PROMPT += PLAIN_ENGLISH


OUTPUT_SCHEMA = {
    "type": "object",
    "required": ["recommended_vendor", "reasoning", "required_services",
                 "decision_points", "ranked_vendors"],
    "additionalProperties": False,
    "properties": {
        "recommended_vendor": {
            "type": "string",
            "description": "Name of the recommended vendor: the cheapest ELIGIBLE (non-blacklisted, provides all required services) vendor.",
        },
        "reasoning": {
            "type": "string",
            "description": "2-4 sentence overall explanation: inferred required services, the winner and why, plus currency/blacklist/eligibility caveats.",
        },
        "required_services": {
            "type": "array",
            "description": "Services inferred as REQUIRED by this request (subset of service_catalogue). May be empty.",
            "items": {"type": "string"},
        },
        "decision_points": {
            "type": "array",
            "description": "3-6 short one-line bullet points justifying the recommended vendor for THIS request, each citing a concrete number or service.",
            "items": {"type": "string"},
        },
        "ranked_vendors": {
            "type": "array",
            "description": "Every vendor ranked best (index 0) to worst. Eligible above ineligible; among eligible cheapest first.",
            "items": {
                "type": "object",
                "required": ["name", "total_bid", "currency", "eligible",
                             "missing_services", "reasoning", "points"],
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "total_bid": {"type": "number"},
                    "currency": {"type": "string"},
                    "eligible": {
                        "type": "boolean",
                        "description": "True only if NOT blacklisted AND provides every required service.",
                    },
                    "missing_services": {
                        "type": "array",
                        "description": "Required services this vendor cannot deliver (empty if it covers all).",
                        "items": {"type": "string"},
                    },
                    "reasoning": {"type": "string"},
                    "points": {
                        "type": "array",
                        "description": "2-4 one-line bullets on this vendor's specific strengths / disqualifiers for this request.",
                        "items": {"type": "string"},
                    },
                },
            },
        },
    },
}


# ── Payload builder (shared with the JSON API view) ─────────────────────────
def _bid_total(bid):
    fields = ["storage_cost", "inbound_cost", "outbound_cost", "pick_cost",
              "packing_cost", "last_mile_charges", "manpower_charges"]
    return float(sum(float(getattr(bid, f) or 0) for f in fields))


def build_payload(vr, bids=None):
    """Assemble the request + per-vendor bid/score/capability data for the model."""
    from ...models import VendorBid

    # Read the capability master once. It is the payload's `service_catalogue`
    # AND the per-vendor services loop below, and those two must be the same
    # list or the model is told a vendor lacks a service that was never asked
    # about.
    catalogue = capability_rows()

    all_bids = list(bids) if bids is not None else list(
        VendorBid.objects.filter(vendor_request=vr)
        .select_related("submitted_by", "vendor_registration__vendor")
        # Capabilities are a join now, so without this the services loop is one
        # query per bidding vendor.
        .prefetch_related("vendor_registration__vendor__capabilities",
                          "vendor_registration__vendor__commercials")
    )

    groups = defaultdict(list)
    for b in all_bids:
        groups[bidcompare.vendor_key_for(b)].append(b)

    vendors_data = []
    for _, bids in groups.items():
        selected = next((b for b in bids if b.is_selected), None)
        best = selected or min(bids, key=_bid_total)
        reg = best.vendor_registration

        score_data = {}
        if reg and reg.vendor_id:
            try:
                s = reg.vendor.score
                score_data = {
                    "facility_rating": s.facility_rating,
                    "support_rating": s.support_rating,
                    "compliance_rating": s.compliance_rating,
                    "delivery_reliability": s.delivery_reliability,
                    "overall_rating": s.overall_rating,
                    "is_blacklisted": s.is_blacklisted,
                    "blacklist_reason": s.blacklist_reason,
                    "notes": s.notes,
                }
            except Exception:
                pass

        caps, services = {}, {}
        services_provided, services_missing = [], []
        if reg and reg.vendor_id:
            v = reg.vendor
            for field, label, _ in catalogue:
                # has_capability, not getattr: the nine booleans are gone, so
                # getattr would answer False for every vendor and the model
                # would be told nobody can do anything.
                val = v.has_capability(field)
                caps[field] = val
                services[label] = val
                (services_provided if val else services_missing).append(label)

        rate_card_state = "none"
        if reg and reg.vendor_id:
            eligible_cards = [
                card for card in reg.vendor.commercials.all()
                if (card.currency or "").upper() == (best.currency or "").upper()
                and card.expiry_state in {"ok", "soon"}
            ]
            if eligible_cards:
                current_card = max(
                    eligible_cards,
                    key=lambda card: (card.contract_start or date.min, card.created_at),
                )
                rate_card_state = (
                    f"expiring in {current_card.days_to_expiry} days"
                    if current_card.expiry_state == "soon" else "current"
                )

        vendors_data.append({
            "vendor_name": reg.vendor_name if reg else (
                best.submitted_by.get_full_name() or best.submitted_by.username
            ),
            "registration_id": reg.pk if reg else None,
            "rate_card_state": rate_card_state,
            "capabilities": caps,
            "services": services,
            "services_provided": services_provided,
            "services_missing": services_missing,
            "services_provided_count": len(services_provided),
            "services_total": len(catalogue),
            "score": score_data,
            "bids": [
                {
                    "bid_number": b.bid_number,
                    "currency": b.currency,
                    "storage_cost": float(b.storage_cost or 0),
                    "inbound_cost": float(b.inbound_cost or 0),
                    "outbound_cost": float(b.outbound_cost or 0),
                    "pick_cost": float(b.pick_cost or 0),
                    "packing_cost": float(b.packing_cost or 0),
                    "last_mile_charges": float(b.last_mile_charges or 0),
                    "manpower_charges": float(b.manpower_charges or 0),
                    "total_cost": _bid_total(b),
                    "notes": b.notes,
                    "submitted_at": b.submitted_at.isoformat(),
                    "staff_selected": b.is_selected,
                }
                for b in sorted(bids, key=_bid_total)
            ],
            "best_bid_total": _bid_total(best),
            "best_bid_currency": best.currency,
            "best_bid_is_staff_selected": bool(selected),
        })

    vendors_data.sort(key=lambda v: v["best_bid_total"])

    return {
        "request_id": vr.pk,
        # The reference is how staff actually name a request -- they ask Meril
        # GPT to "analyse RFI-2026-000004". Without it in the payload the model
        # had no way to resolve that string to a request and could only guess,
        # so a question phrased by reference number was unanswerable.
        "reference": vr.reference_id or "",
        "subject": vr.subject,
        "country": vr.country,
        "requirements": {
            "warehouse_space": vr.warehouse_space_range,
            "storage_temp": vr.storage_temp_range,
            "monthly_shipment": vr.monthly_shipment_range,
            "inbound": vr.inbound_range,
            "outbound": vr.outbound_range,
            "product_verticals": vr.product_verticals,
            "scope_of_work": vr.scope_of_work,
        },
        "service_catalogue": [label for _, label, _ in catalogue],
        "bid_window_status": vr.bid_window_status,
        "vendors": vendors_data,
    }


# ── Evaluation ──────────────────────────────────────────────────────────────
def evaluate(vr):
    """Call OpenAI and return the parsed result dict. Raises on failure."""
    client = _get_client()
    if client is None:
        raise RuntimeError(
            "AI client is not configured — set TEST_OPENAI_API_KEY and install the openai package."
        )

    payload = build_payload(vr)
    if not payload["vendors"]:
        raise RuntimeError("No bids have been submitted for this request yet.")

    response = client.chat.completions.create(
        model=DEFAULT_MODEL,
        temperature=0,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "Evaluate this Meril 3PL procurement request and its vendor bids. "
                    "Apply the decision rule and return the structured ranking with "
                    "concrete points.\n\n"
                    + json.dumps(payload, indent=2, default=str)
                ),
            },
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "vendor_bid_evaluation",
                "strict": True,
                "schema": OUTPUT_SCHEMA,
            },
        },
    )

    content = response.choices[0].message.content
    result = json.loads(content)
    return result


def apply_evaluation_result(evaluation, result):
    """Write a completed evaluation result onto its VendorEvaluation row.

    The one place that decides what a "result" looks like on the model, so a
    field renamed or added here is persisted consistently.
    """
    from django.utils import timezone

    from ...models import VendorEvaluation

    evaluation.status = VendorEvaluation.STATUS_COMPLETED
    evaluation.recommended_vendor_name = (result.get("recommended_vendor") or "")[:200]
    evaluation.reasoning = result.get("reasoning") or ""
    evaluation.ranked_vendors_json = json.dumps(result.get("ranked_vendors") or [])
    evaluation.required_services_json = json.dumps(result.get("required_services") or [])
    evaluation.decision_points_json = json.dumps(result.get("decision_points") or [])
    evaluation.model_used = ""
    evaluation.error_message = ""
    evaluation.completed_at = timezone.now()
    evaluation.save()


def mark_evaluation_failed(evaluation, message):
    from django.utils import timezone

    from ...models import VendorEvaluation

    evaluation.status = VendorEvaluation.STATUS_FAILED
    evaluation.error_message = str(message)[:2000]
    evaluation.completed_at = timezone.now()
    evaluation.save()


def run_evaluation(vr_pk):
    """Evaluate a request in-process via OpenAI and persist the outcome."""
    from ...models import VendorEvaluation, VendorRequest

    try:
        evaluation = VendorEvaluation.objects.get(vendor_request_id=vr_pk)
    except VendorEvaluation.DoesNotExist:
        logger.error("VendorEvaluation for request %s vanished before evaluation", vr_pk)
        return

    try:
        vr = VendorRequest.objects.get(pk=vr_pk)
        result = evaluate(vr)
    except Exception as exc:
        logger.exception("Bid evaluation failed for request %s", vr_pk)
        mark_evaluation_failed(evaluation, exc)
        return

    apply_evaluation_result(evaluation, result)


def run_evaluation_async(vr_pk):
    """Kick off run_evaluation off the request so it returns at once.

    On the Celery worker when one answers, else a thread here — see
    core/background.dispatch. The page polls the stored evaluation either way.
    """
    from core.background import dispatch

    from ...tasks import run_evaluation_task

    dispatch(run_evaluation_task, vr_pk)
