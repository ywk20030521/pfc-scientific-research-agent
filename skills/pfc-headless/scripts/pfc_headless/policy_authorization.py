"""Project-boundary authorization for the PFC plugin execution entry.

The plugin validates each formal operation against a persistent, user-approved
project boundary. This is not scientific approval and does not create a
per-run approval UI. It only decides whether an operation is inside the
installed runtime, path and operation scope.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from .common import CONFIG_ROOT, HeadlessError
from .controlled_execution import (
    normalize_operation,
    policy_execution_scope,
)

try:
    import yaml
except ImportError:  # pragma: no cover - reported as an explicit policy denial
    yaml = None


def _plugin_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _policy_path() -> Path:
    override = os.environ.get("PFC_EXECUTION_BOUNDARY")
    if override:
        return Path(override).resolve()
    return CONFIG_ROOT / "policies" / "execution_boundary.yaml"


def _load_policy() -> tuple[Dict[str, Any], str, Path]:
    configured = _policy_path()
    json_path = configured.with_suffix(".json")
    path = configured
    if json_path.is_file():
        raw = json_path.read_bytes()
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HeadlessError(f"POLICY_INVALID: cannot parse {json_path}") from exc
        # The YAML declaration and its JSON runtime mirror must agree. Without
        # this check a divergent mirror silently widens or narrows authority.
        if configured.is_file() and not os.environ.get("PFC_EXECUTION_BOUNDARY"):
            if yaml is None:
                raise HeadlessError("POLICY_UNAVAILABLE: PyYAML required to verify mirror")
            try:
                mirror = yaml.safe_load(configured.read_text(encoding="utf-8")) or {}
            except Exception as exc:
                raise HeadlessError(f"POLICY_INVALID: cannot parse {configured}") from exc
            if mirror != data:
                differing = sorted(
                    key for key in set(data) | set(mirror)
                    if data.get(key) != mirror.get(key)
                )
                raise HeadlessError(
                    "POLICY_DIVERGENCE: " + ",".join(str(key) for key in differing)
                )
    else:
        if yaml is None:
            raise HeadlessError(
                "POLICY_UNAVAILABLE: execution_boundary.json is missing and "
                "PyYAML is required to load the YAML fallback"
            )
        if not configured.is_file():
            raise HeadlessError(
                f"POLICY_UNAVAILABLE: execution boundary not found: {configured}"
            )
        raw = configured.read_bytes()
        data = yaml.safe_load(raw) or {}
    if not isinstance(data, dict):
        raise HeadlessError("POLICY_INVALID: execution boundary must be a mapping")
    if data.get("approval_model") != "standing_project_boundary":
        raise HeadlessError(
            "POLICY_INVALID: approval_model must be standing_project_boundary"
        )
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    return data, digest, path


def _resolve_root(value: str) -> Path:
    expanded = value.replace("${PLUGIN_ROOT}", str(_plugin_root()))
    expanded = os.path.expandvars(expanded)
    return Path(expanded).resolve()


def _configured_project_roots(policy: Dict[str, Any]) -> list[Path]:
    """Resolve explicitly registered project roots from the policy environment."""
    env_name = str(policy.get("project_root_env") or "PFC_PROJECT_ROOTS")
    value = os.environ.get(env_name, "")
    roots: list[Path] = []
    for item in value.split(os.pathsep):
        item = item.strip()
        if not item:
            continue
        roots.append(Path(item).expanduser().resolve())
    return roots


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _project_path(args: Any) -> Path:
    value = getattr(args, "project", None)
    if value:
        return Path(str(value)).resolve()
    project_root = getattr(args, "root", None)
    if project_root:
        return Path(str(project_root)).resolve()
    raise HeadlessError("POLICY_DENIED: formal operation has no project path")


def _audit(project_path: Path, operation: str, policy_hash: str, detail: Dict[str, Any]) -> None:
    audit = project_path / "audit" / "project_audit.jsonl"
    audit.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event": "PROJECT_BOUNDARY_AUTHORIZED",
        "operation": operation,
        "policy_sha256": policy_hash,
        **detail,
    }
    with audit.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")


def _authorize_runtime(
    instance_id: Optional[str],
    auth_cfg: Dict[str, Any],
    port_arg: Any = None,
) -> set[str]:
    """Validate a runtime id against explicit ids or bounded parallel port ranges.

    Standing project boundary semantics (official multi-instance model):
    - Exact ids in ``authorized.pfc_runtime`` remain allowed as declared; custom
      ids should be listed there explicitly.
    - ``authorized.pfc_runtime_port_ranges`` allows parallel instances named
      ``<prefix><port>`` (e.g. ``pfc3d_9001``, ``pfc3d_9002``, ``pfc3d_9003``)
      only when the numeric suffix is an exact port inside the declared range.
    - When both a range-matched ``<prefix><port>`` id and ``--port`` are given,
      they must agree (official rule: each instance owns one dedicated port).
    - This never relaxes project-root checks or per-run signed execution
      credentials (OPERATION_PERMIT).
    """
    explicit_raw = auth_cfg.get("pfc_runtime", [])
    if not isinstance(explicit_raw, list):
        raise HeadlessError("POLICY_INVALID: authorized.pfc_runtime must be a list")
    explicit = {str(item) for item in explicit_raw}

    raw_ranges = auth_cfg.get("pfc_runtime_port_ranges", [])
    if not isinstance(raw_ranges, list):
        raise HeadlessError("POLICY_INVALID: authorized.pfc_runtime_port_ranges must be a list")
    ranges: list[tuple[str, int, int]] = []
    for entry in raw_ranges:
        if not isinstance(entry, dict):
            raise HeadlessError("POLICY_INVALID: pfc_runtime_port_ranges entry must be a mapping")
        prefix = str(entry.get("prefix") or "")
        pr = entry.get("port_range")
        if (
            not prefix
            or not isinstance(pr, (list, tuple))
            or len(pr) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in pr)
        ):
            raise HeadlessError("POLICY_INVALID: malformed pfc_runtime_port_ranges entry")
        start, end = int(pr[0]), int(pr[1])
        if not (1024 <= start <= end <= 65535):
            raise HeadlessError(f"POLICY_INVALID: invalid runtime port_range {pr}")
        ranges.append((prefix, start, end))

    if instance_id is None:
        return explicit

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", instance_id):
        raise HeadlessError(
            f"POLICY_DENIED: runtime id must contain only letters, digits, '.', '_' or '-': {instance_id!r}"
        )

    if instance_id in explicit:
        return explicit

    for prefix, start, end in ranges:
        m = re.fullmatch(re.escape(prefix) + r"(\d+)", instance_id)
        if not m:
            continue
        suffix_port = int(m.group(1))
        if start <= suffix_port <= end and 1 <= suffix_port <= 65535:
            if port_arg is not None and int(port_arg) != suffix_port:
                raise HeadlessError(
                    f"POLICY_DENIED: runtime '{instance_id}' implies port {suffix_port}, "
                    f"which does not match --port {port_arg} (one instance per dedicated port)"
                )
            return explicit

    raise HeadlessError(
        f"POLICY_DENIED: runtime '{instance_id}' is outside the standing boundary"
    )


def authorize(args: Any) -> Dict[str, Any]:
    policy, policy_hash, policy_path = _load_policy()
    operation = normalize_operation(
        f"{getattr(args, 'domain', '')}.{getattr(args, 'command', '')}"
    )
    allowed = {normalize_operation(str(item)) for item in policy.get("allowed_internal_operations", [])}
    if operation not in allowed:
        raise HeadlessError(
            f"POLICY_DENIED: operation '{operation}' is outside the standing boundary"
        )

    project_path = _project_path(args)
    roots = [_resolve_root(str(item)) for item in policy.get("project_roots", [])]
    roots.extend(_configured_project_roots(policy))
    plugin_root = _plugin_root()
    if _within(project_path, plugin_root) and not _within(
        project_path, plugin_root / "acceptance"
    ):
        raise HeadlessError(
            "POLICY_DENIED: experiment projects must live outside the plugin root"
        )
    if not roots or not any(_within(project_path, root) for root in roots):
        env_name = str(policy.get("project_root_env") or "PFC_PROJECT_ROOTS")
        raise HeadlessError(
            "POLICY_DENIED: project path is outside configured roots: "
            f"{project_path}; configure an explicit root via {env_name}"
        )

    auth_cfg = policy.get("authorized") or {}
    if not isinstance(auth_cfg, dict):
        raise HeadlessError("POLICY_INVALID: authorized must be a mapping")
    instance_id = getattr(args, "instance_id", None)
    port_arg = getattr(args, "port", None)
    if port_arg is not None and not (1 <= int(port_arg) <= 65535):
        raise HeadlessError(f"POLICY_DENIED: invalid --port {port_arg}")
    runtimes = _authorize_runtime(str(instance_id) if instance_id else None, auth_cfg, port_arg)
    if operation == "instance.start" and not instance_id:
        raise HeadlessError(
            "POLICY_DENIED: instance.start requires an authorized --instance-id"
        )

    return {
        "operation": operation,
        "project_path": str(project_path),
        "policy_path": str(policy_path),
        "policy_sha256": policy_hash,
        "instance_id": instance_id,
        "port": int(port_arg) if port_arg is not None else None,
    }


def policy_dispatch(args: Any, executor: Callable[[], Any]) -> Any:
    grant = authorize(args)
    _audit(
        Path(grant["project_path"]),
        str(grant["operation"]),
        str(grant["policy_sha256"]),
        {"instance_id": grant.get("instance_id")},
    )
    with policy_execution_scope(str(grant["operation"])):
        return executor()
