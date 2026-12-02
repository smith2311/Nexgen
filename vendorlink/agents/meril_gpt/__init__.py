"""Meril GPT — the chat assistant on the VendorLink screens.

* :mod:`.assistant` — answers a question from portal data, attached documents
  or general knowledge, and decides which of those should answer it.
* :mod:`.gptrag` — splits attached documents into passages, stores them with
  the conversation and finds the passages that match a question.

Reading the attachments themselves is shared with the vendor scraper, so it
lives in :mod:`vendorlink.agents.shared.gptfiles`.
"""
