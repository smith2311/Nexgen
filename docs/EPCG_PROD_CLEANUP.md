# Clearing the cancelled EPCG module out of production

`epcg_license` was removed from the codebase on 17 Sep 2026 in `08a8907b`
("epcg: remove the cancelled EPCG License module"). That commit dropped the
module's 14 tables **on the development host only**, and said so:

> Production's database still holds its own copy of all of that.

It did, for six weeks. This document records what was there, what was removed,
and how it was verified first.

---

## 1. The brief this started from, and what was actually true

The work was raised as a production outage: that leftover EPCG migration records
would collide with a new migration `0003`, `migrate` would fail, and `django_app`
would restart in a loop. **None of that was happening**, and it is worth writing
down why, because the same reasoning will come up again.

| Claimed | Measured |
|---|---|
| `migrate` fails on production | `manage.py migrate --plan` → "No planned migration operations" |
| `django_app` restarts in a loop | `podman inspect django_app` → up 3 days, `RestartCount=0` |
| A new `0003` creates `EPCGRequest` + `EPCGDocument` | No such migration on any ref. `0003_epcgrequest_epcgrequestcapitalgood_and_more` dates from 4 Sep 2026, creates `EPCGRequest`/`EPCGRequestCapitalGood`/`EPCGRequestMachinery` — not `EPCGDocument`, which `0011` creates — and production applied it on 9 Sep 2026 |

**Django ignores `django_migrations` rows for an app that is not in
`INSTALLED_APPS`.** `scripts/ci_migration_guard.py` already said as much. A
deleted app is not a migrate hazard; its tables simply stay behind. So this was
never an outage — it was dead weight, plus a trap (see §4).

---

## 2. What production held

Measured on `nexgen` before the cleanup:

| | Count |
|---|---|
| `epcg_*` tables | 14 |
| `django_migrations` rows (`app = 'epcg_license'`) | 13 (`0001_initial` … `0013_seed_epcg_requester_role`) |
| `django_content_type` rows | 21 |
| `auth_permission` rows | 84 |
| `EPCG-*` auth groups | 6, **all with 0 members** |

Row counts: `epcg_company` held **11** rows, the companies seeded by
`0002_seed_companies` (MLSPL, MLSIPL, MMIPL, MHPL, MDPL, MEPL, MERAI, NUVOAI,
NUVOLABS, MICROLS, MICROCRISPR). **Every other table held 0 rows** — the module
was cancelled before anyone filed a request against it.

**What is lost:** those 11 seed rows, and nothing else. They are not business
data; they are a literal list in `epcg_license/migrations/0002_seed_companies.py`,
still on `origin/staging` and `origin/smith` if the module is ever revived.

Confirmed empty before dropping, so nothing outside the module could notice:

* foreign keys pointing **into** `epcg_*` from non-EPCG tables — **0**
* `auth_group_permissions` / `auth_user_user_permissions` on EPCG permissions — **0 / 0**
* `django_admin_log` rows on EPCG content types — **0**
* files under `private_media/`, `media/`, `static/` — **none**

---

## 3. What does the clearing

`DROPPED_APPS` in `main/management/commands/heal_squashed_migrations.py`, next to
the existing `SQUASHES` / `RENAMES` / `CATCH_UP_SQL` tables. That command already
ran before `migrate` on every container start and already executed cleanup DDL
(`CATCH_UP_SQL`), so this is the same mechanism, not a new one. It is idempotent:
after the first run it reports `already cleared` and does nothing.

Order matters, and the command follows it. Django builds the `auth_permission` →
`django_content_type` and `auth_group_permissions` → `auth_permission` foreign
keys **without** `ON DELETE CASCADE` — it cascades in Python — so raw SQL has to
delete children first:

```
auth_group_permissions → auth_user_user_permissions → django_admin_log
  → auth_permission → django_content_type → auth_group → django_migrations
  → DROP TABLE ... CASCADE
```

All of it inside one `transaction.atomic()`. PostgreSQL rolls DDL back too, so a
failure part-way leaves the database exactly as it was.

---

## 4. The two guards, and the trap they exist for

**`apps.is_installed(label)` — skip a live app.** If `epcg_license` is ever put
back into `INSTALLED_APPS`, its tables are live data and the cleanup must not
touch them. The command skips and says so loudly.

This is not hypothetical. **`origin/kailash` (last updated 21 Aug 2026) still
carries `epcg_license`** — with only migrations `0001`/`0002` and the old
pre-rewrite models, whose tables (`epcg_application`, `epcg_part2`, …) `0004`
dropped and production does not have. Merging that branch would put the app back
with a migration history that matches neither the code nor any database.
`scripts/ci_migration_guard.py` now **fails the build** if an app listed in
`DROPPED_APPS` reappears in the tree, checked against the directory listing as
well as migration files, so a restore cannot go unnoticed.

**No inbound foreign keys — keep `CASCADE` inside the set.** The `DROP TABLE` uses
`CASCADE` so PostgreSQL can work out the order among the 14 tables. Before it
runs, the command queries `pg_constraint` for any foreign key pointing into the
set from a table outside it, and aborts with `CommandError` if it finds one.
Something outside depending on these tables would mean the app is not as dead as
the entry claims.

---

## 5. What was verified, and what was not

Verified:

* **Unit tests** — `main/tests_dropped_apps.py`, 9 cases: the clean no-op, the
  full clear, the second run as a no-op, `--dry-run` writing nothing, both guards
  above, a group with members surviving, and the shape of the entry itself.
  `python manage.py test main.tests_dropped_apps` → 9 passed.
* **Rehearsal on a copy of production** — production's schema plus its real
  `django_migrations`, `django_content_type`, `auth_permission`, `auth_group` and
  `epcg_*` data loaded into a throwaway PostgreSQL 16. `--dry-run` reported
  exactly 14 tables / 13 / 21 / 84 / 6 and `epcg_company: 11 row(s)`, and changed
  nothing. The real run cleared all of it; the following `migrate` reported
  `No migrations to apply`, which is the container's boot chain proving it still
  boots.
* **CI guard** — exit 0 against `origin/main`; prints the `✓ dropped:` line when
  compared against `origin/staging`, which still has the app.

Not verified:

* Lock behaviour under live traffic. `DROP TABLE` takes `ACCESS EXCLUSIVE`, but
  only on tables nothing reads — no code references them and 13 of 14 are empty.
* Anything about the other removed apps in §7; they were deliberately left alone.

---

## 6. How it reaches production, and how to undo it

`django_app` bind-mounts only `media/` and `logs/` — **not the source**. It runs
the baked registry image, so this change reaches production through a normal
build and deploy, not by editing files on the host. `scripts/deploy-production.sh`
runs `nexgen-deploy rehearse <tag>` between pull and restart, which replays the
new image's `migrate` against a copy of production's schema and history; a
non-zero exit aborts the deploy with production untouched. **Do not set
`SKIP_MIGRATION_REHEARSAL=1` for this deploy.**

Afterwards, on production:

```sql
select count(*) from information_schema.tables
  where table_schema = 'public' and table_name like 'epcg\_%';     -- 0
select count(*) from django_migrations where app = 'epcg_license';  -- 0
select count(*) from django_content_type where app_label = 'epcg_license'; -- 0
select count(*) from auth_group where name like 'EPCG%';            -- 0
```

**Undo.** There is none in the command — the drop is one-way. A pre-drop
`pg_dump -t 'epcg_*'` plus a dump of the bookkeeping rows was taken and is the
only route back. If the module is genuinely revived, the right move is not to
restore that dump but to take `epcg_license` from `origin/staging` (migrations
`0001`–`0013`, which match what production had), delete the `DROPPED_APPS` entry
in the same change, and let `migrate` build the tables from scratch on a database
that no longer remembers them.

---

## 7. Other removed apps, left alone deliberately

Production carries the same kind of leftovers from three more deleted apps. All
are **empty**, none is in `DROPPED_APPS`, and none was touched here:

| App | `django_migrations` rows | Tables | Rows |
|---|---|---|---|
| `material_disposition` | 1 | 6 | 0 |
| `shipment_notifications` | 5 | 3 | 0 |
| `order_management` | 1 | 0 | — |

Each is a one-entry addition to `DROPPED_APPS` when someone decides.

**Do not add these three**, which look similar and are not:

* **`proctorship`** (22 rows, 17 tables) — a **live app**, in `INSTALLED_APPS`.
* **`social_auth`** (5 rows) and **`default`** (4 rows) — the historical app
  labels of `python-social-auth`, which is live as `social_django`. The
  `social_auth_*` tables are in active use.

---

## 8. Addendum, 2 Nov 2026: EPCG came back the same day

Kailash's rewrite of the module (`kailash-module1`, taken into manas as
`c37a8e33`) put `epcg_license` back into `INSTALLED_APPS`. Its `0001_initial`
and `0002_seed_companies` are byte-identical to the old ones; from `0003` on
the history is new (`0003_epcgport_epcgrequest_epcgparti_…` creates
`EPCGRequest` and `EPCGDocument`, on the same `epcg_request` / `epcg_document`
table names the old app used). Production being cleared first is what lets
that history apply from `0001` on a clean slate.

Following §4, the `epcg_license` entry was removed from `DROPPED_APPS` in the
same change: its table list and the groups `EPCG-Purchase` / `EPCG-Import` now
name live data. `main/tests_dropped_apps.py` exercises the mechanism and both
guards against a made-up retired app instead, so they stay covered while the
list is empty.

