"""The three-way comparison: Sales Register vs General Ledger vs Trial Balance.

Pure functions over the rows :mod:`parsing` produces - no database, no files -
so the arithmetic can be tested on its own.

Two comparisons are made, and the totals of all three sources are shown beside them:

* **Documents, Register vs GL.** Each invoice or credit note is totalled in the
  Register (net sales, credit notes negative) and in the ledger (credits minus
  debits on the revenue accounts) and compared by document number.
* **Accounts, GL vs Trial Balance.** Each revenue account's net movement in the
  ledger (credits minus debits) is compared with the Trial Balance's.

Which accounts count as revenue: every account that appears in the General
Ledger file (it is exported for the revenue accounts), or - when an account
prefix is given - every account starting with it, in the ledger and the Trial
Balance alike. The Trial Balance is cut down the same way, so its balance-sheet
accounts never show up as differences.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
NO_REFERENCE = "(no reference)"

MATCHED = "MATCHED"
DIFFERENCE = "DIFFERENCE"
ONLY_LEFT = "ONLY_LEFT"
ONLY_RIGHT = "ONLY_RIGHT"

DOCUMENT = "DOC"
ACCOUNT = "ACC"

#: Overall verdicts, shown as the banner on the results page.
RECONCILED = "RECONCILED"
TOTALS_AGREE = "TOTALS_AGREE"
DIFFERENCES = "DIFFERENCES"


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Line:
    section: str
    key: str
    name: str
    left: Decimal
    right: Decimal
    difference: Decimal
    status: str
    detail: str = ""


@dataclass
class Outcome:
    summary: dict
    lines: list = field(default_factory=list)


def _status(left, right, tolerance, has_left, has_right):
    if has_left and has_right:
        return MATCHED if abs(left - right) <= tolerance else DIFFERENCE
    return ONLY_LEFT if has_left else ONLY_RIGHT


def _in_period(day, period_from, period_to):
    """True for an undated row too: a missing date is a data gap, not a reason to drop money."""
    if day is None:
        return True
    if period_from and day < period_from:
        return False
    if period_to and day > period_to:
        return False
    return True


def reconcile(register, ledger, balances, *, tolerance=Decimal("1.00"), period_from=None,
              period_to=None, account_prefix=""):
    tolerance = Decimal(tolerance)
    prefix = (account_prefix or "").strip().upper().replace(" ", "")

    def wanted(account_key):
        return not prefix or account_key.startswith(prefix)

    # ── what is in scope ────────────────────────────────────────────────
    register_in = [r for r in register if _in_period(r.date, period_from, period_to)]
    ledger_scoped = [r for r in ledger if wanted(r.account_key)]
    ledger_in = [r for r in ledger_scoped if _in_period(r.date, period_from, period_to)]
    ledger_accounts = {r.account_key for r in ledger_scoped}
    balances_in = [b for b in balances
                   if b.account_key in ledger_accounts or (prefix and wanted(b.account_key))]

    # ── documents: Register vs GL ───────────────────────────────────────
    reg_docs = defaultdict(lambda: {"amount": ZERO, "name": "", "lines": 0, "ref": ""})
    for row in register_in:
        entry = reg_docs[row.key or NO_REFERENCE]
        entry["amount"] += row.amount
        entry["lines"] += 1
        entry["ref"] = entry["ref"] or row.reference
        entry["name"] = entry["name"] or row.customer
    gl_docs = defaultdict(lambda: {"amount": ZERO, "name": "", "lines": 0, "ref": ""})
    for row in ledger_in:
        entry = gl_docs[row.key or NO_REFERENCE]
        entry["amount"] += row.net
        entry["lines"] += 1
        entry["ref"] = entry["ref"] or row.reference
        entry["name"] = entry["name"] or row.account_name or row.text

    lines = []
    for key in set(reg_docs) | set(gl_docs):
        left, right = reg_docs.get(key), gl_docs.get(key)
        left_amount = money(left["amount"]) if left else ZERO
        right_amount = money(right["amount"]) if right else ZERO
        status = _status(left_amount, right_amount, tolerance, left is not None, right is not None)
        notes = []
        if key == NO_REFERENCE:
            notes.append("No document number on these lines")
        if left and left["lines"] > 1:
            notes.append(f"{left['lines']} Register lines")
        if right and right["lines"] > 1:
            notes.append(f"{right['lines']} GL lines")
        lines.append(Line(
            section=DOCUMENT,
            key=(left or right)["ref"] or key,
            name=(left["name"] if left and left["name"] else (right or {}).get("name", "")),
            left=left_amount, right=right_amount, difference=money(left_amount - right_amount),
            status=status, detail="; ".join(notes)))

    # ── accounts: GL vs Trial Balance ───────────────────────────────────
    gl_accounts = defaultdict(lambda: {"amount": ZERO, "name": "", "code": ""})
    for row in ledger_in:
        entry = gl_accounts[row.account_key]
        entry["amount"] += row.net
        entry["code"] = entry["code"] or row.account
        entry["name"] = entry["name"] or row.account_name
    tb_accounts = defaultdict(lambda: {"amount": ZERO, "name": "", "code": ""})
    for row in balances_in:
        entry = tb_accounts[row.account_key]
        entry["amount"] += row.net
        entry["code"] = entry["code"] or row.account
        entry["name"] = entry["name"] or row.account_name
    for key in set(gl_accounts) | set(tb_accounts):
        left, right = gl_accounts.get(key), tb_accounts.get(key)
        left_amount = money(left["amount"]) if left else ZERO
        right_amount = money(right["amount"]) if right else ZERO
        lines.append(Line(
            section=ACCOUNT,
            key=(left or right)["code"] or key,
            name=(left["name"] if left and left["name"] else (right or {}).get("name", "")),
            left=left_amount, right=right_amount, difference=money(left_amount - right_amount),
            status=_status(left_amount, right_amount, tolerance, left is not None, right is not None)))

    # Unmatched items first, biggest difference first; matched items after, by key.
    lines.sort(key=lambda line: (line.section, line.status == MATCHED, -abs(line.difference), line.key))

    # ── totals and verdict ──────────────────────────────────────────────
    register_total = money(sum((r.amount for r in register_in), ZERO))
    gl_total = money(sum((r.net for r in ledger_in), ZERO))
    tb_total = money(sum((b.net for b in balances_in), ZERO))
    differences = {
        "register_vs_gl": money(register_total - gl_total),
        "gl_vs_tb": money(gl_total - tb_total),
        "register_vs_tb": money(register_total - tb_total),
    }

    def count(section, status):
        return sum(1 for line in lines if line.section == section and line.status == status)

    documents = {name: count(DOCUMENT, status) for name, status in
                 (("matched", MATCHED), ("difference", DIFFERENCE),
                  ("only_register", ONLY_LEFT), ("only_gl", ONLY_RIGHT))}
    accounts = {name: count(ACCOUNT, status) for name, status in
                (("matched", MATCHED), ("difference", DIFFERENCE),
                 ("only_gl", ONLY_LEFT), ("only_tb", ONLY_RIGHT))}
    unmatched = (documents["difference"] + documents["only_register"] + documents["only_gl"]
                 + accounts["difference"] + accounts["only_gl"] + accounts["only_tb"])
    totals_agree = all(abs(value) <= tolerance for value in differences.values())
    verdict = (RECONCILED if totals_agree and not unmatched
               else TOTALS_AGREE if totals_agree else DIFFERENCES)

    warnings = {
        "register_out_of_period": len(register) - len(register_in),
        "gl_out_of_period": len(ledger_scoped) - len(ledger_in),
        "register_undated": sum(1 for r in register_in if r.date is None),
        "gl_undated": sum(1 for r in ledger_in if r.date is None),
        "register_no_reference": sum(1 for r in register_in if not r.key),
        "gl_no_reference": sum(1 for r in ledger_in if not r.key),
        "gl_outside_prefix": len(ledger) - len(ledger_scoped),
    }

    summary = {
        "verdict": verdict,
        "register_total": str(register_total),
        "gl_total": str(gl_total),
        "tb_total": str(tb_total),
        "differences": {name: str(value) for name, value in differences.items()},
        "documents": documents,
        "accounts": accounts,
        "unmatched": unmatched,
        "warnings": warnings,
        "register_rows": len(register_in),
        "gl_rows": len(ledger_in),
        "tb_rows": len(balances_in),
    }
    return Outcome(summary=summary, lines=lines)
