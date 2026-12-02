"""Who cannot see their own work, and which scope rule is hiding it.

Reports, Delivery History and Summary Analytics all narrow their querysets
through ``merilv.rbac`` before rendering. Three independent bounds are applied,
and any one of them resolving to "nothing" empties a user's screen while
everybody else's renders normally:

* **entity** — ``scope_entities_if_present``, applied first and unconditionally.
  Entity mapping is opt-in, so the *only* user who has one is the only user it
  can filter. A user mapped to an entity that their rows do not carry sees
  nothing at all.
* **plant** — ``plant_scope``. A picker with no mapping of their own inherits
  their manager's; if that manager has no plant mapping either, the picker
  inherits an empty set.
* **team** — ``work_scope``, whose rows are the people whose work is visible.

This command reproduces, per user, exactly what the report views do, and prints
the users whose own rows their own reports would drop. Read-only: it opens no
transaction and writes nothing.

    python manage.py diagnose_scope_gaps
    python manage.py diagnose_scope_gaps --user someone@merillife.com
    python manage.py diagnose_scope_gaps --all        # include users with no data

Read the OWN/SEES columns together: OWN is how many rows name this user, SEES
is how many of those survive their own scope. Any row where SEES is lower than
OWN is a user losing their own history, and VERDICT names the bound to fix.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from ... import rbac
from ...models import (
    FinishedDelivery,
    OutboundSession,
    PickerManager,
    UserPlantMapping,
)


class Command(BaseCommand):
    help = "Show which users' own records are hidden from them by the scope rules."

    def add_arguments(self, parser):
        parser.add_argument("--user", help="Limit to one username or email.")
        parser.add_argument(
            "--all", action="store_true",
            help="Include users who own no records (normally skipped as uninteresting).",
        )

    def handle(self, *args, **options):
        users = get_user_model().objects.filter(is_active=True)
        if options.get("user"):
            needle = options["user"]
            users = users.filter(username__iexact=needle) | users.filter(email__iexact=needle)
            if not users.exists():
                self.stderr.write(self.style.ERROR(f"No active user matches {needle!r}."))
                return

        self.stdout.write(self.style.MIGRATE_HEADING("Mapping coverage"))
        self.stdout.write(
            f"  UserPlantMapping rows : {UserPlantMapping.objects.count()}\n"
            f"  PickerManager rows    : {PickerManager.objects.count()}\n"
        )

        header = (
            f"{'user':34} {'plant':>7} {'entity':>7} {'team':>5} "
            f"{'ownFD':>6} {'seeFD':>6} {'ownOS':>6} {'seeOS':>6}  verdict"
        )
        self.stdout.write(self.style.MIGRATE_HEADING(header))

        problems = []
        for user in users.order_by("username"):
            verdict = self._report_user(user, include_idle=options.get("all"))
            if verdict:
                problems.append((user, verdict))

        self.stdout.write("")
        if problems:
            self.stdout.write(self.style.ERROR(f"{len(problems)} user(s) cannot see their own records:"))
            for user, verdict in problems:
                self.stdout.write(f"  {user.username} — {verdict}")
                self._explain(user)
        else:
            self.stdout.write(self.style.SUCCESS("Every user with records can see them."))

    def _report_user(self, user, include_idle):
        """Print one user's row; return their verdict ("" when they can see their own)."""
        own_fd = FinishedDelivery.objects.filter(picker=user).count()
        own_os = OutboundSession.objects.filter(operator=user).count()
        if not (own_fd or own_os) and not include_idle:
            return ""

        # Exactly what reports() and delivery_history() build.
        see_fd = rbac.scope_queryset_by_team(
            FinishedDelivery.objects.all(), user, field="picker", plant_path="plant",
        ).filter(picker=user).count()
        see_os = rbac.scope_queryset_by_team(
            OutboundSession.objects.all(), user, field="operator",
        ).filter(operator=user).count()

        plants = rbac.plant_scope(user)
        entities = rbac.entity_scope(user)
        team = rbac.team_scope(user)
        verdict = self._verdict(user, plants, entities, own_fd, see_fd, own_os, see_os)

        line = (
            f"{user.username[:33]:34} {self._show(plants):>7} {self._show(entities):>7} "
            f"{self._show(team):>5} {own_fd:>6} {see_fd:>6} {own_os:>6} {see_os:>6}  {verdict or 'ok'}"
        )
        self.stdout.write(self.style.ERROR(line) if verdict else line)
        return verdict

    @staticmethod
    def _show(scope):
        """`None` is unrestricted; an empty set is restricted-to-nothing."""
        if scope is None:
            return "ALL"
        return str(len(scope)) if scope else "NONE"

    @staticmethod
    def _verdict(user, plants, entities, own_fd, see_fd, own_os, see_os):
        """Name the bound that is hiding this user's rows, if any."""
        if not ((own_fd and not see_fd) or (own_os and not see_os)):
            return ""
        if entities is not None and not entities:
            return "entity scope resolves to nothing"
        if entities:
            return f"entity scope limits to {sorted(entities)} — check the rows' entity"
        if plants is not None and not plants:
            link = getattr(user, "merilv_manager_link", None)
            if link is not None:
                return f"inherits plants from manager {link.manager} who has none mapped"
            return "no plant mapping, and none inherited"
        return "team scope excludes the row owner"

    def _explain(self, user):
        link = getattr(user, "merilv_manager_link", None)
        own = list(user.merilv_plants.values_list("plant_id", flat=True))
        pairs = list(user.merilv_scopes.values_list("plant_id", flat=True))
        self.stdout.write(
            f"      own plants={own or '—'}  pair scopes={pairs or '—'}  "
            f"manager={link.manager if link else '—'}  "
            f"groups={list(user.groups.values_list('name', flat=True)) or '—'}"
        )
