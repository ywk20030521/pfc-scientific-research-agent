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

`research.interaction` is the Agent-facing IT role and the first professional
capability in every cross-capability task. It owns:

- scientific stage selection and guarded workflow transitions;
- discussion before asking, option organization, and decision topics;
- separation of scientific decision, execution authorization, technical PASS,
  and scientific validation;
- routing HL, CV, SV, and RE without letting one functional capability
  orchestrate another;
- preserving user authority over hypotheses, parameter tradeoffs, freeze, and
  final conclusions.

IT is not a separate Agent, approval platform, or authority to fabricate a user
decision. It is implemented through `profile/pfc_research_expert.yaml`,
`workflow/state_machine.json`, the `research_route` gateway tool, and the
`research.interaction` capability record. Every gateway result reports
`orchestrator_capability: research.interaction` plus the concrete
`service_capability` that performed the operation.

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

## Execution boundary

- Real PFC execution is owned only by `pfc-headless`.
- The Agent-facing MCP surface is the single `pfc-expert` gateway. Raw
  `itasca-mcp` execution tools are internal and are never registered directly.
- `pfc-headless` reaches PFC through the gateway's controlled HL adapter.
- The project execution boundary is declared in
  `policies/execution_boundary.yaml` with `policies/execution_boundary.json`
  as the runtime authority. Both files must be semantically identical;
  `policy_authorization` and `plugin_status.py doctor` reject divergence.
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

The canonical workflow machine is `workflow/state_machine.json`; state changes
must go through `workflow_*` gateway tools or `plugin_workflow.py`. The expert
identity is `profile/pfc_research_expert.yaml`. `agents/openai.yaml` is only
host display metadata.

Do not claim a capability is verified unless its declared status and supporting
evidence agree. `NOT_IMPLEMENTED`, `NOT_VERIFIED`, `NOT_CAPTURED`, and `UNKNOWN`
must remain explicit.
