#!/usr/bin/env python3
"""
Deterministic generator for n8n-modular-invoice-intake.

Generates both:
  1. monolith/invoice-intake-monolith.json
  2. modular-folder/00..05 + 99-error-workflow-invoice-ops.json

Designed and verified for live n8n v2.x execution:
- Webhook v2 payloads ($json.body) and Manual Trigger payloads both unwrap cleanly.
- Every Code node runs in runOnceForEachItem mode so multi-invoice batches process every item.
- Execute Sub-workflow typed contracts declare exact n8n types (string, number, boolean, array)
  matching Execute Sub-workflow Trigger definitions.
- Idempotency deduplication scopes per batch_run_id in n8n static data so repeated live runs
  stay isolated and deterministic.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDORS = json.loads((ROOT / "fixtures" / "vendors.json").read_text(encoding="utf-8"))
POS = json.loads((ROOT / "fixtures" / "purchase-orders.json").read_text(encoding="utf-8"))
CORE_INVOICES = json.loads((ROOT / "fixtures" / "invoices.json").read_text(encoding="utf-8"))

ERROR_WORKFLOW_PLACEHOLDER_ID = "REPLACE_WITH_99_ERROR_WORKFLOW_ID"
SUB_WORKFLOW_PLACEHOLDERS = {
    "01": "REPLACE_WITH_01_NORMALIZE_VALIDATE_ID",
    "02": "REPLACE_WITH_02_VENDOR_DUPLICATE_ID",
    "03": "REPLACE_WITH_03_PO_MATCH_ROUTE_ID",
    "04": "REPLACE_WITH_04_LEDGER_DISPATCH_ID",
    "05": "REPLACE_WITH_05_OPS_NOTIFIER_ID",
}


def stable_uuid(key: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://snnaeto.com/n8n-modular-invoice-intake/{key}"))


def node(
    wf_key: str,
    name: str,
    ntype: str,
    tver: int | float,
    pos: list[int],
    params: dict,
    extra: dict | None = None,
) -> dict:
    obj = {
        "id": stable_uuid(f"{wf_key}::{name}"),
        "name": name,
        "type": ntype,
        "typeVersion": tver,
        "position": pos,
        "parameters": params,
    }
    if extra:
        obj.update(extra)
    return obj


def code_node(wf_key: str, name: str, pos: list[int], js_code: str, mode: str = "runOnceForEachItem") -> dict:
    return node(wf_key, name, "n8n-nodes-base.code", 2, pos, {"mode": mode, "jsCode": js_code})


def sticky(wf_key: str, name: str, pos: list[int], width: int, height: int, content: str, color: int = 4) -> dict:
    return node(
        wf_key,
        name,
        "n8n-nodes-base.stickyNote",
        1,
        pos,
        {"content": content, "width": width, "height": height, "color": color},
    )


def set_node(wf_key: str, name: str, pos: list[int], assignments: list[tuple[str, str, object]], include_other: bool = False) -> dict:
    items = [
        {
            "id": stable_uuid(f"{wf_key}::{name}::{field}"),
            "name": field,
            "type": ftype,
            "value": val,
        }
        for field, ftype, val in assignments
    ]
    params: dict = {
        "assignments": {"assignments": items},
        "options": {},
    }
    if include_other:
        params["includeOtherFields"] = True
    return node(wf_key, name, "n8n-nodes-base.set", 3.4, pos, params)


def if_equals_node(wf_key: str, name: str, pos: list[int], left_expr: str, right_val: str) -> dict:
    return node(
        wf_key,
        name,
        "n8n-nodes-base.if",
        2.2,
        pos,
        {
            "conditions": {
                "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict"},
                "conditions": [
                    {
                        "id": stable_uuid(f"{wf_key}::{name}::cond"),
                        "leftValue": left_expr,
                        "rightValue": right_val,
                        "operator": {"type": "string", "operation": "equals"},
                    }
                ],
                "combinator": "and",
            },
            "options": {},
        },
    )


def switch_equals_node(wf_key: str, name: str, pos: list[int], left_expr: str, cases: list[tuple[str, str]]) -> dict:
    rules = []
    for output_key, right_val in cases:
        rules.append(
            {
                "conditions": {
                    "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict"},
                    "conditions": [
                        {
                            "id": stable_uuid(f"{wf_key}::{name}::{output_key}"),
                            "leftValue": left_expr,
                            "rightValue": right_val,
                            "operator": {"type": "string", "operation": "equals"},
                        }
                    ],
                    "combinator": "and",
                },
                "renameOutput": True,
                "outputKey": output_key,
            }
        )
    return node(
        wf_key,
        name,
        "n8n-nodes-base.switch",
        3,
        pos,
        {"rules": {"values": rules}, "options": {"fallbackOutput": "extra"}},
    )


def execute_workflow_node(
    wf_key: str,
    name: str,
    pos: list[int],
    target_id: str,
    typed_fields: list[tuple[str, str, str]],
) -> dict:
    """typed_fields: list of (field_name, field_type, expression)."""
    field_map = {k: expr for k, _, expr in typed_fields}
    schema = [
        {
            "id": k,
            "displayName": k,
            "required": False,
            "defaultMatch": False,
            "display": True,
            "canBeUsedToMatch": True,
            "type": ftype,
        }
        for k, ftype, _ in typed_fields
    ]
    return node(
        wf_key,
        name,
        "n8n-nodes-base.executeWorkflow",
        1.2,
        pos,
        {
            "workflowId": {"__rl": True, "value": target_id, "mode": "id"},
            "workflowInputs": {
                "mappingMode": "defineBelow",
                "value": field_map,
                "matchingColumns": [],
                "schema": schema,
                "attemptToConvertTypes": False,
                "convertFieldsToString": False,
            },
            "options": {"waitForSubWorkflow": True},
        },
        extra={"onError": "continueErrorOutput"},
    )


def wire(connections: dict, src: str, tgt: str, out_idx: int = 0, in_idx: int = 0) -> None:
    port = connections.setdefault(src, {}).setdefault("main", [])
    while len(port) <= out_idx:
        port.append([])
    port[out_idx].append({"node": tgt, "type": "main", "index": in_idx})


# ---------------------------------------------------------------------------
# Shared JavaScript Code-node bodies (identical business rules in monolith & modular)
# ---------------------------------------------------------------------------

JS_UNWRAP_INCOMING = r"""
const first = $input.first()?.json || {};
const payload = (first.body && typeof first.body === 'object') ? first.body : first;
const batchRunId = String(payload.batch_run_id || first.batch_run_id || `run-${Date.now()}`);

let list;
if (Array.isArray(payload)) {
  list = payload;
} else if (Array.isArray(payload.invoices)) {
  list = payload.invoices;
} else {
  list = [payload];
}

return list.map((inv) => ({
  json: {
    ...inv,
    batch_run_id: String(inv.batch_run_id || batchRunId),
  },
}));
""".strip()

JS_STAGE_1_NORMALIZE_VALIDATE = r"""
const raw = $input.item.json || {};

function isValidIsoDate(str) {
  if (typeof str !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(str.trim())) return false;
  const [y, m, d] = str.trim().split('-').map(Number);
  if (m < 1 || m > 12 || d < 1 || d > 31) return false;
  const dt = new Date(Date.UTC(y, m - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
}

function toCents(val) {
  const num = Number(val);
  if (!Number.isFinite(num)) return NaN;
  return Math.round(num * 100);
}

const batch_run_id = String(raw.batch_run_id || 'default-run').trim();
const correlation_id = String(raw.correlation_id || `corr-${Date.now()}`).trim();
const source_channel = String(raw.source_channel || 'webhook').trim().toLowerCase();
const vendor_id = String(raw.vendor_id || '').trim().toUpperCase();
const invoice_number = String(raw.invoice_number || '').trim().toUpperCase();
const po_number = String(raw.po_number || '').trim().toUpperCase();
const invoice_date = String(raw.invoice_date || '').trim();
const due_date = String(raw.due_date || '').trim();
const currency = String(raw.currency || '').trim().toUpperCase();
const rawLines = typeof raw.lines === 'string' ? JSON.parse(raw.lines) : raw.lines;
const lines = Array.isArray(rawLines) ? rawLines : [];

const reason_codes = [];
const required = { vendor_id, invoice_number, po_number, invoice_date, due_date, currency };
for (const [k, v] of Object.entries(required)) {
  if (!v) {
    if (!reason_codes.includes('MISSING_REQUIRED_FIELD')) reason_codes.push('MISSING_REQUIRED_FIELD');
  }
}
if (lines.length === 0 && !reason_codes.includes('MISSING_REQUIRED_FIELD')) {
  reason_codes.push('MISSING_REQUIRED_FIELD');
}

if ((invoice_date && !isValidIsoDate(invoice_date)) || (due_date && !isValidIsoDate(due_date))) {
  reason_codes.push('INVALID_ISO_DATE');
}

let computed_subtotal_cents = 0;
let math_valid = true;
const normalized_lines = [];

for (const line of lines) {
  const qty = Number(line.qty);
  const unit_price_cents = toCents(line.unit_price);
  const sku = String(line.sku || '').trim().toUpperCase();
  if (!sku || !Number.isFinite(qty) || qty <= 0 || !Number.isFinite(unit_price_cents) || unit_price_cents < 0) {
    math_valid = false;
  } else {
    const line_cents = Math.round(qty * unit_price_cents);
    computed_subtotal_cents += line_cents;
    normalized_lines.push({
      sku,
      qty,
      unit_price: Number((unit_price_cents / 100).toFixed(2)),
      line_total: Number((line_cents / 100).toFixed(2)),
    });
  }
}

const tax_cents = toCents(raw.tax_amount ?? 0);
const total_cents = toCents(raw.total_amount);

if (!math_valid || !Number.isFinite(tax_cents) || !Number.isFinite(total_cents) || (computed_subtotal_cents + tax_cents !== total_cents)) {
  reason_codes.push('TOTAL_MATH_MISMATCH');
}

const idempotency_key = `${vendor_id}::${invoice_number}`;
const decision = reason_codes.length > 0 ? 'REJECT_INVALID' : 'VALID_FOR_CHECK';

return {
  json: {
    batch_run_id,
    scenario_id: raw.scenario_id || null,
    correlation_id,
    source_channel,
    vendor_id,
    invoice_number,
    po_number,
    invoice_date,
    due_date,
    currency,
    subtotal_amount: Number((computed_subtotal_cents / 100).toFixed(2)),
    tax_amount: Number.isFinite(tax_cents) ? Number((tax_cents / 100).toFixed(2)) : 0,
    total_amount: Number.isFinite(total_cents) ? Number((total_cents / 100).toFixed(2)) : 0,
    lines: normalized_lines,
    idempotency_key,
    simulate_ledger_failure: Boolean(raw.simulate_ledger_failure === true || raw.simulate_ledger_failure === 'true'),
    decision,
    reason_codes,
  }
};
""".strip()

JS_STAGE_2_VENDOR_DUPLICATE = f"""
const VENDORS = {json.dumps(VENDORS, indent=2)};

const inv = $input.item.json || {{}};
const runId = String(inv.batch_run_id || 'default-run');
const seenList = Array.isArray(inv.seen_idempotency_keys) ? inv.seen_idempotency_keys : [];
const useStatic = seenList.length === 0 && typeof $getWorkflowStaticData === 'function';
const seenSet = new Set(seenList);

let store = null;
if (useStatic) {{
  store = $getWorkflowStaticData('global');
  if (!store.seen_by_run || typeof store.seen_by_run !== 'object') store.seen_by_run = {{}};
  if (!Array.isArray(store.seen_by_run[runId])) store.seen_by_run[runId] = [];
  for (const k of store.seen_by_run[runId]) seenSet.add(k);
  const runKeys = Object.keys(store.seen_by_run);
  if (runKeys.length > 20) {{
    for (const oldKey of runKeys.slice(0, runKeys.length - 20)) delete store.seen_by_run[oldKey];
  }}
}}

const idempotency_key = String(inv.idempotency_key || `${{inv.vendor_id}}::${{inv.invoice_number}}`).trim().toUpperCase();
if (seenSet.has(idempotency_key)) {{
  return {{
    json: {{
      ...inv,
      idempotency_key,
      is_duplicate: true,
      vendor_status: 'DUPLICATE_SHORT_CIRCUIT',
      decision: 'BLOCK_DUPLICATE',
      reason_codes: ['DUPLICATE_INVOICE_KEY'],
    }}
  }};
}}

if (useStatic) {{
  store.seen_by_run[runId].push(idempotency_key);
}}

const vendor = VENDORS.find((v) => v.vendor_id === inv.vendor_id);
const vendor_flags = [];
if (!vendor) {{
  vendor_flags.push('VENDOR_NOT_FOUND');
}} else {{
  if (vendor.status !== 'ACTIVE') vendor_flags.push('VENDOR_SUSPENDED');
  if (vendor.bank_change_pending) vendor_flags.push('BANK_CHANGE_UNVERIFIED');
  if (vendor.currency !== inv.currency) vendor_flags.push('VENDOR_CURRENCY_MISMATCH');
}}

return {{
  json: {{
    ...inv,
    idempotency_key,
    is_duplicate: false,
    vendor_name: vendor ? vendor.legal_name : 'UNKNOWN',
    vendor_status: vendor ? vendor.status : 'NOT_FOUND',
    bank_change_pending: vendor ? Boolean(vendor.bank_change_pending) : false,
    vendor_flags,
    decision: 'READY_FOR_PO_MATCH',
    reason_codes: vendor_flags,
  }}
}};
""".strip()

JS_STAGE_3_PO_MATCH = f"""
const PURCHASE_ORDERS = {json.dumps(POS, indent=2)};
const AUTO_APPROVE_LIMIT = 2500.00;
const PRICE_TOLERANCE_PCT = 0.02;
const PRICE_TOLERANCE_ABS = 50.00;

const inv = $input.item.json || {{}};
const rawVendorFlags = typeof inv.vendor_flags === 'string' ? JSON.parse(inv.vendor_flags) : inv.vendor_flags;
const rawLines = typeof inv.lines === 'string' ? JSON.parse(inv.lines) : inv.lines;
const reasons = Array.isArray(rawVendorFlags) ? [...rawVendorFlags] : [];
const lines = Array.isArray(rawLines) ? rawLines : [];
const variances = [];

const po = PURCHASE_ORDERS.find((p) => p.po_number === inv.po_number);
if (!po) {{
  reasons.push('PO_NOT_FOUND');
}} else {{
  if (po.vendor_id !== inv.vendor_id) reasons.push('PO_VENDOR_MISMATCH');
  if (po.status !== 'OPEN') reasons.push('PO_CLOSED');

  const poLines = new Map(po.lines.map((l) => [l.sku, l]));
  for (const line of lines) {{
    const ref = poLines.get(line.sku);
    if (!ref) {{
      if (!reasons.includes('PO_SKU_NOT_ON_ORDER')) reasons.push('PO_SKU_NOT_ON_ORDER');
      variances.push({{ sku: line.sku, issue: 'SKU_NOT_ON_PO' }});
      continue;
    }}
    if (line.qty > ref.ordered_qty) {{
      if (!reasons.includes('PO_QTY_EXCEEDED')) reasons.push('PO_QTY_EXCEEDED');
      variances.push({{ sku: line.sku, issue: 'QTY_EXCEEDED', billed_qty: line.qty, ordered_qty: ref.ordered_qty }});
    }}
    const unitDiff = Math.abs(line.unit_price - ref.unit_price);
    const pctDiff = ref.unit_price > 0 ? unitDiff / ref.unit_price : 0;
    const extDiff = Number((unitDiff * line.qty).toFixed(2));
    if (pctDiff > PRICE_TOLERANCE_PCT || extDiff > PRICE_TOLERANCE_ABS) {{
      if (!reasons.includes('PO_PRICE_VARIANCE_EXCEEDED')) reasons.push('PO_PRICE_VARIANCE_EXCEEDED');
      variances.push({{
        sku: line.sku,
        issue: 'PRICE_VARIANCE',
        billed_price: line.unit_price,
        po_price: ref.unit_price,
        pct_diff: Number((pctDiff * 100).toFixed(2)),
        extended_diff: extDiff,
      }});
    }}
  }}
}}

if (Number(inv.total_amount) > AUTO_APPROVE_LIMIT) {{
  reasons.push('OVER_AUTO_APPROVE_THRESHOLD');
}}

const decision = reasons.length === 0 ? 'AUTO_APPROVE' : 'HUMAN_REVIEW';
let review_queue = 'NONE';
if (decision === 'HUMAN_REVIEW') {{
  if (reasons.includes('VENDOR_SUSPENDED') || reasons.includes('BANK_CHANGE_UNVERIFIED')) {{
    review_queue = 'FRAUD_AND_COMPLIANCE';
  }} else if (reasons.includes('PO_PRICE_VARIANCE_EXCEEDED') || reasons.includes('PO_QTY_EXCEEDED')) {{
    review_queue = 'PROCUREMENT_VARIANCE';
  }} else {{
    review_queue = 'FINANCE_CONTROLLER';
  }}
}}

return {{
  json: {{
    ...inv,
    lines,
    po_status: po ? po.status : 'NOT_FOUND',
    variances,
    review_queue,
    decision,
    reason_codes: reasons,
  }}
}};
""".strip()

JS_STAGE_4_LEDGER_DISPATCH = r"""
const inv = $input.item.json || {};
const simFail = Boolean(inv.simulate_ledger_failure === true || inv.simulate_ledger_failure === 'true');

if (inv.decision === 'AUTO_APPROVE') {
  if (simFail) {
    throw new Error('LEDGER_GATEWAY_TIMEOUT');
  }
  const total_cents = Math.round(Number(inv.total_amount) * 100);
  return {
    json: {
      ...inv,
      dispatch_status: 'POSTED_TO_LEDGER',
      ledger_entry: {
        entry_id: `LEDGER-${inv.correlation_id}`,
        buyer: 'Northwind Supply Co.',
        vendor_id: inv.vendor_id,
        invoice_number: inv.invoice_number,
        debit_account: '5100-AP-EXPENSE',
        credit_account: '2000-ACCOUNTS-PAYABLE',
        amount_cents: total_cents,
        currency: inv.currency,
      },
    }
  };
}

return {
  json: {
    ...inv,
    dispatch_status: 'QUEUED_FOR_APPROVAL',
    approval_packet: {
      ticket_id: `APR-${inv.correlation_id}`,
      queue: inv.review_queue || 'FINANCE_CONTROLLER',
      requires_human_signoff: true,
      vendor_id: inv.vendor_id,
      invoice_number: inv.invoice_number,
      total_amount: inv.total_amount,
      reason_codes: inv.reason_codes || [],
      variances: inv.variances || [],
    },
  }
};
""".strip()

JS_STAGE_5_OPS_NOTIFIER = r"""
const ev = $input.item.json || {};
const severity = String(ev.severity || 'INFO').toUpperCase();
const rawReasons = typeof ev.reason_codes === 'string' ? JSON.parse(ev.reason_codes) : ev.reason_codes;
const reasonList = Array.isArray(rawReasons) ? rawReasons : [];
const reasons = reasonList.join(', ');
const errPart = ev.error_code ? ` | error=${ev.error_code} in ${ev.failed_stage || 'unknown'}` : '';
const summary = `[${severity}] ${ev.dispatch_status || 'UNKNOWN'} | corr=${ev.correlation_id} | ${ev.vendor_id || 'N/A'} ${ev.invoice_number || 'N/A'} | decision=${ev.decision || 'N/A'}${reasons ? ` | reasons=${reasons}` : ''}${errPart}`;

return {
  json: {
    correlation_id: ev.correlation_id,
    vendor_id: ev.vendor_id || 'N/A',
    invoice_number: ev.invoice_number || 'N/A',
    decision: ev.decision || 'N/A',
    reason_codes: reasonList,
    error_code: ev.error_code || '',
    severity,
    channel: severity === 'ERROR' ? '#ap-incidents' : '#ap-intake-feed',
    email_to: severity === 'ERROR' ? 'ap-oncall@northwind-supply.example.com' : 'ap-desk@northwind-supply.example.com',
    message: summary,
    dispatch_status: ev.dispatch_status || 'UNKNOWN',
  }
};
""".strip()

JS_ORCH_BUILD_SUMMARY = r"""
const rows = $input.all().map((i) => i.json);
const counts = {};
for (const r of rows) {
  const st = r.dispatch_status || 'UNKNOWN';
  counts[st] = (counts[st] || 0) + 1;
}
return [{
  json: {
    architecture: 'modular-folder',
    total_processed: rows.length,
    counts,
    items: rows.map((r) => ({
      correlation_id: r.correlation_id,
      decision: r.decision,
      dispatch_status: r.dispatch_status,
      reason_codes: r.reason_codes || [],
      error_code: r.error_code || '',
      channel: r.channel,
      message: r.message,
    })),
  }
}];
""".strip()

JS_ORCH_SEAM_ERROR = r"""
const raw = $input.item.json || {};
let orig = {};
try {
  orig = $('Loop Over Invoices').item.json || {};
} catch (_) {
  orig = raw;
}
const errMsg = raw.error?.message || raw.message || 'SUBWORKFLOW_FAILED';
const errCode = errMsg.includes('LEDGER_GATEWAY_TIMEOUT') ? 'LEDGER_GATEWAY_TIMEOUT' : errMsg;
return {
  json: {
    correlation_id: raw.correlation_id || orig.correlation_id || 'unknown',
    vendor_id: raw.vendor_id || orig.vendor_id || 'UNKNOWN',
    invoice_number: raw.invoice_number || orig.invoice_number || 'UNKNOWN',
    decision: raw.decision || 'AUTO_APPROVE',
    dispatch_status: 'ISOLATED_STAGE_ERROR',
    severity: 'ERROR',
    reason_codes: Array.isArray(raw.reason_codes) ? raw.reason_codes : [],
    error_code: errCode,
    failed_stage: raw.error?.node?.name || 'sub-workflow-seam',
  }
};
""".strip()

JS_ERROR_WORKFLOW_EXTRACT = r"""
const err = $input.item.json || {};
const exec = err.execution || {};
const wf = err.workflow || {};
return {
  json: {
    correlation_id: exec.customData?.correlation_id || `exec-${exec.id || 'unknown'}`,
    vendor_id: exec.customData?.vendor_id || 'UNKNOWN',
    invoice_number: exec.customData?.invoice_number || 'UNKNOWN',
    decision: 'UNHANDLED_EXECUTION_ERROR',
    dispatch_status: 'WORKFLOW_CRASH_ALERT',
    severity: 'ERROR',
    reason_codes: [],
    error_code: exec.error?.message || 'UNSPECIFIED_ERROR',
    failed_stage: `${wf.name || 'unknown'} :: ${exec.lastNodeExecuted || 'unknown'}`,
  }
};
""".strip()


# ---------------------------------------------------------------------------
# 1. Monolith Workflow Builder
# ---------------------------------------------------------------------------

def build_monolith() -> dict:
    wk = "monolith"
    nodes: list[dict] = []
    conns: dict = {}

    nodes.extend([
        sticky(wk, "Zone 1: Multi-Channel Intake & Validation", [-40, -180], 1380, 540, "## Zone 1: Intake, Normalization & Math Checks\nWebhook + Email + Portal + Batch all pour into one canvas.", 4),
        sticky(wk, "Zone 2: Vendor & Duplicate Branching", [1380, -180], 980, 540, "## Zone 2: Vendor Registry & Idempotency\nDuplicate short-circuits and vendor risk flags branch inline.", 5),
        sticky(wk, "Zone 3: PO Match & Decision Tree", [2400, -180], 980, 540, "## Zone 3: 3-Way PO Matching\nTolerance math and 3-way approval routing on the same slab.", 6),
        sticky(wk, "Zone 4: Ledger Dispatch & Approval Queues", [3420, -180], 1180, 740, "## Zone 4: Unisolated Dispatch & Notifications\nLedger outage here halts the whole batch with no seam boundary.", 3),
    ])

    nodes.append(node(wk, "Webhook Invoice Intake", "n8n-nodes-base.webhook", 2, [0, 0], {
        "httpMethod": "POST",
        "path": "northwind-invoice-intake",
        "authentication": "none",
        "responseMode": "responseNode",
        "options": {},
    }))
    nodes.append(node(wk, "Manual Trigger Batch", "n8n-nodes-base.manualTrigger", 1, [0, 200], {}))
    nodes.append(set_node(wk, "Load Synthetic Fixture", [220, 200], [
        ("correlation_id", "string", CORE_INVOICES[0]["correlation_id"]),
        ("source_channel", "string", CORE_INVOICES[0]["source_channel"]),
        ("vendor_id", "string", CORE_INVOICES[0]["vendor_id"]),
        ("invoice_number", "string", CORE_INVOICES[0]["invoice_number"]),
        ("po_number", "string", CORE_INVOICES[0]["po_number"]),
        ("invoice_date", "string", CORE_INVOICES[0]["invoice_date"]),
        ("due_date", "string", CORE_INVOICES[0]["due_date"]),
        ("currency", "string", CORE_INVOICES[0]["currency"]),
        ("tax_amount", "number", CORE_INVOICES[0]["tax_amount"]),
        ("total_amount", "number", CORE_INVOICES[0]["total_amount"]),
        ("lines", "array", CORE_INVOICES[0]["lines"]),
        ("simulate_ledger_failure", "boolean", False),
    ]))
    nodes.append(code_node(wk, "Unwrap Incoming Payload", [440, 80], JS_UNWRAP_INCOMING, mode="runOnceForAllItems"))
    nodes.append(switch_equals_node(wk, "Route Source Channel", [660, 80], "={{ $json.source_channel }}", [
        ("webhook", "webhook"),
        ("email_parser", "email_parser"),
        ("portal", "portal"),
    ]))
    nodes.append(set_node(wk, "Tag Webhook Channel", [880, -40], [("intake_tag", "string", "API_WEBHOOK")], include_other=True))
    nodes.append(set_node(wk, "Tag Email Channel", [880, 80], [("intake_tag", "string", "EMAIL_OCR")], include_other=True))
    nodes.append(set_node(wk, "Tag Portal Channel", [880, 200], [("intake_tag", "string", "VENDOR_PORTAL")], include_other=True))
    nodes.append(set_node(wk, "Tag Unknown Channel", [880, 320], [("intake_tag", "string", "FALLBACK_CHANNEL")], include_other=True))
    nodes.append(code_node(wk, "Normalize & Validate Invoice", [1120, 80], JS_STAGE_1_NORMALIZE_VALIDATE))
    nodes.append(if_equals_node(wk, "If Payload Valid?", [1340, 80], "={{ $json.decision }}", "VALID_FOR_CHECK"))

    nodes.append(set_node(wk, "Build Rejection Audit", [1560, 300], [
        ("dispatch_status", "string", "REJECTED_BEFORE_MATCH"),
        ("severity", "string", "WARN"),
    ], include_other=True))
    nodes.append(set_node(wk, "Build Rejection Email", [1780, 300], [
        ("email_subject", "string", "=Invoice Rejected: {{ $json.invoice_number }}"),
    ], include_other=True))
    nodes.append(node(wk, "Respond 422 Invalid", "n8n-nodes-base.respondToWebhook", 1.1, [2000, 300], {
        "options": {"responseCode": 422},
    }))

    nodes.append(code_node(wk, "Check Vendor Registry & Duplicates", [1560, 40], JS_STAGE_2_VENDOR_DUPLICATE))
    nodes.append(if_equals_node(wk, "If Duplicate Invoice?", [1780, 40], "={{ $json.decision }}", "BLOCK_DUPLICATE"))
    nodes.append(set_node(wk, "Log Duplicate Hit", [2000, -80], [
        ("dispatch_status", "string", "BLOCKED_IDEMPOTENCY"),
        ("severity", "string", "WARN"),
    ], include_other=True))
    nodes.append(set_node(wk, "Format Duplicate Alert", [2220, -80], [
        ("alert_type", "string", "DUPLICATE_BLOCKED"),
    ], include_other=True))
    nodes.append(node(wk, "Respond 409 Duplicate", "n8n-nodes-base.respondToWebhook", 1.1, [2440, -80], {
        "options": {"responseCode": 409},
    }))

    nodes.append(if_equals_node(wk, "If Vendor Clean?", [2000, 120], "={{ $json.vendor_status }}", "ACTIVE"))
    nodes.append(set_node(wk, "Mark Standard Vendor", [2220, 60], [("risk_tier", "string", "STANDARD")], include_other=True))
    nodes.append(set_node(wk, "Mark Elevated Risk Vendor", [2220, 200], [("risk_tier", "string", "ELEVATED")], include_other=True))
    nodes.append(node(wk, "Merge Vendor Risk Paths", "n8n-nodes-base.merge", 3, [2440, 120], {"mode": "append"}))

    nodes.append(code_node(wk, "3-Way PO Match & Route Decision", [2660, 120], JS_STAGE_3_PO_MATCH))
    nodes.append(switch_equals_node(wk, "Switch Approval Decision", [2880, 120], "={{ $json.decision }}", [
        ("AUTO_APPROVE", "AUTO_APPROVE"),
        ("HUMAN_REVIEW", "HUMAN_REVIEW"),
    ]))

    nodes.append(set_node(wk, "Prepare Ledger Payload", [3120, -20], [
        ("ledger_batch", "string", "AP-DAILY-AUTO"),
    ], include_other=True))
    nodes.append(code_node(wk, "Dispatch Ledger or Approval Packet", [3360, -20], JS_STAGE_4_LEDGER_DISPATCH))
    nodes.append(set_node(wk, "Stamp Ledger Audit Record", [3600, -20], [
        ("audit_logged", "boolean", True),
        ("severity", "string", "INFO"),
    ], include_other=True))
    nodes.append(set_node(wk, "Build Auto-Approve Slack", [3840, -20], [
        ("slack_template", "string", "AUTO_POSTED"),
    ], include_other=True))
    nodes.append(code_node(wk, "Format Ops Notification", [4080, 120], JS_STAGE_5_OPS_NOTIFIER))
    nodes.append(node(wk, "Respond 200 Posted", "n8n-nodes-base.respondToWebhook", 1.1, [4320, -20], {
        "options": {"responseCode": 200},
    }))

    nodes.append(switch_equals_node(wk, "Switch Human Review Queue", [3120, 260], "={{ $json.review_queue }}", [
        ("FRAUD_AND_COMPLIANCE", "FRAUD_AND_COMPLIANCE"),
        ("PROCUREMENT_VARIANCE", "PROCUREMENT_VARIANCE"),
        ("FINANCE_CONTROLLER", "FINANCE_CONTROLLER"),
    ]))
    nodes.append(set_node(wk, "Stage Fraud Hold Ticket", [3360, 140], [
        ("ticket_priority", "string", "P1_URGENT"),
        ("assigned_group", "string", "ap-fraud-desk"),
    ], include_other=True))
    nodes.append(set_node(wk, "Stage Variance Ticket", [3360, 280], [
        ("ticket_priority", "string", "P2_STANDARD"),
        ("assigned_group", "string", "procurement-buyers"),
    ], include_other=True))
    nodes.append(set_node(wk, "Stage Controller Ticket", [3360, 420], [
        ("ticket_priority", "string", "P2_STANDARD"),
        ("assigned_group", "string", "finance-controllers"),
    ], include_other=True))
    nodes.append(set_node(wk, "Stage Fallback Ticket", [3360, 560], [
        ("ticket_priority", "string", "P3_TRIAGE"),
        ("assigned_group", "string", "ap-general"),
    ], include_other=True))
    nodes.append(node(wk, "Merge Review Queues A", "n8n-nodes-base.merge", 3, [3600, 200], {"mode": "append"}))
    nodes.append(node(wk, "Merge Review Queues B", "n8n-nodes-base.merge", 3, [3600, 460], {"mode": "append"}))
    nodes.append(node(wk, "Merge All Review Packets", "n8n-nodes-base.merge", 3, [3840, 320], {"mode": "append"}))
    nodes.append(set_node(wk, "Stamp Review Audit Record", [4080, 320], [
        ("dispatch_status", "string", "QUEUED_FOR_APPROVAL"),
        ("severity", "string", "WARN"),
    ], include_other=True))
    nodes.append(node(wk, "Respond 202 Queued", "n8n-nodes-base.respondToWebhook", 1.1, [4320, 320], {
        "options": {"responseCode": 202},
    }))

    nodes.append(set_node(wk, "Tag Unexpected Decision", [3120, 460], [
        ("dispatch_status", "string", "UNEXPECTED_ROUTE"),
        ("severity", "string", "ERROR"),
    ], include_other=True))
    nodes.append(node(wk, "NoOp Dead End", "n8n-nodes-base.noOp", 1, [3360, 680], {}))

    wire(conns, "Webhook Invoice Intake", "Unwrap Incoming Payload")
    wire(conns, "Manual Trigger Batch", "Load Synthetic Fixture")
    wire(conns, "Load Synthetic Fixture", "Unwrap Incoming Payload")
    wire(conns, "Unwrap Incoming Payload", "Route Source Channel")
    wire(conns, "Route Source Channel", "Tag Webhook Channel", 0)
    wire(conns, "Route Source Channel", "Tag Email Channel", 1)
    wire(conns, "Route Source Channel", "Tag Portal Channel", 2)
    wire(conns, "Route Source Channel", "Tag Unknown Channel", 3)
    for tagger in ("Tag Webhook Channel", "Tag Email Channel", "Tag Portal Channel", "Tag Unknown Channel"):
        wire(conns, tagger, "Normalize & Validate Invoice")

    wire(conns, "Normalize & Validate Invoice", "If Payload Valid?")
    wire(conns, "If Payload Valid?", "Check Vendor Registry & Duplicates", 0)
    wire(conns, "If Payload Valid?", "Build Rejection Audit", 1)
    wire(conns, "Build Rejection Audit", "Build Rejection Email")
    wire(conns, "Build Rejection Email", "Respond 422 Invalid")

    wire(conns, "Check Vendor Registry & Duplicates", "If Duplicate Invoice?")
    wire(conns, "If Duplicate Invoice?", "Log Duplicate Hit", 0)
    wire(conns, "Log Duplicate Hit", "Format Duplicate Alert")
    wire(conns, "Format Duplicate Alert", "Respond 409 Duplicate")

    wire(conns, "If Duplicate Invoice?", "If Vendor Clean?", 1)
    wire(conns, "If Vendor Clean?", "Mark Standard Vendor", 0)
    wire(conns, "If Vendor Clean?", "Mark Elevated Risk Vendor", 1)
    wire(conns, "Mark Standard Vendor", "Merge Vendor Risk Paths", 0, 0)
    wire(conns, "Mark Elevated Risk Vendor", "Merge Vendor Risk Paths", 0, 1)
    wire(conns, "Merge Vendor Risk Paths", "3-Way PO Match & Route Decision")

    wire(conns, "3-Way PO Match & Route Decision", "Switch Approval Decision")
    wire(conns, "Switch Approval Decision", "Prepare Ledger Payload", 0)
    wire(conns, "Switch Approval Decision", "Switch Human Review Queue", 1)
    wire(conns, "Switch Approval Decision", "Tag Unexpected Decision", 2)

    wire(conns, "Prepare Ledger Payload", "Dispatch Ledger or Approval Packet")
    wire(conns, "Dispatch Ledger or Approval Packet", "Stamp Ledger Audit Record")
    wire(conns, "Stamp Ledger Audit Record", "Build Auto-Approve Slack")
    wire(conns, "Build Auto-Approve Slack", "Format Ops Notification")
    wire(conns, "Format Ops Notification", "Respond 200 Posted")

    wire(conns, "Switch Human Review Queue", "Stage Fraud Hold Ticket", 0)
    wire(conns, "Switch Human Review Queue", "Stage Variance Ticket", 1)
    wire(conns, "Switch Human Review Queue", "Stage Controller Ticket", 2)
    wire(conns, "Switch Human Review Queue", "Stage Fallback Ticket", 3)
    wire(conns, "Stage Fraud Hold Ticket", "Merge Review Queues A", 0, 0)
    wire(conns, "Stage Variance Ticket", "Merge Review Queues A", 0, 1)
    wire(conns, "Stage Controller Ticket", "Merge Review Queues B", 0, 0)
    wire(conns, "Stage Fallback Ticket", "Merge Review Queues B", 0, 1)
    wire(conns, "Merge Review Queues A", "Merge All Review Packets", 0, 0)
    wire(conns, "Merge Review Queues B", "Merge All Review Packets", 0, 1)
    wire(conns, "Merge All Review Packets", "Stamp Review Audit Record")
    wire(conns, "Stamp Review Audit Record", "Respond 202 Queued")

    wire(conns, "Tag Unexpected Decision", "NoOp Dead End")

    return {
        "name": "Invoice Intake (Monolith — Single Canvas)",
        "nodes": nodes,
        "connections": conns,
        "active": False,
        "settings": {"executionOrder": "v1"},
        "tags": [{"name": "architecture-monolith"}],
        "meta": {"templateCredsSetupCompleted": True},
    }


# ---------------------------------------------------------------------------
# 2. Modular Folder Builders (7 files)
# ---------------------------------------------------------------------------

def add_subworkflow_harness(
    wk: str,
    nodes: list[dict],
    conns: dict,
    input_schema: list[tuple[str, str]],
    sample_values: list[tuple[str, str, object]],
    first_logic_node: str,
) -> None:
    nodes.append(node(wk, "When Executed by Another Workflow", "n8n-nodes-base.executeWorkflowTrigger", 1.1, [220, 220], {
        "inputDataMode": "defineBelow",
        "workflowInputs": {
            "values": [{"name": name, "type": ftype} for name, ftype in input_schema]
        },
    }))
    nodes.append(node(wk, "When clicking 'Execute workflow'", "n8n-nodes-base.manualTrigger", 1, [0, 0], {}))
    nodes.append(set_node(wk, "Test Input", [220, 0], sample_values))
    nodes.append(set_node(wk, "Combine Input", [460, 110], [], include_other=True))

    wire(conns, "When clicking 'Execute workflow'", "Test Input")
    wire(conns, "Test Input", "Combine Input")
    wire(conns, "When Executed by Another Workflow", "Combine Input")
    wire(conns, "Combine Input", first_logic_node)


def build_orchestrator() -> dict:
    wk = "00-orchestrator"
    nodes: list[dict] = []
    conns: dict = {}

    nodes.append(sticky(wk, "Orchestrator Contract Note", [-40, -180], 1980, 140,
        "## 00 Orchestrator: Thin Parent With Isolation Joints\n"
        "Every sub-workflow call uses typed inputs (defineBelow) + onError='continueErrorOutput' so a child failure alerts ops and never aborts sibling invoices in the batch.", 4))

    nodes.append(node(wk, "Webhook Invoice Intake", "n8n-nodes-base.webhook", 2, [0, 60], {
        "httpMethod": "POST",
        "path": "northwind-invoice-modular",
        "authentication": "none",
        "responseMode": "responseNode",
        "options": {},
    }))
    nodes.append(node(wk, "Manual Trigger Batch", "n8n-nodes-base.manualTrigger", 1, [0, 240], {}))
    nodes.append(set_node(wk, "Load Synthetic Fixture", [220, 240], [
        ("correlation_id", "string", CORE_INVOICES[0]["correlation_id"]),
        ("source_channel", "string", CORE_INVOICES[0]["source_channel"]),
        ("vendor_id", "string", CORE_INVOICES[0]["vendor_id"]),
        ("invoice_number", "string", CORE_INVOICES[0]["invoice_number"]),
        ("po_number", "string", CORE_INVOICES[0]["po_number"]),
        ("invoice_date", "string", CORE_INVOICES[0]["invoice_date"]),
        ("due_date", "string", CORE_INVOICES[0]["due_date"]),
        ("currency", "string", CORE_INVOICES[0]["currency"]),
        ("tax_amount", "number", CORE_INVOICES[0]["tax_amount"]),
        ("total_amount", "number", CORE_INVOICES[0]["total_amount"]),
        ("lines", "array", CORE_INVOICES[0]["lines"]),
        ("simulate_ledger_failure", "boolean", False),
    ]))
    nodes.append(code_node(wk, "Unwrap Incoming Payload", [440, 140], JS_UNWRAP_INCOMING, mode="runOnceForAllItems"))
    nodes.append(node(wk, "Loop Over Invoices", "n8n-nodes-base.splitInBatches", 3, [660, 140], {"batchSize": 1, "options": {}}))

    nodes.append(execute_workflow_node(wk, "Call 01 Normalize & Validate", [900, 140], SUB_WORKFLOW_PLACEHOLDERS["01"], [
        ("batch_run_id", "string", "={{ $json.batch_run_id }}"),
        ("correlation_id", "string", "={{ $json.correlation_id }}"),
        ("source_channel", "string", "={{ $json.source_channel }}"),
        ("vendor_id", "string", "={{ $json.vendor_id }}"),
        ("invoice_number", "string", "={{ $json.invoice_number }}"),
        ("po_number", "string", "={{ $json.po_number }}"),
        ("invoice_date", "string", "={{ $json.invoice_date }}"),
        ("due_date", "string", "={{ $json.due_date }}"),
        ("currency", "string", "={{ $json.currency }}"),
        ("tax_amount", "number", "={{ $json.tax_amount }}"),
        ("total_amount", "number", "={{ $json.total_amount }}"),
        ("lines", "array", "={{ $json.lines }}"),
        ("simulate_ledger_failure", "boolean", "={{ $json.simulate_ledger_failure || false }}"),
    ]))
    nodes.append(if_equals_node(wk, "If Valid Payload?", [1140, 100], "={{ $json.decision }}", "VALID_FOR_CHECK"))

    nodes.append(execute_workflow_node(wk, "Call 02 Vendor & Duplicate", [1380, 60], SUB_WORKFLOW_PLACEHOLDERS["02"], [
        ("batch_run_id", "string", "={{ $json.batch_run_id }}"),
        ("correlation_id", "string", "={{ $json.correlation_id }}"),
        ("vendor_id", "string", "={{ $json.vendor_id }}"),
        ("invoice_number", "string", "={{ $json.invoice_number }}"),
        ("idempotency_key", "string", "={{ $json.idempotency_key }}"),
        ("po_number", "string", "={{ $json.po_number }}"),
        ("currency", "string", "={{ $json.currency }}"),
        ("total_amount", "number", "={{ $json.total_amount }}"),
        ("lines", "array", "={{ $json.lines }}"),
        ("simulate_ledger_failure", "boolean", "={{ $json.simulate_ledger_failure }}"),
    ]))
    nodes.append(if_equals_node(wk, "If Not Duplicate?", [1620, 40], "={{ $json.decision }}", "READY_FOR_PO_MATCH"))

    nodes.append(execute_workflow_node(wk, "Call 03 PO Match & Route", [1860, 20], SUB_WORKFLOW_PLACEHOLDERS["03"], [
        ("correlation_id", "string", "={{ $json.correlation_id }}"),
        ("vendor_id", "string", "={{ $json.vendor_id }}"),
        ("invoice_number", "string", "={{ $json.invoice_number }}"),
        ("po_number", "string", "={{ $json.po_number }}"),
        ("currency", "string", "={{ $json.currency }}"),
        ("total_amount", "number", "={{ $json.total_amount }}"),
        ("lines", "array", "={{ $json.lines }}"),
        ("vendor_flags", "array", "={{ $json.vendor_flags }}"),
        ("simulate_ledger_failure", "boolean", "={{ $json.simulate_ledger_failure }}"),
    ]))

    nodes.append(execute_workflow_node(wk, "Call 04 Ledger & Approval", [2100, 20], SUB_WORKFLOW_PLACEHOLDERS["04"], [
        ("correlation_id", "string", "={{ $json.correlation_id }}"),
        ("vendor_id", "string", "={{ $json.vendor_id }}"),
        ("invoice_number", "string", "={{ $json.invoice_number }}"),
        ("currency", "string", "={{ $json.currency }}"),
        ("total_amount", "number", "={{ $json.total_amount }}"),
        ("decision", "string", "={{ $json.decision }}"),
        ("review_queue", "string", "={{ $json.review_queue }}"),
        ("reason_codes", "array", "={{ $json.reason_codes }}"),
        ("variances", "array", "={{ $json.variances }}"),
        ("simulate_ledger_failure", "boolean", "={{ $json.simulate_ledger_failure }}"),
    ]))

    nodes.append(code_node(wk, "Prepare Seam Error Payload", [2100, 340], JS_ORCH_SEAM_ERROR))

    nodes.append(execute_workflow_node(wk, "Call 05 Ops Notifier", [2360, 140], SUB_WORKFLOW_PLACEHOLDERS["05"], [
        ("correlation_id", "string", "={{ $json.correlation_id }}"),
        ("vendor_id", "string", "={{ $json.vendor_id }}"),
        ("invoice_number", "string", "={{ $json.invoice_number }}"),
        ("decision", "string", "={{ $json.decision }}"),
        ("dispatch_status", "string", "={{ $json.dispatch_status }}"),
        ("severity", "string", "={{ $json.severity || 'INFO' }}"),
        ("reason_codes", "array", "={{ $json.reason_codes || [] }}"),
        ("error_code", "string", "={{ $json.error_code || '' }}"),
        ("failed_stage", "string", "={{ $json.failed_stage || '' }}"),
    ]))

    nodes.append(node(wk, "Log Notifier Fallback", "n8n-nodes-base.noOp", 1, [2600, 300], {}))
    nodes.append(code_node(wk, "Build Batch Summary", [900, -80], JS_ORCH_BUILD_SUMMARY, mode="runOnceForAllItems"))
    nodes.append(node(wk, "Respond Batch Summary", "n8n-nodes-base.respondToWebhook", 1.1, [1140, -80], {
        "options": {"responseCode": 200},
    }))

    wire(conns, "Webhook Invoice Intake", "Unwrap Incoming Payload")
    wire(conns, "Manual Trigger Batch", "Load Synthetic Fixture")
    wire(conns, "Load Synthetic Fixture", "Unwrap Incoming Payload")
    wire(conns, "Unwrap Incoming Payload", "Loop Over Invoices")
    wire(conns, "Loop Over Invoices", "Build Batch Summary", 0)
    wire(conns, "Build Batch Summary", "Respond Batch Summary")
    wire(conns, "Loop Over Invoices", "Call 01 Normalize & Validate", 1)

    wire(conns, "Call 01 Normalize & Validate", "If Valid Payload?", 0)
    wire(conns, "Call 01 Normalize & Validate", "Prepare Seam Error Payload", 1)

    wire(conns, "If Valid Payload?", "Call 02 Vendor & Duplicate", 0)
    wire(conns, "If Valid Payload?", "Call 05 Ops Notifier", 1)

    wire(conns, "Call 02 Vendor & Duplicate", "If Not Duplicate?", 0)
    wire(conns, "Call 02 Vendor & Duplicate", "Prepare Seam Error Payload", 1)

    wire(conns, "If Not Duplicate?", "Call 03 PO Match & Route", 0)
    wire(conns, "If Not Duplicate?", "Call 05 Ops Notifier", 1)

    wire(conns, "Call 03 PO Match & Route", "Call 04 Ledger & Approval", 0)
    wire(conns, "Call 03 PO Match & Route", "Prepare Seam Error Payload", 1)

    wire(conns, "Call 04 Ledger & Approval", "Call 05 Ops Notifier", 0)
    wire(conns, "Call 04 Ledger & Approval", "Prepare Seam Error Payload", 1)

    wire(conns, "Prepare Seam Error Payload", "Call 05 Ops Notifier")
    wire(conns, "Call 05 Ops Notifier", "Loop Over Invoices", 0)
    wire(conns, "Call 05 Ops Notifier", "Log Notifier Fallback", 1)
    wire(conns, "Log Notifier Fallback", "Loop Over Invoices")

    return {
        "name": "00 — Invoice Intake Orchestrator (Modular Folder)",
        "nodes": nodes,
        "connections": conns,
        "active": False,
        "settings": {
            "executionOrder": "v1",
            "errorWorkflow": ERROR_WORKFLOW_PLACEHOLDER_ID,
        },
        "tags": [{"name": "architecture-modular"}, {"name": "folder-invoice-intake"}],
        "meta": {"templateCredsSetupCompleted": True},
    }


def build_sub_01() -> dict:
    wk = "01-sub-normalize"
    nodes: list[dict] = []
    conns: dict = {}
    nodes.append(sticky(wk, "Sub-01 Contract", [-20, -140], 1160, 120,
        "## 01 Sub-Workflow: Normalize & Validate\nSingle responsibility: canonical field casing, ISO date verification, and integer-cent line-item arithmetic.", 4))
    add_subworkflow_harness(
        wk, nodes, conns,
        input_schema=[
            ("batch_run_id", "string"),
            ("correlation_id", "string"),
            ("source_channel", "string"),
            ("vendor_id", "string"),
            ("invoice_number", "string"),
            ("po_number", "string"),
            ("invoice_date", "string"),
            ("due_date", "string"),
            ("currency", "string"),
            ("tax_amount", "number"),
            ("total_amount", "number"),
            ("lines", "array"),
            ("simulate_ledger_failure", "boolean"),
        ],
        sample_values=[
            ("batch_run_id", "string", "standalone-test-01"),
            ("correlation_id", "string", CORE_INVOICES[0]["correlation_id"]),
            ("source_channel", "string", CORE_INVOICES[0]["source_channel"]),
            ("vendor_id", "string", CORE_INVOICES[0]["vendor_id"]),
            ("invoice_number", "string", CORE_INVOICES[0]["invoice_number"]),
            ("po_number", "string", CORE_INVOICES[0]["po_number"]),
            ("invoice_date", "string", CORE_INVOICES[0]["invoice_date"]),
            ("due_date", "string", CORE_INVOICES[0]["due_date"]),
            ("currency", "string", CORE_INVOICES[0]["currency"]),
            ("tax_amount", "number", CORE_INVOICES[0]["tax_amount"]),
            ("total_amount", "number", CORE_INVOICES[0]["total_amount"]),
            ("lines", "array", CORE_INVOICES[0]["lines"]),
            ("simulate_ledger_failure", "boolean", False),
        ],
        first_logic_node="Normalize & Validate Invoice",
    )
    nodes.append(code_node(wk, "Normalize & Validate Invoice", [700, 110], JS_STAGE_1_NORMALIZE_VALIDATE))
    nodes.append(if_equals_node(wk, "If Payload Valid?", [940, 110], "={{ $json.decision }}", "VALID_FOR_CHECK"))
    nodes.append(set_node(wk, "Tag Rejected Dispatch", [1160, 220], [
        ("dispatch_status", "string", "REJECTED_BEFORE_MATCH"),
        ("severity", "string", "WARN"),
    ], include_other=True))
    nodes.append(set_node(wk, "Return Contract", [1380, 110], [
        ("batch_run_id", "string", "={{ $json.batch_run_id }}"),
        ("correlation_id", "string", "={{ $json.correlation_id }}"),
        ("vendor_id", "string", "={{ $json.vendor_id }}"),
        ("invoice_number", "string", "={{ $json.invoice_number }}"),
        ("idempotency_key", "string", "={{ $json.idempotency_key }}"),
        ("po_number", "string", "={{ $json.po_number }}"),
        ("currency", "string", "={{ $json.currency }}"),
        ("total_amount", "number", "={{ $json.total_amount }}"),
        ("decision", "string", "={{ $json.decision }}"),
        ("dispatch_status", "string", "={{ $json.dispatch_status || 'PENDING' }}"),
    ], include_other=True))

    wire(conns, "Normalize & Validate Invoice", "If Payload Valid?")
    wire(conns, "If Payload Valid?", "Return Contract", 0)
    wire(conns, "If Payload Valid?", "Tag Rejected Dispatch", 1)
    wire(conns, "Tag Rejected Dispatch", "Return Contract")

    return {
        "name": "01 — Sub: Normalize & Validate Invoice",
        "nodes": nodes,
        "connections": conns,
        "active": False,
        "settings": {"executionOrder": "v1", "errorWorkflow": ERROR_WORKFLOW_PLACEHOLDER_ID},
        "tags": [{"name": "architecture-modular"}, {"name": "folder-invoice-intake"}],
    }


def build_sub_02() -> dict:
    wk = "02-sub-vendor"
    nodes: list[dict] = []
    conns: dict = {}
    nodes.append(sticky(wk, "Sub-02 Contract", [-20, -140], 1160, 120,
        "## 02 Sub-Workflow: Vendor Registry & Duplicate Guard\nSingle responsibility: idempotency key deduplication and active/suspended/bank-change vendor screening.", 5))
    add_subworkflow_harness(
        wk, nodes, conns,
        input_schema=[
            ("batch_run_id", "string"),
            ("correlation_id", "string"),
            ("vendor_id", "string"),
            ("invoice_number", "string"),
            ("idempotency_key", "string"),
            ("po_number", "string"),
            ("currency", "string"),
            ("total_amount", "number"),
            ("lines", "array"),
            ("simulate_ledger_failure", "boolean"),
        ],
        sample_values=[
            ("batch_run_id", "string", "standalone-test-02"),
            ("correlation_id", "string", "corr-test-02"),
            ("vendor_id", "string", "VEND-104"),
            ("invoice_number", "string", "INV-2026-0105"),
            ("idempotency_key", "string", "VEND-104::INV-2026-0105"),
            ("po_number", "string", "PO-2026-4405"),
            ("currency", "string", "USD"),
            ("total_amount", "number", 1134.00),
            ("lines", "array", CORE_INVOICES[4]["lines"]),
            ("simulate_ledger_failure", "boolean", False),
        ],
        first_logic_node="Check Vendor Registry & Duplicates",
    )
    nodes.append(code_node(wk, "Check Vendor Registry & Duplicates", [700, 110], JS_STAGE_2_VENDOR_DUPLICATE))
    nodes.append(if_equals_node(wk, "If Duplicate?", [940, 110], "={{ $json.is_duplicate ? 'YES' : 'NO' }}", "YES"))
    nodes.append(set_node(wk, "Tag Duplicate Block", [1160, 40], [
        ("dispatch_status", "string", "BLOCKED_IDEMPOTENCY"),
        ("severity", "string", "WARN"),
    ], include_other=True))
    nodes.append(set_node(wk, "Return Contract", [1380, 110], [
        ("correlation_id", "string", "={{ $json.correlation_id }}"),
        ("idempotency_key", "string", "={{ $json.idempotency_key }}"),
        ("vendor_status", "string", "={{ $json.vendor_status }}"),
        ("decision", "string", "={{ $json.decision }}"),
        ("dispatch_status", "string", "={{ $json.dispatch_status || 'PENDING' }}"),
    ], include_other=True))

    wire(conns, "Check Vendor Registry & Duplicates", "If Duplicate?")
    wire(conns, "If Duplicate?", "Tag Duplicate Block", 0)
    wire(conns, "Tag Duplicate Block", "Return Contract")
    wire(conns, "If Duplicate?", "Return Contract", 1)

    return {
        "name": "02 — Sub: Vendor Registry & Duplicate Check",
        "nodes": nodes,
        "connections": conns,
        "active": False,
        "settings": {"executionOrder": "v1", "errorWorkflow": ERROR_WORKFLOW_PLACEHOLDER_ID},
        "tags": [{"name": "architecture-modular"}, {"name": "folder-invoice-intake"}],
    }


def build_sub_03() -> dict:
    wk = "03-sub-po-match"
    nodes: list[dict] = []
    conns: dict = {}
    nodes.append(sticky(wk, "Sub-03 Contract", [-20, -140], 1160, 120,
        "## 03 Sub-Workflow: 3-Way PO Match & Policy Router\nSingle responsibility: SKU/qty/price tolerance (±2% or $50) and $2,500 auto-approval ceiling.", 6))
    add_subworkflow_harness(
        wk, nodes, conns,
        input_schema=[
            ("correlation_id", "string"),
            ("vendor_id", "string"),
            ("invoice_number", "string"),
            ("po_number", "string"),
            ("currency", "string"),
            ("total_amount", "number"),
            ("lines", "array"),
            ("vendor_flags", "array"),
            ("simulate_ledger_failure", "boolean"),
        ],
        sample_values=[
            ("correlation_id", "string", "corr-test-03"),
            ("vendor_id", "string", "VEND-103"),
            ("invoice_number", "string", "INV-2026-0106"),
            ("po_number", "string", "PO-2026-4403"),
            ("currency", "string", "USD"),
            ("total_amount", "number", 1220.40),
            ("lines", "array", CORE_INVOICES[5]["lines"]),
            ("vendor_flags", "array", []),
            ("simulate_ledger_failure", "boolean", False),
        ],
        first_logic_node="3-Way PO Match & Route Decision",
    )
    nodes.append(code_node(wk, "3-Way PO Match & Route Decision", [700, 110], JS_STAGE_3_PO_MATCH))
    nodes.append(switch_equals_node(wk, "Tag Route Outcome", [940, 110], "={{ $json.decision }}", [
        ("AUTO_APPROVE", "AUTO_APPROVE"),
        ("HUMAN_REVIEW", "HUMAN_REVIEW"),
    ]))
    nodes.append(set_node(wk, "Return Contract", [1220, 110], [
        ("correlation_id", "string", "={{ $json.correlation_id }}"),
        ("decision", "string", "={{ $json.decision }}"),
        ("review_queue", "string", "={{ $json.review_queue }}"),
        ("po_status", "string", "={{ $json.po_status }}"),
    ], include_other=True))

    wire(conns, "3-Way PO Match & Route Decision", "Tag Route Outcome")
    wire(conns, "Tag Route Outcome", "Return Contract", 0)
    wire(conns, "Tag Route Outcome", "Return Contract", 1)
    wire(conns, "Tag Route Outcome", "Return Contract", 2)

    return {
        "name": "03 — Sub: 3-Way PO Match & Exception Router",
        "nodes": nodes,
        "connections": conns,
        "active": False,
        "settings": {"executionOrder": "v1", "errorWorkflow": ERROR_WORKFLOW_PLACEHOLDER_ID},
        "tags": [{"name": "architecture-modular"}, {"name": "folder-invoice-intake"}],
    }


def build_sub_04() -> dict:
    wk = "04-sub-dispatch"
    nodes: list[dict] = []
    conns: dict = {}
    nodes.append(sticky(wk, "Sub-04 Contract", [-20, -140], 1160, 120,
        "## 04 Sub-Workflow: Ledger & Approval Dispatch\nSingle responsibility: post balanced ledger entries or stage human-approval tickets. Downstream failures stay isolated at the caller seam.", 3))
    add_subworkflow_harness(
        wk, nodes, conns,
        input_schema=[
            ("correlation_id", "string"),
            ("vendor_id", "string"),
            ("invoice_number", "string"),
            ("currency", "string"),
            ("total_amount", "number"),
            ("decision", "string"),
            ("review_queue", "string"),
            ("reason_codes", "array"),
            ("variances", "array"),
            ("simulate_ledger_failure", "boolean"),
        ],
        sample_values=[
            ("correlation_id", "string", "corr-test-04"),
            ("vendor_id", "string", "VEND-101"),
            ("invoice_number", "string", "INV-2026-0101"),
            ("currency", "string", "USD"),
            ("total_amount", "number", 1738.80),
            ("decision", "string", "AUTO_APPROVE"),
            ("review_queue", "string", "NONE"),
            ("reason_codes", "array", []),
            ("variances", "array", []),
            ("simulate_ledger_failure", "boolean", False),
        ],
        first_logic_node="Dispatch Ledger or Approval Packet",
    )
    nodes.append(code_node(wk, "Dispatch Ledger or Approval Packet", [700, 110], JS_STAGE_4_LEDGER_DISPATCH))
    nodes.append(if_equals_node(wk, "If Posted to Ledger?", [940, 110], "={{ $json.dispatch_status }}", "POSTED_TO_LEDGER"))
    nodes.append(set_node(wk, "Tag Severity Info", [1160, 40], [("severity", "string", "INFO")], include_other=True))
    nodes.append(set_node(wk, "Tag Severity Warn", [1160, 200], [("severity", "string", "WARN")], include_other=True))
    nodes.append(set_node(wk, "Return Contract", [1380, 110], [
        ("correlation_id", "string", "={{ $json.correlation_id }}"),
        ("decision", "string", "={{ $json.decision }}"),
        ("dispatch_status", "string", "={{ $json.dispatch_status }}"),
        ("severity", "string", "={{ $json.severity }}"),
    ], include_other=True))

    wire(conns, "Dispatch Ledger or Approval Packet", "If Posted to Ledger?")
    wire(conns, "If Posted to Ledger?", "Tag Severity Info", 0)
    wire(conns, "If Posted to Ledger?", "Tag Severity Warn", 1)
    wire(conns, "Tag Severity Info", "Return Contract")
    wire(conns, "Tag Severity Warn", "Return Contract")

    return {
        "name": "04 — Sub: Ledger & Human Approval Dispatch",
        "nodes": nodes,
        "connections": conns,
        "active": False,
        "settings": {"executionOrder": "v1", "errorWorkflow": ERROR_WORKFLOW_PLACEHOLDER_ID},
        "tags": [{"name": "architecture-modular"}, {"name": "folder-invoice-intake"}],
    }


def build_sub_05() -> dict:
    wk = "05-sub-notifier"
    nodes: list[dict] = []
    conns: dict = {}
    nodes.append(sticky(wk, "Sub-05 Contract", [-20, -140], 1160, 120,
        "## 05 Sub-Workflow: Reusable Ops Notifier\nShared by both the orchestrator and the dedicated Error Workflow so every alert carries correlation_id.", 2))
    add_subworkflow_harness(
        wk, nodes, conns,
        input_schema=[
            ("correlation_id", "string"),
            ("vendor_id", "string"),
            ("invoice_number", "string"),
            ("decision", "string"),
            ("dispatch_status", "string"),
            ("severity", "string"),
            ("reason_codes", "array"),
            ("error_code", "string"),
            ("failed_stage", "string"),
        ],
        sample_values=[
            ("correlation_id", "string", "corr-test-05"),
            ("vendor_id", "string", "VEND-105"),
            ("invoice_number", "string", "INV-2026-0108"),
            ("decision", "string", "AUTO_APPROVE"),
            ("dispatch_status", "string", "ISOLATED_STAGE_ERROR"),
            ("severity", "string", "ERROR"),
            ("reason_codes", "array", []),
            ("error_code", "string", "LEDGER_GATEWAY_TIMEOUT"),
            ("failed_stage", "string", "04-sub-ledger-and-approval-dispatch"),
        ],
        first_logic_node="Format Ops Notification",
    )
    nodes.append(code_node(wk, "Format Ops Notification", [700, 110], JS_STAGE_5_OPS_NOTIFIER))
    nodes.append(if_equals_node(wk, "If Incident Severity?", [940, 110], "={{ $json.severity }}", "ERROR"))
    nodes.append(set_node(wk, "Route On-Call Channel", [1160, 40], [("delivery_mode", "string", "PAGER_AND_SLACK")], include_other=True))
    nodes.append(set_node(wk, "Route Standard Feed", [1160, 200], [("delivery_mode", "string", "SLACK_FEED")], include_other=True))
    nodes.append(set_node(wk, "Return Contract", [1380, 110], [
        ("correlation_id", "string", "={{ $json.correlation_id }}"),
        ("decision", "string", "={{ $json.decision }}"),
        ("dispatch_status", "string", "={{ $json.dispatch_status }}"),
        ("channel", "string", "={{ $json.channel }}"),
        ("delivery_mode", "string", "={{ $json.delivery_mode }}"),
        ("message", "string", "={{ $json.message }}"),
    ], include_other=True))

    wire(conns, "Format Ops Notification", "If Incident Severity?")
    wire(conns, "If Incident Severity?", "Route On-Call Channel", 0)
    wire(conns, "If Incident Severity?", "Route Standard Feed", 1)
    wire(conns, "Route On-Call Channel", "Return Contract")
    wire(conns, "Route Standard Feed", "Return Contract")

    return {
        "name": "05 — Sub: Ops Notification Dispatcher",
        "nodes": nodes,
        "connections": conns,
        "active": False,
        "settings": {"executionOrder": "v1", "errorWorkflow": ERROR_WORKFLOW_PLACEHOLDER_ID},
        "tags": [{"name": "architecture-modular"}, {"name": "folder-invoice-intake"}],
    }


def build_error_workflow() -> dict:
    wk = "99-error-workflow"
    nodes: list[dict] = []
    conns: dict = {}

    nodes.append(sticky(wk, "Error Workflow Note", [-20, -140], 1020, 120,
        "## 99 Dedicated Error Workflow\nWired via settings.errorWorkflow across the folder to catch any unexpected runtime crash and reuse 05 Ops Notifier.", 3))
    nodes.append(node(wk, "Error Trigger", "n8n-nodes-base.errorTrigger", 1, [0, 100], {}))
    nodes.append(code_node(wk, "Extract Incident Context", [240, 100], JS_ERROR_WORKFLOW_EXTRACT))
    nodes.append(execute_workflow_node(wk, "Call 05 Ops Notifier", [500, 100], SUB_WORKFLOW_PLACEHOLDERS["05"], [
        ("correlation_id", "string", "={{ $json.correlation_id }}"),
        ("vendor_id", "string", "={{ $json.vendor_id }}"),
        ("invoice_number", "string", "={{ $json.invoice_number }}"),
        ("decision", "string", "={{ $json.decision }}"),
        ("dispatch_status", "string", "={{ $json.dispatch_status }}"),
        ("severity", "string", "={{ $json.severity }}"),
        ("reason_codes", "array", "={{ $json.reason_codes }}"),
        ("error_code", "string", "={{ $json.error_code }}"),
        ("failed_stage", "string", "={{ $json.failed_stage }}"),
    ]))
    nodes.append(node(wk, "Incident Recorded", "n8n-nodes-base.noOp", 1, [760, 60], {}))
    nodes.append(node(wk, "Fallback Error Log", "n8n-nodes-base.noOp", 1, [760, 200], {}))

    wire(conns, "Error Trigger", "Extract Incident Context")
    wire(conns, "Extract Incident Context", "Call 05 Ops Notifier")
    wire(conns, "Call 05 Ops Notifier", "Incident Recorded", 0)
    wire(conns, "Call 05 Ops Notifier", "Fallback Error Log", 1)

    return {
        "name": "99 — Error Workflow: Invoice Ops Incident Catcher",
        "nodes": nodes,
        "connections": conns,
        "active": False,
        "settings": {"executionOrder": "v1"},
        "tags": [{"name": "architecture-modular"}, {"name": "folder-invoice-intake"}],
    }


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    write_json(ROOT / "monolith" / "invoice-intake-monolith.json", build_monolith())
    write_json(ROOT / "modular-folder" / "00-orchestrator-invoice-intake.json", build_orchestrator())
    write_json(ROOT / "modular-folder" / "01-sub-normalize-and-validate.json", build_sub_01())
    write_json(ROOT / "modular-folder" / "02-sub-vendor-and-duplicate-check.json", build_sub_02())
    write_json(ROOT / "modular-folder" / "03-sub-po-match-and-route.json", build_sub_03())
    write_json(ROOT / "modular-folder" / "04-sub-ledger-and-approval-dispatch.json", build_sub_04())
    write_json(ROOT / "modular-folder" / "05-sub-ops-notifier.json", build_sub_05())
    write_json(ROOT / "modular-folder" / "99-error-workflow-invoice-ops.json", build_error_workflow())
    print("Generated monolith + 7 modular-folder n8n workflow JSON files.")


if __name__ == "__main__":
    main()
