"""Experiment preset builders (convenience templates, not an admission whitelist)."""
from __future__ import annotations

import math
from typing import Any, Callable

from .spec import PROGRAM_SPEC_SCHEMA

PRESET_SPEC_VERSION = "1.0.0"


def _material_params(
    emod_pa: float, kratio: float, wall_friction: float, friction: float,
    bond_model: str, pb_tensile_pa: float, pb_cohesion_pa: float,
    pb_friction_deg: float, ball_radius_ref_m: float, dimension: int,
) -> dict[str, Any]:
    # Explicit parallel-bond stiffness values materialized for program_spec review.
    # Rule matches HL PFC9 recipes (explicit pb_kn/pb_ks because PFC 9
    # `method deformability` alone yields zero bond stiffness on PFC3D 9.0).
    pb_kn = (emod_pa * math.pi * ball_radius_ref_m / 2.0) if dimension == 3 else float(emod_pa)
    return {
        "emod_pa": float(emod_pa),
        "kratio": float(kratio),
        "wall_friction": float(wall_friction),
        "friction": float(friction),
        "pb_kn_n_m": float(pb_kn),
        "pb_ks_n_m": float(pb_kn / kratio),
        "pb_tensile_pa": float(pb_tensile_pa),
        "pb_cohesion_pa": float(pb_cohesion_pa),
        "pb_friction_deg": float(pb_friction_deg),
    }


def _cmat_stages(bond_model: str) -> list[dict[str, Any]]:
    """Two-tier CMAT: default linear baseline for walls, slot 1 bond for ball-ball."""
    stages: list[dict[str, Any]] = [
        {
            "op": "cmat",
            "scope": "default",
            "model": "linear",
            "method": "deformability",
            "method_args": ["emod", "${emod_pa}", "kratio", "${kratio}"],
            "properties": {"fric": "${wall_friction}"},
        }
    ]
    if bond_model == "linearpbond":
        stages.append({
            "op": "cmat",
            "scope": "add",
            "slot": 1,
            "model": "linearpbond",
            "method": "deformability",
            "method_args": ["emod", "${emod_pa}", "kratio", "${kratio}"],
            "properties": {
                "pb_kn": "${pb_kn_n_m}",
                "pb_ks": "${pb_ks_n_m}",
                "pb_ten": "${pb_tensile_pa}",
                "pb_coh": "${pb_cohesion_pa}",
                "pb_fa": "${pb_friction_deg}",
                "fric": "${friction}",
            },
            "range": "contact type 'ball-ball'",
        })
    return stages


def _bond_or_apply(bond_model: str) -> dict[str, Any]:
    if bond_model == "linearpbond":
        return {"op": "bond", "range": "contact type 'ball-ball'"}
    return {"op": "contact_apply"}


def build_ucs_spec(
    plan_id: str = "ucs_preset_01",
    *,
    radius_m: float = 0.025,
    height_m: float = 0.05,
    ball_radius_m: float = 0.0018,
    radius_spread: float = 0.15,
    packing_mode: str = "hexagonal",
    density_kg_m3: float = 2600.0,
    damping: float = 0.7,
    emod_pa: float = 1.0e10,
    kratio: float = 2.0,
    friction: float = 0.5,
    wall_friction: float = 0.1,
    bond_model: str = "linearpbond",
    pb_tensile_pa: float = 8.0e6,
    pb_cohesion_pa: float = 2.0e7,
    pb_friction_deg: float = 30.0,
    settle_cycles: int = 3000,
    target_strain: float = 0.015,
    duration_s: float = 0.1,
    build_adjust_walls: bool = True,
    capture_contacts: bool = False,
    seed: int = 20261224,
) -> dict[str, Any]:
    """Uniaxial compression program_spec with graded radii and independent wall friction."""
    rlo = ball_radius_m * (1.0 - radius_spread)
    rhi = ball_radius_m * (1.0 + radius_spread)
    z_bot = -rhi
    z_top = height_m + rhi
    half = radius_m
    neg_half = -radius_m
    top_speed = target_strain * height_m / duration_s

    params: dict[str, Any] = {
        "radius_m": float(radius_m),
        "height_m": float(height_m),
        "ball_radius_lo_m": float(rlo),
        "ball_radius_hi_m": float(rhi),
        "platen_half_m": float(half),
        "platen_neg_half_m": float(neg_half),
        "wall_bottom_z_m": float(z_bot),
        "wall_top_z_m": float(z_top),
        "density_kg_m3": float(density_kg_m3),
        "damping": float(damping),
        "settle_cycles": int(settle_cycles),
        "target_strain": float(target_strain),
        "duration_s": float(duration_s),
        "top_velocity_signed_m_s": -float(top_speed),
        "top_velocity_m_s": float(top_speed),
        **_material_params(emod_pa, kratio, wall_friction, friction, bond_model,
                           pb_tensile_pa, pb_cohesion_pa, pb_friction_deg, ball_radius_m, 3),
    }

    def plat_corners(z_ref: str) -> list[list[Any]]:
        return [
            ["${platen_neg_half_m}", "${platen_neg_half_m}", z_ref],
            ["${platen_half_m}", "${platen_neg_half_m}", z_ref],
            ["${platen_half_m}", "${platen_half_m}", z_ref],
            ["${platen_neg_half_m}", "${platen_half_m}", z_ref],
        ]

    stages: list[dict[str, Any]] = [
        {
            "op": "model_init",
            "domain": [-3 * radius_m, 3 * radius_m, -3 * radius_m, 3 * radius_m, -10 * rhi, height_m + 10 * rhi],
            "large_strain": True,
        },
        *_cmat_stages(bond_model),
        {
            "op": "ball_packing",
            "mode": packing_mode,
            "radius_range_m": ["${ball_radius_lo_m}", "${ball_radius_hi_m}"],
            "box": [-radius_m, radius_m, -radius_m, radius_m, 0.0, height_m],
            "tries": 50000,
        },
        {"op": "ball_clip", "cylinder": {"end1": [0, 0, 0], "end2": [0, 0, "${height_m}"], "radius_m": "${radius_m}"}},
        {"op": "ball_attributes", "density_kg_m3": "${density_kg_m3}", "damping": "${damping}"},
        {"op": "pfc_commands", "commands": ["model clean"]},
        {"op": "wall_platen", "name": "bottom", "shape": "polygon", "points": plat_corners("${wall_bottom_z_m}")},
        {"op": "wall_platen", "name": "top", "shape": "polygon", "points": plat_corners("${wall_top_z_m}")},
        _bond_or_apply(bond_model),
        {"op": "cycles", "n": "${settle_cycles}"},
        {"op": "wall_velocity", "axis": "z", "velocity_m_s": "${top_velocity_signed_m_s}", "range": "name 'top'"},
        {"op": "solve", "time_s": "${duration_s}"},
    ]
    return {
        "schema": PROGRAM_SPEC_SCHEMA,
        "program_spec_version": PRESET_SPEC_VERSION,
        "plan_id": plan_id,
        "experiment_type": "uniaxial_compression",
        "dimension": 3,
        "seed": int(seed),
        "parameters": params,
        "stages": stages,
        "execution": {
            "segment_cycles": 5000, "max_segments": 10000, "interval_cycles": 5000,
            "capture_contacts": bool(capture_contacts),
            "fracture_observer": bond_model == "linearpbond",
            "build_adjust_walls": bool(build_adjust_walls), "load_axis": "z",
            "loading": {
                "axis": "z", "target_strain": "${target_strain}", "duration_s": "${duration_s}",
                "characteristic_length_m": "${height_m}", "top_velocity_m_s": "${top_velocity_m_s}",
            },
        },
        "measurement": {
            "mode": "uniaxial_compression",
            "load_axis": "z",
            "stress_formula_id": "axial_force_over_area",
            "characteristic_length_m": "${height_m}",
            "area_basis": "cross_section_at_platens (runner vertex_bounding_box)",
        },
        "notes": ["Wall friction is independent of inter-granular friction via two-tier CMAT."],
    }


def build_brazilian_spec(
    plan_id: str = "bts_preset_01",
    *,
    load_axis: str = "x",
    disc_radius_m: float = 0.025,
    disc_thickness_m: float = 0.025,
    ball_radius_m: float = 0.0015,
    radius_spread: float = 0.12,
    packing_mode: str = "hexagonal",
    density_kg_m3: float = 2500.0,
    damping: float = 0.7,
    emod_pa: float = 1.0e10,
    kratio: float = 2.0,
    friction: float = 0.4,
    wall_friction: float = 0.05,
    pb_tensile_pa: float = 5.0e6,
    pb_cohesion_pa: float = 1.5e7,
    pb_friction_deg: float = 30.0,
    settle_cycles: int = 4000,
    target_strain: float = 0.006,
    duration_s: float = 0.1,
    build_adjust_walls: bool = True,
    capture_contacts: bool = False,
    seed: int = 20261224,
) -> dict[str, Any]:
    """Brazilian tensile splitting program_spec (explicit BTS measurement contract)."""
    axis = load_axis.lower()
    if axis not in {"x", "y"}:
        raise ValueError("Brazilian load_axis must be 'x' or 'y'")
    rlo = ball_radius_m * (1.0 - radius_spread)
    rhi = ball_radius_m * (1.0 + radius_spread)
    diameter = 2.0 * disc_radius_m
    area_factor = math.pi * diameter * disc_thickness_m / 2.0
    top_speed = target_strain * diameter / duration_s

    params: dict[str, Any] = {
        "neg_r_m": -float(disc_radius_m),
        "pos_r_m": float(disc_radius_m),
        "disc_diameter_m": float(diameter),
        "disc_radius_half_m": float(disc_radius_m),
        "disc_thickness_m": float(disc_thickness_m),
        "ball_radius_lo_m": float(rlo),
        "ball_radius_hi_m": float(rhi),
        "density_kg_m3": float(density_kg_m3),
        "damping": float(damping),
        "settle_cycles": int(settle_cycles),
        "target_strain": float(target_strain),
        "duration_s": float(duration_s),
        "top_velocity_signed_m_s": -float(top_speed),
        "top_velocity_m_s": float(top_speed),
        "bts_stress_area_m2": float(area_factor),
        **_material_params(emod_pa, kratio, wall_friction, friction, "linearpbond",
                           pb_tensile_pa, pb_cohesion_pa, pb_friction_deg, ball_radius_m, 3),
    }
    box = ["${neg_r_m}", "${pos_r_m}", "${neg_r_m}", "${pos_r_m}", 0.0, "${disc_thickness_m}"]
    if axis == "x":
        bot_pts = [["${neg_r_m}", "${neg_r_m}", 0.0], ["${neg_r_m}", "${pos_r_m}", 0.0],
                   ["${neg_r_m}", "${pos_r_m}", "${disc_thickness_m}"], ["${neg_r_m}", "${neg_r_m}", "${disc_thickness_m}"]]
        top_pts = [["${pos_r_m}", "${neg_r_m}", 0.0], ["${pos_r_m}", "${pos_r_m}", 0.0],
                   ["${pos_r_m}", "${pos_r_m}", "${disc_thickness_m}"], ["${pos_r_m}", "${neg_r_m}", "${disc_thickness_m}"]]
    else:
        bot_pts = [["${neg_r_m}", "${neg_r_m}", 0.0], ["${pos_r_m}", "${neg_r_m}", 0.0],
                   ["${pos_r_m}", "${neg_r_m}", "${disc_thickness_m}"], ["${neg_r_m}", "${neg_r_m}", "${disc_thickness_m}"]]
        top_pts = [["${neg_r_m}", "${pos_r_m}", 0.0], ["${pos_r_m}", "${pos_r_m}", 0.0],
                   ["${pos_r_m}", "${pos_r_m}", "${disc_thickness_m}"], ["${neg_r_m}", "${pos_r_m}", "${disc_thickness_m}"]]

    stages: list[dict[str, Any]] = [
        {
            "op": "model_init",
            "domain": [-3 * disc_radius_m, 3 * disc_radius_m, -3 * disc_radius_m, 3 * disc_radius_m, -5 * rhi, disc_thickness_m + 5 * rhi],
        },
        *_cmat_stages("linearpbond"),
        {"op": "ball_packing", "mode": packing_mode, "radius_range_m": ["${ball_radius_lo_m}", "${ball_radius_hi_m}"], "box": box, "tries": 50000},
        {"op": "ball_clip", "cylinder": {"end1": [0, 0, 0], "end2": [0, 0, "${disc_thickness_m}"], "radius_m": "${disc_radius_half_m}"}},
        {"op": "ball_attributes", "density_kg_m3": "${density_kg_m3}", "damping": "${damping}"},
        {"op": "pfc_commands", "commands": ["model clean"]},
        {"op": "wall_platen", "name": "bottom", "shape": "polygon", "points": bot_pts},
        {"op": "wall_platen", "name": "top", "shape": "polygon", "points": top_pts},
        {"op": "bond", "range": "contact type 'ball-ball'"},
        {"op": "cycles", "n": "${settle_cycles}"},
        {"op": "wall_velocity", "axis": axis, "velocity_m_s": "${top_velocity_signed_m_s}", "range": "name 'top'"},
        {"op": "solve", "time_s": "${duration_s}"},
    ]

    return {
        "schema": PROGRAM_SPEC_SCHEMA,
        "program_spec_version": PRESET_SPEC_VERSION,
        "plan_id": plan_id,
        "experiment_type": "brazilian_tensile_splitting",
        "dimension": 3,
        "seed": int(seed),
        "parameters": params,
        "stages": stages,
        "execution": {
            "segment_cycles": 5000, "max_segments": 10000, "interval_cycles": 5000,
            "capture_contacts": bool(capture_contacts), "fracture_observer": True,
            "build_adjust_walls": bool(build_adjust_walls), "load_axis": axis,
            "loading": {
                "axis": axis, "target_strain": "${target_strain}", "duration_s": "${duration_s}",
                "characteristic_length_m": "${disc_diameter_m}", "top_velocity_m_s": "${top_velocity_m_s}",
            },
        },
        "measurement": {
            "mode": "brazilian_tensile",
            "load_axis": axis,
            "stress_formula_id": "brazilian_2F_over_piDt",
            "diameter_m": "${disc_diameter_m}",
            "thickness_m": "${disc_thickness_m}",
            "area_for_2F_over_piDt_m2": "${bts_stress_area_m2}",
            "characteristic_length_m": "${disc_diameter_m}",
            "note": "Use 2F/(pi*D*t) with pre-splitting diameter; early contact spike is not BTS without failure evidence.",
        },
        "notes": ["Explicit wall_friction separated from inter-granular friction via two-tier CMAT."],
    }


def build_triaxial_spec(
    plan_id: str = "triaxial_preset_01",
    *,
    radius_m: float = 0.025,
    height_m: float = 0.05,
    ball_radius_m: float = 0.0018,
    radius_spread: float = 0.15,
    packing_mode: str = "hexagonal",
    density_kg_m3: float = 2600.0,
    damping: float = 0.7,
    confining_pressure_pa: float = 1.0e6,
    confine_cycles: int = 8000,
    target_axial_strain: float = 0.015,
    duration_s: float = 0.1,
    emod_pa: float = 1.0e10,
    kratio: float = 2.0,
    friction: float = 0.5,
    wall_friction: float = 0.05,
    pb_tensile_pa: float = 8.0e6,
    pb_cohesion_pa: float = 2.0e7,
    pb_friction_deg: float = 30.0,
    lateral_servo_gain: float = 0.8,
    lateral_servo_vmax_m_s: float = 0.005,
    capture_contacts: bool = False,
    seed: int = 20261224,
) -> dict[str, Any]:
    """Triaxial compression program_spec using native ``wall servo`` confining pressure.

    Pure official PFC 9 commands (no unverified FISH callback syntax):
      1. consolidate with lateral wall servos and axial top servo;
      2. release top servo (deactivate + zero velocity per manual note) and apply
         constant axial velocity while lateral servos maintain confinement.
    Target force vectors are explicit parameters so the host can verify inward
    signs on a pilot and adjust without touching compiler code.
    """
    rlo = ball_radius_m * (1.0 - radius_spread)
    rhi = ball_radius_m * (1.0 + radius_spread)
    lat = radius_m * 1.02
    top_area = math.pi * radius_m ** 2
    lateral_area = height_m * (2.0 * lat)
    f_lat = confining_pressure_pa * lateral_area
    f_top = confining_pressure_pa * top_area
    ax_speed = target_axial_strain * height_m / duration_s

    params: dict[str, Any] = {
        "radius_m": float(radius_m), "height_m": float(height_m),
        "lat_pos_m": float(lat), "lat_neg_m": float(-lat),
        "r_pos_m": float(radius_m), "r_neg_m": float(-radius_m),
        "wall_bottom_z_m": float(-rhi), "wall_top_z_m": float(height_m + rhi),
        "ball_radius_lo_m": float(rlo), "ball_radius_hi_m": float(rhi),
        "density_kg_m3": float(density_kg_m3), "damping": float(damping),
        "confining_pressure_pa": float(confining_pressure_pa),
        "f_lat_pos_n": float(f_lat), "f_lat_neg_n": float(-f_lat),
        "f_top_pos_n": float(f_top), "f_top_neg_n": float(-f_top),
        "confine_cycles": int(confine_cycles),
        "target_axial_strain": float(target_axial_strain),
        "duration_s": float(duration_s),
        "axial_velocity_signed_m_s": float(-ax_speed),
        "top_velocity_m_s": float(ax_speed),
        "lateral_servo_gain": float(lateral_servo_gain),
        "lateral_servo_vmax_m_s": float(lateral_servo_vmax_m_s),
        **_material_params(emod_pa, kratio, wall_friction, friction, "linearpbond",
                           pb_tensile_pa, pb_cohesion_pa, pb_friction_deg, ball_radius_m, 3),
    }

    box_corners = [
        ["${lat_neg_m}", "${lat_neg_m}", "${wall_bottom_z_m}"], ["${lat_pos_m}", "${lat_neg_m}", "${wall_bottom_z_m}"],
        ["${lat_pos_m}", "${lat_pos_m}", "${wall_bottom_z_m}"], ["${lat_neg_m}", "${lat_pos_m}", "${wall_bottom_z_m}"],
    ]
    top_corners = [[p[0], p[1], "${wall_top_z_m}"] for p in box_corners]
    stages: list[dict[str, Any]] = [
        {
            "op": "model_init",
            "domain": [-4 * lat, 4 * lat, -4 * lat, 4 * lat, -10 * rhi, height_m + 10 * rhi],
        },
        *_cmat_stages("linearpbond"),
        {
            "op": "ball_packing", "mode": packing_mode,
            "radius_range_m": ["${ball_radius_lo_m}", "${ball_radius_hi_m}"],
            "box": ["${r_neg_m}", "${r_pos_m}", "${r_neg_m}", "${r_pos_m}", 0.0, "${height_m}"],
            "tries": 50000,
        },
        {"op": "ball_clip", "cylinder": {"end1": [0, 0, 0], "end2": [0, 0, "${height_m}"], "radius_m": "${radius_m}"}},
        {"op": "ball_attributes", "density_kg_m3": "${density_kg_m3}", "damping": "${damping}"},
        {"op": "pfc_commands", "commands": ["model clean"]},
        {"op": "wall_platen", "name": "bottom", "shape": "polygon", "points": box_corners},
        {"op": "wall_platen", "name": "top", "shape": "polygon", "points": top_corners},
        {"op": "wall_platen", "name": "lat_x_neg", "shape": "polygon",
         "points": [["${lat_neg_m}", "${lat_neg_m}", "${wall_bottom_z_m}"], ["${lat_neg_m}", "${lat_pos_m}", "${wall_bottom_z_m}"],
                    ["${lat_neg_m}", "${lat_pos_m}", "${wall_top_z_m}"], ["${lat_neg_m}", "${lat_neg_m}", "${wall_top_z_m}"]]},
        {"op": "wall_platen", "name": "lat_x_pos", "shape": "polygon",
         "points": [["${lat_pos_m}", "${lat_neg_m}", "${wall_bottom_z_m}"], ["${lat_pos_m}", "${lat_pos_m}", "${wall_bottom_z_m}"],
                    ["${lat_pos_m}", "${lat_pos_m}", "${wall_top_z_m}"], ["${lat_pos_m}", "${lat_neg_m}", "${wall_top_z_m}"]]},
        {"op": "wall_platen", "name": "lat_y_neg", "shape": "polygon",
         "points": [["${lat_neg_m}", "${lat_neg_m}", "${wall_bottom_z_m}"], ["${lat_pos_m}", "${lat_neg_m}", "${wall_bottom_z_m}"],
                    ["${lat_pos_m}", "${lat_neg_m}", "${wall_top_z_m}"], ["${lat_neg_m}", "${lat_neg_m}", "${wall_top_z_m}"]]},
        {"op": "wall_platen", "name": "lat_y_pos", "shape": "polygon",
         "points": [["${lat_neg_m}", "${lat_pos_m}", "${wall_bottom_z_m}"], ["${lat_pos_m}", "${lat_pos_m}", "${wall_bottom_z_m}"],
                    ["${lat_pos_m}", "${lat_pos_m}", "${wall_top_z_m}"], ["${lat_neg_m}", "${lat_pos_m}", "${wall_top_z_m}"]]},
        {"op": "bond", "range": "contact type 'ball-ball'"},
        {"op": "cycles", "n": "${settle_cycles_base}"},
        # Isotropic confinement with native wall servo (force vectors explicit in parameters).
        {"op": "wall_servo", "range": "name 'lat_x_neg'", "force_components": {"x": "${f_lat_pos_n}"},
         "gain_factor": "${lateral_servo_gain}", "velocity_max_m_s": "${lateral_servo_vmax_m_s}", "activate": True},
        {"op": "wall_servo", "range": "name 'lat_x_pos'", "force_components": {"x": "${f_lat_neg_n}"},
         "gain_factor": "${lateral_servo_gain}", "velocity_max_m_s": "${lateral_servo_vmax_m_s}", "activate": True},
        {"op": "wall_servo", "range": "name 'lat_y_neg'", "force_components": {"y": "${f_lat_pos_n}"},
         "gain_factor": "${lateral_servo_gain}", "velocity_max_m_s": "${lateral_servo_vmax_m_s}", "activate": True},
        {"op": "wall_servo", "range": "name 'lat_y_pos'", "force_components": {"y": "${f_lat_neg_n}"},
         "gain_factor": "${lateral_servo_gain}", "velocity_max_m_s": "${lateral_servo_vmax_m_s}", "activate": True},
        {"op": "wall_servo", "range": "name 'top'", "force_components": {"z": "${f_top_neg_n}"},
         "gain_factor": "${lateral_servo_gain}", "velocity_max_m_s": "${lateral_servo_vmax_m_s}", "activate": True},
        {"op": "cycles", "n": "${confine_cycles}"},
        # Release axial servo on top (manual: deactivate + zero velocity), then deviatoric load.
        {"op": "wall_servo", "range": "name 'top'", "activate": False, "stop_velocity_on_off": True},
        {"op": "wall_velocity", "axis": "z", "velocity_m_s": "${axial_velocity_signed_m_s}", "range": "name 'top'"},
        {"op": "solve", "time_s": "${duration_s}"},
    ]
    params["settle_cycles_base"] = 100
    # f_top_pos_n used in measurement contract reference below.
    return {
        "schema": PROGRAM_SPEC_SCHEMA,
        "program_spec_version": PRESET_SPEC_VERSION,
        "plan_id": plan_id,
        "experiment_type": "triaxial_compression",
        "dimension": 3,
        "seed": int(seed),
        "parameters": params,
        "stages": stages,
        "execution": {
            "segment_cycles": 5000, "max_segments": 10000, "interval_cycles": 5000,
            "capture_contacts": bool(capture_contacts), "fracture_observer": True,
            "build_adjust_walls": False, "load_axis": "z",
            "loading": {"axis": "z", "top_velocity_m_s": "${top_velocity_m_s}"},
        },
        "measurement": {
            "mode": "triaxial_compression",
            "load_axis": "z",
            "stress_formula_id": "deviatoric_axial_stress_q_plus_sigma3",
            "confining_pressure_pa": "${confining_pressure_pa}",
            "target_axial_strain": "${target_axial_strain}",
            "top_force_reference_n": "${f_top_pos_n}",
            "characteristic_length_m": "${height_m}",
            "note": "Lateral confinement uses constant target wall forces (native wall servo); verify force signs in pilot.",
        },
    }


def build_direct_shear_spec(
    plan_id: str = "shear_preset_01",
    *,
    width_m: float = 0.06,
    height_m: float = 0.03,
    thickness_z_m: float = 0.06,
    ball_radius_m: float = 0.0018,
    normal_force_n: float = 5000.0,
    shear_velocity_m_s: float = 0.005,
    duration_s: float = 0.1,
    emod_pa: float = 1.0e10,
    kratio: float = 2.0,
    friction: float = 0.6,
    wall_friction: float = 0.1,
    pb_tensile_pa: float = 1.0e7,
    pb_cohesion_pa: float = 2.5e7,
    pb_friction_deg: float = 30.0,
    seed: int = 20261224,
) -> dict[str, Any]:
    """Direct shear skeleton program_spec using normal servo + shear velocity stages.

    For an exact laboratory shear-box apparatus the host can add or replace wall
    geometry via ``pfc_commands`` stages without editing compiler code.
    """
    hw = width_m / 2.0
    area = width_m * thickness_z_m
    params: dict[str, Any] = {
        "hw_m": float(hw), "nhw_m": float(-hw), "height_m": float(height_m),
        "ball_r_m": float(ball_radius_m), "density_kg_m3": 2600.0, "damping": 0.7,
        "normal_force_z_neg_n": float(-abs(normal_force_n)),
        "normal_force_pos_n": float(abs(normal_force_n)),
        "shear_velocity_m_s": float(shear_velocity_m_s), "duration_s": float(duration_s),
        "settle_cycles": 3000,
        "shear_area_m2": float(area),
        **_material_params(emod_pa, kratio, wall_friction, friction, "linearpbond",
                           pb_tensile_pa, pb_cohesion_pa, pb_friction_deg, ball_radius_m, 3),
    }
    stages: list[dict[str, Any]] = [
        {"op": "model_init", "domain": [-2 * width_m, 2 * width_m, -width_m, width_m, -2 * height_m, 4 * height_m]},
        *_cmat_stages("linearpbond"),
        {"op": "ball_packing", "mode": "hexagonal", "radius_m": "${ball_r_m}",
         "box": ["${nhw_m}", "${hw_m}", "${nhw_m}", "${hw_m}", 0.0, "${height_m}"], "tries": 50000},
        {"op": "ball_attributes", "density_kg_m3": "${density_kg_m3}", "damping": "${damping}"},
        {"op": "pfc_commands", "commands": ["model clean"]},
        {"op": "wall_platen", "name": "bottom", "shape": "polygon",
         "points": [["${nhw_m}", "${nhw_m}", 0.0], ["${hw_m}", "${nhw_m}", 0.0],
                    ["${hw_m}", "${hw_m}", 0.0], ["${nhw_m}", "${hw_m}", 0.0]]},
        {"op": "wall_platen", "name": "top", "shape": "polygon",
         "points": [["${nhw_m}", "${nhw_m}", "${height_m}"], ["${nhw_m}", "${hw_m}", "${height_m}"],
                    ["${hw_m}", "${hw_m}", "${height_m}"], ["${hw_m}", "${nhw_m}", "${height_m}"]]},
        {"op": "bond", "range": "contact type 'ball-ball'"},
        {"op": "wall_servo", "range": "name 'top'", "force_components": {"z": "${normal_force_z_neg_n}"},
         "activate": True, "velocity_max_m_s": "${shear_velocity_m_s}"},
        {"op": "cycles", "n": "${settle_cycles}"},
        {"op": "wall_velocity", "axis": "x", "velocity_m_s": "${shear_velocity_m_s}", "range": "name 'top'"},
        {"op": "solve", "time_s": "${duration_s}"},
    ]
    return {
        "schema": PROGRAM_SPEC_SCHEMA,
        "program_spec_version": PRESET_SPEC_VERSION,
        "plan_id": plan_id,
        "experiment_type": "direct_shear",
        "dimension": 3,
        "seed": int(seed),
        "parameters": params,
        "stages": stages,
        "execution": {
            "segment_cycles": 5000, "max_segments": 10000, "interval_cycles": 5000,
            "capture_contacts": True, "fracture_observer": True,
            "build_adjust_walls": False, "load_axis": "z",
            "loading": {"axis": "x", "top_velocity_m_s": "${shear_velocity_m_s}"},
        },
        "measurement": {
            "mode": "direct_shear",
            "load_axis": "x",
            "stress_formula_id": "shear_force_over_shear_area",
            "initial_shear_area_m2": "${shear_area_m2}",
            "normal_force_target_n": "${normal_force_pos_n}",
            "note": "Simplified platen skeleton; host may replace walls with full shear box via pfc_commands stages.",
        },
    }


PRESET_BUILDERS: dict[str, Callable[..., dict[str, Any]]] = {
    "uniaxial_compression": build_ucs_spec,
    "brazilian_tensile_splitting": build_brazilian_spec,
    "triaxial_compression": build_triaxial_spec,
    "direct_shear": build_direct_shear_spec,
}


def build_preset(preset_name: str, **overrides: Any) -> dict[str, Any]:
    builder = PRESET_BUILDERS.get(preset_name)
    if builder is None:
        raise ValueError(
            f"unknown program_spec preset {preset_name!r}; available preset helpers: {sorted(PRESET_BUILDERS)}. "
            "Note presets are only convenience templates — arbitrary program_spec stages always compile."
        )
    return builder(**overrides)
