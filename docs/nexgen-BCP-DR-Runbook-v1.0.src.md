---
title: "IT Disaster Recovery Runbook"
subtitle: "NexGen Platform — nexgen.e-meril.in"
author: "Meril Life Sciences — IT Infrastructure"
date: "Version 1.0 · 01 December 2026 · CONFIDENTIAL — INTERNAL USE ONLY"
---

# Document Control

| Field | Value |
|:------------------|:-------------------------------------------------|
| Document title | IT Disaster Recovery Runbook — NexGen Platform |
| Document ID | [TO BE COMPLETED]{custom-style="Blank"} |
| Version | 1.0 |
| Status | Draft for review |
| Classification | Confidential — Internal Use Only |
| System covered | nexgen.e-meril.in (NexGen Platform) |
| Document owner | [TO BE COMPLETED]{custom-style="Blank"} |
| Author | [TO BE COMPLETED]{custom-style="Blank"} |
| Reviewed by | [TO BE COMPLETED]{custom-style="Blank"} |
| Approved by | [TO BE COMPLETED]{custom-style="Blank"} |
| Date issued | 01 December 2026 |
| Next review due | 01 June 2027 (six-monthly, or after any major change) |
| Distribution | [TO BE COMPLETED]{custom-style="Blank"} |

## Revision history

| Version | Date | Author | Summary of change |
|:--------|:-----------|:------------------------------|:-----------------------------------|
| 1.0 | 01 Dec 2026 | [TO BE COMPLETED]{custom-style="Blank"} | Initial issue. |
| | | | |
| | | | |

## How to use this document

This runbook is written to be followed by an engineer **who has not worked on this system before**, during an incident, without needing to ask anyone. Commands are given verbatim and in the order they must be run.

Two conventions are used throughout:

- **[TO BE COMPLETED]{custom-style="Blank"}** marks information that was not available when this document was prepared. Every one of these must be filled in before the document is approved. A blank contact or a blank key location makes the surrounding procedure unusable.
- **[DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"}** marks a recovery time that was *calculated* from real data sizes but has **not** been confirmed by an actual restore. See §5.3.

> **This system has never had a disaster recovery test.** No restore of the nexgen database has been performed and timed. Every recovery time in §5 is an informed estimate, not a measurement. The first scheduled DR drill (§11) must replace these figures with observed values.

---

# Purpose, Scope and Objectives

## Purpose

To define how the NexGen Platform is recovered after an event that interrupts the service, so that recovery is predictable, verifiable, and does not depend on any single individual's memory.

## Objectives

1. Restore the service within the recovery time objectives in §5.
2. Limit data loss to the recovery point objective in §5.
3. Ensure every recovery step is documented and executable by any qualified engineer.
4. Protect confidentiality and integrity of application data during recovery.

## In scope

| Component | Description |
|:----------------------|:----------------------------------------------------------|
| NexGen application | Django application served by `django_app` (Daphne, port 8020) |
| Background worker | `nexgen_worker` (Celery) |
| Cache / message broker | `nexgen_redis` (Redis 7.2) |
| Application database | PostgreSQL database `nexgen`, hosted in the `metabase-db` container |
| User uploads | `media/` — including `media/private/` |
| Static assets | `nexgene-merilin_static_volume` (regenerable) |
| Reverse proxy & TLS | Host nginx, vhost `nexgen.e-meril.in`, DigiCert wildcard certificate |
| Build & deploy chain | GitLab (`git.e-meril.in`), container registry, CI runner OLMWST0027 |
| Host platform | `mldcs033` (10.120.130.31) — Ubuntu 24.04.3, rootful podman |

## Out of scope

- Other applications co-hosted on `mldcs033` (Jenkins, Metabase, Matomo, OpenProject, LibreChat, n8n and others). **Note:** these share the host and therefore share its failure modes — see §3.7.
- End-user workstations, corporate network, Active Directory, and the Zoho identity service.
- The `ai_sales_agent_dashboard` MySQL database, which is external to this host and owned separately.

## Assumptions

1. The recovery engineer has root access to the production host, or can obtain it.
2. The GPG private key for backup decryption is retrievable from escrow (§6.4).
3. The `.env` configuration file is retrievable (§6.7) — **without it the application cannot start**.
4. Network, DNS and the corporate firewall are functional, or restored separately.

---

# System Overview

## Service summary

| Attribute | Value |
|:--------------------|:----------------------------------------------|
| Public URL | `https://nexgen.e-meril.in` |
| Users | ~200 registered accounts |
| Authentication | Zoho OAuth2 SSO (16 whitelisted Meril group domains) |
| Application stack | Django 5.1.4, Python 3.13, Daphne (ASGI) |
| Database | PostgreSQL 15.14 — database `nexgen`, ~7,010 MB |
| User uploads | ~1.9 GB |
| Container engine | **podman 4.9.3, rootful** (there is no Docker on this host) |
| Host | `mldcs033` / 10.120.130.31 — Ubuntu 24.04.3, 4 vCPU, 47 GB RAM |
| SSH access | Port **7722** (not 22) |

## Request path

```
Internet
  -> nginx on the HOST (not a container), :80 -> 301 -> :443
     vhost /etc/nginx/sites-enabled/nexgen.e-meril.in
     TLS: DigiCert RapidSSL wildcard *.e-meril.in
  -> proxy_pass http://localhost:8020
  -> django_app container (Daphne, --network host)
       |-- PostgreSQL  localhost:5432  -> metabase-db container
       |-- Redis       127.0.0.1:6380  -> nexgen_redis container
       |-- media/      bind mount -> /home/vramani/nexgen.e-meril.in/media
  -> nexgen_worker container (Celery) shares the database, Redis and media
```

Static files are served by WhiteNoise inside Django and user uploads are served by Django itself — nginx does not short-circuit `/static/` or `/media/`. A WebSocket route `/ws/rs2t/` is proxied to the same upstream.

## Container inventory

| Container | Image | Restart policy (running / declared) | Role |
|:----------------|:----------------------------------------------|:---------------|:------------------------|
| `django_app` | `…/nexgen.e-meril.in/app:eac9ae38…` | `unless-stopped` / `always` | Web application (Daphne :8020) |
| `nexgen_worker` | `…/nexgen.e-meril.in/app:eac9ae38…` | `unless-stopped` / `always` | Celery background worker |
| `nexgen_redis` | `docker.io/library/redis:7.2-alpine` | `unless-stopped` / `always` | Cache (db 1) + Celery broker (db 0) |
| `metabase-db` | `localhost/metabase-db1:v1` | `always` / — | **PostgreSQL 15.14 — hosts production `nexgen`** |

Compose project `nexgene-merilin`; the live compose file is `docker-compose.registry.yml`. All four containers use the **host network**.

> **Boot recovery caveat.** `podman-restart.service` is enabled, but it only starts containers whose policy is `always`. The three nexgen containers are currently running with `unless-stopped`, which podman does **not** reapply at boot — so an unplanned reboot leaves the service down until someone starts it manually. The compose files were corrected to `always` on 01 December 2026, but a running container's policy cannot be changed in place on podman 4.9.3: the declared value takes effect only when the containers are next recreated (that is, at the next deployment). Until then, treat a reboot as requiring the manual start in S1 step 4. See gap G-15.

## Data stores

| Data | Location | Size | Replaceable? |
|:--------------|:----------------------------------------------------|:-------|:-------------|
| Database `nexgen` | Volume `onemeril-dashboard_metabase_db_data` | 7,010 MB | **No** — backup only |
| User uploads | `/home/vramani/nexgen.e-meril.in/media` | 1.9 GB | **No** — backup only |
| Static files | Volume `nexgene-merilin_static_volume` | 26 MB | Yes — `collectstatic` |
| Redis data | Volume `nexgene-merilin_redis_data` | 6.6 MB | Yes — cache/queue only |
| Configuration | `/home/vramani/nexgen.e-meril.in/.env` | 4 KB | **No** — see §6.7 |
| Application code | GitLab + container registry | 2.02 GB image | Yes — rebuild from Git |

`media/private/` contains **sensitive material**: proctorship CT scans, real-estate leases and invoices, and LP reject reports. It is never served by URL and must be protected accordingly during any recovery.

## Network and ports

| Port | Bound to | Service | Exposure |
|:------|:------------|:-------------------------|:---------------------|
| 443 | 0.0.0.0 | nginx (TLS) | Public |
| 80 | 0.0.0.0 | nginx (redirect to 443) | Public |
| 8020 | 0.0.0.0 | Daphne (`django_app`) | Should be internal |
| 6380 | 127.0.0.1 | Redis | Localhost only |
| 5432 | **0.0.0.0** | PostgreSQL (`metabase-db`) | **See gap G-05** |
| 7722 | 0.0.0.0 | SSH | Internal |

## External dependencies

| Dependency | Used for | Impact if unavailable |
|:--------------------------|:---------------------------|:------------------------------------|
| Zoho OAuth2 (`accounts.zoho.in`) | All user sign-in | **No user can log in.** The app runs but is unusable. |
| ZeptoMail SMTP (`smtp.zeptomail.in`) | Notification email | Email silently fails; app otherwise works. |
| GitLab `git.e-meril.in` | Source code | Cannot build. Existing images still run. |
| Registry `registry-gitlab.e-meril.in` | Deployable images | Cannot deploy or roll back by pull — see S7. |
| OpenAI / X.AI APIs | AI features | Those features fail; core app works. |

## Critical design notes

These four facts are the ones most likely to cause a mistake during recovery. Read them before touching anything.

1. **The production database lives in the `metabase-db` container**, published on host port 5432 — *not* in a container named for nexgen. A container named `postgres_db` also exists on this host, listening on port 15433, holding a **stale copy of `nexgen` frozen since 22 July 2026**. Restoring into, or backing up from, `postgres_db` is wrong. Verify with the cluster identifier in §A.3 before any database operation.

2. **`metabase-db` is shared.** It hosts both the `metabase` database and production `nexgen`. Any maintenance, restart or restore affecting that container affects both services. Always scope restores with `-d nexgen` explicitly.

3. **nginx runs natively on the host**, not in a container. Some older internal documentation refers to a `nexgen_nginx` container; it does not exist.

4. **Everything is on one host.** The application, database, cache, reverse proxy, and roughly 28 unrelated containers all run on `mldcs033`. There is no standby, no replica, and no load balancer.

> **Stale documentation warning.** The repository's root `README.md` describes Django 4.2, port 8000 and a `db` service. None of that is accurate. Do not use it during an incident; use this document.

---

# Roles, Responsibilities and Contacts

All contact details must be completed before approval. During an incident, work down the escalation path in §4.2 until someone answers.

## Disaster recovery team

| Role | Responsibility | Name | Mobile | Email | Alternate |
|:-----------------|:-----------------------------------------|:-------|:-------|:------|:----------|
| DR Coordinator | Declares the disaster, owns the recovery, maintains the incident log | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| IT Infrastructure Lead | Host, OS, storage, network, container platform | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| Database Administrator | PostgreSQL restore and integrity verification | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| Application Owner | Application behaviour, functional verification, release decisions | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| Business Owner | Accepts service restoration, authorises data-loss decisions | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| Information Security | Approves recovery after any security incident; holds backup key escrow | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| Network / Firewall | DNS, firewall, NAT, connectivity | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| Data Centre / Facilities | Physical access, power, cooling, hardware | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |

## Escalation matrix

| Level | When | Contact | Response time |
|:------|:-----------------------------------------|:--------|:--------------|
| L1 | Service degraded, no data at risk | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| L2 | Service down, recovery exceeds 30 minutes | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| L3 | Data loss, host loss, or security incident | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| L4 | Business continuity invocation / executive notification | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |

Out-of-hours procedure: [TO BE COMPLETED]{custom-style="Blank"}

## External and vendor contacts

| Party | Purpose | Contact | Account / contract ref. |
|:---------------------|:-----------------------------|:--------|:------------------------|
| Internet service provider | Connectivity | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| DigiCert / RapidSSL reseller | TLS certificate renewal | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| Zoho | SSO / identity | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| ZeptoMail | Transactional email | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| Hardware vendor / DC provider | Server hardware | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |

## Users to notify

| Group | Method | Owner |
|:----------------------|:---------------|:------|
| NexGen end users (~200) | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| Department heads | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| IT service desk | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |

---

# Recovery Objectives

## Definitions

- **RTO (Recovery Time Objective)** — the maximum acceptable time from the start of an outage to service restoration.
- **RPO (Recovery Point Objective)** — the maximum acceptable amount of data loss, expressed as time.
- **MTD (Maximum Tolerable Downtime)** — the point beyond which the business impact becomes unacceptable.

## Objectives by scenario

Business targets must be agreed and entered in the "Agreed target" column. The estimates are what the current architecture can actually deliver.

| Ref | Scenario | Estimated recovery time | Agreed target |
|:----|:-------------------------------|:---------------------------------------|:--------------|
| S1 | Application container failure | 2–5 min [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"} | [TO BE COMPLETED]{custom-style="Blank"} |
| S2 | Database corruption or loss | 60–90 min [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"} | [TO BE COMPLETED]{custom-style="Blank"} |
| S3 | Total host loss | 4–8 h, plus hardware lead time [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"} | [TO BE COMPLETED]{custom-style="Blank"} |
| S4 | Accidental data deletion | 60–90 min [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"} | [TO BE COMPLETED]{custom-style="Blank"} |
| S5 | TLS certificate expiry | 15–30 min [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"} | [TO BE COMPLETED]{custom-style="Blank"} |
| S6 | Disk exhaustion | 30–60 min [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"} | [TO BE COMPLETED]{custom-style="Blank"} |
| S7 | GitLab / registry unavailable | 30–60 min [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"} | [TO BE COMPLETED]{custom-style="Blank"} |
| S8 | Security compromise | 24 h or more [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"} | [TO BE COMPLETED]{custom-style="Blank"} |

**Overall RPO: 24 hours.** Backups run once daily at 22:00 IST. An incident at 21:00 loses up to 23 hours of work. There is no continuous archiving or point-in-time recovery — see gap G-04.

## Basis of these estimates

These figures are derived from measured data volumes, not from a restore test:

| Input | Measured value |
|:---------------------------------|:---------------|
| Live database size | 7,010 MB |
| Encrypted database dump | 417 MB |
| Database dump duration | ~2 minutes |
| Media archive (encrypted) | 1.57 GB |
| Media on disk | 1.9 GB |
| Application image size | 2.02 GB |
| Deploy health-check timeout | 180 seconds |

Database **restore** is slower than dump because indexes and constraints are rebuilt; 30–60 minutes for a database of this size on 4 vCPU is a reasonable planning figure. **This must be confirmed by a drill.**

---

# Backup Strategy

## What is backed up

| Item | Method | Encrypted |
|:---------------------|:-----------------------------------------------|:----------|
| Database `nexgen` | `pg_dump -Fc` from the `metabase-db` container | Yes |
| User uploads `media/` | `tar -czf` of the bind-mounted directory | Yes |
| Static files volume | `podman volume export` (regenerable; convenience only) | Yes |
| Manifest & checksums | `MANIFEST.txt`, `SHA256SUMS`, `RESTORE.txt` | No (metadata only) |

## Schedule and retention

| Attribute | Value |
|:--------------------|:----------------------------------------------------|
| Schedule | Daily at **22:00 IST**, from root's crontab |
| Script | `/home/vramani/backup_scripts/nexgen.e-meril.in.sh` |
| Log | `/home/vramani/backup_scripts/logs/nexgen.e-meril.in_YYYYMMDD.log` (30 days) |
| Local staging | `/data1/backups/nexgen.e-meril.in/<date>` — **2** days retained |
| Remote copy | `deployer@10.10.160.84:/home/deployer/nexgen-backups/<date>` — **7** days retained |
| Typical size | ~2.0 GB per day (417 MB database + 1.57 GB media) |

Staging is on `/data1` (182 GB free). It must **not** be moved to `/`, which runs at 94% and also holds all container storage.

## Backup locations

| Copy | Location | Notes |
|:--------|:-------------------------------------------|:-----------------------------------|
| Primary (local) | `mldcs033:/data1/backups/nexgen.e-meril.in/` | Fast restore. Lost if the host is lost. |
| Secondary (remote) | `10.10.160.84:/home/deployer/nexgen-backups/` | Host **OLMWST0027** — the GitLab CI runner. |
| Off-site / geographic | *None* | **See gap G-03.** |

> **The remote copy is not a true off-site location.** 10.10.160.84 is OLMWST0027, the GitLab CI runner: the same site, the same network, and a machine that is periodically rebuilt. A site-level event (fire, flood, power, ransomware spreading over the LAN) can destroy both copies. This is the single largest weakness in the current arrangement.

## Encryption and key management

All backup artefacts are encrypted with GPG before leaving the production host. The host holds **only the public key** and therefore cannot read its own backups — this is deliberate, so that compromise of the host does not expose historical data.

| Attribute | Value |
|:-----------------|:--------------------------------------------------|
| Method | GPG public-key (RSA 4096) |
| Key name | `nexgen-backup` |
| Fingerprint | `53996AEA8DE0616D9ED899E8AED5E27907CDEF72` |
| Public key (on host) | `/etc/nexgen-backup/nexgen-backup-pub.asc` |
| Private key escrow location | [TO BE COMPLETED]{custom-style="Blank"} |
| Escrow custodian | [TO BE COMPLETED]{custom-style="Blank"} |
| Second custodian | [TO BE COMPLETED]{custom-style="Blank"} |
| Revocation certificate location | [TO BE COMPLETED]{custom-style="Blank"} |

> **Without the private key, every backup is permanently unreadable.** There is no recovery path, no vendor who can help, and no brute-force option. The key must be held by at least two custodians, in separate physical locations, outside this host. Until the escrow rows above are completed and verified, the backup regime is **not** fit for purpose.
>
> At the time of writing, the private key and revocation certificate are at `/root/nexgen-backup-key-ESCROW/` **on the production host itself**. That is a temporary staging location only — it must be moved to proper escrow and removed from the host.

## Backup integrity controls

The backup script enforces three automatic checks and refuses to ship anything that fails:

1. **Source identity check.** Before dumping, the script reads the application's own `.env`, connects to the database the application actually uses, and compares the PostgreSQL `system_identifier` with that of the container it is about to dump. On mismatch it aborts with an explicit error and produces nothing. *This exists because between July and December 2026 the backup silently dumped the wrong database — see §10, G-01.*
2. **Size floor.** A dump smaller than 200 MB, or listing fewer than 2,500 objects, is rejected.
3. **Checksum verification.** `SHA256SUMS` is written before transfer and re-verified on the remote host; the backup is only promoted into place after the remote checksum passes.

The daily log records the live database size, dump size and object count. A sudden drop in these numbers indicates a problem even if the script reports success.

## What is NOT backed up

| Item | Consequence | Mitigation |
|:---------------------|:----------------------------------------------|:-----------|
| `/home/vramani/nexgen.e-meril.in/.env` | **The application cannot start without it.** Contains `SECRET_KEY`, database password, Zoho client secret, SMTP and OpenAI credentials. | See G-02. Escrow location: [TO BE COMPLETED]{custom-style="Blank"} |
| nginx configuration and TLS private key | Site cannot be served until rebuilt | See G-06 |
| Host OS, podman configuration, nftables/NAT rules | Full host rebuild is manual | See S3 |
| Application logs (`logs/`) | Forensic/audit history lost | Accepted |
| Other containers on the host | Out of scope of this document | Separate plans |

---

# Incident Classification and Activation

## Severity levels

| Severity | Definition | Example | Action |
|:---------|:--------------------------------|:------------------------------|:------------------------|
| SEV-1 | Service unavailable, or data loss confirmed or suspected | Host down; database corrupt | Activate DR immediately; notify L3 |
| SEV-2 | Service severely degraded | Worker down; uploads failing | Notify L2; recover in hours |
| SEV-3 | Minor degradation, workaround exists | One feature failing | Normal change process |

## Activation procedure

1. **Confirm the incident.** Run the health checks in §A.1. Distinguish a genuine outage from a network or DNS problem on the observer's side.
2. **Declare.** The DR Coordinator (§4.1) declares a disaster and records the time. All subsequent actions are logged with timestamps.
3. **Notify.** Escalate per §4.2 and inform users per §4.4.
4. **Select the scenario.** Identify which of S1–S8 in §8 applies and follow it.
5. **Preserve evidence.** For anything that may be a security incident, go to S8 **first**. Do not restore over a compromised system.
6. **Verify.** Complete the checklist in §9 before declaring service restored.
7. **Review.** Hold a post-incident review within five working days and update this document.

## Incident log template

| Time | Action taken | By whom | Result |
|:-----|:-------------|:--------|:-------|
| | | | |
| | | | |

---

# Disaster Scenarios and Recovery Procedures

Before any procedure, establish which database you are dealing with (§A.3). Several procedures are destructive if run against the wrong target.

## S1 — Application container failure

**Detection.** `https://nexgen.e-meril.in` returns 502/504, or `podman ps` does not list `django_app` as `Up`.

**Impact.** Service unavailable. No data loss.

**Estimated recovery:** 2–5 minutes [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"}

**Procedure**

1. Check container state:

```
podman ps -a --filter name='django_app|nexgen_worker|nexgen_redis'
```

2. Inspect the application log for the cause:

```
podman logs --tail 100 django_app
```

3. Restart the application and worker together (they share the image and code):

```
podman restart django_app nexgen_worker
```

4. If the container will not start, bring the whole stack up from compose:

```
cd /home/vramani/nexgen.e-meril.in
podman-compose -f docker-compose.registry.yml up -d
```

5. Confirm health (expect `200`):

```
curl -s -o /dev/null -w '%{http_code}\n' --max-time 10 \
  -H 'Host: nexgen.e-meril.in' -H 'X-Forwarded-Proto: https' \
  http://localhost:8020/
```

6. If the failure followed a deployment, roll back to the previous image — see §A.5.

## S2 — Database corruption or loss

**Detection.** Application errors referencing the database; PostgreSQL will not start; or data integrity failures reported.

**Impact.** Service unavailable. Up to 24 hours of data loss (RPO).

**Estimated recovery:** 60–90 minutes [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"}

> **Warning.** The `metabase-db` container hosts both the `metabase` database and production `nexgen`. Always scope commands with `-d nexgen`. Never run a `--clean` restore without naming the database.

**Prerequisites.** The GPG private key (§6.4) must be imported on the machine performing the restore.

**Procedure**

1. Stop the application so nothing writes during the restore:

```
podman stop django_app nexgen_worker
```

2. Locate the most recent good backup — local first, then remote:

```
ls -la /data1/backups/nexgen.e-meril.in/
ssh -i /root/.ssh/id_ed25519 deployer@10.10.160.84 ls -la /home/deployer/nexgen-backups/
```

3. Verify integrity before trusting it:

```
cd /data1/backups/nexgen.e-meril.in/<date>
sha256sum -c SHA256SUMS
cat MANIFEST.txt
```

4. Confirm the target cluster is the one the application uses (§A.3). Do not skip this.

5. Decrypt the dump:

```
gpg --decrypt nexgen_db_<date>.dump.gpg > /data1/nexgen_restore.dump
```

6. Restore into the `nexgen` database only:

```
podman cp /data1/nexgen_restore.dump metabase-db:/tmp/restore.dump
podman exec metabase-db \
  pg_restore -U nexgen_user -d nexgen --clean --if-exists /tmp/restore.dump
podman exec metabase-db rm -f /tmp/restore.dump
rm -f /data1/nexgen_restore.dump
```

The target server must be PostgreSQL 15.14 or newer. Restoring into a *different* cluster (for example during a host rebuild) additionally requires `--no-owner`.

7. Restart the application:

```
podman start django_app nexgen_worker
```

8. Complete the verification checklist in §9.

## S3 — Total host loss

**Detection.** `mldcs033` is unreachable and cannot be recovered in place: hardware failure, storage loss, or site event.

**Impact.** Complete outage of NexGen **and every other service on this host**. Up to 24 hours of data loss.

**Estimated recovery:** 4–8 hours once replacement hardware is available [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"}

Replacement hardware source and lead time: [TO BE COMPLETED]{custom-style="Blank"}

**Procedure**

1. **Confirm the backups are reachable.** The local copy is gone with the host; everything depends on `10.10.160.84`. If that host is also lost, recovery is not possible — escalate to L4 immediately.

```
ssh -i <key> deployer@10.10.160.84 ls -la /home/deployer/nexgen-backups/
```

2. **Provision the replacement host.** Ubuntu 24.04 LTS, minimum 4 vCPU / 16 GB RAM / 250 GB. Install podman and podman-compose:

```
apt update && apt install -y podman podman-compose postgresql-client nginx
```

3. **Restore the application directory.**

```
mkdir -p /home/vramani
cd /home/vramani
git clone https://git.e-meril.in/nexgen-it/nexgen.e-meril.in.git
```

4. **Restore `.env`** from escrow (§6.7) into `/home/vramani/nexgen.e-meril.in/.env`. The application will not start without it. Escrow location: [TO BE COMPLETED]{custom-style="Blank"}

5. **Provision PostgreSQL 15.** The original database lived in a shared Metabase container; on a rebuild, a dedicated PostgreSQL 15 container is preferable. Create the `nexgen` database and the `nexgen_user` role with the password from `.env`.

6. **Restore the database** per S2 steps 3–6, adding `--no-owner` since the cluster is new.

7. **Restore user uploads:**

```
cd /data1/restore
gpg --decrypt nexgen_media_<date>.tar.gz.gpg | tar -xzf - -C /home/vramani/nexgen.e-meril.in
chown -R vramani:vramani /home/vramani/nexgen.e-meril.in/media
```

8. **Restore nginx configuration and TLS.** Reinstate the vhost and certificate files (§6.7, G-06), then:

```
nginx -t && systemctl reload nginx
```

9. **Start the stack:**

```
cd /home/vramani/nexgen.e-meril.in
podman login registry-gitlab.e-meril.in
APP_TAG=<sha> podman-compose -f docker-compose.registry.yml pull
APP_TAG=<sha> podman-compose -f docker-compose.registry.yml up -d
```

If the registry is unreachable, follow S7 to build the image locally instead.

10. **Repoint DNS / firewall** to the new host address. Owner: [TO BE COMPLETED]{custom-style="Blank"}

11. **Reinstate the backup job** — copy the backup script, the GPG public key to `/etc/nexgen-backup/`, and the crontab entry. A recovered system with no backup is not recovered.

12. Complete §9.

## S4 — Accidental data deletion

**Detection.** Users report missing records or files; an erroneous bulk operation or migration is identified.

**Impact.** Partial data loss. Service usually still running.

**Estimated recovery:** 60–90 minutes [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"}

**Procedure**

1. **Stop further writes if the loss is ongoing** — `podman stop django_app nexgen_worker`. Preserving the current state matters more than uptime.
2. Identify the last backup taken *before* the deletion. With 7 daily remote copies, anything older than 7 days is unrecoverable (G-04).
3. **Do not restore over the live database.** Restore into a scratch database and extract only what is needed:

```
gpg --decrypt nexgen_db_<date>.dump.gpg > /data1/scratch.dump
podman exec metabase-db createdb -U nexgen_user nexgen_scratch
podman cp /data1/scratch.dump metabase-db:/tmp/scratch.dump
podman exec metabase-db pg_restore -U nexgen_user -d nexgen_scratch /tmp/scratch.dump
```

4. Extract and re-insert the affected rows, with the Application Owner confirming scope.
5. Drop the scratch database when finished:

```
podman exec metabase-db dropdb -U nexgen_user nexgen_scratch
podman exec metabase-db rm -f /tmp/scratch.dump
```

6. For deleted uploads, extract selectively rather than overwriting everything:

```
gpg --decrypt nexgen_media_<date>.tar.gz.gpg | tar -xzf - -C /tmp/restore media/<path>
```

## S5 — TLS certificate expiry

**Detection.** Browsers warn that the certificate is invalid; API clients fail TLS verification.

**Current certificate:** DigiCert / RapidSSL wildcard `*.e-meril.in`, **expires 24 May 2027**. Renewal is **manual** — there is no certbot or automated renewal on this host. The certificate is shared with 17 other vhosts, so expiry affects all of them.

**Impact.** Users cannot reach the site safely; most will be blocked.

**Estimated recovery:** 15–30 minutes once the replacement certificate is in hand [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"}

**Procedure**

1. Check the current expiry:

```
openssl x509 -in /etc/nginx/ssl/fullchain.crt -noout -subject -enddate
```

2. Obtain the renewed certificate from the vendor (§4.3).
3. Back up the existing files, then install the new certificate chain and key:

```
cp -a /etc/nginx/ssl /etc/nginx/ssl.bak-$(date +%F)
# install new fullchain.crt, domain.key, ca_chain.crt into /etc/nginx/ssl/
chmod 600 /etc/nginx/ssl/domain.key
```

4. Validate and reload — `nginx -t` must pass before reloading:

```
nginx -t && systemctl reload nginx
```

5. Confirm the new expiry date from outside:

```
echo | openssl s_client -connect nexgen.e-meril.in:443 -servername nexgen.e-meril.in 2>/dev/null \
  | openssl x509 -noout -subject -enddate
```

**Preventive action.** Diarise renewal for **April 2027**, six weeks before expiry. Owner: [TO BE COMPLETED]{custom-style="Blank"}

## S6 — Disk exhaustion

**Detection.** Write failures, container crashes, failed deploys, or the database refusing writes.

**Current state.** `/` is at **94% (12 GB free)** and holds all container storage. This is a live risk, not a hypothetical one — see G-07.

**Impact.** Can escalate from degradation to database corruption if PostgreSQL cannot write.

**Estimated recovery:** 30–60 minutes [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"}

**Procedure**

1. Identify what is full:

```
df -h / /data /data1
du -sh /var/lib/containers/* 2>/dev/null | sort -h | tail -10
```

2. Reclaim space safely — unused images and stopped containers first:

```
podman image prune -a
podman container prune
```

Do **not** run `podman volume prune`: it deletes data volumes, including the database.

3. Truncate oversized logs:

```
journalctl --vacuum-size=500M
du -sh /home/vramani/nexgen.e-meril.in/logs
```

4. `/data` (296 GB free) and `/data1` (182 GB free) have ample capacity; move large data there rather than deleting application data.
5. Verify the database is healthy after recovering space (§A.3).

## S7 — GitLab or container registry unavailable

**Detection.** `podman pull` fails; deployment or rollback cannot fetch an image.

**Impact.** Running containers are unaffected. No deploys and no rollback-by-pull. This becomes critical only when combined with another failure.

**Estimated recovery:** 30–60 minutes [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"}

**Procedure**

1. Check whether the required image is already cached locally — this is the fastest path:

```
podman images | grep nexgen.e-meril.in/app
```

2. If present, deploy from the local image without contacting the registry:

```
cd /home/vramani/nexgen.e-meril.in
APP_TAG=<sha> podman-compose -f docker-compose.registry.yml up -d
```

3. If not present, build from the local checkout using the build-mode compose file:

```
cd /home/vramani/nexgen.e-meril.in
git log --oneline -1
podman-compose -f docker-compose.yml up -d --build
```

> `docker-compose.yml` and `docker-compose.registry.yml` are **mutually exclusive** — same project name, same container names. Bringing one up replaces the other. Do not run both.

4. Record which commit was deployed, and redeploy from the registry once it returns so that the running image matches the recorded tag again.

**Note:** GitLab (`git.e-meril.in`) is the sole source of deployable images, and the CI runner also holds the only remote backup copy. Whether the GitLab server itself is backed up off-site is **unconfirmed** — see G-08.

## S8 — Security compromise

**Detection.** Indicators of compromise, unexpected privilege escalation, ransomware behaviour, or unexplained data modification.

**Impact.** Potentially total. Backups may also be compromised.

**Estimated recovery:** 24 hours or more [DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"}

> **Do not follow S1–S3 first.** Restoring onto a compromised host reinfects it and destroys evidence. Information Security leads this scenario, not IT Infrastructure.

**Procedure**

1. **Contain.** Isolate the host from the network. Do **not** power it off — memory evidence is lost. Authorisation to isolate: [TO BE COMPLETED]{custom-style="Blank"}
2. **Notify** Information Security (§4.1) and escalate to L3/L4.
3. **Preserve evidence.** Snapshot disks and capture logs before any change. Record the time and the actions already taken.
4. **Assess backup integrity.** Determine the earliest date the compromise could have begun; any backup taken after it must be treated as suspect. Note that backups are encrypted with a key the host does not hold, so historical backups cannot have been read from this host — but they could have been deleted.
5. **Rebuild clean.** Rebuild on new hardware per S3. Do not reuse the compromised host.
6. **Rotate every credential** in `.env` — `SECRET_KEY`, database password, Zoho client secret, SMTP, OpenAI, Redis — plus SSH keys, the deploy key and the GPG backup key.
7. **Restore data** from a backup predating the compromise, after Information Security approval.
8. Complete §9, then conduct a full post-incident review.

---

# Post-Recovery Verification Checklist

Complete every item before declaring the service restored. Record the result and the person who checked it.

| # | Check | Command / method | Expected | Result |
|:--|:------------------------------|:-------------------------------------|:------------------|:-------|
| 1 | Containers running | `podman ps` | 4 containers `Up` | |
| 2 | Application responds locally | §A.1 health check | HTTP 200 | |
| 3 | Site reachable publicly | `curl -I https://nexgen.e-meril.in` | HTTP 200/302 | |
| 4 | TLS certificate valid | §S5 step 5 | Not expired | |
| 5 | Correct database in use | §A.3 | Identifiers match | |
| 6 | Database size plausible | §A.3 | ~7 GB, not ~240 MB | |
| 7 | Row counts sane | `select count(*) from auth_user;` | ~200 | |
| 8 | Migrations applied | §A.4 | No pending | |
| 9 | User can log in (Zoho SSO) | Manual test | Login succeeds | |
| 10 | Uploads readable | Open an existing document | File opens | |
| 11 | New upload works | Upload a test file | Saved and retrievable | |
| 12 | Background jobs running | `podman logs --tail 50 nexgen_worker` | Celery ready | |
| 13 | Email sending | Trigger a notification | Email received | |
| 14 | No errors in logs | `podman logs --tail 200 django_app` | No repeated errors | |
| 15 | Backup job restored | Run §A.6 manually | Completes successfully | |
| 16 | Free disk space | `df -h /` | Below 85% | |

Service restoration confirmed by: [TO BE COMPLETED]{custom-style="Blank"}  Date/time: [TO BE COMPLETED]{custom-style="Blank"}

---

# Known Gaps and Remediation Register

These were identified while preparing this document. They are recorded here so that the plan reflects the system as it actually is.

| Ref | Gap | Severity | Status | Owner | Target date |
|:----|:---------------------------------------|:---------|:-----------|:------|:------------|
| G-01 | Backup dumped the wrong database (stale `postgres_db`) from ~18 Jul 2026 to 01 Dec 2026 — roughly four months with no usable backup | Critical | **Resolved** 01 Dec 2026; automatic guard added | [TO BE COMPLETED]{custom-style="Blank"} | Closed |
| G-02 | `.env` (all application secrets) is in no backup; the application cannot start without it | Critical | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-03 | No true off-site backup — the only remote copy is on the CI runner at the same site | Critical | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-04 | 24-hour RPO; no point-in-time recovery or WAL archiving | High | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-05 | PostgreSQL port 5432 with production data is bound to `0.0.0.0` | High | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-06 | nginx configuration and TLS private key are not backed up | High | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-07 | Root filesystem at 94% (12 GB free), holding all container storage | High | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-08 | Unconfirmed whether GitLab/registry itself is backed up off-site | High | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-09 | No DR test has ever been performed; all recovery times are estimates | High | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-10 | GPG private key still staged on the production host rather than in escrow | High | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-11 | Single host for application, database, proxy and ~28 other services; no standby | High | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-12 | Production `nexgen` shares the `metabase-db` container with Metabase | Medium | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-13 | Stale `postgres_db` container still running and still reachable; invites confusion during recovery | Medium | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-14 | TLS renewal is manual with no automated reminder (expires 24 May 2027) | Medium | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-15 | Running containers still use `unless-stopped`, which podman does not restore at boot; the stack will **not** come back automatically after an unplanned reboot until the containers are recreated. Compose corrected 01 Dec 2026; boot recovery never tested (uptime 331 days) | High | Partially addressed | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |
| G-16 | Repository `README.md` documents a configuration that no longer exists | Low | Open | [TO BE COMPLETED]{custom-style="Blank"} | [TO BE COMPLETED]{custom-style="Blank"} |

## Note on G-01

Between approximately 18 July 2026 and 1 December 2026 the nightly backup dumped the `postgres_db` container — a stale copy of `nexgen` frozen on 22 July 2026 and 239 MB in size — instead of the live 7,010 MB database in `metabase-db`. Each nightly log reported success with an identical "14M, 2281 objects", and the script's own header comment asserted the opposite of what it did.

Had a disaster occurred in that window, roughly four months of production data and **all** user uploads would have been lost, while the monitoring evidence available at the time showed a healthy backup.

The corrected script now verifies the PostgreSQL cluster identity against the running application before dumping, and refuses to proceed on any mismatch. This control, not the one-line fix, is what prevents recurrence.

---

# Testing and Maintenance

## Test schedule

| Test | Frequency | Scope | Owner | Last performed |
|:------------------------|:-------------|:----------------------------------|:------|:---------------|
| Backup integrity check | Monthly | Verify checksums; confirm sizes and manifest | [TO BE COMPLETED]{custom-style="Blank"} | Never |
| Database restore drill | Quarterly | Restore to a scratch database; **record actual duration** | [TO BE COMPLETED]{custom-style="Blank"} | **Never** |
| Media restore drill | Quarterly | Extract and verify a sample of uploads | [TO BE COMPLETED]{custom-style="Blank"} | Never |
| Key escrow verification | Quarterly | Confirm custodians can retrieve and decrypt with the private key | [TO BE COMPLETED]{custom-style="Blank"} | Never |
| Full DR simulation | Annually | Rebuild on separate hardware from backups only | [TO BE COMPLETED]{custom-style="Blank"} | Never |
| Document review | Six-monthly | Verify every command, path and contact | [TO BE COMPLETED]{custom-style="Blank"} | — |

The quarterly restore drill is the highest priority: it is the only way to replace the estimates in §5 with real figures, and the only way to prove the backups are restorable at all.

## Maintenance triggers

Review and update this document whenever any of the following occurs:

- The host, its address, or the SSH port changes
- The database moves to a different container or host
- Backup destination, schedule, retention or encryption key changes
- The deployment mechanism or image registry changes
- TLS certificates are renewed or the provider changes
- Any DR team member joins or leaves
- Any incident occurs that this document did not cover correctly

## Daily backup monitoring

Confirm the backup succeeded each morning:

```
tail -20 /home/vramani/backup_scripts/logs/nexgen.e-meril.in_$(date +%Y%m%d).log
```

Expect a final line reporting the encrypted database and media sizes. Investigate immediately if the job did not run, the sizes drop sharply, or the log contains `ERROR`.

Automated alerting on backup failure is **not** configured. Owner to implement: [TO BE COMPLETED]{custom-style="Blank"}

---

# Appendix A — Command Reference

All commands assume `root` on `mldcs033` unless stated. **This host uses podman, not Docker** — `docker` is not installed.

## A.1 Health checks

```
# Application health, as nginx sees it (expect 200)
curl -s -o /dev/null -w '%{http_code}\n' --max-time 10 \
  -H 'Host: nexgen.e-meril.in' -H 'X-Forwarded-Proto: https' \
  http://localhost:8020/

# Public endpoint
curl -I https://nexgen.e-meril.in

# Built-in wrapper
sudo /usr/local/bin/nexgen-deploy health
```

## A.2 Container operations

```
podman ps -a                                  # all containers
podman logs --tail 100 django_app             # application log
podman logs --tail 100 -f nexgen_worker       # follow worker log
podman restart django_app nexgen_worker       # restart app + worker
podman stats --no-stream                      # resource usage

cd /home/vramani/nexgen.e-meril.in
podman-compose -f docker-compose.registry.yml up -d     # start stack
podman-compose -f docker-compose.registry.yml down      # stop stack
```

## A.3 Database — identify, inspect, verify

**Always confirm you are on the right cluster before any destructive operation.**

```
# Identifier of the cluster the APPLICATION uses (authoritative)
cd /home/vramani/nexgen.e-meril.in
export PGPASSWORD=$(grep -E '^POSTGRES_PASSWORD=' .env | tail -1 | cut -d= -f2-)
psql -h localhost -p 5432 -U nexgen_user -d nexgen \
     -tAc 'select system_identifier from pg_control_system();'

# Identifier of the container you are about to act on — these MUST match
podman exec metabase-db psql -U nexgen_user -d nexgen \
     -tAc 'select system_identifier from pg_control_system();'
```

Reference values at the time of writing:

| Cluster | `system_identifier` | Status |
|:-----------------------|:---------------------|:--------------------|
| `metabase-db` (host :5432) | `7543696264988049441` | **Live production** |
| `postgres_db` (host :15433) | `7663846303070507037` | Stale — do not use |

```
# Size, version and basic sanity
podman exec metabase-db psql -U nexgen_user -d nexgen -tAc \
  "select pg_size_pretty(pg_database_size('nexgen'));"          # expect ~7010 MB
podman exec metabase-db psql -U nexgen_user -d nexgen -tAc 'show server_version;'
podman exec metabase-db psql -U nexgen_user -d nexgen -tAc 'select count(*) from auth_user;'
podman exec metabase-db psql -U nexgen_user -d nexgen -tAc \
  'select max(action_time) from django_admin_log;'

# List databases in the shared container
podman exec metabase-db psql -U nexgen_user -d nexgen -c '\l'

# Active connections
podman exec metabase-db psql -U nexgen_user -d nexgen -tAc \
  "select count(*) from pg_stat_activity where datname='nexgen';"
```

## A.4 Django management commands

```
podman exec django_app python manage.py showmigrations | grep -v '\[X\]'
podman exec django_app python manage.py migrate
podman exec django_app python manage.py collectstatic --noinput --clear
podman exec django_app python manage.py check --deploy
podman exec -it django_app python manage.py shell
```

## A.5 Deploy and rollback

Deployment is performed by a restricted root wrapper. It is the only root command CI may run on this host.

```
sudo /usr/local/bin/nexgen-deploy current-tag      # which image is live
sudo /usr/local/bin/nexgen-deploy pull <sha>       # fetch an image
sudo /usr/local/bin/nexgen-deploy rehearse <sha>   # migration dry-run on a scratch DB
sudo /usr/local/bin/nexgen-deploy restart <sha>    # switch to that image
sudo /usr/local/bin/nexgen-deploy health           # expect 200
sudo /usr/local/bin/nexgen-deploy logs             # last 60 app log lines
```

**To roll back**, restart with the previously known-good commit SHA:

```
sudo /usr/local/bin/nexgen-deploy restart <previous-sha>
sudo /usr/local/bin/nexgen-deploy health
```

Automated deploys already roll back on their own if the health check does not pass within 180 seconds.

## A.6 Backup and restore

```
# Run a backup manually (the nightly job is 22:00 IST from root's crontab)
/home/vramani/backup_scripts/nexgen.e-meril.in.sh

# Today's log
tail -30 /home/vramani/backup_scripts/logs/nexgen.e-meril.in_$(date +%Y%m%d).log

# What is held locally and remotely
ls -la /data1/backups/nexgen.e-meril.in/
ssh -i /root/.ssh/id_ed25519 deployer@10.10.160.84 ls -la /home/deployer/nexgen-backups/

# Verify a backup set
cd /data1/backups/nexgen.e-meril.in/<date> && sha256sum -c SHA256SUMS && cat MANIFEST.txt

# Decrypt (requires the escrowed PRIVATE key — not held on this host)
gpg --import nexgen-backup-PRIVATE.asc
gpg --decrypt nexgen_db_<date>.dump.gpg    > nexgen.dump
gpg --decrypt nexgen_media_<date>.tar.gz.gpg | tar -xzf - -C <target-dir>

# Inspect a dump without restoring it
pg_restore -l nexgen.dump | head -40
```

## A.7 nginx and TLS

```
nginx -t                                   # validate configuration
systemctl reload nginx                     # apply without dropping connections
systemctl status nginx
tail -50 /var/log/nginx/error.log

openssl x509 -in /etc/nginx/ssl/fullchain.crt -noout -subject -issuer -enddate
echo | openssl s_client -connect nexgen.e-meril.in:443 \
       -servername nexgen.e-meril.in 2>/dev/null | openssl x509 -noout -enddate
```

## A.8 Host diagnostics

```
df -h / /data /data1
free -h
uptime
systemctl status nginx cron
ss -tlnp | grep -E ':(443|8020|5432|6380|7722)'
journalctl -u nginx --since '1 hour ago'
podman logs --since 1h django_app | grep -iE 'error|exception|traceback'
```

## A.9 Log locations

| Log | Location |
|:------------------|:----------------------------------------------------------|
| Application | `podman logs django_app` (journald — not a file) |
| Worker | `podman logs nexgen_worker` |
| VAT pipeline | `/home/vramani/nexgen.e-meril.in/logs/vat_pipeline.log` |
| nginx access/error | `/var/log/nginx/access.log`, `/var/log/nginx/error.log` |
| Backup | `/home/vramani/backup_scripts/logs/nexgen.e-meril.in_YYYYMMDD.log` |

---

# Appendix B — System Inventory

## B.1 Host

| Attribute | Value |
|:-----------------|:-----------------------------------|
| Hostname | `mldcs033` |
| IP address | 10.120.130.31 |
| OS | Ubuntu 24.04.3 LTS (kernel 6.8.0-90) |
| CPU / RAM | 4 vCPU / 47 GB |
| SSH port | 7722 |
| Container engine | podman 4.9.3 (rootful), podman-compose 1.0.6 |
| Storage | `/` 193 GB (94% used) · `/data` 492 GB · `/data1` 195 GB |

## B.2 Application

| Attribute | Value |
|:-----------------|:-----------------------------------------------|
| Application directory | `/home/vramani/nexgen.e-meril.in` |
| Git repository | `https://git.e-meril.in/nexgen-it/nexgen.e-meril.in.git` |
| Compose project | `nexgene-merilin` |
| Compose file (live) | `docker-compose.registry.yml` |
| Image | `registry-gitlab.e-meril.in/nexgen-it/nexgen.e-meril.in/app` |
| Deployed tag | `eac9ae38e03026c8b7923dac71170290a5a464ea` |
| Image digest | `1799197449698c728c82a8c486e903e8df9074fc7613e40e644699ed08dff617` |
| Image size | 2.02 GB |
| Framework | Django 5.1.4 · Python 3.13 · Daphne (ASGI) |
| Deploy wrapper | `/usr/local/bin/nexgen-deploy` (sudoers: `/etc/sudoers.d/nexgen-deploy`) |

## B.3 Storage volumes

| Volume | Mountpoint | Size |
|:-------------------------------------|:--------------------------------------------------------------|:------|
| `onemeril-dashboard_metabase_db_data` | `/var/lib/containers/storage/volumes/onemeril-dashboard_metabase_db_data/_data` | 7.2 GB |
| `nexgene-merilin_static_volume` | `/var/lib/containers/storage/volumes/nexgene-merilin_static_volume/_data` | 26 MB |
| `nexgene-merilin_redis_data` | `/var/lib/containers/storage/volumes/nexgene-merilin_redis_data/_data` | 6.6 MB |
| media (bind mount) | `/home/vramani/nexgen.e-meril.in/media` | 1.9 GB |

## B.4 Key file paths

| Purpose | Path |
|:--------------------------|:----------------------------------------------------|
| Application root | `/home/vramani/nexgen.e-meril.in` |
| Configuration (secrets) | `/home/vramani/nexgen.e-meril.in/.env` |
| User uploads | `/home/vramani/nexgen.e-meril.in/media` |
| Backup script | `/home/vramani/backup_scripts/nexgen.e-meril.in.sh` |
| Backup logs | `/home/vramani/backup_scripts/logs/` |
| Local backup staging | `/data1/backups/nexgen.e-meril.in/` |
| Backup public key | `/etc/nexgen-backup/nexgen-backup-pub.asc` |
| nginx vhost | `/etc/nginx/sites-available/nexgen.e-meril.in` |
| TLS certificate / key | `/etc/nginx/ssl/fullchain.crt` · `/etc/nginx/ssl/domain.key` |
| Deploy wrapper | `/usr/local/bin/nexgen-deploy` |
| Deploy SSH key (backups) | `/root/.ssh/id_ed25519` |

## B.5 Configuration keys in `.env`

Names only — values are secret and must never be recorded in this document.

`POSTGRES_DB` · `POSTGRES_USER` · `POSTGRES_PASSWORD` · `DB_HOST` · `DB_PORT` · `SECRET_KEY` · `DEBUG` · `DJANGO_DEBUG` · `DJANGO_ALLOWED_HOSTS` · `DJANGO_SETTINGS_MODULE` · `APP_TAG` · `SITE_URL` · `ZOHO_CLIENT_ID` · `ZOHO_CLIENT_SECRET` · `OPENAI_API_KEY` · `X_AI_API` · `REDIS_URL` · `REDIS_PASSWORD` · `EMAIL_BACKEND` · `EMAIL_HOST` · `EMAIL_PORT` · `EMAIL_USE_TLS` · `EMAIL_USE_SSL` · `EMAIL_HOST_USER` · `EMAIL_HOST_PASSWORD` · `DEFAULT_FROM_EMAIL` · `AI_AGENT_MYSQL_*` · `REAL_ESTATE_API_*` · `WAREHOUSE_*` · `PROCTORSHIP_*` · `E2C_SHIPMENT_CACHE_SECONDS`

## B.6 Scheduled jobs (root crontab)

| Schedule | Job |
|:---------|:--------------------------------------------------|
| `0 22 * * *` | `/home/vramani/backup_scripts/nexgen.e-meril.in.sh` |
| `0 2 * * *` | `chatgpt.e-meril.in.sh` (other service) |
| `30 2 * * *` | `dashboard.e-meril.in.sh` (other service) |
| `0 3 * * *` | `projects.e-meril.in.sh` (other service) |
| `0 4 * * *` | `jenkins.e-meril.in.sh` (other service) |
| `0 * * * *` | Matomo archiving (other service) |

---

# Appendix C — Approval

This document is not in force until approved.

| Role | Name | Signature | Date |
|:--------------------------|:-------|:----------|:-----|
| Prepared by | [TO BE COMPLETED]{custom-style="Blank"} | | |
| Reviewed by (IT Infrastructure) | [TO BE COMPLETED]{custom-style="Blank"} | | |
| Reviewed by (Information Security) | [TO BE COMPLETED]{custom-style="Blank"} | | |
| Approved by (IT Head) | [TO BE COMPLETED]{custom-style="Blank"} | | |
| Approved by (Business Owner) | [TO BE COMPLETED]{custom-style="Blank"} | | |

**Before approval, confirm all of the following:**

- Every **[TO BE COMPLETED]{custom-style="Blank"}** field has been filled in.
- The GPG private key is in escrow, held by two custodians, and a test decryption has succeeded.
- `.env` is escrowed (G-02).
- A database restore drill has been completed and §5 updated with measured times (G-09).
- The remediation register (§10) has an owner and a target date against every open item.
