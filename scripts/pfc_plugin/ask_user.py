"""Native host-panel adapter for PFC Interaction question cards."""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Callable

from .host_questions import (
    MAX_RELATED_QUESTIONS,
    build_agent_question_action,
    resolve_host_question_transport,
)


ROOT = Path(__file__).resolve().parents[2]
INTERACTION_ROOT = ROOT / "skills" / "pfc-interaction"
FACTORY_ALIASES = {
    "discussion": "discussion_card",
    "parameter": "parameter_card",
    "execution": "execution_card",
    "review_feedback": "review_feedback_card",
    "parameter_approval": "parameter_approval_card",
    "recovery_authorization": "recovery_authorization_card",
    "plotting_approval": "plotting_approval_card",
    "hl_launch_path": "hl_launch_path_card",
    "hl_engine_dimension": "hl_engine_dimension_card",
    "gui_connection_confirmation": "gui_connection_confirmation_card",
}
Elicitor = Callable[[str, dict[str, Any], int], dict[str, Any]]
FALLBACK_MODES = ("auto", "agent", "fail")


class AskUserError(RuntimeError):
    """Stable ask_user contract failure."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, path)


def _card_api():
    if str(INTERACTION_ROOT) not in sys.path:
        sys.path.insert(0, str(INTERACTION_ROOT))
    return importlib.import_module("scripts.modules.question_cards")


def _question_from_dict(item: dict[str, Any]):
    if str(INTERACTION_ROOT) not in sys.path:
        sys.path.insert(0, str(INTERACTION_ROOT))
    core = importlib.import_module("scripts.core")
    options = [
        core.Option(
            label=str(option.get("label") or ""),
            value=option.get("value"),
            unit=str(option.get("unit") or ""),
            source=str(option.get("source") or ""),
            basis=str(option.get("basis") or ""),
            is_default=bool(option.get("is_default")),
            recommended=bool(option.get("recommended")),
            rationale=str(option.get("rationale") or ""),
        )
        for option in item.get("options") or []
        if isinstance(option, dict) and option.get("label")
    ]
    question = core.Question(
        id=str(item["id"]),
        prompt=str(item.get("prompt") or item.get("title") or item["id"]),
        question_id=str(item.get("question_id") or item.get("id")),
        experiment_id=str(item.get("experiment_id") or ""),
        stage_id=str(item.get("stage_id") or ""),
        intent=str(item.get("intent") or "clarification"),
        priority=core.QuestionPriority(
            str(item.get("priority") or core.QuestionPriority.P1.value)
        ),
        card_type=core.CardType(
            str(item.get("card_type") or core.CardType.PARAMETER.value)
        ),
        title=str(item.get("title") or ""),
        description=str(item.get("description") or ""),
        reason=str(item.get("reason") or ""),
        known_context=[str(value) for value in item.get("known_context") or []],
        allow_free_text=bool(item.get("allow_free_text")),
        free_text_hint=str(item.get("free_text_hint") or ""),
        allow_defer=bool(item.get("allow_defer", True)),
        required=bool(item.get("required", True)),
        submit_label=str(item.get("submit_label") or "提交答案"),
        recommendation=str(item.get("recommendation") or ""),
        technical_basis=str(item.get("technical_basis") or ""),
        group=str(item.get("group") or ""),
        why=str(item.get("why") or ""),
        unit=str(item.get("unit") or ""),
        options=options,
        author_input_needed=bool(item.get("author_input_needed")),
        progress_idx=int(item.get("progress_idx") or 0),
        progress_total=int(item.get("progress_total") or 0),
        default=item.get("default"),
        basis=str(item.get("basis") or ""),
    )
    violations = core.validate_card(question)
    if violations:
        raise AskUserError(
            "ASK_USER_CARD_INVALID",
            f"{question.id}: " + "; ".join(violations),
        )
    return question


def _materialize_cards(request: dict[str, Any]):
    cards_api = _card_api()
    core = importlib.import_module("scripts.core")
    factory = str(request.get("factory") or "").strip()
    if factory:
        target_name = FACTORY_ALIASES.get(factory, factory)
        target = getattr(cards_api, target_name, None)
        if not callable(target):
            raise AskUserError(
                "ASK_USER_FACTORY_UNKNOWN",
                f"Unknown question_cards factory: {factory}",
            )
        factory_args = request.get("factory_args") or {}
        if not isinstance(factory_args, dict):
            raise AskUserError(
                "ASK_USER_FACTORY_ARGS_INVALID",
                "factory_args must be an object",
            )
        card = target(**factory_args)
        if not isinstance(card, core.Question):
            raise AskUserError(
                "ASK_USER_FACTORY_RESULT_INVALID",
                f"{factory} did not return a Question",
            )
        return [card]
    raw_cards = request.get("cards")
    if not isinstance(raw_cards, list) or not raw_cards:
        raise AskUserError(
            "ASK_USER_SOURCE_REQUIRED",
            "Provide questions, cards, or factory/factory_args",
        )
    cards = []
    for item in raw_cards:
        if not isinstance(item, dict):
            raise AskUserError(
                "ASK_USER_CARD_INVALID",
                "Every card must be an object",
            )
        if item.get("id") and item.get("title") and item.get("card_type"):
            cards.append(_question_from_dict(item))
        else:
            cards.append(cards_api.card_from_question_set(item))
    return cards


def _normalize_questions(request: dict[str, Any]):
    """Return panel-neutral question records and card metadata."""
    if request.get("questions") is not None:
        raw = request.get("questions")
        if not isinstance(raw, list) or not raw:
            raise AskUserError(
                "ASK_USER_QUESTIONS_INVALID",
                "questions must be a non-empty array",
            )
        questions = []
        metadata = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                raise AskUserError("ASK_USER_QUESTIONS_INVALID", "Question must be an object")
            if not str(item.get("title") or "").strip():
                raise AskUserError(
                    "ASK_USER_QUESTIONS_INVALID",
                    "Every question needs a short title",
                )
            if not str(
                item.get("prompt") or item.get("question") or ""
            ).strip():
                raise AskUserError(
                    "ASK_USER_QUESTIONS_INVALID",
                    "Every question needs a prompt",
                )
            # Raw questions go through the same card-quality contract as
            # factory/cards. Without this, a caller could bypass title,
            # description, option-count and option-label checks.
            card = _question_from_dict({
                **item,
                "id": str(item.get("id") or f"question_{index + 1}"),
                "title": str(item.get("title") or f"Question {index + 1}"),
                "description": str(
                    item.get("description")
                    or item.get("reason")
                    or item.get("why")
                    or "请选择本项决策"
                ),
                "card_type": str(item.get("card_type") or "PARAMETER"),
            })
            labels = [option.label for option in card.options]
            if len(set(labels)) != len(labels):
                raise AskUserError(
                    "ASK_USER_QUESTIONS_INVALID",
                    "Every option label must be unique within a question",
                )
            raw_descriptions = {
                str(option.get("label") or ""): str(
                    option.get("description") or ""
                )
                for option in item.get("options") or []
                if isinstance(option, dict)
            }
            normalized_options = []
            option_map = {}
            for option in card.options:
                normalized_options.append({
                    "label": option.label,
                    "description": (
                        option.basis
                        or option.rationale
                        or raw_descriptions.get(option.label, "")
                    ),
                })
                option_map[option.label] = (
                    option.value if option.value is not None else option.label
                )
            questions.append({
                "key": f"q{index}",
                "title": card.title[:40],
                "prompt": str(
                    item.get("prompt")
                    or item.get("question")
                    or card.panel_prompt()
                ),
                "options": normalized_options,
                "multiSelect": bool(item.get("multiSelect", False)),
                "stage_id": str(item.get("stage_id") or ""),
            })
            metadata.append({
                "card_id": str(item.get("id") or f"question_{index + 1}"),
                "title": card.title,
                "stage_id": str(item.get("stage_id") or ""),
                "option_map": option_map,
            })
        return questions, metadata

    cards = _materialize_cards(request)
    questions = []
    metadata = []
    for index, card in enumerate(cards):
        normalized_options = []
        option_map = {}
        for option in card.options:
            label = option.label
            if option.recommended and "recommended" not in label.lower():
                label += " (Recommended)"
            details = []
            if option.unit and option.unit != "-":
                details.append(f"单位 {option.unit}")
            detail = option.basis or option.rationale
            if detail:
                details.append(str(detail))
            normalized_options.append({
                "label": label,
                "description": "; ".join(details),
            })
            option_map[label] = option.value if option.value is not None else option.label
        if card.allow_defer and card.card_type.value != "EXECUTION":
            label = "暂不确定 / 稍后决定"
            if label not in option_map:
                normalized_options.append({
                    "label": label,
                    "description": "不把未决事项洗成默认同意",
                })
                option_map[label] = "DEFERRED"
        questions.append({
            "key": f"q{index}",
            "title": card.title or card.id,
            "prompt": card.panel_prompt(),
            "options": normalized_options,
            "multiSelect": False,
            "stage_id": card.stage_id,
        })
        metadata.append({
            "card_id": card.id,
            "card_type": card.card_type.value,
            "stage_id": card.stage_id,
            "title": card.title,
            "option_map": option_map,
        })
    return questions, metadata


def build_host_form(request: dict[str, Any]):
    """Build a flat MCP elicitation form schema."""
    questions, metadata = _normalize_questions(request)
    if len(questions) > MAX_RELATED_QUESTIONS:
        raise AskUserError(
            "ASK_USER_TOO_MANY_QUESTIONS",
            "PFC question-card policy permits at most %d related questions per call"
            % MAX_RELATED_QUESTIONS,
        )
    properties: dict[str, Any] = {}
    required: list[str] = []
    for index, question in enumerate(questions):
        if question["multiSelect"]:
            for option_index, option in enumerate(question["options"]):
                properties[f"q{index}_option_{option_index}"] = {
                    "type": "boolean",
                    "title": option["label"],
                    "description": (
                        f"{question['title']}: {option['description']}"
                        if option["description"]
                        else question["title"]
                    ),
                    "default": False,
                }
        else:
            labels = [option["label"] for option in question["options"]]
            properties[f"q{index}"] = {
                "type": "string",
                "title": question["title"],
                "description": question["prompt"],
                "enum": labels,
                "enumNames": labels,
            }
        properties[f"q{index}_other"] = {
            "type": "string",
            "title": f"{question['title']} · 其他/自定义",
            "description": "可选。未使用预设选项时，输入你的真实决定。",
            "maxLength": 4000,
        }
    return {
        "message": (
            "PFC 科研流程需要你的真实决策。请核对问题、选择和自定义输入；"
            "拒绝或取消不会被解释为同意。"
        ),
        "requestedSchema": {
            "type": "object",
            "properties": properties,
            "required": required,
        },
        "questions": questions,
        "metadata": metadata,
    }


def _host_identity(host_context: dict[str, Any] | None) -> dict[str, Any]:
    """Return non-fabricated client identity from the MCP initialize handshake."""
    context = host_context if isinstance(host_context, dict) else {}
    client = context.get("client_info")
    client_info = dict(client) if isinstance(client, dict) else {}
    return {
        key: str(client_info.get(key) or "")
        for key in ("name", "version", "title")
        if client_info.get(key)
    }


def _handoff_questions(form: dict[str, Any]) -> list[dict[str, Any]]:
    """Return host-Agent-neutral records without exposing an answer as decided."""
    return [
        {
            "card_id": meta["card_id"],
            "title": question["title"],
            "prompt": question["prompt"],
            "options": question["options"],
            "multiSelect": question["multiSelect"],
            "stage_id": question["stage_id"],
        }
        for question, meta in zip(form["questions"], form["metadata"])
    ]


def _agent_handoff_result(
    request: dict[str, Any],
    form: dict[str, Any],
    interaction_id: str,
    host_context: dict[str, Any] | None,
    resolution: dict[str, Any],
    *,
    forced_agent: bool = False,
    decision_pending: bool = False,
) -> dict[str, Any]:
    """Create a two-phase request for hosts without MCP elicitation.

    An MCP server cannot invoke another host's internal question tool. This
    handoff therefore gives the host Agent a ready-to-call structured payload
    and explicitly leaves the decision unrecorded until the real answer is sent
    through ``workflow_decide``.
    """
    questions = _handoff_questions(form)
    request_hash = "sha256:" + hashlib.sha256(
        json.dumps(
            {"questions": questions, "metadata": form["metadata"]},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    host_action, host_action_error = build_agent_question_action(
        form["questions"],
        form["metadata"],
        resolution.get("profile"),
    )
    transport = "agent-handoff" if host_action else "chat"
    if host_action:
        tool = host_action["tool"]
        if decision_pending:
            instruction = (
                "Your next tool call MUST be `%s` with `host_action.arguments` "
                "verbatim. Do not rephrase the questions, reorder the options, or "
                "ask them in prose. After the panel returns, call "
                "`workflow_decide` with action=answer, interaction_id=`%s`, the "
                "returned labels mapped through `metadata.option_map`, and "
                "channel=`native_panel:%s`."
                % (tool, interaction_id, tool)
            )
        else:
            instruction = (
                "Your next tool call MUST be `%s` with `host_action.arguments` "
                "verbatim. Do not rephrase the questions, reorder the options, or "
                "ask them in prose. No pending decision exists for `%s`, so first "
                "call `workflow_decide` with action=propose (topic, question, "
                "options, decision_kind), then call action=answer for the "
                "returned interaction_id with the user's real labels mapped "
                "through `metadata.option_map` and "
                "channel=`native_panel:%s`."
                % (tool, interaction_id, tool)
            )
    else:
        instruction = (
            "The host exposes no structured question tool for this card set. "
            "Ask the same questions in chat, preserve the option order, and "
            "label the transport as chat. Do not invent, infer, or prefill an "
            "answer; record only the user's real reply through "
            "`workflow_decide`."
        )
    result = {
        "status": "PASS",
        "outcome": "host_handoff",
        "interaction_id": interaction_id,
        "panel": {
            "tool": "host-agent-question" if host_action else "chat",
            "transport": transport,
            "native_panel_opened": False,
            "requested_transport": "mcp-elicitation",
            "fallback_reason": (
                host_action_error
                if host_action_error
                else (
                    "ASK_USER_FALLBACK_AGENT"
                    if forced_agent
                    else (
                        resolution.get("reason")
                        or "ASK_USER_HOST_UNSUPPORTED"
                    )
                )
            ),
            "host_tool": host_action["tool"] if host_action else "",
            "host": _host_identity(host_context),
            "capability_keys": list(resolution.get("capability_keys") or []),
        },
        "request_hash": request_hash,
        "questions": questions,
        "metadata": form["metadata"],
        "answers": [],
        "answers_by_card_id": {},
        "decision_recorded": False,
        "decision_pending": bool(decision_pending),
        "host_handoff": {
            "strategy": "agent-native-question" if host_action else "chat",
            "requires_host_action": host_action is not None,
            "host_action": host_action,
            "host_action_error": host_action_error,
            "instruction": instruction,
            "answer_mapping": "metadata.option_map",
            "decision_tool": "workflow_decide",
            "decision_action": "answer",
            "decision_source": "USER_INPUT",
            "must_not_infer_answer": True,
        },
    }
    state_dir = request.get("state_dir")
    if state_dir:
        result_path = (
            Path(state_dir).resolve()
            / "ask_user_pending"
            / f"{interaction_id}.json"
        )
        _atomic_json(result_path, result)
        result["pending_path"] = str(result_path)
    return result


def _map_host_content(
    content: dict[str, Any],
    questions: list[dict[str, Any]],
    metadata: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    mapped = []
    by_card = {}
    for index, (question, meta) in enumerate(zip(questions, metadata)):
        key = f"q{index}"
        custom = str(content.get(f"{key}_other") or "").strip()
        selected_options = []
        selected = None
        if question["multiSelect"]:
            selected_options = [
                option["label"]
                for option_index, option in enumerate(question["options"])
                if bool(content.get(f"{key}_option_{option_index}"))
            ]
            if not selected_options and not custom:
                raise AskUserError(
                    "ASK_USER_ANSWER_INCOMPLETE",
                    f"Question {index + 1} has no selection or custom text",
                )
        else:
            selected = content.get(key)
            if selected in {"", None} and not custom:
                raise AskUserError(
                    "ASK_USER_ANSWER_INCOMPLETE",
                    f"Question {index + 1} has no selection or custom text",
                )
            if selected is not None and selected not in meta["option_map"]:
                raise AskUserError(
                    "ASK_USER_ANSWER_INVALID",
                    f"Question {index + 1} returned an unknown option",
                )
        option_map = meta["option_map"]
        value = option_map.get(selected, selected)
        values = [option_map.get(item, item) for item in selected_options]
        if custom:
            value = custom
        row = {
            "card_id": meta["card_id"],
            "question_index": index,
            "selected_option": selected,
            "selected_options": selected_options,
            "custom_text": custom or None,
            "value": values if values else value,
            **{
                field: meta[field]
                for field in ("card_type", "stage_id", "title")
                if field in meta
            },
        }
        mapped.append(row)
        by_card[meta["card_id"]] = row["value"]
    return mapped, by_card


def _pending_decision(
    request: dict[str, Any],
    form: dict[str, Any],
    interaction_id: str,
) -> str:
    """Create the OPEN ledger entry that ``workflow_decide answer`` completes.

    This is opt-in: the caller supplies ``project_id`` and ``topic`` (or a
    ``decision`` object). Without them the tool keeps its original stateless
    handoff contract.
    """
    context = request.get("decision")
    context = context if isinstance(context, dict) else {}
    state_dir = request.get("state_dir")
    project_id = str(
        request.get("project_id") or context.get("project_id") or ""
    ).strip()
    topic = str(request.get("topic") or context.get("topic") or "").strip()
    if not state_dir or not project_id or not topic:
        return ""
    question = str(
        request.get("decision_question")
        or context.get("question")
        or (form["questions"][0]["prompt"] if form["questions"] else topic)
    )
    options: list[str] = []
    for item in form["questions"]:
        for option in item.get("options") or []:
            label = str(option.get("label") or "").strip()
            if label and label not in options:
                options.append(label)
    decision_kind = str(
        request.get("decision_kind")
        or context.get("decision_kind")
        or "SCIENTIFIC_APPROVAL"
    )
    from .decision_ledger import DecisionLedgerError, DecisionLedgerStore

    try:
        proposed = DecisionLedgerStore(str(state_dir), project_id).propose(
            topic=topic,
            question=question,
            options=options,
            interaction_id=interaction_id,
            decision_kind=decision_kind,
        )
    except DecisionLedgerError as exc:
        raise AskUserError(
            "ASK_USER_DECISION_CONTEXT_INVALID",
            str(exc),
        ) from exc
    return str(proposed["decision"]["interaction_id"])


def run_ask_user(
    request: dict[str, Any],
    *,
    elicitor: Elicitor | None,
    host_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Wait for a native host elicitation response and map it to cards."""
    form = build_host_form(request)
    interaction_id = str(request.get("interaction_id") or uuid.uuid4().hex[:12])
    timeout = int(request.get("timeout_seconds") or 0)
    fallback = str(request.get("fallback") or "auto").strip().lower()
    if fallback not in FALLBACK_MODES:
        raise AskUserError(
            "ASK_USER_FALLBACK_INVALID",
            "fallback must be one of: auto, agent, fail",
        )
    resolution = resolve_host_question_transport(host_context)
    pending_decision = (
        ""
        if fallback == "fail"
        else _pending_decision(request, form, interaction_id)
    )
    if fallback == "agent":
        return _agent_handoff_result(
            request,
            form,
            interaction_id,
            host_context,
            resolution,
            forced_agent=True,
            decision_pending=bool(pending_decision),
        )
    try:
        if elicitor is None:
            raise AskUserError(
                "ASK_USER_HOST_UNSUPPORTED",
                "No host elicitation transport is available",
            )
        response = elicitor(
            form["message"],
            form["requestedSchema"],
            timeout,
        )
    except AskUserError as exc:
        if exc.code != "ASK_USER_HOST_UNSUPPORTED" or fallback == "fail":
            raise
        return _agent_handoff_result(
            request,
            form,
            interaction_id,
            host_context,
            resolution,
            decision_pending=bool(pending_decision),
        )
    action = str(response.get("action") or "cancel")
    if action == "decline":
        outcome = "rejected"
        mapped = []
        by_card = {}
    elif action == "cancel":
        outcome = "cancelled"
        mapped = []
        by_card = {}
    elif action == "accept":
        content = response.get("content")
        if not isinstance(content, dict):
            raise AskUserError(
                "ASK_USER_HOST_RESPONSE_INVALID",
                "Accepted elicitation response has no content object",
            )
        outcome = "completed"
        mapped, by_card = _map_host_content(
            content,
            form["questions"],
            form["metadata"],
        )
    else:
        raise AskUserError(
            "ASK_USER_HOST_RESPONSE_INVALID",
            f"Unknown elicitation action: {action}",
        )
    result = {
        "status": "PASS",
        "outcome": outcome,
        "interaction_id": interaction_id,
        "panel": {
            "tool": "host-elicitation",
            "transport": "mcp-elicitation",
            "native_panel_opened": True,
            "host_tool": "elicitation/create",
            "host": _host_identity(host_context),
            "capability": resolution.get("capability") or "",
            "capability_keys": list(resolution.get("capability_keys") or []),
            "field_count": len(form["requestedSchema"]["properties"]),
        },
        "answers": mapped,
        "answers_by_card_id": by_card,
        "decision_pending": bool(pending_decision),
    }
    state_dir = request.get("state_dir")
    if state_dir:
        result_path = (
            Path(state_dir).resolve()
            / "ask_user_results"
            / f"{interaction_id}.json"
        )
        _atomic_json(result_path, result)
        result["result_path"] = str(result_path)
    return result
