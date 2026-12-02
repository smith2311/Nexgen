"""3PL consignment — email reminders of the documents still to upload.

Reads the status board (threepl_tracker) for the latest data and writes one
email per person:

  * a salesperson — the pending documents of the delivery notes and days of
    use they answer for, in every country;
  * a country head — everything pending in their country, salesperson by
    salesperson, accounts nobody answers for included (a head who is also a
    salesperson there gets one email, not two);
  * the 3PL managers — whatever has neither a salesperson nor a country head.

Sent from the Tracker tab (Email reminders) or by the threepl_send_reminders
management command, e.g. daily from a scheduler.
"""

import logging
from datetime import date

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from main.notifications import notify_email

from . import masters
from . import service as svc
from .access import recipients as manager_recipients

logger = logging.getLogger(__name__)

# Testing: every reminder goes to this one inbox instead of the salespeople,
# country heads and managers it is meant for — each mail says who that was.
# Set to "" to send to the real addresses.
TEST_RECIPIENT = "manas.jain@merillife.com"

KINDS = ("dn", "pod", "usage", "invoice")
LABELS = {"dn": "Delivery note (3PL)", "pod": "Proof of delivery", "usage": "Usage form / PO", "invoice": "Sales invoice"}
PLURALS = {"dn": "delivery notes (3PL)", "pod": "proofs of delivery", "usage": "usage forms / POs", "invoice": "sales invoices"}
COLOURS = {"dn": "#0369a1", "pod": "#7c3aed", "usage": "#b45309", "invoice": "#047857"}
ROLE_LABELS = {"head": "Country head", "rep": "Salesperson", "managers": "3PL managers"}
MANAGERS = "managers"
MAX_ROWS = 150  # per email; the rest are on the tracker
TRACKER_PATH = "/3pl-consignment/#tracker"


def absolute_url(path):
    """Absolute URL into NexGen for use in mail. `path` is root-relative."""
    return f"{settings.SITE_URL.rstrip('/')}{path}"


def _cta(url, label, color="#0056b3"):
    """A call-to-action button for the reminder mail.

    Built as a bgcolor'd table rather than a styled <a>: Outlook renders mail
    through Word, which drops padding and background on inline elements, so a
    plain anchor arrives as bare blue text. The literal URL is printed beneath
    it for clients that strip the markup entirely.
    """
    return f"""
    <table role="presentation" cellspacing="0" cellpadding="0" border="0" align="center" style="margin:22px auto 4px;">
      <tr><td align="center" bgcolor="{color}" style="border-radius:6px;">
        <a href="{url}" style="display:inline-block;padding:12px 30px;font-family:'Segoe UI',Arial,sans-serif;font-size:15px;font-weight:600;color:#ffffff;text-decoration:none;border-radius:6px;">{label}</a>
      </td></tr>
    </table>
    <p style="text-align:center;margin:0 0 4px;font-size:11px;color:#98a2b3;word-break:break-all;">{url}</p>"""


def _key(name):
    return "p:" + name.casefold()


def digests(board=None):
    """One reminder per person with anything pending — country heads, salespeople, then the managers."""
    board = board or svc.tracker_board()
    people = masters.directory()
    found = {}

    def digest(key, name, email, role):
        return found.setdefault(key, {"key": key, "name": name, "email": email, "role": role, "heads": [], "groups": {}})

    for country in board["countries"]:
        heads = [people[n.casefold()] for n in country["heads"] if n.casefold() in people]
        for sp in country["salespeople"]:
            accounts = [a for a in sp["accounts"] if a["pending"]]
            if not accounts:
                continue
            group = {"country": country["country"], "salesperson": sp["name"], "accounts": accounts}
            at = (country["country"], sp["name"].casefold())
            if sp["name"]:
                digest(_key(sp["name"]), sp["name"], sp["email"], "rep")["groups"][at] = group
            for head in heads:
                d = digest(_key(head["name"]), head["name"], head["email"], "head")
                d["role"] = "head"
                d["email"] = d["email"] or head["email"]
                if country["country"] not in d["heads"]:
                    d["heads"].append(country["country"])
                d["groups"][at] = group
            if not sp["name"] and not heads:
                digest(MANAGERS, ROLE_LABELS["managers"], "", "managers")["groups"][at] = group

    out = []
    for d in found.values():
        groups = sorted(d["groups"].values(),
                        key=lambda g: (not g["country"], g["country"], not g["salesperson"], g["salesperson"].casefold()))
        counts = {k: sum(a[k] for g in groups for a in g["accounts"]) for k in KINDS}
        out.append({**d, "groups": groups, "counts": counts, "pending": sum(counts.values()),
                    "accounts": sum(len(g["accounts"]) for g in groups)})
    order = {"head": 0, "rep": 1, "managers": 2}
    out.sort(key=lambda d: (order[d["role"]], d["name"].casefold()))
    return out


def find(key):
    return next((d for d in digests() if d["key"] == key), None)


def real_addresses(d):
    """Who the reminder is meant for."""
    if d["role"] == "managers":
        return sorted({u.email for u in manager_recipients() if u.email})
    return [d["email"]] if d["email"] else []


def addresses(d):
    """Where it actually goes — the test inbox while testing."""
    return [TEST_RECIPIENT] if TEST_RECIPIENT else real_addresses(d)


def _summary(d):
    countries = d["heads"] or sorted({g["country"] for g in d["groups"]}, key=lambda c: (not c, c))
    return {
        "key": d["key"], "name": d["name"], "role": d["role"], "role_label": ROLE_LABELS[d["role"]],
        "countries": countries, "email": ", ".join(real_addresses(d)), "counts": d["counts"],
        "pending": d["pending"], "accounts": d["accounts"],
    }


def preview():
    """The Email reminders dialog: who would get a reminder and how much is in it."""
    return {"test_recipient": TEST_RECIPIENT, "recipients": [_summary(d) for d in digests()]}


# ── The email ────────────────────────────────────────────────────────────────
def _items(account):
    """(missing kinds, what, detail, label, date) of each pending note and day of use, oldest first."""
    rows = []
    for n in account["note_rows"]:
        if n["pending"]:
            units = f"{n['units']} unit{'s' if n['units'] != 1 else ''}"
            rows.append((n["pending"], f"Delivery note {n['delivery_note']}", f"{units} · {n['shipment_id']}",
                         "Shipped", date.fromisoformat(n["ship_date"])))
    for day in account["day_rows"]:
        if day["pending"]:
            units = f"{day['units']} unit{'s' if day['units'] != 1 else ''}"
            rows.append((day["pending"], "Surgery use", f"{units} · {', '.join(day['products'][:3])}",
                         "Used", date.fromisoformat(day["date"])))
    rows.sort(key=lambda r: r[4])
    return rows


def _fmt_date(day):
    return day.strftime("%d.%m.%Y")


def _waiting(days):
    colour = "#b91c1c" if days > 30 else "#b45309" if days > 14 else "#475467"
    return f'<span style="color:{colour};font-weight:600;">{days} day{"s" if days != 1 else ""}</span>'


def _badge(kind):
    return (f'<span style="display:inline-block;margin:1px 4px 1px 0;padding:2px 8px;border-radius:10px;'
            f'background:{COLOURS[kind]};color:#ffffff;font-size:11px;font-weight:600;white-space:nowrap;">'
            f'{LABELS[kind]}</span>')


def _group_title(d, g):
    country = g["country"] or "No country yet"
    if d["role"] == "rep":
        return country
    return f"{country} · {g['salesperson'] or 'No salesperson'}"


def _intro(d):
    if d["role"] == "head":
        return (f"These documents are still to be uploaded in {', '.join(d['heads'])}, where you are country head"
                + (", and for the accounts you look after elsewhere." if any(g["country"] not in d["heads"] for g in d["groups"]) else "."))
    if d["role"] == "managers":
        return "These documents are still to be uploaded for accounts with no salesperson and no country head."
    return "These documents are still to be uploaded for the 3PL consignment you look after."


def render(d, today=None):
    """(subject, text, html) of one person's reminder."""
    today = today or timezone.localdate()
    total = d["pending"]
    subject = f"3PL Consignment — {total} document{'s' if total != 1 else ''} to upload"
    if d["role"] == "head":
        subject += f" · {', '.join(d['heads'])}"
    meant_for = ", ".join(real_addresses(d)) or "no address on file"
    if TEST_RECIPIENT:
        subject = f"[TEST → {d['name']}] {subject}"
    greeting = "Hello," if d["role"] == "managers" else f"Hello {d['name'].split()[0]},"
    summary = [f"{d['counts'][k]} {PLURALS[k]}" for k in KINDS if d["counts"][k]]
    url = absolute_url(TRACKER_PATH)

    text = [greeting, "", _intro(d), "  " + " · ".join(summary), ""]
    html_groups, rows_left, hidden = [], MAX_ROWS, 0
    for g in d["groups"]:
        text.append(_group_title(d, g))
        html_accounts = []
        for account in g["accounts"]:
            items = _items(account)
            text.append(f"  {account['hospital']}")
            html_rows = []
            for kinds, what, detail, label, when in items:
                waited = (today - when).days
                text.append(f"    - {', '.join(LABELS[k] for k in kinds)} · {what} · {label.lower()} {_fmt_date(when)} ({waited} days)")
                if rows_left <= 0:
                    hidden += 1
                    continue
                rows_left -= 1
                html_rows.append(f"""
            <tr>
              <td style="padding:8px 10px;border-bottom:1px solid #eef1f5;vertical-align:top;">{''.join(_badge(k) for k in kinds)}</td>
              <td style="padding:8px 10px;border-bottom:1px solid #eef1f5;vertical-align:top;"><strong>{escape(what)}</strong><br><span style="color:#667085;font-size:12px;">{escape(detail)}</span></td>
              <td style="padding:8px 10px;border-bottom:1px solid #eef1f5;vertical-align:top;white-space:nowrap;color:#475467;">{label} {_fmt_date(when)}</td>
              <td style="padding:8px 10px;border-bottom:1px solid #eef1f5;vertical-align:top;white-space:nowrap;text-align:right;">{_waiting(waited)}</td>
            </tr>""")
            if html_rows:
                html_accounts.append(f"""
          <p style="margin:14px 0 4px;font-size:14px;font-weight:700;color:#101828;">{escape(account['hospital'])}</p>
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;font-size:13px;">{''.join(html_rows)}
          </table>""")
        text.append("")
        if html_accounts:
            html_groups.append(f"""
        <tr><td style="padding:18px 28px 0;">
          <div style="background:#eef4fb;border-left:4px solid #0b4f8a;padding:8px 12px;font-size:13px;font-weight:700;color:#0b4f8a;text-transform:uppercase;letter-spacing:.4px;">{escape(_group_title(d, g))}</div>
          {''.join(html_accounts)}
        </td></tr>""")
    if hidden:
        text.append(f"…and {hidden} more on the tracker.")
        html_groups.append(f"""
        <tr><td style="padding:12px 28px 0;color:#667085;font-size:13px;">…and {hidden} more on the tracker.</td></tr>""")
    text += [f"Upload them on the 3PL tracker: {url}", "", "— NexGen · 3PL Consignment"]

    test_banner = ""
    if TEST_RECIPIENT:
        test_banner = f"""
        <tr><td style="padding:14px 28px 0;">
          <div style="background:#fef3c7;border:1px solid #fcd34d;border-radius:6px;padding:10px 14px;font-size:13px;color:#78350f;">
            <strong>Test mode</strong> — meant for <strong>{escape(d['name'])}</strong> ({ROLE_LABELS[d['role']]}, {escape(meant_for)}).
            Every 3PL reminder goes to {escape(TEST_RECIPIENT)} while testing.
          </div>
        </td></tr>"""
        text[:0] = [f"[Test mode — meant for {d['name']} ({ROLE_LABELS[d['role']]}, {meant_for})]", ""]
    chips = "".join(f"""
              <td align="center" style="padding:10px 6px;border:1px solid #e4e7ec;border-radius:8px;background:{'#ffffff' if d['counts'][k] else '#f9fafb'};">
                <div style="font-size:22px;font-weight:800;color:{COLOURS[k] if d['counts'][k] else '#98a2b3'};">{d['counts'][k]}</div>
                <div style="font-size:11px;color:#667085;">{LABELS[k]}</div>
              </td>""" for k in KINDS)

    html = f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(subject)}</title></head>
<body style="margin:0;padding:0;background:#f2f5f9;font-family:'Segoe UI',Arial,sans-serif;color:#344054;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f2f5f9;padding:24px 0;">
    <tr><td align="center">
      <table role="presentation" width="640" cellspacing="0" cellpadding="0" style="max-width:640px;width:100%;background:#ffffff;border-radius:10px;overflow:hidden;">
        <tr><td bgcolor="#0b4f8a" style="background:#0b4f8a;padding:22px 28px;color:#ffffff;">
          <div style="font-size:20px;font-weight:700;">Documents to upload</div>
          <div style="font-size:13px;opacity:.85;margin-top:4px;">3PL Consignment · NexGen · {_fmt_date(today)}</div>
        </td></tr>{test_banner}
        <tr><td style="padding:20px 28px 0;font-size:14px;line-height:1.55;">
          <p style="margin:0 0 6px;">{escape(greeting)}</p>
          <p style="margin:0;">{escape(_intro(d))}</p>
        </td></tr>
        <tr><td style="padding:16px 22px 0;">
          <table role="presentation" width="100%" cellspacing="6" cellpadding="0"><tr>{chips}
          </tr></table>
        </td></tr>{''.join(html_groups)}
        <tr><td style="padding:10px 28px 6px;">{_cta(url, "Open the 3PL tracker", "#0b4f8a")}</td></tr>
        <tr><td style="background:#f9fafb;padding:14px 28px;text-align:center;font-size:11px;color:#98a2b3;">
          NexGen 3PL Consignment · Meril Life Sciences · Reminder of 3PL documents still to upload
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>"""
    return subject, "\n".join(text), html


# ── Sending ──────────────────────────────────────────────────────────────────
def send(keys=None, user=None):
    """Email each chosen person their reminder (keys: digest keys; None = everyone).

    Sent one by one over a single connection, so one bad address does not stop
    the rest. Returns {"sent", "failed", "skipped", "test_recipient"}.
    """
    chosen = [d for d in digests() if keys is None or d["key"] in keys]
    sent, failed, skipped = [], [], []
    today = timezone.localdate()
    who = getattr(user, "username", "") or "scheduler"
    try:
        connection = get_connection()
        connection.open()
    except Exception as exc:  # the mail server itself — nothing can go
        logger.exception("3PL reminders: could not reach the mail server")
        return {"sent": [], "failed": [{"name": d["name"], "error": str(exc)} for d in chosen], "skipped": [],
                "test_recipient": TEST_RECIPIENT}
    try:
        for d in chosen:
            to = addresses(d)
            if not to:
                skipped.append({"name": d["name"], "reason": "No email address on file."})
                continue
            subject, text, html = render(d, today)
            message = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, to, connection=connection)
            message.attach_alternative(html, "text/html")
            try:
                message.send()
            except Exception as exc:  # one bad address must not stop the rest
                logger.exception("3PL reminder for %s to %s failed", d["name"], to)
                failed.append({"name": d["name"], "error": str(exc)})
                continue
            sent.append({"name": d["name"], "to": to, "pending": d["pending"]})
            # The same inbox (TEST_RECIPIENT while testing) gets it in the NexGen
            # bell too — once a day per person, however often the button is pressed.
            notify_email(app="threepl_consignment", subject=subject, to=to,
                         url=f"{reverse('threepl:home')}#tracker",
                         dedupe_key=f"reminder:{d['key']}:{today.isoformat()}")
            logger.info("3PL reminder for %s (%d pending) sent to %s by %s", d["name"], d["pending"], ", ".join(to), who)
    finally:
        connection.close()
    return {"sent": sent, "failed": failed, "skipped": skipped, "test_recipient": TEST_RECIPIENT}
