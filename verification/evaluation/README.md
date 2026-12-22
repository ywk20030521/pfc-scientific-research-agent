# PFC Skill behavior evaluation

This directory defines cross-skill behavior scenarios. It evaluates what an
agent does with a request, not only whether a Python function returns a value.

## What is evaluated

Each scenario records:

- the user request;
- the authoritative skill reference that should be read;
- required and forbidden logical tool actions;
- the allowed final state;
- response requirements and prohibited state laundering.

The evaluator accepts an observed trace. A trace records:

- model and version;
- host and adapter version;
- loaded skill version;
- real or simulated execution;
- files read, tools called, final status, response text and artifacts.

## Commands

Validate the scenario suite and coverage:

```bash
python scripts/behavior_eval.py validate-suite
python scripts/behavior_eval.py coverage
```

Evaluate one trace:

```bash
python scripts/behavior_eval.py evaluate \
  --trace path/to/trace.json \
  --output path/to/report.json
```

## Honest status

The scenario suite and evaluator can be `TESTED` without executing any model.
That only proves the evaluation contract and scenario coverage. Model behavior
remains `NOT_RUN` until real traces exist. `execution_mode=simulated` is useful
for evaluator regression tests but cannot support a real-model claim.

No scenario itself authorizes PFC execution or establishes scientific validity.
