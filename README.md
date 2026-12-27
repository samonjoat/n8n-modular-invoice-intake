# n8n Modular Invoice Intake: Monolith vs. Sub-Workflows

A production-style **B2B Vendor Invoice & Exception Intake** automation built twice and **live-verified on self-hosted n8n 2.x** using 100% synthetic data (**Northwind Supply Co.**):

1. **[monolith/invoice-intake-monolith.json](monolith/invoice-intake-monolith.json)** — every channel, check, approval queue, ledger write, and alert wired onto one canvas.
2. **[modular-folder/](modular-folder/)** — the exact same business rules split into an n8n Folder with **1 thin orchestrator + 5 typed-contract sub-workflows + 1 dedicated Error Workflow**, each with a local `#5032` Manual Trigger test wrapper and explicit seam error isolation (`continueErrorOutput`).

## Measured Architecture & Live n8n Comparison

Every structural metric comes directly from `scripts/validate_workflows.py`, and the batch outcomes below were verified both in Node.js (`scripts/run_logic_tests.mjs`) and **live via webhook execution on self-hosted n8n 2.x**:

| Metric | Monolith (1 workflow) | Modular Folder (7 workflows) |
|---|---:|---:|
| Total nodes (with sticky notes) | 47 (43 logic, 4 notes) | 69 (62 logic, 7 notes) |
| Largest single canvas | 43 logic nodes, 6 branches | 16 logic nodes, 2 branches |
| Largest single worker sub-workflow | n/a | 9 logic nodes, 1 branch |
| Typed input contracts (`Define using fields below`) | 0 | 5 / 5 sub-workflows (0 `Accept all data`) |
| Standalone per-stage test wrappers | 0 | 5 / 5 sub-workflows (`Manual Trigger` + `Test Input`) |
| Seam error isolation (`continueErrorOutput`) | 0 | 5 / 5 parent calls + dedicated `Error Workflow` |
| Shared reusable alert workflow | No (inline) | Yes (`05-sub-ops-notifier` called by orchestrator and `99-error-workflow`) |
| **Live n8n: 8 core synthetic scenarios** | Single clean invoice S01: `HTTP 200` (`success`) | **`HTTP 200` (`success`) — 8/8 handled (`1` posted, `3` review, `2` rejected, `1` duplicate, `1` isolated outage)** |
| **Live n8n: 25-invoice mixed batch (2 ledger timeouts)** | **Execution `error` (`LEDGER_GATEWAY_TIMEOUT`) — only 2 duplicates replied (`HTTP 409`), 23 invoices stranded (0 posted, 0 queued, 11 email/portal invoices never started)** | **`HTTP 200` (`success`, 15.3s) — 25/25 handled (`8` posted, `7` human review, `6` rejected, `2` duplicates blocked, `2` outages isolated & alerted)** |

Splitting does **not** shrink total node count — it adds **19 logic nodes of seam scaffolding** (typed triggers, local test inputs, pinned `Return Contract` nodes, batch summary, seam error capture, and the Error Workflow). What those 19 nodes buy is a 63% smaller largest canvas, one-click per-stage testing, reusable alerts, and true mid-batch fault isolation.

## What the Business Pipeline Actually Does

All data is fictional (`fixtures/vendors.json`, `fixtures/purchase-orders.json`, `fixtures/invoices.json`, `fixtures/batch-25-invoices.json`).

1. **`01-sub-normalize-and-validate.json`** — Normalizes `vendor_id`, `invoice_number`, `po_number`, and `currency`; validates real calendar ISO dates (catching invalid dates like `2026-13-45`); recomputes line-item totals in integer cents (`qty * unit_price + tax == total`) so arithmetic mismatches and floating-point drift never slip through.
2. **`02-sub-vendor-and-duplicate-check.json`** — Computes a normalized idempotency key (`VENDOR_ID::INVOICE_NUMBER`, catching whitespace/casing duplicates like `"  inv-2026-0101  "`) scoped per `batch_run_id` in workflow static data, and flags unknown, suspended, or bank-change-pending vendors.
3. **`03-sub-po-match-and-route.json`** — Runs 3-way PO matching against open POs (SKU presence, quantity limits, unit-price tolerance of `±2%` or `$50` cap) and enforces the `$2,500` auto-approval ceiling, routing exceptions into `FRAUD_AND_COMPLIANCE`, `PROCUREMENT_VARIANCE`, or `FINANCE_CONTROLLER`.
4. **`04-sub-ledger-and-approval-dispatch.json`** — Posts balanced debit/credit ledger entries for clean auto-approved invoices or stages a human-approval packet (exceptions never auto-approve). Supports `simulate_ledger_failure: true` to test mid-batch downstream timeouts.
5. **`05-sub-ops-notifier.json`** — Shared notification formatter tagging every alert with `correlation_id`, `severity`, `dispatch_status`, `reason_codes`, and `failed_stage`, reused by both the orchestrator and the Error Workflow.
6. **`99-error-workflow-invoice-ops.json`** — Dedicated `Error Trigger` workflow capturing unhandled runtime crashes across the folder.

## 8 Core Synthetic Test Scenarios

| Scenario | Input Condition | Expected Decision | Expected Dispatch |
|---|---|---|---|
| `S01_CLEAN_AUTO_APPROVE` | Clean invoice (`$1,738.80`), matches `PO-2026-4401` | `AUTO_APPROVE` | `POSTED_TO_LEDGER` |
| `S02_OVER_THRESHOLD_REVIEW` | Clean invoice (`$4,860.00`), exceeds `$2,500` cap | `HUMAN_REVIEW` | `QUEUED_FOR_APPROVAL` |
| `S03_MATH_DISCREPANCY_REJECT` | Stated total `$100` higher than `lines + tax` | `REJECT_INVALID` | `REJECTED_BEFORE_MATCH` |
| `S04_DUPLICATE_WHITESPACE_BLOCK` | Lowercase/padded duplicate of `S01` (`"  inv-2026-0101  "`) | `BLOCK_DUPLICATE` | `BLOCKED_IDEMPOTENCY` |
| `S05_SUSPENDED_VENDOR_BANK_HOLD` | Vendor `VEND-104` suspended + unverified bank change | `HUMAN_REVIEW` | `QUEUED_FOR_APPROVAL` |
| `S06_PO_PRICE_VARIANCE_REVIEW` | Unit price `$56.50` vs. PO `$50.00` (`+13%` variance) | `HUMAN_REVIEW` | `QUEUED_FOR_APPROVAL` |
| `S07_MALFORMED_PAYLOAD_REJECT` | Empty `po_number` + invalid date `2026-13-45` | `REJECT_INVALID` | `REJECTED_BEFORE_MATCH` |
| `S08_DOWNSTREAM_LEDGER_OUTAGE` | Clean invoice with `simulate_ledger_failure: true` | `AUTO_APPROVE` | `ISOLATED_STAGE_ERROR` (monolith crashes) |

## Run Local Verification (No API Keys Required)

Requirements: Python 3.10+ and Node.js 18+.

```bash
# 1. Validate n8n JSON structure, node typeVersions, connections, typed contracts, and seam isolation
python scripts/validate_workflows.py

# 2. Execute the actual Code-node JavaScript extracted from both monolith and modular JSONs
node scripts/run_logic_tests.mjs
```

To regenerate the workflow JSONs cleanly from `scripts/generate_workflows.py`:

```bash
python scripts/generate_workflows.py
```

## Importing Into Live n8n 2.x (5-Minute Setup)

1. In n8n, create a folder named **Invoice Intake (Modular)** and import all 7 JSON files from `modular-folder/`.
2. Open `00 — Invoice Intake Orchestrator` and point each of the five `Call 01..05` (`Execute Sub-workflow`) nodes at the imported IDs of `01..05` (replacing the `REPLACE_WITH_*` placeholders).
3. Open `99 — Error Workflow` and point its `Call 05 Ops Notifier` node at `05 — Sub: Ops Notification Dispatcher`.
4. In Workflow Settings for `00..05`, set **Error Workflow** to `99 — Error Workflow`.
5. **Publish bottom-up (required in n8n 2.x):** activate `05`, `01`, `02`, `03`, `04`, and `99` **before** activating `00 — Invoice Intake Orchestrator` (n8n 2.x refuses to publish a parent workflow that references unpublished sub-workflows).
6. Test any sub-workflow (`01` through `05`) standalone by clicking **Execute workflow** (uses its built-in Manual Trigger + `Test Input`), or POST `fixtures/batch-25-invoices.json` inside `{"batch_run_id":"test-1","invoices":[...]}` to `/webhook/northwind-invoice-modular`.

## Scope Notes

- **Synthetic data only:** All vendors, POs, invoices, and ledger entries are invented; no live ERP, Slack, or email credentials are required to import, inspect, or execute the workflows.

## License

MIT — see [LICENSE](LICENSE).
