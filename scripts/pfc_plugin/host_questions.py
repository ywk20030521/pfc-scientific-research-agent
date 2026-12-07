"""Host question-transport routing for the shared ``ask_user`` contract.

The MCP server can only open a host-native panel by sending an
``elicitation/create`` request. When the host does not advertise elicitation,
the server returns structured questions and the host Agent may render them with
its own native structured-question tool. This module turns those two paths into
a data-driven routing decision so new hosts only need an adapter entry.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
ADAPTERS_ROOT = ROOT / "host_adapters"
STANDARD_ELICITATION_KEYS = ("elicitation",)
TRANSPORTS = ("mcp-elicitation", "agent-handoff", "chat")
# Product policy: one panel carries at most three RELATED decisions. Host
# adapters may advertise a larger native limit, but the plugin never exceeds
# this cap because unrelated decisions must not be bundled.
MAX_RELATED_QUESTIONS = 3


def _text(value: Any) -> str:
    return str(value or "").strip()


def load_question_profiles(root: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """Load ``question_transport`` blocks from every installed host adapter."""
    base = Path(root) if root else ROOT
    profiles: dict[str, dict[str, Any]] = {}
    for path in sorted((base / "host_adapters").glob("*/adapter.json")):
        try:
            adapter = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(adapter, dict):
            continue
        host_id = _text(adapter.get("adapter_id") or path.parent.name)
        if not host_id:
            continue
        transport = adapter.get("question_transport")
        transport = transport if isinstance(transport, dict) else {}
        elicitation = transport.get("elicitation")
        elicitation = elicitation if isinstance(elicitation, dict) else {}
        keys = [
            _text(item)
            for item in elicitation.get("capability_keys") or []
            if _text(item)
        ]
        if not keys:
            keys = list(STANDARD_ELICITATION_KEYS)
        agent = transport.get("agent")
        agent = agent if isinstance(agent, dict) else {}
        match = [
            _text(item).lower()
            for item in transport.get("host_match") or []
            if _text(item)
        ]
        if not match and host_id != "generic-mcp":
            match = [host_id.lower()]
        profiles[host_id] = {
            "host_id": host_id,
            "version": _text(adapter.get("version")),
            "preferred": _text(transport.get("preferred")),
            "match": match,
            "elicitation_keys": keys,
            "elicitation_profile": _text(
                elicitation.get("schema_profile") or "flat-enum"
            ),
            "agent": {
                "tool": _text(agent.get("tool")),
                "schema_profile": _text(
                    agent.get("schema_profile") or "agent-askuserquestion"
                ),
                "max_questions": min(
                    MAX_RELATED_QUESTIONS,
                    int(agent.get("max_questions") or MAX_RELATED_QUESTIONS),
                ),
                "max_options": int(agent.get("max_options") or 4),
                "header_max_chars": int(agent.get("header_max_chars") or 12),
                "options_overflow": _text(agent.get("options_overflow") or "chat"),
            },
            "chat_fallback": bool(transport.get("chat_fallback", True)),
        }
    return profiles


def detect_host_profile(
    client_info: dict[str, Any] | None,
    profiles: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Match the ``initialize`` client name against declared adapter patterns."""
    info = client_info if isinstance(client_info, dict) else {}
    name = _text(info.get("name")).lower()
    if not name:
        return None
    candidates = profiles if profiles is not None else load_question_profiles()
    for profile in candidates.values():
        if any(pattern and pattern in name for pattern in profile["match"]):
            return profile
    return None


def _declared_elicitation_keys(
    profile: dict[str, Any] | None,
    profiles: dict[str, dict[str, Any]],
) -> set[str]:
    if profile:
        return set(profile["elicitation_keys"])
    keys: set[str] = set(STANDARD_ELICITATION_KEYS)
    for item in profiles.values():
        keys.update(item["elicitation_keys"])
    return keys


def resolve_host_question_transport(
    host_context: dict[str, Any] | None,
    *,
    profiles: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return the best available question transport for the connected host.

    The result is a routing decision only. It never claims a panel was opened;
    ``native_panel_opened`` is reported by the transport that actually runs.
    """
    context = host_context if isinstance(host_context, dict) else {}
    client_info = context.get("client_info")
    client_info = client_info if isinstance(client_info, dict) else {}
    capability_keys = [
        _text(item)
        for item in context.get("capability_keys") or []
        if _text(item)
    ]
    loaded = profiles if profiles is not None else load_question_profiles()
    profile = detect_host_profile(client_info, loaded)
    declared = _declared_elicitation_keys(profile, loaded)
    matched = sorted(set(capability_keys) & declared)
    agent_tool = _text((profile or {}).get("agent", {}).get("tool"))
    base = {
        "host_id": profile["host_id"] if profile else "",
        "host": {
            key: _text(client_info.get(key))
            for key in ("name", "version", "title")
            if _text(client_info.get(key))
        },
        "capability_keys": capability_keys,
        "profile": profile,
    }
    preferred = _text((profile or {}).get("preferred")).lower()
    if agent_tool and preferred in {
        "agent-native-question",
        "agent-native-question-or-chat",
        "agent",
    }:
        # Some hosts declare elicitation but auto-reject the panel before the
        # user sees it (Claude Code). A declared capability is not proof that
        # the panel reached a human, so an explicit agent preference wins.
        return {
            **base,
            "transport": "agent-handoff",
            "host_tool": agent_tool,
            "schema_profile": (profile or {})["agent"]["schema_profile"],
            "capability": "",
            "reason": "HOST_PREFERS_NATIVE_AGENT_QUESTION:%s" % agent_tool,
        }
    if matched:
        return {
            **base,
            "transport": "mcp-elicitation",
            "host_tool": "elicitation/create",
            "schema_profile": (
                profile["elicitation_profile"] if profile else "flat-enum"
            ),
            "capability": matched[0],
            "reason": "HOST_DECLARED_ELICITATION:%s" % matched[0],
        }
    if agent_tool:
        return {
            **base,
            "transport": "agent-handoff",
            "host_tool": agent_tool,
            "schema_profile": (profile or {})["agent"]["schema_profile"],
            "capability": "",
            "reason": "HOST_NATIVE_AGENT_QUESTION_TOOL:%s" % agent_tool,
        }
    return {
        **base,
        "transport": "chat",
        "host_tool": "",
        "schema_profile": "chat",
        "capability": "",
        "reason": "ASK_USER_NO_NATIVE_TRANSPORT",
    }


def _header(
    question: dict[str, Any],
    metadata: dict[str, Any],
    index: int,
    limit: int,
) -> str:
    candidates = (
        _text(metadata.get("stage_id")),
        _text(metadata.get("title")),
        _text(question.get("title")),
        "Q%d" % (index + 1),
    )
    for candidate in candidates:
        if candidate:
            return candidate[:limit]
    return "Q%d" % (index + 1)


def build_agent_question_action(
    questions: list[dict[str, Any]],
    metadata: list[dict[str, Any]],
    profile: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, str]:
    """Shape questions for a host Agent's native structured-question tool.

    Returns ``(host_action, error_code)``. ``host_action`` is ``None`` when the
    tool is unavailable or the card set exceeds the tool's documented limits;
    the caller then falls back to chat rather than silently truncating options.
    """
    agent = (profile or {}).get("agent") or {}
    tool = _text(agent.get("tool"))
    if not tool:
        return None, "ASK_USER_HOST_UNSUPPORTED"
    max_questions = min(
        MAX_RELATED_QUESTIONS,
        int(agent.get("max_questions") or MAX_RELATED_QUESTIONS),
    )
    max_options = int(agent.get("max_options") or 4)
    header_limit = int(agent.get("header_max_chars") or 12)
    if len(questions) > max_questions:
        return None, "ASK_USER_TOO_MANY_QUESTIONS"
    shaped: list[dict[str, Any]] = []
    for index, (question, meta) in enumerate(zip(questions, metadata)):
        options = [
            {
                "label": _text(option.get("label")),
                "description": _text(option.get("description")),
            }
            for option in question.get("options") or []
        ]
        if len(options) > max_options:
            return None, "ASK_USER_OPTIONS_OVERFLOW"
        shaped.append(
            {
                "question": _text(question.get("prompt")),
                "header": _header(question, meta, index, header_limit),
                "options": options,
                "multiSelect": bool(question.get("multiSelect")),
            }
        )
    return (
        {
            "tool": tool,
            "schema_profile": _text(
                agent.get("schema_profile") or "agent-askuserquestion"
            ),
            "arguments": {"questions": shaped},
        },
        "",
    )
