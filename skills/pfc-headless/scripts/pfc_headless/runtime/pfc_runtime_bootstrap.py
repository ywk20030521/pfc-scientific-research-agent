"""PR7.1 PFC Runtime Bootstrap Adapter.

Discovers Console binaries, generates/locates the Bridge bootstrap script and
binds an already-started runtime session.  It never launches a GUI build, never
runs a scientific model and never implements the Bridge task pump.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..common import HeadlessError
from ..environment import classify_console_executable, default_search_roots
from .runtime_state import RuntimeStateMachine

DEFAULT_PORT = 9001


def default_install_root() -> Path:
    """Resolve the Itasca install root portably (no machine-specific path).

    Priority: PFC_INSTALL_ROOT env > common install locations per platform.
    Users on any machine can set PFC_INSTALL_ROOT to their own installation.
    """
    env = os.environ.get("PFC_INSTALL_ROOT")
    if env:
        return Path(env).expanduser()
    for candidate in default_search_roots():
        if (candidate / "exe64").is_dir():
            return candidate
        try:
            children = sorted(candidate.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_dir() and (child / "exe64").is_dir():
                return child
    # Fallback: a neutral marker; discover_consoles() simply finds nothing.
    return Path("PFC_INSTALL_ROOT_NOT_SET")


DEFAULT_INSTALL_ROOT = default_install_root()


def _sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def discover_consoles(install_root: Path | None = None) -> List[Dict[str, Any]]:
    """Discover Console executables through the shared verified detector."""
    roots = (
        [Path(install_root)]
        if install_root is not None
        else default_search_roots()
    )
    found: List[Dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for root in roots:
        exe_dir = Path(root) / "exe64"
        if not exe_dir.is_dir():
            continue
        for path in sorted(exe_dir.glob("*console*.exe")):
            try:
                record = classify_console_executable(path)
            except (HeadlessError, OSError, ValueError):
                continue
            key = (
                int(record["dimension"]),
                str(record["file"]["sha256"]),
            )
            if key in seen:
                continue
            seen.add(key)
            found.append({
                "path": str(record["executable_path"]),
                "name": Path(record["executable_path"]).name,
                "dimension": int(record["dimension"]),
                "sha256": record["file"]["sha256"],
                "size": int(record["file"]["size_bytes"]),
            })
    return found


def select_console(consoles: List[Dict[str, Any]], dimension: int) -> Dict[str, Any]:
    match = next((c for c in consoles if c.get("dimension") == int(dimension)), None)
    if match is None:
        raise ValueError(f"no verified PFC{dimension}D console executable found")
    return match


def bootstrap_source(*, host: str = "127.0.0.1", port: int = DEFAULT_PORT,
                     title: str = "PFC Agent Runtime Bootstrap") -> str:
    """Generate the independent-session bootstrap script (not a model script)."""
    return (
        "# PR7.1 runtime bootstrap: clean session + Bridge only.\n"
        "import itasca\n"
        "import itasca_mcp_bridge\n"
        "itasca.command('model new')\n"
        "itasca.command(\"model title '%s'\")\n"
        "itasca_mcp_bridge.start(\n"
        "    host=%r,\n"
        "    port=%d,\n"
        "    mode='console',\n"
        "    auto_upgrade=False,\n"
        ")\n"
    ) % (title.replace("'", ""), str(host), int(port))


def write_bootstrap(path: Path, **kwargs: Any) -> Dict[str, Any]:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    source = bootstrap_source(**kwargs)
    target.write_text(source, encoding="utf-8", newline="\n")
    return {"path": str(target), "sha256": _sha256_file(target), "source": source}


def plan_launch(console: Dict[str, Any], bootstrap: Dict[str, Any]) -> List[str]:
    """Return the command the USER may run; this adapter does not execute it."""
    return [console["path"], "--run", bootstrap["path"]]


class RuntimeBootstrapAdapter:
    """Bind and track one runtime session; startup permission is separate."""

    def __init__(
        self,
        runtime_session_id: str,
        *,
        install_root: Path | None = None,
    ) -> None:
        self.runtime_session_id = runtime_session_id
        self.install_root = (
            Path(install_root) if install_root is not None else default_install_root()
        )
        self.state = RuntimeStateMachine(runtime_session_id)
        self.consoles = discover_consoles(
            self.install_root if install_root is not None else None
        )
        self.instance: Optional[Dict[str, Any]] = None

    def describe(self) -> Dict[str, Any]:
        return {
            "runtime_session_id": self.runtime_session_id,
            "state": self.state.snapshot(),
            "consoles": self.consoles,
            "instance": self.instance,
        }

    def bind_instance(self, instance_path: Path, *, probe: Dict[str, Any]) -> Dict[str, Any]:
        """Bind a user-started instance only when independent probe identity matches.

        `probe` must come from a real MCP round trip (P3), not from the instance
        file itself.  No binding is accepted on process name or port alone.
        """
        data = json.loads(Path(instance_path).read_text(encoding="utf-8"))
        expected_pid = int(data.get("pid") or 0)
        expected_exe = str(data.get("executable_path") or "")
        expected_dim = int(data.get("verification", {}).get("layers", {})
                           .get("L3_mcp_round_trip", {}).get("dimension") or 0)
        mismatches = []
        if int(probe.get("pid") or 0) != expected_pid:
            mismatches.append("PID_MISMATCH")
        if Path(str(probe.get("executable") or "")).resolve() != Path(expected_exe).resolve():
            mismatches.append("EXECUTABLE_MISMATCH")
        if int(probe.get("dimension") or 0) != expected_dim:
            mismatches.append("DIMENSION_MISMATCH")
        if expected_exe and not any(
            Path(c["path"]).resolve() == Path(expected_exe).resolve() for c in self.consoles
        ):
            mismatches.append("CONSOLE_NOT_FROM_DISCOVERY")
        if mismatches:
            raise ValueError("RUNTIME_IDENTITY_MISMATCH:" + ",".join(mismatches))
        self.instance = {
            "runtime_session_id": self.runtime_session_id,
            "instance_id": data.get("instance_id"),
            "pid": expected_pid,
            "executable": expected_exe,
            "executable_sha256": data.get("executable_sha256"),
            "identity_fingerprint": data.get("identity_fingerprint"),
            "dimension": expected_dim,
            "bridge_port": data.get("bridge_port"),
            "bound_from_probe": True,
        }
        self.state.transition("BOOTSTRAPPING", reason="bind verified user-started instance")
        for target in ("CONSOLE_STARTED", "BRIDGE_READY", "MCP_CONNECTED", "IDLE"):
            self.state.transition(target, reason="independent P1/P2/P3 verification")
        return self.instance

    def bootstrap_permission(self, credential: Dict[str, Any]) -> bool:
        """RUNTIME_BOOTSTRAP is not SIMULATION_EXECUTE."""
        return str(credential.get("scope") or "") == "RUNTIME_BOOTSTRAP"
