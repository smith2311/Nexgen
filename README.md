<div align="center">

<img src="https://readme-typing-svg.demolab.com?font=JetBrains+Mono&weight=800&size=42&duration=2600&pause=900&color=6366F1&center=true&vCenter=true&width=940&height=80&lines=NEXGEN+%C2%B7+e-MERIL;23+modules.+One+login.;Scan.+Reconcile.+Ship." alt="NEXGEN · e-MERIL — Scan. Reconcile. Ship." />

<br/>

<img src="https://img.shields.io/badge/Django-5.1.4-6366F1?style=for-the-badge&labelColor=0B0F19&logo=django&logoColor=white" alt="Django 5.1.4" />
<img src="https://img.shields.io/badge/Python-3.13-10B981?style=for-the-badge&labelColor=0B0F19&logo=python&logoColor=white" alt="Python 3.13" />
<img src="https://img.shields.io/badge/PostgreSQL-default-F59E0B?style=for-the-badge&labelColor=0B0F19&logo=postgresql&logoColor=white" alt="PostgreSQL" />
<img src="https://img.shields.io/badge/Modules-23-EF4444?style=for-the-badge&labelColor=0B0F19" alt="23 modules" />

</div>

```
╔══════════════════════════════════════════════════════════════════════╗
║  N E X G E N                                     meril · operations  ║
╠══════════════════════════════════════════════════════════════════════╣
║                                                                      ║
║    ┌────────────┐  ┌────────────┐  ┌────────────┐  ┌────────────┐    ║
║    │ LOGISTICS  │  │  FINANCE   │  │  SOURCING  │  │   PEOPLE   │    ║
║    │   9 apps   │  │   6 apps   │  │   4 apps   │  │   4 apps   │    ║
║    └─────┬──────┘  └─────┬──────┘  └─────┬──────┘  └─────┬──────┘    ║
║          └───────────────┴───────┬───────┴───────────────┘           ║
║                                  ▼                                   ║
║              one portal · one login · one bell · one image           ║
╚══════════════════════════════════════════════════════════════════════╝
```

<table>
<tr>
<td width="50%" valign="top">

**`01`** &nbsp;[What it is](#what)<br/>
**`02`** &nbsp;[Why it exists](#why)<br/>
**`03`** &nbsp;[Module suite](#modules)<br/>
**`04`** &nbsp;[Tech stack](#stack)

</td>
<td width="50%" valign="top">

**`05`** &nbsp;[Architecture](#architecture)<br/>
**`06`** &nbsp;[Deployment & naming](#deploy)<br/>
**`07`** &nbsp;[What you can do](#capabilities)<br/>
**`08`** &nbsp;[Roadmap](#roadmap)

</td>
</tr>
</table>

---

<a id="what"></a>
## ✦ What it is

**NexGen is Meril's internal operations portal.** One Django project hosts a shared sign-in, dashboard, notification bell and feedback inbox, and mounts 23 business modules beside them: warehouse scanning, consignment stock, GST and VAT reconciliation, vendor sourcing, approvals, travel, translation. Each module owns its tables, routes, role rules, imports and exports. The sidebar only points the way. Every view checks access on the server.

---

<a id="why"></a>
## ✦ Why it exists

| Before | With NexGen |
| --- | --- |
| Workbooks mailed between teams, edited in place, totals disputed | Upload, preview, confirm. The original row is kept beside the normalized columns |
| A separate warehouse console per business unit | Meril-V: one scanner, entity settings drive the barcode rules |
| GSTR-1, E-Invoice and E-Way Bill compared by hand before filing | Three-way match; every document classified with a stated reason |
| FX rate looked up per invoice, per person | Historical rate cached per invoice date and currency |
| Vendors chosen from memory and email threads | RFI → bids → side-by-side compare → award, with the decision on record |
| Approvals chased over email: visa, EPCG, rework | Named gates, routing frozen at submission, every action logged |
| One password per tool | Zoho SSO, one bell that shows only modules you can open |
| Deploys by hand, rollback by hope | Push to `staging` → smoke-tested image → manual deploy, automatic rollback |

---

<a id="modules"></a>
## ✦ Module suite

### 🔎 01 · Product Scanning
**Field stock audits of GS1-serialized product at hospitals.**

A salesperson picks a hospital and scans into a session; the parser pulls GTIN, batch, serial and expiry. Warehouse reviews sessions, flags exceptions, and handles expiry reports and hospital-to-hospital transfers.

```
HOSPITAL ──▶ SCAN GS1 ──▶ SESSION ──▶ REVIEW ──▶ TRANSFER │ EXPIRY
```

> Also hosts the platform-wide feedback portal at `/feedback/`.

### 🏥 02 · MeriTrack
**Consigned inventory at hospitals, from scan to SAP posting.**

Reps scan against a hospital; managers watch stock, expiry alerts, orders and usage. Reconciliation compares expected with counted stock and exports discrepancies.

```
SCAN ──▶ CONSIGNED STOCK ──▶ USAGE │ ORDER ──▶ RECONCILE ──▶ SAP POST
```

### 🚚 03 · 3PL Consignment
**Stock held at third-party consignees: usage, returns, ageing.**

Import a shipment file or key lines by hand, map consignees to salespeople, then record surgery consumption or returns. Ageing and monthly reports drive reminders.

```
IMPORT ──▶ CONSIGNEE ──▶ CONSUME │ RETURN ──▶ AGEING ──▶ REMIND
```

> Edits to submitted consumption, returns or delivery notes are audited; only `3PL Consignment Admin` can amend history.

### 🏭 04 · Meril-V
**Warehouse validation and outbound scanning across every Meril entity.**

Validator checks imported stock against serial, batch and material. Outbound imports delivery lines, scans packed product, tracks exceptions and exports invoice results. One codebase replaces several legacy consoles.

```
DUMP ──▶ VALIDATE ──▶ SCAN ──▶ EXCEPTIONS ──▶ FINISH ──▶ EXPORT
```

> **Branch transfer** runs end to end: `PLAN ─▶ ALLOCATE ─▶ BT SCAN ─▶ INBOUND`.
> Barcode extractor, ZVA05 assignment, invoice consolidation and live monitoring sit alongside.

### 📋 05 · Warehouse Inspection
**Checkpoint inspections with photos, tickets and accountability.**

Admins define buildings, floors, conditions and checkpoints. Inspectors submit with photos; failures become tickets; a daily summary mails the owners.

```
CHECKPOINT ──▶ INSPECT + PHOTO ──▶ TICKET ──▶ DAILY SUMMARY
```

### 🔧 06 · Material Rework
**Rework batches routed through approval and a warehouse–production round trip.**

A routing rule picks the gates for each requester and rework type, and the chain is frozen on the batch. Warehouse releases, Production reworks, Warehouse receives.

```
UPLOAD ──▶ OM ──▶ PPIC ──▶ PRODUCTION ──▶ WAREHOUSE ⇄ REWORK
```

> An unmatched rule falls back to OM → PPIC → Production. Review is never silently skipped.

### 📈 07 · Logistics Performance
**Delivery performance against courier, zone, mode and plant.**

Masters and domestic sales data come in through preview-and-confirm imports; the dashboard turns them into KPIs and charts.

```
MASTERS ──▶ UPLOAD ──▶ PREVIEW ──▶ CONFIRM ──▶ KPIs
```

### 🌐 08 · Subsidiary Logistics
**Logistics cost as a share of subsidiary sales.**

Import CHA, outbound and warehouse cost per period. Ratios are derived on read, so a corrected cost moves the dashboard at once.

```
WORKBOOK ──▶ PREVIEW ──▶ GRID ──▶ LOG COST % │ OVERALL %
```

### 🚢 09 · Export E2E
**Every export order line from allocation to delivery.**

Four source files build one immutable run: PFI, invoice, AWB, transit, delivery, with owner and turnaround at each step. A manual tracker can be checked against it.

```
4 FILES ──▶ GENERATE ──▶ RUN ──▶ DRILL-DOWN ──▶ BASELINE CHECK
```

> A live shipment tab reads Merigate directly and can feed the fourth input.

### ⚖️ 10 · GST Reconciliation
**Three-way check of GSTR-1, E-Invoice and E-Way Bill before filing.**

Each document is classified by presence, taxable-value gap, health, segment and reason. Monthly runs are saved and reviewed; scope is per vertical.

```
GSTR-1    ─┐
E-INVOICE ─┼─▶ MATCH ──▶ CLASSIFY ──▶ REVIEW ──▶ FILE
E-WAY     ─┘
```

> Pin a classification, rerun the rules, restore a deleted record. Every edit leaves a revision.

### 🌍 11 · VAT Reconciliation
**Foreign VAT invoices: extracted, rated, converted, communicated.**

Upload an invoice; OCR pulls the fields, country masters supply the rate, FX converts, and the CHA email is drafted from the result.

```
INVOICE ──▶ OCR ──▶ RATE + FX ──▶ CALCULATE ──▶ CHA MAIL
```

### 🧾 12 · Billing Dashboard
**Export billing by period, region, line of business and sold-to party.**

Upload the billing workbook; rows are normalized and enriched from masters, then sliced on the dashboard or exported.

```
WORKBOOK ──▶ NORMALIZE ──▶ ENRICH ──▶ DASHBOARD ──▶ XLSX
```

### 💸 13 · Payment Tracker
**Vendor and service bills, paid and pending, in INR.**

The parser finds the header, dates, amounts and status in an uploaded workbook and converts each bill at its own invoice-date rate.

```
BILLS ──▶ PARSE ──▶ FX @ INVOICE DATE ──▶ INR PAID │ PENDING
```

> Requested date and effective published rate date are stored separately, so weekends and holidays resolve correctly.

### ⚙️ 14 · EPCG License
**Export Promotion Capital Goods requests through to the license registers.**

Production raises Part A; the named HOD decides; Purchase, Import and GST each take their step. Part I, II and III registers export to Excel.

```
PART A ──▶ HOD ──▶ PURCHASE ──▶ IMPORT ──▶ GST ──▶ REGISTERS
```

### 🏢 15 · Real Estate
**Property portfolio, rent payments and lease documents.**

Maintain the master, record or import payments, attach leases and invoices, and read the portfolio dashboard.

```
MASTER ──▶ PAYMENTS ──▶ ATTACH ──▶ PORTFOLIO
```

> Attachments are served only through permission-checked views, never from `/media/`.

### 🤝 16 · VendorLink
**The 3PL vendor lifecycle: discover, register, bid, award, score.**

Vendors self-register with OTP and captcha; admins approve them into the master. Internal users raise RFIs, compare bids, award, and record KPIs and scorecards for the next decision.

```
REGISTER ──▶ APPROVE ──▶ RFI ──▶ BIDS ──▶ COMPARE ──▶ AWARD ──▶ SCORE
```

> **Phase 2:** enquiry chat, Zoom meetings, departmental POCs, AI vendor discovery, Meril GPT.
> The **Geo Command Centre** maps coverage by geography and capability.

### 📝 17 · PR Tracker
**Purchase requisitions from assignment to closure.**

An admin assigns a PR; the assignee fills vendors, PO, amount and GRN. Overdue work surfaces on the dashboard.

```
ASSIGN ──▶ FILL ──▶ PO ──▶ GRN ──▶ CLOSE
```

> Ageing freezes at `closed_at`.

### 🛒 18 · Global Service Procurement
**Domestic and subsidiary purchase registers, plus leases.**

Enter or upload purchase rows, confirm or cancel previews, download skipped-row reports, filter the grids.

```
UPLOAD ──▶ PREVIEW ──▶ REGISTER ──▶ DASHBOARD
```

### 🥫 19 · Grocery Stock
**Document-led grocery inventory with ledger and valuation.**

Receipts add stock, issues consume it, adjustments correct it. Stock, batches, ledger and valuation are read-only views of posted documents.

```
RECEIPT ──▶ STOCK ◀── ISSUE │ ADJUST
              │
              └──▶ LEDGER ──▶ VALUATION ──▶ CONSUMPTION
```

### 🩺 20 · Proctorship
**Clinical proctors matched to requests, offered, and followed up.**

A requester submits a case; the team ranks candidates and routes it through decision and offer. Follow-ups and PDFs preserve the outcome.

```
REQUEST ──▶ RANK ──▶ DECIDE ──▶ OFFER ──▶ FOLLOW-UP
```

> Proctors update availability and answer offers through a private token link. They need no portal account.

### 🛂 21 · Visa Management
**Employee visa support letters, approved and issued.**

The applicant files travel and passport details; the HOD approves; the visa desk issues a jurisdiction-specific letter.

```
APPLY ──▶ HOD ──▶ VISA DESK ──▶ LETTER ──▶ ISSUED     ref VISA/<year>/<seq>
```

### 🤖 22 · AI Sales Agent
**Supervised view of sales agents, their runs, leads and conversations.**

Operators inspect an agent and its runs, browse hospital accounts, and read the conversation history.

```
AGENT ──▶ RUN ──▶ HOSPITAL LEADS ──▶ CONVERSATIONS
```

> Uses a dedicated MySQL database when `AI_AGENT_MYSQL_HOST` is set; PostgreSQL otherwise.

### 🎙️ 23 · LiveTranslate
**Live speech transcription and translation, self-hosted.**

Audio streams over a WebSocket, local Whisper transcribes, a self-hosted Ollama model translates. Sessions and glossary are private to each user.

```
MIC ──▶ /ws/rs2t/ ──▶ WHISPER ──▶ OLLAMA ──▶ SESSION
```

> No per-chunk calls to an external API.

---

<a id="stack"></a>
## ✦ Tech stack

<table>
<tr>
<th align="center">Application</th>
<th align="center">Data & Jobs</th>
<th align="center">Processing</th>
<th align="center">Delivery</th>
</tr>
<tr>
<td align="center" valign="top">
<img src="https://img.shields.io/badge/Python-3.13-6366F1?style=for-the-badge&labelColor=0B0F19&logo=python&logoColor=white" /><br/>
<img src="https://img.shields.io/badge/Django-5.1-6366F1?style=for-the-badge&labelColor=0B0F19&logo=django&logoColor=white" /><br/>
<img src="https://img.shields.io/badge/DRF-3.14-6366F1?style=for-the-badge&labelColor=0B0F19" /><br/>
<img src="https://img.shields.io/badge/Daphne-Channels-6366F1?style=for-the-badge&labelColor=0B0F19" /><br/>
<sub>ASGI on :8020 · HTTP and WebSocket</sub>
</td>
<td align="center" valign="top">
<img src="https://img.shields.io/badge/PostgreSQL-default-10B981?style=for-the-badge&labelColor=0B0F19&logo=postgresql&logoColor=white" /><br/>
<img src="https://img.shields.io/badge/MySQL-optional-10B981?style=for-the-badge&labelColor=0B0F19&logo=mysql&logoColor=white" /><br/>
<img src="https://img.shields.io/badge/Redis-7.2-10B981?style=for-the-badge&labelColor=0B0F19&logo=redis&logoColor=white" /><br/>
<img src="https://img.shields.io/badge/Celery-5.5-10B981?style=for-the-badge&labelColor=0B0F19&logo=celery&logoColor=white" /><br/>
<sub>queue + cache · thread fallback when Redis is off</sub>
</td>
<td align="center" valign="top">
<img src="https://img.shields.io/badge/pandas-openpyxl-F59E0B?style=for-the-badge&labelColor=0B0F19&logo=pandas&logoColor=white" /><br/>
<img src="https://img.shields.io/badge/faster--whisper-local-F59E0B?style=for-the-badge&labelColor=0B0F19" /><br/>
<img src="https://img.shields.io/badge/Ollama-self--hosted-F59E0B?style=for-the-badge&labelColor=0B0F19&logo=ollama&logoColor=white" /><br/>
<img src="https://img.shields.io/badge/ReportLab-PDF-F59E0B?style=for-the-badge&labelColor=0B0F19" /><br/>
<sub>workbook imports · speech · PDF output</sub>
</td>
<td align="center" valign="top">
<img src="https://img.shields.io/badge/Podman-compose-EF4444?style=for-the-badge&labelColor=0B0F19&logo=podman&logoColor=white" /><br/>
<img src="https://img.shields.io/badge/GitLab-CI-EF4444?style=for-the-badge&labelColor=0B0F19&logo=gitlab&logoColor=white" /><br/>
<img src="https://img.shields.io/badge/SonarQube-report-EF4444?style=for-the-badge&labelColor=0B0F19&logo=sonarqube&logoColor=white" /><br/>
<img src="https://img.shields.io/badge/Zoho-SSO-EF4444?style=for-the-badge&labelColor=0B0F19&logo=zoho&logoColor=white" /><br/>
<sub>one image · SHA-tagged · rollback built in</sub>
</td>
</tr>
</table>

---

<a id="architecture"></a>
## ✦ Architecture

```
 ┌───────────────────────────── BROWSER ─────────────────────────────┐
 │        pages  ·  JSON APIs  ·  file downloads  ·  /ws/rs2t/       │
 └─────────────────────────────────┬─────────────────────────────────┘
                                   ▼
 ┌──────────────────── DAPHNE · ASGI · :8020 ────────────────────────┐
 │   HTTP ──▶ Django                    WS ──▶ Channels (in-memory)  │
 └──────────┬───────────────────────────────────────────┬────────────┘
            ▼                                           ▼
  core/urls ──▶ <module>/urls ──▶ view          rs2t consumer
            │                                   faster-whisper ──▶ Ollama
            ▼
  access.py · roles.py · rbac.py  ◀────  Zoho SSO identity + Django groups
            │
            ▼
  services/ ──▶ ORM ──┬──▶ PostgreSQL ........ every module
            │         └──▶ MySQL ............. AI Sales Agent, when configured
            │
            ├──▶ media/private/ ──▶ guarded download views only
            │
            ▼
  core.background.dispatch ──┬──▶ Redis :6380 ──▶ Celery worker
                             └──▶ thread in django_app   (Redis or worker absent)
```

---

<a id="deploy"></a>
## ✦ Deployment, registry & naming

<div align="center">

<code>registry-gitlab.e-meril.in / nexgen-it / nexgen.e-meril.in / app : &lt;tag&gt;</code>
<br/><br/>
<code>push ─▶ check ─▶ smoke ─▶ build ─▶ promote ─▶ deploy (manual)</code>

</div>

<br/>

| Tag | Meaning |
| --- | --- |
| `<commit-sha>` | The artifact. Built once from `staging`, smoke-tested, never rebuilt |
| `staging` | Moves to the latest staging build |
| `vX.Y.Z` | A readable name for an already-verified SHA, made by pushing a git tag |
| `latest` | Moves with each version tag |

| Thing | Convention |
| --- | --- |
| Containers | `django_app` (web, `:8020`) · `nexgen_worker` (Celery) · `nexgen_redis` (`127.0.0.1:6380`) |
| Compose files | `docker-compose.yml` builds and bind-mounts the source; `docker-compose.registry.yml` pulls an image. Same project, same container names. Run one at a time |
| Apps | `snake_case` package, own URL prefix: `merilv` → `/meril-v/`, `export_e2c` → `/e2e/` |
| Roles | Django groups per module: `<Module>-Admin`, `<Module>-Members`, or named tiers such as `MR PPIC` |
| Tests | `<app>/tests_<topic>.py`, run inside the container |

```bash
# ship: every change enters through staging
git push origin <branch>:staging

# name a release (aliases the smoke-verified SHA, moves :latest)
git tag v5.3.0 && git push origin v5.3.0

# production, registry mode
podman login registry-gitlab.e-meril.in
APP_TAG=v5.3.0 podman-compose -f docker-compose.registry.yml pull
APP_TAG=v5.3.0 podman-compose -f docker-compose.registry.yml up -d

# local, build mode
podman-compose up -d --build

# what is live, and how to go back
sudo /usr/local/bin/nexgen-deploy current-tag
sudo /usr/local/bin/nexgen-deploy restart <previous-sha>
sudo /usr/local/bin/nexgen-deploy health
```

> On start the web container heals squashed migrations, migrates, seeds agents, collects static, then starts Daphne. A deploy that is not healthy within 180 s restores the previous tag on its own.

---

<a id="capabilities"></a>
## ✦ What you can do

<table>
<tr>
<th align="center">🏭 Warehouse & Logistics</th>
<th align="center">⚖️ Finance & Compliance</th>
<th align="center">🤝 Sourcing & People</th>
</tr>
<tr>
<td valign="top">
<ul>
<li>Scan GS1 product into hospital sessions</li>
<li>Validate stock by serial, batch and material</li>
<li>Pack, scan and close outbound deliveries</li>
<li>Plan, pack and receive branch transfers</li>
<li>Track consigned and 3PL stock, usage, ageing</li>
<li>Route rework through OM, PPIC, Production</li>
<li>Inspect warehouses with photos and tickets</li>
<li>Follow an export order line to delivery</li>
<li>Measure courier performance and cost % of sales</li>
</ul>
</td>
<td valign="top">
<ul>
<li>Match GSTR-1, E-Invoice and E-Way Bill</li>
<li>Pin a classification and rerun the rules</li>
<li>Extract and rate foreign VAT invoices</li>
<li>Slice export billing by region and LOB</li>
<li>Convert bills to INR at the invoice-date rate</li>
<li>Run an EPCG request to the Part I–III registers</li>
<li>Track property payments and lease documents</li>
</ul>
</td>
<td valign="top">
<ul>
<li>Register, approve and map 3PL vendors</li>
<li>Raise an RFI, compare bids, award, score</li>
<li>Chat with vendors on an enquiry</li>
<li>Track a PR from assignment to GRN</li>
<li>Keep domestic and subsidiary purchase registers</li>
<li>Post grocery receipts, issues, adjustments</li>
<li>Match proctors to clinical requests</li>
<li>Issue visa support letters</li>
<li>Translate speech live, on our own servers</li>
</ul>
</td>
</tr>
</table>

---

<a id="roadmap"></a>
## ✦ Roadmap

```
  ● shipped        ◐ in progress        ○ planned

  ●──── Shared portal · Zoho SSO · notification bell · feedback inbox
  │
  ●──── 23 modules mounted under one ASGI app
  │
  ●──── CI/CD: staging → smoke → SHA image → fast-forward main → manual deploy
  │
  ●──── Automatic rollback when a deploy is unhealthy
  │
  ●──── Redis + Celery worker, thread fallback when either is absent
  │
  ●──── VendorLink Phase 2: chat · Zoom · POCs · AI discovery · Meril GPT
  │
  ◐──── Revenue Reconciliation: Sales Register ↔ General Ledger ↔ Trial Balance
  │
  ◐──── Code-quality backlog worked down (flake8 · isort · bandit)
  │
  ○──── Code-quality and Sonar checks become blocking
  │
  ○──── Deploy downgrade guard: refuse a commit older than the one running
```

---

<div align="center">

<code>━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━</code><br/>
<code>N E X G E N  ·  e - M E R I L</code><br/>
<code>one portal for Meril operations</code><br/>
<code>maintained by Smith Kansara · NexGen IT</code><br/>
<code>━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━</code>

</div>
