"""
Deterministic orchestrator.

Reads the master skill YAML, dispatches steps to A2A agents, runs the
reflection+verification loop, applies YAML transition rules, and
handles HITL suspension/resume.

No LLM is involved in routing — the LLM only runs inside generators,
critics, and verifiers. This is what makes the flow deterministic.
"""

from __future__ import annotations
import asyncio
import re
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

import yaml

from agents import (
    ExecuteRequest, CritiqueRequest, VerifyRequest,
    build_fleet,
)
from events import BUS
from mock_data import DB


SKILLS_DIR = Path(__file__).parent / "skills"


# -- Skill Registry ------------------------------------------------------

class SkillRegistry:
    def __init__(self, skills_dir: Path):
        self._by_name: dict[str, dict] = {}
        for p in skills_dir.glob("*.yaml"):
            with p.open() as f:
                skill = yaml.safe_load(f)
                if skill.get("name") != "deal_review":
                    self._by_name[f"{skill['name']}@{skill['version']}"] = skill

    def get(self, ref: str) -> dict:
        if ref not in self._by_name:
            raise KeyError(f"skill not found: {ref}")
        return self._by_name[ref]


def load_master_skill() -> dict:
    with (SKILLS_DIR / "master_skill.yaml").open() as f:
        return yaml.safe_load(f)


# -- State ---------------------------------------------------------------

class DealState:
    """Simple state container with namespaced slices. In production this
    is event-sourced in a durable store."""

    def __init__(self, deal_id: str):
        self.deal_id = deal_id
        self._s: dict = {
            "deal": {}, "takedown": {}, "validation": {},
            "lookups": {}, "cua": {}, "history": [],
        }

    def init_from_db(self):
        self._s["deal"] = DB.get_deal("D-4421")
        self._s["takedown"] = DB.get_takedown("TD-88421")
        self._s["lookups"] = {
            "collateral_codes_by_asset": DB.get_lookup("collateral_codes_by_asset"),
        }

    def get_path(self, path: str):
        # simple {state.x.y.z} path resolution
        parts = path.replace("state.", "").split(".")
        cur = self._s
        for p in parts:
            cur = cur.get(p) if isinstance(cur, dict) else None
            if cur is None:
                return None
        return cur

    def set_slice(self, name: str, value):
        self._s[name] = value

    def merge(self, name: str, value: dict):
        self._s.setdefault(name, {}).update(value)

    def snapshot(self) -> dict:
        return {
            "deal": self._s["deal"],
            "takedown": self._s["takedown"],
            "validation": self._s.get("validation", {}),
            "lookups": self._s["lookups"],
            "history": self._s["history"],
        }

    def append_history(self, entry: dict):
        self._s["history"].append(entry)


# -- Orchestrator -------------------------------------------------------

@dataclass
class SkillVerdict:
    step_id: str
    skill: str
    status: str
    artifact: dict
    conditions: dict
    critic_score: float = 0.0
    critic_issues: list = field(default_factory=list)
    verifier_result: dict = field(default_factory=dict)
    verifier_score: float = 0.0
    attempts: int = 1
    hitl_triggered: bool = False
    hitl_reason: str = ""


class Orchestrator:
    def __init__(self):
        self.registry = SkillRegistry(SKILLS_DIR)
        self.master = load_master_skill()
        self.fleet = build_fleet()
        self.state = DealState("D-4421")
        self.state.init_from_db()
        self._remediation_counts: dict[str, int] = {}
        self._hitl_resolution: asyncio.Future | None = None
        self._running = False

    # -- Lifecycle ------------------------------------------------------

    async def run(self):
        if self._running:
            return
        self._running = True
        DB.reset()
        self.state = DealState("D-4421")
        self.state.init_from_db()
        self._remediation_counts = {}

        await BUS.emit(self.state.deal_id, "workflow.started", {
            "deal": self.state.snapshot()["deal"],
            "takedown": self.state.snapshot()["takedown"],
        })

        current_id = self.master["steps"][0]["id"]
        try:
            while current_id and current_id != "end":
                step = self._find_step(current_id)
                verdict = await self._dispatch_step(step)

                if verdict.hitl_triggered:
                    # suspend and wait for resolution
                    approval = await self._wait_for_hitl(verdict)
                    if approval.get("action") == "reject":
                        await BUS.emit(self.state.deal_id, "workflow.halted", {
                            "reason": "HITL reject", "step": step["id"],
                        })
                        break

                # apply transitions
                next_id = self._apply_transition(step, verdict)
                await BUS.emit(self.state.deal_id, "workflow.transition", {
                    "from": step["id"], "to": next_id,
                    "status": verdict.status,
                })
                current_id = next_id

            if current_id == "end":
                await BUS.emit(self.state.deal_id, "workflow.completed", {
                    "state": self.state.snapshot(),
                })
        finally:
            self._running = False

    def _find_step(self, step_id: str) -> dict:
        for s in self.master["steps"]:
            if s["id"] == step_id:
                return s
        raise KeyError(f"step {step_id} not found in master skill")

    # -- Dispatch -------------------------------------------------------

    async def _dispatch_step(self, step: dict) -> SkillVerdict:
        skill_ref = step["skill"]
        skill = self.registry.get(skill_ref)

        # Resolve params with state-path substitution
        params = self._resolve_params(step.get("params", {}))

        # Special handling for update_record_field: pre-resolve loop_over
        # and value_source from state.
        inputs = dict(params)
        if skill["name"] == "update_record_field":
            loop_over_path = params.get("loop_over")
            value_source_path = params.get("value_source")
            inputs["loop_over_values"] = self.state.get_path(loop_over_path) or []
            inputs["value_source_resolved"] = self.state.get_path(value_source_path) or {}
            inputs["params"] = params

        await BUS.emit(self.state.deal_id, "step.dispatched", {
            "step_id": step["id"], "skill": skill["name"],
            "version": skill["version"], "params": params,
        })

        verdict = await self._reflection_loop(step, skill, inputs)
        await self._verify(step, skill, inputs, verdict)
        self._record_state_side_effects(skill, verdict)

        # Evaluate HITL triggers
        self._evaluate_hitl(skill, verdict)

        await BUS.emit(self.state.deal_id, "step.completed", {
            "step_id": step["id"], "status": verdict.status,
            "critic_score": verdict.critic_score,
            "verifier_score": verdict.verifier_score,
            "hitl_triggered": verdict.hitl_triggered,
        })
        return verdict

    def _resolve_params(self, params: dict) -> dict:
        """Resolve {state.x.y} references to real values."""
        resolved = {}
        for k, v in params.items():
            if isinstance(v, str) and v.startswith("{") and v.endswith("}"):
                path = v[1:-1]
                resolved[k] = self.state.get_path(path)
            else:
                resolved[k] = v
        return resolved

    # -- Reflection loop ------------------------------------------------

    async def _reflection_loop(self, step: dict, skill: dict,
                               inputs: dict) -> SkillVerdict:
        max_retries = skill.get("reflection", {}).get("max_retries", 2)
        thresholds = skill.get("reflection", {}).get("score_thresholds",
                                                     {"accept": 0.85,
                                                      "retry": 0.60,
                                                      "escalate": 0.40})

        agent_type = skill["execution"]["agent"]
        generator = self.fleet[f"{self._gen_prefix(agent_type)}_generator"]
        critic = self.fleet[f"{self._gen_prefix(agent_type)}_critic"]

        prior_critique = None
        exec_resp = None
        crit_resp = None

        for attempt in range(1, max_retries + 2):  # max_retries=2 → up to 3 tries
            exec_resp = await generator.execute(ExecuteRequest(
                skill_name=skill["name"],
                skill_version=skill["version"],
                goal=skill.get("goal", ""),
                inputs=inputs,
                required_output_schema=skill.get("required_output", {}),
                invariants=skill.get("invariants", []),
                deal_id=self.state.deal_id,
                step_id=step["id"],
                attempt=attempt,
                prior_critique=prior_critique,
            ))

            # If generator self-escalates on invariant, skip critic
            if exec_resp.self_reported_status == "escalate":
                return SkillVerdict(
                    step_id=step["id"], skill=skill["name"],
                    status="escalate",
                    artifact=exec_resp.artifact,
                    conditions=exec_resp.conditions,
                    attempts=attempt,
                )

            crit_resp = await critic.critique(CritiqueRequest(
                skill_name=skill["name"],
                artifact=exec_resp.artifact,
                conditions=exec_resp.conditions,
                rubric_markdown=skill.get("reflection", {}).get("critic_rubric", ""),
                deal_id=self.state.deal_id,
                step_id=step["id"],
            ))

            score = crit_resp.score
            if score >= thresholds["accept"]:
                break
            if score < thresholds["escalate"]:
                return SkillVerdict(
                    step_id=step["id"], skill=skill["name"],
                    status="escalate",
                    artifact=exec_resp.artifact,
                    conditions=exec_resp.conditions,
                    critic_score=score,
                    critic_issues=crit_resp.issues,
                    attempts=attempt,
                    hitl_reason="Critic score below hard floor",
                )
            if score < thresholds["retry"]:
                # medium band → HITL
                return SkillVerdict(
                    step_id=step["id"], skill=skill["name"],
                    status="escalate",
                    artifact=exec_resp.artifact,
                    conditions=exec_resp.conditions,
                    critic_score=score,
                    critic_issues=crit_resp.issues,
                    attempts=attempt,
                    hitl_reason="Critic score in HITL band",
                )
            # between retry and accept — retry with feedback
            prior_critique = {
                "score": score, "issues": crit_resp.issues,
                "guidance": crit_resp.revision_guidance,
            }

        # Build verdict from last exec/crit
        status = exec_resp.self_reported_status
        return SkillVerdict(
            step_id=step["id"], skill=skill["name"],
            status=status,
            artifact=exec_resp.artifact,
            conditions=exec_resp.conditions,
            critic_score=crit_resp.score if crit_resp else 0.0,
            critic_issues=crit_resp.issues if crit_resp else [],
            attempts=attempt,
        )

    def _gen_prefix(self, agent_type: str) -> str:
        if agent_type == "integration_agent":
            return "integration"
        if agent_type == "computer_use_agent":
            return "cua"
        if agent_type == "synthesis_agent":
            return "synthesis"
        raise ValueError(f"unknown agent type {agent_type}")

    # -- Verification ---------------------------------------------------

    async def _verify(self, step: dict, skill: dict,
                      inputs: dict, verdict: SkillVerdict):
        if verdict.status == "escalate":
            return  # skip verification on self-escalated steps

        ver_gen = self.fleet["verifier_generator"]
        ver_crit = self.fleet["verifier_critic"]

        expected = dict(verdict.artifact)
        # enrich with inputs so verifier knows what to check against
        if skill["name"] == "distribute_to_asset":
            expected["takedown_id"] = inputs["takedown_id"]
            expected["distribution_plan"] = inputs["distribution_plan"]
        elif skill["name"] == "validate_takedown_collateral_codes":
            expected["takedown_id"] = inputs["takedown_id"]
        elif skill["name"] == "update_record_field":
            # pass through; verifier uses artifact.updates
            pass

        ver_resp = await ver_gen.verify(VerifyRequest(
            skill_name=skill["name"],
            description=skill.get("verification", {}).get("description", ""),
            criteria=skill.get("verification", {}).get("criteria", []),
            expected_from_generator=expected,
            deal_id=self.state.deal_id,
            step_id=step["id"],
        ))

        # Score the verification itself
        crit_resp = await ver_crit.critique(CritiqueRequest(
            skill_name=skill["name"],
            artifact=asdict(ver_resp),
            conditions={},
            rubric_markdown="verifier must be thorough and accurate",
            deal_id=self.state.deal_id,
            step_id=step["id"],
        ))

        verdict.verifier_result = asdict(ver_resp)
        verdict.verifier_score = crit_resp.score

        if not ver_resp.verified:
            verdict.hitl_reason = "Verifier disagrees with generator"
            verdict.hitl_triggered = True

    # -- HITL -----------------------------------------------------------

    def _evaluate_hitl(self, skill: dict, verdict: SkillVerdict):
        triggers = skill.get("hitl", {}).get("triggers", [])
        mandatory = skill.get("hitl", {}).get("mandatory", False)

        if mandatory:
            verdict.hitl_triggered = True
            verdict.hitl_reason = verdict.hitl_reason or "Mandatory HITL on skill"
            return

        for t in triggers:
            if t == "cua_used" and skill["execution"]["agent"] == "computer_use_agent":
                verdict.hitl_triggered = True
                verdict.hitl_reason = verdict.hitl_reason or "CUA used (policy)"
            elif t == "verifier_disagrees_with_generator" \
                    and not verdict.verifier_result.get("verified", True):
                verdict.hitl_triggered = True
                verdict.hitl_reason = verdict.hitl_reason or "Verifier disagrees with generator"
            elif isinstance(t, dict) and "verifier_score_below" in t \
                    and verdict.verifier_score < t["verifier_score_below"]:
                verdict.hitl_triggered = True
                verdict.hitl_reason = verdict.hitl_reason or \
                    f"Verifier score below {t['verifier_score_below']}"

    async def _wait_for_hitl(self, verdict: SkillVerdict) -> dict:
        loop = asyncio.get_running_loop()
        self._hitl_resolution = loop.create_future()
        await BUS.emit(self.state.deal_id, "hitl.required", {
            "step_id": verdict.step_id,
            "skill": verdict.skill,
            "reason": verdict.hitl_reason,
            "artifact": verdict.artifact,
            "conditions": verdict.conditions,
            "critic_score": verdict.critic_score,
            "verifier_score": verdict.verifier_score,
            "verifier_result": verdict.verifier_result,
        })
        return await self._hitl_resolution

    def resolve_hitl(self, action: str, notes: str = ""):
        if self._hitl_resolution and not self._hitl_resolution.done():
            self._hitl_resolution.set_result({"action": action, "notes": notes})

    # -- State side effects --------------------------------------------

    def _record_state_side_effects(self, skill: dict, verdict: SkillVerdict):
        """After each step, persist relevant fields into deal state so
        downstream steps (and transition conditions) can read them."""
        if skill["name"] == "validate_takedown_collateral_codes":
            self.state.set_slice("validation", {
                "missing_code_asset_ids": verdict.artifact.get("missing_code_asset_ids", []),
                "invalid_code_asset_ids": verdict.artifact.get("invalid_code_asset_ids", []),
                "asset_code_map": verdict.artifact.get("asset_code_map", {}),
            })

    # -- Transitions ----------------------------------------------------

    def _apply_transition(self, step: dict, verdict: SkillVerdict) -> str:
        for t in step.get("transitions", []):
            cond = t["when"]
            if self._eval_condition(cond, verdict):
                if "action" in t and t["action"] == "mandatory_hitl":
                    # Already handled via HITL — if we reach here, treat as halt
                    return None
                return_to = t.get("return_to")
                if return_to:
                    # remediation loop: count against source step
                    key = return_to
                    self._remediation_counts[key] = self._remediation_counts.get(key, 0) + 1
                    if self._remediation_counts[key] > t.get("max_retries", 2):
                        return None    # exhausted — halt
                    return t.get("goto", return_to) if "goto" in t else return_to
                if "goto" in t:
                    # Apply goto; if transition also says return_to after goto,
                    # we track that via _remediation_counts on next evaluation.
                    return t["goto"]
        return None

    def _eval_condition(self, cond: str, verdict: SkillVerdict) -> bool:
        """Evaluate a safe subset: status equality and conditions.x booleans."""
        # Normalize
        c = cond.strip()
        ns = {
            "status": verdict.status,
            "conditions": verdict.conditions or {},
        }
        # Only allow patterns we expect. Reject anything with Python builtins.
        if not re.match(r"^[\w\s\.\[\]'\"!=><()&|]+$", c):
            return False
        try:
            # Safe eval — no builtins, minimal namespace
            return bool(eval(c, {"__builtins__": {}}, ns))
        except Exception:
            return False


# Singleton
ORCH = Orchestrator()
