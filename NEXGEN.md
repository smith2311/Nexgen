# NexGen platform: personal reference

> Code-based map of this checkout, prepared 17 November 2026. This is a private working note, not a production data dump. The live configuration, database contents, enabled integrations, and individual permissions can differ by deployment. For exact behavior, follow the source files linked by path below. This file is intentionally ignored by Git.

## 1. What NexGen is

NexGen is Meril's internal operations portal. One Django project (`core`) hosts a common login, dashboard, navigation, profile, notifications, feedback, and many separately scoped business modules. Most modules have their own tables, views, URLs, templates, role rules, upload/export logic, and sometimes APIs or scheduled work. The browser enters through the shared portal and then follows a module's route; a sidebar tile is only a navigation hint, while the view's server-side permission check makes the actual access decision.

The current route configuration in `core/urls.py` mounts **23 business modules**: Product Scanning, MeriTrack, 3PL Consignment, Proctorship, AI Sales Agent, Logistics Performance, VAT Reconciliation, Warehouse Inspection, Material Rework, Billing Dashboard, Payment Tracker, Visa Management, PR Tracker, Subsidiary Logistics, Grocery Stock, Global Service Procurement, EPCG License, VendorLink, Meril-V, Real Estate, Export E2E, GST Reconciliation, and LiveTranslate (`rs2t`). `main` is the shared portal, `ui` is a component asset registry, and `core` is project infrastructure.

### Typical request path

```text
Browser -> Daphne/ASGI -> core/urls.py -> module urls.py -> view/API
                              |                 |             |
                              |                 |        permission check
                              |                 |        service + ORM
                              |                 |        template/JSON/file
                              +-> main: login, profile, dashboard, bell
```

Most data lives in the default PostgreSQL database. The AI Sales Agent models may use a dedicated MySQL database when `AI_AGENT_MYSQL_HOST` is configured; `core/db_routers.py` sends that app's ORM reads, writes, and migrations to that alias. The app falls back to PostgreSQL when the alias is absent. Some screens also fetch data from an outside system instead of owning the source data locally.

## 2. Repository map and reading order

| Place | Purpose |
| --- | --- |
| `core/settings.py`, `core/urls.py`, `core/asgi.py`, `core/celery.py`, `core/db_routers.py` | Project configuration, route mounting, HTTP/WebSocket entry, Celery setup, database routing. |
| `main/` | Sign-in, Zoho OAuth pipeline, dashboard, profile/preferences, cross-module notifications, common middleware. |
| `core/context_processors.py` | Sidebar access flags, shared logistics masters, feedback button state, Matomo module labeling. |
| `templates/`, `static/`, `ui/` | Shared layout and per-module templates/assets; `ui` supplies opt-in component CSS/JS. |
| Each app's `urls.py` | Best first stop to learn the screens and API surface. |
| Each app's `models.py` | Persistent records and business vocabulary. |
| App `access.py`, `roles.py`, `rbac.py`, decorators | Actual role and row-scope rules. Group names in the sidebar alone are insufficient. |
| App `views*.py`, `services/`, `tasks.py`, `management/commands/` | HTTP behavior, calculations/imports, background work, operator commands. |
| `docs/`, app READMEs | Deeper module and deployment guides; some older passages describe previous designs. |
| `docker-compose.yml`, `docker-compose.registry.yml`, `Dockerfile`, `.gitlab-ci.yml`, `scripts/` | Build, local/host startup, registry deploy, quality and smoke checks. |

For a specific feature, trace `core/urls.py` -> app `urls.py` -> view -> access helper -> service -> model -> template/JavaScript. This catches cases where an old document or a visible button no longer reflects the executable rule.

## 3. Common platform behavior

### Identity and access

- The portal supports a custom Zoho OAuth2 backend (`main/backends.py`) and username/email/password authentication. `main/pipeline.py` associates a pre-existing user by email so an OAuth sign-in does not create a second account and lose its Django groups. Zoho provides identity; module authorization is mainly local Django groups or module-specific assignment rows.
- `main/urls.py` owns `/`, `/register/`, `/logout/`, `/dashboard/`, `/profile/` and profile updates, plus `/oauth/` and `/rs2t/`. The login redirects to `/dashboard/`.
- `main.models.UserProfile` stores contact details, avatar, theme, language, timezone, notification preferences, and a first-login password-change flag used by vendor provisioning. `main/timezones.py` supports a device or explicitly chosen timezone.
- `core.context_processors.nav_access` computes exact-match sidebar flags for each signed-in user. Modules still enforce their own view/API permissions, often with different read/write levels and row visibility. A superuser usually has full access, but a few modules distinguish a module administrator from a platform superuser.
- `main/middleware.py` handles auth-page caching and required vendor password changes. Session, CSRF, auth, security and clickjacking middleware are also configured in `core/settings.py`.

### Shared UX and records

- `main.models.Notification` is the common navbar bell. Modules call `main.notifications.notify` with an app name, recipient users/groups/emails, text, link, and optional deduplication key. The bell shows only notifications from modules the user can currently access. The JSON endpoints are under `/notifications/api/`.
- Feedback is globally available at `/feedback/` and `/feedback/inbox/`, backed by Product Scanning's feedback implementation. Module pages can suppress the floating feedback button if it obscures their controls.
- Shared `templates/base.html` provides common navigation; Matomo is enabled only when both its setting and the request host allow it. The site-wide `ui` registry loads component assets only for views that opt in.
- Uploads go under `media/`. `core/urls.py` serves public media but refuses `media/private/` and historical `media/real_estate/` paths; protected downloads must go through a permission-checking view. WhiteNoise serves collected static assets. File safety and access rules remain module-specific.

### Runtime and external services

- The application is Django 5.1.4 on Python 3.13 per `requirements.txt` and `Dockerfile`, exposed through Daphne on port 8020 in the current Compose files. `core/asgi.py` dispatches HTTP to Django and the LiveTranslate WebSocket to Channels. The channel layer is in memory, so its state is per process.
- PostgreSQL is the default database. Current `docker-compose.yml` comments out its local database service and expects a separately reachable PostgreSQL host. An optional MySQL alias is used for AI Sales Agent. Do not infer the running database from the old root `README.md`, which describes an earlier minimal setup.
- Celery is configured with Redis broker/result URLs in settings. It is a **separate worker** (`celery -A core worker -l info`); the Compose `web` service shown here starts Daphne, not a worker. Modules with `tasks.py` need a worker or an eager/test mode for queued work to run.
- The Docker Compose startup command heals squashed migrations, migrates PostgreSQL (and configured MySQL), seeds AI agents, collects static files, and starts Daphne. The build Compose file bind-mounts the checkout; the registry Compose file runs a prebuilt image. Both are alternatives for the same app/container and port.
- `.gitlab-ci.yml` defines syntax/migration checks, report-only quality/Sonar checks, staging smoke/build/promotion, and deployment jobs. `docs/CICD_PIPELINE_GUIDE.md` has the detailed operator story; inspect the current YAML before following historical commands.
- Integrations include Zoho SSO and SMTP; optional OpenAI enrichment for GS1 parsing; local Whisper plus self-hosted Ollama for LiveTranslate; VAT OCR/extraction, translation, and FX services; external Merigate/Real Estate data for Export E2E; and module-specific SAP-style file imports/exports. Credentials come from the environment; this note intentionally contains none.

## 4. Module-by-module guide

### 4.1 Product Scanning (`product_scanning`, `/product_scanning/`)

**Purpose.** Hospital stock-audit scanning, particularly field scans of serialized/GS1 products, with expiry and transfer follow-up. This is the app behind the shared feedback portal too.

**User journey.** A salesperson chooses a hospital and scans QR/barcodes into a session. The parser extracts identifiers such as GTIN, batch, serial and expiry. The session and each scanned product are saved; a warehouse/operator reviews dashboards, session details, remarks and exceptions. Expired products can be reported; stock can move hospital-to-hospital through a transfer session and transfer detail. A salesperson has a separate dashboard. Hospital and GTIN-to-material masters support interpretation and reporting.

**Screens/data.** Scanner `/product_scanning/`, dashboard `/dashboard/`, salesperson dashboard `/sp-dashboard/`, sessions, transfers, hospital and GTIN masters, feedback, guide; a DRF API lives at `/api/`. Main records: `Hospital`, `GTINMaterialMapping`, `Batch`, `ScanningSession`, `ScannedProduct`, attachments, transfer records, expiry reports, remarks, audit/notification records, `Feedback` and `FeedbackReply`.

**Access/code.** Sidebar groups include Product Scanner, Sales, PS Salesperson and PS Warehouse; `product_scanning/rbac.py` refines actions. See `views_frontend.py`, `views.py`, `gs1_parser_openai.py`, `feedback_views.py`, and `docs/PRODUCT_SCANNING_STAKEHOLDER_GUIDE.md` for the detailed scan/transfer lifecycle.

### 4.2 MeriTrack (`meritrack`, `/meritrack/`)

**Purpose.** Consigned inventory at hospitals: record scans, manage hospital/product stock, orders, usage, expiry, transfers, and reconciliation.

**User journey.** Reps scan products against a hospital session; managers review submissions, inventory and expiry alerts, stock orders, analytics, and hospital/product masters. Transfer sessions record movements. The reconciliation area compares expected and counted inventory, records discrepancy items, and exports results. SAP posting/integration logs exist for consignment activity.

**Screens/data.** Scanner, dashboard, sessions, inventory, expiry alerts, orders, analytics, hospital master, product catalog, salesperson dashboard, reconciliation dashboard/detail/export, transfers, feedback and guide. `Hospital`, `Department`, `ProductCatalog`, `ConsignedProduct`, `ScanningSession`, `StockOrder`/items, `UsageRecord`, `TransferSession`, `ConsignmentPosting`, `SAPIntegrationLog`, `InventoryReconciliation`/items, audit and expiry records are the central models. REST routes sit under `/meritrack/api/`.

**Access/code.** MT Rep, MT Manager and MT Logistics are the visible role families; `meritrack/rbac.py` applies detailed checks. `reconciliation_service.py`, `sap_integration_service.py`, and `docs/MERITRACK_USER_GUIDE.md` explain the business operations. Historical MeriTrack links for 3PL now redirect to the separate 3PL module.

### 4.3 3PL Consignment (`threepl_consignment`, `/3pl-consignment/`)

**Purpose.** Track inventory held with third-party consignees, related delivery notes, surgery consumption, returns, lot expiry, and ageing.

**User journey.** Import a shipment file or enter lines manually; map consignees/accounts and salespeople; attach documents and delivery notes; record product usage or a stock return; then review stock, ageing, usage and monthly reports. Reminders can be generated for the responsible salespeople/managers. Changes to an existing consumption, return or delivery note are audited.

**Screens/data.** One page at the module root with a DRF action API at `/api/` for dashboard, uploads, manual entry, delivery note, account assignment, reminders, usage, documents, consumption, returns, lot expiry and reports. Core records are `Upload`, `Consignee`, `ShipmentLine`, `DeliveryNote`, `Salesperson`, `AccountSalesperson`, `Document`, `Consumption`, `LotExpiry`, `StockReturn` and `AuditLog`.

**Access/code.** `3PL Consignment` opens the module; `3PL Consignment Admin` can amend submitted history and read the audit log; superusers can administer. See `api.py`, `stock.py`, `usage.py`, `reports.py`, `reminders.py`, and `access.py`.

### 4.4 Proctorship (`proctorship`, `/proctorship/`)

**Purpose.** Coordinate clinical proctors, their availability, and requests for them, including review, offers, files, reminders, and follow-up.

**User journey.** Administrators maintain proctors, calendars, countries, hospitals, congresses, holidays and request settings. A requester drafts and submits a case; the team reviews/ranks candidates and routes the request through decision and offer stages. A proctor receives a private token link to update availability or answer an offer, without a portal account. Follow-ups and PDFs preserve the outcome.

**Screens/data.** Dashboard, request creation/my requests/detail/actions, proctor/holiday/congress imports, master settings, calendar and tokenized public offer/follow-up URLs. Models include `Proctor`, `Availability`, `Holiday`, `Congress`, `ProctorshipRequest`, `Offer`, `FollowUp`, `RequestUpdate`, `RequestFile`, `RequestDraft` and supporting masters/settings.

**Access/code.** `Proctorship admins`, `Proctorship`, and `Proctorship requesters` are distinct tiers. Requesters see their own requests (or ones naming them as clinical specialist); team and admins have broader views. Team members cannot decide their own submission; only admins see proctor contact details. Read `access.py`, `matching.py`, `scheduler.py`, `offers.py`, `emails.py`, and the split `views_*.py` files.

### 4.5 AI Sales Agent (`ai_sales_agent_dashboard`, `/ai-sales-agent/`)

**Purpose.** A supervised dashboard for sales agents, their runs, hospital leads/accounts, activity, conversations and messages.

**User journey.** An authorized operator opens the dashboard or workflow view, inspects an agent/run, browses or creates hospital accounts, and reviews lead and conversation history. DRF endpoints expose agents, conversations and messages, plus a quick workflow data endpoint.

**Screens/data.** `/dashboard/`, `/workflow/`, `/agents/<id>/`, `/hospitals/`, hospital detail/edit and scraped-lead detail. Models: `SalesAgent`, `AgentRun`, `HospitalAccount`, `HospitalAgentActivity`, `AgentConversation`, `ConversationMessage`. `meril_models.py` represents additional external/legacy data shapes.

**Access/code.** The sidebar uses `AI Sales Dashboard`; frontend comments mark the dashboard as superuser-only, so inspect `views_frontend.py` for the exact endpoint guard. `core/db_routers.py` places this app in dedicated MySQL when configured. Agent seeding runs during Compose startup.

### 4.6 Logistics Performance (`logistics_performance`, `/logistics/`)

**Purpose.** Analyze domestic shipment delivery and logistics performance against location, courier, mode, zone, plant and sales reference data.

**User journey.** Maintain/import location/pincode and other masters; upload domestic sales and LP data using preview/confirm routes; review dashboard KPIs and charts; filter and export. Upload/reject metadata and soft-delete/audit fields preserve import history.

**Screens/data.** Module home, master dashboard and export, location/pincode master, domestic sales master, courier/zone/mode/state/plant/division masters, and many `/api/...` CRUD/upload/preview/confirm endpoints. Models include `PincodeMaster`, `LocationUpload`, `CourierMaster`, `ZoneMaster`, `ModeMaster`, `StateMaster`, `PlantMaster`, `DomesticSalesCard`, `LogisticsPerformance`, `LPUpload` and `DivisionMaster`.

**Access/code.** Logistics Performance, LP-Admin and LP-Members are the portal groups; view-level checks decide write rights. `services/location_import.py`, `lp_import.py`, `dashboard.py`, `perf_charts.py`, and `report_summary.py` perform parsing and metrics. `middleware.py` stamps the current user. Sensitive raw/reject uploads can live under protected `media/private/`.

### 4.7 VAT Reconciliation (`vat_reconciliation`, `/vat/`)

**Purpose.** Normalize and reconcile foreign VAT invoice data with country-specific rates, currencies and customs/CHA communication.

**User journey.** Maintain country, VAT-rate and CHA-email masters; upload an invoice and document; process it through OCR/extraction and currency conversion; inspect invoice detail/calculation and dashboard figures; draft and send CHA emails. Each master has list/create/update/delete and bulk upload preview/confirm endpoints.

**Screens/data.** Home, `/dashboard/`, country/rate/CHA masters, invoice list/detail, dashboard stats/FX JSON, invoice upload/process/delete/email APIs. Models: `VatCountryMaster`, `VatRateMaster`, `VatChaEmailMaster`, `VatInvoice`, `VatInvoiceDocument`, `VatVatCalculation`. VAT/LP share an audited soft-delete base model.

**Access/code.** VAT Reconciliation, VAT-Admin and VAT-Members are navigation groups. `core/settings.py` selects OCR provider (`ai_extractor` or OCR.space), translation webhook, extraction rules and FX source; the VAT pipeline logs to console and `logs/vat_pipeline.log`. Inspect `vat_reconciliation/services/` and `views.py` for the exact extraction/calculation stages.

### 4.8 Warehouse Inspection (`warehouse_inspection`, `/warehouse-inspection/`)

**Purpose.** Structured warehouse condition/checkpoint inspections, responses with photos, follow-up submissions, tickets and responsibility tracking.

**User journey.** Admins configure buildings, floors, floor assignments, condition categories, checkpoints and access. Inspectors fill the inspection form (including photo uploads); admins monitor activity, second submissions and tickets and can resend emails. Daily summary email can be triggered through an API route by an external scheduler.

**Screens/data.** Dashboard, activity/my activity, conditions, inspect form, checklist import with preview/confirm, admin user management; `/api/` exposes buildings, conditions, floors, assignments, checkpoints, responses, submissions and second submissions. Models cover all these plus response photos, events, tickets and login logs.

**Access/code.** Employees in Warehouse Inspection User/Admin or Warehouse Manager groups may see the module, with admin routes separately restricted. `services.py`, `tickets.py`, `serializers.py` and `views.py` implement submission and mail behavior. `WAREHOUSE_INSPECTION_*` environment settings control summary recipients and related mail settings.

### 4.9 Material Rework (`material_rework`, `/material-rework/`)

**Purpose.** Route batches of material needing rework through review and a physical warehouse-production round trip.

**User journey.** A user uploads a batch of disposition items. `RoutingRule` chooses the ordered gates for that requester/rework type; the chosen chain is frozen on the batch. Depending on the rule, Order Management and PPIC approve/reject, then Production reviews quantities/slot, or work enters Warehouse directly. Warehouse releases items, Production reworks them, and Warehouse receives/records return. Dashboards, report exports, labels, user management and masters support the process.

**Screens/data.** Upload/template/my uploads, OM and PPIC queues, production list/review, warehouse, release/return/receive endpoints, reports, routing rules, masters and users. Models: requester/country/rework/location/company/vertical/department masters, `DispositionBatch`, `DispositionItem`, `RoutingRule`.

**Access/code.** Module roles include Material Rework Admin/User, Root User, MR Order Management, MR PPIC, MR Production and MR Warehouse; MR HOD is retained as an older access role but no longer a routing gate. `access.py` grants entry; each screen has its own stage check. `routing.py` documents precedence and fallback: an unmatched rule uses OM -> PPIC -> Production rather than silently skipping review.

### 4.10 Billing Dashboard (`billing_dashboard`, `/billing/`)

**Purpose.** Import export billing details and analyze billed value by period, country/region, line of business, sold-to party and document type.

**User journey.** Upload a billing workbook, inspect upload status/detail, normalize/enrich rows with masters, then use the dashboard and data grid with filters or export the result to XLSX. Upload processing has a Celery task path.

**Screens/data.** Home, upload/history/download/delete, dashboard/API, data grid and export. `BillingUpload`, `ExportBillingDetails`, `CountryRegionMap`, `LobMap`, `SoldToPartyMap` are the main records. `services/ingest.py`, `normalize.py`, `enrichment.py`, `dashboard.py`, and `export.py` split ingestion from derived reporting.

**Access/code.** Billing Dashboard, Billing-Admin and Billing-Members are the portal groups; check `views.py` for mutation rights. This module is separate from Payment Tracker even though older access migrations once shared billing groups.

### 4.11 Payment Tracker (`payment_tracker`, `/payment-tracker/`)

**Purpose.** Turn uploaded vendor/service-provider bills into paid/pending payment tracking with historical local-currency to INR conversion.

**User journey.** Admins maintain country-to-currency and vendor masters and upload a workbook. The parser detects the header, month/date, amounts and status, caches an FX rate for each invoice date/currency, and stores the original row plus derived INR, paid and pending values. Users filter/review and export the payment table.

**Screens/data.** Home, upload/template, export, country/vendor masters, module user administration. `PaymentUpload`, `PaymentRecord`, `HistoricalFxRate`, `CountryCurrency`, `Vendor` store file, bill, rate and master data. The rate's requested date and effective published date are separate to handle weekends/holidays.

**Access/code.** Payment Tracker Admin can upload/manage; Payment Tracker User reads; superuser has both. `services.py` owns flexible workbook parsing and conversion; `access.py` is the entry rule.

### 4.12 Visa Management (`visa_management`, `/visa/`)

**Purpose.** Prepare and approve employee visa support letters and preserve the application history.

**User journey.** An employee fills travel, company, host, passport and purpose information. The request goes to the named HOD; on approval the visa department processes, edits/selects a jurisdiction-specific letter template, prints it, and marks it issued or rejected. Applicants see their own requests. Admins maintain companies, countries, templates and users.

**Screens/data.** Apply/edit, my applications/detail, HOD queue/review/approve/reject, admin queue/detail/letter/print/decision and masters. `VisaCompany`, `VisaCountry`, `VisaLetterTemplate`, `VisaApplication`, `VisaApplicationLog` are the persistent records. Statuses include draft, pending HOD, HOD approved/rejected, processing, issued and rejected; logs preserve actions and remarks.

**Access/code.** The sidebar exposes Visa to authenticated `@merillife.com` users and superusers, but `visa_management/decorators.py` and views decide applicant, HOD and admin capabilities. The generated reference is `VISA/<year>/<sequence>`.

### 4.13 PR Tracker (`pr_tracker`, `/pr/`)

**Purpose.** Assign purchase requisitions, track their progression to PO/GRN/closure and measure ageing/completeness.

**User journey.** An admin/manager assigns a PR to a responsible and assigned person; the assignee fills vertical, dates, tracking number, vendors, PO, amount, GRN, remarks and attachments. The dashboard shows statuses and overdue work; users have a separate my-PR area. Templates support bulk/admin and member data entry.

**Screens/data.** Dashboard, assign, PR detail, document download/preview, my PRs/fill, tracking master, user master and templates. `TrackingMaster`, `PRAssignment`, `PRDocument`, `PRLog` are the records. Statuses run from open/in progress through PO raised and GRN created to closed/overdue. `closed_at` freezes one ageing calculation at closure.

**Access/code.** PR-Manager, PR-Admin and PR-Member show the app; exact action checks are in `views.py`. Attachment preview uses a controlled allowed MIME mapping rather than trusting an uploaded browser MIME type.

### 4.14 Subsidiary Logistics (`subsidiary_logistic`, `/sub/`)

**Purpose.** Report subsidiary logistics cost relative to sales, including import CHA, outbound logistics and warehouse cost.

**User journey.** Upload a period workbook with preview, correct/add entries in the records grid, review country/subsidiary dashboards, and export. User masters grant module access. The model keeps raw cost buckets and derives ratios when read, so edited costs immediately change the dashboard.

**Screens/data.** Dashboard/API/export, records/API update/delete/restore, upload/preview, template, user master. `SubLogisticEntry` stores subsidiary, country, period, total sales, import CHA cost, outbound logistics cost, warehouse cost, warehouse type (own/3PL), and optional inventory value. `Log Cost %` is outbound cost / sales; `Overall %` is all three costs / sales. Inventory is excluded from those ratios.

**Access/code.** Sub-Manager and Sub-Member are the visible groups. `views.py`, `views_users.py` and the model implement the legacy-report-compatible calculations.

### 4.15 Grocery Stock (`grocery_stock`, `/grocery/`)

**Purpose.** Manage grocery inventory and cost from masters through posted stock documents, balances, valuation and consumption reporting.

**User journey.** Configure categories, brands, units, suppliers, warehouses/locations, departments and items. Post goods receipts to increase stock, stock issues to consume it, and adjustments to correct it. Read stock, batches, ledger, valuation, dashboard and consumption reports. Posting documents changes derived stock; the stock endpoints themselves are read-only.

**Screens/data.** Home, dashboard, reports hub, generic master/document/report pages; `/grocery/api/v1/` has versioned DRF resources for all masters and transactions plus stock, ledger, batches, valuation and consumption. Models include all masters, `GroceryGoodsReceipt`/lines, `GroceryStockIssue`/lines, `GroceryStockAdjustment`/lines, `GroceryStock`, `GroceryStockBatch`, `GroceryStockTransaction`, valuation/cost history and document sequence.

**Access/code.** Grocery-Admin can administer all sections; Grocery-Manager has stock-operation access. See `roles.py`, `views_txn.py`, `views_reports.py`, `views_pages.py`, and `urls.py` for the posted-document pattern.

### 4.16 Global Service Procurement (`global_service_procurement`, `/gsp/`)

**Purpose.** Keep procurement registers for domestic purchases and subsidiaries, plus related lease registers and purchasing masters.

**User journey.** Maintain users, currencies, vendors and categories; enter or upload purchase rows; confirm/cancel upload previews and download skipped-row reports; filter the domestic/subsidiary grids and dashboards. Subsidiary rows can hold protected attachments. Exchange-rate lookup supports currency calculations. A lease hub covers Orix and Mizzo lease data.

**Screens/data.** Home, `/domestic/` and `/subsidiaries/` dashboards and records, group-specific vendor/category masters, users/currencies, lease; `/gsp/api/v1/` provides rows, CRUD, filters, dashboards, uploads and master resources. Models: `GspUserMaster`, `GspDomesticPurchase`, `GspSubsidiariesPurchase`, `GspOrixLease`, `GspMizzoLease`, vendor/category/currency/exchange-rate masters and subsidiary attachments.

**Access/code.** GSP-Admin has full access. A collection-number user is recognized by their email in `GspUserMaster`, not only a Django group; `roles.py` governs scope. The source is split across `views_api.py`, `views_pages.py`, `lease.py`, imports and reports.

### 4.17 EPCG License (`epcg_license`, `/epcg/`)

**Purpose.** Manage Export Promotion Capital Goods license requests and the later application/license registers.

**User journey.** Production creates a request/Part A and attaches or imports machinery requirements. A named HOD decides; Purchase prepares Part B, purchase orders and assignments; Import and GST handle their decisions and license details. Part I, II and III registers support save/export, with merge/demerge and license file/mail steps where allowed. Admins maintain port, HSN and user masters.

**Screens/data.** Application list/form, requests/new/detail/actions/Part A PDF/Part B/PO upload/documents, Part I/II/III registers and Excel exports, port/HSN/user APIs and masters. Models include request, machinery requirement, purchase order, capital good, document, approval, merge group, Part I/II/III rows, license register and audit events; older EPCG application/detail models remain in the app.

**Access/code.** `roles.py` is the permission matrix. Production is generally the person without another EPCG department role; HOD and Purchase decisions are tied to assignment on a specific request; Import, GST and Admin are group-based. Users may hold multiple roles. Inspect `views_workflow.py`, `views_part_i.py`, `views_part_ii.py`, `views_part_iii.py`, `views_ports.py`, `views_hsn.py` and `views_users.py`. `docs/EPCG_PROD_CLEANUP.md` describes a prior cancellation and later reinstatement, so treat current routes/code as authoritative.

### 4.18 VendorLink (`vendorlink`, `/vendorlink/`)

**Purpose.** One 3PL vendor lifecycle: discovery/registration, vendor identity and capabilities, commercial rates, RFIs and bids, awards, performance and decision history.

**User journey.** A vendor can self-register with email OTP/captcha; admins approve into the vendor master and grant portal access. Internal users find vendors by geography/capability, raise an inquiry/RFI, collect bids, compare/evaluate them, award and record outcomes. Commercial cards, capability assessments, KPI records and scorecards give context for future selection. The Geo Command Centre maps coverage, while reports/exports preserve decisions. AI-assisted bid evaluation/MerilGPT and vendor discovery are additional workflows.

**Screens/data.** Vendor master/import/export and capability matrix; registrations and assessments; requests/bids/awards; commercial, KPI, scorecard, analytics, reports; admin console, Geo Command Centre under `/geo/`, and `v2/` alternate pages. Models include `Vendor`, `Capability`, `VendorRegistration`, `VendorRequest`, `VendorBid`, `BidAward`, `VendorCommercial`, `VendorEvaluation`, `VendorKPIRecord`, `VendorScorecard`, `GptConversation`/messages/documents and discovery/staged-vendor records.

**Access/code.** Viewer, Editor and Admin tiers use VendorLink/Vendor Master groups; `VendorUser` is an external vendor portal role. `rbac.py` decides access, including ownership of awards and internal/vendor separation. `vendorlink/README.md` is the full user manual; `UI/` contains the Geo Command Centre routes/templates/static assets.

### 4.19 Meril-V (`merilv`, `/meril-v/`)

**Purpose.** Warehouse stock validation and outbound/branch-transfer scanning across configured Meril entities, replacing several separate legacy consoles.

**User journey.** Admins configure entities, organization/plant/storage, materials, customers, couriers, boxes and role scopes. A validator imports stock and checks serial/batch/material matches. Outbound imports delivery lines, scans packed products, tracks exceptions, finishes deliveries and exports invoice/scan results. Barcode Extractor reads raw codes. Branch Transfer plans and allocates stock; BT Scan packs it; Inbound Scanner receives it. ZVA05 assignment, invoice consolidation, live monitoring, delivery history, reports and user activity complete the operational picture.

**Screens/data.** `/validator/`, `/outbound/`, `/extractor/`, `/branch-transfer/`, `/bt-scan/`, `/inbound/`, `/zva05/`, `/consolidator/`, `/monitoring/`, `/deliveries/`, `/masters/` and layout endpoints. Models are grouped into entity/master configuration; dumps and delivery lines; outbound sessions/scans; validation runs/rows; barcode sessions; branch-transfer plans/allocations/receipts; ZVA05; consolidation; activity. `Legacy*` tables remain for historical compatibility, not as the main new workflow.

**Access/code.** Meril-V Viewer reads, Picker operates, Admin manages masters/roles; `rbac.py` also defines staff/superuser exceptions. Entity settings drive barcode differences instead of separate code per business unit. `services/barcode.py`, `validation.py`, `outbound.py`, `transfers.py`, `ingest.py`, `extractor.py`, and `consolidator.py` contain the engines. Start with `merilv/README.md` and `docs/MERILV_MODULE_GUIDE.md`; the client feedback register and audit documents record later changes to the original guide.

### 4.20 Real Estate (`real_estate`, `/real-estate/`)

**Purpose.** Track real-estate portfolio/master entries, rent or other payments, attachments, dashboards and access/audit history.

**User journey.** Maintain properties/agreements in the master, record and import payments, inspect portfolio cards and filtered dashboard panels, export, and attach/download supporting leases or invoices. User master grants Real Estate roles. A live master API also reads an external Real Estate source when configured.

**Screens/data.** Home, dashboard, master, payments, user master; APIs for dashboard/portfolio, live master, master and payments CRUD/upload/preview/confirm/export, vendor lookup, protected attachments and audit. `RealEstateMaster`, `RealEstatePayment`, `RealEstateAttachment`, `RealEstateAuditLog` are the core records.

**Access/code.** RE-Admin, RE-Manager and RE-Viewer have separate capabilities in `roles.py`. `views.py`, `views_users.py`, and service files implement the split. Historical `media/real_estate/` and new private attachments are delivered through guarded download views rather than direct `/media/` URLs. External `REAL_ESTATE_API_*` settings are optional integration inputs.

### 4.21 Export E2E (`export_e2c`, `/e2e/`)

**Purpose.** Show each export order line's progress from allocation through PFI, invoice, dispatch/AWB, transit and delivery, with ownership and turnaround times.

**User journey.** Upload four sources: All Order Dump, Maximum SAP Allocation, Billing for Automation and Export Shipment Master. Generate stores an immutable dashboard run, reusing unchanged files where appropriate. A user explores status/owner summaries, pending drill-down, insights, order lines and shipment journeys, exports filtered data, or compares the system result with a manual tracker baseline. A separate live Export Shipment tab reads Merigate data and can export it as the fourth input.

**Screens/data.** Home/generate, latest and saved run dashboards/details/exports, live shipments, baseline runs, settings, upload details/issues. `E2CUpload`, source row tables, `E2ERun`, `E2EOrder`, status/owner/LOB/config masters and `BaselineCheck` preserve sources and derived results. The old `/e2c/` prefix redirects to `/e2e/`.

**Access/code.** E2E-Members can generate and manage their own runs; E2E-Admin manages all runs and settings. `services/sheet.py`, `ingest.py`, `runs.py`, `e2e.py`, `baseline.py` and `workflow.py` are the pipeline. `export_e2c/README.md` has the exact file columns, status logic and operator steps. The live shipment source uses the Real Estate/Merigate API credentials and a cached background fetch.

### 4.22 GST Reconciliation (`reconciliation`, `/reconciliation/`)

**Purpose.** A three-way check of GSTR-1, E-Invoice and E-Way Bill records before filing, focusing on taxable-value differences and document classification.

**User journey.** Import a reconciliation export and inspect a preview before confirmation; the system stores the source columns and classifies each document by presence mask, value gap, health, segment and reason. Users review/filter records, pivot and filing summary, correct a record or pin classification, rerun rules, save/review monthly runs, export results/trace, and manage billing/sales-type and reason masters. Deletion/restoration and activity/revisions preserve history.

**Screens/data.** Landing, records, month uploads/runs, dashboard, billing/sales-type and reason-rule masters, activity, vertical/user masters; JSON endpoints support grid, upload job preview/confirm/cancel, record edits, pivots and exports. `ReconRecord`, `ReconImportJob`, `ReconMonthlyRun`/items, `ReconReasonRule`, `ReconRecordRevision`, `ReconActivityLog`, `ReconUserAccess` and vertical assignments are the central models.

**Access/code.** Reconciliation Admin/User plus per-user capability flags and vertical scopes control visibility/edit/import/export; `roles.py` applies row scoping. `docs/RECONCILIATION_MODULE_GUIDE.md` explains the document-type rules, taxable-value comparison and reason semantics in depth. This is the GST three-way module, distinct from the foreign VAT module.

### 4.23 LiveTranslate / RS2T (`rs2t`, `/rs2t/`)

**Purpose.** Live speech transcription/translation with saved sessions and a user glossary.

**User journey.** A signed-in user opens the translator, streams audio through `/ws/rs2t/`, receives transcript/translated units, then reviews, downloads or deletes their saved session. Glossary terms help recognition and translation. Translation sessions are private to their user.

**Screens/data.** Index, history/list/detail/download/delete and glossary list/add/delete. `TranslationSession` and `GlossaryTerm` are the models; `consumers.py` handles the WebSocket and `routing.py` registers its URL. The audio/translation code lives under `rs2t/services/`.

**Access/code.** Sidebar access is HR or superuser; the page is login-protected and settings require an authenticated WebSocket. Current settings use in-process `faster-whisper` (model cache under media) and a self-hosted Ollama model; there is no per-chunk OpenAI API requirement. Audio buffering, worker counts, timeout, glossary and model choices are environment-configurable. `docs/RS2T_COST_OPTIMIZATION.md` is historical context; settings/source show the present implementation.

## 5. Cross-module distinctions that prevent confusion

| Similar name | Actual boundary |
| --- | --- |
| Product Scanning vs MeriTrack | Both scan GS1 products and have hospital sessions. Product Scanning centers on stock audits/transfers and hosts platform feedback; MeriTrack also owns consigned-product inventory, orders, SAP posting and inventory reconciliation. |
| MeriTrack vs 3PL Consignment | 3PL used to be a MeriTrack tab; it now has its own route, data models, group and API. |
| VAT Reconciliation vs GST Reconciliation | VAT handles foreign invoice OCR/rates/CHA communication; GST compares GSTR-1, E-Invoice and E-Way Bill document data. |
| Billing Dashboard vs Payment Tracker | Billing imports/analyses export sales billing; Payment Tracker tracks vendor/service bills and INR conversion. They have separate groups and tables. |
| Logistics Performance vs Subsidiary Logistics | Logistics Performance measures shipment/delivery performance; Subsidiary Logistics calculates cost as a percentage of sales. |
| VendorLink vs 3PL Consignment | VendorLink selects/evaluates logistics vendors and their commercial terms; 3PL Consignment tracks product stock/usage at consignees. |
| Meril-V vs Grocery Stock | Meril-V handles medical-product warehouse scanning, validation and transfers; Grocery Stock is a document-led grocery inventory/valuation ledger. |
| Export E2E vs Billing Dashboard | Export E2E combines four order-to-delivery sources into a saved operational run; Billing Dashboard analyzes billing rows. |

## 6. Operating and troubleshooting map

1. **A user cannot see a module:** check their active account, exact Django groups or module-specific assignment/user master, then `core/context_processors.py` and the module's `access.py`/`roles.py`/`rbac.py`. The sidebar and endpoint guards can intentionally have different granularity.
2. **A page loads but a button/API is denied:** follow that route to its view and check its action-level/row-level rule. Several modules scope records to owner, assignee, plant, entity or vertical.
3. **An upload produces wrong totals:** inspect upload status/row issues first, then the module's import/normalization service and relevant master data. Some modules intentionally preserve the full original row as JSON alongside normalized columns.
4. **A queued upload never finishes:** verify a Celery worker and Redis are running, then inspect the app's `tasks.py` and logs. Daphne alone does not execute queued tasks.
5. **A WebSocket translator fails:** check `/ws/rs2t/` auth, Daphne/ASGI, the in-memory Channels layer, local Whisper model/cache and Ollama endpoint.
6. **A file link returns 404/403:** protected uploads are expected to be served by a module download view. Check authorization and actual storage path; never expose `media/private/` directly.
7. **A fresh deployment fails:** inspect `.env` presence (without copying secrets into notes), PostgreSQL reachability, migrations, static collection, and the Compose startup command. For CI/deploy, use `.gitlab-ci.yml`, `scripts/`, and `docs/CICD_PIPELINE_GUIDE.md`.

## 7. Existing deep references

- `docs/PRODUCT_SCANNING_STAKEHOLDER_GUIDE.md`: scanning roles, workflows, GS1 data, transfer and expiry scenarios.
- `docs/MERITRACK_USER_GUIDE.md`: scanner, sessions, inventory, orders, reconciliation and role walkthrough.
- `vendorlink/README.md`: full VendorLink user manual, including registration, awards, commercials and reports.
- `merilv/README.md` and `docs/MERILV_MODULE_GUIDE.md`: developer architecture and user tour; `docs/MERILV_CLIENT_FEEDBACK_REGISTER.md` and `docs/meril-v-round-2-audit.md` record more recent changes.
- `export_e2c/README.md`: exact four-file pipeline, statuses, live shipment integration and code map.
- `docs/RECONCILIATION_MODULE_GUIDE.md`: GST classification, preview, matching, roles and caveats.
- `docs/CICD_PIPELINE_GUIDE.md`: CI/CD setup and operations; verify current pipeline YAML when acting.

This reference is a map of the implemented code, not an assertion that every external service, worker, seeded master or third-party source is currently healthy in a given environment. Source files and migrations are the authority for current rules; live data and deployment health require checking the running system.
