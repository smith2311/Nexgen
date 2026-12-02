"""Vendor scraper — finds new 3PL vendors on the web for a request.

Reads the request brief (and any attached documents), asks the model what is
being looked for, then runs a web search and turns the results into staged
vendor rows a buyer can review. Screens: ``vendorlink/discoveryviews.py``.
"""
