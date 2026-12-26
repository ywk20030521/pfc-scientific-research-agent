# Contributing

Thank you for improving PFC Scientific Research Agent.

## Development setup

Use Python 3.11 or newer:

```bash
python -m venv .venv
python -m pip install "numpy>=2.0" "psutil>=7.0" "PyYAML>=6.0"
```

## Required checks

Run all tests before opening a pull request:

```bash
python -m unittest discover -s tests -v
python -m unittest discover -s skills/pfc-headless/tests -v
python -m unittest discover -s skills/pfc-research-evidence/tests -v
python scripts/deployment_audit.py
python scripts/behavior_eval.py validate-suite
python scripts/build_package.py --check-manifest
```

If packaged files changed, run `python scripts/build_package.py --update-manifest`
and review the resulting `build_manifest.json` diff before committing.

## Change rules

- Keep changes focused; do not mix unrelated refactors with behavior fixes.
- Preserve execution authorization, project-boundary checks, signed workflow
  records, and explicit evidence states.
- Never treat technical execution success as scientific validation.
- Add regression tests for defects and update `CHANGELOG.md`.
- Do not commit `.venv`, `dist`, credentials, experiment projects, or local
  workflow state.

## Pull requests

Describe the problem, the smallest implemented change, verification commands,
known limitations, and whether scientific status changed.
