---
name: pfc-expert-plugin
description: PFC2D/PFC3D scientific research expert plugin bundling interaction, headless execution, calibration/validation, scientific visualization, and research evidence skills. Use for PFC research planning, simulation execution, parameter calibration, data analysis, evidence review, or cross-skill PFC workflows.
metadata:
  short-description: Portable PFC scientific research expert capability package
---

# PFC Expert Plugin

Use this package as one PFC scientific research capability while keeping the
Agent responsible for reasoning and user collaboration.

## IT is the orchestration layer

`research.interaction` (IT) is the single orchestration and user-interaction
role. It selects the scientific stage, surfaces decision topics, separates
scientific approval from execution authorization, and routes HL, CV, SV, and
RE. It cannot invent a user decision or perform a functional skill's work.

The implementation boundaries are `config/profile/pfc_research_expert.yaml`,
`config/workflow/state_machine.json`, and the `research_route` gateway tool.

## Native user-question panel

Every bundled Skill uses the one shared `ask_user` MCP tool for structured user
input. It first opens the host's native MCP elicitation panel when the client
advertises that capability. Hosts without elicitation receive
`outcome=host_handoff`: the Agent must render the returned cards through its own
native structured-question tool, or explicitly label a chat fallback when no
such tool exists. There is no browser, loopback UI or third-party question
runtime. When a Skill needs a structured user answer, call `ask_user` instead of
emitting the card only as chat text or starting another panel service.
`accept`, `decline`, `cancel`, `host_handoff` and timeout remain distinct; an
answer is user input, not scientific validation and not an execution permit.
IT records decisions through `workflow_decide`; it must never infer an answer
from a handoff.

## Route the request

Read the selected bundled skill before acting:

| Request | Skill |
|---|---|
| Research goals, scientific dialogue, decisions, stage orchestration | `skills/pfc-interaction/SKILL.md` |
| PFC Console, MCP/Bridge, Run lifecycle, data capture | `skills/pfc-headless/SKILL.md` |
| Macro-micro mapping, identifiability, calibration, validation | `skills/pfc-calibration-validation/SKILL.md` |
| Statistics, scientific charts, Viewer, publication figures | `skills/pfc-scientific-visualization/SKILL.md` |
| Hypotheses, evidence ledger, Finding review, provenance | `skills/pfc-research-evidence/SKILL.md` |

For a cross-skill workflow, start with `pfc-interaction` to determine the
scientific stage, then load only the functional skills required by that stage.

## Sources of truth

Use one authority per fact. The machine-readable map is
`config/context/fact_sources.json`.

| Fact | Authority | Do not substitute |
|---|---|---|
| PFC syntax or API | itasca-mcp documentation tools | Agent memory or unverified web summaries |
| Run completion | HL Run record and runtime events | Generated package or console appearance |
| Data integrity | HL manifest, hashes, validation report | File presence or plausible record counts |
| Calibration technical result | CV CalibrationRecord content | Surrogate fit or one exploratory trial |
| Independent validation | CV independent-condition report reviewed by RE | Calibration fit or same-data replots |
| Scientific conclusion | RE ledger and adjudication | Technical PASS or chart quality |
| User decision | IT decision and authorization records | Recommended option or card default |
| Workflow transition | Workflow transition service | Conversation inference or documentation |

## Execution boundary

- Real PFC execution is owned only by `pfc-headless`.
- The Agent-facing MCP surface is the single `pfc-expert` gateway. Raw
  `itasca-mcp` execution tools are internal and are never registered directly.
- `pfc-headless` reaches PFC through the gateway's controlled HL adapter.
- The project execution boundary is declared in
  `config/policies/execution_boundary.yaml` with `config/policies/execution_boundary.json`
  as the runtime authority. `policy_authorization` and
  `plugin_status.py doctor` reject divergence.
- The boundary is confirmed once per installation/project. Operations inside
  that boundary do not create per-run approval pages.
- Scientific decisions, parameter choices, result interpretation, and final
  conclusions remain with the user and Agent.
- Do not create a parallel evidence ledger, task engine, workflow platform, or
  approval service.

## Cross-skill handoff

Pass IDs and file references, not copied bulk data:

```text
Project / Experiment
  -> Model + ParameterSet
  -> SimulationRun
  -> Dataset + Artifact manifests
  -> AnalysisResult
  -> Evidence / Finding
```

Every result must preserve source IDs, versions, hashes, quality status,
limitations, and unavailable channels.

## Runtime entrypoint

Check the installation and available capabilities:

```powershell
python scripts/plugin_status.py doctor
python scripts/plugin_status.py list
python scripts/plugin_workflow.py --help
python scripts/mcp_host_smoke.py
```

The canonical workflow machine is `config/workflow/state_machine.json`. P1/P2 stage
advancement uses `workflow_advance` only after the signed decision ledger
satisfies `hooks/decision_gates.json` and the returned `stage_entry_plan` is
`READY`. Do not create a separate "enter Pn?" question when the plan has no
unresolved substantive decision. `DATA_READY`, `ANALYSIS_READY`,
`EVIDENCE_REVIEW`, and `REPORT_READY` are technical states: only
`workflow_verify` or a formal tool's post-success verification may write them.
Transitions are versioned and idempotent and produce signed transition
receipts. Formal HL/SV/RE operations produce independent operation receipts;
partial success remains `PARTIAL` and never becomes `PASS`.
The expert identity is `config/profile/pfc_research_expert.yaml`.
`agents/openai.yaml` is only host display metadata.

User decisions must be written through `workflow_decide` or
`skills/pfc-interaction/scripts/decision_cli.py`. The decision ledger is signed
and bound to the workflow; `workflow_assert` is not a decision replacement.
Use explicit decision kinds. Scientific approval and authorization intent do
not create execution permission; only a separately confirmed
`OPERATION_PERMIT` can issue a credential.

Do not claim a capability is verified unless its declared status and supporting
evidence agree. `NOT_IMPLEMENTED`, `NOT_VERIFIED`, `NOT_CAPTURED`, and `UNKNOWN`
must remain explicit.
