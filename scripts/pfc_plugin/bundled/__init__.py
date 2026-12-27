"""Expose the bundled skills under pfc_plugin.bundled, scoped to this package."""

from pathlib import Path

_skills = Path(__file__).resolve().parents[3] / "skills"
__path__ = [
    str(_skills / "pfc-interaction"),
    str(_skills / "pfc-headless" / "scripts"),
    str(_skills / "pfc-research-evidence" / "scripts"),
]
