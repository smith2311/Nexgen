# Requirements checklist — order-to-delivery reporting (section 1)

Status key: **Done** = implemented and its tests pass · **Config** = implemented, with the uncertain
part left to data the business maintains · **Blocked** = waiting on a decision (see
[ASSUMPTIONS.md](ASSUMPTIONS.md)) · **Phase 2** = deliberately not built.

Tests: `export_e2c/tests.py` — 57 tests. Last run 30 Sep 2026: all pass on SQLite
(`core.settings_test`) and on Postgres, with every migration replayed. A dashboard was also
generated from the four real files in `media/E2C/Files` (2,213 order lines, 579 shipments) and
checked in the browser.

| # | Requirement | Status | Where | Tests |
|---|-------------|--------|-------|-------|
| 1 | One report of each order's progress: order → allocation → PFI → billing → dispatch → delivery | Done | Dashboard → Order lines (journey strip, line journey dialog) | `E2ETests`, `SessionTests.test_four_files_make_a_stored_session` |
| 2 | Only the four files are uploaded; one simple page asks for them | Done | Generate (`/e2e/`) — four boxes, empty box reuses the last file | `SessionTests`, `ViewTests.test_generate_from_the_page_then_every_screen_renders` |
| 3 | Each generated output kept as a session, like the billing dashboard | Done (A-12, A-13) | Saved dashboards list; dashboard picker; delete | `SessionTests.test_an_older_session_never_changes`, `…test_deleting_a_session_keeps_files_another_session_uses`, `ViewTests.test_only_creator_or_admin_deletes_a_session` |
| 4 | Every shipment's status visible | Done (A-19) | Dashboard → Shipments (stage, Merigate status, ETA passed, linked order lines) | `ViewTests.test_stage_filter_ageing_and_shipments_tab`, `E2ETests.test_shipment_stage_and_status_tidy` |
| 5 | Input: Maximum SAP Allocation (header on row 2, stock list on Sheet2) | Done (A-16) | box 2 | `RealLayoutTests.test_maximum_sap_allocation`, `IngestTests.test_allocation_sheet_found_behind_an_empty_first_row_and_before_a_stock_sheet` |
| 6 | Input: Billing for Automation, PFI (F5) and invoice (ZBUT) | Config (A-17) | box 3; Settings → Billing types | `E2ETests.test_invoice_billing_types_come_from_settings`, `OwnerAndSettingsTests.test_billing_types_are_cleaned_and_may_not_overlap` |
| 7 | Input: Merigate Export Shipment Master (an HTML table saved as .xls) | Done | box 4 | `HtmlTableTests` (4 tests), `RealLayoutTests.test_export_shipment_master` |
| 8 | Input: All Order Dump | Done (A-1, A-18) | box 1 | `RealLayoutTests.test_all_order_dump` |
| 9 | Upload validation, errors reported by row; wrong file in a box explained | Done | the box shows the problem; file page → Row issues (+ download) | `RowIssueTests`, `ViewTests.test_failed_generate_shows_the_file_problem`, `SessionTests.test_a_file_in_the_wrong_box_says_where_it_belongs` |
| 10 | Repeated imports safe and traceable | Done | per-upload rows, SHA-256 reuse, upload audit | `SessionTests.test_the_same_file_again_reuses_its_upload` |
| 11 | Columns may be added, moved or renamed without breaking an upload | Done | header-name matching + full row JSON | `HeaderMatchingTests`, `IngestTests.test_columns_in_any_order_kept_as_json_in_file_order` |
| 12 | Link records by order number + code | Done | `services/e2e.py` | `E2ETests.test_values_and_no_join_fan_out`, `…test_build_reads_only_the_named_uploads` |
| 13 | Several PFIs → **maximum PFI number**, not latest date | Done | `services/e2e._billing_by_key` | `E2ETests.test_highest_pfi_number_brings_its_own_date_and_value`, `DemoDataTests` |
| 14 | Track batch; no batch-level matching assumed | Done | *Batches* column | `E2ETests.test_highest_pfi_number_brings_its_own_date_and_value` |
| 15 | Allocation from an alternate location / FG code | Done (A-16) + Config (A-4) | allocation file's Alternate Location; Settings → Alternate FG Codes; *Allocated From* | `E2ETests.test_alternate_location_counts_as_allocated_and_next_month_wip_as_wip`, `AlternateCodeTests` |
| 16 | Orders without a stock location generate no PFI | Blocked (D-3) | — | — |
| 17 | Subsidy orders bypass PFI, straight to invoice | Done (A-5) | step 5 vs 4/6 | `E2ETests.test_step_rules` |
| 18 | Pending quantity and value per order line | Done | dashboard + export | `E2ETests.test_values_and_no_join_fan_out` |
| 19 | Invoice → dispatch and invoice → AWB timing | Done | TAT columns; line dialog | `E2ETests.test_delivered_with_blank_status_is_step_1_and_tats` |
| 20 | Identify unresolved / ageing items visually | Config (A-10) | Age column, amber/red rows, KPIs; ETA passed on shipments | `ViewTests.test_stage_filter_ageing_and_shipments_tab`, `OwnerAndSettingsTests.test_ageing_thresholds_come_from_settings` |
| 21 | Status buckets and owners — one status and one owner per line | Done (A-2, A-3: the rules agreed on 1 Oct 2026, matching the business's corrected review on all 2,213 lines); new buckets Blocked (D-3) | Settings → Status rules; Overview → Who needs to act | `E2ETests.test_step_rules`, `RuleConfigTests.test_agreed_rules_migration_relabels_stored_lines_and_keeps_aliases` |
| 22 | Role-based access, each owner sees their pending items | Config (A-11); matrix Blocked (D-4) | Settings → Owner teams; *My pending items* | `OwnerAndSettingsTests.test_my_pending_items_show_only_my_teams_open_lines` |
| 23 | Compare the report with the manual Excel baseline | Done | Dashboard → Compare with the manual tracker | `BaselineTests` |
| 24 | Flag incorrect status calculations with supporting calculations | Done | results carry step, reason and inputs | `BaselineTests.test_compare_with_aliases_owner_suffix_merged_rows_and_both_missing_sides` |
| 25 | Permissions enforced server-side | Done | `access.py`, view decorators | `ViewTests`, `OwnerAndSettingsTests.test_settings_need_admin`, `…test_reference_lists_need_admin_and_can_be_downloaded` |
| 26 | Transactions where nothing may half-complete | Done | each file read, each dashboard store and each settings save is atomic | `OwnerAndSettingsTests.test_invalid_settings_save_nothing` |
| 27 | Seed data and setup commands | Done | `setup_e2c`, `e2c_generate`, `e2c_demo_data` (demo files in the real layouts) | `DemoDataTests` |
| 28 | Merigate API integration | Phase 2 | the upload is the interface | — |

## Outbound scanning and delivery management (section 2)

This belongs to the existing **Meril-V** module (`merilv/`), which Smith develops. **Decision
(30 Sep 2026): Meril-V is not changed in this work.** Below is the gap analysis, recorded for
whoever takes these items up. Evidence is file:line in `merilv/` as of commit `e7cb6de1`.

| # | Requirement | Meril-V today |
|---|-------------|---------------|
| 1 | Focus before scanning; results scoped to the focus | Built (`views._focus_gate`). Search stays session-wide on purpose (commit 968d4938). |
| 2 | Block finish on an incomplete scan | Built. Overridable by "proceed anyway" or `Entity.allow_partial_export`. |
| 3 | Visible popup: wrong delivery / duplicate serial / malformed string | Built (`services/outbound.ERROR_TITLE`). |
| 4 | Serial and material code in popup and log | Partial. Log has both; the popup has no material-code line. |
| 5 | Total / scanned / pending, incl. finished and partial states | Partial. The finished record stores line and scan counts, not required units. |
| 6 | Finish a delivery only once | Built per session (DB constraint). A re-uploaded dump in a new session can finish the same delivery again. |
| 7 | After finish: read-only, admin-only edit | Read-only built. Editing is open to every tier "at the client's instruction" (commit 4ea94423). **Conflicts with the notes.** |
| 8 | Save in place between deliveries | Built. |
| 9 | No accidental "Partial Dispatch" | Partial. On a shortfall "proceed anyway" is pre-ticked, so a second press finishes partial; the bulk "Force" box is never reset. |
| 10 | Reset the form when the customer changes | Built for the Finish form; the bulk-finish form keeps its values. |
| 11 | Viewer / Picker / Manager / Admin; role change applies; no leftover access | Partial. The `scan` / `finish_delivery` / `upload_dump` matrix ticks are not enforced; the UI reads roles at page load; legacy groups survive a role change; a Manager is badged "Picker". |
| 12 | Admin edit/delete; Picker batch + serial, no delete | Partial. Pickers may clear all scans on a delivery (a recorded, deliberate choice). |
| 13 | BT Transfer + Outbound under one label; Inbound, Monitoring separate | Partial. Inbound shares the scan tab bar "as drawn". |
| 14 | Log and errors in the scan view; no jump to top | Built. |
| 15 | Invoice export only for completed deliveries | Partial. The console export is gated; the Delivery History export is not. Short deliveries are invoiceable on purpose. |
| 16 | Delivery date blank; CURR = INR | Date blank: built. CURR carries the courier-partner code "per the MOM". **Conflicts with the notes.** |
| 17 | M1 = Air, M2 = Road/Surface in exports | Built, hard-coded in `merilv/transit.py`; Rail → M1. The full mapping is still to be confirmed (not configurable). |
| 18 | Editing a courier updates rather than duplicates | Edit and import upsert. A manual *Add* with an existing code + plant still creates a duplicate. |
| 19 | Docket: same customer ok, different customer rejected, one active session | Partial. A pending-courier row in another session does not retire a docket (deliberate); blank customer codes compare as equal. |
| 20 | Life Sciences: no serial UI, zero-serial | Not done. Batch-managed entities get running BATCH+001 serials (deliberate). **Conflicts with the notes.** |
| 21 | Phase 2: mobile picker login, dump auto-assignment, SAP serial validation, VL06 / stock integrations | Not built, correctly. |

Meril-V's own tests are pytest files in `merilv/tests/`. CI does not run them, and the older
73-file suite was deleted in commit 25a83417 (recoverable from 1e10f378).
