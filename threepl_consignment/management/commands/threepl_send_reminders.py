"""
Management command: threepl_send_reminders
==========================================
Emails each salesperson and country head the 3PL documents still to upload —
delivery notes (3PL) and proofs of delivery per delivery note, usage forms /
POs and sales invoices per day of use (threepl_reminders). While
threepl_reminders.TEST_RECIPIENT is set, every mail goes there instead.

Usage:
    python manage.py threepl_send_reminders            # send everyone their reminder
    python manage.py threepl_send_reminders --dry-run  # list who would get what, send nothing

Schedule it daily, e.g. cron at 09:00:
    0 9 * * * /path/to/venv/bin/python /path/to/manage.py threepl_send_reminders
"""

from django.core.management.base import BaseCommand

from threepl_consignment import reminders


class Command(BaseCommand):
    help = "Email each 3PL salesperson and country head the documents still to upload."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="List who would get what; send nothing.")

    def handle(self, *args, dry_run=False, **options):
        people = reminders.digests()
        if reminders.TEST_RECIPIENT:
            self.stdout.write(f"Test mode: every reminder goes to {reminders.TEST_RECIPIENT}")
        if not people:
            self.stdout.write(self.style.SUCCESS("Nothing pending — no reminders to send."))
            return
        for d in people:
            counts = ", ".join(f"{d['counts'][k]} {k}" for k in reminders.KINDS if d["counts"][k])
            meant_for = ", ".join(reminders.real_addresses(d)) or "no address"
            self.stdout.write(f"  {d['name']} ({reminders.ROLE_LABELS[d['role']]}, {meant_for}): {d['pending']} pending — {counts}")
        if dry_run:
            self.stdout.write(f"Dry run: {len(people)} reminder(s) not sent.")
            return
        result = reminders.send()
        for f in result["failed"]:
            self.stderr.write(f"  Failed for {f['name']}: {f['error']}")
        for s in result["skipped"]:
            self.stdout.write(f"  Skipped {s['name']}: {s['reason']}")
        self.stdout.write(self.style.SUCCESS(
            f"{len(result['sent'])} sent, {len(result['failed'])} failed, {len(result['skipped'])} skipped."
        ))
