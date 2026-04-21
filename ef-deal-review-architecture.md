# Equipment Finance Deal Review — Agentic AI Architecture

**Framework:** Google Agent Development Kit (ADK)
**Domain:** Equipment finance deal review process
**Style:** Skill-based, goal-directed, reflection-pattern agents over A2A topology with durable orchestration

---

## 1. Executive Summary

This document defines the architecture for an agentic AI system that automates the equipment finance deal review SOP. The system is built on Google ADK with agents exposed as A2A services, orchestrated by a durable workflow layer, and driven by a library of **skill files** that describe *what* each SOP step must achieve.

The design balances two requirements that normally conflict: **agentic flexibility** (agents reason about how to complete tasks) and **deterministic flow** (the sequence of steps, retries, escalations, and audit are reproducible). It resolves the tension through a layered separation — deterministic orchestrator on top, goal-directed skills in the middle, capable agents at the bottom.

Key properties:

- SOP steps are pre-converted into versioned skill files (goal + invariants + success criteria)
- Each step executes via one of a small set of generic agents (Integration, Computer Use, Synthesis, Verifier)
- Every step is scored by a critic and independently validated by a verifier
- Retry, escalation, and mandatory HITL are policy-driven, not ad-hoc
- Runtime step insertion supports deal-specific and dealer-specific variations safely
- The entire flow is durable, event-sourced, and replayable

---

## 2. Architectural Principles

1. **Deterministic shell, agentic core.** The orchestrator is a state machine with no LLM in its routing logic. Agents reason inside each step; the flow between steps is YAML.

2. **Skills are specifications, not scripts.** A skill tells the agent the goal, the invariants, the required output schema, and the success criteria. The agent decides tool composition.

3. **Generic agents, specific skills.** A small, stable set of agents (Integration, CUA, Verifier, Synthesis) is reused across the entire skill library. Adding a skill means dropping a markdown file; the agent layer does not change.

4. **Two independent observation channels.** Every step is evaluated by a critic (did the agent reason well?) and a verifier (did the world actually change?). These catch different failure classes.

5. **Durability is not optional.** Deals can span days with HITL pauses. The orchestrator runs on a durable workflow engine (Temporal) so crashes, restarts, and long-waits are free.

6. **Everything is an event.** Every dispatch, verdict, score, directive, and HITL decision is an append-only event. State is derived. This gives replay, time-travel debugging, and regulatory audit trails.

7. **Dynamism is a feature, not a bypass.** Runtime step insertion is a first-class mechanism — a Plan Composer produces a deal-specific master skill before execution. All dynamism is auditable.

---

## 3. System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                  Business Portal (web UI)                        │
│  ─ SOP authoring (procedures, thresholds, decision matrices)     │
│  ─ Dealer overrides & deal-specific directives                   │
│  ─ HITL review queue                                             │
│  ─ Deal monitoring & audit trail viewer                          │
└──────────────────────────┬──────────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│                   Plan Composer (ADK agent)                      │
│  Takes base master skill + deal profile + dealer profile +       │
│  directives, produces a frozen deal-specific master skill         │
└──────────────────────────┬──────────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│       Orchestrator (ADK custom agent on Temporal workflow)       │
│  ─ Reads master skill YAML, applies transitions                  │
│  ─ Dispatches steps to A2A agents                                │
│  ─ Runs reflection & verification loop                            │
│  ─ Handles retries, escalations, HITL suspension/resume          │
│  ─ Emits events to event store                                   │
└───────┬─────────────┬─────────────┬─────────────┬───────────────┘
        │             │             │             │
   ┌────▼────┐  ┌────▼─────┐  ┌────▼─────┐  ┌───▼──────┐
   │Integra- │  │Computer  │  │Verifier  │  │Synthesis │
   │tion A2A │  │Use A2A   │  │A2A       │  │A2A       │
   │(gen+    │  │(gen+     │  │(gen+     │  │(gen+     │
   │ critic) │  │ critic)  │  │ critic)  │  │ critic)  │
   └────┬────┘  └────┬─────┘  └────┬─────┘  └───┬──────┘
        │            │             │            │
   ┌────▼────┐  ┌────▼─────┐  ┌────▼─────┐  ┌──▼───────┐
   │Siebel   │  │Playwright│  │Siebel    │  │(no ext   │
   │API MCP  │  │Siebel    │  │Validation│  │ tools;   │
   │         │  │MCP       │  │MCP       │  │ reasons  │
   │         │  │          │  │(read-only│  │ over     │
   │         │  │          │  │)         │  │ state)   │
   └─────────┘  └──────────┘  └──────────┘  └──────────┘

  Horizontal services:
  ─ Skill Registry (versioned SKILL.md + schemas)
  ─ Event Store (append-only)
  ─ State Store (derived from events)
  ─ Audit & Observability (OpenTelemetry)
  ─ HITL Task Queue
```

---

## 4. Component Inventory

| Component | Implementation | Purpose |
|-----------|---------------|---------|
| Plan Composer | ADK `LlmAgent` | Pre-execution customization per deal/dealer |
| Orchestrator | ADK custom `BaseAgent` + Temporal workflow | Deterministic flow control, dispatch, reflection loop |
| Integration Generator | ADK `LlmAgent` as A2A service | Executes API-path steps via Siebel API MCP |
| Integration Critic | ADK `LlmAgent` as A2A service | Scores integration artifacts |
| CUA Generator | ADK `LlmAgent` (multimodal) as A2A service | Executes UI-path steps via Playwright MCP |
| CUA Critic | ADK `LlmAgent` as A2A service | Scores CUA artifacts (with screenshot evaluation) |
| Verifier Generator | ADK `LlmAgent` as A2A service | Independently queries system state via read-only MCP |
| Verifier Critic | ADK `LlmAgent` as A2A service | Scores verification thoroughness |
| Synthesis Generator | ADK `LlmAgent` as A2A service | Reasoning over state (memos, summaries) |
| Synthesis Critic | ADK `LlmAgent` as A2A service | Strict rubric-based evaluation of synthesis |
| Directive Triage | ADK `LlmAgent` | Converts free-text user directives into structured plan mutations |
| Skill Registry | File-backed service | Loads, validates, and serves versioned SKILL.md |
| Event Store | PostgreSQL append-only | Source of truth for deal state |
| HITL Queue | Durable task queue | Human review tasks with suspension/resume |
| Siebel API MCP | Custom MCP server | Read/write tools against Siebel APIs |
| Playwright Siebel MCP | Custom MCP server | Browser automation tools against Siebel UI |
| Siebel Validation MCP | Custom MCP server | Read-only tools used exclusively by Verifier |

---

## 5. Google ADK Implementation Details

### 5.1 Agent definitions

Each agent is an ADK `LlmAgent` exposed as an A2A service. The base system prompt encodes the agent's protocol discipline — reused across all skills.

**Integration Generator — base system prompt (excerpt):**
```
You are the Integration Agent. You receive goals, not procedures.
You have access to a set of tools provided via MCP. Discover tool
capabilities from their descriptions, plan your approach, and execute
with minimum necessary tool calls.

Protocol:
- Respect every invariant absolutely. If achieving the goal requires
  violating an invariant, return status=escalate with a clear reason.
- Return the required_output schema exactly. Do not add extra fields.
- Log every tool call with its parameters and result.
- If an error occurs, recover sanely (retry, alternate approach) or
  escalate — do not paper over failures.
```

**CUA Generator — base system prompt (excerpt):**
```
You are the Computer Use Agent. You drive the Siebel UI via Playwright
tools. Every UI action must be confirmed before proceeding — read back
values, watch for toasts or errors, capture screenshots at required points.

Protocol:
- Never guess selectors. If an element is not found, capture a screenshot
  and escalate.
- Confirm every mutation (the field reads back what you typed, the save
  succeeded, the status field updated).
- Respect invariants absolutely, including "never click Save if X".
- Capture screenshots at all points declared in the skill.
```

Similar base prompts exist for Verifier Generator, Synthesis Generator, and all critics.

### 5.2 ADK agent wiring

```python
# integration_agent/service.py
from google.adk.agents import LlmAgent
from google.adk.tools.mcp import MCPToolset

def build_integration_generator():
    return LlmAgent(
        name="integration_generator",
        model="gemini-2.0-pro",
        instruction=open("base_prompts/integration_generator.md").read(),
        # Tools are bound dynamically per dispatch from the skill's MCP
        tools=MCPToolset.dynamic(server_url="mcp://siebel-api-mcp"),
    )

# Exposed via A2A server
from google.adk.a2a import A2AServer
server = A2AServer(agent=build_integration_generator(), port=7001)
server.start()
```

### 5.3 Orchestrator on Temporal

The orchestrator is an ADK custom agent whose `run` method is a Temporal workflow. Each skill dispatch is a Temporal activity — giving durability, retry, and signal-based HITL resumption for free.

```python
# orchestrator/workflow.py
from temporalio import workflow, activity
from google.adk.agents import BaseAgent

@workflow.defn
class DealReviewWorkflow:
    @workflow.run
    async def run(self, deal_input: DealInput) -> DealResult:
        # 1. Compose deal-specific master skill
        master = await workflow.execute_activity(
            compose_plan, deal_input,
            start_to_close_timeout=timedelta(minutes=5),
        )

        state = DealState.from_input(deal_input)
        current = master.steps[0]

        while current is not None:
            # Drain directives
            directives = await workflow.execute_activity(
                drain_directive_queue, state.deal_id)
            for d in directives:
                current = await self.handle_directive(d, current, master)

            # Dispatch step with reflection + verification
            verdict = await workflow.execute_activity(
                dispatch_step, current, state,
                start_to_close_timeout=timedelta(minutes=30),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            state.record(current.id, verdict)

            # HITL handling — signal-based suspension
            if verdict.requires_hitl:
                approval = await workflow.wait_condition(
                    lambda: self.hitl_signals.get(current.id) is not None)
                if approval.rejected:
                    current = master.find(current.on_hitl_reject)
                    continue

            # Deterministic transition
            current = master.resolve_transition(current, verdict, state)

        return state.snapshot()
```

The Temporal signal mechanism (`hitl_signals`) is how human approvals resume the workflow. The orchestrator's core routing logic is pure Python operating on YAML — no LLM in the loop.

---

## 6. Skill System Design

### 6.1 Tiered approach

| Tier | When | What the skill contains |
|------|------|-------------------------|
| Tier 1 — Goal-directed | Default for most skills (validations, queries, simple updates) | Goal + invariants + required_output + success_criteria |
| Tier 2 — Goal + hints | CUA skills and tricky integrations | Tier 1 + brief approach guidance (UI layout, gotchas) |
| Tier 3 — Prescriptive procedure | Compliance/regulation-mandated sequences only | Explicit procedure where the sequence itself is the contract |

Default to Tier 1. Use Tier 2 only when the agent would flounder without hints. Reserve Tier 3 for regulated procedures (KYC sequencing, adverse action notices, disbursement flows).

### 6.2 Skill file structure

Every skill is a folder:

```
skills/
  primitives/
    update_record_field/
      SKILL.md               # goal, invariants, schemas (frontmatter + prose)
      critic_rubric.md       # what the critic evaluates
      verifier_contract.md   # what the verifier checks
      tests/
        happy_path.yaml
        failure_modes.yaml
  domain/
    validate_takedown_collateral_codes/
    assign_collateral_code/
  cua/
    distribute_to_asset/
    capture_legacy_screen_data/
  synthesis/
    credit_memo_generation/
    risk_summary/
  composites/
    complete_equipment_update/
```

Expected library size for full SOP coverage: **25–35 skill files for ~100 SOP steps**.

### 6.3 Parameterized primitives for reuse

Most steps map to a small set of parameterized primitives. Example usage collapse:

| SOP pattern | Primitive skill | Instances |
|-------------|----------------|-----------|
| Update field on record | `update_record_field` | ~40 steps |
| Query/check field value | `verify_field_value` | ~20 steps |
| Create record | `create_record` | ~8 steps |
| Capture legacy screen data | `capture_screen_data` | ~15 steps |
| Classify / decision | Domain-specific skills | ~10 steps |
| Synthesize reasoning artifact | Synthesis skills | ~5 steps |

Master skill entries supply parameters per step; the primitive does not change.

---

## 7. Sample Skills

### 7.1 `validate_takedown_collateral_codes` (Tier 1, Integration)

```markdown
---
name: validate_takedown_collateral_codes
version: 1.0.0
tier: 1

execution:
  agent: integration_agent
  mcp_server: siebel-api-mcp

inputs:
  takedown_id: string

required_output:
  conditions:
    all_assets_have_codes: bool
    all_codes_valid: bool
  artifact:
    total_assets: int
    missing_code_asset_ids: [string]
    invalid_code_asset_ids: [string]
    asset_code_map: { asset_id: code }

success_criteria:
  - every asset associated with the takedown has a non-empty collateral_code
  - every present collateral_code passes taxonomy validation

invariants:
  - read-only; do not call any mutation tool
  - empty string counts as missing, not as a valid code
  - report missing and invalid separately; never conflate them

reflection:
  critic_rubric: critic_rubric.md
  score_thresholds: { accept: 0.88, retry: 0.65, escalate: 0.45 }
  max_retries: 2

verification:
  verifier_contract: verifier_contract.md

hitl:
  triggers: [verifier_disagrees_with_generator]
---

# Goal
Determine whether every asset linked to takedown {takedown_id} has a
populated, taxonomy-valid collateral code. Report exactly which assets
fail and why.

# Notes
The Siebel API MCP provides tools for querying takedowns, listing their
assets, and validating codes against the taxonomy. Use whatever
combination produces complete and correct results.
```

### 7.2 `distribute_to_asset` (Tier 2, CUA)

```markdown
---
name: distribute_to_asset
version: 1.0.0
tier: 2

execution:
  agent: computer_use_agent
  mcp_server: playwright-siebel-mcp

inputs:
  takedown_id: string
  distribution_plan: { asset_id: amount }

required_output:
  conditions:
    save_completed: bool
    totals_match: bool
    status_complete: bool
  artifact:
    screenshots: [string]
    amounts_entered: { asset_id: amount }
    observed_total_allocated: number
    confirmation_text: string

success_criteria:
  - takedown distribution_status == "Complete"
  - every asset_id in distribution_plan shows distributed_amount equal to its planned amount
  - sum of all asset distributed_amounts equals takedown total

invariants:
  - never click Save if on-screen Total Allocated does not match takedown amount
  - never enter values for asset_ids not in distribution_plan
  - on any unexpected modal or error banner, capture a screenshot and escalate
  - capture screenshots at entry and post-save, at minimum

reflection:
  score_thresholds: { accept: 0.85, retry: 0.60, escalate: 0.40 }
  max_retries: 3

hitl:
  triggers:
    - cua_used                   # mandatory; all CUA execution reviewed
    - verifier_score_below: 0.70
---

# Goal
Distribute the takedown amount across its assets per distribution_plan,
using the Siebel UI. The action is initiated from the takedown record
and is typically labeled "Distribute to Assets" in the action bar. The
modal that opens shows a row per asset with an editable "Allocated
Amount" and a read-only "Total Allocated" field at the bottom.

# Notes
If you cannot locate an asset row, or the Save control is disabled when
you expect it to be enabled, do not proceed — capture a screenshot and
escalate. The takedown's Distribution Status field reflects completion
after save.
```

### 7.3 `update_record_field` (parameterized primitive, Tier 1)

```markdown
---
name: update_record_field
version: 2.1.0
tier: 1

parameters:
  entity: { type: enum[Equipment, Asset, Borrower, Guarantor, Takedown, Quote], required: true }
  field: { type: string, required: true }
  value_source: { type: jsonpath, required: true }
  validation_regex: { type: string, required: false }
  loop_over: { type: jsonpath, required: false }   # for batch updates

execution:
  agent: integration_agent
  mcp_server: siebel-api-mcp

required_output:
  conditions:
    all_updates_applied: bool
    any_already_correct: bool
  artifact:
    updates: [{ entity_id, field, old_value, new_value, result }]

success_criteria:
  - every entity in loop_over (or the single target) has the field set to the expected value
  - every update uses an idempotency key derived from (deal_id, skill, entity_id, field, value_hash)

invariants:
  - if validation_regex fails on a value, skip that update and mark failed
  - never overwrite a non-empty field with an empty value unless explicitly allowed
  - use idempotency keys on every write

reflection:
  score_thresholds: { accept: 0.85, retry: 0.60, escalate: 0.40 }
  max_retries: 2

verification:
  verifier_contract: verifier_contract.md

hitl:
  triggers: [verifier_disagrees_with_generator]
---

# Goal
Update the specified field on the specified entity (or entities, if
loop_over is provided) with the value resolved from the deal state at
value_source. Confirm success via response and audit old/new values.

# Notes
If the current value already matches the expected new value, mark as
already_correct and do not issue an update. The value_source JSONPath
resolves against the current deal state; loop_over, if present, yields
a list of entity_ids for batch application.
```

### 7.4 `credit_memo_generation` (Tier 3, Synthesis)

```markdown
---
name: credit_memo_generation
version: 1.5.0
tier: 3

execution:
  agent: synthesis_agent
  mcp_server: none     # reasons over deal state only

inputs:
  deal_state: DealState   # all prior skill outputs aggregated

required_output:
  recommendation: enum[approve, approve_with_conditions, decline]
  memo_markdown: string
  proposed_covenants: [Covenant]
  exceptions_requested: [Exception]
  evidence_map: { claim_id: source_skill.field }

success_criteria:
  - every factual claim in memo_markdown has a citation in evidence_map
  - recommendation aligns with the policy decision matrix given upstream scores
  - every proposed covenant exists in the covenant_library
  - every exception cites at least one precedent

invariants:
  - introduce no new quantitative analysis; only synthesize upstream outputs
  - the recommendation section is produced LAST
  - if upstream findings don't support the recommendation, revise sections first

reflection:
  critic_rubric: critic_rubric.md
  critic_model: claude-opus-4-6
  score_thresholds: { accept: 0.90, retry: 0.70, escalate: 0.50 }
  max_retries: 4

hitl:
  mandatory: true   # every memo goes to committee reviewer
---

# Goal
Produce the credit committee memo by synthesizing all upstream skill
outputs in deal_state. The memo follows the institution's standard
template and produces a recommendation per policy §7.4 decision matrix.

# Procedure (Tier 3 — prescriptive sequence required by policy)
Generate sections in this exact order:
  1. Executive Summary
  2. Transaction Overview
  3. Borrower Profile          [cites deal_intake, kyc_aml_check]
  4. Financial Analysis        [cites financial_statement_analysis]
  5. Collateral                [cites collateral_valuation]
  6. Industry & Market Context [cites industry_risk_assessment]
  7. Risk Summary & Mitigants
  8. Proposed Structure & Covenants
  9. Policy Exceptions Requested
  10. Recommendation

Only after sections 1–9 are complete, produce section 10. If the
preceding sections do not support the intended recommendation, revise
them first.
```

---

## 8. Master Skill YAML

The master skill describes the SOP flow as YAML frontmatter. This is what the orchestrator reads to drive execution.

```yaml
---
name: deal_review
version: 3.0.0
sop_reference: "SOP v4.1"

steps:
  - id: intake
    skill: deal_intake@1.0.0
    transitions:
      - when: "status == 'pass'"
        goto: kyc_parallel
      - when: "status == 'needs_remediation'"
        goto: request_missing_docs
        then: retry
        max_retries: 1
      - when: "status == 'escalate'"
        action: mandatory_hitl

  - id: kyc_parallel
    parallel:
      - skill: kyc_aml_check@1.0.0
      - skill: industry_risk_assessment@1.0.0
      - skill: bureau_pull@1.0.0
    transitions:
      - when: "all_pass"
        goto: financials

  - id: financials
    skill: financial_statement_analysis@1.2.0
    transitions:
      - when: "status == 'pass'"
        goto: distribute_to_asset

  - id: distribute_to_asset
    skill: distribute_to_asset@1.0.0
    params:
      takedown_id: "{state.takedown.id}"
      distribution_plan: "{state.takedown.distribution_plan}"
    transitions:
      - when: "status == 'pass'"
        goto: validate_collateral_codes

  - id: validate_collateral_codes
    skill: validate_takedown_collateral_codes@1.0.0
    params:
      takedown_id: "{state.takedown.id}"
    transitions:
      - when: "status == 'pass' and conditions.all_assets_have_codes == true"
        goto: collateral_valuation
      - when: "conditions.all_assets_have_codes == false"
        goto: update_missing_collateral_codes
        return_to: validate_collateral_codes
        max_retries: 2
        on_exhausted: { action: mandatory_hitl }

  - id: update_missing_collateral_codes
    skill: update_record_field@2.1.0
    params:
      entity: Asset
      field: collateral_code
      loop_over: "state.validation.missing_code_asset_ids"
      value_source: "state.lookups.collateral_codes_by_asset"
      validation_regex: "^[A-Z]{2}-\\d{4}$"

  - id: collateral_valuation
    skill: collateral_valuation@2.4.1
    transitions:
      - when: "status == 'pass'"
        goto: policy_check

  - id: policy_check
    skill: policy_compliance_check@1.1.0
    transitions:
      - when: "status == 'pass'"
        goto: memo
      - when: "status == 'needs_remediation'"
        goto: exception_request_builder
        then: human_review

  - id: memo
    skill: credit_memo_generation@1.5.0
    # mandatory HITL is declared in the skill itself

deal_type_variations:
  small_ticket:
    when: "deal.amount < 250000"
    skip_steps: [industry_risk_assessment]
    directives:
      financials: "abbreviated analysis"
  trac_lease:
    when: "deal.structure == 'TRAC'"
    directives:
      collateral_valuation: "emphasize end-of-term residual risk"
  jumbo:
    when: "deal.amount > 5000000"
    insert_after:
      policy_check: { action: mandatory_hitl, reason: "jumbo pre-memo review" }

dealer_overrides:
  # Populated by Plan Composer from dealer profile; examples below
  dealer_ACME_CORP:
    insert_after:
      intake: { skill: verify_dealer_specific_docs@1.0.0 }
    directives:
      financials: "apply ACME covenant preferences"
---

# Role
You are the lead deal review agent. You execute the SOP steps above
using the sub-skills referenced. You do not perform analysis yourself —
you dispatch.
```

---

## 9. Reflection + Verification Flow (per step)

```
Orchestrator dispatches step
    │
    ▼
┌─────────────────────┐
│  Generator A2A call │  (Integration, CUA, or Synthesis)
└──────────┬──────────┘
           │ artifact + self_reported_status
           ▼
┌─────────────────────┐
│  Critic A2A call    │  (paired with generator)
└──────────┬──────────┘
           │ score (0.0–1.0), issues
           ▼
     Apply thresholds:
     ├─ score ≥ accept ──────────► continue to verifier
     ├─ retry ≤ score < accept ──► feedback → generator (loop, bounded)
     ├─ escalate ≤ score < retry ► HITL
     └─ score < escalate ────────► hard escalate (HITL)
           │
           ▼
┌──────────────────────┐
│ Verifier Gen A2A call│  (read-only MCP independent channel)
└──────────┬───────────┘
           │ VerificationResult (facts about world state)
           ▼
┌──────────────────────┐
│ Verifier Critic A2A  │  (was verification thorough?)
└──────────┬───────────┘
           │ score
           ▼
Aggregate SkillVerdict:
  { status, artifact, critic_score, verification, verifier_score, conditions }
           │
           ▼
Check HITL triggers:
  ─ cua_used (always true for CUA skills)
  ─ verifier_disagrees_with_generator
  ─ verifier_score_below threshold
  ─ skill.hitl.mandatory == true
  ─ policy-based triggers (amount, asset class, etc.)
           │
           ▼
Apply master skill transition rule → next step or HITL suspension
           │
           ▼
Emit events: [step_start, generator_run, critic_score, verifier_run,
              verifier_critic_score, step_complete | hitl_triggered]
```

### Score threshold semantics

| Score band | Action |
|-----------|--------|
| score ≥ accept | Pass. Continue flow. |
| retry ≤ score < accept | Retry generator with critic feedback. Bounded by max_retries. |
| escalate ≤ score < retry | HITL (too mediocre to retry, not bad enough to hard-fail). |
| score < escalate | Immediate HITL (critic is confident something is fundamentally wrong). |

Retries exhausted → mandatory HITL regardless of final score.

---

## 10. Human-in-the-Loop Framework

### 10.1 Two flavors

**Mandatory HITL.** Skill declares `hitl.mandatory: true`. Skill runs to completion; output routes to reviewer queue; workflow suspends. Examples: `credit_memo_generation`, final approval, any policy exception request.

**Triggered HITL.** Skill declares `hitl.triggers: [...]`. Common triggers:

- `cua_used` — every CUA execution gets human review (policy default)
- `verifier_disagrees_with_generator` — safety-critical
- `verifier_score_below: N` — weak independent verification
- `score_below_threshold_after_retries` — reflection exhausted
- Policy-based: amount thresholds, asset class, LTV, exception requested

### 10.2 Review UI essentials

A HITL review screen must present:

1. The artifact produced (memo, screenshot set, update details)
2. The full generator → critic retry history with scores per attempt
3. The verifier's independent finding
4. The critic's issues tagged by severity
5. For CUA: every captured screenshot in sequence
6. Reviewer actions: approve, reject-with-notes (reruns step with notes as directive), escalate to higher authority

### 10.3 Durability

HITL suspension is a Temporal `await` on a signal. State is persisted. Days-long pauses are free. On approval signal, workflow resumes exactly where it paused.

---

## 11. Dynamic Step Insertion (Plan Composer)

Deal-specific and dealer-specific variations are handled by a **Plan Composer** that runs before execution.

### 11.1 Flow

```
Base master skill (static)
        +
Deal profile (amount, structure, industry, counterparty)
        +
Dealer profile (ACME Corp overrides, Big Bank preferences)
        +
Pre-execution user directives (from intake)
        ↓
    Plan Composer agent
        ↓
Deal-specific master skill (frozen, versioned, signed)
        ↓
    Orchestrator executes
```

The Plan Composer's output schema matches the master skill schema exactly. Its job is to apply deal_type_variations and dealer_overrides deterministically, then incorporate any pre-execution directives.

### 11.2 Safety rules

Dynamic insertion is powerful; these rules keep it safe:

1. **Restricted registry.** Only skills marked `runtime_insertable: true` can be inserted dynamically. Typically ~20% of skills — mostly read-only validations, queries, and specific approved update primitives.

2. **Schema validation.** Every inserted step is validated against the skill's parameter schema at composition time. Invalid insertions fail loudly before execution.

3. **Mandatory HITL on state-mutating insertions.** Any dynamically inserted step that performs writes triggers HITL by policy, regardless of skill-level settings.

4. **Diff audit trail.** The event log captures the diff between the base master skill and the deal's effective master skill. Reviewers see exactly what was added/removed/modified per deal.

5. **Versioning.** The deal-specific master skill is content-hashed and stored. Replay uses the stored version, not the current base master skill.

### 11.3 Mid-execution directives

Users can inject instructions during execution (e.g., "verify the guarantor's personal tax returns"). These flow through:

```
User directive text
        ↓
Directive Queue (persisted)
        ↓ (drained at next step boundary)
Directive Triage Agent
        ↓
Structured decision:
  ─ route_to_skill + directive_payload
  ─ rerun_completed_skill + directive_payload
  ─ dispatch ad_hoc_investigation
  ─ insert_human_checkpoint
  ─ reject_out_of_scope
        ↓
Orchestrator applies decision (deterministic)
```

The `ad_hoc_investigation` skill is the pressure valve for genuinely novel user actions — read-only, mandatory HITL, high critic bar.

---

## 12. A2A Service Contract

Every A2A service exposes a consistent contract.

### 12.1 Generator endpoint

```
POST /execute
Headers:
  trace_id: string
  deal_id: string
  step_id: string
  attempt: int

Body:
  skill_name: string
  skill_version: string
  goal: string
  inputs: object
  required_output_schema: JSONSchema
  invariants: [string]
  tools_allowed: [string]        # scoped to this skill
  prior_critique: object | null  # from previous retry

Response:
  artifact: object
  conditions: object
  self_reported_status: enum
  tool_calls: [{name, params, result}]
  token_usage: {input, output}
```

### 12.2 Critic endpoint

```
POST /critique
Body:
  artifact: object
  rubric_markdown: string
  upstream_context: object

Response:
  score: float (0.0–1.0)
  issues: [{severity, rule, detail}]
  revision_guidance: string | null
  verdict: enum[approved, revise, escalate]
```

### 12.3 Verifier endpoint

```
POST /verify
Body:
  check_description: string
  success_criteria: [string]
  tools_allowed: [string]        # read-only MCP tools

Response:
  verified: bool
  checked_facts: [{field, expected, actual, match}]
  state_snapshot: object
  anomalies: [string]
```

### 12.4 Cross-cutting requirements

- Every service exposes `/capabilities` listing supported skills and MCP tools
- Every service exposes `/health` with readiness + model version
- OpenTelemetry span emitted per request with trace_id correlation
- Request correlation headers flow through to MCP calls

---

## 13. Data Model (essentials)

### 13.1 SkillVerdict (the universal step output)

```yaml
SkillVerdict:
  skill: string
  version: string
  status: enum[pass, needs_remediation, escalate, failed, agent_unavailable]
  artifact: object            # skill-specific
  conditions: object          # named booleans for transition evaluation
  critic_score: float
  critic_issues: [object]
  verification:
    verified: bool
    facts: [object]
  verifier_score: float
  retries: int
  hitl_triggered: bool
  audit:
    model_ids: [string]
    tool_calls: [object]
    screenshots: [string]
    elapsed_ms: int
```

### 13.2 Event log entries (event-sourced state)

Every significant action emits an event:

```
step_dispatched
generator_completed
critic_scored
verifier_completed
verifier_critic_scored
retry_initiated
hitl_triggered
hitl_approved | hitl_rejected
directive_received
directive_triaged
step_completed
workflow_suspended
workflow_resumed
plan_composed
```

Events are append-only. State is derived by folding over events. Replay is pure.

### 13.3 Deal state slices

The deal state is a typed, versioned object with named slices (e.g., `state.intake.*`, `state.financials.*`, `state.takedown.*`). Skills declare which slices they read/write. The orchestrator enforces this at dispatch (mis-scoped access fails fast).

---

## 14. Governance & Audit

### 14.1 Versioning

- Skills use semantic versioning. Master skills pin exact versions.
- Base master skills are versioned.
- Deal-specific master skills are content-hashed per deal and stored.
- Model IDs are pinned per A2A service; recorded in every verdict.

### 14.2 Red-team test suite

For every skill, a CI-run test suite with mocked A2A fixtures covering:
- Happy path
- Generator fails → retry succeeds
- Critic below threshold → retry → succeeds
- Retries exhausted → mandatory HITL
- Verifier disagrees with generator
- Invariant violation detected
- Tool unavailable

Changing a skill requires its test suite to pass. Changing models requires regression across all skills that reference them.

### 14.3 Policy as code

The credit policy document is parsed into a set of mechanical rules the critic can check:
- Threshold rules (DSCR ≥ 1.20, LTV ≤ policy max, etc.)
- Required-tool rules (collateral valuation must use Class A appraiser for Tier 4)
- Exception rules (jumbo deals require X approvals)

Changes to policy are PRs against the policy rules file. Compliance reviews.

### 14.4 Observability

- OpenTelemetry tracing across orchestrator → A2A → MCP
- Per-deal cost tracking (input + output tokens × model cost)
- Per-skill performance tracking (latency, retry rate, HITL rate, override rate)
- Alert on: elevated HITL rate (something is drifting), elevated critic disagreement with verifier (generator getting worse), elevated directive volume for a skill (skill is underspecified)

---

## 15. Implementation Roadmap

### Phase 1 — Foundation (Weeks 1–4)

1. Schema definitions: SkillVerdict, Master Skill YAML, A2A contracts
2. Skill Registry service (load, validate, serve SKILL.md)
3. Integration Agent + Critic as A2A services with base prompts
4. Verifier Agent + Critic as A2A services
5. Siebel API MCP (read-only tools first)
6. Temporal orchestrator skeleton with one hard-coded two-step flow
7. Event store + basic audit viewer

**Exit criterion:** one deal, two skills, runs end-to-end on Temporal with reflection, verification, and event trail.

### Phase 2 — Minimum viable SOP coverage (Weeks 5–10)

8. 5–7 real skills covering one deal type (small-ticket): `deal_intake`, `validate_takedown_collateral_codes`, `update_record_field`, `financial_statement_analysis`, `collateral_valuation`, `credit_memo_generation`
9. CUA Agent + Critic + Playwright Siebel MCP
10. Add `distribute_to_asset` (exercises full CUA path)
11. Mandatory HITL review UI (first version)
12. Policy compliance critic rubric

**Exit criterion:** complete small-ticket deal runs from intake to memo with HITL at appropriate points.

### Phase 3 — Dynamism & dealer support (Weeks 11–14)

13. Plan Composer (deal_type_variations, dealer_overrides, pre-execution directives)
14. Directive Queue + Triage Agent
15. `ad_hoc_investigation` skill
16. Runtime step insertion with safety rules enforced

**Exit criterion:** dealer-specific overrides and mid-execution directives demonstrated on a real deal.

### Phase 4 — Scale & harden (Weeks 15–20)

17. Remaining skills to cover full SOP (target ~25–35 skills total)
18. Additional deal types (TRAC lease, jumbo)
19. Red-team test suite per skill, CI integration
20. Observability dashboards (cost, latency, HITL rate, critic/verifier agreement)
21. Business portal for skill catalog browsing and parameter editing

**Exit criterion:** canary rollout to 5–10% of real deals with measured outcomes.

### Phase 5 — Production rollout (Weeks 21+)

22. Progressive rollout with per-deal-type gating
23. Quarterly skill pruning (delete unused skills)
24. Ongoing policy updates via policy-as-code pipeline
25. Business-facing workflow editor (optional; consider after operational experience)

---

## 16. Summary of Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Primitive | Skills (goal-directed) | SOP-driven domain fits skills; auditability built in |
| Framework | Google ADK | Explicitly requested; fits agent/tool model well |
| Agent topology | A2A services (independent) | Independent scaling, deployment, model swapping |
| Orchestration | Temporal + deterministic state machine | Durability, HITL suspension, replay, crash recovery |
| Skill style | Tiered: goal-directed default, prescriptive for regulated | Balances flexibility and compliance |
| Reuse | Parameterized primitives | ~30 skills for 100 steps |
| Reflection | Generator + Critic + Verifier (all A2A) | Two independent observation channels |
| Scoring | 0.0–1.0 with four threshold bands | Nuanced handling of quality |
| Routing | YAML transitions on verdict conditions | Deterministic flow, agentic steps |
| Dynamism | Plan Composer + Directive Queue | First-class runtime customization, not a bypass |
| State | Event-sourced | Replay, time-travel debug, regulatory audit |
| Governance | Semver skills, pinned models, policy-as-code, red-team CI | Production-grade from day one |
| HITL | Mandatory (declared) + triggered (policy) | Safety without paralysis |

---

## 17. What This Architecture Gives You

1. **Agentic reasoning** inside every step — models plan and execute without being scripted.
2. **Deterministic flow** at the workflow level — same deal + same versions → same routing decisions.
3. **Dual verification** — artifact quality (critic) + world state (verifier) independently.
4. **Safe dynamism** — deal and dealer variations as first-class plan mutations, fully audited.
5. **Operational resilience** — crashes, restarts, multi-day HITL pauses all handled durably.
6. **Regulatory defensibility** — event-sourced, replayable, policy-as-code, pinned models.
7. **Team scalability** — skills are small, reusable, versioned; the agent layer is small and stable.
8. **Cost control** — tier-based model assignment, bounded retries, scoped tool access.

---

## 18. Open Questions for Your Team

Before breaking ground, align on these:

1. **Temporal vs. alternative workflow engine** (Cadence, Airflow-for-workflows, a home-grown durable queue). Temporal is the strong recommendation; confirm platform team is comfortable operating it.
2. **Model strategy across Integration, CUA, Verifier, Synthesis agents** — which models, which regions, which fallbacks.
3. **MCP server ownership** — who builds and maintains Siebel API MCP, Playwright Siebel MCP, Validation MCP. These are not agent-team artifacts; they cross into platform.
4. **HITL reviewer UX** — existing underwriter desktop, new embedded tool, or Slack-based lightweight review. This is load-bearing; invest here.
5. **Skill authoring workflow** — fully dev-owned initially, with a path to business-portal authoring. Agree on the "lightweight sync" process until the portal exists.
6. **Policy-as-code parser** — build or buy. Starting with a simple DSL is usually fastest.
7. **Red-team and eval data** — how do you collect synthetic and historical deals for skill regression testing.

Answering these before Phase 1 avoids expensive rework later.
