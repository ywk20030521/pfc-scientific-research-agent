"""Static preflight checks for PFC case configurations.

These checks run at ``run prepare`` time and never execute PFC.  They catch
the two most expensive failure modes observed in practice:

1. Invalid PFC command keywords (e.g. ``xvelocity`` instead of
   ``velocity-x``) that previously only surfaced deep in a failed run's
   ``metadata/result.json``.
2. Impossible timestep budgets (a tiny timestep with a large target time)
   that previously turned a run into a multi-hour, uninterruptible hang.
"""
from __future__ import annotations

import re
from typing import Any

from .common import HeadlessError


# Attribute keywords accepted by ``ball attribute`` / ``wall attribute``.
# PFC uses hyphenated component names; the v-name aliases (xvelocity etc.)
# are NOT valid and are a common authoring mistake.
_BALL_ATTRIBUTE_TOKENS = {
    "acceleration", "acceleration-x", "acceleration-y", "acceleration-z",
    "density", "displacement", "displacement-x", "displacement-y", "displacement-z",
    "damp", "euler", "euler-x", "euler-y", "euler-z",
    "force-applied", "force-applied-x", "force-applied-y", "force-applied-z",
    "force-contact", "force-contact-x", "force-contact-y", "force-contact-z",
    "fragment", "moment-applied", "moment-applied-x", "moment-applied-y",
    "moment-applied-z", "moment-contact", "moment-contact-x", "moment-contact-y",
    "moment-contact-z", "position", "position-x", "position-y", "position-z",
    "radius", "spin", "spin-x", "spin-y", "spin-z",
    "velocity", "velocity-x", "velocity-y", "velocity-z",
    "xvelocity", "yvelocity", "zvelocity",  # tracked below as invalid aliases
}
_INVALID_ATTRIBUTE_ALIASES = {
    "xvelocity": "velocity-x", "yvelocity": "velocity-y", "zvelocity": "velocity-z",
    "xforce": "force-applied-x", "yforce": "force-applied-y", "zforce": "force-applied-z",
}

_SOLVE_TIME_RE = re.compile(r"^\s*model\s+solve\s+time\s+([0-9.eE+-]+)", re.I)
_SOLVE_CYCLES_RE = re.compile(r"^\s*model\s+solve\s+cycles\s+([0-9]+)", re.I)

_PIECE_CREATE_RE = re.compile(
    r"^\s*(?:ball\s+(?:generate|distribute)|clump\s+(?:generate|distribute)|"
    r"wall\s+(?:generate|import)|rblock)\b",
    re.I,
)
_WALL_CREATE_RE = re.compile(r"^\s*wall\s+(?:generate|import)\b", re.I)
_MODEL_CLEAN_RE = re.compile(r"^\s*model\s+clean\s*$", re.I)
_BOND_METHOD_RE = re.compile(r"^\s*contact\s+method\s+bond\b", re.I)


def _semantic_lint(
    commands: list[str],
    setup: list[Any],
    errors: list[str],
    warnings: list[str],
    *,
    allow_lazy_contact_bond: bool = False,
) -> None:
    """General PFC command-semantics invariants (never executed in PFC).

    These rules are physics/parser invariants from the official PFC 9 manual,
    not specific to any experiment type or recipe:

    1. Non-ordered ``ball generate`` (no ``cubic``/``hexagonal`` keyword) must
       specify a target ``number``; ``tries`` alone is rejected by PFC at parse.
    2. ``proximity`` is a CMAT-level detection-distance keyword, never a contact
       model property inside the ``property ...`` list. Putting it after
       ``property`` leaves detection distance ineffective or ambiguous.
    3. ``contact method bond`` with a positive ``gap`` relies on proximity-based
       contact pre-detection. If pieces/walls inside the bond range were created
       AFTER the last ``model clean``, contacts were never scanned for those
       pieces and bonding silently installs on 0 contacts. The same applies to
       non-overlapping random packing even at gap=0 (explicit escape hatch:
       ``config['allow_lazy_contact_bond']=True``).
    """
    for index, command in enumerate(commands):
        for line in str(command).splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith((";", "#")):
                continue
            low = stripped.lower()
            head = re.split(r"\brange\b", low, maxsplit=1)[0]

            # 1) ball generate number requirement
            if re.match(r"^ball\s+generate\b", head):
                if "cubic" not in head and "hexagonal" not in head:
                    if not re.search(r"\bnumber\s+\S+", head):
                        errors.append(
                            f"BALL_GENERATE_NUMBER_MISSING: command {index} uses "
                            "'ball generate' without 'cubic'/'hexagonal' but omits "
                            f"target 'number' (PFC rejects it at parse time): {stripped!r}"
                        )

            # 2) proximity must not sit inside the property argument list
            if re.match(r"^contact\s+cmat\b", low):
                if re.match(r"^contact\s+cmat\s+(?:mechanical\s+|thermal\s+)?proximity\b", low):
                    continue
                prop_match = re.search(r"\bproperty\b", low)
                if prop_match:
                    after_prop = low[prop_match.end():]
                    after_prop = re.split(r"\b(?:range|method)\b", after_prop, maxsplit=1)[0]
                    if re.search(r"(?:^|\s)proximity(?:\s|$)", after_prop):
                        errors.append(
                            f"CMAT_PROXIMITY_MISPLACED: command {index} places 'proximity' "
                            "inside/after the 'property' keyword list; proximity is a CMAT "
                            "detection keyword (put it before 'property', or use a separate "
                            "'contact cmat proximity <value>' command): "
                            f"{stripped!r}"
                        )

    # 3) contact detection must follow piece/wall creation before bonding
    setup_lines: list[str] = []
    for block in setup or []:
        for raw in str(block).splitlines():
            s = raw.strip()
            if s and not s.startswith((";", "#")):
                setup_lines.append(s)
    last_clean = -1
    last_ball_create = -1
    last_wall_create = -1
    has_nonoverlap_generate = False
    for idx, line in enumerate(setup_lines):
        low = line.lower()
        if _MODEL_CLEAN_RE.match(line):
            last_clean = idx
            continue
        if _WALL_CREATE_RE.match(line):
            last_wall_create = idx
        elif _PIECE_CREATE_RE.match(line):
            last_ball_create = idx
            if low.startswith("ball generate"):
                head = re.split(r"\brange\b", low, maxsplit=1)[0]
                if "cubic" not in head and "hexagonal" not in head:
                    has_nonoverlap_generate = True
            continue
        if _BOND_METHOD_RE.match(line) and not allow_lazy_contact_bond:
            after_range = re.split(r"\brange\b", low, maxsplit=1)
            range_text = after_range[1] if len(after_range) == 2 else ""
            only_ball_ball = ("ball-ball" in range_text) and not any(
                tok in range_text for tok in ("ball-facet", "facet", "wall")
            )
            scope_create = (
                last_ball_create
                if only_ball_ball
                else max(last_ball_create, last_wall_create)
            )
            gap_match = re.search(r"\bgap\s+([0-9.eE+-]+)", low)
            positive_gap = bool(gap_match and float(gap_match.group(1)) > 0)
            needs_detection = positive_gap or has_nonoverlap_generate
            if needs_detection and scope_create >= 0 and last_clean < scope_create:
                errors.append(
                    f"BOND_WITHOUT_CONTACT_DETECTION: '{line}' runs after the latest "
                    "piece/wall creation in its bond range without a subsequent "
                    "'model clean'. Proximity-based contact detection only runs "
                    "lazily during cycles or immediately via model clean, so "
                    "gap/proximity bonding here can silently bond 0 contacts. "
                    "Create all balls and walls first, then 'model clean', then bond."
                )
            elif not positive_gap and scope_create >= 0 and last_clean < scope_create:
                warnings.append(
                    f"Bond command '{line}' runs before forced contact detection after "
                    "latest geometry/wall creation; verify intended bonded contacts form."
                )



def preflight_config(config: dict[str, Any]) -> dict[str, Any]:
    """Return a report with ``warnings`` and raise on hard errors."""
    errors: list[str] = []
    warnings: list[str] = []
    commands: list[str] = []
    for key in ("setup", "post_solve"):
        commands.extend(str(c) for c in (config.get(key) or []))
    solve_value = config.get("solve")
    if isinstance(solve_value, list):
        solve = "\n".join(str(item) for item in solve_value).strip()
    else:
        solve = str(solve_value or "").strip()
    if solve:
        commands.append(solve)
    save = str(config.get("save") or "").strip()
    if save:
        commands.append(save)

    if (
        not (config.get("setup") or [])
        and not bool(config.get("restore_initial", False))
        and not bool(config.get("allow_empty_model", False))
    ):
        errors.append(
            "MODEL_BUILD_SOURCE_MISSING: provide setup commands, "
            "restore_initial, or an explicit allow_empty_model"
        )
    if not solve and not bool(config.get("allow_no_solve", False)):
        errors.append(
            "MODEL_SOLVE_MISSING: a formal Run requires a solve command"
        )
    for command in solve.splitlines():
        match = re.match(
            r"^\s*model\s+solve\s+(?:time|cycles)\s+([0-9.eE+-]+)\s*$",
            command,
            re.I,
        )
        if not match:
            continue
        try:
            target = float(match.group(1))
        except ValueError:
            continue
        if target <= 0:
            errors.append("MODEL_SOLVE_TARGET_NOT_POSITIVE")
            break

    for index, command in enumerate(commands):
        # Invalid attribute aliases
        match = re.match(
            r"^\s*(?:ball|wall)\s+attribute\s+(.+)$", command, re.I
        )
        if match:
            tokens = re.split(r"\s+", match.group(1).strip())
            for token in tokens:
                alias = _INVALID_ATTRIBUTE_ALIASES.get(token.lower())
                if alias:
                    errors.append(
                        f"Command {index}: invalid attribute keyword '{token}' "
                        f"(use '{alias}') in: {command!r}"
                    )
        # Unknown ball/wall attribute tokens (warn only; PFC evolves)
        if match:
            # Only inspect tokens before a PFC `range` selector.
            attr_part = re.split(r"\s+range\s+", match.group(1).strip(), maxsplit=1, flags=re.I)[0]
            tokens = re.split(r"\s+", attr_part.strip())
            for token in tokens:
                if re.fullmatch(r"[a-z-]+", token.lower()) and token.lower() not in _BALL_ATTRIBUTE_TOKENS:
                    warnings.append(
                        f"Command {index}: unrecognised attribute keyword '{token}' "
                        f"in: {command!r}"
                    )

    # Timestep budget estimation (informational; cannot know timestep here)
    time_match = _SOLVE_TIME_RE.match(solve) if solve else None
    cycles_match = _SOLVE_CYCLES_RE.match(solve) if solve else None
    budget: dict[str, Any] = {"available": False}
    if solve:
        budget = {
            "available": True,
            "mode": "time" if time_match else ("cycles" if cycles_match else "other"),
            "target_time": float(time_match.group(1)) if time_match else None,
            "target_cycles": int(cycles_match.group(1)) if cycles_match else None,
            "segmented": bool(
                int(config.get("solve_segment_cycles", 5000) or 0)
            ),
        }
        if time_match and not budget["segmented"]:
            warnings.append(
                "Long 'model solve time' is not segmented. Set "
                "solve_segment_cycles (e.g. 500) to keep the bridge "
                "responsive and tasks interruptible."
            )

    # Bond stiffness: ``method deformability`` sets the *linear* contact
    # stiffness only.  A parallel-bond model that never sets pb_kn/pb_ks (or
    # uses pb_deformability) silently installs zero-stiffness bonds, which
    # still passes every topology check and produces a friction-only specimen.
    joined = "\n".join(commands)
    if re.search(r"\b(linearpbond|pbond|parallelbond)\b", joined, re.I):
        if not re.search(r"\bpb_deformability\b", joined, re.I) and not re.search(
            r"\bpb_kn\b", joined, re.I
        ):
            errors.append(
                "BOND_STIFFNESS_NOT_SET: the parallel-bond model is requested "
                "but no 'pb_kn' is set. 'method deformability' sets only the "
                "linear stiffness; use 'pb_deformability' or explicit "
                "pb_kn/pb_ks."
            )

    _semantic_lint(
        commands,
        list(config.get("setup") or []),
        errors,
        warnings,
        allow_lazy_contact_bond=bool(config.get("allow_lazy_contact_bond", False)),
    )

    if errors:
        raise HeadlessError("PFC command preflight failed:\n  - " + "\n  - ".join(errors))

    return {
        "status": "PASS" if not warnings else "PASS_WITH_WARNINGS",
        "checked_commands": len(commands),
        "errors": errors,
        "warnings": warnings,
        "timestep_budget": budget,
    }
