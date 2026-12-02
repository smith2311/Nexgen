# Meril-V — UI/UX Design Prompt Pack

End-to-end design brief for the **Meril-V** module (`/meril-v/`), one section per
submodule, each with a ready-to-paste prompt.

**Audit date:** 2026-11-18 · **Scope:** 42 page templates, 12 `_shell` partials
+ `_base.html`, 7 stylesheets, 11 scripts, 26 Python modules (24 + 2 test files).

---

## 0. How to use this file

- **§1 Global contract** is binding on every prompt. Paste it (or link it) with
  any submodule prompt — the per-submodule prompts assume it.
- **§2 Known defects** are measured, not guessed. Every number was counted
  against the repo on the audit date. Re-count before trusting them later.
- **§3 Page archetypes** — most screens are one of five shapes. Fix the
  archetype and you fix a dozen screens.
- **§4–§15** are the submodule prompts. Each is self-contained: purpose,
  routes, pages, functionality, known issues, and the prompt itself.
- **§16** is the acceptance checklist every change must pass.

**Standing rule for all prompts:** templates and CSS only. No view, model,
URL or business-logic changes. Preserve every existing feature, link, form
field, `name=` attribute, Django template tag and JS hook (`id=`, `data-*`,
`onclick`). The module is in daily warehouse use — a broken scan console stops
physical work.

---

## 1. Global design contract

### 1.1 Theme — already correct, keep it

Meril-V's primary **is** the platform colour. Do not re-pick it.

| Token | Value | Platform source |
|---|---|---|
| `--mv-primary` | `#0076C8` | `modern-ui.css --primary` (Meril blue) |
| `--mv-accent-cyan` | `#00B5E2` | `modern-ui.css --accent` (Meril cyan) |
| `--mv-fg` | `#0B1F3A` | navy ink |
| `--mv-surface` | `#F0F4F9` | page background |
| `--mv-surface-container` | `#FFFFFF` | cards, panels |

Semantic colours are already AA-safe on white and must not be swapped for the
platform's raw `--success`/`--warning`/`--danger`, which fail as text
(`#22c55e` = 2.28:1, `#f59e0b` = 2.15:1 — AA needs 4.5:1):

`--mv-ok #15803D` · `--mv-warn #B45309` · `--mv-danger #BE123C` ·
`--mv-info #0369A1` · `--mv-neutral #475569`

**Accent hues** (`blue / teal / amber / violet / rose / cyan`) each ship a
matching `-bg` and `-border`. They are **category colours** — they say *which
kind of thing this is*, not *how bad it is*. Never substitute a semantic colour
for an accent or vice versa.

### 1.2 Tokens are the only allowed values

Every colour, space, radius, shadow, duration and font size must come from
`static/merilv/css/tokens.css`. No raw hex, no magic pixel values.

- **Spacing:** `--mv-space-1..10` = 4, 8, 12, 16, 20, 24, 32, 40, 56, 80 px.
  Aliases `--mv-1..10` exist; prefer the long form in new code.
- **Radii:** `--mv-radius-sm` 6px (inputs, chips) · `md` 10px (cards, buttons)
  · `lg` 16px (modals) · `full` (pills).
- **Elevation:** `--mv-shadow-1` cards · `--mv-shadow-2` modals/flyout. Nothing else.
- **Motion:** `--mv-dur-state` 120ms with `--mv-ease-state` for hover/focus;
  `--mv-dur-enter` 180ms with `--mv-ease-enter` for panels. Nothing slower than
  300ms. `prefers-reduced-motion` is already honoured in `tokens.css` — keep it.
- **Control sizing:** `--mv-control-h` 40px (buttons, inputs), `--mv-row-h` 40px
  (table rows, flyout items), `--mv-kpi-h` 96px.

### 1.3 Type scale — use it, do not invent sizes

| Token | Size / line-height | Use |
|---|---|---|
| `--mv-t-h1-*` | 24 / 32 | page `<h1>` |
| `--mv-t-h2-*` | 18 / 28 | section + card titles |
| `--mv-t-body-*` | 14 / 20 | body copy |
| `--mv-t-cell-*` | 13 / 18 | table cells |
| `--mv-t-header-*` | 12 / 16 | table column headers |
| `--mv-t-mono-*` | 13 / 16 | serials, batches, codes |
| `--mv-t-input-*` | 14 / 20 | form controls |
| `--mv-t-caption-*` | 12 / 18 | hints, captions |
| `--mv-t-kpi-*` | 30 / 36 | KPI values |

Fonts: `--mv-font-sans` (Inter) and `--mv-font-mono` (JetBrains Mono). Both are
served locally — **never add a webfont request.** Every machine-readable value
(serial, batch, material code, delivery number, quantity) is mono with
`font-variant-numeric: tabular-nums` so columns align.

### 1.4 Responsive — one breakpoint scale

The module currently uses **nine** different breakpoints across 7 stylesheets
(1400, 1180, 1100, 1000, 980, 900, 720, 700, 640). Collapse to four and use
only these:

| Breakpoint | Target | Behaviour |
|---|---|---|
| `≥1440px` | desk | full multi-column |
| `1100px` | laptop | 3-col → 2-col; side panels stack under |
| `900px` | tablet / scan gun | 2-col → 1-col; filter bars wrap; tables scroll |
| `640px` | phone | single column; toolbars become full-width stacks |

Rules: no horizontal page scroll at any width. Wide tables scroll **inside**
`.mv-table-wrap`, never the page. Test at **375 / 768 / 1024 / 1440**.

`<main>` already clears the fixed header and sidebar and carries
`overflow-x: hidden`, which makes it a scroll container on both axes — so
**never** use `100vh` or `position: sticky; top: 0` measured against the
viewport inside a Meril-V page. They land in the wrong place.

### 1.5 Touch

Warehouse floor use means gloves and scan guns. `components.css` already has a
`@media (pointer: coarse)` block — extend it, don't duplicate it. Minimum
**44×44px** for every interactive target on coarse pointers, minimum 8px
between adjacent targets. Desktop density stays as-is; this is an input-device
query, not a width query.

### 1.6 Components — use the library, do not reinvent

A real component library already exists. Reach for these before writing CSS:

- **Frame:** `.mv-page` `.mv-page-header` `.mv-page-body` `.mv-section`
  `.mv-subsection` `.mv-card` (`--flush`) `.mv-card__head` `.mv-card__title`
  `.mv-card__footer` `.mv-breadcrumb` `.mv-grid-2col`
- **Data:** `.mv-table` (`--dense` `--zebra` `--lines`) `.mv-table-wrap`
  (`--paged`) `.mv-table-scroll` `.mv-table-toolbar` `.mv-table-footer`
  `.mv-row` (`--ok` `--warn` `--danger`) `.mv-row-actions` `.mv-row-detail`
  `.mv-pager` `.mv-pagination` `.mv-empty`
- **Forms:** `.mv-field` `.mv-field-row` `.mv-label` `.mv-input` (`--sm`
  `--mono` `--locked`) `.mv-textarea` `.mv-check` `.mv-chk` `.mv-radio-card`
  `.mv-search` `.mv-hint` `.mv-error` `.mv-dropzone` (`--compact`)
  `.mv-filterbar` `.mv-filter-chip`
- **Status:** `.mv-badge` `.mv-chip` `.mv-flag` `.mv-reason` `.mv-alert`
  `.mv-toast` `.mv-progress` `.mv-ring` `.mv-count-pill` `.mv-tier`
- **Actions:** `.mv-btn` (`--primary` `--ghost` `--danger` `--icon` `--sm`
  `--block` `--tint-*`) `.mv-link-btn` `.mv-segmented` `.mv-tabs` `.mv-tab`
  `.mv-viewswitch` `.mv-bulkbar`
- **Overlay:** `.mv-modal` (`--wide`) `.mv-modal-scrim` `.mv-modal__head/body/foot`
  `.mv-flyout` `.mv-loading-overlay`
- **Domain:** `.mv-kpi(s)` `.mv-serial(s)` `.mv-zone(-chip)` `.mv-orgpath`
  `.mv-tree` `.mv-bt-*` (branch-transfer hero, stock cards, workspace)

If something genuinely has no component, add it to `components.css` as a
reusable class — **not** as an inline style and not as a one-off `<style>` block.

### 1.7 Forms

- Every control gets its `.mv-*` class. Every control gets a real `<label for>`
  — placeholder text is never a label.
- Group with `.mv-field` (label + control + hint/error stacked) and
  `.mv-field-row` (horizontal group). Spacing comes from the component, so
  **never** add margin to a field.
- Errors use `.mv-error` adjacent to the control, in words, naming the fix.
- A submit button that triggers async work must disable and show progress.
- Never remove focus outlines. Visible focus on every interactive element.
- `type="hidden"` inputs are exempt from styling rules.

### 1.8 Tables

- Column headers `--mv-t-header-*`, uppercase, `white-space: nowrap`.
- Numeric and code columns right-aligned, mono, tabular-nums.
- A `<th>` used as a **row header inside `<tbody>`** must be readable —
  normal ink, not the header's inverse colour. (This exact bug made a whole
  column invisible in VendorLink; check Meril-V's row-header tables too.)
- Long tables: sticky header inside the scroll container; unwind sticky in print.
- Every table has a real empty state via `.mv-empty` — never a bare blank area.
- Row actions live in `.mv-row-actions`, revealed on hover/focus-within on
  fine pointers, always visible on coarse pointers.

### 1.9 Accessibility

- Contrast ≥ 4.5:1 for text, ≥ 3:1 for UI boundaries and graphic objects.
- Colour is never the only channel — pair every status colour with an icon,
  a word, or a shape.
- Sequential headings, one `<h1>` per page.
- Icon-only buttons need `aria-label`. `.mv-sr-only` exists for visually hidden text.
- Tab order follows visual order. Modals trap focus and restore it on close.
- Live regions (`aria-live="polite"`) for scan results and toasts — the scan
  console updates without a reload and a screen reader must hear the outcome.

### 1.10 Hard "do not"

- No emoji as icons — the module has an `{% icon %}` / `{% fa_icon %}` tag.
- No new libraries, no CDN assets, no webfonts.
- No hover effect that moves layout (`translate`/`scale` on the element itself).
  Change colour, border, shadow — or transform a pseudo-element.
- No multi-line `{# … #}` comments. That form is single-line only; a multi-line
  one renders as literal text, and text leaked into `<head>` opens `<body>`
  early and becomes an anonymous flex item that steals width from `<main>`.
  Use `{% comment %}`.
- `{% extends %}` must be the first tag in a template.
- No `100vh` / viewport-measured `sticky` inside a Meril-V page (see §1.4).

---

## 2. Known defects — measured on the audit date

| # | Defect | Measured | Fix |
|---|---|---|---|
| D1 | **Dead stylesheets.** `merilv-ep.css` (1016 lines) and `merilv.css` (346 lines) are `<link>`ed by **no template**. Both appear only inside comments. `merilv.css` is scoped to `.vlx` — VendorLink's scope — so it could never have applied here anyway. | 1362 dead lines | Delete both, or quarantine with a comment saying why they're kept. Confirm with a fresh grep first. |
| D2 | **Inline styles.** `style="` attributes scattered across templates — worst: `delivery_history.html` 22, `masters_entity_edit.html` 15, `inbound_detail.html` 12, `masters_customers.html` 10, `extractor.html` 9. | 223 across 42 files | Replace with tokenised classes in `components.css` / `screens.css`. |
| D3 | **Unstyled inputs.** Visible `<input>`s with no `.mv-*` class — they inherit browser defaults and sit at the wrong height beside styled siblings. | 47 of 166 (28%) | Add `.mv-input` / `.mv-check` / `.mv-search`. |
| D4 | **Breakpoint sprawl.** Nine distinct widths across 7 stylesheets. | 9 → should be 4 | Collapse onto §1.4's scale. |
| D5 | **One-off `<style>` blocks.** `data_export.html` (×2), `outbound.html`, `delivery_packing_list.html`. | 4 blocks | Move to a stylesheet; keep only genuinely print-only rules local. |
| D6 | **Hardcoded hex in templates.** | 10 occurrences | Swap for tokens. |

Already healthy — do not "fix": selects 53/54 classed, labels 210/218 classed,
`pointer: coarse` block present, `prefers-reduced-motion` honoured, print
stylesheet exists, navigation parents centralised in `navigation.py`.

---

## 3. Page archetypes

Nearly every screen is one of five shapes. Design the archetype once.

- **A — Launcher**: KPI strip + tool tiles + recent-activity feed. *(index)*
- **B — Tool landing**: upload/create form + filter bar + list of past runs with
  status. *(validator, outbound, extractor, consolidator, inbound, btscan, zva05, branch_transfer)*
- **C — Scan console**: focus selector, scan input, live progress, requirement
  table, scan log. High-frequency, gloves-on, must work on a gun.
  *(outbound_session, btscan_detail, inbound_detail, zva05_detail, scan_session)*
- **D — Record detail / report**: header + KPIs + tables + export actions,
  print-friendly. *(validation_detail, delivery_detail, consolidation_detail,
  reports, outbound_discrepancy, branch_transfer_plan)*
- **E — Master CRUD**: searchable table + row actions + create/edit form +
  import/export modal. *(all masters_\*, roles)*

---

## 4. Launcher

**Route** `/meril-v/` → `views.index` → `index.html`
**Also** `/meril-v/data-export/` → `data_export.py` → `data_export.html` (admin)

**Functionality.** Four KPI tiles (deliveries today, scans today, open sessions,
validations this week); workflow tiles from the view's `tools` list — Stock
Validator, Outbound Scanner, Barcode Extractor, Inbound Scanner, Invoice
Consolidator, Monitoring, Delivery History, Reports, plus Master Data for admins
only; and a recent-dispatch feed. Data Export is an admin-only filtered
operational workbook.

> **Prompt — Launcher**
>
> Redesign the Meril-V launcher (`templates/merilv/index.html`) and the admin
> Data Export page (`data_export.html`) under the §1 global contract.
>
> Goals: (1) the four KPIs read at a glance from across a room — tabular-nums,
> `--mv-t-kpi-*`, and the warn/active states already on `.mv-kpi` used
> meaningfully, not decoratively; (2) tool tiles form an even auto-fit grid
> that collapses 4→3→2→1 with no ragged last row and no fixed heights; (3) the
> recent-dispatch feed is scannable — mono delivery numbers, relative time,
> status as `.mv-badge`, and a real `.mv-empty` when there is nothing.
>
> Keep the `tools` loop generic: it is built in the view and gains/loses the
> Master Data tile by permission tier, so the template must not hardcode tile
> names or count. Keep `{% icon %}` / `{% fa_icon %}`.
>
> Data Export: fold its two inline `<style>` blocks (D5) into a stylesheet,
> rebuild the filter form on `.mv-field` / `.mv-field-row`, and give the export
> button a disabled+progress state — the workbook takes real time to build.

---

## 5. Stock Validator

**Routes** `validator/` · `validator/run/` · `validator/<pk>/` ·
`validator/<pk>/export/` · `validator/history/`
**Templates** `validator.html` · `validation_detail.html` · `validation_history.html`

**Functionality.** Reconciles a physical scan file against a SAP stock dump;
produces a match/mismatch breakdown per material and batch, exportable.

> **Prompt — Stock Validator**
>
> Redesign the Stock Validator's three screens under the §1 global contract.
>
> `validator.html` (archetype B): make the two file inputs unmistakably a
> **pair** — physical scan file vs SAP stock dump — using `.mv-dropzone` with
> the expected file type and a worked example of the columns stated on each.
> Mis-ordering these two files is the single most likely user error; the UI
> must make it hard. Show selected files with `.mv-filelist` including size and
> a remove control. Disable Run until both are present; show progress while it runs.
>
> `validation_detail.html` (archetype D): lead with the verdict — how many
> matched, how many are short, how many are extra — as KPI tiles, then the
> per-material table. Mismatched rows use `.mv-row--danger` / `--warn` **plus**
> a word, never colour alone. Mono, right-aligned quantities. Make it print
> cleanly: the result gets forwarded.
>
> `validation_history.html`: filterable list of past runs with status, counts,
> who ran it, when. Needs a real empty state.

---

## 6. Outbound Scanner

**Routes** `outbound/` · `outbound/upload/` · `outbound/<pk>/` plus ~20 actions
(scan, undo, focus, state, finish, bulk-finish, complete-deliveries, export,
line-batch, invoice, edit-scan, delete-scan, clear-scans, delete-delivery,
bulk-delete-deliveries, bulk-scan, session delete / bulk-delete / bulk-complete /
delete-pending / complete-scanned)
**Templates** `outbound.html` · `outbound_session.html` · `outbound_discrepancy.html`
**Partials** `_shell/finish_modal.html` · `bulk_finish_modal.html` ·
`awaiting_finish_table.html` · `scan_log.html` · `scan_mode_tabs.html`
**JS** `scanner.js` · `offline_queue.js` · `panel_swap.js` · `focus.py` (server)

**Functionality.** The module's busiest screen. Upload delivery requirements,
pick a focus delivery (the picking lock — nothing scans until a target is
chosen), scan serials, auto-assign against requirements, undo, correct or
delete scans, finish individually or in bulk, export and raise an invoice.
Has an **offline queue** for when the floor network drops.

> **Prompt — Outbound Scanner**
>
> Redesign the Outbound Scanner under the §1 global contract. This is archetype
> C and the highest-frequency screen in the module — treat ergonomics as the
> primary requirement and decoration as forbidden.
>
> `outbound_session.html`: the scan input is the centre of gravity. It must be
> large, permanently focused, never displaced by layout shift when a result
> arrives, and legible with gloves on at arm's length. Scan outcome must be
> unmissable without reading: accepted / duplicate / wrong-item / over-quantity
> each get a distinct `.mv-toast` or `.mv-reason` with icon + word + colour, and
> the region is `aria-live="polite"`.
>
> Structure: focus selector (what am I picking), live progress
> (`.mv-progress` / `.mv-ring` — scanned vs required), requirement table
> (outstanding first), and the scan log. On ≤900px these stack in that order of
> importance — progress and input must never fall below the fold on a gun.
>
> Surface **offline-queue state explicitly**: queued count, syncing, failed.
> A picker must never wonder whether their last 40 scans were saved.
>
> Bulk actions use `.mv-bulkbar` and must state exactly what they will affect
> ("Finish 12 deliveries") and require confirmation for anything destructive —
> there are five separate bulk/delete routes here.
>
> Modals (`finish_modal`, `bulk_finish_modal`) use `.mv-modal`, trap focus,
> restore it on close, and disable their confirm button while posting.
>
> `outbound.html`: remove its inline `<style>` block (D5). Session list gets
> status badges, progress, and a real empty state.
> `outbound_discrepancy.html` (archetype D): print-clean, difference columns
> signed and mono.

---

## 7. ZVA05 Auto-assign

**Routes** `zva05/` · `upload/` · `<pk>/` · `scan/` · `undo/` · `focus/` ·
`finish/` · `export/`
**Template** `zva05_detail.html`

**Functionality.** Used when SAP deliveries do not exist yet: scans assign
straight to open **sales-order lines**. Matching is on **material only** — no
batch, no delivery to check against. The only guard rails are the ordered
quantity and an optional focus on one customer order.

> **Prompt — ZVA05 Auto-assign**
>
> Redesign the ZVA05 console (archetype C) under the §1 global contract, reusing
> the Outbound Scanner's console shape so a picker who knows one knows the other.
>
> Critical difference to express in the UI: **matching is material-only.** There
> is no batch and no delivery check, so the screen must say so plainly and keep
> the ordered-quantity remaining figure permanently visible — it is the only
> thing standing between a scan and an over-assignment. Do not imply a
> verification that is not happening.
>
> Focus = one customer order, optional. Make "no focus set" a visible state, not
> an absence. Share `_shell/scan_log.html` and `scan_mode_tabs.html` rather than
> forking them.

---

## 8. Branch Transfer (plan side)

**Routes** `branch-transfer/` · `<pk>/` · `state/` · `scan/` · `bulk-scan/` ·
`auto-assign/` · `stock/` · `line-batch/` · `export/` · `picking-list/` · `sap-export/`
**Templates** `branch_transfer.html` · `branch_transfer_plan.html` ·
`branch_transfer_picking_list.html`
**JS** `branch_transfer.js`

**Functionality.** The planning half: upload the transfer plan and MB52 stock,
auto-assign recommended batches, review progress, export for SAP, and print
picking lists **plant-wise and location-wise** (a line split across two shelves
appears once per shelf, each section on its own page).

> **Prompt — Branch Transfer (plan)**
>
> Redesign the Branch Transfer plan screens under the §1 global contract.
>
> `branch_transfer_plan.html`: `.mv-bt-hero` already carries the route
> (from-plant → to-plant), progress bar and percentage — make it the anchor and
> ensure the route reads unambiguously in both directions. Stock cards
> (`.mv-bt-stockcard`) must show available vs required vs assigned without the
> user doing arithmetic. Auto-assign needs a clear before/after: what it
> proposes, what it changed, and an undo path.
>
> `branch_transfer.html`: fix its 3 inline styles (D2). Plan list with status,
> route, progress, and an empty state.
>
> `branch_transfer_picking_list.html` is **print-first** — it is handed to
> whoever packs. Its rules live in `print.css`, loaded only there; keep that.
> Guarantee: one section per page, no orphan rows, repeating table headers,
> legible at 100% on A4, no screen chrome.

---

## 9. BT Scanning (floor console)

**Routes** `bt-scan/` · `open/` · `<pk>/` · `state/` · `scan/` · `undo/` ·
`box/new/` · `box/<pk>/zone/` · `focus/` · `priority/` · `finish/` · `export/`
**Templates** `btscan_detail.html` · `_shell/bt_lines_table.html` ·
`_shell/bt_summary_table.html`
**JS** `btscan.js`

**Functionality.** What the picker physically stands in front of for a branch
transfer. Adds what the plan screen has nowhere to put: **boxes** (create a box,
assign it a zone colour), **priority**, and live per-line scanning.

> **Prompt — BT Scanning**
>
> Redesign the BT Scanning console (archetype C) under the §1 global contract.
>
> Boxes are the distinguishing concept — the current box must be unmistakable at
> all times, because a scan goes into *a box* and putting stock in the wrong one
> is a physical error nobody catches until the destination opens it. Use
> `.mv-zone-chip` colours as the box's identity, always paired with the box
> label — the zone palette includes white and black, so colour alone cannot
> carry it.
>
> Creating a box and switching box must be reachable in one tap without leaving
> the scan input. Priority must be visible and changeable inline.
>
> Fix the 6 inline styles in `btscan_detail.html` (D2). Keep `btscan.js` hooks
> (`id`, `data-*`) byte-identical.

---

## 10. Inbound Scanner

**Routes** `inbound/` · `<pk>/` · `scan/` · `bulk-scan/` · `undo/` · `focus/` ·
`finish/` · `export/`
**Templates** `inbound.html` · `inbound_detail.html`

**Functionality.** The destination-plant half of a branch transfer. Books in
goods at the far end and answers the question that was previously unanswerable:
**did everything that was dispatched actually arrive?** Catches transit losses.

> **Prompt — Inbound Scanner**
>
> Redesign the Inbound Scanner (archetype C) under the §1 global contract.
>
> The headline is the **three-way reconciliation**: dispatched vs received vs
> missing. That comparison is the entire reason the screen exists and must be
> visible before any scrolling, as KPI tiles with a short/over/exact state.
>
> A transit **loss** is a serious finding — give it `.mv-danger-callout` with
> the specific materials and quantities, not a generic warning. Never let a
> shortfall read as a neutral number.
>
> Focus = receiving plant. `inbound_detail.html` has 12 inline styles (D2) —
> the worst scan console in the module; clear them all into classes.

---

## 11. Barcode Extractor

**Routes** `extractor/` · `parse/` · `export/` · `session/new/` ·
`session/<pk>/` · `session/<pk>/scan/` · `columns/` · `finish/` · `export/` ·
`history/` · `history/export/`
**Templates** `extractor.html` · `scan_session.html` ·
`scan_session_columns.html` · `scan_history.html`

**Functionality.** Parses barcodes into structured fields, runs live scan
sessions with live validation, lets the user choose which parsed columns to
keep, exports, and keeps a searchable history.

> **Prompt — Barcode Extractor**
>
> Redesign the Barcode Extractor under the §1 global contract.
>
> `extractor.html` (9 inline styles, D2): the parse box is the hero — paste or
> scan, with the parsed breakdown appearing **field by field beside the raw
> code** so the user can see which segment became which field. That mapping is
> the whole value of the tool and is currently implicit.
>
> `scan_session.html` (archetype C): live validation result per scan, with the
> failing field highlighted specifically rather than the whole row.
>
> `scan_session_columns.html`: column chooser — use `.mv-check` in a tokenised
> grid with select-all/none, a live count, and a preview of the resulting
> columns. This screen also backs the saved-layout feature (`layouts.py`), so
> keep the column keys intact.
>
> `scan_history.html`: searchable, filterable, exportable, with an empty state.

---

## 12. Invoice Consolidator

**Routes** `consolidator/` · `<pk>/` · `<pk>/export/`
**Templates** `consolidator.html` · `consolidation_detail.html`

**Functionality.** Flattens many invoice PDFs or spreadsheets into one export.

> **Prompt — Invoice Consolidator**
>
> Redesign the Invoice Consolidator under the §1 global contract.
>
> Multi-file upload is the core interaction: `.mv-dropzone` plus `.mv-filelist`
> showing each file's name, size, parse status and — when a file fails —
> `.mv-filelist__why` saying **why**, in words. A silent skip is the failure
> mode to design out: the user must never get a consolidated export that quietly
> omits two invoices.
>
> `consolidation_detail.html`: show per-source-file contribution (how many rows
> came from which file) so the total is auditable, then the flattened table and
> the export action.

---

## 13. Live Monitoring

**Routes** `monitoring/` · `monitoring/state/`
**Template** `monitoring.html` · **JS** `mv_charts.js`

**Functionality.** Who is picking what, right now: which pickers have open
outbound sessions, which delivery each is focused on, and progress. Activity is
**derived from the timestamp of each session's most recent scan**, not a client
heartbeat — so a picker who closes their laptop correctly goes stale.

> **Prompt — Live Monitoring**
>
> Redesign the monitoring board under the §1 global contract. It is a
> **wall-display** screen: assume it is viewed from several metres away on a
> large monitor and is left open all day.
>
> Therefore: large type, high contrast, no hover-dependent information, and no
> animation that would burn in or distract. Each picker is a card — name,
> focused delivery, progress, and **time since last scan**.
>
> Staleness is derived, not reported, so express it honestly as "last scan 14
> min ago" rather than a green "online" dot that implies a live connection the
> system does not have. Use a graded fresh/slowing/stale treatment with the
> elapsed time always written out.
>
> It polls `monitoring/state/` — updates must not cause layout shift or steal
> focus, and the poll must have a visible "as of" timestamp.

---

## 14. Delivery History & Reports

**Routes** `deliveries/` · `export/` · `invoice/` · `packing-list/` ·
`<pk>/` · `<pk>/courier/` · `<pk>/delete/` · `reports/` · `reports/users/` ·
`reports/users/export/` · `reports/users/<pk>/`
**Templates** `delivery_history.html` · `delivery_detail.html` ·
`delivery_packing_list.html` · `reports.html` · `reports_users.html` ·
`reports_user_detail.html`

**Functionality.** Search completed deliveries and dispatch records; update
courier; export invoice and packing list; throughput / top-materials / picker-
activity reporting, including per-user drill-down.

> **Prompt — Delivery History & Reports**
>
> Redesign under the §1 global contract.
>
> `delivery_history.html` is the **worst offender in the module: 22 inline
> styles and 39 form elements** (D2, D3). Rebuild the filter bar on
> `.mv-filterbar` with `.mv-field-row`, show active filters as removable
> `.mv-filter-chip`s, and make clear-all obvious. Results table: mono delivery
> numbers, status badges, sticky header, real empty state, and row actions that
> are reachable on touch.
>
> `reports.html` / `reports_users.html` / `reports_user_detail.html`: charts via
> the existing `mv_charts.js` — no new chart library. Every chart needs a title,
> axis labels, units, and an accessible table alternative. Pick chart type by
> data type: trend over time = line, category comparison = horizontal bar for
> long labels, composition = stacked bar **not** pie. Never use colour as the
> only series distinction.
>
> `delivery_packing_list.html` is print-first (see §8's print rules); remove its
> inline `<style>` (D5) and its 6 inline styles (D2).

---

## 15. Master Data & Roles

**Routes** `masters/` plus per-sheet `template/ export/ import/ clear/
delete-row/`, `masters/export/`, and dedicated screens for materials,
customers, couriers, boxes, organisation (+ tree, org save, plant-org map),
entities (+ create/edit), roles (create/update/assign/remove/plants/entities/
scopes/manager/capabilities/save-scope/template/import), activity (+ export)
**Templates** `masters.html` · `masters_materials.html` ·
`masters_material_create.html` · `masters_customers.html` ·
`masters_customer_create.html` · `masters_couriers.html` · `masters_boxes.html` ·
`masters_org.html` · `masters_org_tree.html` · `masters_entities.html` ·
`masters_entity_create.html` · `masters_entity_edit.html` · `masters_roles.html` ·
`masters_activity.html`
**Partials** `_shell/masters_console.html` · `masters_card_head.html` ·
`masters_import_modal.html` · `masters_row_actions.html`

**Functionality.** Materials, customers, couriers, cartons, the organisation
tree (company → org → plant → storage), per-entity parsing rules, and role
assignment across four tiers with plant/entity/scope and capability control.
**Admin-only — these tables drive how every scan is interpreted, so a bad edit
here breaks the warehouse floor, not one user's screen.**

> **Prompt — Master Data & Roles**
>
> Redesign the master-data console and its 14 screens under the §1 global
> contract. This is archetype E; build **one** pattern and apply it to all of
> them rather than styling each screen separately.
>
> The shared pattern: page header → search + filter bar → data table with sticky
> header and row actions → create/edit form → import/export modal. The existing
> `_shell/masters_console.html`, `masters_card_head.html`,
> `masters_import_modal.html` and `masters_row_actions.html` partials are the
> right seam — push shared structure into them.
>
> Because a bad edit here breaks the floor: every destructive action
> (`clear`, `delete-row`) must name exactly what it will destroy and require
> explicit confirmation. Import must preview before committing and report what
> it will add, change and reject — never apply silently.
>
> `masters_entity_edit.html` (15 inline styles) and `masters_customers.html`
> (10 inline styles, 40 form elements) are the priorities (D2, D3).
>
> `masters_org_tree.html`: the `.mv-tree` hierarchy needs clear depth cues,
> keyboard navigation, and expand/collapse that survives a reload.
>
> `masters_roles.html`: four tiers with plant, entity, scope, manager and
> capability controls — this is the densest form in the module. Group related
> controls in `.mv-card` sections with headings, use `.mv-tier` badges for tier
> identity, and make it obvious which assignments are inherited versus set here.
>
> `masters_activity.html`: audit log — mono timestamps, actor, action, target,
> filterable and exportable.

---

## 16. Acceptance checklist

Every change must pass all of these before it ships.

**Structure**
- [ ] `{% extends %}` is the first tag; no multi-line `{# … #}` anywhere
- [ ] No inline `style=` added; existing ones removed in touched files
- [ ] No new `<style>` block outside print-only rules
- [ ] No raw hex, px, ms or font-size — tokens only
- [ ] Dead stylesheets not re-linked

**Responsive**
- [ ] Clean at 375 / 768 / 1024 / 1440
- [ ] No horizontal page scroll at any width
- [ ] Wide tables scroll inside `.mv-table-wrap`, not the page
- [ ] Only the four §1.4 breakpoints used
- [ ] No `100vh`, no viewport-measured `sticky`

**Spacing**
- [ ] All gaps are `--mv-space-*`
- [ ] No margin added to a component that owns its spacing
- [ ] No double padding from nesting a padded card in a padded section
- [ ] No stray gap from an empty wrapper or leaked template text

**Forms**
- [ ] Every visible control has its `.mv-*` class
- [ ] Every control has a real `<label for>`; placeholders are not labels
- [ ] Errors adjacent, specific, in words
- [ ] Async submits disable and show progress

**Tables**
- [ ] Headers `--mv-t-header-*`; numerics mono, right-aligned, tabular-nums
- [ ] `tbody th` row headers readable (not inverse-on-white)
- [ ] Real `.mv-empty` state
- [ ] Row actions reachable on touch

**Accessibility**
- [ ] Text ≥ 4.5:1, UI ≥ 3:1
- [ ] Colour never the only signal
- [ ] Visible focus everywhere; tab order matches visual order
- [ ] Icon-only buttons have `aria-label`
- [ ] Scan results and toasts in an `aria-live` region
- [ ] Modals trap and restore focus
- [ ] 44×44px targets under `pointer: coarse`

**Behaviour preserved**
- [ ] Every `name=`, `id=`, `data-*`, `onclick` and `{% url %}` intact
- [ ] `scanner.js`, `btscan.js`, `branch_transfer.js`, `datatable.js`,
      `layout_manager.js`, `offline_queue.js`, `panel_swap.js`, `flyout.js`,
      `mv_charts.js`, `user_activity.js` still bind
- [ ] Saved column layouts still resolve (`layouts.py` column keys unchanged)
- [ ] Print output still correct for picking list and packing list
- [ ] No view, model, URL or logic change

**Verify by rendering** — `podman restart django_app`, then load each touched
screen as an admin *and* a non-admin (tier changes which tiles and screens
exist) and confirm HTTP 200 plus the expected markup.

---

## 17. Suggested order

1. **D1 + D4** — delete dead CSS, collapse breakpoints. Lowest risk, clears the ground.
2. **§15 Master Data** — one archetype fixes 14 screens and the worst inline-style offenders.
3. **§14 Delivery History** — single worst file.
4. **§6 Outbound Scanner** — highest-traffic; do it once the component fixes are settled.
5. **§7, §9, §10** — the other scan consoles, reusing §6's console shape.
6. **§5, §11, §12, §8** — tool landings and detail screens.
7. **§13 Monitoring**, **§4 Launcher** — most visible, least complex; finish here.
