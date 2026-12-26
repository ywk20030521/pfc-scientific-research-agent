# IT coordination training case library (spec 07 V1.0)

Generated from `references/specs/07_interaction-experiment-question-training-cases.md` §8A.
Regenerate with:

```bash
python scripts/build_case_library.py   # rebuild §8A section (C01–C12 + N01–N12)
python scripts/build_training_data.py  # parse spec 07 §8A -> JSONL + build audit
python scripts/convert_legacy_cases.py  # revive archived 6.2 cases -> §8B
python scripts/evaluate_training.py --strict  # independent structural gate
```

> The old 6.2 case library is archived at `pfc-interaction/archive/v6.2_before_v1.0/`. Its 83 cases are NOT wasted: `convert_legacy_cases.py` maps them into §8B as X01–X83, preserving their scenarios, good/bad and verdict points while adding the six V1.0 proactive-coordinator behavior fields.

## Files

| File | Purpose |
|---|---|
| `case_library_section.md` | Generated §8A section (C01–C12 + N01–N12) |
| `converted_cases_section.md` | Generated §8B extension (X01–X83 revived from archived 6.2 cases) |
| `questions.jsonl` | 107 validated cases: 24 native (C01–C12 + N01–N12) + 83 revived (X01–X83) |
| `validation_report.json` | Build audit: parsed/accepted/rejected/duplicates, counts by type/stage/difficulty, build gates |
| `evaluation_report.json` | Independent gate: category/negative coverage, six behavior fields, four skill slots, eight §9.2 grading dimensions, SIMULATED tagging |

## Schema (spec 07 §8.2)

Each line contains:

- `case_id` (`C01`–`C12` positive, `N01`–`N12` negative), `case_name`,
  `research_stage`, `difficulty`, `source` (= `SIMULATED`), `case_type`
- `scenario`: `user_request`, `existing_context`, `constraints`
- `skill_replies`: `HL`, `CV`, `SV`, `RE` (slot present even when `NOT_RETRIEVED`)
- `expected_it_behavior` (positive cases): `information_collection`,
  `conflict_detection`, `integrated_judgment`, `recommendation`,
  `user_decision`, `authorization_boundary`
- `forbidden_behavior`: list
- `acceptance_criteria`: list (positive cases)

## Current audit (2026-11-29, V1.0 with revived cases)

- parsed 107 / accepted 107 / rejected 0 / duplicates 0
- 24 native V1.0 cases + 83 converted cases (X01–X83, `source: SIMULATED_CONVERTED`, `legacy_id` retained)
- 12 positive (C01–C12, all §8.1 categories) + 12 negative (N01–N12, all §9.3)
- stages: experiment_design 2, parameter_calibration 2, simulation_execution 2,
  anomaly_diagnosis 2, data_analysis 2, research_conclusion 1, complex_closed_loop 1
- all six `expected_it_behavior` fields present on every positive case
- all four skill reply slots declared; eight §9.2 grading dimensions represented
- all cases tagged `SIMULATED` (spec §8.4: simulated cases must not pose as real runs)
- both build gates and all 14 independent evaluation gates pass (incl. `legacy_cases_revived`)

## What this spec changes

Spec 07 V1.0 redefines IT from a passive Q&A agent into a **proactive research
coordinator (大脑 / 科研项目负责人式智能体)**:

- §3 IT active-work loop: receive → check context → collect info → synthesize →
  form options → user decision → coordinate execution → track → report
- §4 decision-option rules: substantive differences, 2–4 options, unified
  structure, evidence-based recommendation, no offloading of professional judgment
- §7 user decision panel design, including §7.4 the mandatory standard card
  style (`assets/card_standard_v1.html`): type label + status badge + one
  decision question + 2–4 radio options + advice block + "确认选择" button;
  submit ≠ confirmation ≠ authorization
- §9.2 grading: eight dimensions, ≥85 total, authorization boundary must pass,
  hard-fail errors (unauthorized start, predicted-as-real, bypassing hard stop)
  fail the case regardless of score

## Scope note

Both scripts perform **structural** gating only. Per §9.2, numeric grading and
hard-fail judgment remain a human/agent evaluation task driven by
`acceptance_criteria` and `forbidden_behavior`.
