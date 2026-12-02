"""VendorLink's AI agents — everything that calls OpenAI lives here.

One folder per agent:

==================  ======================================================
``vendor_scraper``  Finds new vendors on the web for a request
``report_writer``   Writes the Key Points narrative on reports
``ai_evaluator``    Recommends a vendor from a request's bids
``meril_gpt``       The Meril GPT chat assistant
``shared``          The OpenAI client, model setting and file reading
==================  ======================================================

All of them use the same key, ``TEST_OPENAI_API_KEY``, and the same model
setting, ``OPENAI_VENDORLINK_MODEL`` — both read in
:mod:`vendorlink.agents.shared.openai_client`. Nothing is imported here, so
importing the package costs nothing.
"""
