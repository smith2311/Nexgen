"""The optional "Key Points" narrative on VendorLink reports.

``vendorlink/reports.py`` works out every number without AI. This module turns
those numbers into a short JSON extract (:func:`request_ai_source`,
:func:`aggregate_ai_source`) and asks the model for a summary, key points,
risks and opportunities (:func:`build_ai_report`) — only when the page was
opened with ``?ai=1``, so a normal report never waits on the network.
"""

import json
import logging
import os

from ..shared.openai_client import DEFAULT_MODEL, PLAIN_ENGLISH, _get_client

logger = logging.getLogger(__name__)

AI_REPORT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "key_points", "risks", "opportunities"],
    "properties": {
        "summary": {
            "type": "string",
            "description": "A concise executive summary based only on the supplied report data.",
        },
        "key_points": {
            "type": "array",
            "items": {"type": "string"},
            "description": "3-6 short bullets naming the most important things that happened.",
        },
        "risks": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Commercial risks, caveats, or data limitations. Empty if none.",
        },
        "opportunities": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Negotiation, follow-up, or process opportunities. Empty if none.",
        },
    },
}

AI_REPORT_PROMPT = """You write clean procurement reports for Meril Life Sciences.

Use only the JSON report data supplied by the application. Do not invent vendors,
currencies, awards, savings, risks, or dates. Keep currencies explicit, and never
sum or compare different currencies as if they are one money. Highlight what
happened, what mattered, and what management should notice.

Return only structured JSON matching the schema."""

# Same style rule as the evaluator and the chat, imported rather than
# restated so the three cannot drift apart.
AI_REPORT_PROMPT += PLAIN_ENGLISH


def request_ai_source(report):
    """Small, JSON-safe extract for the OpenAI narrative layer."""
    return {
        "scope": "single_request",
        "subject": report["vr"].subject,
        "reference_id": report["vr"].reference_id,
        "country": report["vr"].country,
        "created_at": report["vr"].created_at.isoformat(),
        "summary": report["summary"],
        "verdict": report["verdict"],
        "currency": report["currency"],
        "bid_count": report["bid_count"],
        "vendor_count": report["vendor_count"],
        "cheapest": (
            {"vendor": report["cheapest"].name, "total": report["cheapest"].total}
            if report["cheapest"] else None
        ),
        "awarded": (
            {
                "vendor": report["award"].vendor_name,
                # Same dead field as in aggregate_ai_source below: BidAward
                # lost `status` when awarding stopped being a vendor
                # conversation. "notified" is the state that remains -- false
                # means the winning vendor was never actually told.
                "notified": bool(report["award"].notified_at),
                "amount": float(report["award"].awarded_amount or 0),
                "currency": report["award"].awarded_currency,
            }
            if report["award"] else None
        ),
        "vendors": [
            {
                "name": row.name,
                "currency": row.currency,
                "total": row.total,
                "bid_count": row.bid_count,
                "is_cheapest": row.is_cheapest,
                "is_awarded": row.is_awarded,
                "premium_pct": row.premium_pct,
                "premium_abs": row.premium_abs,
                "blacklisted": row.blacklisted,
                "comparable": row.comparable,
            }
            for row in report["rows"]
        ],
        "mixed_currency": report["mixed_currency"],
        "excluded_currencies": [row.currency for row in report["excluded"]],
    }


def aggregate_ai_source(report):
    """JSON-safe extract for date-range / selected-request reports."""
    return {
        "scope": "aggregate",
        "title": report["report_title"],
        "scope_label": report["report_scope"],
        "currency": report["currency"],
        "request_count": report["request_count"],
        "bid_count": report["bid_count"],
        "vendor_count": report["vendor_count"],
        "awarded_count": report["awarded_count"],
        "awarded_total": report["awarded_total"],
        "cheapest_total": report["cheapest_total"],
        "premium_total": report["premium_total"],
        "premium_pct": report["premium_pct"],
        "summary": report["summary"],
        "excluded_requests": report["excluded_requests"],
        "months": [
            {
                "month": month["name"],
                "requests": month["requests"],
                "bids": month["bids"],
                "awarded_count": month["awarded_count"],
                "cheapest_sum": month["cheapest_sum"],
                "awarded_sum": month["awarded_sum"],
                "premium": month["premium"],
                "premium_pct": month["premium_pct"],
            }
            for month in report["months"]
        ],
        "outcomes": report["outcomes"],
        "wins": report["wins"],
        "requests": [
            {
                "subject": entry["vr"].subject,
                "reference_id": entry["vr"].reference_id,
                "country": entry["vr"].country,
                "created_at": entry["vr"].created_at.isoformat(),
                "currency": entry["currency"],
                "bid_count": entry["bid_count"],
                "vendor_count": entry["vendor_count"],
                "cheapest_vendor": entry["cheapest"].name if entry["cheapest"] else "",
                "cheapest_total": entry["cheapest"].total if entry["cheapest"] else None,
                "awarded_vendor": entry["award"].vendor_name if entry["award"] else "",
                # Was "award_status", reading BidAward.status -- a field removed
                # in 0001_vendorlink_initial (it is created and then dropped in
                # that squash, along with vl_award_email_status_idx) when the
                # award stopped being a conversation. There is no longer a
                # notified/accepted/declined state to report: the requester
                # nominates unilaterally, so an award existing IS the outcome,
                # which "awarded_vendor" above already carries.
                #
                # notified_at is the one piece of award state that survived, and
                # it is worth giving the narrative -- null means the winning
                # vendor was never actually told, which a report should be able
                # to call out. See BidAward and awards.py.
                "award_notified": bool(entry["award"].notified_at) if entry["award"] else False,
                "awarded_premium_pct": (
                    entry["awarded_row"].premium_pct if entry["awarded_row"] else None
                ),
                "awarded_unranked": entry["awarded_unranked"],
            }
            for entry in report["per_request"][:30]
        ],
    }


def build_ai_report(source, requested=False):
    """Optional OpenAI narrative for a deterministic report.

    Report pages render instantly without this. The OpenAI call is made only
    from URLs that explicitly ask for it (``?ai=1``), so a normal report never
    blocks on the network and tests keep their reproducible arithmetic path.
    """
    empty = {
        "requested": requested,
        "available": False,
        "summary": "",
        "key_points": [],
        "risks": [],
        "opportunities": [],
        "error": "",
    }
    if not requested:
        return empty
    if not os.getenv("TEST_OPENAI_API_KEY"):
        empty["error"] = "Key Points are unavailable right now."
        return empty

    try:
        client = _get_client()
        if client is None:
            raise RuntimeError("OpenAI client is unavailable.")
        model = DEFAULT_MODEL
        response = client.chat.completions.create(
            model=model,
            temperature=0.2,
            messages=[
                {"role": "system", "content": AI_REPORT_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "Create the executive narrative for this VendorLink report.\n\n"
                        + json.dumps(source, indent=2, default=str)
                    ),
                },
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "vendorlink_report_narrative",
                    "strict": True,
                    "schema": AI_REPORT_SCHEMA,
                },
            },
        )
        parsed = json.loads(response.choices[0].message.content or "{}")
        return {
            "requested": True,
            "available": True,
            "summary": (parsed.get("summary") or "").strip(),
            "key_points": parsed.get("key_points") or [],
            "risks": parsed.get("risks") or [],
            "opportunities": parsed.get("opportunities") or [],
            "error": "",
        }
    except Exception:
        logger.exception("Report narrative failed")
        empty["error"] = "Key Points are unavailable right now."
        return empty
