"""Pieces every VendorLink agent shares.

* :mod:`.openai_client` — the one OpenAI client (key ``TEST_OPENAI_API_KEY``),
  the one model setting (``OPENAI_VENDORLINK_MODEL``) and the plain-English
  style rule appended to every prompt.
* :mod:`.gptfiles` — turns an uploaded file (PDF, Office, CSV, image) into
  something the model can read. Used by Meril GPT and by the vendor scraper.
"""
