"""Compatibility import for hosts that load readiness from the hooks folder."""

import sys
from pathlib import Path

_scripts = str(Path(__file__).resolve().parents[1] / "scripts")
sys.path.insert(0, _scripts)
try:
    from pfc_plugin.readiness import *  # noqa: F401,F403
finally:
    sys.path.remove(_scripts)
