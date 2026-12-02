"""
reconciliation/billing_types.py — the billing-type master.
=============================================================================
53 SAP billing-type codes, each declaring the shape a document of that type is
*supposed* to have: which of GST / E-Invoice / E-Way Bill it must carry, what
document type it must be, and the remark to file it under when it all lines up.

This is what turns the classifier from a pile of hand-written special cases
into a lookup. A row whose billing-type code is in this master is judged
against the master; a row whose code is blank or unknown falls through to the
older rule-by-rule logic in classify.py, unchanged.

The tuples below seed ``ReconBillingType`` and are only a starting point — the
Billing Type Master screen edits the table, and the classifier reads the table,
so a correction made there takes effect on the next re-run without a code
change. Generated from
``dummy_tempelate/reconciliation/Billing type_To update.xlsx``.

Two things in the master are worth knowing before reading classify.py:

* **"NA" means "not mandatory", not "must not exist."** Checked against the
  real 10,424-row export, at least eight billing types carry an NA source on
  95-100% of their rows — every ZCFU consignment challan has an E-Invoice
  despite EINV = NA. Flagging the *extra* source would have put roughly a fifth
  of a normal import into the exception queue for normal, over-compliant
  filing, so only a *missing* mandatory source counts against a row.

* **An NA source is also excluded from the amount comparison.** Branch Transfer
  Challans (ZSTI / ZSTA / ZSTR) are why: GST is deliberately Rs 0 there (not a
  taxable supply) while the E-Way Bill correctly carries the real goods value.
  Comparing whatever happens to be present flagged 711 completely normal
  branch-transfer rows in the real export.
"""
from dataclasses import dataclass

DOCUMENT_TYPE_INVOICE = "Invoice"
DOCUMENT_TYPE_CREDIT_NOTE = "Credit Note"
DOCUMENT_TYPE_DEBIT_NOTE = "Debit Note"
DOCUMENT_TYPE_CHALLAN = "Challan"
BILLING_TYPE_CREDIT_NOTE = "Credit note"
BILLING_TYPE_DEBIT_NOTE = "Debit note"

REMARK_ALL_MATCH = "All Field Ok"
REMARK_CREDIT_NOTE_MATCH = "All Field Ok-EWB-NA-CN"
REMARK_DEBIT_NOTE_MATCH = "All Field Ok-EWB-NA-DN"
REMARK_SERVICE_MATCH = "All Field Ok-EWB-NA(Services)"
REMARK_EXEMPT_MATCH = "All Field Ok - EINV_EWB-NA_Exempted"
CONDITION_INVOICE_MATCH = "It Must be Invoice & must be match all Field"
CONDITION_BILL_OF_SUPPLY = (
    'It must be Bill of Supply. If Invoice or Delivery Challan , Mark as "Wrong DocumentsType'
)
CONDITION_CHALLAN = "It must be Challan"
REMARK_BRANCH_TRANSFER_CHALLAN = "All Field Ok-EWB-LBT"
CONDITION_BRANCH_TRANSFER_CHALLAN = "It it must be Challan. EWB Not applicable if within City/Vapi"
DESCRIPTION_BRANCH_TRANSFER = "Branch Transfer (BT)"

# -- Master "Type" -> the DocumentType the export actually spells -------------
# The master speaks SAP ("Service", "Scrap Invoice", "Jobwork"); the export
# speaks GST ("Invoice", "Credit Note", "Debit Note", "Challan"). A service
# sale and a scrap sale are both invoices on the portal, and a jobwork
# despatch is a challan.
#
# "Exempt" maps to None on purpose: an exempt supply should be a Bill of
# Supply, which is not one of the four document types this export can produce,
# so every exempt-coded row is a document-type exception by construction. No
# exempt-coded row exists in either sample export to check that against yet.
EXPECTED_DOCUMENT_TYPE = {
    "Invoice": DOCUMENT_TYPE_INVOICE,
    "Service": DOCUMENT_TYPE_INVOICE,
    "Scrap Invoice": DOCUMENT_TYPE_INVOICE,
    "Credit note": DOCUMENT_TYPE_CREDIT_NOTE,
    "Debit note": DOCUMENT_TYPE_DEBIT_NOTE,
    "Challan": DOCUMENT_TYPE_CHALLAN,
    "Jobwork": DOCUMENT_TYPE_CHALLAN,
    "Exempt": None,
}


@dataclass(frozen=True)
class BillingTypeRule:
    """One row of the master, as the classifier consumes it."""

    code: str
    description: str
    doc_type: str            # the master's own vocabulary
    gst_applicable: bool
    einv_applicable: bool
    ewb_applicable: bool
    final_remark: str
    health: str              # "ok" / "warn" / "bad"
    other_conditions: str = ""
    # When set, this wording replaces the shipped "EWB not generated" remark
    # for rows of this billing type whose only gap is the e-way bill. Blank
    # means "use the shipped wording", which is what every type uses today.
    pending_remark: str = ""

    @property
    def expected_document_type(self):
        """The DocumentType the export should be showing, or None for the
        Bill-of-Supply case the export cannot represent."""
        return EXPECTED_DOCUMENT_TYPE.get(self.doc_type)

    @property
    def expected_label(self):
        """What to name in a "Wrong DocumentsType" remark."""
        return self.expected_document_type or "Bill of Supply"

    def doc_type_ok(self, document_type):
        """True when the row's DocumentType is the one this billing type
        expects. Blank counts as wrong — a document with no type at all cannot
        be reconciled against a master that names one."""
        expected = self.expected_document_type
        if expected is None:
            return False
        return (document_type or "").strip().casefold() == expected.casefold()


# -- The master, as shipped ---------------------------------------------------
# (code, description, type, GST, E-INV, EWB, final remark, health, conditions)
SEED_ROWS = (
    ("FV",    "Invoice Contract",      "Service",        True , True , False,
     REMARK_SERVICE_MATCH,
     "ok", ""),
    ("G2",    "Credit Memo",           BILLING_TYPE_CREDIT_NOTE,    True , True , False,
     REMARK_CREDIT_NOTE_MATCH,
     "ok", ""),
    ("L2",    "Debit Memo",            BILLING_TYPE_DEBIT_NOTE,     True , True , False,
     REMARK_DEBIT_NOTE_MATCH,
     "ok", ""),
    ("YDEE",  "Demo - Employee -Tax",  DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("YDEX",  "Demo -Employee Exemp",  "Exempt",         True , False, False,
     REMARK_EXEMPT_MATCH,
     "ok", CONDITION_BILL_OF_SUPPLY),
    ("YEVE",  "Sales - Taxable",       DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("YEVX",  "Sales Exempted",        "Exempt",         True , False, False,
     REMARK_EXEMPT_MATCH,
     "ok", CONDITION_BILL_OF_SUPPLY),
    ("YRER",  "Credit for Returns",    BILLING_TYPE_CREDIT_NOTE,    True , True , False,
     REMARK_CREDIT_NOTE_MATCH,
     "ok", ""),
    ("YRGE",  "FOC Grand Sche Tax",    DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("YRGX",  "FOC Grand Sch Exempt",  "Exempt",         True , False, False,
     REMARK_EXEMPT_MATCH,
     "ok", CONDITION_BILL_OF_SUPPLY),
    ("YRIE",  "Free Reag W Inst TAX",  DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("YSHE",  "FOC Samp to Cust EX",   DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("YSME",  "FOC Samp to Cust EX",   DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("YSMX",  "FOC Sample Cust Exem",  "Exempt",         True , False, False,
     REMARK_EXEMPT_MATCH,
     "ok", CONDITION_BILL_OF_SUPPLY),
    ("YSSE",  "FG Under Scheme-Exci",  DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("YSSX",  "FG Under Scheme-Exem",  "Exempt",         True , False, False,
     REMARK_EXEMPT_MATCH,
     "ok", CONDITION_BILL_OF_SUPPLY),
    ("ZBUT",  "Export Bond/LUT",       DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("ZCFU",  "Consignment Fill up",   DOCUMENT_TYPE_CHALLAN,        True , False, True ,
     "All Field Ok-EWB-Consign. Issued",
     "ok", CONDITION_CHALLAN),
    ("ZCIR",  "Consignment Returns",   BILLING_TYPE_CREDIT_NOTE,    True , True , False,
     REMARK_CREDIT_NOTE_MATCH,
     "ok", ""),
    ("ZCIS",  "Consignment Issue",     DOCUMENT_TYPE_INVOICE,        True , True , False,
     "All Field Ok-EWB-NA(Consign.)",
     "ok", ""),
    ("ZCN",   "Credit Note- Sales",    BILLING_TYPE_CREDIT_NOTE,    True , True , False,
     REMARK_CREDIT_NOTE_MATCH,
     "ok", ""),
    ("ZCPU",  "Consignment Pickup",    DOCUMENT_TYPE_CHALLAN,        True , False, True ,
     "All Field Ok-EWB-Consign. Pick-up",
     "ok", CONDITION_CHALLAN),
    ("ZCSA",  "CN-Sales(Price Diff)",  BILLING_TYPE_CREDIT_NOTE,    True , True , False,
     REMARK_CREDIT_NOTE_MATCH,
     "ok", ""),
    ("ZCSR",  "Credit Note- Service",  BILLING_TYPE_CREDIT_NOTE,    True , True , False,
     REMARK_CREDIT_NOTE_MATCH,
     "ok", ""),
    ("ZDSA",  "Debit Memo",            BILLING_TYPE_DEBIT_NOTE,     True , True , False,
     REMARK_DEBIT_NOTE_MATCH,
     "ok", ""),
    ("ZDSR",  "Debit Note- Service",   BILLING_TYPE_DEBIT_NOTE,     True , True , False,
     REMARK_DEBIT_NOTE_MATCH,
     "ok", ""),
    ("ZF2",   "Sales invoice",         DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("ZFC",   "FOC sale- DC to Emp",   DOCUMENT_TYPE_CHALLAN,        True , False, True ,
     "All Field Ok-EWB-ITC_REV",
     "ok", CONDITION_CHALLAN),
    ("ZGST",  "GST Stock Transfer",    DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("ZJBE",  "Job Work Sales-Taxab",  "Jobwork",        False, False, True ,
     "All Field Ok-EWB-Jobwork",
     "ok", CONDITION_CHALLAN),
    ("ZKB",   "Consign. Sales Fill",   DOCUMENT_TYPE_CHALLAN,        True , False, True ,
     "All Field Ok-EWB-Consign. Issued",
     "ok", CONDITION_CHALLAN),
    ("ZQCS",  "Service Sales",         "Service",        True , True , False,
     REMARK_SERVICE_MATCH,
     "ok", ""),
    ("ZREO",  "Return without Refer",  BILLING_TYPE_CREDIT_NOTE,    True , True , False,
     REMARK_CREDIT_NOTE_MATCH,
     "ok", ""),
    ("ZRER",  "Credit for Returns",    BILLING_TYPE_CREDIT_NOTE,    True , True , False,
     REMARK_CREDIT_NOTE_MATCH,
     "ok", ""),
    ("ZRGE",  "RR Grand Sch-Taxable",  DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("ZRGX",  "RR Grand Sch-Exempt",   "Exempt",         True , False, False,
     REMARK_EXEMPT_MATCH,
     "ok", CONDITION_BILL_OF_SUPPLY),
    ("ZRRE",  "Return- RC Taxable",    DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("ZRUT",  "Return W Ref-Export",   BILLING_TYPE_CREDIT_NOTE,    True , True , False,
     REMARK_CREDIT_NOTE_MATCH,
     "ok", ""),
    ("ZSAE",  "Comercial Invoice",     DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("ZSAX",  "Comercial- Exampted",   "Exempt",         True , False, False,
     REMARK_EXEMPT_MATCH,
     "ok", CONDITION_BILL_OF_SUPPLY),
    ("ZSCE",  "Scrap Sales Taxable",   "Scrap Invoice",  True , True , True ,
     "All Field Ok-EWB-NA(Scrap)",
     "ok", ""),
    ("ZSD",   "Sub.Seq_DC_Warranty",   DOCUMENT_TYPE_CHALLAN,        False, False, False,
     "All Field Ok-EWB-Warranty_service",
     "ok", CONDITION_CHALLAN),
    ("ZSER",  "Service Invoice",       "Service",        True , True , False,
     REMARK_SERVICE_MATCH,
     "ok", ""),
    ("ZSFC",  "Scheme-FOC",            DOCUMENT_TYPE_CHALLAN,        True , False, True ,
     "All Field Ok-EWB-Scheme-FOC",
     "ok", CONDITION_CHALLAN),
    ("ZSHX",  "Sort Expiry Exempted",  "Exempt",         True , False, False,
     REMARK_EXEMPT_MATCH,
     "ok", CONDITION_BILL_OF_SUPPLY),
    ("ZSMP",  "Samples Invoice",       DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("ZSP",   "SC Invoice",            "Jobwork",        False, False, True ,
     "All Field Ok-EWB-Jobwork",
     "ok", CONDITION_CHALLAN),
    ("ZSR",   "Service Sale",          "Service",        True , True , False,
     REMARK_SERVICE_MATCH,
     "ok", ""),
    ("ZSRE",  "Rate contract Taxabl",  DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("ZSTA",  DESCRIPTION_BRANCH_TRANSFER,  DOCUMENT_TYPE_CHALLAN,        False, False, True ,
     REMARK_BRANCH_TRANSFER_CHALLAN,
     "ok", CONDITION_BRANCH_TRANSFER_CHALLAN),
    ("ZSTI",  DESCRIPTION_BRANCH_TRANSFER,  DOCUMENT_TYPE_CHALLAN,        False, False, True ,
     REMARK_BRANCH_TRANSFER_CHALLAN,
     "ok", CONDITION_BRANCH_TRANSFER_CHALLAN),
    ("ZSTO",  DESCRIPTION_BRANCH_TRANSFER,  DOCUMENT_TYPE_INVOICE,        True , True , True ,
     REMARK_ALL_MATCH,
     "ok", CONDITION_INVOICE_MATCH),
    ("ZSTR",  DESCRIPTION_BRANCH_TRANSFER,  DOCUMENT_TYPE_CHALLAN,        False, False, True ,
     REMARK_BRANCH_TRANSFER_CHALLAN,
     "ok", CONDITION_BRANCH_TRANSFER_CHALLAN),
)


def seed_rules():
    """``{code: BillingTypeRule}`` straight from SEED_ROWS — used by the data
    migration that fills the table, and by tests that want the master without
    touching the database."""
    return {row[0]: BillingTypeRule(*row) for row in SEED_ROWS}
