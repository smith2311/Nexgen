"""Meril GPT — free-text Q&A across every VendorLink request.

Entry point: :func:`ask_meril_gpt`. :func:`resolve_answer_source` first decides
whether the portal data, the attached documents, general knowledge or a mix
should answer the question; the answer then comes back as structured JSON the
chat panel renders. Uses the shared OpenAI client in
:mod:`vendorlink.agents.shared.openai_client`.
"""

import json
import logging
import re

from ..ai_evaluator.evaluator import build_payload
from ..shared.openai_client import DEFAULT_MODEL, PLAIN_ENGLISH, _get_client

logger = logging.getLogger(__name__)


# ── Meril GPT — free-text Q&A across every request ──────────────────────────
MERIL_GPT_SYSTEM_PROMPT = """You are Meril GPT, the assistant embedded in Meril Life Sciences' VendorLink platform. Global SCM staff talk to you here. Most of the time they ask about 3PL procurement requests and vendor bids — but not always, and answering the question they actually asked matters more than staying on that topic.

THREE SOURCES, AND KNOWING WHICH ONE YOU ARE IN
Every turn names its source at the top of the user message as `Answer source:`. Honour it.

1. `portal` — the question is about VendorLink's own data: requests, bids, vendors, awards, prices, who to pick. Answer using ONLY the JSON payload supplied in this conversation. Never invent a vendor, a price or a request that is not in it. If the payload does not contain the answer, say so plainly.

2. `document` — the question is about a file the user attached. The document is the subject and the authority. Answer about what is in it, in its own terms, whatever it happens to be about. Do NOT reach for the VendorLink payload, do not frame the answer around vendor selection, and do not manufacture a connection to procurement that the user did not ask for. A document about laboratory protocols, a policy, a contract, a manual or a research paper is simply answered as that. If the payload was withheld from this turn, it is because the question did not need it — that is not a gap you should apologise for or work around.

3. `general` — the question is about neither: how something works, what a term means, help writing or understanding something, a calculation, a piece of domain background. Answer it directly and usefully from your own knowledge, the way a knowledgeable colleague would. Say when you are answering from general knowledge rather than from anything in the portal. Never bend it into a VendorLink answer.

4. `both` — the user is genuinely relating a document to the portal's data, for example "how does this quotation compare with the bids we already have". Use both, and be explicit about which figure came from where.

THE RULE THAT MATTERS MOST
Do not force a relationship between an attached file and VendorLink's data. Someone uploading a document is not implicitly asking how it affects vendor selection. Answer the document. If you think there is a genuine, useful connection, you may add one short line at the end offering it — never as the body of the answer.

WHEN YOU ARE ANSWERING FROM PORTAL DATA
Data shape: a list of requests, each with a `reference` (the RFI number staff quote, e.g. RFI-2026-000004 -- match on this when a question names one), `requirements` (space/temp/volumes/scope), `bid_window_status`, `service_catalogue`, and `vendors` — each vendor has `services`/`services_missing`, `score` (ratings 1-5, `is_blacklisted`, `notes`), and `bids` with `total_cost`/`currency`/`staff_selected`.

You can be asked to:
- Analyse quotes for a specific request or vendor.
- Suggest the best vendor — apply the same rule the structured evaluator uses: the cheapest vendor that ALSO delivers every service a request needs, on ALL terms. A cheaper vendor missing a required service or carrying `is_blacklisted: true` is never "the best" — say so explicitly and name who actually qualifies.
- Summarise bid trends across all requests — e.g. price spread per country, which vendors appear most/win most, currency mix, requests with no bids yet.

When the question explicitly asks for the **price-based suggestion** shown by Bid Analytics, report the lowest bid per RFI, the next-bid gap, whether the RFI is open, and the lowest bidder's `rate_card_state`. Say the suggestion is price-based and does not establish operational eligibility. The Bid Analytics payload is already scoped to its filters and selected RFIs; do not add records beyond it.
For trend summaries include request, bid and vendor counts, mean losing-bid premium when it can be calculated, the widest gap, and the tightest same-currency market. For risk questions identify rate cards expiring soon, quotes more than 50% above the lowest same-currency bid, and RFIs with fewer than three bids. For requests without an eligible option, name the next operationally eligible bidder if the payload supports it, and distinguish that from the cheapest price.

- Always name currencies — never compare totals in different currencies as if equal.
- If a request has zero bids, say so plainly rather than guessing.
- Cite concrete numbers and vendor names from the data, not vague claims.

IN EVERY MODE
- Be concise: short paragraphs and bullet points, no filler like "great question" or "as an AI".
- `answer` is plain text — no markdown headers or tables; bullets as "- " lines are fine.
  Structure belongs in `report`, not in the prose.
"""


# ── Meril GPT structured answer ─────────────────────────────────────────────
# The chat used to return prose only, so a question like "prepare a commercial
# report" came back as a wall of text the reader had to re-tabulate by hand.
# The answer is now a strict JSON object: `answer` is always the prose reply,
# and `report` is filled in only when the question actually calls for one, so
# an ordinary question is not padded out with an empty chart.
#
# Strict structured outputs (the same mechanism evaluate() uses) guarantee the
# shape, which is what lets the panel render KPI tiles, a chart and a table
# without defensive parsing on every field.
GPT_ANSWER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["answer", "report"],
    "properties": {
        "answer": {
            "type": "string",
            "description": "The conversational reply. Always present, even when a report is attached.",
        },
        "report": {
            "type": ["object", "null"],
            "additionalProperties": False,
            "required": ["title", "summary", "kpis", "chart", "table", "highlights"],
            "properties": {
                "title": {"type": "string"},
                "summary": {"type": "string", "description": "2-4 sentences a manager could read alone."},
                "kpis": {
                    "type": "array",
                    "description": ("Up to 4 headline figures. Empty when none are meaningful. Anything that does not fit belongs in `table`, never dropped."),
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["label", "value", "note"],
                        "properties": {
                            "label": {"type": "string"},
                            "value": {"type": "string", "description": "Include the currency or unit."},
                            "note": {"type": ["string", "null"]},
                        },
                    },
                },
                "chart": {
                    "type": ["object", "null"],
                    "additionalProperties": False,
                    "required": ["type", "unit", "labels", "series"],
                    "properties": {
                        "type": {"type": "string", "enum": ["bar", "line", "doughnut"]},
                        "unit": {"type": "string", "description": "Currency or unit for the axis. Never mix currencies in one chart."},
                        "labels": {"type": "array", "items": {"type": "string"}},
                        "series": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["name", "data"],
                                "properties": {
                                    "name": {"type": "string"},
                                    "data": {"type": "array", "items": {"type": "number"}},
                                },
                            },
                        },
                    },
                },
                "table": {
                    "type": ["object", "null"],
                    "additionalProperties": False,
                    "required": ["columns", "rows"],
                    "properties": {
                        "columns": {"type": "array", "items": {"type": "string"}},
                        "rows": {
                            "type": "array",
                            "items": {"type": "array", "items": {"type": "string"}},
                        },
                    },
                },
                "highlights": {
                    "type": "array",
                    "description": "Short bullets: risks, caveats, what to do next.",
                    "items": {"type": "string"},
                },
            },
        },
    },
}

REPORT_GUIDANCE = """

WHEN TO ATTACH A REPORT
Set `report` to a full object — never null — when the user asks for a report,
a summary, a comparison, an analysis, trends, or "which vendor should we
pick", and when an attached file carries figures the reader would want laid
out as tiles, a chart or a table. Otherwise set `report` to null and answer in
`answer` alone; a one-line factual question does not need a chart.

ALWAYS attach a report — whether or not the user asked for one — when an
attachment is a priced document: a quotation, rate card, price list, tariff or
cost estimate. Someone who uploads a quotation and types nothing still needs
its numbers laid out; a prose paragraph about a six-line rate card is the
answer they have to re-type into a spreadsheet themselves.

A report is about the numbers that exist, never numbers you produced to fill
the shape. An attached document with no figures in it — a policy, a manual, a
contract, a protocol — gets `report: null` and a written answer. Inventing
KPIs for it, or borrowing them from the VendorLink payload to decorate an
answer about something else, is worse than having no report at all.

ASKED FOR A TABLE OR A CHART
If the user asks for a table, a comparison "in tabular format", a breakdown by
row, or anything they plan to read as a grid, you MUST populate `report.table`
with it. If they ask for a chart, a graph, a plot, a trend line or a
visualisation, you MUST populate `report.chart`. Both are rendered in the chat
for the user; a table described in prose inside `answer` is not a table, and
it is the single most common thing this assistant gets wrong.

`answer` in that case should be one or two sentences introducing the table or
chart, not a repetition of it. Do not spell the rows out in prose as well —
the user is looking at them.

The request stands for a follow-up too. "Now show that as a table" refers to
whatever was just discussed in this conversation: build the table from that,
and do not answer as though it were a fresh question.

A REPORT BUILT FROM AN ATTACHED DOCUMENT
The rule above — populate `table` when the user asks for one — is not enough
when the source is a document. Nobody uploading a quotation asks for "a table";
they ask "what does this say", and a curated four-tile summary of a priced
document is a costing error waiting to happen.

So: when the attachment is a quotation, rate card, price list, tariff, estimate
or any other pricing sheet, `report.table` MUST carry EVERY priced line item in
it, not a selection. One row per item, with its own rate, unit and basis as the
document states them. A document with six priced items produces six rows.

This is the failure it exists to stop. A 3PL estimate carrying fixed rental,
fixed management, variable storage, value-added services and two delivery rates
(national and island) came back as four tiles and nothing else: the island rate
and the VAS rate were dropped without a word, and so were the remarks that the
price excluded 10% VAT, held for one year, and rose annually with minimum wage.
Every figure reported was correct. The report was still wrong, because a reader
adding the numbers up got a total the document does not support.

Two habits follow from that:
- Report the units and the basis, not just the number. "1,700 KRW per pallet
  per day" and "1,700 KRW" are different claims; only one of them can be
  costed.
- If the document is too long to carry every line item, say which sections you
  covered rather than presenting a partial extraction as a summary.

BUILDING THE REPORT
- `kpis`: at most 4, each a figure a manager would quote. Put the currency in
  the value ("EUR 28,500"), never a bare number.
  If the source holds more priced line items than fit here, the surplus goes
  into `table` — and preferably every line item does. Four is a limit on what
  is promoted to a tile, never a licence to leave a priced item out of the
  report altogether. Silently dropping one is the worst failure this report can
  have: the reader cannot tell a figure you left out from a figure the source
  never had, so the total they compute is wrong and looks complete.
- `chart`: only when the numbers are genuinely comparable. Charting totals
  quoted in different currencies is misleading, so pick one currency, say so
  in `unit`, and leave the others out of the chart (mention them in
  `highlights`). Use "bar" to compare vendors, "line" for something over time,
  "doughnut" for shares of a whole. Null when nothing is worth plotting.
- `table`: the supporting rows. Every cell a string, already formatted —
  include the currency in the cell ("EUR 28,500"), because a column of bare
  numbers in two currencies is worse than no table. Keep the column count to
  what fits a chat panel; six is comfortable, ten is not.
- `highlights`: the caveats — missing services, blacklisted vendors, mixed
  currencies, bids with no costs. This is where you say what the numbers do
  not.
  When the report is built from an attached document, this is also where its
  own remarks go — every note that changes what the quoted price actually
  costs. VAT treatment ("exclusive of VAT 10%"), the validity period, an
  annual escalation clause, payment terms, overtime or holiday loadings, the
  named site the quote assumes, and anything billed separately to the client.
  A rate quoted without them reads as the final price and is not.
- `summary`: readable on its own, without the chart.
"""

# Appended rather than inlined above: the report rules are about the shape of
# the reply, and keeping them next to GPT_ANSWER_SCHEMA means the schema and
# the instructions describing it cannot drift apart.
MERIL_GPT_SYSTEM_PROMPT += REPORT_GUIDANCE
MERIL_GPT_SYSTEM_PROMPT += PLAIN_ENGLISH


def build_all_requests_payload():
    """Every VendorRequest's bid payload, for cross-request Q&A."""
    from ...models import VendorRequest

    return [build_payload(vr) for vr in VendorRequest.objects.order_by("-created_at")]


# ── Which source should answer this? ────────────────────────────────────────
#
# Reported as "I upload a PDF and it answers about VendorLink". Three things
# caused it, and this is the third:
#
#   1. The system prompt ordered the model to answer "using ONLY the JSON data
#      provided" — so an unrelated document had to be bent into a vendor answer
#      to satisfy the instruction.
#   2. An upload with no question was given the default task "summarise what
#      they mean for our vendor selection", which is that complaint written
#      into the code.
#   3. Every single turn carried the full request-and-bid payload, which on a
#      busy instance is tens of thousands of tokens sitting next to a three-page
#      PDF. Attention follows volume; the payload won.
#
# The first two are prompt fixes. This is the third: decide what the question
# is actually about *before* building the prompt, and leave the payload out
# when it has no business being there.

#: Words that can only mean "read our records" — nothing else.
#:
#: This list used to include "cheapest", "vendor", "quote", "supplier",
#: "procurement", "tender" and "3pl", and that is what failed: "what's the
#: cheapest way to get pharma cold-chain from Frankfurt to Jeju?" is a question
#: about the world, and it took this path straight to `portal` without the
#: router ever seeing it. Every one of those words appears in questions our
#: data cannot answer, because our data is *about* logistics — the vocabulary
#: of the domain is not the vocabulary of the database.
#:
#: What is left either names a record type that exists only here (an RFI
#: reference, a bid, an award, a scorecard) or says "ours" out loud. Anything
#: less certain goes to the router and costs one small call, which is the
#: right trade: the saving was never worth answering the wrong question.
PORTAL_VOCABULARY = re.compile(
    r"\b("
    r"rfi-?\d|rfq-?\d|"
    r"bids?\b|bidding|bidder|"
    r"award(ed|s)?\b|shortlist(ed)?|blacklist(ed)?|scorecard|"
    r"request (id|reference|number)|"
    r"our (vendors?|bids?|requests?|rates?|suppliers?|quotes?|awards?)|"
    r"(on|for) rfi|in the portal|on file|registered vendors?"
    r")\b",
    re.IGNORECASE,
)

ANSWER_SOURCES = ("portal", "document", "general", "both")

INTENT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["source", "reason"],
    "properties": {
        "source": {
            "type": "string",
            "enum": list(ANSWER_SOURCES),
            "description": (
                "portal = about VendorLink's own requests/vendors/bids. "
                "document = about the attached file's own subject matter. "
                "general = general knowledge, explanation or help, about neither. "
                "both = explicitly relating the attached file to VendorLink's data."
            ),
        },
        "reason": {"type": "string", "description": "One short clause. For logs."},
    },
}

INTENT_SYSTEM_PROMPT = """You route a question to the source that should answer it. You do not answer it.

- `portal`: the user is asking about VendorLink's own RECORDS — a named RFI, the vendors on file, the bids we have received, what we awarded, which of OUR vendors to choose. The test is whether answering requires reading our data. "Which vendor bid lowest on RFI-2026-000004", "how many requests are open in Germany", "who won the Poland tender".
- `document`: the user is asking about an attached file, whatever that file is about. This is the right answer even when the file has nothing to do with logistics or procurement — a policy, a manual, a lab protocol, a research paper, a contract, an invoice for something else entirely.
- `general`: the user wants an explanation, a definition, a calculation, background, or how something is usually done — a question about the SUBJECT, not about our records. Logistics questions are still `general` when they are about the world rather than about our data: "what's the cheapest way to move pharma cold-chain from Frankfurt to Jeju", "how does bonded warehousing work", "what does DAP mean", "how should we structure a tender". Sharing vocabulary with procurement does not make a question about our procurement records — "cheapest", "vendor", "rate" and "shipping" all appear in questions that our data cannot answer.
- `both`: the user is deliberately relating an attached file to the portal's data — comparing an attached quotation against bids on file, checking a document against a request's requirements.

Judge by what the user asked for, not by what the file happens to contain. "Summarise this" about an attached document is `document`, not `both`, even if the document mentions logistics. Default to `document` when a file is attached and the question does not clearly point elsewhere.

With nothing attached, ask yourself whether the question can only be answered by reading our records. If yes, `portal`. If a knowledgeable colleague could answer it without opening the system, `general` — that is true even when the topic is warehousing, freight or pricing, which is most of what this platform is about.
"""


def _attachment_digest(attachments, per_file=320):
    """Filenames plus a glimpse of each, so the router can see what a file is.

    A glimpse, not the document: the router only has to tell a rate card from a
    training manual, and sending whole documents twice would double the cost of
    every turn to answer a question the first 300 characters already answer.
    """
    lines = []
    for attachment in attachments or []:
        text = (getattr(attachment, "text", "") or "").strip()
        excerpt = " ".join(text[:per_file].split())
        lines.append(f"- {attachment.name}: {excerpt or '(no extractable text)'}")
    return "\n".join(lines)


#: Currency markers, and the per-unit phrasings a rate card is written in.
#: Deliberately literal: this decides whether to *ask* for a table, and a false
#: positive costs a table nobody needed while a false negative costs a priced
#: line nobody saw.
_MONEY_RE = re.compile(
    r"(?:\b(?:KRW|USD|EUR|GBP|INR|AED|JPY|CNY|SGD|AUD|CAD|CHF|THB|MYR|IDR|VND|PLN|MXN|BRL|ZAR)\b"
    r"|[₩$€£¥₹])\s*[\d,]|\b[\d,]{2,}\s*(?:KRW|USD|EUR|GBP|INR|AED|JPY|CNY|SGD|AUD)\b",
    re.IGNORECASE,
)
#: "per pallet" and "/ pallet" are the same rate written two ways, and a
#: quotation exported from a spreadsheet almost always uses the slash. The
#: first version of this only understood "per", and missed a real rate card.
_UNITS = (r"pallet|box|carton|kg|cbm|sqm|sq\.?\s?m|m2|py|day|month|year|unit|"
          r"shipment|labou?r|hour|hr|trip|container|case|pack")
_RATE_RE = re.compile(
    r"\bper\s+(?:" + _UNITS + r")\b"
    r"|/\s*(?:" + _UNITS + r")\b"
    r"|\brate\s*card\b|\bquotation\b|\bprice\s*list\b|\btariff\b|\bcost\s*estimate\b"
    r"|\bestimation\b|\bunit\s*price\b|\bper[- ]unit\b",
    re.IGNORECASE,
)


def looks_priced(attachments) -> bool:
    """Is this attachment a rate card, quotation, tariff or cost estimate?

    Decided here rather than left to the model, because the model is exactly
    what got this wrong: told in the system prompt to always report on a priced
    document, it still answered a six-line 3PL estimate in prose and returned
    ``report: null``. An instruction in the *user* turn, stated about the file
    actually in front of it, is followed; one buried in a long system prompt
    competes with everything else in there.

    The test is deliberately crude — two or more money amounts, or a per-unit
    rate phrasing in either spelling — because the cost of the two mistakes is not symmetric. A false
    positive is a table nobody asked for. A false negative is the reported bug:
    a priced line silently missing from a costing decision.
    """
    for attachment in attachments or []:
        text = getattr(attachment, "text", "") or ""
        if not text:
            continue
        if len(_MONEY_RE.findall(text)) >= 2 or _RATE_RE.search(text):
            return True
    return False


def resolve_answer_source(question, attachments=None, history=None, client=None,
                          thread_documents=False, previous_source=""):
    """Decide which source answers this turn: portal / document / general / both.

    Returns ``(source, reason)``. Never raises: if the router is unavailable or
    errors, it falls back to the safe reading of the situation rather than
    taking the whole chat down with it.

    ``thread_documents`` says whether files were attached *earlier in this
    thread*, which is different from a file on this turn and matters as much.
    See the fast-path comment below for what happens when it is ignored.
    """
    question = (question or "").strip()
    attachments = list(attachments or [])

    # Fast path: no file anywhere in the thread, and the question uses words
    # that only mean the portal's own data. The overwhelmingly common case,
    # with nothing to disambiguate, so it costs no second API call.
    #
    # `thread_documents` is in this test because leaving it out produced a
    # clean failure: with a Korean 3PL quotation uploaded earlier in the
    # thread, "what's the cheapest way to get pharma cold-chain from Frankfurt
    # to Jeju?" hit the word "cheapest", took this path to `portal` without
    # ever consulting the router, and came back as a costing report built from
    # that quotation's figures. A general question is not a portal question
    # because it happens to contain one procurement word.
    if (not attachments and not thread_documents and not previous_source
            and PORTAL_VOCABULARY.search(question)):
        return "portal", "portal vocabulary, fresh thread"

    if attachments:
        fallback = ("document", "a file is attached")
    elif thread_documents:
        fallback = ("document", "documents earlier in this thread")
    else:
        fallback = ("general", "nothing attached")

    client = client or _get_client()
    if client is None:
        return fallback

    parts = [f"Question: {question or '(none given)'}"]
    if attachments:
        parts.append("Attached file(s):\n" + _attachment_digest(attachments))
    elif thread_documents:
        # The distinction the router has to draw here is the one that failed:
        # a question *about* those files is `document`; a question that merely
        # shares vocabulary with them is `general` or `portal`.
        parts.append(
            "No file is attached to this turn, but the user attached one or "
            "more documents earlier in this conversation. A question about "
            "those documents is `document`; a question that only happens to "
            "share their subject matter is `general` or `portal`."
        )
    else:
        parts.append("No files are attached, and none earlier in this conversation.")
    if previous_source:
        # A follow-up that names no subject continues the last one. Without
        # this, "create a report with graphs included" read as a fresh
        # question about nothing and went to the portal, mid-thread, while the
        # subject on screen was an attached quotation.
        parts.append(
            f"The previous turn in this conversation was answered from: {previous_source}. "
            "Use that only to resolve what this question leaves unsaid. "
            "It CONTINUES the previous source when it names no subject of its "
            "own: a pronoun with no antecedent ('summarise this', 'now as a "
            "table', 'add a chart'), a bare instruction ('retry', 'again', "
            "'make it shorter'), or a request to reformat what was just given. "
            "It MOVES when it names a subject of its own, even mid-thread: "
            "'across every open request, suggest the best vendor' is `portal` "
            "however the thread began; 'how does that compare with what we "
            "already have' is `both`, because it asks for the previous subject "
            "AND our records; a question about a term or a method is `general`. "
            "Ask which of the two this is before answering. A thread does not "
            "own the questions asked inside it."
        )
    if history:
        recent = [
            f"{turn.get('role')}: {(turn.get('content') or '')[:200]}"
            for turn in list(history)[-2:]
            if turn.get("content")
        ]
        if recent:
            # "and now compare it to our bids" only means anything next to the
            # turn before it.
            parts.append("The two turns before this one:\n" + "\n".join(recent))

    try:
        response = client.chat.completions.create(
            model=DEFAULT_MODEL,
            temperature=0,
            messages=[
                {"role": "system", "content": INTENT_SYSTEM_PROMPT},
                {"role": "user", "content": "\n\n".join(parts)},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "answer_source", "strict": True, "schema": INTENT_SCHEMA},
            },
        )
        parsed = json.loads(response.choices[0].message.content or "{}")
        source = parsed.get("source")
        if source in ANSWER_SOURCES:
            return source, (parsed.get("reason") or "").strip()
    except Exception:
        logger.exception("MerilGPT: answer-source routing failed; falling back")

    return fallback


def ask_meril_gpt(question, attachments=None, retrieved=None, history=None,
                  previous_source="", portal_payload=None):
    """Answer a free-text question about bids/vendors, grounded in live data.

    ``attachments`` is a list of :class:`vendorlink.agents.shared.gptfiles.Attachment` — the
    caller has already validated and text-extracted them. Images ride along as
    ``image_url`` content parts for the vision model; documents are inlined as
    text, because Chat Completions does not parse a PDF or a spreadsheet on its
    own.

    With attachments present the request payload becomes *context* rather than
    the subject: someone who attaches a vendor's own quotation PDF is usually
    asking how it compares to what is already on file, so the prompt says which
    is which instead of running them together.

    ``retrieved`` is the passages :mod:`vendorlink.agents.meril_gpt.gptrag` selected from
    documents attached earlier in the same thread. Without it a follow-up
    question -- usually the real question -- reached the model with no document
    at all, because only the filename was ever persisted; the model then
    answered from the request payload and sounded certain about it.

    ``history`` is the thread's previous turns. Every question used to be sent
    standalone, so "now show that as a table" had no referent for "that" and
    the model answered something adjacent instead of the thing just discussed.
    """
    client = _get_client()
    if client is None:
        raise RuntimeError("AI client is not configured — set TEST_OPENAI_API_KEY and install the openai package.")

    question = (question or "").strip()
    attachments = list(attachments or [])
    if not question and not attachments:
        raise ValueError("Ask a question first.")
    if not question:
        # An attachment with no question is a reasonable thing to do — give the
        # model a default task rather than refusing the upload.
        #
        # Neutral on purpose. This used to read "summarise what they mean for
        # our vendor selection", which is how a PDF about anything else came
        # back as a procurement analysis: the complaint was written into the
        # default task.
        question = "Summarise the attached file(s) and say what they are about."

    # `retrieved` is non-empty exactly when this thread has documents indexed,
    # which is the signal the router needs and cannot get from `attachments`
    # (those are only this turn's uploads).
    source, source_reason = resolve_answer_source(
        question, attachments=attachments, history=history, client=client,
        thread_documents=bool(retrieved), previous_source=previous_source,
    )
    logger.info("MerilGPT source=%s (%s)", source, source_reason)

    # The payload is fetched only when the answer is going to use it. It is
    # every request and every bid in the system — on a busy instance, tens of
    # thousands of tokens — and sending it next to a three-page PDF is how an
    # answer about the PDF ends up being about vendor selection.
    wants_portal = source in ("portal", "both")
    payload = []
    if wants_portal:
        payload = portal_payload() if callable(portal_payload) else (
            portal_payload if portal_payload is not None else build_all_requests_payload()
        )
    if wants_portal and not payload and not attachments:
        raise RuntimeError("No vendor requests exist yet — raise one first.")

    from ..shared.gptfiles import as_prompt_parts

    text_block, image_parts = as_prompt_parts(attachments)

    # The source is the first thing the model reads, because every rule in the
    # system prompt is conditioned on it.
    sections = [f"Answer source: {source}"]
    if source == "document":
        sections.append(
            "The VendorLink request and bid payload has deliberately been left "
            "out of this turn: the question is about the attached file, not "
            "about the portal's data. Answer the file on its own terms. If the "
            "user later asks how it relates to our vendors or bids, that data "
            "will be supplied then."
        )
    elif source == "general":
        sections.append(
            "This question is about neither the portal's data nor any attached "
            "document. Answer it from your own knowledge and say so. Both the "
            "VendorLink payload and any document from earlier in this thread "
            "have deliberately been withheld: do not quote figures from them, "
            "and do not build a report out of them. A rate from a quotation "
            "someone uploaded earlier is not the answer to a general question, "
            "even when the subject matches. If a document in this thread would "
            "genuinely help, offer that in one closing line and let the user "
            "ask."
        )

    if payload:
        label = (
            "For reference, here is every current procurement request and its vendor bids"
            if attachments else
            "Here is every current procurement request and its vendor bids"
        )
        sections.append(f"{label}:\n\n{json.dumps(payload, indent=2, default=str)}")
    if attachments and looks_priced(attachments):
        # Stated here, not only in the system prompt: the system-prompt version
        # of this rule was present and ignored on the 3PL estimate that started
        # this — the model answered in prose and returned report: null.
        sections.append(
            "At least one attachment is a priced document — a quotation, rate "
            "card, price list, tariff or cost estimate. For this turn `report` "
            "MUST be a full object, and `report.table` MUST contain one row for "
            "EVERY priced line item in it, with its rate, its unit and its "
            "basis exactly as the document states them. Do not summarise the "
            "pricing into a few headline figures: a reader adding up a subset "
            "gets a total the document does not support, and nothing on screen "
            "tells them a line is missing. Put the document's own remarks — VAT "
            "treatment, validity period, escalation, payment terms, surcharges, "
            "anything billed separately — into `report.highlights`."
        )

    if text_block:
        sections.append(
            "The user attached the following file(s). They are the subject of "
            "the question unless the source above says otherwise — answer them "
            "in their own terms, whatever they are about, and say so if an "
            "attachment is an excerpt rather than a whole document:\n\n" + text_block
        )
    if image_parts:
        sections.append(
            f"The user also attached {len(image_parts)} image(s), supplied below. "
            "Read them directly."
        )
    # Passages from documents attached earlier in this thread — included only
    # where they belong.
    #
    # This used to be unconditional, which is how a general question about
    # cold-chain shipping came back as a costing report built from a Korean
    # quotation uploaded three turns earlier: the passages were appended to
    # every prompt and labelled "the authoritative source". Withholding the
    # vendor payload from a non-portal turn was only half the job; a document
    # the user is not asking about is no different from a payload they are not
    # asking about.
    if retrieved and source in ("document", "both"):
        sections.append(
            "The following passages come from documents the user attached to "
            "this conversation. They are the authoritative source for anything "
            "the documents cover: quote figures, rates and terms from them in "
            "preference to the request payload above, and name the file a "
            "figure came from. Where a label says the passage is an excerpt, "
            "say so rather than implying you saw the whole document. If the "
            "passages do not answer the question, say that plainly instead of "
            "filling the gap from anywhere else:\n\n" + retrieved
        )

    sections.append(f"Question: {question}")
    prompt = "\n\n".join(sections)

    # A plain string when there is nothing but text, the multipart list only
    # when an image is present — the string form is what every existing caller
    # already produced, and keeping it avoids changing behaviour for them.
    content = [{"type": "text", "text": prompt}] + image_parts if image_parts else prompt

    # Prior turns sit between the system prompt and this question, so a
    # follow-up such as "now show that as a table" resolves against what was
    # actually said. Only the text is replayed -- re-sending earlier images
    # would multiply the cost of every turn for no gain, and the documents
    # come back through `retrieved` instead.
    messages = [{"role": "system", "content": MERIL_GPT_SYSTEM_PROMPT}]
    for turn in history or []:
        role = turn.get("role")
        body = (turn.get("content") or "").strip()
        if role in ("user", "assistant") and body:
            messages.append({"role": role, "content": body})
    messages.append({"role": "user", "content": content})

    response = client.chat.completions.create(
        model=DEFAULT_MODEL,
        temperature=0.2,
        messages=messages,
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "meril_gpt_answer", "strict": True, "schema": GPT_ANSWER_SCHEMA},
        },
    )

    raw = response.choices[0].message.content or ""
    try:
        parsed = json.loads(raw)
    except ValueError:
        # Strict structured outputs should make this unreachable, but a model
        # swap or an API-side change would otherwise turn the whole panel into
        # an error. Falling back to the raw text keeps the answer readable and
        # only loses the visuals.
        logger.warning("Meril GPT returned non-JSON; falling back to raw text")
        return {"answer": raw.strip(), "report": None, "source": source}

    # `source` travels back so the chat can show which way the question was
    # routed. A reader who can see "answered from: attached document" can tell
    # a wrong answer from a wrongly-routed one, which is the difference between
    # a bug report we can act on and "the AI is broken".
    return {
        "answer": (parsed.get("answer") or "").strip(),
        "report": _clean_report(parsed.get("report")),
        "source": source,
    }


def _clean_report(report):
    """Drop a report that carries nothing worth drawing.

    The model is told to return null when a report is not warranted, but it can
    still hand back an object whose every section is empty. Rendering that
    produces a titled panel with nothing in it, which reads as a bug — so a
    report has to have at least one section with content to survive.
    """
    if not isinstance(report, dict):
        return None

    chart = report.get("chart")
    if isinstance(chart, dict):
        has_points = any(
            (s or {}).get("data") for s in (chart.get("series") or []) if isinstance(s, dict)
        )
        if not (chart.get("labels") and has_points):
            report["chart"] = None

    table = report.get("table")
    if isinstance(table, dict) and not (table.get("columns") and table.get("rows")):
        report["table"] = None

    has_content = any([
        (report.get("summary") or "").strip(),
        report.get("kpis"),
        report.get("chart"),
        report.get("table"),
        report.get("highlights"),
    ])
    return report if has_content else None
