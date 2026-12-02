"""``migrate``, preceded by ``heal_squashed_migrations`` on the default database.

The heal has to run before every migrate on a database that predates the
merilv/vendorlink squashes and renumbering, or migrate replays schema changes
the database already has and the container never boots. The compose files run
it explicitly, but a server's compose file is only synced *after* a deploy
passes its health check — so the first deploy carrying the heal would start
from the old command, plain ``migrate``, and crash before it could ever get
there. Doing the heal inside ``migrate`` makes every start command heal,
whatever compose file a server has.

The heal is idempotent and a no-op on fresh and already-healed databases.
Skipped for ``--plan``/``--check`` (they must not write) and for other
databases (the squashes live on the default one).
"""

from django.core.management import call_command
from django.core.management.commands.migrate import Command as MigrateCommand
from django.db import DEFAULT_DB_ALIAS

#: True while the heal runs: it applies and fakes individual migrations through
#: ``migrate`` itself, and those nested calls must not start a second heal.
_healing = False


class Command(MigrateCommand):
    def handle(self, *args, **options):
        global _healing
        if (
            not _healing
            and options.get("database", DEFAULT_DB_ALIAS) == DEFAULT_DB_ALIAS
            and not options.get("plan")
            and not options.get("check_unapplied")
        ):
            _healing = True
            try:
                call_command("heal_squashed_migrations", stdout=self.stdout, stderr=self.stderr)
            finally:
                _healing = False
        return super().handle(*args, **options)
