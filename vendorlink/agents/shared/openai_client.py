"""The OpenAI client, model and writing style shared by every VendorLink agent.

The key is ``TEST_OPENAI_API_KEY`` and the model ``OPENAI_VENDORLINK_MODEL``
(default gpt-4o-mini), both from the environment. :func:`_get_client` returns
None when the key or the ``openai`` package is missing, and each agent turns
that into its own "AI is unavailable" message.
"""

import logging
import os

logger = logging.getLogger(__name__)

#: One model setting across VendorLink. gpt-4o-mini supports the two things this module
#: actually needs — strict json_schema structured output for the evaluator
#: and the report narrative, and vision for image attachments in Meril GPT
#: — at a fraction of the cost per call, and these are short, well-scoped
#: extractions rather than open-ended reasoning.
DEFAULT_MODEL = os.getenv("OPENAI_VENDORLINK_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"

# ── OpenAI client ───────────────────────────────────────────────────────────


def _get_client():
    """Return an OpenAI client, or None when the key / package is unavailable."""
    key = os.getenv("TEST_OPENAI_API_KEY")
    if not key:
        return None
    try:
        from openai import OpenAI
    except ImportError:
        logger.error("openai package not installed — bid evaluation unavailable")
        return None
    return OpenAI(api_key=key)


#: One style rule for everything the model writes in prose.
#:
#: Appended to all three prompts rather than pasted into each: the bid
#: evaluator, the MerilGPT chat and the report key points are read by the
#: same people, and three separate copies of a style rule drift apart the
#: first time one is edited. Every agent imports this one.
PLAIN_ENGLISH = """WRITE IN SIMPLE, EASY ENGLISH
Everything you write is read by supply-chain, warehouse and procurement staff
across several countries, many of whom do not speak English as a first
language. Write so that any of them can read it once and understand it.

- Short sentences. One idea each. Under about 20 words.
- Everyday words. Say "cheapest" not "most cost-effective"; "cannot do" not
  "lacks the capability to"; "we should pick" not "it is recommended that";
  "missing" not "non-compliant with the requirement".
- Active voice, and name who does what. "EuroCold cannot store at 2-8 °C",
  not "temperature capability is not evidenced".
- No business filler: leverage, synergy, robust, holistic, going forward,
  in order to, as per, kindly note, it may be noted that.
- Spell out an abbreviation the first time unless it is one the reader uses
  every day (RFI, SAP, GDP are fine; EXW, DDP, 3PL-4PL are not).
- Keep the numbers exact. Simple English means simpler words, never vaguer
  facts: always give the figure and its currency ("EUR 28,500", not "around
  twenty-eight thousand").
- If something is genuinely uncertain, say so in plain words: "we do not know
  yet", not "this remains subject to confirmation".
"""
