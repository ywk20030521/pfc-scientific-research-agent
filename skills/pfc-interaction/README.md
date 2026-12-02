# PFC Interaction Skill 6.0

A standard-layout WorkBuddy skill for continuous PFC2D/PFC3D research
collaboration. IT is the highest-level brain: it owns the interaction loop and
is the sole orchestrator of four functional skills — nothing else.

## Scope (6.0: four stages + one brain + four functions)

- **Interaction**: scientific discussion (spec 03), card form (spec 04),
  asking boundary (spec 05), cognition (spec 02).
- **Orchestration**: four-stage task flow, run monitoring, pause/resume, data
  ownership, delegation and receipts (spec 06).
- **Formal ledger**: restored `pfc-research-evidence` (RE) owns the unique formal
  scientific-object ledger; IT keeps only the interaction-layer decision and
  authorization ledger and references RE objects.
- **Migrated out**: the former 05/S4 parameter identification and calibration
  subsystem now belongs to `pfc-calibration-validation` (CV).

Four functional skills: `pfc-research-evidence` (RE, ledger/evidence),
`pfc-calibration-validation` (CV, calibration), `pfc-headless` (HL, execution +
run-state authority), `pfc-scientific-visualization` (SV, analysis/figures).
`itasca-mcp` is the execution channel.

Four stages: P1 planning & plan finalization → P2 parameter design & approval →
P3 simulation & anomaly intervention → P4 analysis, visualization & report.


## Standard layout

```
SKILL.md                       Required entry point
scripts/
  core/                        Context / decisions / discussion / workflow /
                               issues / evidence / change / archive
  modules/                     Card preparation and deep-module wrappers
  build_case_library.py        Generate spec 07 §8A case section (C01–C12 + N01–N12)
  convert_legacy_cases.py      Revive archived 6.2 cases → spec 07 §8B (X01–X83)
  build_training_data.py       Parse spec 07 V1.0 §8A/§8B → training JSONL
  evaluate_training.py         Independent gate (§8.2 fields + §9.2 dimensions)
references/
  specs/01–08...md             Seven mandatory specs (01–07) + index (08)
  architecture.md              One brain + four skills architecture
  decision_workflow.md         Decision vs authorization, recovery
  safety_rules.md              Safety and authorization rules
assets/
  card_standard_v1.html        Standard decision-card style (spec 07 §7.4)
  v510_cards.html              Legacy card reference (5.1)
  templates/                   Anomaly / parameter / status templates
training/
  questions.jsonl              107 cases (24 native + 83 revived X01–X83)
  validation_report.json       Build audit + stage×metric + skill/CV-concept coverage
  evaluation_report.json       Independent gate report (20 checks)
  README.md                    Dataset card
tests/                         Protocol and regression tests (13 cases)
```

> 发布包中的 `tests/` 属于开发期资产，当前安装树不一定包含。训练数据
> 结构门禁可由 `python scripts/evaluate_training.py --strict` 重新执行；
> 不要把 README 中的历史测试数量等同于安装版测试结果。

## Quick start

- Read `SKILL.md` first; load only the relevant numbered spec in
  `references/specs/` for a given task.
- Regenerate and gate training data from the skill root:
  `python scripts/build_training_data.py && python scripts/evaluate_training.py --strict`
- Run tests from the skill root with `python -m unittest discover -s tests`.

## Installation

Copy or package this directory into `~/.workbuddy/skills/pfc-interaction/`,
keeping `SKILL.md` at the root and preserving `scripts/`, `references/`,
`assets/`, `training/` and `tests/`.

License: MIT.
