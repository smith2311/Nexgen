"""Move proctorship requests on: expire offers nobody answered within a day and ask the next proctor,
and ask for the case summary and feedback of visits that are over.

    python manage.py proctorship_advance

The web server already does this every few minutes (proctorship/scheduler.py);
this is the same check, for running by hand or from cron.
"""

from django.core.management.base import BaseCommand

from proctorship import followups, offers, reminders


class Command(BaseCommand):
    help = "Expire unanswered proctorship offers and ask the next proctor; send follow-ups that are due."

    def handle(self, *args, **options):
        moved = offers.expire_due()
        asked = followups.send_due()
        reminded = reminders.send_cs_due()
        feedback = followups.send_reminders_due()
        tentative = reminders.send_tentative_due()
        checks = reminders.send_calendar_checks()
        self.stdout.write(self.style.SUCCESS(f"{moved} request(s) moved on; {asked} visit(s) followed up; "
                                             f"{reminded} requester(s) reminded to add the clinical specialist; "
                                             f"{feedback} feedback reminder(s); {tentative} still-tentative alert(s); "
                                             f"{checks} calendar check(s)."))
