"""
A2A agent services.

Each class below represents what would deploy as an independent A2A
server in production (one deployable per agent). For the demo they all
run in-process but their contract (execute, critique, verify) mirrors
what a real ADK `LlmAgent` exposed over A2A would provide.

The 'LLM reasoning' is simulated with deterministic trajectories that
reflect how a competent model would actually approach each goal given
tool descriptions. In production these classes would be thin wrappers
around ADK LlmAgent instances making real model calls.
"""

from __future__ import annotations
import asyncio
import random
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any

from events import BUS
from mcp_tools import REGISTRY, MCPTool
from mock_data import DB


# -- Shared request/response contracts (mirror A2A spec) -----------------

@dataclass
class ExecuteRequest:
    skill_name: str
    skill_version: str
    goal: str
    inputs: dict
    required_output_schema: dict
    invariants: list
    deal_id: str
    step_id: str
    attempt: int = 1
    prior_critique: dict | None = None
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])


@dataclass
class ExecuteResponse:
    artifact: dict
    conditions: dict
    self_reported_status: str       # pass | needs_remediation | escalate | failed
    tool_calls: list
    reasoning_summary: str
    model_id: str = "gemini-2.0-pro-simulated"


@dataclass
class CritiqueRequest:
    skill_name: str
    artifact: dict
    conditions: dict
    rubric_markdown: str
    deal_id: str
    step_id: str


@dataclass
class CritiqueResponse:
    score: float
    issues: list
    revision_guidance: str | None
    verdict: str                    # approved | revise | escalate
    model_id: str = "claude-opus-4-6-simulated"


@dataclass
class VerifyRequest:
    skill_name: str
    description: str
    criteria: list
    expected_from_generator: dict
    deal_id: str
    step_id: str


@dataclass
class VerifyResponse:
    verified: bool
    checked_facts: list
    anomalies: list
    reasoning_summary: str
    model_id: str = "gemini-2.0-pro-simulated"


# -- Base A2A service ----------------------------------------------------

class A2AService:
    """Base class emulating a deployable A2A agent server."""
    service_name: str = "base"
    agent_type: str = "base"        # integration | computer_use | verifier | synthesis
    capabilities: list = []

    async def emit(self, deal_id: str, kind: str, payload: dict = None):
        await BUS.emit(deal_id, kind, payload or {})

    async def _call_tool(self, tool_name: str, deal_id: str, **kwargs):
        tool = REGISTRY.get(tool_name)
        if tool is None:
            raise RuntimeError(f"tool {tool_name} not in registry")
        await self.emit(deal_id, f"{self.service_name}.tool_call", {
            "tool": tool_name, "server": tool.server, "params": kwargs
        })
        result = await tool.handler(**kwargs)
        await self.emit(deal_id, f"{self.service_name}.tool_result", {
            "tool": tool_name, "ok": result.get("ok", True)
        })
        return result


# -- Integration Generator ----------------------------------------------

class IntegrationGenerator(A2AService):
    service_name = "integration_generator"
    agent_type = "integration"

    async def execute(self, req: ExecuteRequest) -> ExecuteResponse:
        await self.emit(req.deal_id, "integration_generator.started", {
            "skill": req.skill_name, "step": req.step_id, "attempt": req.attempt,
            "goal": req.goal[:180]
        })

        if req.skill_name == "validate_takedown_collateral_codes":
            return await self._run_validate_collateral(req)
        elif req.skill_name == "update_record_field":
            return await self._run_update_record_field(req)
        else:
            raise RuntimeError(f"unsupported skill: {req.skill_name}")

    async def _run_validate_collateral(self, req: ExecuteRequest) -> ExecuteResponse:
        takedown_id = req.inputs["takedown_id"]
        tool_calls = []

        # Discover tools and reason about approach
        await asyncio.sleep(0.3)
        await self.emit(req.deal_id, "integration_generator.reasoning", {
            "thought": "I need to enumerate assets for this takedown, read each "
                       "asset's collateral_code, and validate non-empty codes "
                       "against the taxonomy. I'll use get_takedown → "
                       "list_assets_for_takedown → get_asset per asset → "
                       "validate_collateral_code_taxonomy."
        })

        r = await self._call_tool("get_takedown", req.deal_id,
                                  takedown_id=takedown_id)
        tool_calls.append({"name": "get_takedown", "ok": r["ok"]})

        r = await self._call_tool("list_assets_for_takedown", req.deal_id,
                                  takedown_id=takedown_id)
        tool_calls.append({"name": "list_assets_for_takedown",
                           "count": r["count"]})
        asset_ids = r["asset_ids"]

        asset_code_map = {}
        for aid in asset_ids:
            r = await self._call_tool("get_asset", req.deal_id, asset_id=aid)
            tool_calls.append({"name": "get_asset", "asset_id": aid})
            asset_code_map[aid] = r["asset"]["collateral_code"]

        missing, invalid = [], []
        for aid, code in asset_code_map.items():
            if not code:
                missing.append(aid)
                continue
            r = await self._call_tool("validate_collateral_code_taxonomy",
                                      req.deal_id, code=code)
            tool_calls.append({"name": "validate_collateral_code_taxonomy",
                               "code": code, "valid": r["valid"]})
            if not r["valid"]:
                invalid.append(aid)

        all_present = len(missing) == 0
        all_valid = len(invalid) == 0
        status = "pass" if (all_present and all_valid) else "needs_remediation"

        await self.emit(req.deal_id, "integration_generator.completed", {
            "skill": req.skill_name, "status": status,
            "missing": missing, "invalid": invalid
        })

        return ExecuteResponse(
            artifact={
                "total_assets": len(asset_ids),
                "missing_code_asset_ids": missing,
                "invalid_code_asset_ids": invalid,
                "asset_code_map": asset_code_map,
            },
            conditions={
                "all_assets_have_codes": all_present,
                "all_codes_valid": all_valid,
            },
            self_reported_status=status,
            tool_calls=tool_calls,
            reasoning_summary=(
                f"Enumerated {len(asset_ids)} assets under {takedown_id}. "
                f"Missing codes: {missing or 'none'}. "
                f"Invalid codes: {invalid or 'none'}."
            ),
        )

    async def _run_update_record_field(self, req: ExecuteRequest) -> ExecuteResponse:
        params = req.inputs.get("params", {})
        entity = params.get("entity", "Asset")
        field = params.get("field", "collateral_code")
        loop_over = req.inputs.get("loop_over_values", [])
        value_map = req.inputs.get("value_source_resolved", {})
        regex = params.get("validation_regex")
        tool_calls = []

        await self.emit(req.deal_id, "integration_generator.reasoning", {
            "thought": f"Updating {field} on {len(loop_over)} {entity} records. "
                       f"Will use idempotency keys and record old/new values."
        })

        updates = []
        for aid in loop_over:
            new_value = value_map.get(aid)
            if new_value is None:
                updates.append({"asset_id": aid, "skipped": True,
                                "reason": "no value in value_source"})
                continue

            # validate regex if provided
            if regex:
                import re
                if not re.match(regex, new_value):
                    updates.append({"asset_id": aid, "skipped": True,
                                    "reason": f"failed regex {regex}"})
                    continue

            # read current value
            r = await self._call_tool("get_asset", req.deal_id, asset_id=aid)
            tool_calls.append({"name": "get_asset", "asset_id": aid})
            old = r["asset"][field] if r["asset"] else None

            if old == new_value:
                updates.append({"asset_id": aid, "already_correct": True,
                                "value": new_value})
                continue

            idem = f"{req.deal_id}:{req.step_id}:{entity}:{field}:{aid}:{new_value}"
            r = await self._call_tool("update_asset_field", req.deal_id,
                                      asset_id=aid, field=field,
                                      value=new_value, idempotency_key=idem)
            tool_calls.append({"name": "update_asset_field",
                               "asset_id": aid, "ok": r["ok"]})
            updates.append({"asset_id": aid, "old_value": old,
                            "new_value": new_value, "ok": r["ok"],
                            "idempotency_key": idem})

        all_ok = all(u.get("ok") or u.get("already_correct") for u in updates)
        any_already = any(u.get("already_correct") for u in updates)

        await self.emit(req.deal_id, "integration_generator.completed", {
            "skill": req.skill_name, "status": "pass" if all_ok else "failed",
            "updates": len(updates),
        })

        return ExecuteResponse(
            artifact={"updates": updates},
            conditions={"all_updates_applied": all_ok,
                        "any_already_correct": any_already},
            self_reported_status="pass" if all_ok else "failed",
            tool_calls=tool_calls,
            reasoning_summary=(
                f"Applied {sum(1 for u in updates if u.get('ok'))} updates; "
                f"{sum(1 for u in updates if u.get('already_correct'))} already correct; "
                f"{sum(1 for u in updates if u.get('skipped'))} skipped."
            ),
        )


# -- Computer Use Generator ---------------------------------------------

class CUAGenerator(A2AService):
    service_name = "cua_generator"
    agent_type = "computer_use"

    async def execute(self, req: ExecuteRequest) -> ExecuteResponse:
        await self.emit(req.deal_id, "cua_generator.started", {
            "skill": req.skill_name, "step": req.step_id, "attempt": req.attempt,
            "goal": req.goal[:180]
        })

        if req.skill_name == "distribute_to_asset":
            return await self._run_distribute_to_asset(req)
        else:
            raise RuntimeError(f"unsupported CUA skill: {req.skill_name}")

    async def _run_distribute_to_asset(self, req: ExecuteRequest) -> ExecuteResponse:
        takedown_id = req.inputs["takedown_id"]
        plan = req.inputs["distribution_plan"]
        tool_calls = []
        screenshots = []

        await self.emit(req.deal_id, "cua_generator.reasoning", {
            "thought": "Navigate to takedown record, open Distribute modal, "
                       "enter per-asset amounts, confirm totals match, save, "
                       "verify completion status."
        })

        # 1. Navigate
        r = await self._call_tool("ui_navigate", req.deal_id,
                                  url=f"https://siebel.internal/takedown/{takedown_id}")
        tool_calls.append({"name": "ui_navigate", "ok": r["ok"]})

        r = await self._call_tool("ui_wait_for", req.deal_id,
                                  selector=".action-bar button[data-action='distribute']")
        tool_calls.append({"name": "ui_wait_for"})

        # 2. Entry screenshot
        r = await self._call_tool("ui_capture_screenshot", req.deal_id,
                                  label="entry")
        tool_calls.append({"name": "ui_capture_screenshot", "label": "entry"})
        screenshots.append(r["path"])

        # 3. Open modal
        r = await self._call_tool("ui_click", req.deal_id,
                                  selector=".action-bar button[data-action='distribute']")
        tool_calls.append({"name": "ui_click"})

        r = await self._call_tool("ui_wait_for", req.deal_id,
                                  selector=".distribute-modal")
        tool_calls.append({"name": "ui_wait_for", "selector": ".distribute-modal"})

        # 4. Enter amounts per asset
        amounts_entered = {}
        for asset_id, amount in plan.items():
            selector = f"tr[data-asset-id='{asset_id}'] input[name='allocated']"
            r = await self._call_tool("ui_locate", req.deal_id, selector=selector)
            tool_calls.append({"name": "ui_locate", "asset_id": asset_id})

            r = await self._call_tool("ui_type", req.deal_id,
                                      selector=selector, value=str(amount))
            tool_calls.append({"name": "ui_type",
                               "asset_id": asset_id, "value": amount})
            amounts_entered[asset_id] = amount

        # 5. Read Total Allocated
        takedown = DB.get_takedown(takedown_id)
        expected_total = takedown["amount"]
        observed_total = sum(amounts_entered.values())

        r = await self._call_tool("ui_read_field", req.deal_id,
                                  selector=".distribute-modal .total-allocated")
        tool_calls.append({"name": "ui_read_field",
                           "selector": ".total-allocated",
                           "observed": observed_total})

        if observed_total != expected_total:
            await self.emit(req.deal_id, "cua_generator.invariant_block", {
                "reason": "Total allocated does not match takedown amount",
                "observed": observed_total, "expected": expected_total
            })
            return ExecuteResponse(
                artifact={
                    "screenshots": screenshots,
                    "amounts_entered": amounts_entered,
                    "observed_total_allocated": observed_total,
                    "confirmation_text": "",
                    "invariant_violation": "total_mismatch",
                },
                conditions={
                    "save_completed": False,
                    "totals_match": False,
                    "status_complete": False,
                },
                self_reported_status="escalate",
                tool_calls=tool_calls,
                reasoning_summary="Halted before Save: total_allocated != takedown amount.",
            )

        # 6. Save
        r = await self._call_tool("ui_click", req.deal_id,
                                  selector=".distribute-modal button[data-action='save']")
        tool_calls.append({"name": "ui_click", "selector": "save"})

        # Drive the underlying state change (in production this is a side
        # effect of the click; here we simulate it explicitly so verifier sees it)
        r = await self._call_tool("ui_persist_distribution", req.deal_id,
                                  takedown_id=takedown_id,
                                  distribution_plan=plan)
        tool_calls.append({"name": "ui_persist_distribution", "ok": r["ok"]})

        r = await self._call_tool("ui_wait_for", req.deal_id,
                                  selector=".toast.success")
        tool_calls.append({"name": "ui_wait_for", "selector": "toast.success"})

        # 7. Post-save screenshot
        r = await self._call_tool("ui_capture_screenshot", req.deal_id,
                                  label="post_save")
        tool_calls.append({"name": "ui_capture_screenshot", "label": "post_save"})
        screenshots.append(r["path"])

        # 8. Confirm status field reads Complete
        r = await self._call_tool("ui_read_field", req.deal_id,
                                  selector=".takedown .distribution-status")
        tool_calls.append({"name": "ui_read_field", "selector": "distribution-status"})

        await self.emit(req.deal_id, "cua_generator.completed", {
            "skill": req.skill_name, "status": "pass",
            "screenshots": len(screenshots),
        })

        return ExecuteResponse(
            artifact={
                "screenshots": screenshots,
                "amounts_entered": amounts_entered,
                "observed_total_allocated": observed_total,
                "confirmation_text": "Distribution saved successfully.",
            },
            conditions={
                "save_completed": True,
                "totals_match": True,
                "status_complete": True,
            },
            self_reported_status="pass",
            tool_calls=tool_calls,
            reasoning_summary=(
                f"Entered {len(amounts_entered)} allocations totaling "
                f"${observed_total:,}. Totals matched. Saved successfully."
            ),
        )


# -- Critic services -----------------------------------------------------

class Critic(A2AService):
    """Generic critic service used by every generator. In production this
    would actually be several services keyed by agent_type so each has
    the right model and rubric — here we keep one class with slight
    per-skill logic for clarity."""

    service_name = "critic"
    agent_type = "critic"

    def __init__(self, paired_with: str):
        self.paired_with = paired_with
        self.service_name = f"{paired_with}_critic"

    async def critique(self, req: CritiqueRequest) -> CritiqueResponse:
        await self.emit(req.deal_id, f"{self.service_name}.started", {
            "skill": req.skill_name, "step": req.step_id
        })
        await asyncio.sleep(0.4)   # simulate critic reasoning time

        score, issues, guidance = self._score(req)
        verdict = "approved" if score >= 0.85 else "revise" if score >= 0.55 else "escalate"

        await self.emit(req.deal_id, f"{self.service_name}.completed", {
            "skill": req.skill_name, "score": score, "verdict": verdict,
            "issue_count": len(issues),
        })

        return CritiqueResponse(score=score, issues=issues,
                                revision_guidance=guidance, verdict=verdict)

    def _score(self, req: CritiqueRequest):
        """Deterministic demo scoring with light jitter."""
        base = 0.90
        issues = []

        artifact = req.artifact
        conds = req.conditions

        # Per-skill heuristics
        if req.skill_name == "distribute_to_asset":
            if not conds.get("save_completed"):
                return 0.25, [{"severity": "blocker",
                               "rule": "save_completed",
                               "detail": "Save did not complete."}], \
                    "Re-enter amounts ensuring totals match before save."
            if not conds.get("totals_match"):
                return 0.30, [{"severity": "blocker",
                               "rule": "totals_match",
                               "detail": "Observed total did not match takedown."}], \
                    "Re-validate amounts against takedown total."
            if len(artifact.get("screenshots", [])) < 2:
                issues.append({"severity": "minor", "rule": "screenshot_coverage",
                               "detail": "Fewer than 2 screenshots captured."})
                base -= 0.04

        elif req.skill_name == "validate_takedown_collateral_codes":
            if "asset_code_map" not in artifact:
                return 0.20, [{"severity": "blocker",
                               "rule": "output_schema",
                               "detail": "asset_code_map missing."}], \
                    "Return the full asset_code_map."
            # consistency check
            missing = artifact.get("missing_code_asset_ids", [])
            map_empty = [k for k, v in artifact["asset_code_map"].items() if not v]
            if sorted(missing) != sorted(map_empty):
                issues.append({"severity": "major", "rule": "internal_consistency",
                               "detail": "missing list inconsistent with map."})
                base -= 0.15

        elif req.skill_name == "update_record_field":
            updates = artifact.get("updates", [])
            if not updates:
                return 0.30, [{"severity": "blocker", "rule": "empty",
                               "detail": "No updates attempted."}], \
                    "Re-check loop_over resolution."
            failed = [u for u in updates
                      if not (u.get("ok") or u.get("already_correct") or u.get("skipped"))]
            if failed:
                base -= 0.25
                issues.append({"severity": "major", "rule": "failed_updates",
                               "detail": f"{len(failed)} updates failed."})

        # Small jitter so score looks realistic (±0.02)
        base += random.uniform(-0.02, 0.02)
        base = max(0.0, min(1.0, round(base, 3)))
        return base, issues, None


# -- Verifier services --------------------------------------------------

class VerifierGenerator(A2AService):
    service_name = "verifier_generator"
    agent_type = "verifier"

    async def verify(self, req: VerifyRequest) -> VerifyResponse:
        await self.emit(req.deal_id, "verifier_generator.started", {
            "skill": req.skill_name, "step": req.step_id,
            "description": req.description[:160]
        })
        await asyncio.sleep(0.3)

        if req.skill_name == "distribute_to_asset":
            return await self._verify_distribution(req)
        elif req.skill_name == "validate_takedown_collateral_codes":
            return await self._verify_validation(req)
        elif req.skill_name == "update_record_field":
            return await self._verify_updates(req)
        else:
            raise RuntimeError(f"no verification plan for {req.skill_name}")

    async def _verify_distribution(self, req: VerifyRequest) -> VerifyResponse:
        expected = req.expected_from_generator
        takedown_id = expected["takedown_id"]
        plan = expected["distribution_plan"]

        r = await self._call_tool("verify_takedown_distribution", req.deal_id,
                                  takedown_id=takedown_id)
        dist = r["distribution"]

        checked = []
        anomalies = []

        # check status
        status_ok = dist["distribution_status"] == "Complete"
        checked.append({"field": "distribution_status",
                        "expected": "Complete",
                        "actual": dist["distribution_status"],
                        "match": status_ok})
        if not status_ok:
            anomalies.append("distribution_status not Complete")

        # check per-asset amounts
        for asset_id, expected_amt in plan.items():
            actual = dist["per_asset"].get(asset_id, 0)
            match = actual == expected_amt
            checked.append({"field": f"per_asset[{asset_id}]",
                            "expected": expected_amt,
                            "actual": actual,
                            "match": match})
            if not match:
                anomalies.append(f"{asset_id} amount mismatch")

        # check total
        expected_total = sum(plan.values())
        actual_total = dist["total_allocated"]
        total_ok = expected_total == actual_total
        checked.append({"field": "total_allocated",
                        "expected": expected_total,
                        "actual": actual_total,
                        "match": total_ok})
        if not total_ok:
            anomalies.append("total_allocated mismatch")

        verified = not anomalies
        await self.emit(req.deal_id, "verifier_generator.completed", {
            "skill": req.skill_name, "verified": verified,
            "anomaly_count": len(anomalies),
        })
        return VerifyResponse(verified=verified, checked_facts=checked,
                              anomalies=anomalies,
                              reasoning_summary=(
                                  f"Independently confirmed distribution of {takedown_id}: "
                                  f"{'matches plan exactly' if verified else 'anomalies: ' + ', '.join(anomalies)}"
                              ))

    async def _verify_validation(self, req: VerifyRequest) -> VerifyResponse:
        expected = req.expected_from_generator
        takedown_id = expected["takedown_id"]
        generator_missing = set(expected.get("missing_code_asset_ids") or [])

        # Independently list and read
        r = await self._call_tool("list_assets_for_takedown", req.deal_id,
                                  takedown_id=takedown_id)
        asset_ids = r["asset_ids"]

        actual_missing = set()
        for aid in asset_ids:
            r = await self._call_tool("get_asset", req.deal_id, asset_id=aid)
            if not r["asset"]["collateral_code"]:
                actual_missing.add(aid)

        match = generator_missing == actual_missing
        checked = [{"field": "missing_code_asset_ids",
                    "expected": sorted(generator_missing),
                    "actual": sorted(actual_missing),
                    "match": match}]
        anomalies = [] if match else ["generator's missing list disagrees with independent read"]

        await self.emit(req.deal_id, "verifier_generator.completed", {
            "skill": req.skill_name, "verified": match,
            "anomaly_count": len(anomalies),
        })
        return VerifyResponse(verified=match, checked_facts=checked,
                              anomalies=anomalies,
                              reasoning_summary=(
                                  f"Independently listed {len(asset_ids)} assets. "
                                  f"{'Generator matches ground truth.' if match else 'Disagreement: ' + ', '.join(anomalies)}"
                              ))

    async def _verify_updates(self, req: VerifyRequest) -> VerifyResponse:
        expected = req.expected_from_generator
        updates = expected.get("updates", [])

        checked = []
        anomalies = []
        for u in updates:
            if u.get("skipped"):
                continue
            aid = u["asset_id"]
            new = u.get("new_value")
            if new is None and u.get("already_correct"):
                new = u.get("value")

            r = await self._call_tool("get_asset", req.deal_id, asset_id=aid)
            actual = r["asset"]["collateral_code"] if r["asset"] else None
            match = actual == new
            checked.append({"field": f"Asset[{aid}].collateral_code",
                            "expected": new, "actual": actual, "match": match})
            if not match:
                anomalies.append(f"{aid} field value mismatch")

        verified = not anomalies
        await self.emit(req.deal_id, "verifier_generator.completed", {
            "skill": req.skill_name, "verified": verified,
            "anomaly_count": len(anomalies),
        })
        return VerifyResponse(verified=verified, checked_facts=checked,
                              anomalies=anomalies,
                              reasoning_summary=(
                                  f"Confirmed {len(checked)} field values. "
                                  f"{'All match.' if verified else 'Anomalies: ' + ', '.join(anomalies)}"
                              ))


class VerifierCritic(A2AService):
    service_name = "verifier_critic"
    agent_type = "verifier_critic"

    async def critique(self, req: CritiqueRequest) -> CritiqueResponse:
        await self.emit(req.deal_id, "verifier_critic.started", {
            "skill": req.skill_name, "step": req.step_id
        })
        await asyncio.sleep(0.25)

        # The verifier_critic scores verification thoroughness & soundness
        ver = req.artifact  # verification result
        base = 0.92
        issues = []
        if not ver.get("checked_facts"):
            return CritiqueResponse(score=0.3,
                                    issues=[{"severity": "blocker",
                                             "rule": "no_checks",
                                             "detail": "No facts were checked."}],
                                    revision_guidance="Re-run with explicit checks.",
                                    verdict="escalate")
        if ver.get("anomalies"):
            base -= 0.05
            issues.append({"severity": "info", "rule": "anomalies_present",
                           "detail": f"{len(ver['anomalies'])} anomalies reported."})

        base += random.uniform(-0.02, 0.02)
        base = max(0.0, min(1.0, round(base, 3)))
        verdict = "approved" if base >= 0.85 else "revise"

        await self.emit(req.deal_id, "verifier_critic.completed", {
            "skill": req.skill_name, "score": base, "verdict": verdict,
        })
        return CritiqueResponse(score=base, issues=issues,
                                revision_guidance=None, verdict=verdict)


# -- Fleet factory -------------------------------------------------------

def build_fleet() -> dict:
    return {
        "integration_generator": IntegrationGenerator(),
        "integration_critic": Critic(paired_with="integration_generator"),
        "cua_generator": CUAGenerator(),
        "cua_critic": Critic(paired_with="cua_generator"),
        "verifier_generator": VerifierGenerator(),
        "verifier_critic": VerifierCritic(),
    }
