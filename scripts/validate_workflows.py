#!/usr/bin/env python3
"""
Structural, contract, error-isolation, and architecture metrics validator
for n8n-modular-invoice-intake (Monolith vs. Modular Folder).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MONOLITH_FILE = ROOT / "monolith" / "invoice-intake-monolith.json"
MODULAR_DIR = ROOT / "modular-folder"

EXPECTED_MODULAR_FILES = [
    "00-orchestrator-invoice-intake.json",
    "01-sub-normalize-and-validate.json",
    "02-sub-vendor-and-duplicate-check.json",
    "03-sub-po-match-and-route.json",
    "04-sub-ledger-and-approval-dispatch.json",
    "05-sub-ops-notifier.json",
    "99-error-workflow-invoice-ops.json",
]

SUB_WORKFLOW_FILES = EXPECTED_MODULAR_FILES[1:6]

VALID_NODE_TYPES = {
    "n8n-nodes-base.manualTrigger": {1},
    "n8n-nodes-base.webhook": {2},
    "n8n-nodes-base.respondToWebhook": {1.1},
    "n8n-nodes-base.executeWorkflowTrigger": {1.1},
    "n8n-nodes-base.executeWorkflow": {1.2},
    "n8n-nodes-base.errorTrigger": {1},
    "n8n-nodes-base.set": {3.4},
    "n8n-nodes-base.if": {2.2},
    "n8n-nodes-base.switch": {3, 3.2},
    "n8n-nodes-base.code": {2},
    "n8n-nodes-base.merge": {3},
    "n8n-nodes-base.splitInBatches": {3},
    "n8n-nodes-base.noOp": {1},
    "n8n-nodes-base.stickyNote": {1},
}


def validate_single_workflow(path: Path, errors: list[str]) -> dict:
    if not path.exists():
        errors.append(f"Missing workflow file: {path.relative_to(ROOT)}")
        return {}

    wf = json.loads(path.read_text(encoding="utf-8"))
    for key in ("name", "nodes", "connections", "settings"):
        if key not in wf:
            errors.append(f"{path.name}: missing top-level key '{key}'")

    nodes = wf.get("nodes", [])
    names = set()
    ids = set()
    non_sticky = []
    branch_nodes = 0

    for n in nodes:
        nid = n.get("id")
        name = n.get("name")
        ntype = n.get("type")
        tver = n.get("typeVersion")
        pos = n.get("position")

        if not nid or nid in ids:
            errors.append(f"{path.name}: missing or duplicate node id '{nid}'")
        ids.add(nid)

        if not name or name in names:
            errors.append(f"{path.name}: missing or duplicate node name '{name}'")
        names.add(name)

        if ntype not in VALID_NODE_TYPES:
            errors.append(f"{path.name}: unexpected node type '{ntype}' on '{name}'")
        elif tver not in VALID_NODE_TYPES[ntype]:
            errors.append(
                f"{path.name}: unexpected typeVersion {tver} for {ntype} on '{name}'"
            )

        if not (isinstance(pos, list) and len(pos) == 2 and all(isinstance(v, (int, float)) for v in pos)):
            errors.append(f"{path.name}: invalid position on '{name}'")

        if ntype != "n8n-nodes-base.stickyNote":
            non_sticky.append(n)
        if ntype in ("n8n-nodes-base.if", "n8n-nodes-base.switch"):
            branch_nodes += 1

    # Validate connections point to existing nodes and have no dangling refs
    connections = wf.get("connections", {})
    for src_name, port_map in connections.items():
        if src_name not in names:
            errors.append(f"{path.name}: connection source '{src_name}' does not exist")
        for port_type, branches in port_map.items():
            for branch in branches:
                for edge in branch:
                    tgt = edge.get("node")
                    if tgt not in names:
                        errors.append(
                            f"{path.name}: dangling connection '{src_name}' -> '{tgt}'"
                        )

    return {
        "file": path.name,
        "name": wf.get("name", ""),
        "total_nodes": len(nodes),
        "logic_nodes": len(non_sticky),
        "sticky_notes": len(nodes) - len(non_sticky),
        "branch_nodes": branch_nodes,
        "nodes": nodes,
        "connections": connections,
        "settings": wf.get("settings", {}),
    }


def main() -> int:
    errors: list[str] = []

    monolith = validate_single_workflow(MONOLITH_FILE, errors)
    modular_stats: dict[str, dict] = {}

    for fname in EXPECTED_MODULAR_FILES:
        modular_stats[fname] = validate_single_workflow(MODULAR_DIR / fname, errors)

    if errors:
        print("VALIDATION FAILED (structural errors):")
        for e in errors:
            print(f"  - {e}")
        return 1

    # Monolith checks: confirm it has NO sub-workflow calls and NO errorWorkflow isolation
    mono_exec_calls = [
        n for n in monolith["nodes"] if n["type"] == "n8n-nodes-base.executeWorkflow"
    ]
    if mono_exec_calls:
        errors.append("Monolith should not call executeWorkflow sub-workflows.")
    if monolith["logic_nodes"] < 35:
        errors.append(
            f"Monolith logic_nodes={monolith['logic_nodes']} is too small for a realistic full-pipeline monolith."
        )

    # Orchestrator checks: every executeWorkflow call must use defineBelow + continueErrorOutput
    orch = modular_stats["00-orchestrator-invoice-intake.json"]
    orch_calls = [
        n for n in orch["nodes"] if n["type"] == "n8n-nodes-base.executeWorkflow"
    ]
    if len(orch_calls) < 5:
        errors.append(
            f"Orchestrator must call at least 5 sub-workflows; found {len(orch_calls)}."
        )
    for call in orch_calls:
        params = call.get("parameters", {})
        wf_inputs = params.get("workflowInputs", {})
        if wf_inputs.get("mappingMode") != "defineBelow":
            errors.append(
                f"Orchestrator node '{call['name']}' must use mappingMode='defineBelow' (no Accept all data)."
            )
        if not wf_inputs.get("value"):
            errors.append(
                f"Orchestrator node '{call['name']}' has empty workflowInputs.value."
            )
        if call.get("onError") != "continueErrorOutput":
            errors.append(
                f"Orchestrator node '{call['name']}' must set onError='continueErrorOutput' for seam isolation."
            )
        # Ensure error branch (output index 1) is actually wired
        main_out = orch["connections"].get(call["name"], {}).get("main", [])
        if len(main_out) < 2 or not main_out[1]:
            errors.append(
                f"Orchestrator node '{call['name']}' has no error output wire on main[1]."
            )

    if not orch["settings"].get("errorWorkflow"):
        errors.append("Orchestrator must declare settings.errorWorkflow for the folder Error Workflow.")

    # Sub-workflow checks: typed workflowInputs, Manual Trigger test harness, Return Contract node
    typed_sub_count = 0
    harness_sub_count = 0
    return_contract_count = 0

    for fname in SUB_WORKFLOW_FILES:
        st = modular_stats[fname]
        nodes_by_type: dict[str, list[dict]] = {}
        for n in st["nodes"]:
            nodes_by_type.setdefault(n["type"], []).append(n)

        triggers = nodes_by_type.get("n8n-nodes-base.executeWorkflowTrigger", [])
        if len(triggers) != 1:
            errors.append(f"{fname}: expected 1 executeWorkflowTrigger, found {len(triggers)}")
        else:
            tparams = triggers[0].get("parameters", {})
            vals = (tparams.get("workflowInputs") or {}).get("values") or []
            if tparams.get("inputSource") == "passthrough" or not vals:
                errors.append(f"{fname}: trigger must define typed workflowInputs (never passthrough)")
            else:
                for v in vals:
                    if not v.get("name") or not v.get("type"):
                        errors.append(f"{fname}: workflowInput missing name or type: {v}")
                typed_sub_count += 1

        if nodes_by_type.get("n8n-nodes-base.manualTrigger") and any(
            n["name"] == "Test Input" for n in st["nodes"]
        ) and any(n["name"] == "Combine Input" for n in st["nodes"]):
            harness_sub_count += 1
        else:
            errors.append(f"{fname}: missing Manual Trigger + Test Input + Combine Input harness (#5032 pattern)")

        if any(n["name"] == "Return Contract" for n in st["nodes"]):
            return_contract_count += 1
        else:
            errors.append(f"{fname}: missing explicit 'Return Contract' output node")

        if not st["settings"].get("errorWorkflow"):
            errors.append(f"{fname}: missing settings.errorWorkflow")

    # Dedicated Error Workflow check
    err_wf = modular_stats["99-error-workflow-invoice-ops.json"]
    if not any(n["type"] == "n8n-nodes-base.errorTrigger" for n in err_wf["nodes"]):
        errors.append("99-error-workflow-invoice-ops.json: missing errorTrigger node")

    if errors:
        print("VALIDATION FAILED (contract / isolation checks):")
        for e in errors:
            print(f"  - {e}")
        return 1

    # Compute measured comparison metrics
    mod_total_logic = sum(st["logic_nodes"] for st in modular_stats.values())
    mod_total_all = sum(st["total_nodes"] for st in modular_stats.values())
    mod_max_logic = max(st["logic_nodes"] for st in modular_stats.values())
    mod_max_all = max(st["total_nodes"] for st in modular_stats.values())
    mod_max_branches = max(st["branch_nodes"] for st in modular_stats.values())

    print("=== VALIDATION PASSED: ALL STRUCTURAL & CONTRACT CHECKS GREEN ===\n")
    print("Measured Architecture Diff (from generated n8n JSONs):")
    print(f"  Monolith workflow        : {monolith['total_nodes']} total nodes ({monolith['logic_nodes']} logic, {monolith['sticky_notes']} sticky notes), {monolith['branch_nodes']} branch nodes on 1 canvas")
    print(f"  Modular folder (7 files) : {mod_total_all} total nodes ({mod_total_logic} logic across 7 canvases)")
    print(f"  Largest modular canvas   : {mod_max_all} total nodes ({mod_max_logic} logic), max {mod_max_branches} branch nodes")
    print(f"  Typed input contracts    : {typed_sub_count}/{len(SUB_WORKFLOW_FILES)} sub-workflows (0 Accept all data)")
    print(f"  Local test harnesses     : {harness_sub_count}/{len(SUB_WORKFLOW_FILES)} sub-workflows (#5032 Manual Trigger + Test Input)")
    print(f"  Explicit return schemas  : {return_contract_count}/{len(SUB_WORKFLOW_FILES)} sub-workflows")
    print(f"  Seam error isolation     : {len(orch_calls)}/{len(orch_calls)} parent sub-workflow calls wired with continueErrorOutput")
    print("\nPer-workflow breakdown (modular-folder/):")
    for fname in EXPECTED_MODULAR_FILES:
        st = modular_stats[fname]
        print(f"  - {fname:42s} | {st['total_nodes']:2d} total ({st['logic_nodes']:2d} logic, {st['branch_nodes']:2d} branches)")

    return 0


if __name__ == "__main__":
    sys.exit(main())
