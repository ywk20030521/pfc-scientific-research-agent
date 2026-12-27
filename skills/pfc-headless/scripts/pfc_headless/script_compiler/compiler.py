"""Compile host experiment program specifications into FISH/Python bundles."""
from __future__ import annotations

import json
import math
import re
from typing import Any, Callable, Iterable

from .spec import (
    _FISH_NAME_RE,
    PROGRAM_SPEC_SCHEMA, COMPILER_VERSION, SCRIPT_BUNDLE_VERSION, ProgramCompileError,
    _canonical_sha256, _text_sha256, _clean_str, _num, _int, _fmt, _vec,
    _quote_name, _substitute, _iter_numeric_leaves,
)
from .manual import DEFAULT_ENGINE_VERSION, plan_manual_queries, _verify_manual

def is_program_spec(value: Any) -> bool:
    """Return True when a build spec is an script_bundle program_spec program, not a legacy recipe."""
    if not isinstance(value, dict):
        return False
    if value.get("schema") == PROGRAM_SPEC_SCHEMA or "program_spec_version" in value:
        return True
    # A spec carrying an explicit stages program is a program_spec transcription request.
    return "stages" in value and "recipe_id" not in value


def _op_model_init(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    dim = int(program_spec["dimension"])
    domain = stage.get("domain")
    if domain is None:
        raise ProgramCompileError(
            "SPEC_FIELD_MISSING",
            "model_init stage requires explicit 'domain' extent list; host must design geometry bounds",
        )
    expected = 4 if dim == 2 else 6
    domain = [_num(v, "domain") for v in domain] if isinstance(domain, list) else []
    if len(domain) != expected:
        raise ProgramCompileError("SPEC_FIELD_INVALID", f"model_init.domain needs {expected} values")
    seed = _int(stage.get("seed", program_spec.get("seed")), "seed", minimum=0)
    large_strain = stage.get("large_strain", True)
    if not isinstance(large_strain, bool):
        raise ProgramCompileError("SPEC_FIELD_INVALID", "large_strain must be boolean")
    return "setup", [
        "model new",
        "model domain extent " + " ".join(_fmt(v) for v in domain),
        "model random %d" % seed,
        "model large-strain " + ("on" if large_strain else "off"),
    ]


def _op_cmat(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    model = _clean_str(stage.get("model"), "cmat.model")
    scope = str(stage.get("scope", "default")).lower()
    props = dict(stage.get("properties") or {})
    if "proximity" in props:
        raise ProgramCompileError(
            "SPEC_CMAT_PROXIMITY_MISPLACED",
            "proximity is a CMAT-level detection keyword, not a model property; "
            "pass cmat.proximity (top-level field of the cmat stage) instead of properties.proximity",
        )
    tokens = ["contact cmat"]
    if scope == "add":
        tokens.append("add")
        if stage.get("slot") is not None:
            tokens.append(str(_int(stage["slot"], "cmat.slot", minimum=1)))
    elif scope == "default":
        tokens.append("default")
        if stage.get("type_filter"):
            tokens.extend(["type", _clean_str(stage["type_filter"], "type_filter")])
    else:
        raise ProgramCompileError("SPEC_FIELD_INVALID", "cmat.scope must be 'default' or 'add'")

    tokens.extend(["model", model])
    if stage.get("method") is not None:
        method = _clean_str(stage["method"], "cmat.method")
        tokens.extend(["method", method])
        for arg in stage.get("method_args") or []:
            tokens.append(_fmt(arg) if isinstance(arg, (int, float)) and not isinstance(arg, bool) else str(arg))
    if stage.get("proximity") is not None:
        tokens.extend(["proximity", _fmt(_num(stage["proximity"], "cmat.proximity"))])
    for key, value in props.items():
        tokens.extend(["property", str(key), _fmt(_num(value, f"properties.{key}"))])

    if scope == "add":
        range_str = _clean_str(stage.get("range"), "cmat.range (mandatory for cmat add)")
        # Official PFC 9 rule: range token is mandatory and must be specified LAST.
        tokens.extend(["range", range_str])
    return "setup", [" ".join(tokens)]


def _op_ball_packing(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    dim = int(program_spec["dimension"])
    mode = str(stage.get("mode") or "").lower()
    box = stage.get("box")
    if not isinstance(box, list) or len(box) != (4 if dim == 2 else 6):
        raise ProgramCompileError(
            "SPEC_FIELD_INVALID",
            f"ball_packing.box must be a list of {4 if dim == 2 else 6} numbers",
        )
    box_tokens = " ".join(_fmt(_num(v, "box")) for v in box)
    has_single = stage.get("radius_m") is not None
    has_range = stage.get("radius_range_m") is not None
    if has_single == has_range and not stage.get("bins"):
        raise ProgramCompileError(
            "SPEC_PACKING_RADIUS_INVALID",
            "ball_packing requires exactly one of radius_m or radius_range_m",
        )
    if mode == "distribute":
        tokens = ["ball distribute"]
        if stage.get("bins"):
            bins = stage["bins"]
            tokens.extend(["number-bins", str(_int(len(bins), "bins", minimum=1))])
            for idx, item in enumerate(bins, start=1):
                rr = item.get("radius_range_m")
                if not isinstance(rr, list) or len(rr) != 2:
                    raise ProgramCompileError("SPEC_FIELD_INVALID", f"bins[{idx}] needs radius_range_m [lo,hi]")
                tokens.extend([
                    "bin", str(idx), "radius",
                    _fmt(_num(rr[0], "rlo")), _fmt(_num(rr[1], "rhi")),
                    "volume-fraction", _fmt(_num(item.get("volume_fraction"), "vf")),
                ])
        elif has_range:
            rr = stage["radius_range_m"]
            tokens.extend(["radius", _fmt(_num(rr[0], "rlo")), _fmt(_num(rr[1], "rhi"))])
        else:
            r = _fmt(_num(stage["radius_m"], "radius_m"))
            tokens.extend(["radius", r])
        if stage.get("porosity") is None:
            raise ProgramCompileError("SPEC_FIELD_MISSING", "ball_packing mode 'distribute' requires explicit porosity")
        tokens.extend(["porosity", _fmt(_num(stage["porosity"], "porosity"))])
        tokens.extend(["box", box_tokens])
        return "setup", [" ".join(tokens)]

    if mode not in {"cubic", "hexagonal", "random"}:
        raise ProgramCompileError(
            "SPEC_FIELD_INVALID",
            "ball_packing.mode must be cubic | hexagonal | random | distribute",
        )
    tokens = ["ball generate"]
    if has_range:
        rr = stage["radius_range_m"]
        rlo, rhi = _num(rr[0], "rlo"), _num(rr[1], "rhi")
        if mode == "cubic" and not math.isclose(rlo, rhi, rel_tol=1e-12):
            raise ProgramCompileError(
                "SPEC_PACKING_RADIUS_CONFLICT",
                "official ball generate cubic uses only fradlow for spacing and radius; host must choose a single radius_m or non-cubic mode",
            )
        tokens.extend(["radius", _fmt(rlo), _fmt(rhi)])
    else:
        tokens.extend(["radius", _fmt(_num(stage["radius_m"], "radius_m"))])
    if mode == "cubic":
        tokens.append("cubic")
    elif mode == "hexagonal":
        tokens.append("hexagonal")
    if mode == "random" and stage.get("number") is None:
        raise ProgramCompileError(
            "SPEC_BALL_NUMBER_REQUIRED",
            "ball_packing mode random (ball generate without cubic/hexagonal) requires "
            "explicit positive integer number; PFC 9 rejects omitted target ball count "
            "because tries only bounds attempts",
        )
    if stage.get("number") is not None:
        tokens.extend(["number", str(_int(stage["number"], "number", minimum=1))])
    if stage.get("tries") is not None:
        tokens.extend(["tries", str(_int(stage["tries"], "tries", minimum=1))])
    tokens.extend(["box", box_tokens])
    if stage.get("range"):
        tokens.extend(["range", _clean_str(stage["range"], "range")])
    return "setup", [" ".join(tokens)]


def _op_ball_clip(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    if stage.get("range"):
        range_expr = _clean_str(stage["range"], "ball_clip.range")
    elif stage.get("cylinder"):
        cyl = stage["cylinder"]
        e1, e2 = cyl.get("end1"), cyl.get("end2")
        if not e1 or not e2:
            raise ProgramCompileError("SPEC_FIELD_INVALID", "ball_clip.cylinder needs end1 and end2")
        r = _num(cyl.get("radius_m"), "cylinder.radius_m")
        range_expr = "cylinder end-1 %s end-2 %s radius %s not" % (
            _vec(e1, "end1"), _vec(e2, "end2"), _fmt(r)
        )
    else:
        raise ProgramCompileError("SPEC_FIELD_MISSING", "ball_clip requires range or cylinder")
    return "setup", ["ball delete range " + range_expr]


def _op_ball_attributes(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    tokens = ["ball attribute"]
    if stage.get("density_kg_m3") is not None:
        tokens.extend(["density", _fmt(_num(stage["density_kg_m3"], "density_kg_m3"))])
    if stage.get("damping") is not None:
        tokens.extend(["damp", _fmt(_num(stage["damping"], "damping"))])
    for key, value in (stage.get("properties") or {}).items():
        tokens.extend([str(key), _fmt(_num(value, f"properties.{key}"))])
    if len(tokens) == 2:
        raise ProgramCompileError("SPEC_FIELD_MISSING", "ball_attributes requires density_kg_m3/damping/properties")
    if stage.get("range"):
        tokens.extend(["range", _clean_str(stage["range"], "range")])
    return "setup", [" ".join(tokens)]


def _op_wall_platen(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    dim = int(program_spec["dimension"])
    name = _quote_name(_clean_str(stage.get("name"), "wall_platen.name"))
    shape = str(stage.get("shape", "polygon")).lower()
    if shape == "plane":
        if dim != 2 or not stage.get("position"):
            raise ProgramCompileError("SPEC_FIELD_INVALID", "plane wall requires PFC2D position")
        dip = _num(stage.get("dip", 0), "dip")
        return "setup", [
            "wall generate name %s plane position %s dip %s"
            % (name, _vec(stage["position"], "position", 2), _fmt(dip))
        ]
    if shape != "polygon" or not stage.get("points"):
        raise ProgramCompileError("SPEC_FIELD_INVALID", "wall_platen requires polygon points or plane position")
    pts = []
    for idx, pt in enumerate(stage["points"]):
        pts.append(_vec(pt, f"points[{idx}]", 3 if dim == 3 else 2))
    cmd = "wall generate name %s polygon %s make-planar" % (name, " ".join(pts))
    return "setup", [cmd]


def _op_contact_apply(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    return "setup", ["contact cmat apply"]


def _op_bond(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    gap = _num(stage.get("gap_m", 0.0), "gap_m")
    range_str = _clean_str(stage.get("range", "contact type 'ball-ball'"), "range")
    out: list[str] = []
    if stage.get("cmat_apply_first", True):
        out.append("contact cmat apply")
    out.append("contact method bond gap %s range %s" % (_fmt(gap), range_str))
    return "setup", out


def _op_wall_velocity(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    range_str = _clean_str(stage.get("range"), "wall_velocity.range")
    if stage.get("axis") is not None and stage.get("velocity_m_s") is not None:
        axis = str(stage["axis"]).lower()
        if axis not in {"x", "y", "z"}:
            raise ProgramCompileError("SPEC_FIELD_INVALID", "velocity axis must be x, y or z")
        v = _num(stage["velocity_m_s"], "velocity_m_s")
        return "setup", ["wall attribute velocity-%s %s range %s" % (axis, _fmt(v), range_str)]
    if stage.get("vector") is not None:
        dim = int(program_spec["dimension"])
        return "setup", [
            "wall attribute velocity %s range %s" % (_vec(stage["vector"], "vector", dim), range_str)
        ]
    raise ProgramCompileError("SPEC_FIELD_MISSING", "wall_velocity requires axis+velocity_m_s or vector")


def _op_wall_servo(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    range_str = _clean_str(stage.get("range"), "wall_servo.range")
    activate = stage.get("activate", True)
    if not isinstance(activate, bool):
        raise ProgramCompileError("SPEC_FIELD_INVALID", "wall_servo.activate must be boolean")
    tokens = ["wall servo"]
    if stage.get("force") is not None:
        tokens.extend(["force", _vec(stage["force"], "force")])
    for comp in ("x", "y", "z"):
        val = (stage.get("force_components") or {}).get(comp)
        if val is not None:
            tokens.extend(["force-%s" % comp, _fmt(_num(val, f"force_components.{comp}"))])
    if stage.get("gain_factor") is not None:
        tokens.extend(["gain-factor", _fmt(_num(stage["gain_factor"], "gain_factor"))])
    if stage.get("gain_update") is not None:
        tokens.extend(["gain-update", str(_int(stage["gain_update"], "gain_update", minimum=1))])
    if stage.get("velocity_max_m_s") is not None:
        tokens.extend(["velocity-max", _fmt(_num(stage["velocity_max_m_s"], "velocity_max_m_s"))])
    tokens.extend(["activate", "on" if activate else "off"])
    tokens.extend(["range", range_str])
    out = [" ".join(tokens)]
    if not activate and stage.get("stop_velocity_on_off", False):
        dim = int(program_spec["dimension"])
        zero = "(0,0)" if dim == 2 else "(0,0,0)"
        out.append("wall attribute velocity %s range %s" % (zero, range_str))
    return "setup", out


def _op_cycles(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    n = _int(stage.get("n"), "cycles.n", minimum=1)
    return "setup", ["cycle %d" % n]


def _compile_solve_commands(stage: dict[str, Any]) -> list[str]:
    if stage.get("commands"):
        cmds = stage["commands"]
        if not isinstance(cmds, list) or not all(isinstance(c, str) and c.strip() for c in cmds):
            raise ProgramCompileError("SPEC_FIELD_INVALID", "solve.commands must be a non-empty string list")
        return [c.strip() for c in cmds]
    kinds = [k for k in ("time_s", "cycles") if stage.get(k) is not None]
    if len(kinds) != 1:
        raise ProgramCompileError(
            "SPEC_FIELD_MISSING", "solve stage requires exactly one of time_s, cycles, or commands"
        )
    if "time_s" in kinds:
        t = _num(stage["time_s"], "time_s")
        if t <= 0:
            raise ProgramCompileError("SPEC_FIELD_INVALID", "solve.time_s must be positive")
        return ["model solve time %s" % _fmt(t)]
    return ["model solve cycles %d" % _int(stage["cycles"], "cycles", minimum=1)]


def _op_solve(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    return "solve", _compile_solve_commands(stage)


def _op_pfc_commands(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    cmds = stage.get("commands")
    if not isinstance(cmds, list) or not cmds:
        raise ProgramCompileError("SPEC_FIELD_MISSING", "pfc_commands.commands must be a non-empty list")
    out = []
    for i, item in enumerate(cmds):
        cmd = _clean_str(item, f"pfc_commands[{i}]")
        out.append(cmd)
    return "setup", out


def _op_fish_function(stage: dict[str, Any], program_spec: dict[str, Any]) -> tuple[str, list[str]]:
    name = _clean_str(stage.get("name"), "fish_function.name")
    if not _FISH_NAME_RE.match(name):
        raise ProgramCompileError("SPEC_FIELD_INVALID", "invalid FISH function name: %r" % name)
    args = [_clean_str(a, "arg") for a in (stage.get("args") or [])]
    signature = "%s(%s)" % (name, ", ".join(args)) if args else name
    body = stage.get("body")
    lines = body.splitlines() if isinstance(body, str) else body
    if not isinstance(lines, list) or not any(str(l).strip() for l in lines):
        raise ProgramCompileError("SPEC_FIELD_MISSING", "fish_function.body must contain FISH code lines")
    block_lines = ["fish define %s" % signature]
    for line in lines:
        text = str(line).rstrip()
        block_lines.append(("  " + text) if text.strip() else "")
    block_lines.append("end")
    out = ["\n".join(block_lines)]
    if stage.get("invoke_command"):
        out.append(_clean_str(stage["invoke_command"], "invoke_command"))
    return "setup", out


_STAGE_HANDLERS: dict[str, Callable[[dict[str, Any], dict[str, Any]], tuple[str, list[str]]]] = {
    "model_init": _op_model_init,
    "cmat": _op_cmat,
    "ball_packing": _op_ball_packing,
    "ball_clip": _op_ball_clip,
    "ball_attributes": _op_ball_attributes,
    "wall_platen": _op_wall_platen,
    "contact_apply": _op_contact_apply,
    "bond": _op_bond,
    "wall_velocity": _op_wall_velocity,
    "wall_servo": _op_wall_servo,
    "cycles": _op_cycles,
    "solve": _op_solve,
    "pfc_commands": _op_pfc_commands,
    "fish_function": _op_fish_function,
}


def _render_python_driver(program_spec: dict[str, Any], setup_blocks: list[str], solve_commands: list[str], spec_sha: str) -> str:
    lines = [
        '"""PFC compiled experiment driver (generated; readable text artifact).',
        "",
        f"spec_sha256: {spec_sha}",
        f"compiler_version: {COMPILER_VERSION}",
        f"experiment_type: {program_spec.get('experiment_type')}",
        "",
        "Run inside the target PFC console embedded Python environment.",
        '"""',
        "from __future__ import annotations",
        "",
        "import itasca",
        "",
        "# Explicit design parameter table (verbatim from host program_spec)",
        "DESIGN_PARAMETERS = " + json.dumps(program_spec.get("parameters") or {}, ensure_ascii=False, indent=2, sort_keys=True),
        "",
        "SETUP_BLOCKS = [",
    ]
    for block in setup_blocks:
        lines.append("    " + repr(block) + ",")
    lines.append("]")
    lines.append("")
    lines.append("SOLVE_COMMANDS = [")
    for cmd in solve_commands:
        lines.append("    " + repr(cmd) + ",")
    lines.append("]")
    lines.extend([
        "",
        "",
        "def run_experiment() -> None:",
        "    for index, block in enumerate(SETUP_BLOCKS):",
        "        # Each block executes verbatim as transcribed from program_spec stages.",
        "        itasca.command(block)",
        "    for cmd in SOLVE_COMMANDS:",
        "        itasca.command(cmd)",
        "",
        "",
        "if __name__ == '__main__':",
        "    run_experiment()",
        "",
    ])
    return "\n".join(lines)


def _render_dat_script(program_spec: dict[str, Any], setup_blocks: list[str], solve_commands: list[str]) -> str:
    lines = [
        "; PFC script_bundle command/FISH data script (run via: program call '<file>')",
        "; experiment_type: %s" % program_spec.get("experiment_type"),
        "; Generated by HL script compiler %s — verbatim stage order from host program_spec" % COMPILER_VERSION,
        "",
    ]
    for idx, block in enumerate(setup_blocks):
        lines.append(f"; --- setup block {idx} ---")
        lines.append(block)
    for idx, cmd in enumerate(solve_commands):
        lines.append(f"; --- solve command {idx} ---")
        lines.append(cmd)
    lines.append("")
    return "\n".join(lines)


def compile_program_spec(
    program_spec: dict[str, Any],
    *,
    manual_docs: Any = None,
    manual_lookup: Callable[..., Any] | None = None,
    strict_manual: bool = False,
    strict_parameters: bool = False,
    _check_manual: bool = True,
) -> dict[str, Any]:
    """Transcribe a host program_spec experiment plan into PFC FISH/Python script_bundle artifacts."""
    if not isinstance(program_spec, dict):
        raise ProgramCompileError("SPEC_INPUT_TYPE", "program specification must be a dict")
    dim = program_spec.get("dimension")
    if dim not in (2, 3):
        raise ProgramCompileError("SPEC_DIMENSION_INVALID", "dimension must be 2 or 3")
    stages = program_spec.get("stages")
    if not isinstance(stages, list) or not stages:
        raise ProgramCompileError("SPEC_STAGES_MISSING", "program_spec must provide a non-empty stages list")
    seed = _int(program_spec.get("seed", 0), "seed", minimum=0)
    plan_id = str(program_spec.get("plan_id") or program_spec.get("experiment_type") or "custom_plan")
    params = program_spec.get("parameters") or {}
    if not isinstance(params, dict):
        raise ProgramCompileError("SPEC_FIELD_INVALID", "parameters must be an object")

    subst_trace: list[dict[str, Any]] = []
    resolved_stages = _substitute(stages, params, subst_trace, "stages")
    execution = _substitute(program_spec.get("execution") or {}, params, subst_trace, "execution")
    measurement = _substitute(program_spec.get("measurement") or {}, params, subst_trace, "measurement")
    if not isinstance(measurement, dict):
        raise ProgramCompileError("SPEC_FIELD_INVALID", "measurement must be an object")

    # Execute operators in exact program_spec order; handle solve boundary below.
    compiled_stages: list[tuple[int, str, dict[str, Any], str, list[str]]] = []
    for idx, stage in enumerate(resolved_stages):
        if not isinstance(stage, dict):
            raise ProgramCompileError("SPEC_STAGE_INVALID", f"stages[{idx}] must be an object")
        op = _clean_str(stage.get("op"), f"stages[{idx}].op")
        handler = _STAGE_HANDLERS.get(op)
        if handler is None:
            raise ProgramCompileError(
                "SPEC_STAGE_OP_UNKNOWN",
                f"unknown generic stage op {op!r}; note experiment_type is unrestricted, "
                "use 'pfc_commands' or 'fish_function' for arbitrary custom stages",
                {"op": op, "supported_ops": sorted(_STAGE_HANDLERS)},
            )
        kind, commands = handler(stage, {**program_spec, "dimension": dim, "seed": seed})
        compiled_stages.append((idx, op, stage, kind, commands))

    solve_indices = [item[0] for item in compiled_stages if item[3] == "solve"]
    exec_solve = execution.get("solve")
    if not solve_indices and exec_solve is None:
        raise ProgramCompileError(
            "SPEC_SOLVE_MISSING",
            "program_spec must include a solve stage or execution.solve (compiler never invents solve duration)",
        )

    final_solve_idx = solve_indices[-1] if solve_indices else None
    setup_blocks: list[str] = []
    stage_plan: list[dict[str, Any]] = []
    for idx, op, stage, kind, commands in compiled_stages:
        phase = "setup"
        if kind == "solve" and idx == final_solve_idx:
            phase = "final_solve"
        setup_blocks.extend(commands) if phase == "setup" else None
        stage_plan.append({
            "stage_index": idx,
            "op": op,
            "phase": phase,
            "command_count": len(commands),
            "block_sha256": [_text_sha256(c) for c in commands],
        })

    if final_solve_idx is not None:
        solve_commands = next(item[4] for item in compiled_stages if item[0] == final_solve_idx)
    else:
        if isinstance(exec_solve, str):
            solve_commands = [exec_solve]
        elif isinstance(exec_solve, list):
            solve_commands = list(exec_solve)
        else:
            raise ProgramCompileError("SPEC_FIELD_INVALID", "execution.solve must be string or string list")

    solve_field: Any = solve_commands[0] if len(solve_commands) == 1 else solve_commands

    # Execution / sampling settings — explicit program_spec fields with documented engineering defaults.
    seg_cycles = _int(execution.get("segment_cycles", 5000), "execution.segment_cycles", minimum=0)
    max_segments = _int(execution.get("max_segments", 10000), "execution.max_segments", minimum=1)
    sample_interval = _int(execution.get("interval_cycles", seg_cycles or 5000), "execution.interval_cycles", minimum=1)
    capture_contacts = bool(execution.get("capture_contacts", False))
    fracture_observer = bool(execution.get("fracture_observer", True))
    build_adjust_walls = bool(execution.get("build_adjust_walls", False))

    # Same bond-model detection rule as the HL capture runner.
    probe_text = " ".join(setup_blocks + solve_commands).lower()
    has_bond_model = any(tok in probe_text for tok in ("linearpbond", "pbond", "parallelbond"))
    if fracture_observer and not has_bond_model:
        raise ProgramCompileError(
            "SPEC_SAMPLING_INCOMPATIBLE",
            "fracture_observer requires a parallel-bond model in transcribed commands; "
            "set execution.fracture_observer=false for unbonded linear models",
        )

    load_axis = str(
        measurement.get("load_axis")
        or execution.get("load_axis")
        or ("z" if dim == 3 else "y")
    ).lower()
    if load_axis not in {"x", "y", "z"}:
        raise ProgramCompileError("SPEC_FIELD_INVALID", "load_axis must be x, y or z")

    # Loading provenance block (re_register / loading assessment read this).
    loading_meta: dict[str, Any] = {}
    explicit_loading = execution.get("loading") or (
        measurement if measurement.get("top_velocity_m_s") is not None else None
    )
    if isinstance(explicit_loading, dict) and explicit_loading:
        loading_meta = {
            "axis": str(explicit_loading.get("axis") or load_axis).lower(),
            "target_strain": explicit_loading.get("target_strain"),
            "duration_s": explicit_loading.get("duration_s"),
            "characteristic_length_m": explicit_loading.get("characteristic_length_m"),
            "top_velocity_m_s": explicit_loading.get("top_velocity_m_s"),
            "strain_rate_per_s": (
                float(explicit_loading["target_strain"]) / float(explicit_loading["duration_s"])
                if explicit_loading.get("target_strain") is not None and explicit_loading.get("duration_s")
                else None
            ),
        }

    config_patch: dict[str, Any] = {
        "setup": setup_blocks,
        "solve": solve_field,
        "solve_segment_cycles": seg_cycles,
        "solve_max_segments": max_segments,
        "sample_mode": "cycle",
        "sample_stride_cycles": max(sample_interval, seg_cycles) if seg_cycles > 0 else sample_interval,
        "sample_interval": max(sample_interval, seg_cycles) if seg_cycles > 0 else sample_interval,
        "capture_contacts": capture_contacts,
        "fracture_observer": fracture_observer,
        "capture_engine": "python",
        "build_adjust_walls": build_adjust_walls,
        "load_axis": load_axis,
        "top_wall_id": execution.get("top_wall_id"),
        "bottom_wall_id": execution.get("bottom_wall_id"),
        "save": str(execution.get("save") or "model save 'final'"),
   
    }

    # General boundary-coupling invariant: whenever a boundary bond (ball-facet or
    # facet-range) is installed, pre-solve physics_gate verifies boundary bonds
    # exist unless the host explicitly set a threshold. Applies to every test type.
    physics_gate_cfg = dict(execution.get("physics_gate") or {})
    boundary_bond_declared = any(
        re.search(r"contact\s+method\s+bond\b", block, re.I)
        and re.search(r"ball-facet|\bfacet\b", block, re.I)
        for block in setup_blocks
    )
    if boundary_bond_declared and "min_boundary_bonded_contacts" not in physics_gate_cfg:
        physics_gate_cfg["min_boundary_bonded_contacts"] = 1
    if physics_gate_cfg:
        config_patch["physics_gate"] = physics_gate_cfg
    if loading_meta:
        config_patch["build_loading"] = {
            "target_strain": loading_meta.get("target_strain"),
            "duration_s": loading_meta.get("duration_s"),
            "axis": loading_meta.get("axis"),
            "characteristic_length_m": loading_meta.get("characteristic_length_m"),
        }

    # Fidelity audit: every root numeric parameter either substituted somewhere or reported.
    used_keys = {row["parameter"] for row in subst_trace}
    unreferenced_numeric = [
        path for path, _ in _iter_numeric_leaves(params, "parameters")
        if path[len("parameters."):] not in used_keys
    ]
    if (strict_parameters or bool(program_spec.get("strict_parameters", False))) and unreferenced_numeric:
        raise ProgramCompileError(
            "SPEC_UNREFERENCED_PARAMETERS",
            "program specification contains numeric parameters that never bind to any stage field",
            {"unreferenced_numeric_parameters": unreferenced_numeric},
        )
    parameter_mappings = [
        {
            "parameter": row["parameter"],
            "value": row["value"],
            "location": row["location"],
            "mode": row["mode"],
            "transcribed": True,
        }
        for row in subst_trace
    ]
    for row in stage_plan:
        parameter_mappings.append({
            "stage_index": row["stage_index"],
            "op": row["op"],
            "transcribed_blocks": row["command_count"],
            "block_sha256": row["block_sha256"],
        })

    manual_report: dict[str, Any]
    if _check_manual:
        docs = manual_docs if manual_docs is not None else program_spec.get("manual_evidence")
        manual_report = _verify_manual(
            setup_blocks,
            solve_commands,
            docs,
            manual_lookup,
            strict_manual,
            version=str(program_spec.get("engine_version") or DEFAULT_ENGINE_VERSION),
            tool_surface=str(program_spec.get("manual_tool_surface") or "merged"),
        )
        if manual_report["status"] == "REJECTED_BY_MANUAL_EVIDENCE" and strict_manual:
            raise ProgramCompileError(
                "SPEC_MANUAL_REJECTED",
                "transcribed commands rejected by official manual evidence",
                manual_report,
            )
        if manual_report["status"] == "INCOMPLETE_MANUAL_COVERAGE" and strict_manual:
            raise ProgramCompileError(
                "SPEC_MANUAL_INCOMPLETE",
                "strict manual verification requested but some commands lack official manual evidence",
                manual_report,
            )
    else:
        manual_report = {"status": "SKIPPED_INTERNAL_PRECHECK"}

    warnings: list[str] = [
        "script_bundle transcription is faithful to the host program_spec; scientific validity of the design remains NOT_VERIFIED.",
    ]
    if unreferenced_numeric:
        warnings.append(
            "Root numeric parameters not referenced via ${...} placeholders: "
            + ", ".join(unreferenced_numeric)
        )
    if any("cubic" in b.lower() and "ball generate" in b.lower() for b in setup_blocks):
        warnings.append("program_spec explicitly selected cubic packing; simple cubic packing is anisotropic.")
    if len(solve_commands) > 1 and seg_cycles > 0:
        warnings.append(
            "solve contains multiple commands; HL runner executes command lists unsegmented "
            "(frame capture runs outside segment boundaries)."
        )

    script_bundle = {
        "bundle_version": SCRIPT_BUNDLE_VERSION,
        "compiler_role": "HL_SCRIPT_COMPILER",
        "compiler_version": COMPILER_VERSION,
        "engine_version": str(program_spec.get("engine_version") or DEFAULT_ENGINE_VERSION),
        "dimension": dim,
        "plan_id": plan_id,
        "experiment_type": program_spec.get("experiment_type") or "custom_program",
        "materialized_parameters": params,
        "substitution_trace": subst_trace,
        "stage_execution_plan": stage_plan,
        "measurement_contract": dict(measurement) if measurement else None,
    }
    spec_sha = _canonical_sha256(program_spec)
    py_script = _render_python_driver({**program_spec, "parameters": params}, setup_blocks, solve_commands, spec_sha)
    dat_script = _render_dat_script(program_spec, setup_blocks, solve_commands)
    # Standard Python entry for a Python script running inside PFC is %run or exec via bridge;
    # HL formal runner executes setup/solve directly with itasca.command — both are provided.
    scripts = {
        "experiment.dat": {
            "language": "pfc-data-fish",
            "content": dat_script,
            "sha256": _text_sha256(dat_script),
            "run_instruction": "program call '<experiment.dat>'",
        },
        "experiment_driver.py": {
            "language": "python",
            "content": py_script,
            "sha256": _text_sha256(py_script),
            "run_instruction": "Execute inside PFC embedded Python (e.g. bridge exec / IPython %run)",
        },
        "parameter_mapping.json": {
            "language": "json",
            "content": json.dumps(parameter_mappings, ensure_ascii=False, indent=2),
            "sha256": _canonical_sha256(parameter_mappings),
        },
    }
    script_bundle["scripts"] = scripts
    script_bundle["manual_verification"] = manual_report
    script_bundle["unreferenced_numeric_parameters"] = unreferenced_numeric
    bundle_hash = _canonical_sha256({k: v for k, v in script_bundle.items() if k != "manual_verification"})

    primary_contact = {}
    for _, op, stage, _, _ in compiled_stages:
        if op == "cmat" and not primary_contact and stage.get("model") in {"linearpbond", "linear"}:
            props = stage.get("properties") or {}
            primary_contact = {
                "type": stage["model"],
                "emod_pa": props.get("emod") or stage.get("emod_pa"),
                "kratio": props.get("kratio") or stage.get("kratio"),
                "friction": props.get("fric") or stage.get("friction"),
                "pb_tensile_pa": props.get("pb_ten") or stage.get("pb_tensile_pa"),
                "pb_cohesion_pa": props.get("pb_coh") or stage.get("pb_cohesion_pa"),
                "pb_friction_deg": props.get("pb_fa") or stage.get("pb_friction_deg"),
            }
            primary_contact = {k: v for k, v in primary_contact.items() if v is not None}
    primary_particles = {}
    for _, op, stage, _, _ in compiled_stages:
        if op == "ball_attributes" and not primary_particles:
            if stage.get("density_kg_m3") is not None:
                primary_particles["density_kg_m3"] = stage.get("density_kg_m3")
            if stage.get("damping") is not None:
                primary_particles["damping"] = stage.get("damping")
        if op == "ball_packing" and "radius_m" not in primary_particles and stage.get("radius_m") is not None:
            primary_particles["radius_m"] = stage.get("radius_m")

    manifest = {
        "manifest_version": "1.0.0",
        "status": "COMPILED",
        "recipe_id": str(program_spec.get("experiment_type") or "custom_program"),
        "recipe_version": COMPILER_VERSION,
        "spec_version": "program-spec-1.0.0",
        "compiler_role": "HL_SCRIPT_COMPILER",
        "engine": "pfc%dd" % dim,
        "engine_version": str(program_spec.get("engine_version") or DEFAULT_ENGINE_VERSION),
        "command_source": "host_program_compilation",
        "dimension": dim,
        "spec_sha256": spec_sha,
        "commands_sha256": _canonical_sha256(setup_blocks + solve_commands),
        "command_count": len(setup_blocks) + len(solve_commands),
        "commands": setup_blocks,
        "solve": solve_field,
        "solve_segment_cycles": seg_cycles,
        "estimated_ball_count": 0,
        "geometry": {},
        "particles": primary_particles,
        "contact_model": primary_contact,
        "loading": loading_meta,
        "sampling": {
            "interval_cycles": sample_interval,
            "capture_contacts": capture_contacts,
            "fracture_observer": fracture_observer,
        },
        "seed": seed,
        "warnings": warnings,
        "script_bundle_sha256": bundle_hash,
        "script_files": {
            name: {"sha256": info["sha256"], "language": info["language"]}
            for name, info in scripts.items()
        },
        "manual_verification_status": manual_report["status"],
        "measurement_contract": dict(measurement) if measurement else None,
        "unreferenced_numeric_parameters": unreferenced_numeric,
        "loading_control": {
            "wall_adjust_requested": build_adjust_walls,
            "runner_reseats_walls": build_adjust_walls,
            "runner_reapplies_velocity": build_adjust_walls,
            "control_owner": "HL_PLATEN_SEATING" if build_adjust_walls else "EXPLICIT_SPEC_COMMANDS",
        },
    }

    return {
        "status": "PASS",
        "recipe_id": manifest["recipe_id"],
        "recipe_version": COMPILER_VERSION,
        "spec_sha256": spec_sha,
        "commands_sha256": manifest["commands_sha256"],
        "config_patch": config_patch,
        "manifest": manifest,
        "warnings": warnings,
        "errors": [],
        "bundle": script_bundle,
    }


def write_script_bundle(compiled: dict[str, Any], output_dir: str) -> dict[str, str]:
    """Write readable script_bundle scripts to disk atomically and return their paths."""
    import os
    from pathlib import Path

    out = Path(output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    script_bundle = compiled.get("bundle") or {}
    scripts = script_bundle.get("scripts") or {}
    written: dict[str, str] = {}
    for name, info in scripts.items():
        target = out / name
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(info["content"], encoding="utf-8", newline="\n")
        os.replace(tmp, target)
        written[name] = str(target)
    return written


