# Export E2E — order-to-delivery dashboard

Upload four files, press **Generate**, and see where every export order line and every shipment
stands: allocation → PFI → invoice → dispatch → AWB → delivery, with status, owner and turnaround
times. It is the Django port of the ASP.NET *Export E2E Orders* pages and `SQL Query 18`,
extended with the September 2026 requirements.

* Mounted at **`/e2e/`**, with a sidebar link and landing tile for anyone in an E2E group. The old
  `/e2c/…` addresses redirect to the same page under `/e2e/`.
* Assumptions and open questions: **[ASSUMPTIONS.md](ASSUMPTIONS.md)**.
* Requirement → feature status: **[CHECKLIST.md](CHECKLIST.md)**.

## How people use it

1. **Generate** (`/e2e/`). One box per file. Drop in the files and press *Generate dashboard*.
   An empty box reuses that file from the last time; a box says so, with the file's name and date.
   Reuse needs at least one file that differs from the latest dashboard's (compared by content), or a
   retry after a failed attempt, whose successfully read files are kept ("Kept from last try").
   Generating the latest dashboard's four files again is refused.
   A file that cannot be read is marked in its box. If a file is in the wrong box, the box says
   which one it belongs in.
2. **Dashboard** (`/e2e/session/<n>/`). Each Generate is stored as its own dashboard. Nothing
   changes it later, and a picker reopens any earlier one.
   * **Dashboard** (the default, and where the header's *Dashboard* link lands): one row per agreed
     status (Allocation Shared → TBM → WIP → PFI Issued → Dispatch Confirmation Pending ~ Subsidiary →
     AWB Pending → In-Transit → Shipment Delivered, plus a total), with unique orders, order / pending
     / allocated / WIP / TBM / PFI / billed value **in lakh**, owner, oldest age and % of pending.
     Nine filters: Ageing (< / > 3 months), LOB, Sub / Non-Sub, Region, Country, Order Type (the All
     Order Dump's *Sales Doc. Type*), Customer, View Type (rows by status, owner, LOB, region,
     country or customer) and Open / Closed. Ageing is measured per status: allocation steps count
     the current month's days; TBM / WIP from the order date; PFI issued from the PFI date; AWB
     pending from the invoice date; in transit from the AWB date; delivered = order → delivery.
     *Download Excel* gives two sheets: the summary as shown (with the filters applied listed under
     it) and the order lines behind it. The table uses short status names (full name on hover and in
     the export) so it fits one screen. Clicking a row opens a side panel with its orders (oldest
     first, the filters applied); an order opens its lines in place, and a line opens its journey.
   * **Pending**: what is pending on whom, in one compact tree. It starts with the
     owners (orders, lines, open qty, oldest age); each click opens the next level in place —
     owner → status and reason → customer → order → order line → the line's journey — and a
     second click closes it. Each level is loaded only when opened.
   * **Insights**: headline numbers, where the order lines and the shipments are (With Planning →
     Stock allocated → PFI issued → Invoiced · AWB pending → In transit → Delivered), status and
     owner charts, Merigate statuses, top countries and the country pivot. Click any stage or
     number to open its list.
   * **Order lines**: stage chips, then search plus Status, Owner and Country; Region, Month and
     Open/closed are under *More*. Filters apply as soon as they change and show as removable chips.
     There is also *My pending items*. Eight columns, with the furthest milestone reached shown as
     *Latest*. Click a line to see its journey and every field.
   * **Shipments**: every row of the Merigate file. Each row shows where the shipment is (the
     query's own delivered / in-transit / AWB-pending rules), the Merigate status, ETA-passed
     flags, days since dispatch, and which order lines it serves. Shipments of other verticals are
     shown as *Not in this order dump*.
   * **Export to Excel** exports the tab you are on, with its filters. Order lines export with
     every column of the old grid.
3. **Compare with the manual tracker** (from the dashboard): every line where status, owner, a
   quantity or a document differs is listed, with the inputs behind the system's answer.

Files are read **by column name, never by position**. Extra, missing or re-ordered columns never
break an upload. Every row is also stored whole as JSON, and any cell that can't be read is listed
with its Excel row number on the file's page (open it from the dashboard's file strip).

## The four files

| Box | File (as exported) | Identity column | Notes |
|-----|--------------------|-----------------|-------|
| 1 | **All Order Dump** (SAP) | Sales Document | one line per SO + material + sold-to; *Sold-to Country Name* is the Country |
| 2 | **Maximum SAP Allocation** (SAP) | Order No | header on row 2; *Sheet2* (stock list) is ignored |
| 3 | **Billing for Automation** (SAP) | Billing Doc. + Material | F5 = PFI, ZBUT = invoice (changeable in Settings) |
| 4 | **Export Shipment Master** (Merigate) | InvoiceNo | really an HTML table saved as `.xls`; rows with `IsDeleted = True` are left out |

**LOB** is the line's *Matl Grp Desc.* (All Order Dump) looked up in the **LOB Master** on the Settings page,
else **Others** — `services/lob.py`. The master was seeded from *Fetch LOB from All Dump - Matl Grp Desc.xlsx*
(59 descriptions → Suture, Mechanical Device, MESH, Biosurgicals, IUD). Uploading a new one replaces the whole
list (a description listed twice keeps its most frequent LOB) and updates every saved dashboard. The
Dashboard's LOB filter offers those LOBs plus Others.

The same file uploaded again is recognised by its SHA-256 and reused, not stored twice. Deleting a
dashboard also deletes any of its files that no other dashboard uses.

## Export Shipment (live)

The last tab, **Export Shipment** (`/e2e/shipments/`), is not part of a session: it reads Merigate's whole
register live from `ExportShipmentDataHandler.ashx`, on the Real Estate service with the same
`REAL_ESTATE_API_*` login and SID (`services/shipment_source.py`). The handler pages at a fixed 50 rows, so the
~18,000 rows are read on a background thread (25–70 s; the page shows the progress) and kept for
`E2C_SHIPMENT_CACHE_SECONDS` (default 1800). After that the last copy is still shown while a new one is read.
**Refresh** reads it again now.

Search (invoice, SO, AWB, EId, consignee, remarks), stage chips, status / vertical / country, and under
*More filters*: forwarder, airline, incoterms, currency, mode, a date range on any date, and rows Merigate
deleted (hidden by default). A row opens every field the handler sends. **Export to Excel** writes the rows
shown, filters applied, in the Export Shipment Master's 32 columns and order — upload it as box 4 on Generate.

## Roles

| Group | Can |
|-------|-----|
| `E2E-Members` | generate dashboards, view every dashboard, delete their own, run tracker checks |
| `E2E-Admin` | everything, plus: delete any dashboard, **Settings** |
| superuser | as E2E-Admin |

Every rule is enforced in the views; the UI only hides what a role cannot do. **Settings** covers
status texts and owners, owner teams (group → owner, for *My pending items*), ageing thresholds,
the PFI / invoice billing types, and the *Alternate FG Codes* reference list. Each list has an upload and a download of its current rows.

## Setup

```bash
# migrations create the tables and seed the roles, status rules, owner teams and settings
python manage.py migrate export_e2c

# optional: re-seed by hand (idempotent, never overwrites edited rules)
python manage.py setup_e2c

# generate a dashboard from files on disk (a box left out reuses the last upload)
python manage.py e2c_generate --user <username> --orders "All Order Dump.XLSX" \
    --allocation "Maximum SAP Allocation - 30.09.2026.xlsx" --billing "Billing for Automation.XLSX" \
    --shipment "Export_Shipment_Master30092026_132001.xls"

# optional: a demo dashboard that reaches every status, built through the real pipeline
python manage.py e2c_demo_data            # as user "e2c-demo"
python manage.py e2c_demo_data --purge    # remove it again
```

In this repo's containers: `podman exec django_app python manage.py …`. `django_app` runs
`migrate` on start, so a `podman restart django_app` applies new migrations and loads new code.

Generating from the September 2026 files in `media/E2C/Files` (2,239 order rows, 6,162
allocation rows, 3,470 billing rows, 579 shipments) takes about half a minute.

## Tests

```bash
# fast, SQLite in memory (migrations not replayed)
python manage.py test export_e2c --settings=core.settings_test

# against Postgres, replaying every migration (as CI does)
AI_AGENT_MYSQL_HOST= python manage.py test export_e2c
```

Locally, clear `AI_AGENT_MYSQL_HOST` so the MySQL alias isn't added. The local MySQL user cannot
create a test database.

## Code map

| Path | What |
|------|------|
| `services/sheet.py` | header-name matching, value parsing, row issues; reads .xlsx, .xls and HTML-table ".xls" |
| `services/ingest.py` | file → rows: identity check, skip rules, storage, row issues, file hash |
| `services/runs.py` | Generate: the four files → a stored dashboard (E2ERun); reuse; delete |
| `services/e2e.py` | the report: source aggregation, step conditions, TATs, stages, shipment links |
| `services/baseline.py` | comparison with the manual tracker |
| `services/workflow.py` | owner teams, re-applying rule texts |
| `services/demo.py` | the demo files, in the real layouts |
| `datasets.py` | the file specs (headers, aliases, types, storage rule) |
| `access.py` | roles |
