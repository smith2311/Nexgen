"""
Global Service Procurement — the Currency Master, read side
─────────────────────────────────────────────────────────────────────────────
Two questions, asked by two different uploads:

    codes()          which Codes are in the master
                     -> the Subsidiaries Purchase upload and Add/Edit card:
                        a row's Currency must be one of these
    recognised()     which Codes are real currencies at all
                     -> the Currency Master's own upload and Add form: a
                        Code nobody can fetch a rate for is refused

Codes are compared UPPERCASED and stripped everywhere, the same convention
coll_master uses for a Collective Number.
"""
import re

from ..models import GspCurrencyMaster
from . import exchange_rates

CODE_SHAPE = re.compile(r"^[A-Z]{3}$")

# ISO 4217 active codes — the fallback when the rates API's own list cannot
# be fetched, so the master can still be maintained while it is down.
ISO_4217 = frozenset("""
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB
BRL BSD BTN BWP BYN BZD CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP
DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF
IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK
LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN
NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF
SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND
TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VES VND VUV WST XAF XCD XOF XPF YER
ZAR ZMW ZWL
""".split())


def codes():
    """Every Code in the master (active rows), UPPERCASED."""
    return {exchange_rates.normalise_code(c)
            for c in GspCurrencyMaster.objects.values_list("code", flat=True)
            if c}


def options():
    """The master as dropdown options, by Code."""
    return [
        {"value": exchange_rates.normalise_code(row["code"]),
         "label": "{} — {}".format(exchange_rates.normalise_code(row["code"]),
                                   row["currency"]),
         "currency": row["currency"],
         "country": row["country"]}
        for row in GspCurrencyMaster.objects.order_by("code")
                                           .values("code", "currency", "country")
    ]


def recognised():
    """Every real currency Code: the rates API's list, else ISO 4217."""
    return exchange_rates.supported_codes() or set(ISO_4217)


def code_problem(value, known=None):
    """
    Why ``value`` cannot be a Currency Master Code, or None if it can.

    ``known`` is the recognised set, passed in by a caller checking many
    codes so the list is fetched once.
    """
    code = exchange_rates.normalise_code(value)
    if not code:
        return "Code is required."
    if not CODE_SHAPE.match(code):
        return '"{}" is not a currency code — use the three-letter ISO code, ' \
               'e.g. USD.'.format(value)
    if code not in (known if known is not None else recognised()):
        return '"{}" is not a recognised currency code.'.format(code)
    return None


def enrich_upload(parsed):
    """The Currency Master upload's ``enrich`` hook: store every Code in its
    canonical form, "usd " -> "USD", so the upsert key and the stored value
    are the same spelling the Subsidiaries register is checked against."""
    for row in parsed:
        values = row["values"]
        values["code"] = exchange_rates.normalise_code(values.get("code"))
        for field in ("country", "currency"):
            values[field] = " ".join(str(values.get(field) or "").split())
