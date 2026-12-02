# UI Audit — 3 Way Reconciliation

Scope: three issues raised on 2026-11-13. Restyle/presentation work plus two
control-type changes that were explicitly requested. No view logic, model,
URL, permission or business rule is altered. Every form field `name` is
preserved, so what the server receives is byte-identical.

---

## Issue 1 — Month-wise uploads filter card is broken

**Page:** `/reconciliation/month-uploads/` → `templates/reconciliation/month_uploads.html`

### Root cause

The form carries `class="rc-filter-grid"`, and **`.rc-filter-grid` does not
exist anywhere in `static/css/reconciliation/recon.css`**. It is a dead class
name. The only thing laying the form out is the inline style on the same
element:

```html
<form method="get" class="rc-filter-grid"
      style="padding:20px;display:flex;gap:12px;flex-wrap:wrap;align-items:end">
```

With no grid definition, each field is a bare `<label>Text <input></label>` —
label text and control on one line, as inline flow. Flex then sizes every item
to its content, so sixteen differently-sized items wrap into a ragged column
and the label text right-aligns against its input. That is exactly the
screenshot: a narrow stack of mismatched rows hugging the right edge with the
card's left two-thirds empty.

### Regions and controls

| Region | Controls | Problem |
|---|---|---|
| Filter card | 16 fields + Apply + Export | No grid; ragged widths; labels inline |
| Results card | table, pager, empty state | Fine — untouched |
| Header / section nav | back link, title, nav | Fine — untouched |

### The fix

Use the module's **existing, working** filter pattern, already proven on the
dashboard (`templates/reconciliation/dashboard.html:160`):

```css
.rc-filters { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
              gap:10px; align-items:end; }
.rc-filters .rc-field-wide { grid-column: span 2; }
.rc-field label { display:block; font-size:.66rem; font-weight:700;
                  text-transform:uppercase; color:var(--rc-muted); }
```

So: drop the dead class and the inline style, wrap each control in
`<div class="rc-field">` with the label **above** it, and move Apply/Export
into the existing `.rc-filter-actions` row. No new CSS is introduced for this
issue — it reuses shared classes, per the skill's "reuse before create".

JS hooks: none. This page has no script; `recon.js` targets `records.html`
(`rcUploadYear` et al.), not this template. Adding `id` attributes for
`label for=` is therefore safe and collision-free (prefixed `mu`).

---

## Issue 2 — Filing summary "Upload year" should be a dropdown

**Page:** `/reconciliation/dashboard/` → `templates/reconciliation/dashboard.html:217`

Currently `<input type="number" min="2000" max="2100">` — free text. Typing a
year with no data returns an empty screen with no explanation of why.

**Change:** `<select>` listing only years that actually carry an upload the
user is allowed to see, newest first, plus an "All years" default. Same
`name="upload_year"`, same submitted value, so `filters.py` is untouched.

This needs one additive view change: a `_upload_year_options(user)` helper
supplying `upload_years` to the context. It reads `ReconRecord.UploadedAt` and
`ReconRunItem.uploaded_at`, both already scoped by
`roles.assigned_gstins()`/`scope_records()`, so the dropdown cannot leak a
year belonging to a vertical the user has no access to. No filtering logic
changes.

> ### Pre-existing trap, NOT introduced here
> `reconciliation/filters.py:77` zeroes **both** fields unless year *and*
> month are valid:
> ```python
> if self.upload_year not in range(2000, 2101) or self.upload_month not in range(1, 13):
>     self.upload_year = self.upload_month = 0
> ```
> So picking a year while Upload month is "All months" silently does nothing.
> That is existing behaviour and changing it is a logic change, which this
> pass does not make. Flagged for a decision.

---

## Issue 3 — Assigning verticals to a user is confusing

**Page:** `/reconciliation/users/` → `templates/reconciliation/users.html`

Two places use `<select multiple>`:
1. Add-access form — `size="4"`
2. Per-row edit dialog — `size="7"`

A multi-select is a poor control here: ctrl/cmd-click is undiscoverable, a
stray plain click silently wipes every previous selection, current selections
scroll out of sight, and on touch it is close to unusable. With a GSTIN after
each name the options are also too wide for the box.

**Change:** a scrollable checkbox list — each row a checkbox, the vertical
name, and its GSTIN beneath in muted small text. State is visible at a glance,
one click toggles one vertical, and nothing is destroyed by a misclick.

`name="verticals"` is unchanged on every input, so `request.POST.getlist(
"verticals")` in `_access_payload()` receives exactly the same list it does
today. No view change.

This is the one issue needing new CSS: `.rc-check-list` / `.rc-check` /
`.rc-field-label`, added to the module stylesheet `recon.css` using existing
`--rc-*` tokens only. `.rc-field label` is uppercase/tiny by design, which
would otherwise deform the checkbox rows, so the new rules scope a reset
inside `.rc-check-list`.

---

## Files to change

| File | Nature |
|---|---|
| `templates/reconciliation/month_uploads.html` | Presentation only |
| `templates/reconciliation/dashboard.html` | Control type: input → select |
| `templates/reconciliation/users.html` | Control type: multi-select → checkboxes (×2) |
| `static/css/reconciliation/recon.css` | Additive: checkbox-list rules |
| `reconciliation/views.py` | Additive: `_upload_year_options()` + 2 context keys |

## Not changed

Views' logic, models, URLs, permissions, `filters.py`, `recon.js`, every form
field `name`, CSRF tokens, the results table, pager and empty states, and any
page not listed above.

## Rollback

```bash
git checkout -- templates/reconciliation/month_uploads.html \
                templates/reconciliation/dashboard.html \
                templates/reconciliation/users.html \
                static/css/reconciliation/recon.css \
                reconciliation/views.py
podman restart django_app
```

A container restart is required for template changes to appear: `DEBUG` is
env-driven and Django enables `cached.Loader` whenever it is False.

---

## 2026-11-14 — Tailwind adoption on the records screen

Requested explicitly by the project owner, overriding the "no new frameworks"
line in AGENTS.md. That carve-out is now written into AGENTS.md so a later run
does not undo it.

**What changed**

| File | Change |
|---|---|
| `static/lib/tailwind/tailwind-3.4.16.min.js` | new — vendored Tailwind runtime build (451 KB) |
| `static/css/reconciliation/recon-tw.css` | new — preflight re-implemented scoped to `.rc-tw`, plus the JS state classes |
| `templates/reconciliation/_tailwind.html` | new — loads the runtime and holds the theme config |
| `templates/reconciliation/records.html` | rewritten presentation; every id, `data-*` and Django tag kept |
| `static/js/reconciliation/recon.js` | row/chip/glyph/money/date renderers re-pointed at the design |
| `reconciliation/views.py` | `upload_years` added to the records context |

**Containment**

* Preflight off; the reset is re-declared under `:where(.rc-tw)` so it keeps
  zero specificity and cannot outrank a utility.
* `important: '.rc-tw'` emits every utility as `.rc-tw .foo`, so utilities
  cannot reach base.html's shell and generic names (`.table`, `.container`,
  `.border`) cannot collide with `components.css` / `modern-ui.css`.
* Loaded only by reconciliation templates — never from `base.html`.
* Vendored, not CDN: the app must render with no route to the internet.

**Type scale** — the design is built on 11–12px text. Raised one step
(labels/controls/cells 13px, uppercase table head 12px, section titles 15px) so
the fix for "text is too small" is not undone by the new look. Nothing is
below 12px.

**Verified** — all 11 reconciliation pages HTTP 200; `records_data` returns
JSON 200; all 69 ids recon.js reaches for are present; all 8 sortable columns
keep `data-sort`, `rc-sortable` and their `<i>`; `rcUploadYear` renders as a
populated dropdown.

**Not done** — browser checks at 1920/1440/1024/390 and a console-error pass
still need a real browser.

**Rollback** — `git checkout -- templates/reconciliation/records.html
static/js/reconciliation/recon.js reconciliation/views.py` and delete
`static/lib/tailwind/`, `static/css/reconciliation/recon-tw.css`,
`templates/reconciliation/_tailwind.html`, then re-run `collectstatic` and
restart `django_app`.

## 2026-11-14 — Admin Panel (`users.html`) rebuilt on the same Tailwind design

**Layout faults fixed**

| Was | Now |
|---|---|
| Verticals picker in a narrow box with half the card empty beside it | full-width panel, checkboxes on a 2/3/4-col responsive grid under each group heading |
| Permissions fieldset floating loose mid-card | sits beside the verticals panel, `lg:col-span-4` against its `lg:col-span-8` |
| "Add access" button landing under nothing | right-aligned on its own divider row |
| Filter row with Apply jammed on the end | 12-col grid (4/3/3/2), Apply right-aligned on its own row |
| "Assign selected users to" centred mid-card | left-aligned tinted strip with a hint that rows must be ticked |
| Permission chips stacking, Revoke wrapping | `whitespace-nowrap` action cluster, chips `flex-wrap` in their own cell |
| "Recent changes" empty state as a tall blank box | one compact centred line |

**Two recon.css rules had to be neutralised**

* `.rc-admin-page .rc-users-add` forced a 4-column grid on the add form →
  `rc-admin-page` removed from `<main>` (nothing else used it).
* `.rc-users-add { display: grid }` → `block` added to the form. The class
  itself must stay: `access_admin.js` finds the Upload checkbox through it.

**Also corrected in the shared Tailwind layer**

* `shadow-xs` / `shadow-2xs` are Tailwind **v4** names and generate nothing in
  v3.4 — every surface using them was rendering flat, on the records page too.
  Both are now declared in `theme.extend.boxShadow` with v4's values.
* The preflight block had `*::before, *::after` inside `:where()`. A selector
  list in `:where()` may not contain a pseudo-element and silently drops those
  entries, so generated content was never being reset. Split into its own rule.
* `.rc-section-nav` is carved out of the scoped reset: it is a shared partial on
  ten screens, styled by recon.css against browser defaults, and must look the
  same whether or not the page loads Tailwind.

**Verified** — all 11 pages 200; Tailwind loads only on `records` and
`recon_users`; `rc-users-add`, `#rcBulkAssignForm`, `form="rcBulkAssignForm"`,
`#rcRevokeConfirm`, `#rcRevokeText`, `#rcConfirmRevoke`, `data-open-access`
(2), `data-confirm-form` (1), `data-close-dialog` (4), all four filter ids and
all 5 CSRF tokens present; 18 vertical checkboxes across the add form and both
edit dialogs.

## 2026-11-14 — Module entry point + landing tiles

**Entry point.** The module opened straight onto the records grid from both
doors, skipping its own front page:

* `main/views.py` — application card `'url': reverse('reconciliation:records')`
* `templates/base.html` — sidebar link `{% url 'reconciliation:records' %}`

Both now point at `reconciliation:landing`. The records page keeps its
"Reconciliation home" back link, so nothing lost a route.

**Tiles.** Rebuilt on Material Rework's dashboard pattern, with the
measurements read from `static/css/material-rework/dashboard.css` rather than
guessed: 54px colour chip, 18px gap, 22px padding, 130px minimum height,
`minmax(260px, 1fr)` columns capped at 1080px, lift-on-hover. Accent colours
match MR's palette — blue `#0076c8`, amber `#f59e0b`, green `#10b981`, violet
`#8b5cf6`. `rc-portal-page` / `rc-portal-grid` dropped from the wrapper; they
drove the old recon.css grid.

**Template bug fixed while there.** The Activity tile was nested *inside* the
`recon_perms.admin` block, so it required admin AND superadmin. Now its own
`{% if recon_perms.superadmin %}`. No one's access changed — `roles.role_of`
makes every Django superuser an admin in this module — but the condition now
states what it actually depends on.

**Verified** — landing 200 with all four chips and the MR grid; the app list
and sidebar both resolve to `/reconciliation/` and neither still links
`/reconciliation/records/`; `test_activity_log.py` **7 passed**, including
`test_the_tile_is_rendered_only_for_a_superuser`.

## 2026-11-14 — Dialog position, Vertical Master, activity download

### Modal dialogs were pinned to the top-left

`static/css/modern-ui.css:102` opens with `* { margin: 0 }`, which applies to
`<dialog>` like anything else. It is an **author** rule, so it beats the
browser's own `dialog { margin: auto }` — and a modal dialog is centred by
exactly that auto margin against `inset: 0`. Every `showModal()` in the module
landed against the top-left corner, over the sidebar.

Restored in `recon.css` for `dialog.rc-access-dialog`, `dialog.rc-confirm-dialog`,
`.rc-app dialog` and `.rc-tw dialog` — scoped, so no other module's dialog
moves. Covers add/edit vertical, edit access and the revoke confirmation.

### Vertical Master grouped by code, state as a dropdown

Storage is unchanged — one row per `CODE_State`, because that string is
`ReconRecord.EntityName` and it is what scopes access. The **display** is now
grouped by code, so the screen answers "which states does MHPL cover".

The add/edit forms take code and state separately and build the name, with a
live "Will be saved as" preview.

**Why the dropdown is not just a list of Indian states.** The dump in use mixes
spellings: `MHPL_Delhi` and `MHPL_Haryana` beside `MHPL_GJ`, `MHPL_MH`,
`MHPL_TN`, `MHPL_WB`. Offering a tidy "Gujarat" would create `MHPL_Gujarat`,
matching **zero** records — the vertical would exist, be assignable, and scope
people to nothing. So `reconciliation/states.py` builds two optgroups:

* **In your data** — tokens already in `ReconRecord.EntityName` and the master.
* **Other Indian states & union territories** — the canonical 28 + 8.

`logistics_performance.StateMaster` was the reference for the canonical list and
is deliberately not imported: it is empty here, soft-deletable, and a dropdown
should not depend on another app's table. `pycountry` is not installed and no
dependency was added.

### Activity trail: download the dump

New `reconciliation:activity_download`. Superadmin only — the same gate as the
screen, since the file is a full GST dump for one vertical.

`source_path` is a plain CharField, so the view resolves it with `realpath` and
requires `commonpath` with the upload directory to equal that directory before
opening anything. A path column opened without that check is how a download
view becomes "read any file on the server".

**Verified** — download 200, `attachment; filename="Sept_reconcile_report_2026.xlsx"`,
4,448,168 bytes with the `PK` zip magic; `/etc/passwd` → 404; `uploads/../../../etc/passwd`
→ 404; non-superuser → 403. Vertical save: code+state creates, missing half is
refused with a sentence, duplicate refused, legacy `name=` post still works,
rename moved both user assignments. All test writes rolled back. All 11 pages
200. `test_vertical_access_admin.py` + `test_activity_log.py` — **16 passed**.

## 2026-11-14 — Section-nav strip removed module-wide, back links in its place

The `_section_nav.html` strip (Home · Reconciliation · Master Data · Admin
Panel · Activity) is gone from all nine screens that still carried it; it had
already been removed from the records page. No template includes it any more.

In its place each screen has a back link to its **parent**, not to browser
history — `history.back()` sends you wherever you came from, which after a save
is the form you just submitted.

| Screen | Back goes to |
|---|---|
| Records | Reconciliation home |
| Filing summary | Records |
| Month-wise uploads | Filing summary |
| Master Data | Reconciliation home |
| Vertical Master, Billing types, Sales types, Reason rules | Master Data |
| Admin Panel | Reconciliation home |
| Activity | Reconciliation home |

New `templates/reconciliation/_back.html` serves the four screens with no dark
header of their own (Activity, Master Data, Admin Panel, Vertical Master). The
other five already had a `.rc-back` inside their header and kept it. Its
`.rc-back-link` style lives in recon.css rather than in utilities, so it looks
the same on the pages that load Tailwind and the ones that do not.

**Also corrected:** Billing types, Sales types and Reason rules pointed "back"
at Records, which stopped being their parent when Master Data became a hub.
They now return to Master Data.

The back targets use `{% url %}` via `{% url ... as back_url %}`, not the
hardcoded paths the first pass used.

**Verified** — `rc-section-nav` appears in no rendered page; all 11 screens 200
and every one resolves a back link to the table above; `test_activity_log.py` +
`test_vertical_access_admin.py` **16 passed**.

## 2026-11-14 — Activity rebuilt as a dashboard

Five stat tiles, four charts and the timeline table, all scoped by one filter
row above them. Chart.js is already vendored at `static/lib/chartjs/`; no new
dependency.

**Charts** — activity over time (stacked: uploads / access changes / exports &
edits), what was done, who did it, rows written per vertical.

**Palette** — `#4f46e5` indigo, `#ea580c` orange, `#0d9488` teal, validated
against a white card surface on the all-pairs list: worst CVD ΔE **13.8**,
worst normal-vision ΔE **27.1**, every slot ≥ 3:1 contrast, all checks PASS.
Only the stacked timeline uses all three (three series, one plot, legend
shown); the three ranked charts are single-series and take slot 1 for every
bar — a value ramp there would double-encode bar length as hue.

### Three bugs found while building it

**1. Django put the ordering field in the GROUP BY.** Every
`.values(...).annotate(...)` ran on a queryset already carrying
`order_by("-created_at")`, so grouping became one row per record — 48 groups
where there were 6. The per-bucket dict then *assigned* rather than
accumulated, keeping only the last value. The timeline read **2 uploads over a
year** against 48 actual. Fixed with `.order_by()` before every aggregate and
`+=` in the bucket map. Verified: 30-day and 365-day windows now both report
48, 7-day reports 1, matching the rows.

**2. `ReconImportJob.vertical_name` is empty on all 48 existing jobs** (every
kind), so "rows per vertical" could never draw. Re-sourced from `ReconRunItem`
via its monthly run — the same data the Month-wise uploads screen reads. Now
returns MHPL_GJ 5,939 · Haryana 1,850 · TN 1,401 · WB 345 · Delhi 36 · MH 29.

**3. `ReconRunItem.uploaded_at` is NULL on all 9,600 rows**, so scoping that
chart by it returned nothing. Scoped on `monthly_run__created_at` instead,
which `auto_now_add` guarantees. (Worth knowing separately: `_upload_year_options`
also reads `ReconRunItem.uploaded_at`, so it contributes nothing there either —
the year list comes entirely from `ReconRecord.UploadedAt`.)

**Also:** the "Rows added" tile read `Sum(inserted)` alone and showed **0** for a
month that corrected 9,600 existing documents. Now added + updated.

**Known limitation** — `ReconMonthlyRun.upload_job` is null on all six existing
runs (they came from the 0016 backfill), so the per-vertical chart cannot be
narrowed by person or search for historical data and goes empty under those
filters. It respects the period correctly and will narrow properly for uploads
made from now on, which do set the job.

**Verified** — all 11 pages 200; filters scope every chart (kind=access → all
zero, kind=other → 3, q=Sept → 2); `test_activity_log.py` +
`test_vertical_access_admin.py` **16 passed**.

## 2026-11-14 — Platform alignment, filing-summary tiles, vertical guard, back control

### UI now matches the NexGen platform
Central, deterministic (scripted, every substitution counted):

| Change | Count |
|---|---|
| `slate-` -> `gray-` (the platform's `--neutral-*` ramp IS Tailwind gray) | 565 |
| Template font sizes up one step (12->13, 13->14, 15->16) | 237 |
| `recon.css` font sizes up one step | 116 |
| `emerald-` -> `green-` (`--success #22c55e` = green-500 exactly) | 40 |
| `rose-` -> `red-` (`--danger #ef4444` = red-500 exactly) | 32 |
| Literal indigo/slate/rose hexes -> platform values | 48 |
| `--rc-*` tokens re-pointed at `modern-ui.css` `:root` | 26 |

`brand` is now Meril blue `#0076c8` (`--primary`), shadows and radii come from
`--shadow-*` / `--radius-*`, and `--rc-bg` is `transparent` so the platform's
own gradient wash shows through instead of being covered by a flat grey.

Then a 12-agent workflow (6 restyle + 6 adversarial verify, one file each) did
the part a sweep cannot: Meril-gradient primary buttons, uppercase pill badges
on 10% tints, 1rem cards. All six files returned safe; the verifiers found and
fixed 12 further defects, including two font sizes that had been silently
*reduced* by duplicate `recon.css` declarations (`.rc-empty i` 2rem->1.6rem,
`.rc-drop-icon` 1.9rem->1.5rem) and `.rc-btn-success` flattened to grey.

**A bug I introduced and the agents caught:** `slate-` -> `gray-` also matched
the substring inside `tran`+`slate-`+`y`, producing `hover:-trangray-y-0.5`.
All occurrences were repaired; 18 translate utilities verified intact. My own
leftover-checker had the same collision and reported false positives until the
pattern was anchored with `(?<![a-zA-Z])`.

### Filing summary
The "Counts and status tiles" strip (six KPI tiles) is removed. `analysis.kpis`
is still computed — the charts and exports read the same object. Also removed
an inline `style="font-size:.7rem"` (11.2px) on the GSTIN chip, under the floor.

### Vertical upload guard — verified, not assumed
Enforcement already existed in four places. It is now **proven** by
`reconciliation/tests/test_vertical_upload_guard.py` (9 tests, all passing):
the picked vertical (view, 403), every row's `EntityName` at read, the same
re-checked at confirm (access can be withdrawn between the two requests), and
`scope_records` for view/export. An inactive vertical is refused even when
assigned.

The messages were rewritten, because one sentence was covering two different
problems with different fixes. A row for a vertical you do not own now says so
and **lists the ones you do**; a row for a vertical you *do* own but did not
pick says "one upload covers one vertical" and names both. Each cites the row
number and ends "Nothing has been imported."

### Admin Panel
Bulk assign moved onto the filter row, right of Status. The controls live in
the GET filter form but are tied back to the POST form with `form=`, the same
mechanism the row checkboxes already used; the form element remains, carrying
only its CSRF token. Proven end to end: assigning a vertical the user lacked
returned "assigned to 1 user(s)" and created the row (rolled back).

### One back control, eleven screens
`.rc-back-link` was 13px muted grey with no top margin, so it sat jammed under
the fixed 70px navbar and read as a caption. It is now a 16px pill in Meril
blue with the arrow in a tinted disc that slides left on hover, plus a
white-on-translucent variant for the dark page header. Records and Landing
stopped hand-rolling their own and use the shared partial.

**Verified** — all 11 pages 200, every back control resolving to its parent;
zero old-ramp references; no text under 13px; all JS hooks present;
`test_vertical_upload_guard` + `test_activity_log` + `test_vertical_access_admin`
**25 passed**.

## 2026-11-15 — Filter audit, Material Rework table pattern, scalability

### Every filter tested, two were broken
Harness in the scratchpad exercises each filter three ways: a baseline, a value
that must narrow, and hostile input that must not 500 — plus a value known to be
ABSENT, which is the only proof a filter is actually wired up rather than just
returning everything.

| Bug | Effect | Fix |
|---|---|---|
| `activity_log?who=abc` | **HTTP 500** — the raw param went into `created_by_id`, and Django raises ValueError on a non-numeric pk | coerce to int, unparseable = "no person chosen" |
| `upload_month` alone | silently did nothing — it was nested inside `if spec.upload_year:` in BOTH `filtered_records` and `historical_upload_items`, so it could never apply without a year | year and month now narrow independently; the warn notice became an info one naming the month |

Everything else is sound: 19 record filters + 8 page-level screens, every
hostile input (SQL injection attempts, `2026-02-31`, month 13, page -1,
500-char strings) returns 200, and all 13 testable filters prove they
discriminate.

### Material Rework's table pattern
Vertical Master is now one table, one row per CODE, carrying a state count and
expanding to its states — the shape of MR's Masters > Vertical tab, where a
vertical row shows a department count and opens to list them. Keyboard
operable, with Expand/Collapse all. The Admin Panel's Verticals column got the
same treatment: a count that opens the member's full list, replacing "three
chips and a +3".

Unlike the MR original, the counts cost nothing: MR calls
`v.departments.count` per row (a query each). Here the view groups rows it has
already fetched and the template counts a list in memory.

### Scalability — measured, not assumed

| | before | after |
|---|---|---|
| Admin Panel, 42 users | **727 queries** | **23** |
| …query growth per user | +17 | **+0** |
| Vertical Master, 156 verticals | 1,931 KB | **813 KB** |
| Admin Panel, 62 users | 875 KB | **557 KB** |
| Admin Panel page time, 62 users | 277 ms | **146 ms** |

**The N+1:** the row loop re-queried `ReconUserAccess` despite
`select_related`, and every `roles.can_view/can_import/can_export/
has_all_verticals` call re-resolved the role from the database — and
`.values_list()`/`.order_by()` on a prefetched manager each bust the prefetch
cache. All of it now computes from data already loaded. Proven **behaviourally
identical** against the roles API across six edge cases (no access row,
revoked, admin, revoked admin, all flags off, upload-only): zero mismatches.

**The page weight:** both screens rendered one dialog PER ROW, each holding the
full vertical list, for a dialog only ever open once. Each is now a single
shared dialog filled from `data-*` on the clicked row; the POST is unchanged
and both round-trips were verified against the database and rolled back.

**Still open:** the Admin Panel has no pagination, so it remains ~7.9 KB per
member (the row itself). Fine to a few hundred; past that it needs paging.
Records grid is already flat — 9 queries and ~180 ms at any page depth.

**Verified** — all 11 pages 200; 25 tests pass; filter audit reports 0 broken.

## 2026-11-15 — Vertical picker: choose a code, then its states

The flat checkbox box listed every state of every code at once. Fine at one
code; with MDPL, MHPL and MMIPL now in the master it was a cramped scrolling
panel, and it gets worse with every code added.

New shared partial `templates/reconciliation/_vertical_picker.html`, used by
BOTH the add-a-user form and the Edit-access dialog, so the two cannot drift:

* a **Vertical dropdown** listing each code with its state count, plus
  "Show every vertical";
* the states of the chosen code only, with per-code **Select all / Clear**;
* a **Selected (n)** chip row underneath, listing everything ticked across all
  codes, each chip removable.

Two decisions worth keeping:

**Hidden is not unticked.** Every checkbox stays in the DOM, so a selection
made under MHPL survives switching to MDPL and both post together. A picker
that dropped the first set on switching would be worse than the box it
replaced. Verified by posting `MHPL_GJ, MDPL_WB, MMIPL_GJ` — three different
codes in one submit — and reading back exactly those three.

**Nothing chosen is ever invisible.** Because most options are off-screen, the
chip row shows the full selection whichever code is displayed.

Also fixed while here: `fill()` in access_admin.js did
`document.querySelectorAll('.js-access-vertical')`. Both pickers now share that
markup, so opening the Edit dialog would have cleared whatever was ticked in
the add form. Scoped to the dialog.

**Verified** — 2 pickers, 3 code options each, all 6 groups hidden until a code
is chosen, 26 checkboxes still named `verticals`, only the dialog's 13 tagged
`js-access-vertical`; cross-code save stores exactly what was ticked; 25 tests
pass; all 11 pages 200.

## 2026-11-15 — The Vertical filter on the records screen was always empty

Spotted from a screenshot: the dropdown labelled **Vertical** offered one
entry, "All vendors", and nothing else.

**Cause.** `_vendor_options()` in views.py was pre-re-key code:

```python
allowed = set(roles.available_verticals(user).values_list("name", flat=True))
options = [o for o in _counted(_records(user), "EntityGstin", ...)
           if o["value"] in allowed]
```

It counted **EntityGstin** (`24AAHCM1406E1Z1`) and kept only values present in
a set of **vertical names** (`MHPL_GJ`). Those sets cannot intersect, so the
list was empty every time — confirmed by calling it directly: 0 options.

The filter behind it was fine all along; `filters.py` matches on `EntityName`.
Only the list of things to pick was broken, so nobody could filter by vertical
from the records screen at all.

**Fix.** Renamed to `_vertical_options()` and counted over the column the
filter actually uses. No intersection with the master: `_records()` is already
scoped to what the user may see, and a vertical deactivated in the master still
has records behind it — dropping it from the list would leave those rows
visible in the grid but impossible to filter to.

**Also corrected, same stale vocabulary:** the placeholder in recon.js and in
dashboard.html ("All vendors" -> "All verticals"), and the filter summary
sentence in filters.py ("vendor MHPL_GJ" -> "vertical MHPL_GJ").

**Verified** — 6 options now render on both the records screen and the filing
summary; picking them returns 36 / 5,939 / 1,850 rows, matching the dump counts
exactly; no "All vendors" anywhere; 25 tests pass; all 11 pages 200.

Worth knowing: only MHPL appears, because only MHPL has records. MDPL and
MMIPL are in the master but have no data yet, so they are deliberately absent —
every option in that list returns rows.

## 2026-11-16 — Vertical Master is parent-code only

Supersedes the earlier state-grouped Vertical Master notes above.

**Requested outcome:** State/province is not an access boundary. The master
contains `MHPL`, `MDPL`, etc.; assigning `MHPL` lets a person see and upload
`MHPL_GJ`, `MHPL_MH`, and every future `MHPL_*` source row.

| Region | Previous issue | Change |
|---|---|---|
| Add vertical dialog | Required a State dropdown and produced `CODE_State` | Contains only one parent-code field; helper text makes all-state coverage explicit. |
| Vertical list | Expanded code rows into child state entries | One row per parent code, with coverage and activation controls. |
| Stored master data | Multiple state rows represented one vertical | Migration consolidates them into one parent row and repoints assignments. |

The dump's `EntityName` values are retained unchanged for source audit. Access
continues to expand from the parent code at query/import time, so newly arriving
state data is covered without creating another master row or editing a user.

**Rollback:** Revert the parent-master migration and the Vertical Master files
as one change set before deploying it; do not roll back only the UI after the
data migration has run.
