#!/usr/bin/env python3
"""Refuse a change that removes or renames a migration production has applied.

Production's database records every migration it has run by (app, name). If a
branch deletes or renames one of those files, Django no longer knows the
database already has that schema: ``migrate`` either replays the change and
crashes ("column ... does not exist"), or refuses to start on an inconsistent
history. A fresh CI database never shows this — it has no history — which is
how the 1 Oct 2026 deploy got as far as production before failing.

``main`` is what the pipeline last promoted and deployed, so a migration file
present there is taken to be applied on production. Each one missing from this
commit must be accounted for by ``heal_squashed_migrations`` — listed among a
squash's replaced names, or as the old side of a rename — because that is what
reconciles an existing database at start-up. Anything else fails the job.

Editing a migration that is already on ``main`` is reported but not fatal: it
is sometimes a deliberate fix (a wrong dependency), and the deploy-time
rehearsal will catch it if it breaks an existing database.

The reverse case is fatal: an app listed in the heal's ``DROPPED_APPS`` has its
tables and history deleted from existing databases at start-up, so bringing it
back in the same tree is a contradiction. The heal's ``is_installed`` guard
would quietly stop cleaning rather than delete live data, which is the safe
behaviour but a silent one — so the build fails here instead, where someone is
looking. Restoring such an app means deleting its ``DROPPED_APPS`` entry in the
same change — as happened with ``epcg_license`` on 2 Nov 2026, cleared from
production in 35b7f801 and restored as Kailash's rewrite the same day.

Usage:  scripts/ci_migration_guard.py [BASE_REF]      (default: origin/main)
Stdlib only, so it runs on the shell-executor runner without a virtualenv.
"""

import ast
import re
import subprocess
import sys

HEAL = "main/management/commands/heal_squashed_migrations.py"
MIGRATION = re.compile(r"^(?P<app>[\w/]+?)/migrations/(?P<name>\d{4}_\w+)\.py$")


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def migrations(ref):
    """{(app_label, name): blob_sha} for every migration file at *ref*."""
    found = {}
    for line in git("ls-tree", "-r", ref).splitlines():
        meta, path = line.split("\t", 1)
        m = MIGRATION.match(path)
        if m:
            # App label is the last path segment (vendorlink/UI/... is not an app dir).
            found[(m["app"].rsplit("/", 1)[-1], m["name"])] = meta.split()[2]
    return found


def healed_names():
    """{app: names the heal reconciles}, read from the heal's own literals."""
    tree = ast.parse(open(HEAL).read())
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and target.id in (
                "SQUASHES", "RENAMES", "DROPPED_APPS"
            ):
                values[target.id] = ast.literal_eval(node.value)
    handled = {}
    for app, (_squashed, replaced) in values.get("SQUASHES", {}).items():
        handled.setdefault(app, set()).update(replaced)
    for app, pairs in values.get("RENAMES", {}).items():
        handled.setdefault(app, set()).update(old for old, _new in pairs)
    return handled


def dropped_apps():
    """App labels the heal clears out of existing databases at start-up."""
    tree = ast.parse(open(HEAL).read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and target.id == "DROPPED_APPS":
                return set(ast.literal_eval(node.value))
    return set()


def top_level_dirs(ref):
    """Directory names at the root of *ref* — an app label is one of these."""
    return {
        line.split("/", 1)[0]
        for line in git("ls-tree", "-r", "--name-only", ref).splitlines()
        if "/" in line
    }


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else "origin/main"
    try:
        before = migrations(base)
    except subprocess.CalledProcessError:
        print(f"! {base} is not available here — cannot compare, skipping the guard.")
        print("  (In CI it is fetched first; locally run `git fetch origin main`.)")
        return 0
    after = migrations("HEAD")
    handled = healed_names()
    dropped = dropped_apps()

    removed = sorted(k for k in before if k not in after)
    # An app deleted outright is not a migrate hazard: Django ignores the
    # records of an app it no longer has. Its tables simply stay behind.
    live_apps = {app for app, _ in after}
    dropped_apps_here = sorted({app for app, _ in removed if app not in live_apps})
    removed = [k for k in removed if k[0] in live_apps]
    unhandled = [k for k in removed if k[1] not in handled.get(k[0], set())]
    edited = sorted(k for k in before if k in after and before[k] != after[k])

    print(f"migration guard: {len(before)} migrations on {base}, {len(after)} here, "
          f"{len(removed)} removed/renamed, {len(edited)} edited")
    for app, name in removed:
        mark = "✗" if (app, name) in unhandled else "✓ healed:"
        print(f"  {mark} {app}.{name} is no longer in the tree")
    for app in dropped_apps_here:
        if app in dropped:
            print(f"  \u2713 dropped: app {app} was removed — the heal clears its tables "
                  "and history from existing databases at start-up")
        else:
            print(f"  ! app {app} was removed — migrate is unaffected, but its tables stay "
                  "in existing databases until dropped there")
    for app, name in edited:
        print(f"  ! {app}.{name} was edited after reaching {base}")

    # An app the heal deletes from existing databases must not also be in the
    # tree. Checked against the directory listing, not just migration files, so
    # a restore without a migrations/ directory is caught too.
    restored = sorted(dropped & (live_apps | top_level_dirs("HEAD")))
    for app in restored:
        print(f"  \u2717 app {app} is in the tree but also listed in DROPPED_APPS")

    if restored:
        print()
        print("\u2717 These apps are back in the tree while the heal is still set to delete")
        print("  their tables and history from existing databases. The heal skips a live")
        print("  app rather than destroy its data, so the cleanup would silently stop —")
        print("  and a database that never ran the cleanup still holds the old history,")
        print("  which the restored migrations will collide with.")
        print("  Decide which it is, and if the app is really coming back remove its")
        print(f"  entry from DROPPED_APPS in {HEAL}.")
        return 1

    if unhandled:
        print()
        print("✗ These migrations exist on main, so production has most likely applied")
        print("  them. Without the file, migrate cannot tell the schema is already there")
        print("  and will crash on production's database (a fresh CI database hides this).")
        print("  Either keep the file, or teach the heal about it in")
        print(f"  {HEAL}:")
        print("    • renumbered → add (old_name, new_name) to RENAMES")
        print("    • squashed   → list it in that squash's replaced names in SQUASHES")
        return 1
    print("✓ every migration production may have applied is still accounted for")
    return 0


if __name__ == "__main__":
    sys.exit(main())
