from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import re
import sys
import time
import traceback
from pathlib import Path
from typing import Any

import itasca
from capture_preflight import validate_static_topology

try:  # package layout (scripts dir on sys.path)
    from pfc_headless.geometry import sample_cross_section
except ImportError:  # Run entry layout: geometry.py is copied next to this file
    from geometry import sample_cross_section


SCHEMA_VERSION = 1
DATA_BOUNDARY = "REAL_PFC"
CAPTURE_CALLBACK = "_pfc_live_capture_cycle"
CAPTURE_FRAME = "_pfc_live_capture_frame"
CAPTURE_BOND = "_pfc_live_capture_bond"
CAPTURE_POSITION = 49.5
DEFAULT_SOLVE_SEGMENT_CYCLES = 5000
COMMAND_TRACE_PATH: Path | None = None


def utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def fish_path(path: Path) -> str:
    return str(path.resolve()).replace("\\", "/").replace("'", "\\'")


def run_command(command: str, *, label: str) -> None:
    """Run one PFC command and retain its exact success/failure trace."""
    entry = {
        "label": label,
        "at": utc_now(),
        "command_sha256": hashlib.sha256(command.encode("utf-8")).hexdigest(),
        "command": command,
    }
    try:
        itasca.command(command)
    except BaseException as exc:
        entry["status"] = "FAIL"
        entry["error_type"] = type(exc).__name__
        entry["error"] = str(exc)
        if COMMAND_TRACE_PATH is not None:
            entry["trace"] = str(COMMAND_TRACE_PATH)
            COMMAND_TRACE_PATH.parent.mkdir(parents=True, exist_ok=True)
            with COMMAND_TRACE_PATH.open(
                "a", encoding="utf-8", newline="\n"
            ) as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        raise RuntimeError(
            f"PFC_COMMAND_FAILED:{label}:{type(exc).__name__}:{exc}"
        ) from exc
    entry["status"] = "PASS"
    if COMMAND_TRACE_PATH is not None:
        entry["trace"] = str(COMMAND_TRACE_PATH)
        COMMAND_TRACE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with COMMAND_TRACE_PATH.open(
            "a", encoding="utf-8", newline="\n"
        ) as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def vector3(value: Any) -> list[float]:
    result = [float(item) for item in list(value)]
    if len(result) == 2:
        result.append(0.0)
    if len(result) != 3 or not all(math.isfinite(item) for item in result):
        raise RuntimeError(f"Invalid 2D/3D vector from PFC: {value!r}")
    return result


def snapshot() -> dict[str, Any]:
    fracture_count = None
    if hasattr(itasca, "dfn"):
        fracture_count = int(itasca.dfn.fracture.count())
    return {
        "pid": int(os.getpid()),
        "cwd": str(Path.cwd()),
        "python": platform.python_version(),
        "cycle": int(itasca.cycle()),
        "mechanical_time_total": float(itasca.mech_age()),
        "balls": int(itasca.ball.count()),
        "walls": int(itasca.wall.count()),
        "contacts": int(itasca.contact.count()),
        "fractures": fracture_count,
        "fracture_module_available": fracture_count is not None,
    }


def read_ball_static() -> dict[str, Any]:
    records = []
    for ball in itasca.ball.list():
        pos = vector3(ball.pos())
        records.append(
            {
                "id": int(ball.id()),
                "x": float(pos[0]),
                "y": float(pos[1]),
                "z": float(pos[2]),
                "radius": float(ball.radius()),
            }
        )
    records.sort(key=lambda row: row["id"])
    return {
        "count": len(records),
        "ids": [row["id"] for row in records],
        "balls": records,
    }


def read_wall_static() -> dict[str, Any]:
    walls = []
    for wall in itasca.wall.list():
        walls.append(
            {
                "id": int(wall.id()),
                "name": str(wall.name()),
                "position": vector3(wall.pos()),
                "vertices": [
                    {
                        "id": int(vertex.id()),
                        "position": vector3(vertex.pos()),
                    }
                    for vertex in wall.vertices()
                ],
                "facets": [
                    {
                        "id": int(facet.id()),
                        "active": int(facet.active()),
                        "position": vector3(facet.pos()),
                        "normal": vector3(facet.normal()),
                        # Vertex topology is required to rebuild real wall
                        # faces downstream. Without it the viewer can only
                        # draw the loose vertex polyline as rods.
                        "vertex_ids": [
                            int(vertex.id()) for vertex in facet.vertices()
                        ],
                    }
                    for facet in wall.facets()
                ],
            }
        )
    walls.sort(key=lambda row: row["id"])
    return {"count": len(walls), "walls": walls}


AXIS_INDEX = {"x": 0, "y": 1, "z": 2}


def resolve_wall_roles(config: dict[str, Any], walls: list[dict[str, Any]]) -> dict[str, Any]:
    """Pick the loading platens. Never assumes Wall IDs 1 and 2.

    Order: explicit config IDs, then Walls named top/bottom, then the Walls
    with the highest and lowest position along ``load_axis`` (default z).
    The frame index columns ``wall1_*``/``top_force_magnitude`` hold the top
    role; ``wall2_*``/``bottom_force_magnitude`` hold the bottom role.
    Wall-less models are captured without Wall or aggregate-force channels.
    """
    configured_axis = config.get("load_axis")
    if configured_axis is None and int(itasca.dim()) == 2:
        # PFC2D has no physical z axis; every Wall position has z=0.  Sorting
        # platen roles along z would silently pick side Walls as top/bottom.
        axis = "y"
    else:
        axis = str(configured_axis or "z").lower()
    if axis not in AXIS_INDEX:
        raise ValueError(f"load_axis must be x, y or z, got {axis!r}")
    if not walls:
        return {"top": None, "bottom": None, "axis": axis, "source": "no-walls"}
    ids = {int(w["id"]) for w in walls}
    top_id, bottom_id = config.get("top_wall_id"), config.get("bottom_wall_id")
    if top_id is not None and bottom_id is not None:
        top_id, bottom_id = int(top_id), int(bottom_id)
        source = "config"
    else:
        named = {str(w.get("name", "")).lower(): int(w["id"]) for w in walls}
        if "top" in named and "bottom" in named:
            top_id, bottom_id, source = named["top"], named["bottom"], "name"
        else:
            if len(walls) < 2:
                raise RuntimeError(
                    "Need at least two Walls to find loading platens; set "
                    "top_wall_id and bottom_wall_id in the case config"
                )
            k = AXIS_INDEX[axis]
            ordered = sorted(walls, key=lambda w: float(w["position"][k]))
            bottom_id, top_id = int(ordered[0]["id"]), int(ordered[-1]["id"])
            source = f"position-{axis}"
    if top_id == bottom_id or top_id not in ids or bottom_id not in ids:
        raise RuntimeError(f"Invalid platen Wall IDs: top={top_id} bottom={bottom_id}")
    return {"top": top_id, "bottom": bottom_id, "axis": axis, "source": source}


def read_histories(config: dict[str, Any]) -> dict[str, Any]:
    """Read native model histories named in config ``history_names``.

    Default is ["1", "2", "3"]; use [] when the model defines none. Optional
    ``history_meanings`` maps name -> {"physical_meaning", "unit"}.
    """
    names = [str(n) for n in config.get("history_names", ["1", "2", "3"])]
    meanings = config.get("history_meanings", {})
    definitions = {}
    for name in names:
        meaning = meanings.get(name, {})
        definitions[name] = {
            "physical_meaning": meaning.get("physical_meaning", f"model history {name}"),
            "unit": meaning.get("unit", ""),
            "source": f"model history name '{name}'",
        }
    return {"definitions": definitions}


def write_csv(path: Path, header: list[str], rows: list[list[Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def append_csv(path: Path, rows: list[list[Any]]) -> None:
    if not rows:
        return
    with path.open("a", encoding="utf-8", newline="") as handle:
        csv.writer(handle, lineterminator="\n").writerows(rows)


def _values(value: Any) -> list[float]:
    try:
        return [float(item) for item in value]
    except TypeError:
        return [float(value)]


def _xyz(value: Any) -> list[float]:
    values = _values(value)
    if len(values) >= 3:
        return values[:3]
    if len(values) == 2:
        return [values[0], values[1], 0.0]
    if len(values) == 1:
        return [values[0], 0.0, 0.0]
    return [0.0, 0.0, 0.0]


def _spin_xyz(value: Any) -> list[float]:
    values = _values(value)
    if len(values) >= 3:
        return values[:3]
    if len(values) == 1:
        # PFC2D has a single out-of-plane angular velocity.
        return [0.0, 0.0, values[0]]
    if len(values) == 2:
        return [0.0, 0.0, values[1]]
    return [0.0, 0.0, 0.0]


def _magnitude(value: Any) -> float:
    values = _xyz(value)
    return math.sqrt(sum(item * item for item in values))


def _endpoint_type(piece: Any) -> str:
    name = type(piece).__name__.lower()
    if name == "ball":
        return "ball"
    if "wall" in name or "facet" in name:
        return "facet"
    return name


def _endpoint_ball_id(piece: Any) -> int:
    if _endpoint_type(piece) != "ball":
        return -1
    try:
        return int(piece.id())
    except (AttributeError, TypeError, ValueError):
        return -1


_PY_CAPTURE_STATE: dict[str, Any] = {}


def adjust_platens_to_ball_extents(config: dict[str, Any]) -> dict[str, Any]:
    """Place top/bottom platens on the actual particle envelope.

    A cubic packing can end below the nominal box boundary by up to one ball
    diameter.  Leaving a platen at the nominal position creates the BUG-005
    gap (zero load).  This deterministic post-build step uses ballarray and
    then re-applies the loading velocity so the requested strain remains
    defined on the actual specimen length.  The load axis comes from the case
    config, so axial (z) and diametral (x/y) recipes share one implementation.
    """
    positions = itasca.ballarray.pos()
    radii = _values(itasca.ballarray.radius())
    if not radii:
        raise RuntimeError("MODEL_BUILD_EMPTY: no balls to place platens against")
    axis = str(config.get("load_axis") or "z").lower()
    if axis not in AXIS_INDEX:
        raise RuntimeError(f"load_axis must be x, y or z, got {axis!r}")
    k = AXIS_INDEX[axis]
    axis_values = [_xyz(position)[k] for position in positions]
    bottom = min(value - radius for value, radius in zip(axis_values, radii))
    top = max(value + radius for value, radius in zip(axis_values, radii))
    if top <= bottom:
        raise RuntimeError("MODEL_BUILD_PLATEN_INVALID: non-positive specimen length")

    loading = config.get("build_loading") or {}
    rest = {}
    if (config.get("build_adjust_walls") and axis == "z"
            and loading.get("duration_s") and loading.get("target_strain")):
        # An initial impact must not be counted as a compression measurement.
        speed = float(loading["target_strain"]) * (top - bottom) / float(loading["duration_s"])
        peak = float(abs(itasca.ballarray.vel()).max())
        rest = {"max_abs_velocity_m_s": peak, "loading_speed_m_s": speed}
        if not math.isfinite(peak) or peak > speed:
            raise RuntimeError(f"MODEL_BUILD_UNSETTLED: particle speed {peak} exceeds loading speed {speed}")

    for name, target in (("bottom", bottom), ("top", top)):
        wall = itasca.wall.find(name)
        if wall is None:
            raise RuntimeError(f"MODEL_BUILD_WALL_MISSING: wall named {name!r}")
        original = _values(wall.pos())
        position = _xyz(original)
        position[k] = target
        wall.set_pos(position if len(original) >= 3 else position[:2])

    strain = loading.get("target_strain")
    duration = loading.get("duration_s")
    velocity = None
    if strain is not None and duration:
        velocity = float(strain) * (top - bottom) / float(duration)
        run_command(
            f"wall attribute velocity-{axis} -{velocity:g} range name 'top'",
            label="build_reapply_loading_velocity",
        )
    result = {
        "axis": axis,
        "bottom_position": bottom,
        "top_position": top,
        "actual_length_m": top - bottom,
        "preload_check": rest,
        "loading_velocity_m_s": velocity,
    }
    if axis == "z":
        # Preserve the historical keys consumed by existing reports.
        result.update(
            {
                "bottom_z": bottom,
                "top_z": top,
                "actual_height_m": top - bottom,
            }
        )
    return result


def init_python_capture(
    run_dir: Path,
    roles: dict[str, Any],
    *,
    capture_contacts: bool,
    sample_mode: str,
    sample_value: float,
) -> None:
    _PY_CAPTURE_STATE.clear()
    _PY_CAPTURE_STATE.update(
        {
            "run_dir": run_dir,
            "roles": roles,
            "capture_contacts": capture_contacts,
            "sample_mode": sample_mode,
            "sample_value": sample_value,
            "frames": 0,
            "last_cycle": -1,
            "last_time": -1.0,
        }
    )


def _init_python_capture_fish_globals() -> None:
    """Define the counters the fracture observer and result record expect.

    The Python capture path installs no FISH frame writer, but the fracture
    observer's bond-break callback still calls two FISH helpers.  A FISH call
    to a not-yet-defined symbol aborts compilation with "You cannot create a
    new symbol except as part of a direct assignment", which failed every
    Python-captured Run with fracture_observer=true in PFC3D 9.0.  Define the
    helpers (and the dimension flag they read) in this path too.
    """
    run_command(
        """
fish define _pfc_python_capture_globals
  global _pfc_live_capture_enabled = true
  global _pfc_live_capture_events = 0
  global _pfc_live_capture_mode = 'cycle'
  global _pfc_live_capture_value = 1.0
  global _pfc_live_capture_frame_id = 0
  global _pfc_live_capture_last_cycle = -1
  global _pfc_live_capture_last_time = -1.0
  global _pfc_live_capture_calls = 0
  global _pfc_live_capture_3d = false
end

fish define _pfc_live_capture_endpoint_ball_id(piece)
  if type.pointer(piece) = 'ball' then
    _pfc_live_capture_endpoint_ball_id = ball.id(piece)
  else
    _pfc_live_capture_endpoint_ball_id = -1
  endif
end

fish define _pfc_live_capture_z(v)
  if _pfc_live_capture_3d = true then
    _pfc_live_capture_z = comp.z(v)
  else
    _pfc_live_capture_z = 0.0
  endif
end

fish define _pfc_live_capture_frame
  ; The Python capture engine writes frames from the host, so the bond-break
  ; callback's event branch is a no-op here.  The symbol must still exist:
  ; a FISH call to an undefined name fails compilation.
end
""",
        label="install_python_capture_globals",
    )
    itasca.fish.call_function("_pfc_python_capture_globals")
    itasca.fish.set("_pfc_live_capture_3d", int(itasca.dim()) == 3)


def capture_python_frame_if_due() -> None:
    state = _PY_CAPTURE_STATE
    if not state or int(state.get("frames", 0)) == 0:
        capture_python_frame()
        return
    mode = str(state.get("sample_mode", "cycle"))
    value = float(state.get("sample_value", 0.0) or 0.0)
    if mode == "cycle":
        due = int(itasca.cycle()) - int(state["last_cycle"]) >= value
    elif mode == "time":
        due = float(itasca.mech_age()) - float(state["last_time"]) >= value
    else:
        due = True
    if due:
        capture_python_frame()


def _wall_position_and_force(wall_id: Any) -> tuple[list[float] | None, float | None]:
    try:
        wall = itasca.wall.find(int(wall_id))
    except (TypeError, ValueError):
        return None, None
    if wall is None:
        return None, None
    return _xyz(wall.pos()), _magnitude(wall.force_contact())


def capture_python_frame() -> None:
    """Write one frame using ballarray, at a solve segment boundary.

    Per-ball Python callbacks are avoided entirely: positions, radii, velocities
    and spins arrive as NumPy arrays in one call.  Wall vertices are few and
    still use object iteration.
    """
    state = _PY_CAPTURE_STATE
    if not state:
        raise RuntimeError("PYTHON_CAPTURE_NOT_INITIALIZED")
    cycle = int(itasca.cycle())
    mechanical_time = float(itasca.mech_age())
    if (
        state["frames"] > 0
        and cycle <= int(state["last_cycle"])
    ):
        return
    state["frames"] += 1
    frame_id = int(state["frames"])
    state["last_cycle"] = cycle
    state["last_time"] = mechanical_time

    run_dir = Path(state["run_dir"])
    ids = [int(item) for item in _values(itasca.ballarray.ids())]
    positions = itasca.ballarray.pos()
    radii = _values(itasca.ballarray.radius())
    velocities = itasca.ballarray.vel()
    spins = itasca.ballarray.spin()
    ball_rows: list[list[Any]] = []
    for index, ball_id in enumerate(ids):
        position = _xyz(positions[index])
        velocity = _xyz(velocities[index])
        spin = _spin_xyz(spins[index])
        ball_rows.append(
            [
                frame_id,
                ball_id,
                *position,
                radii[index],
                *velocity,
                *spin,
            ]
        )
    append_csv(run_dir / "raw" / "ball_frames.csv", ball_rows)

    wall_rows: list[list[Any]] = []
    for vertex in itasca.wall.vertex.list():
        position = _xyz(vertex.pos())
        wall_rows.append(
            [frame_id, int(vertex.id()), *position]
        )
    append_csv(run_dir / "raw" / "wall_vertices.csv", wall_rows)

    if bool(state["capture_contacts"]):
        contact_rows: list[list[Any]] = []
        for contact in itasca.contact.list():
            position = _xyz(contact.pos())
            force = _xyz(contact.force_global())
            end1 = contact.end1()
            end2 = contact.end2()
            contact_rows.append(
                [
                    frame_id,
                    int(contact.id()),
                    _endpoint_type(end1),
                    _endpoint_ball_id(end1),
                    _endpoint_type(end2),
                    _endpoint_ball_id(end2),
                    *position,
                    *force,
                    str(contact.model()),
                ]
            )
        append_csv(run_dir / "raw" / "contact_frames.csv", contact_rows)

    top_position, top_force = _wall_position_and_force(state["roles"].get("top"))
    bottom_position, bottom_force = _wall_position_and_force(
        state["roles"].get("bottom")
    )
    index_row = [
        frame_id,
        cycle,
        mechanical_time,
        len(ids),
        *(top_position or ["", "", ""]),
        *(bottom_position or ["", "", ""]),
        "" if top_force is None else top_force,
        "" if bottom_force is None else bottom_force,
        state["frames"],
        state["sample_mode"],
        state["sample_value"],
    ]
    append_csv(run_dir / "raw" / "frame_index.csv", [index_row])


def install_capture(
    run_dir: Path,
    stride_cycles: int,
    roles: dict[str, Any],
    *,
    sample_mode: str = "cycle",
    sample_value: float = 1.0,
    capture_contacts: bool = False,
    contact_stride: int = 1,
) -> None:
    itasca.fish.set(
        "_pfc_live_capture_frame_path",
        fish_path(run_dir / "raw" / "ball_frames.csv"),
    )
    itasca.fish.set(
        "_pfc_live_capture_index_path",
        fish_path(run_dir / "raw" / "frame_index.csv"),
    )
    itasca.fish.set(
        "_pfc_live_capture_walls_path",
        fish_path(run_dir / "raw" / "wall_vertices.csv"),
    )
    itasca.fish.set(
        "_pfc_live_capture_contacts_path",
        fish_path(run_dir / "raw" / "contact_frames.csv"),
    )
    run_command(
        """
fish define _pfc_live_capture_init
  global _pfc_live_capture_enabled = true
  global _pfc_live_capture_frame_id = 0
  global _pfc_live_capture_stride = 500
  global _pfc_live_capture_mode = 'cycle'
  global _pfc_live_capture_value = 1.0
  global _pfc_live_capture_last_cycle = -1
  global _pfc_live_capture_last_time = -1.0
  global _pfc_live_capture_calls = 0
  global _pfc_live_capture_events = 0
  global _pfc_live_capture_bond_events = 0
  global _pfc_live_capture_bonds = 0
  global _pfc_live_capture_bonds_initial = -1
  global _pfc_live_capture_contacts = false
  global _pfc_live_capture_contact_stride = 1
  global _pfc_live_capture_contact_counter = 0
  global _pfc_live_capture_wall_top = 1
  global _pfc_live_capture_wall_bottom = 2
  global _pfc_live_capture_3d = false
end

fish define _pfc_live_capture_endpoint_ball_id(piece)
  if type.pointer(piece) = 'ball' then
    _pfc_live_capture_endpoint_ball_id = ball.id(piece)
  else
    _pfc_live_capture_endpoint_ball_id = -1
  endif
end

fish define _pfc_live_capture_vel_z(v)
  if _pfc_live_capture_3d = true then
    _pfc_live_capture_vel_z = comp.z(v)
  else
    _pfc_live_capture_vel_z = 0.0
  endif
end

fish define _pfc_live_capture_spin_x(v)
  if _pfc_live_capture_3d = true then
    _pfc_live_capture_spin_x = comp.x(v)
  else
    _pfc_live_capture_spin_x = 0.0
  endif
end

fish define _pfc_live_capture_spin_y(v)
  if _pfc_live_capture_3d = true then
    _pfc_live_capture_spin_y = comp.y(v)
  else
    _pfc_live_capture_spin_y = 0.0
  endif
end

fish define _pfc_live_capture_spin_z(v)
  if _pfc_live_capture_3d = true then
    _pfc_live_capture_spin_z = comp.z(v)
  else
    _pfc_live_capture_spin_z = v
  endif
end

fish define _pfc_live_capture_z(v)
  if _pfc_live_capture_3d = true then
    _pfc_live_capture_z = comp.z(v)
  else
    _pfc_live_capture_z = 0.0
  endif
end

fish define _pfc_live_capture_frame
  if _pfc_live_capture_enabled = false then
    exit
  endif
  _pfc_live_capture_frame_id = _pfc_live_capture_frame_id + 1
  local fid = _pfc_live_capture_frame_id
  local cyc = mech.cycle()
  local mt = mech.time.total()
  _pfc_live_capture_last_cycle = cyc
  _pfc_live_capture_last_time = mt

  local bf = file.open(_pfc_live_capture_frame_path,'append','text')
  local brows = list()
  loop foreach local b ball.list
    local bv = ball.vel(b)
    local bs = ball.spin(b)
    brows = list.append(brows,string.build('%1,%2,%3,%4,%5,%6,%7,%8,%9', ...
      fid,ball.id(b),comp.x(ball.pos(b)),comp.y(ball.pos(b)), ...
      _pfc_live_capture_z(ball.pos(b)),ball.radius(b), ...
      comp.x(bv),comp.y(bv),_pfc_live_capture_vel_z(bv)) + ',' + ...
      string.build('%1,%2,%3',_pfc_live_capture_spin_x(bs), ...
      _pfc_live_capture_spin_y(bs),_pfc_live_capture_spin_z(bs)))
  endloop
  file.write(bf,brows)
  file.close(bf)

  local wf = file.open(_pfc_live_capture_walls_path,'append','text')
  local wrows = list()
  loop foreach local v wall.vertex.list()
    local wp = wall.vertex.pos(v)
    wrows = list.append(wrows,string.build('%1,%2,%3,%4,%5', ...
      fid,wall.vertex.id(v),comp.x(wp),comp.y(wp),_pfc_live_capture_z(wp)))
  endloop
  file.write(wf,wrows)
  file.close(wf)

  if _pfc_live_capture_contacts = true then
    _pfc_live_capture_contact_counter = _pfc_live_capture_contact_counter + 1
    if _pfc_live_capture_contact_counter >= _pfc_live_capture_contact_stride
    _pfc_live_capture_contact_counter = 0
    local cf = file.open(_pfc_live_capture_contacts_path,'append','text')
    local crows = list()
    loop foreach local c contact.list
      local cp = contact.pos(c)
      local cforce = contact.force.global(c)
      local e1 = contact.end1(c)
      local e2 = contact.end2(c)
      local end1_ball = _pfc_live_capture_endpoint_ball_id(e1)
      local end2_ball = _pfc_live_capture_endpoint_ball_id(e2)
      crows = list.append(crows,string.build('%1,%2,%3,%4,%5,%6,%7,%8,%9', ...
        fid,contact.id(c),type.pointer(e1),end1_ball, ...
        type.pointer(e2),end2_ball,comp.x(cp),comp.y(cp), ...
        _pfc_live_capture_z(cp)) + ',' + ...
        string.build('%1,%2,%3,%4',comp.x(cforce),comp.y(cforce), ...
        _pfc_live_capture_vel_z(cforce),contact.model(c)))
    endloop
    file.write(cf,crows)
    file.close(cf)
    endif
  endif

  local ix = file.open(_pfc_live_capture_index_path,'append','text')
  local irow = list()
  if _pfc_live_capture_wall_top > 0 then
    local w1 = wall.find(_pfc_live_capture_wall_top)
    local w2 = wall.find(_pfc_live_capture_wall_bottom)
    local p1 = wall.pos(w1)
    local p2 = wall.pos(w2)
    local f1 = wall.force.contact(w1)
    local f2 = wall.force.contact(w2)
    irow = list.append(irow,string.build('%1,%2,%3,%4,%5,%6,%7,%8,%9', ...
      fid,cyc,mt,ball.num(),comp.x(p1),comp.y(p1),_pfc_live_capture_z(p1), ...
      comp.x(p2),comp.y(p2)) + ',' + string.build('%1,%2,%3,%4', ...
      _pfc_live_capture_z(p2),math.mag(f1),math.mag(f2),_pfc_live_capture_calls) + ',' + ...
      string.build('%1,%2',_pfc_live_capture_mode,_pfc_live_capture_value))
  else
    irow = list.append(irow,string.build('%1,%2,%3,%4,,,,,,,,,%5', ...
      fid,cyc,mt,ball.num(),_pfc_live_capture_calls) + ',' + ...
      string.build('%1,%2',_pfc_live_capture_mode,_pfc_live_capture_value))
  endif
  file.write(ix,irow)
  file.close(ix)
end

fish define _pfc_live_capture_cycle
  _pfc_live_capture_calls = _pfc_live_capture_calls + 1
  if _pfc_live_capture_enabled = true then
    if _pfc_live_capture_mode = 'cycle' then
      if (mech.cycle() - _pfc_live_capture_last_cycle) >= _pfc_live_capture_stride then
        _pfc_live_capture_frame
      endif
    else
      if _pfc_live_capture_mode = 'time' then
        if (mech.time.total() - _pfc_live_capture_last_time) >= _pfc_live_capture_value then
          _pfc_live_capture_frame
        endif
      endif
    endif
  endif
end
""",
        label="install_cycle_capture_fish",
    )
    itasca.fish.call_function("_pfc_live_capture_init")
    itasca.fish.set("_pfc_live_capture_stride", int(stride_cycles))
    itasca.fish.set("_pfc_live_capture_mode", sample_mode)
    itasca.fish.set("_pfc_live_capture_value", float(sample_value))
    itasca.fish.set("_pfc_live_capture_contacts", bool(capture_contacts))
    itasca.fish.set(
        "_pfc_live_capture_contact_stride",
        max(1, int(contact_stride)),
    )
    itasca.fish.set("_pfc_live_capture_3d", int(itasca.dim()) == 3)
    itasca.fish.set(
        "_pfc_live_capture_wall_top",
        int(roles["top"]) if roles["top"] is not None else -1,
    )
    itasca.fish.set(
        "_pfc_live_capture_wall_bottom",
        int(roles["bottom"]) if roles["bottom"] is not None else -1,
    )
    run_command(
        f"fish callback remove {CAPTURE_CALLBACK} {CAPTURE_POSITION}",
        label="remove_cycle_callback",
    )
    run_command(
        f"fish callback add {CAPTURE_CALLBACK} {CAPTURE_POSITION}",
        label="add_cycle_callback",
    )


def update_capture_wall_roles(roles: dict[str, Any]) -> None:
    if not itasca.fish.has(CAPTURE_CALLBACK):
        return
    itasca.fish.set(
        "_pfc_live_capture_wall_top",
        int(roles["top"]) if roles["top"] is not None else -1,
    )
    itasca.fish.set(
        "_pfc_live_capture_wall_bottom",
        int(roles["bottom"]) if roles["bottom"] is not None else -1,
    )


def install_physics_gate() -> None:
    """Install a pre-load physical-plausibility probe.

    It reads the state *after* the setup commands but before the first captured
    cycle, so a specimen that is already carrying a fabricated prestress (for
    example from overlapping ``ball distribute`` packing) is rejected instead
    of producing a plausible-looking stress-strain curve.
    """
    run_command(
        """
fish define _pfc_gate_comp(v, axis)
  if axis = 'x'
    _pfc_gate_comp = comp.x(v)
  else
    if axis = 'y'
      _pfc_gate_comp = comp.y(v)
    else
      _pfc_gate_comp = comp.z(v)
    endif
  endif
end

fish define _pfc_physics_gate
  global _pfc_gate_top_id
  global _pfc_gate_bottom_id
  global _pfc_gate_axis
  local wt = wall.find(_pfc_gate_top_id)
  local wb = wall.find(_pfc_gate_bottom_id)
  local ft = wall.force.contact(wt)
  local fb = wall.force.contact(wb)
  global _pfc_gate_top_force = _pfc_gate_comp(ft, _pfc_gate_axis)
  global _pfc_gate_bottom_force = _pfc_gate_comp(fb, _pfc_gate_axis)
  local bonded = 0
  local zerok = 0
  loop foreach local c contact.list
    if contact.isprop(c,'pb_state')
      if contact.prop(c,'pb_state') = 3
        bonded = bonded + 1
        if contact.isprop(c,'pb_kn')
          if contact.prop(c,'pb_kn') <= 0.0
            zerok = zerok + 1
          endif
        endif
      endif
    endif
  endloop
  local maxpen = 0.0
  loop foreach local c2 contact.list
    local gap = contact.gap(c2)
    if -gap > maxpen
      maxpen = -gap
    endif
  endloop
  local rmin = 1.0e30
  loop foreach local b ball.list
    local radius = ball.radius(b)
    if radius < rmin
      rmin = radius
    endif
  endloop
  local bf_total = 0
  local bf_bonded = 0
  loop foreach local cb contact.list('ball-facet')
    bf_total = bf_total + 1
    if contact.isbonded(cb)
      bf_bonded = bf_bonded + 1
    endif
  endloop
  global _pfc_gate_ball_facet = bf_total
  global _pfc_gate_boundary_bonded = bf_bonded
  global _pfc_gate_bonded = bonded
  global _pfc_gate_zero_stiffness = zerok
  global _pfc_gate_max_penetration = maxpen
  global _pfc_gate_min_radius = rmin
end
""",
        label="install_physics_gate",
    )


def _bond_model_requested(config: dict[str, Any]) -> bool:
    commands = list(config.get("setup") or [])
    if isinstance(config.get("solve"), str):
        commands.append(config["solve"])
    text = " ".join(str(command) for command in commands).lower()
    return any(token in text for token in ("linearpbond", "pbond", "parallelbond"))


def check_physics_gate(
    config: dict[str, Any],
    roles: dict[str, Any],
    walls_static: dict[str, Any],
) -> dict[str, Any]:
    """Check initial force balance, bonded stiffness and gross overlap.

    Raises on a hard violation; returns the measured metrics otherwise.
    """
    settings = dict(config.get("physics_gate") or {})
    if settings.get("enabled", True) is False:
        return {"status": "SKIPPED", "reason": "physics_gate_disabled"}
    top = roles.get("top")
    bottom = roles.get("bottom")
    if top is None or bottom is None:
        return {"status": "SKIPPED", "reason": "wall_roles_unresolved"}
    axis = str(roles.get("axis") or "z").lower()
    dimension = int(itasca.dim())
    itasca.fish.set("_pfc_gate_top_id", int(top))
    itasca.fish.set("_pfc_gate_bottom_id", int(bottom))
    itasca.fish.set("_pfc_gate_axis", axis)
    itasca.fish.call_function("_pfc_physics_gate")
    top_force = float(itasca.fish.get("_pfc_gate_top_force"))
    bottom_force = float(itasca.fish.get("_pfc_gate_bottom_force"))
    bonded = int(itasca.fish.get("_pfc_gate_bonded"))
    ball_facet_contacts = int(itasca.fish.get("_pfc_gate_ball_facet"))
    boundary_bonded = int(itasca.fish.get("_pfc_gate_boundary_bonded"))
    zero_stiffness = int(itasca.fish.get("_pfc_gate_zero_stiffness"))
    max_penetration = float(itasca.fish.get("_pfc_gate_max_penetration"))
    min_radius = float(itasca.fish.get("_pfc_gate_min_radius"))
    axis_index = "xyz".index(axis) if axis in {"x", "y", "z"} else 2
    section = sample_cross_section(
        walls_static["walls"],
        top_id=int(top),
        bottom_id=int(bottom),
        axis_index=axis_index,
        dimension=dimension,
    )
    area = float(section["area0"]) if section else 0.0
    mean_force = 0.5 * (top_force + bottom_force)
    stress = abs(mean_force) / area if area > 0 else 0.0
    imbalance = abs(top_force - bottom_force) / max(
        abs(top_force), abs(bottom_force), 1.0e-9
    )
    overlap_ratio = (
        max_penetration / min_radius
        if min_radius > 0 and max_penetration > 0
        else 0.0
    )
    metrics = {
        "status": "PASS",
        "load_axis": axis,
        "top_force_n": top_force,
        "bottom_force_n": bottom_force,
        "initial_axial_stress_pa": stress,
        "force_imbalance_ratio": imbalance,
        "bonded_contacts": bonded,
        "ball_facet_contacts": ball_facet_contacts,
        "boundary_bonded_contacts": boundary_bonded,
        "zero_stiffness_bonds": zero_stiffness,
        "max_penetration_m": max_penetration,
        "min_ball_radius_m": None if min_radius >= 1.0e29 else min_radius,
        "overlap_ratio": overlap_ratio,
        "area_m2": area,
        "area_basis": section["area_basis"] if section else None,
    }
    errors: list[str] = []
    max_stress = float(settings.get("max_initial_axial_stress_pa", 1.0e5))
    max_imbalance = float(settings.get("max_force_imbalance_ratio", 0.05))
    max_overlap = float(settings.get("max_overlap_ratio", 0.20))
    if stress > max_stress:
        errors.append(
            "INITIAL_AXIAL_STRESS_EXCEEDS_LIMIT: %.6g Pa > %.6g Pa"
            % (stress, max_stress)
        )
    if imbalance > max_imbalance:
        errors.append(
            "INITIAL_FORCE_IMBALANCE_EXCEEDS_LIMIT: %.6g > %.6g"
            % (imbalance, max_imbalance)
        )
    if overlap_ratio > max_overlap:
        errors.append(
            "INITIAL_OVERLAP_EXCEEDS_LIMIT: %.6g r_min > %.6g r_min"
            % (overlap_ratio, max_overlap)
        )
    if zero_stiffness > 0:
        errors.append(
            "BOND_STIFFNESS_ZERO: %d bonded contact(s) have pb_kn <= 0"
            % zero_stiffness
        )
    if _bond_model_requested(config) and bonded == 0:
        errors.append("BOND_MODEL_WITHOUT_BONDED_CONTACTS")
    min_boundary_bonded = int(settings.get("min_boundary_bonded_contacts", 0) or 0)
    if boundary_bonded < min_boundary_bonded:
        errors.append(
            "BOUNDARY_BONDED_CONTACTS_BELOW_MIN: %d < %d (platen-to-specimen bonded contacts required for load transfer)"
            % (boundary_bonded, min_boundary_bonded)
        )
    min_ball_facet = int(settings.get("min_ball_facet_contacts", 0) or 0)
    if ball_facet_contacts < min_ball_facet:
        errors.append(
            "BALL_FACET_CONTACTS_BELOW_MIN: %d < %d (platen-to-specimen contacts missing before loading)"
            % (ball_facet_contacts, min_ball_facet)
        )
    if errors:
        metrics["status"] = "FAIL"
        metrics["errors"] = errors
        raise RuntimeError(
            "PHYSICAL_GATE_FAILED:" + json.dumps(metrics, ensure_ascii=False)
        )
    return metrics


def install_fracture_observer(run_dir: Path) -> None:
    itasca.fish.set(
        "_pfc_live_capture_events_path",
        fish_path(run_dir / "raw" / "fracture_events.csv"),
    )
    run_command(
        """
fish define _pfc_live_capture_count_bonds
  local bonded = 0
  loop foreach local c contact.list
    if contact.isprop(c,'pb_state')
      if contact.prop(c,'pb_state') = 3
        bonded = bonded + 1
      endif
    endif
  endloop
  global _pfc_live_capture_bonds = bonded
end

fish define _pfc_live_capture_bond(entries)
  if _pfc_live_capture_enabled = false then
    exit
  endif
  global _pfc_live_capture_bond_events = _pfc_live_capture_bond_events + 1
  local contact = entries(1)
  local p = contact.pos(contact)
  local n = contact.normal(contact)
  local size = contact.prop(contact,'pb_radius')
  local endpoint1 = contact.end1(contact)
  local endpoint2 = contact.end2(contact)
  local ball_a = _pfc_live_capture_endpoint_ball_id(endpoint1)
  local ball_b = _pfc_live_capture_endpoint_ball_id(endpoint2)
  _pfc_live_capture_events = _pfc_live_capture_events + 1
  local f = file.open(_pfc_live_capture_events_path,'append','text')
  local row = list()
  row = list.append(row,string(_pfc_live_capture_events) + ',' + ...
    string(mech.cycle()) + ',' + string(mech.time.total()) + ',' + ...
    string(contact.id(contact)) + ',' + string(ball_a) + ',' + string(ball_b) + ',' + ...
    string(entries(2)) + ',' + string(entries(3)) + ',' + ...
    string(comp.x(p)) + ',' + string(comp.y(p)) + ',' + string(_pfc_live_capture_z(p)) + ',' + ...
    string(comp.x(n)) + ',' + string(comp.y(n)) + ',' + string(_pfc_live_capture_z(n)) + ',' + ...
    string(size))
  file.write(f,row)
  file.close(f)
  if _pfc_live_capture_mode = 'event' then
    _pfc_live_capture_frame
  endif
end
""",
        label="install_bond_capture_fish",
    )
    run_command(
        f"fish callback remove {CAPTURE_BOND} event bond_break",
        label="remove_bond_callback",
    )
    run_command(
        f"fish callback add {CAPTURE_BOND} event bond_break",
        label="add_bond_callback",
    )


def stop_capture() -> None:
    if itasca.fish.has(CAPTURE_CALLBACK):
        run_command(
            f"fish callback remove {CAPTURE_CALLBACK} {CAPTURE_POSITION}",
            label="remove_cycle_callback_on_stop",
        )
    if itasca.fish.has(CAPTURE_BOND):
        run_command(
            f"fish callback remove {CAPTURE_BOND} event bond_break",
            label="remove_bond_callback_on_stop",
        )
    if itasca.fish.has("_pfc_live_capture_enabled"):
        itasca.fish.set("_pfc_live_capture_enabled", False)


def publish_native_histories(
    run_dir: Path, histories: dict[str, Any], time_history: str = "1"
) -> int:
    # Keep only one native array at a time. No per-sample Python lists.
    path = run_dir / "native_histories.csv"
    count = 0
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["history_id", "cycle", "value", "mechanical_time_total", "time_alignment"])
        for name in histories["definitions"]:
            history = itasca.history.get(name)
            if len(history.shape) != 2 or history.shape[1] < 2:
                raise RuntimeError(f"History {name} has unexpected shape {history.shape}")
            is_time = name == time_history
            for row in history:
                value = float(row[1])
                writer.writerow((name, int(row[0]), value, value if is_time else "",
                                 "SAME_NATIVE_ROW" if is_time else "TIME_NOT_IN_ROW"))
                count += 1
            del history
    return count


def publish_fractures_final(run_dir: Path) -> int:
    # PFC2D has no `itasca.dfn` catalog. PFC3D's dfn module may exist but stay
    # empty when bond breaks are captured only by the FISH event callback. In
    # both cases the FISH event rows are the authoritative real PFC fracture
    # record, so derive a catalog from those events when no DFN catalog rows
    # were generated. This preserves real positions, modes and strengths and
    # lets the validator cross-check events against a one-to-one catalog.
    rows = []
    if hasattr(itasca, "dfn"):
        for fracture in itasca.dfn.fracture.list():
            rows.append(
                {
                    "id": int(fracture.id()),
                    "dfn_name": str(fracture.dfn().name()),
                    "position": vector3(fracture.pos()),
                    "normal": vector3(fracture.normal()),
                    "diameter": float(fracture.diameter()),
                    "dip": float(fracture.dip()),
                    "dipdir": float(fracture.dipdir()),
                    "area": float(fracture.area()),
                    "age": float(fracture.prop("age")),
                    "failure_strength": float(fracture.prop("failure_strength")),
                }
            )
    if not rows:
        event_path = run_dir / "raw" / "fracture_events.csv"
        if event_path.is_file():
            with event_path.open(encoding="utf-8", newline="") as handle:
                for event in csv.DictReader(handle):
                    mode = int(float(event["mode"]))
                    rows.append(
                        {
                            "id": int(event["event_id"]),
                            "dfn_name": "pfc_bond_break_tension" if mode == 1 else "pfc_bond_break_shear",
                            "position": [
                                float(event["x"]),
                                float(event["y"]),
                                float(event["z"]),
                            ],
                            "normal": [
                                float(event["nx"]),
                                float(event["ny"]),
                                float(event["nz"]),
                            ],
                            "diameter": float(event["diameter"]),
                            "dip": 0.0,
                            "dipdir": 0.0,
                            "area": math.pi * (float(event["diameter"]) / 2.0) ** 2,
                            "age": float(event["mechanical_time_total"]),
                            "failure_strength": float(event["failure_strength"]),
                        }
                    )
    rows.sort(key=lambda row: row["id"])
    write_json(run_dir / "fractures_final.json", rows)
    return len(rows)


def _reject_infeasible_time_target(
    result: dict[str, Any],
    *,
    advanced: int,
    initial: float,
    target: float,
    max_cycles: int,
    max_segments: int,
) -> None:
    """Fail fast when the measured timestep cannot reach a ``model solve time``.

    A 5 cm PFC3D disc runs at ~2e-7 s per cycle, so a 20 s mechanical target
    needs ~1e8 cycles.  The cycle budget is finite, and waiting out the whole
    budget before reporting that only wastes hours.  Measuring the real
    timestep from the first segment makes the failure immediate and quantified.
    """
    elapsed = float(itasca.mech_age()) - float(initial)
    if advanced <= 0 or elapsed <= 0:
        return
    remaining = float(target) - float(itasca.mech_age())
    if remaining <= 0:
        return
    timestep = elapsed / advanced
    projected_segments = int(math.ceil(remaining / timestep / max_cycles))
    if result["segments"] + projected_segments <= max_segments:
        return
    raise RuntimeError(
        "SEGMENTED_SOLVE_TARGET_INFEASIBLE: timestep=%.3e s, "
        "remaining_mechanical_time=%.6g s needs ~%d more segments of %d cycles, "
        "budget=%d segments. Lower the solve duration or raise "
        "solve_segment_cycles/solve_max_segments."
        % (timestep, remaining, projected_segments, max_cycles, max_segments)
    )


def cycle_quality() -> dict[str, float]:
    """Read the optional per-cycle counters produced by the model's FISH observer."""
    if not itasca.fish.has("hl_qc_observed"):
        return {}
    report = {}
    for name in (
        "observed", "first", "last", "count", "max_ratio", "first_mean", "last_mean",
        "invalid", "high", "max_high", "detached", "max_detached", "max_asymmetry",
    ):
        value = float(itasca.fish.get("hl_qc_" + name))
        if not math.isfinite(value):
            raise RuntimeError(f"Invalid cycle observer field: {name}")
        report[name] = value
    return report


def solve_segmented(
    config: dict[str, Any],
    started: float,
    *,
    on_segment: Any = None,
) -> dict[str, Any]:
    """Run a long solve in bounded-cycle segments.

    A single ``model solve`` can run for hours; the bridge cannot service a
    status or interrupt request until it returns.  This function splits the
    two forms that can be split without changing their meaning:

    - ``model solve time T`` -> cap each segment by remaining time and cycles;
    - ``model solve cycles N`` -> repeated ``model solve cycles n`` until N
      cycles have been taken.

    Ratio-based solves are not split, because a ratio limit inside a segment
    would stop early and change the requested equilibrium criterion.  When
    ``solve_segment_cycles`` is absent the default is 5000 cycles; an explicit
    ``0`` disables segmentation.

    ``on_segment`` is called after each segment.  The Python capture engine
    uses it to write a frame at a segment boundary instead of paying a FISH
    callback on every cycle.
    """
    configured_solve = config.get("solve", [])
    if isinstance(configured_solve, str):
        solve_commands = [configured_solve]
    elif isinstance(configured_solve, list) and all(
        isinstance(item, str) for item in configured_solve
    ):
        solve_commands = list(configured_solve)
    else:
        raise ValueError("solve must be a string or a list of strings")
    solve_command = "\n".join(solve_commands).strip()
    max_cycles = int(
        config.get(
            "solve_segment_cycles", DEFAULT_SOLVE_SEGMENT_CYCLES
        )
        or 0
    )
    result: dict[str, Any] = {
        "segmented": False,
        "mode": None,
        "segments": 0,
        "cycles": 0,
        "max_cycles_per_segment": max_cycles,
        "reason": None,
    }
    time_match = re.match(
        r"^model\s+solve\s+time\s+([0-9.eE+-]+)\s*$", solve_command
    )
    cycles_match = re.match(
        r"^model\s+solve\s+cycles\s+([0-9]+)\s*$", solve_command
    )
    if len(solve_commands) != 1 or max_cycles <= 0:
        result["reason"] = (
            "solve is a command list"
            if len(solve_commands) > 1
            else "solve_segment_cycles explicitly disabled"
            if max_cycles <= 0
            else "single solve command"
        )
        for index, command in enumerate(solve_commands):
            run_command(
                command,
                label=(
                    "solve_command_%d" % index
                    if len(solve_commands) > 1
                    else "solve_unsegmented"
                ),
            )
        return result
    if not time_match and not cycles_match:
        result["reason"] = "solve command is not 'model solve time|cycles <value>'"
        for index, command in enumerate(solve_commands):
            run_command(command, label="solve_unsegmented")
        return result

    max_segments = int(config.get("solve_max_segments", 10000) or 10000)
    result["segmented"] = True
    result["max_segments"] = max_segments
    if time_match:
        result["mode"] = "time"
        target_time = float(time_match.group(1))
        initial = float(itasca.mech_age())
        target = initial + target_time
        result["requested_time"] = target_time
        result["target_mechanical_time"] = target
        while float(itasca.mech_age()) < target - 1.0e-12:
            if result["segments"] >= max_segments:
                raise RuntimeError(
                    f"Segmented solve exceeded solve_max_segments={max_segments}: "
                    f"mechanical_time={itasca.mech_age()} target={target}. "
                    "Check timestep/parameter scaling."
                )
            before = int(itasca.cycle())
            remaining = target - float(itasca.mech_age())
            run_command(
                f"model solve time {remaining:.17g} cycles {max_cycles}",
                label="solve_segment",
            )
            advanced = int(itasca.cycle()) - before
            if advanced <= 0:
                raise RuntimeError(
                    "Segmented solve made no cycle progress; refusing to spin."
                )
            result["segments"] += 1
            result["cycles"] += advanced
            if on_segment is not None:
                on_segment(result)
            time.sleep(0.0)
            if result["segments"] == 1:
                _reject_infeasible_time_target(
                    result,
                    advanced=advanced,
                    initial=initial,
                    target=target,
                    max_cycles=max_cycles,
                    max_segments=max_segments,
                )
        result["actual_time"] = float(itasca.mech_age()) - initial
        result["time_error"] = result["actual_time"] - target_time
    else:
        result["mode"] = "cycles"
        requested_cycles = int(cycles_match.group(1))
        initial = int(itasca.cycle())
        target = initial + requested_cycles
        result["requested_cycles"] = requested_cycles
        result["target_cycle"] = target
        while int(itasca.cycle()) < target:
            if result["segments"] >= max_segments:
                raise RuntimeError(
                    f"Segmented solve exceeded solve_max_segments={max_segments}: "
                    f"cycle={itasca.cycle()} target={target}."
                )
            remaining = target - int(itasca.cycle())
            step = min(max_cycles, max(1, remaining))
            before = int(itasca.cycle())
            run_command(
                f"model solve cycles {step}",
                label="solve_segment",
            )
            advanced = int(itasca.cycle()) - before
            if advanced <= 0:
                raise RuntimeError(
                    "Segmented solve made no cycle progress; refusing to spin."
                )
            result["segments"] += 1
            result["cycles"] += advanced
            if on_segment is not None:
                on_segment(result)
            time.sleep(0.0)
    result["elapsed_seconds"] = time.perf_counter() - started
    return result


def find_config() -> Path:
    explicit = os.environ.get("PFC_LIVE_CAPTURE_CONFIG")
    if explicit:
        return Path(explicit).resolve()
    sidecar = Path(__file__).resolve().with_name("capture_config.json")
    if not sidecar.is_file():
        raise FileNotFoundError(
            "Pass --config outside PFC, or place capture_config.json beside "
            f"the copied entry script: {sidecar}"
        )
    return sidecar


def main() -> int:
    global COMMAND_TRACE_PATH
    config = json.loads(find_config().read_text(encoding="utf-8"))
    case_id = int(config["case_id"])
    run_id = str(config["run_id"])
    run_dir = Path(config["run_dir"]).resolve()
    COMMAND_TRACE_PATH = Path(
        os.environ.get(
            "PFC_COMMAND_TRACE_PATH",
            str(run_dir.parent / "command_trace.jsonl"),
        )
    ).resolve()
    stride_cycles = int(config.get("sample_stride_cycles", 500))
    expected_initial = config.get("expected_initial", {})
    source_files = config.get("source_files", {})

    if run_dir.exists():
        raise FileExistsError(f"Capture run directory already exists: {run_dir}")
    (run_dir / "raw").mkdir(parents=True)
    (run_dir / "metadata").mkdir(parents=True)
    write_csv(
        run_dir / "raw" / "ball_frames.csv",
        [
            "frame_id",
            "ball_id",
            "x",
            "y",
            "z",
            "radius",
            "vx",
            "vy",
            "vz",
            "spin_x",
            "spin_y",
            "spin_z",
        ],
        [],
    )
    write_csv(
        run_dir / "raw" / "frame_index.csv",
        [
            "frame_id",
            "cycle",
            "mechanical_time_total",
            "ball_count",
            "wall1_x",
            "wall1_y",
            "wall1_z",
            "wall2_x",
            "wall2_y",
            "wall2_z",
            "top_force_magnitude",
            "bottom_force_magnitude",
            "callback_calls",
            "sample_mode",
            "sample_value",
        ],
        [],
    )
    write_csv(
        run_dir / "raw" / "wall_vertices.csv",
        ["frame_id", "vertex_id", "x", "y", "z"],
        [],
    )
    write_csv(
        run_dir / "raw" / "fracture_events.csv",
        [
            "event_id",
            "cycle",
            "mechanical_time_total",
            "contact_id",
            "ball_id_a",
            "ball_id_b",
            "mode",
            "failure_strength",
            "x",
            "y",
            "z",
            "nx",
            "ny",
            "nz",
            "diameter",
        ],
        [],
    )
    write_csv(
        run_dir / "raw" / "contact_frames.csv",
        [
            "frame_id",
            "contact_id",
            "end1_type",
            "end1_id",
            "end2_type",
            "end2_id",
            "x",
            "y",
            "z",
            "fx",
            "fy",
            "fz",
            "model",
        ],
        [],
    )

    result = {
        "schema_version": SCHEMA_VERSION,
        "data_boundary": DATA_BOUNDARY,
        "case_id": case_id,
        "run_id": run_id,
        "started_utc": utc_now(),
        "config": config,
        "status": "STARTING",
        "errors": [],
        "source_hashes": {},
        "pre_snapshot": None,
        "post_snapshot": None,
        "capture": None,
        "save_executed": False,
    }
    try:
        for name, expected in source_files.items():
            path = Path(config["project_dir"]) / name
            actual = sha256_file(path)
            result["source_hashes"][name] = {
                "path": str(path),
                "expected": expected,
                "actual": actual,
                "match": actual == expected,
            }
            if actual != expected:
                raise RuntimeError(f"Source hash mismatch: {name}")

        if bool(config.get("restore_initial", False)):
            run_command("model restore 'initial'", label="restore_initial")

        for index, command in enumerate(config.get("setup", [])):
            run_command(command, label="setup_%d" % index)

        if bool(config.get("build_adjust_walls", False)):
            result["build_adjustment"] = adjust_platens_to_ball_extents(config)

        result["pre_snapshot"] = snapshot()
        for key, expected in expected_initial.items():
            actual = result["pre_snapshot"][key]
            if actual != expected:
                raise RuntimeError(
                    f"Initial {key} mismatch: {actual!r} != {expected!r}"
                )
        if (
            int(result["pre_snapshot"]["balls"]) <= 0
            and not bool(config.get("allow_empty_model", False))
        ):
            raise RuntimeError(
                "MODEL_BUILD_EMPTY: no balls exist after setup/restore; "
                "the model build produced no DEM body"
            )

        walls_static = read_wall_static()
        roles = resolve_wall_roles(config, walls_static["walls"])
        install_physics_gate()
        result["physics_gate"] = check_physics_gate(config, roles, walls_static)
        static = {
            "schema_version": SCHEMA_VERSION,
            "data_boundary": DATA_BOUNDARY,
            "dimension": int(itasca.dim()),
            "case_id": case_id,
            "run_id": run_id,
            "snapshot": result["pre_snapshot"],
            "balls": read_ball_static(),
            "walls": walls_static,
            "histories": read_histories(config)["definitions"],
            "wall_roles": roles,
            "load_axis": roles["axis"],
        }
        topology = validate_static_topology(static)
        if topology.get("status") != "PASS":
            raise RuntimeError(
                "STATIC_TOPOLOGY_INVALID:"
                + json.dumps(topology.get("errors") or [], ensure_ascii=False)
            )
        write_json(run_dir / "static.json", static)

        sample_mode = str(config.get("sample_mode", "cycle"))
        if sample_mode not in {"cycle", "time", "event"}:
            raise ValueError(f"Unsupported sample_mode: {sample_mode}")
        sample_value = float(
            config.get(
                "sample_interval",
                config.get(
                    "sample_interval_time",
                    config.get("sample_stride_cycles", stride_cycles),
                ),
            )
        )
        if sample_value < 0:
            raise ValueError("sample_interval cannot be negative")
        capture_contacts = bool(config.get("capture_contacts", False))
        capture_engine = str(config.get("capture_engine", "fish")).lower()
        if capture_engine not in {"fish", "python"}:
            raise ValueError(f"Unsupported capture_engine: {capture_engine}")
        if capture_engine == "python" and sample_mode == "event":
            raise ValueError(
                "capture_engine='python' does not support event sampling; "
                "use 'fish' or sample_mode='cycle'"
            )
        contact_stride = max(1, int(config.get("contact_capture_stride", 1)))
        if capture_engine == "python" and contact_stride != 1:
            raise ValueError(
                "capture_engine='python' does not support contact_capture_stride; "
                "use 'fish' or contact_capture_stride=1"
            )
        if capture_engine == "python":
            init_python_capture(
                run_dir,
                roles,
                capture_contacts=capture_contacts,
                sample_mode=sample_mode,
                sample_value=sample_value,
            )
            _init_python_capture_fish_globals()
        else:
            install_capture(
                run_dir,
                stride_cycles,
                roles,
                sample_mode=sample_mode,
                sample_value=sample_value,
                capture_contacts=capture_contacts,
                contact_stride=contact_stride,
            )
        if bool(config.get("fracture_observer", False)) or sample_mode == "event":
            install_fracture_observer(run_dir)
            itasca.fish.call_function("_pfc_live_capture_count_bonds")
            result["bond_count_initial"] = int(
                itasca.fish.get("_pfc_live_capture_bonds")
            )

        if capture_engine == "python":
            capture_python_frame()
        else:
            itasca.fish.call_function(CAPTURE_FRAME)
        started = time.perf_counter()
        observe = itasca.fish.has("hl_qc_observed")

        def after_segment(progress):
            if capture_engine == "python":
                capture_python_frame_if_due()
            if observe:
                qc = cycle_quality()
                result["cycle_quality"] = qc
                with (run_dir / "raw" / "cycle_quality.jsonl").open(
                    "a", encoding="utf-8", newline="\n"
                ) as stream:
                    stream.write(json.dumps({"cycle": int(itasca.cycle()), **qc}) + "\n")
                if qc["observed"] != progress["cycles"] or qc["invalid"]:
                    raise RuntimeError("CYCLE_OBSERVER_INCOMPLETE")
                if qc["max_high"] >= 2000 or qc["max_detached"] >= 1000:
                    raise RuntimeError("CYCLE_OBSERVER_STOP_LIMIT")

        segmentation = solve_segmented(
            config, started,
            on_segment=after_segment if observe or capture_engine == "python" else None,
        )
        result["solve_segmentation"] = segmentation
        final_walls = read_wall_static()
        final_wall_count = int(itasca.wall.count())
        result["topology_after_solve"] = {
            "initial_wall_count": int(result["pre_snapshot"].get("walls", 0)),
            "final_wall_count": final_wall_count,
            "final_wall_records": len(final_walls["walls"]),
        }
        if final_wall_count > 0 and not final_walls["walls"]:
            raise RuntimeError(
                "WALL_TOPOLOGY_READ_FAILED: PFC reports Walls but wall.list() "
                "returned no records"
            )
        initial_wall_ids = {
            int(wall["id"]) for wall in walls_static["walls"]
        }
        final_wall_ids = {
            int(wall["id"]) for wall in final_walls["walls"]
        }
        initial_vertex_count = sum(
            len(wall.get("vertices", [])) for wall in walls_static["walls"]
        )
        final_vertex_count = sum(
            len(wall.get("vertices", [])) for wall in final_walls["walls"]
        )
        if (
            initial_wall_ids != final_wall_ids
            or initial_vertex_count != final_vertex_count
        ):
            static["walls_initial"] = walls_static
            static["walls"] = final_walls
            static["wall_topology"] = {
                "mode": "VARIABLE",
                "initial_wall_count": len(walls_static["walls"]),
                "final_wall_count": len(final_walls["walls"]),
                "initial_wall_vertex_count": initial_vertex_count,
                "final_wall_vertex_count": final_vertex_count,
                "policy": (
                    "Wall IDs were created or changed during solve commands. "
                    "Each frame must use a subset of final Wall vertices; early "
                    "frames may legitimately contain the initial topology."
                ),
            }
            roles = resolve_wall_roles(config, final_walls["walls"])
            static["wall_roles"] = roles
            static["load_axis"] = roles["axis"]
            write_json(run_dir / "static.json", static)
            update_capture_wall_roles(roles)
        solve_elapsed = float(
            segmentation.get("elapsed_seconds")
            or (time.perf_counter() - started)
        )
        for index, command in enumerate(config.get("post_solve", [])):
            run_command(command, label="post_solve_%d" % index)
        if not bool(config.get("allow_no_solve", False)):
            initial_cycle = int(result["pre_snapshot"]["cycle"])
            initial_time = float(
                result["pre_snapshot"]["mechanical_time_total"]
            )
            if (
                int(itasca.cycle()) <= initial_cycle
                and float(itasca.mech_age()) <= initial_time
            ):
                raise RuntimeError(
                    "MODEL_SOLVE_NO_PROGRESS: neither cycle nor mechanical "
                    "time advanced; the solve command did no work"
                )
        if capture_engine == "python":
            capture_python_frame()
        elif int(itasca.fish.get("_pfc_live_capture_last_cycle")) < int(itasca.cycle()):
            itasca.fish.call_function(CAPTURE_FRAME)
        if bool(config.get("fracture_observer", False)) or sample_mode == "event":
            itasca.fish.call_function("_pfc_live_capture_count_bonds")
            result["bond_count_final"] = int(
                itasca.fish.get("_pfc_live_capture_bonds")
            )
        stop_capture()

        result["post_snapshot"] = snapshot()
        result["solve_elapsed_seconds"] = solve_elapsed
        histories = read_histories(config)
        result["native_history_row_count"] = publish_native_histories(
            run_dir, histories, str(config.get("time_history_name", "1"))
        )
        if bool(config.get("fracture_observer", False)) or sample_mode == "event":
            result["fracture_catalog_row_count"] = publish_fractures_final(run_dir)
            result["fracture_catalog_status"] = (
                "NOT_SUPPORTED" if not hasattr(itasca, "dfn") else "GENERATED"
            )

        if config.get("save"):
            run_command(config["save"], label="save")
            result["save_executed"] = True

        if capture_engine == "python":
            calls = int(_PY_CAPTURE_STATE.get("frames", 0))
            frames = int(_PY_CAPTURE_STATE.get("frames", 0))
            events = int(
                itasca.fish.get("_pfc_live_capture_events")
                if itasca.fish.has("_pfc_live_capture_events")
                else 0
            )
        else:
            calls = int(itasca.fish.get("_pfc_live_capture_calls"))
            frames = int(itasca.fish.get("_pfc_live_capture_frame_id"))
            events = int(itasca.fish.get("_pfc_live_capture_events"))
        initial_time = float(result["pre_snapshot"]["mechanical_time_total"])
        final_time = float(result["post_snapshot"]["mechanical_time_total"])
        planned_status = dict(config.get("field_status_plan") or {})
        field_status = {
            "particle_position": "REAL_PFC",
            "particle_radius": "REAL_PFC",
            "particle_velocity": planned_status.get("ball.velocity", "NOT_SELECTED"),
            "particle_spin": planned_status.get("ball.spin", "NOT_SELECTED"),
            "wall_vertices": "REAL_PFC",
            "contact_network": (
                "REAL_PFC" if capture_contacts else "NOT_CAPTURED"
            ),
            "fracture_events": (
                "REAL_PFC"
                if bool(config.get("fracture_observer", False))
                or sample_mode == "event"
                else "NOT_CAPTURED"
            ),
            "fracture_endpoint_ball_ids": (
                "REAL_PFC"
                if bool(config.get("fracture_observer", False))
                or sample_mode == "event"
                else "NOT_CAPTURED"
            ),
        }
        result["capture"] = {
            "callback_calls": calls,
            "frame_count": frames,
            "fracture_event_count": events,
            "mechanical_time_run": final_time - initial_time,
            "sample_stride_cycles": stride_cycles,
            "sample_mode": sample_mode,
            "sample_value": sample_value,
            "capture_engine": capture_engine,
            "sample_interval_mode": (
                "Cycle-stride sampling"
                if sample_mode == "cycle"
                else (
                    "mechanical-time interval sampling"
                    if sample_mode == "time"
                    else "solve/fracture event sampling"
                )
            ),
            "capture_contacts": capture_contacts,
            "contact_capture_stride": max(
                1, int(config.get("contact_capture_stride", 1))
            ),
            "field_status": field_status,
            "collection_plan": config.get("collection_plan"),
        }
        # Bond-break evidence must distinguish "no bond broke" from "the
        # event channel never recorded a break".  Compare the callback count,
        # the spool row count and the bonded-contact transition.
        bond_callback_events = int(
            itasca.fish.get("_pfc_live_capture_bond_events")
        )
        event_path = run_dir / "raw" / "fracture_events.csv"
        event_file_rows = 0
        if event_path.is_file():
            with event_path.open(encoding="utf-8", newline="") as handle:
                event_file_rows = max(0, sum(1 for _ in handle) - 1)
        initial_bonds = int(result.get("bond_count_initial", -1))
        final_bonds = int(result.get("bond_count_final", -1))
        lost_bonds = (
            initial_bonds - final_bonds
            if initial_bonds >= 0 and final_bonds >= 0
            else None
        )
        if bond_callback_events > 0 and event_file_rows != bond_callback_events:
            channel_status = "FILE_WRITE_MISMATCH"
        elif bond_callback_events > 0:
            channel_status = "CONSISTENT"
        elif lost_bonds is not None and lost_bonds > 0:
            channel_status = "EVENT_CHANNEL_INCONSISTENT"
        elif lost_bonds == 0:
            channel_status = "NO_BOND_BREAKS"
        else:
            channel_status = "NO_EVENTS"
        result["bond_event_channel"] = {
            "semantics": (
                "parallel-bond break events (pb_state 1/2); distinct from the "
                "DFN fracture catalog"
            ),
            "callback_events": bond_callback_events,
            "event_file_rows": event_file_rows,
            "initial_bonded_contacts": initial_bonds,
            "final_bonded_contacts": final_bonds,
            "lost_bonded_contacts": lost_bonds,
            "status": channel_status,
            "status_meanings": {
                "CONSISTENT": "callback fired and every event reached the file",
                "FILE_WRITE_MISMATCH": "callback fired but the spool file lost rows",
                "EVENT_CHANNEL_INCONSISTENT": "bonds were lost but no event was recorded",
                "NO_BOND_BREAKS": "no bonded contact was lost and no event was expected",
                "NO_EVENTS": "no bonded contact transition was measurable",
            },
        }
        if frames < 2:
            raise RuntimeError(f"Capture produced only {frames} frame(s)")
        expected_run = config.get("expected_mechanical_time_run")
        if expected_run is not None and (
            final_time - initial_time < float(expected_run) - 1.0e-8
        ):
            raise RuntimeError(
                "Mechanical Time target was not reached: "
                f"{final_time - initial_time} < {expected_run}"
            )
        result["status"] = "COMPLETE"
    except BaseException as exc:
        result["status"] = "FAILED"
        result["errors"].append(
            {
                "type": type(exc).__name__,
                "message": str(exc),
                "traceback": traceback.format_exc(),
            }
        )
        try:
            stop_capture()
        except BaseException as cleanup_exc:
            result["errors"].append(
                {
                    "phase": "cleanup",
                    "type": type(cleanup_exc).__name__,
                    "message": str(cleanup_exc),
                }
            )
        try:
            result["post_snapshot"] = snapshot()
        except BaseException:
            pass
    finally:
        result["ended_utc"] = utc_now()
        result["engine"] = {
            "executable": sys.executable,
            "python": platform.python_version(),
            "runtime_mode": "CONSOLE",
        }
        files = []
        for path in sorted(run_dir.rglob("*")):
            if path.is_file() and path.name != "result.json":
                files.append(
                    {
                        "path": path.relative_to(run_dir).as_posix(),
                        "size_bytes": path.stat().st_size,
                        "sha256": sha256_file(path),
                    }
                )
        result["files"] = files
        write_json(run_dir / "metadata" / "result.json", result)
        print(json.dumps(result, ensure_ascii=False, indent=2))

    return 0 if result["status"] == "COMPLETE" else 1


if __name__ == "__main__":
    exit_code = main()
    if exit_code:
        raise RuntimeError("PFC capture failed; see metadata/result.json")
