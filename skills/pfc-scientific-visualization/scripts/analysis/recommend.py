"""Turn data-supported chart candidates into a user-facing selection plan.

The chart intelligence engine answers "what can this real data support".  This
module turns that answer into grouped recommendations and ready-to-ask
multiple-choice questions, so the final chart list is a user decision instead of
an Agent decision.  Nothing here may invent a chart: every recommendation comes
from an existing candidate whose data gates already passed.
"""
from __future__ import annotations

from typing import Any

MAX_OPTIONS_PER_QUESTION = 4
MAX_QUESTIONS_PER_PANEL = 3

GROUP_TITLES: dict[str, tuple[str, str]] = {
    "mechanical_response_path": (
        "力学响应",
        "应力、应变或线载荷构成的加载路径。",
    ),
    "pfc2d_mechanical_response_path": (
        "PFC2D 力学响应",
        "二维线载荷与应变构成的加载路径。",
    ),
    "temporal_trend": ("时间历程", "随机械时间变化的响应曲线。"),
    "temporal_coevolution": ("时序耦合", "位移与裂纹等要素随时间的共同演化。"),
    "distribution": ("分布统计", "位移等量的分布直方图。"),
    "direction_distribution": ("方向分布", "裂纹或颗粒取向的方向统计。"),
    "spatial_distribution": ("空间分布", "空间网格上的颗粒密度与应变分布。"),
    "multivariate_association": ("多变量关联", "多个通道之间的相关性。"),
    "multi_case_comparison": ("多工况对比", "多个 Case 之间的指标对比。"),
}
DEFAULT_GROUP = ("其他", "设计上受支持但未归类的图表。")


def _group_label(goal: str) -> tuple[str, str]:
    return GROUP_TITLES.get(goal, DEFAULT_GROUP)


def _evidence(chart: dict[str, Any]) -> str:
    quality = chart.get("data_quality") or {}
    channels = [str(item) for item in chart.get("source_variables") or []]
    parts = []
    if channels:
        parts.append("数据通道：%s" % "、".join(channels))
    finite = quality.get("finite_count")
    if finite:
        parts.append("有效点 %s" % finite)
    unit = chart.get("unit")
    if unit:
        parts.append("单位 %s" % unit)
    return "；".join(parts) if parts else "由已采集通道直接推导。"


def _entry(chart: dict[str, Any]) -> dict[str, Any]:
    goal = str(chart.get("analysis_goal") or "")
    title, _ = _group_label(goal)
    decision = chart.get("decision") or {}
    priority = chart.get("publication_priority")
    return {
        "chart_id": str(chart["chart_id"]),
        "title": str(chart.get("title") or chart["chart_id"]),
        "chart_type": chart.get("chart_type"),
        "group": goal or "other",
        "group_title": title,
        "source_channels": [str(item) for item in chart.get("source_variables") or []],
        "unit": chart.get("unit"),
        "evidence": _evidence(chart),
        "recommended": priority in ("HIGH", "MEDIUM"),
        "priority": priority,
        "score": decision.get("score"),
        "alternative_types": [
            str(item.get("type"))
            for item in decision.get("alternatives") or []
            if isinstance(item, dict) and item.get("type")
        ],
    }


def _unsupported(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "chart_id": str(item.get("chart_id") or item.get("id") or ""),
        "chart_type": item.get("chart_type"),
        "status": item.get("status"),
        "reason": item.get("omission_reason") or item.get("reason"),
        "source_channels": [str(value) for value in item.get("source_variables") or []],
    }


def _unique_label(title: str, used: set[str], sequence: int) -> str:
    label = title
    if label in used:
        label = "%s（%d）" % (title, sequence)
    while label in used:
        sequence += 1
        label = "%s（%d）" % (title, sequence)
    used.add(label)
    return label


def _balanced_chunks(items: list[dict[str, Any]], max_size: int) -> list[list[dict[str, Any]]]:
    """Split into 2..max_size chunks so no card ends up with a single option."""
    total = len(items)
    if total == 0:
        return []
    count = max(1, (total + max_size - 1) // max_size)
    base, extra = divmod(total, count)
    chunks = []
    index = 0
    for position in range(count):
        size = base + (1 if position < extra else 0)
        chunks.append(items[index : index + size])
        index += size
    return chunks


def _question_panels(
    entries: list[dict[str, Any]],
    *,
    max_options: int,
    max_questions: int,
) -> list[dict[str, Any]]:
    if not entries:
        return []
    used_labels: set[str] = set()
    sequence = 0
    if len(entries) == 1:
        entry = entries[0]
        sequence += 1
        label = _unique_label(entry["title"], used_labels, sequence)
        entry["option_label"] = label
        questions = [
            {
                "header": "可视化图表",
                "question": (
                    "本次真实数据只支持 1 张图（%s）。是否把它放进可视化界面？"
                    % entry["title"]
                ),
                "multiSelect": False,
                "options": [
                    {
                        "label": label,
                        "description": "%s｜%s（包含）"
                        % (entry["group_title"], entry["evidence"]),
                    },
                    {
                        "label": "不包含",
                        "description": "本次可视化界面不放任何图表。",
                    },
                ],
            }
        ]
    else:
        ordered: list[dict[str, Any]] = []
        for group_id in dict.fromkeys(entry["group"] for entry in entries):
            ordered.extend(
                entry for entry in entries if entry["group"] == group_id
            )
        questions = []
        chunks = _balanced_chunks(ordered, max_options)
        for position, chunk in enumerate(chunks, start=1):
            categories: list[str] = []
            options = []
            for entry in chunk:
                sequence += 1
                label = _unique_label(entry["title"], used_labels, sequence)
                entry["option_label"] = label
                if entry["group_title"] not in categories:
                    categories.append(entry["group_title"])
                description = "%s｜%s" % (entry["group_title"], entry["evidence"])
                if entry["recommended"]:
                    description = "%s（推荐）" % description
                options.append({"label": label, "description": description})
            questions.append(
                {
                    "header": "可视化图表",
                    "question": (
                        "本次真实数据支持 %d 张图（%s）。第 %d/%d 组，"
                        "请选择要出现在可视化界面上的图，可多选："
                        % (
                            len(entries),
                            "、".join(categories),
                            position,
                            len(chunks),
                        )
                    ),
                    "multiSelect": True,
                    "options": options,
                }
            )
    panels = []
    for start in range(0, len(questions), max_questions):
        panels.append(
            {
                "panel_id": "chart-selection-%d" % (start // max_questions + 1),
                "questions": questions[start : start + max_questions],
            }
        )
    return panels


def build_chart_plan(
    decisions: dict[str, Any],
    *,
    max_options: int = MAX_OPTIONS_PER_QUESTION,
    max_questions: int = MAX_QUESTIONS_PER_PANEL,
) -> dict[str, Any]:
    """Build the recommendation plan and the user-decision cards for it."""
    entries = [_entry(chart) for chart in decisions.get("charts") or []]
    groups: list[dict[str, Any]] = []
    index: dict[str, dict[str, Any]] = {}
    for entry in entries:
        group = index.get(entry["group"])
        if group is None:
            title, rationale = _group_label(entry["group"])
            group = {
                "group_id": entry["group"],
                "title": title,
                "rationale": rationale,
                "charts": [],
            }
            index[entry["group"]] = group
            groups.append(group)
        group["charts"].append(entry)
    panels = _question_panels(
        entries,
        max_options=max_options,
        max_questions=max_questions,
    )
    supported = bool(entries)
    return {
        "schema_version": "1.0.0",
        "status": "READY_FOR_USER_SELECTION" if supported else "NO_SUPPORTED_CHART",
        "chart_count": len(entries),
        "groups": groups,
        "unsupported": [
            _unsupported(item) for item in decisions.get("rejected") or []
        ],
        "question_panels": panels,
        "recommended_default": [
            entry["chart_id"] for entry in entries if entry["recommended"]
        ],
        "selection_contract": {
            "decides": "which charts appear in the viewer",
            "agent_may_not_choose": True,
            "answer_format": (
                "JSON array of chart_id values, recorded as a CONFIRMED decision "
                "through workflow_decide before sv_analyze accepts it"
            ),
            "deselected_charts": "recorded as NOT_SELECTED with a reason",
            "unsupported_charts": "recorded from the data gates, never invented",
        },
    }
