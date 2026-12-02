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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict

from .common import HeadlessError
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
    return _plugin_root() / "policies" / "execution_boundary.yaml"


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
    if not roots:
        workflow = os.environ.get("PFC_WORKFLOW_DIR", "").strip()
        if workflow:
            roots.append(Path(workflow).expanduser().resolve().parent)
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

    instance_id = getattr(args, "instance_id", None)
    runtimes = {str(item) for item in policy.get("authorized", {}).get("pfc_runtime", [])}
    if instance_id and str(instance_id) not in runtimes:
        raise HeadlessError(
            f"POLICY_DENIED: runtime '{instance_id}' is outside the standing boundary"
        )
    if operation == "instance.start" and runtimes and not instance_id:
        raise HeadlessError(
            "POLICY_DENIED: instance.start requires an authorized --instance-id"
        )

    return {
        "operation": operation,
        "project_path": str(project_path),
        "policy_path": str(policy_path),
        "policy_sha256": policy_hash,
        "instance_id": instance_id,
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
