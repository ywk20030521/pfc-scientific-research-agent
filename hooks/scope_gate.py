#!/usr/bin/env python3
"""Task-scope gate shared by every PFC hook host.

PFC workflow instructions belong to a user task, not to an installation or a
session start. SessionStart is content-blind and must not ignite the workflow;
prompt hooks activate PFC scope only when the current user prompt names PFC or
another unambiguous PFC domain anchor. The activation is remembered per host
session so later turns and the Stop gate stay bound to that conversation,
while unrelated prompts deactivate it again.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

# Unambiguous PFC/domain anchors. Generic words such as "模型", "参数",
# "实验", "强度" or "model" are deliberately absent: they match unrelated
# questions and must not activate the PFC workflow.
PFC_ANCHOR_RE = re.compile(
    r"(?<![a-z0-9])pfc(?:2d|3d)?(?![a-z0-9])"
    r"|(?<![a-z0-9])itasca(?![a-z0-9])"
    r"|particle[\s-]+flow(?:\s+code)?"
    r"|颗粒流|离散元|细观参数",
    re.IGNORECASE,
)

# Explicit opt-out: only a short directive, not every sentence mentioning
# "停止" next to "PFC".
EXIT_RE = re.compile(
    r"^(?:请)?\s*(?:退出|暂停|结束|关闭|停止)\s*"
    r"(?:pfc|pfc\s*工作流|pfc\s*科研工作流|科研工作流|工作流)"
    r"(?:模式|工作流)?\s*[。.!！~～]*$"
    r"|^(?:please\s+)?(?:exit|pause|stop|leave)\s+"
    r"(?:the\s+)?pfc(?:\s+(?:workflow|mode))?\s*[.!?]*$",
    re.IGNORECASE,
)

SESSION_KEYS = (
    "session_id",
    "sessionId",
    "conversation_id",
    "conversationId",
    "thread_id",
    "threadId",
    "chat_id",
    "chatId",
)


def is_exit_request(prompt: str) -> bool:
    return bool(EXIT_RE.match((prompt or "").strip()))


def is_pfc_scope(prompt: str) -> bool:
    text = prompt or ""
    if not text.strip() or is_exit_request(text):
        return False
    return bool(PFC_ANCHOR_RE.search(text))


def _sanitize(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._-")
    if cleaned and len(cleaned) <= 80:
        return cleaned
    return "id-" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def session_key(hook_input: dict[str, Any] | None) -> str:
    payload = hook_input if isinstance(hook_input, dict) else {}
    for key in SESSION_KEYS:
        value = payload.get(key)
        if value:
            return _sanitize(str(value))
    cwd = ""
    for key in ("cwd", "working_directory", "workspace"):
        value = payload.get(key)
        if value:
            cwd = str(value)
            break
    if not cwd:
        cwd = os.getcwd()
    digest = hashlib.sha256(cwd.encode("utf-8")).hexdigest()[:16]
    return "workspace-" + digest


def _marker_path(hook_input: dict[str, Any] | None) -> Path:
    return (
        Path(tempfile.gettempdir())
        / "pfc-expert-hooks"
        / "scope"
        / (session_key(hook_input) + ".json")
    )


def activate_scope(hook_input: dict[str, Any] | None) -> Path:
    path = _marker_path(hook_input)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "active": True,
        "updated_at": time.time(),
        "session_key": session_key(hook_input),
    }
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
    os.replace(temp, path)
    return path


def deactivate_scope(hook_input: dict[str, Any] | None) -> None:
    path = _marker_path(hook_input)
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass


def is_scope_active(hook_input: dict[str, Any] | None) -> bool:
    path = _marker_path(hook_input)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(payload, dict) and payload.get("active") is True


def update_scope_for_prompt(
    prompt: str,
    hook_input: dict[str, Any] | None,
) -> bool:
    """Activate PFC scope for an in-scope prompt, otherwise clear it."""
    if is_pfc_scope(prompt):
        activate_scope(hook_input)
        return True
    deactivate_scope(hook_input)
    return False
