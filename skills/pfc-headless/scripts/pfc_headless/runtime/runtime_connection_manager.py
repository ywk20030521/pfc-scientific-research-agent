"""PR-GUI-2: Runtime-ID -> Bridge endpoint routing for HL MCP clients.

Verified upstream mechanism (yusong652/itasca-mcp, server.py:126-136):
  The MCP server resolves its Bridge URL from, in order of precedence:
    --bridge-url  >  ITASCA_MCP_BRIDGE_URL env  >  default http://localhost:9001
  --bridge-port overrides only the port of that URL.
  It is resolved at process start, so HL selects the endpoint by constructing
  the MCP stdio transport command accordingly (single-runtime mode).

Design constraints:
  * No upstream tool implementation is modified or copied.
  * Console default command is preserved byte-for-byte when no runtime is
    registered, so the existing Console path has zero regression.
  * Unknown runtime IDs are denied (default-deny); no implicit localhost:9001
    fallback for an unknown runtime, because that could cross-wire two engines.
  * Identity still comes from the broker probe (PR-GUI-1), never from the fact
    that a port answered.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .itasca_mcp_execution import DEFAULT_SERVER_COMMAND, default_server_command

DEFAULT_BRIDGE_URL = "http://localhost:9001"


def build_server_command(*, command: Optional[List[str]] = None,
                         bridge_url: Optional[str] = None,
                         bridge_port: Optional[int] = None) -> List[str]:
    """Return the MCP stdio command with an explicit Bridge endpoint.

    If neither bridge_url nor bridge_port is given, return the original
    command unchanged (Console compatibility). Otherwise append the verified
    upstream CLI flags.
    """
    base = list(command or DEFAULT_SERVER_COMMAND)
    if bridge_url is None and bridge_port is None:
        return base
    out = list(base)
    if bridge_url:
        out += ["--bridge-url", str(bridge_url)]
    if bridge_port is not None:
        port = int(bridge_port)
        if not 1 <= port <= 65535:
            raise ValueError("BRIDGE_PORT_OUT_OF_RANGE")
        out += ["--bridge-port", str(port)]
    return out


def command_for_instance(
    project: Any,
    instance_id: str,
    *,
    command: Optional[List[str]] = None,
) -> List[str]:
    """Build the MCP command from a registered instance's Bridge port.

    Reads the persistent instance record instead of relying on the upstream
    default (9001), so a second instance on another port is reachable and a
    formal call cannot silently attach to the wrong engine.
    """
    from pathlib import Path
    from types import SimpleNamespace

    from ..instance import load_instance

    if not str(instance_id or "").strip():
        raise ValueError("INSTANCE_ID_REQUIRED")
    # Script callers hold a project path, while in-process callers hold a
    # Project. load_instance only needs the ``root`` attribute. (Path also has
    # a ``root`` attribute, so test the type rather than attribute presence.)
    if isinstance(project, (str, Path)):
        holder = SimpleNamespace(root=Path(project))
    else:
        holder = project
    record = load_instance(holder, instance_id)
    base = list(command) if command is not None else default_server_command()
    return build_server_command(
        command=base,
        bridge_port=int(record["bridge_port"]),
    )


class RuntimeConnectionManager:
    """Register runtimes and produce isolated MCP client commands per Runtime ID.

    Single-runtime mode: call ``command_for(runtime_id)`` and start/hand that
    client to the broker. Multi-runtime parallelism is intentionally not
    implemented; it requires per-session routing and is a later track.
    """

    def __init__(self) -> None:
        self._runtimes: Dict[str, Dict[str, Any]] = {}

    def register(self, runtime_id: str, *, mode: str,
                 bridge_url: str = DEFAULT_BRIDGE_URL,
                 bridge_port: Optional[int] = None,
                 ownership: str = "hl_managed") -> Dict[str, Any]:
        rid = str(runtime_id)
        if not rid:
            raise ValueError("RUNTIME_ID_REQUIRED")
        if str(mode) not in ("console", "gui"):
            raise ValueError("RUNTIME_MODE_INVALID:" + str(mode))
        record = {
            "runtime_id": rid,
            "mode": str(mode),
            "bridge_url": str(bridge_url),
            "bridge_port": bridge_port,
            "ownership": str(ownership),
        }
        self._runtimes[rid] = record
        return dict(record)

    def get(self, runtime_id: str) -> Dict[str, Any]:
        record = self._runtimes.get(str(runtime_id))
        if record is None:
            raise KeyError("RUNTIME_NOT_REGISTERED:" + str(runtime_id))
        return dict(record)

    def command_for(self, runtime_id: str, *,
                    command: Optional[List[str]] = None) -> List[str]:
        """Build the MCP server command bound to this runtime's Bridge.

        Default-deny: an unregistered runtime never silently falls back to the
        default port, which would risk attaching to the wrong engine.
        """
        record = self.get(runtime_id)
        return build_server_command(
            command=command,
            bridge_url=record["bridge_url"],
            bridge_port=record.get("bridge_port"),
        )

    def no_runtime_command(self) -> List[str]:
        """The untouched Console default command, for backward compatibility."""
        return build_server_command()

    def list_runtimes(self) -> List[Dict[str, Any]]:
        return [dict(v) for v in self._runtimes.values()]
