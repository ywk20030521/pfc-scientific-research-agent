"""Specification constants, validation helpers and parameter substitution."""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any, Iterable

PROGRAM_SPEC_SCHEMA = "pfc.program_spec/1.0"


COMPILER_VERSION = "1.0.0"


SCRIPT_BUNDLE_VERSION = "1.0.0"


DEFAULT_ENGINE_VERSION = "9.0"


_TOKEN_RE = re.compile(r'"[^"]*"|\'[^\']*\'|\([^)]*\)|\S+')


_PARAM_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_.]*)\}")


_FISH_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


_HAS_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class ProgramCompileError(RuntimeError):
    """Structured host-facing error for program_spec transcription failures."""

    def __init__(self, code: str, message: str, details: Any = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), "details": self.details}


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clean_str(value: Any, context: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProgramCompileError("SPEC_FIELD_INVALID", f"{context} must be a non-empty string")
    if _HAS_CONTROL_CHARS_RE.search(value):
        raise ProgramCompileError("SPEC_FIELD_INVALID", f"{context} contains control characters")
    return value.strip()


def _num(value: Any, context: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProgramCompileError("SPEC_FIELD_INVALID", f"{context} must be a number")
    result = float(value)
    if not math.isfinite(result):
        raise ProgramCompileError("SPEC_FIELD_INVALID", f"{context} must be finite")
    return result


def _int(value: Any, context: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ProgramCompileError(
            "SPEC_FIELD_INVALID", f"{context} must be an integer >= {minimum}"
        )
    return value


def _fmt(value: Any) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float):
        return "%g" % value
    return str(value)


def _vec(values: Any, context: str, expected_len: int | None = None) -> str:
    if not isinstance(values, (list, tuple)) or not values:
        raise ProgramCompileError("SPEC_FIELD_INVALID", f"{context} must be a coordinate list")
    if expected_len is not None and len(values) != expected_len:
        raise ProgramCompileError(
            "SPEC_FIELD_INVALID", f"{context} must have {expected_len} components"
        )
    return "(" + ",".join(_fmt(_num(v, context)) for v in values) + ")"


def _tokens(line: str) -> list[str]:
    return _TOKEN_RE.findall(line)


def _quote_name(name: str) -> str:
    clean = _clean_str(name, "name").replace("'", "\\'")
    return "'%s'" % clean


def _lookup_param(path: str, params: dict[str, Any]) -> Any:
    node: Any = params
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ProgramCompileError(
                "SPEC_PARAMETER_REFERENCE_MISSING",
                f"program_spec parameter reference ${{{path}}} does not exist in parameters",
                {"missing_reference": path},
            )
        node = node[part]
    return node


def _substitute(value: Any, params: dict[str, Any], trace: list[dict[str, Any]], where: str) -> Any:
    if isinstance(value, str):
        exact = _PARAM_REF_RE.fullmatch(value.strip())
        if exact:
            key = exact.group(1)
            resolved = _lookup_param(key, params)
            trace.append({"parameter": key, "location": where, "value": resolved, "mode": "exact"})
            return resolved
        found = list(_PARAM_REF_RE.finditer(value))
        if not found:
            return value
        result = value
        for match in found:
            key = match.group(1)
            resolved = _lookup_param(key, params)
            result = result.replace(match.group(0), _fmt(resolved))
            trace.append({"parameter": key, "location": where, "value": resolved, "mode": "inline"})
        return result
    if isinstance(value, list):
        return [_substitute(item, params, trace, f"{where}[{i}]") for i, item in enumerate(value)]
    if isinstance(value, dict):
        return {
            k: _substitute(v, params, trace, f"{where}.{k}") for k, v in value.items()
        }
    return value


def _iter_numeric_leaves(value: Any, prefix: str) -> Iterable[tuple[str, Any]]:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield prefix, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _iter_numeric_leaves(item, f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _iter_numeric_leaves(item, f"{prefix}[{i}]")


