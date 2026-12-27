"""Deterministic compiler for host program specifications and legacy presets."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from .contracts import validate_document

RECIPE_ID = "bonded_specimen"
RECIPE_VERSION = "1.0.1"
SPEC_VERSION = "1.0.0"
ENGINE_VERSION = "9.0"

RECIPES: dict[str, dict[str, Any]] = {
    "bonded_specimen": {
        "version": RECIPE_VERSION,
        "dimension": 3,
        "axes": ("z",),
        "description": "cylindrical/box specimen loaded along its z axis",
    },
    "bonded_specimen_2d": {
        "version": "1.0.0",
        "dimension": 2,
        "axes": ("y",),
        "description": "rectangular 2D specimen loaded along its y axis",
    },
    "brazilian_disc": {
        "version": "1.0.0",
        "dimension": 3,
        "axes": ("x", "y"),
        "description": (
            "disc specimen loaded diametrically in its x-y plane; the cylinder "
            "axis is z and the platens are tangent lines at +/- the load axis"
        ),
    },
}

_GEOMETRY_CYLINDER_KEYS = {"shape", "radius_m", "height_m"}
_GEOMETRY_BOX_KEYS = {"shape", "width_m", "depth_m", "height_m"}
_GEOMETRY_RECTANGLE_KEYS = {"shape", "width_m", "height_m"}
_PARTICLE_KEYS = {"radius_m", "density_kg_m3", "damping"}
_CONTACT_KEYS = {
    "type",
    "emod_pa",
    "kratio",
    "friction",
    "pb_tensile_pa",
    "pb_cohesion_pa",
    "pb_friction_deg",
}
_LOADING_KEYS = {"axis", "target_strain", "duration_s"}
_SOLVE_KEYS = {"settle_cycles", "segment_cycles", "max_segments"}
_SAMPLING_KEYS = {"interval_cycles", "capture_contacts", "fracture_observer"}
_SPEC_KEYS = {
    "spec_version",
    "recipe_id",
    "dimension",
    "geometry",
    "particles",
    "contact_model",
    "loading",
    "solve",
    "sampling",
    "seed",
}


class ModelBuildError(RuntimeError):
    """A scientific-input error that must be resolved before compilation."""

    def __init__(self, code: str, message: str, details: Any = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


def _reject_unknown(
    section: str, value: dict[str, Any], allowed: set[str]
) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ModelBuildError(
            "MODEL_SPEC_UNKNOWN_FIELD",
            f"{section} contains unknown fields: {', '.join(unknown)}",
            {"section": section, "unknown": unknown, "allowed": sorted(allowed)},
        )


def _number(
    section: str,
    key: str,
    value: Any,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelBuildError(
            "MODEL_SPEC_TYPE",
            f"{section}.{key} must be a number",
            {"section": section, "key": key},
        )
    result = float(value)
    if not math.isfinite(result):
        raise ModelBuildError(
            "MODEL_SPEC_TYPE",
            f"{section}.{key} must be finite",
            {"section": section, "key": key},
        )
    if minimum is not None and result < minimum:
        raise ModelBuildError(
            "MODEL_SPEC_RANGE",
            f"{section}.{key} must be >= {minimum}",
            {"section": section, "key": key, "value": result, "minimum": minimum},
        )
    if maximum is not None and result > maximum:
        raise ModelBuildError(
            "MODEL_SPEC_RANGE",
            f"{section}.{key} must be <= {maximum}",
            {"section": section, "key": key, "value": result, "maximum": maximum},
        )
    return result


def _integer(
    section: str,
    key: str,
    value: Any,
    *,
    minimum: int = 0,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ModelBuildError(
            "MODEL_SPEC_TYPE",
            f"{section}.{key} must be an integer",
            {"section": section, "key": key},
        )
    if value < minimum:
        raise ModelBuildError(
            "MODEL_SPEC_RANGE",
            f"{section}.{key} must be >= {minimum}",
            {"section": section, "key": key, "value": value, "minimum": minimum},
        )
    if maximum is not None and value > maximum:
        raise ModelBuildError(
            "MODEL_SPEC_RANGE",
            f"{section}.{key} must be <= {maximum}",
            {"section": section, "key": key, "value": value, "maximum": maximum},
        )
    return int(value)


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _geometry(
    spec: dict[str, Any], ball_radius: float, dimension: int
) -> dict[str, Any]:
    geometry = spec["geometry"]
    if not isinstance(geometry, dict):
        raise ModelBuildError("MODEL_SPEC_TYPE", "geometry must be an object")
    shape = geometry.get("shape")
    if dimension == 2:
        if shape != "rectangle":
            raise ModelBuildError(
                "MODEL_GEOMETRY_INVALID",
                "geometry.shape must be 'rectangle' for PFC2D recipes",
                {"shape": shape},
            )
        _reject_unknown("geometry", geometry, _GEOMETRY_RECTANGLE_KEYS)
        width = _number("geometry", "width_m", geometry.get("width_m"), minimum=0)
        height = _number("geometry", "height_m", geometry.get("height_m"), minimum=0)
        for key, value in (("width_m", width), ("height_m", height)):
            if value < 4 * ball_radius:
                raise ModelBuildError(
                    "MODEL_GEOMETRY_INVALID",
                    f"{key} must be at least 2 ball diameters",
                    {key: value, "ball_radius_m": ball_radius},
                )
        return {
            "shape": "rectangle",
            "width_m": width,
            "height_m": height,
            "box_count": (
                math.floor(width / (2 * ball_radius))
                * math.floor(height / (2 * ball_radius))
            ),
        }
    if shape == "rectangle":
        raise ModelBuildError(
            "MODEL_GEOMETRY_INVALID",
            "geometry.shape 'rectangle' is PFC2D only",
            {"shape": shape},
        )
    if shape == "cylinder":
        _reject_unknown("geometry", geometry, _GEOMETRY_CYLINDER_KEYS)
        radius = _number("geometry", "radius_m", geometry.get("radius_m"), minimum=0)
        height = _number("geometry", "height_m", geometry.get("height_m"), minimum=0)
        if radius < 5 * ball_radius:
            raise ModelBuildError(
                "MODEL_GEOMETRY_INVALID",
                "radius_m must be at least 5 ball radii across",
                {"radius_m": radius, "ball_radius_m": ball_radius},
            )
        if height < 4 * ball_radius:
            raise ModelBuildError(
                "MODEL_GEOMETRY_INVALID",
                "height_m must be at least 2 ball diameters",
                {"height_m": height, "ball_radius_m": ball_radius},
            )
        return {
            "shape": "cylinder",
            "radius_m": radius,
            "height_m": height,
            "x_half": radius,
            "y_half": radius,
            "box_count": (
                math.floor((2 * radius) / (2 * ball_radius)) ** 2
                * math.floor(height / (2 * ball_radius))
            ),
        }
    if shape == "box":
        _reject_unknown("geometry", geometry, _GEOMETRY_BOX_KEYS)
        width = _number("geometry", "width_m", geometry.get("width_m"), minimum=0)
        depth = _number("geometry", "depth_m", geometry.get("depth_m"), minimum=0)
        height = _number("geometry", "height_m", geometry.get("height_m"), minimum=0)
        for key, value in (("width_m", width), ("depth_m", depth), ("height_m", height)):
            if value < 4 * ball_radius:
                raise ModelBuildError(
                    "MODEL_GEOMETRY_INVALID",
                    f"{key} must be at least 2 ball diameters",
                    {key: value, "ball_radius_m": ball_radius},
                )
        return {
            "shape": "box",
            "width_m": width,
            "depth_m": depth,
            "height_m": height,
            "x_half": width / 2.0,
            "y_half": depth / 2.0,
            "box_count": (
                math.floor(width / (2 * ball_radius))
                * math.floor(depth / (2 * ball_radius))
                * math.floor(height / (2 * ball_radius))
            ),
        }
    raise ModelBuildError(
        "MODEL_GEOMETRY_INVALID",
        "geometry.shape must be 'cylinder' or 'box'",
        {"shape": shape},
    )


def _contact_model(spec: dict[str, Any]) -> dict[str, Any]:
    contact = spec["contact_model"]
    if not isinstance(contact, dict):
        raise ModelBuildError("MODEL_SPEC_TYPE", "contact_model must be an object")
    _reject_unknown("contact_model", contact, _CONTACT_KEYS)
    model_type = contact.get("type")
    if model_type not in {"linearpbond", "linear"}:
        raise ModelBuildError(
            "MODEL_CONTACT_MODEL_INVALID",
            "contact_model.type must be 'linearpbond' or 'linear'",
            {"type": model_type},
        )
    emod = _number("contact_model", "emod_pa", contact.get("emod_pa"), minimum=0)
    kratio = _number("contact_model", "kratio", contact.get("kratio"), minimum=0)
    friction = _number(
        "contact_model", "friction", contact.get("friction"), minimum=0, maximum=1
    )
    if emod <= 0 or kratio <= 0:
        raise ModelBuildError(
            "MODEL_CONTACT_MODEL_INVALID",
            "emod_pa and kratio must be positive",
        )
    result: dict[str, Any] = {
        "type": model_type,
        "emod_pa": emod,
        "kratio": kratio,
        "friction": friction,
    }
    if model_type == "linearpbond":
        result["pb_tensile_pa"] = _number(
            "contact_model",
            "pb_tensile_pa",
            contact.get("pb_tensile_pa"),
            minimum=0,
        )
        result["pb_cohesion_pa"] = _number(
            "contact_model",
            "pb_cohesion_pa",
            contact.get("pb_cohesion_pa"),
            minimum=0,
        )
        result["pb_friction_deg"] = _number(
            "contact_model",
            "pb_friction_deg",
            contact.get("pb_friction_deg"),
            minimum=0,
            maximum=90,
        )
        if result["pb_tensile_pa"] <= 0:
            raise ModelBuildError(
                "MODEL_CONTACT_MODEL_INVALID",
                "pb_tensile_pa must be positive for linearpbond",
            )
    return result


def _loading(
    spec: dict[str, Any],
    geometry: dict[str, Any],
    recipe_id: str,
) -> dict[str, Any]:
    loading = spec["loading"]
    if not isinstance(loading, dict):
        raise ModelBuildError("MODEL_SPEC_TYPE", "loading must be an object")
    _reject_unknown("loading", loading, _LOADING_KEYS)
    recipe = RECIPES[recipe_id]
    default_axis = recipe["axes"][0]
    axis = str(loading.get("axis", default_axis)).lower()
    if axis not in recipe["axes"]:
        raise ModelBuildError(
            "MODEL_RECIPE_UNSUPPORTED_AXIS",
            "recipe %s %s loads along %s; loading.axis must be one of %s"
            % (
                recipe_id,
                recipe["version"],
                " / ".join(recipe["axes"]),
                ", ".join(repr(item) for item in recipe["axes"]),
            ),
            {"recipe_id": recipe_id, "axis": axis, "supported": list(recipe["axes"])},
        )
    target_strain = _number(
        "loading", "target_strain", loading.get("target_strain"), minimum=0
    )
    duration = _number(
        "loading", "duration_s", loading.get("duration_s"), minimum=0
    )
    if target_strain <= 0 or duration <= 0:
        raise ModelBuildError(
            "MODEL_LOADING_INVALID",
            "target_strain and duration_s must be positive",
        )
    if recipe_id == "brazilian_disc":
        # Diametral strain is displacement divided by the loaded diameter,
        # not by the specimen thickness.
        characteristic_length = 2.0 * float(geometry["radius_m"])
    else:
        characteristic_length = float(geometry["height_m"])
    velocity = target_strain * characteristic_length / duration
    return {
        "axis": axis,
        "target_strain": target_strain,
        "duration_s": duration,
        "characteristic_length_m": characteristic_length,
        "top_velocity_m_s": velocity,
        "strain_rate_per_s": target_strain / duration,
    }


def _solve(spec: dict[str, Any]) -> dict[str, Any]:
    solve = spec["solve"]
    if not isinstance(solve, dict):
        raise ModelBuildError("MODEL_SPEC_TYPE", "solve must be an object")
    _reject_unknown("solve", solve, _SOLVE_KEYS)
    settle = _integer("solve", "settle_cycles", solve.get("settle_cycles", 1000))
    segment = _integer(
        "solve", "segment_cycles", solve.get("segment_cycles", 5000), minimum=1
    )
    maximum = _integer(
        "solve", "max_segments", solve.get("max_segments", 10000), minimum=1
    )
    return {
        "settle_cycles": settle,
        "segment_cycles": segment,
        "max_segments": maximum,
    }


def _sampling(spec: dict[str, Any], segment_cycles: int) -> dict[str, Any]:
    sampling = spec["sampling"]
    if not isinstance(sampling, dict):
        raise ModelBuildError("MODEL_SPEC_TYPE", "sampling must be an object")
    _reject_unknown("sampling", sampling, _SAMPLING_KEYS)
    interval = _integer(
        "sampling",
        "interval_cycles",
        sampling.get("interval_cycles", segment_cycles),
        minimum=1,
    )
    capture_contacts = sampling.get("capture_contacts", False)
    fracture_observer = sampling.get("fracture_observer", True)
    if not isinstance(capture_contacts, bool):
        raise ModelBuildError(
            "MODEL_SPEC_TYPE", "sampling.capture_contacts must be boolean"
        )
    if not isinstance(fracture_observer, bool):
        raise ModelBuildError(
            "MODEL_SPEC_TYPE", "sampling.fracture_observer must be boolean"
        )
    return {
        "interval_cycles": interval,
        "capture_contacts": capture_contacts,
        "fracture_observer": fracture_observer,
    }


def _bond_stiffness(
    contact: dict[str, Any], ball_radius: float, dimension: int
) -> dict[str, Any] | None:
    if contact["type"] != "linearpbond":
        return None
    if dimension == 3:
        kn = contact["emod_pa"] * math.pi * ball_radius / 2.0
        basis = "E*A/L with A=pi*r^2 and L=2*r"
    else:
        # PFC2D contacts act over a unit out-of-plane thickness: A = 2*r*t and
        # L = 2*r with t = 1 m, so kn = E.
        kn = contact["emod_pa"]
        basis = "E*A/L with A=2*r*t, L=2*r and t=1 m (planar, unit thickness)"
    return {"pb_kn_n_m": kn, "pb_ks_n_m": kn / contact["kratio"], "basis": basis}


def _commands(
    geometry: dict[str, Any],
    particles: dict[str, Any],
    contact: dict[str, Any],
    loading: dict[str, Any],
    solve: dict[str, Any],
    seed: int,
    recipe_id: str,
    dimension: int,
) -> list[str]:
    br = float(particles["radius_m"])
    height = float(geometry["height_m"])
    if dimension == 2:
        x_half = float(geometry["width_m"]) / 2.0
        domain = "model domain extent %g %g %g %g" % (
            -2.5 * x_half,
            2.5 * x_half,
            -5 * br,
            height + 10 * br,
        )
    else:
        x_half = float(geometry["x_half"])
        y_half = float(geometry["y_half"])
        domain = "model domain extent %g %g %g %g %g %g" % (
            -2.5 * x_half,
            2.5 * x_half,
            -2.5 * y_half,
            2.5 * y_half,
            -5 * br,
            height + 10 * br,
        )

    def vec(x: float, y: float, z: float) -> str:
        return "(%g,%g,%g)" % (x, y, z)

    commands = [
        "model new",
        domain,
        "model random %d" % seed,
        "model large-strain on",
    ]
    if contact["type"] == "linearpbond":
        # `method deformability` only derives the LINEAR contact stiffness.
        # PFC 9.0 then creates bonds with pb_kn = pb_ks = 0, so the specimen
        # carries no load and no bond ever breaks.  Set the parallel-bond
        # stiffness explicitly (verified on PFC3D 9.0; PFC2D uses unit
        # out-of-plane thickness).
        stiffness = _bond_stiffness(contact, br, dimension)
        commands.append(
            "contact cmat default model linearpbond method deformability "
            "emod %g kratio %g property pb_kn %g pb_ks %g pb_ten %g pb_coh %g "
            "pb_fa %g fric %g dp_nratio 0.7"
            % (
                contact["emod_pa"],
                contact["kratio"],
                stiffness["pb_kn_n_m"],
                stiffness["pb_ks_n_m"],
                contact["pb_tensile_pa"],
                contact["pb_cohesion_pa"],
                contact["pb_friction_deg"],
                contact["friction"],
            )
        )
    else:
        commands.append(
            "contact cmat default model linear method deformability "
            "emod %g kratio %g property fric %g dp_nratio 0.7"
            % (
                contact["emod_pa"],
                contact["kratio"],
                contact["friction"],
            )
        )
    if dimension == 2:
        commands.append(
            "ball generate radius %g cubic box %g %g 0 %g"
            % (br, -x_half, x_half, height)
        )
    else:
        commands.append(
            "ball generate radius %g cubic box %g %g %g %g 0 %g"
            % (br, -x_half, x_half, -y_half, y_half, height)
        )
    if geometry["shape"] == "cylinder":
        commands.append(
            "ball delete range cylinder end-1 0 0 0 end-2 0 0 %g radius %g not"
            % (height, x_half)
        )
    commands.extend(
        [
            "ball attribute density %g damp %g"
            % (particles["density_kg_m3"], particles["damping"]),
            "model clean",
        ]
    )
    if dimension == 2:
        commands.extend(
            [
                "wall generate name 'bottom' plane position (0,0) dip 0",
                "wall generate name 'top' plane position (0,%g) dip 0" % height,
            ]
        )
    elif recipe_id == "brazilian_disc":
        axis = loading["axis"]
        if axis == "x":
            bottom = (
                vec(-x_half, -y_half, 0.0),
                vec(-x_half, y_half, 0.0),
                vec(-x_half, y_half, height),
                vec(-x_half, -y_half, height),
            )
            top = (
                vec(x_half, -y_half, 0.0),
                vec(x_half, y_half, 0.0),
                vec(x_half, y_half, height),
                vec(x_half, -y_half, height),
            )
        else:
            bottom = (
                vec(-x_half, -y_half, 0.0),
                vec(x_half, -y_half, 0.0),
                vec(x_half, -y_half, height),
                vec(-x_half, -y_half, height),
            )
            top = (
                vec(-x_half, y_half, 0.0),
                vec(x_half, y_half, 0.0),
                vec(x_half, y_half, height),
                vec(-x_half, y_half, height),
            )
        commands.extend(
            [
                "wall generate name 'bottom' polygon %s %s %s %s make-planar"
                % bottom,
                "wall generate name 'top' polygon %s %s %s %s make-planar"
                % top,
            ]
        )
    else:
        commands.extend(
            [
                (
                    "wall generate name 'bottom' polygon %s %s %s %s make-planar"
                    % (
                        # Cubic packing may place centres on the box boundary.
                        # Keep both walls clear until capture aligns the faces.
                        vec(-x_half, -y_half, -br),
                        vec(x_half, -y_half, -br),
                        vec(x_half, y_half, -br),
                        vec(-x_half, y_half, -br),
                    )
                ),
                (
                    "wall generate name 'top' polygon %s %s %s %s make-planar"
                    % (
                        vec(-x_half, -y_half, height + br),
                        vec(-x_half, y_half, height + br),
                        vec(x_half, y_half, height + br),
                        vec(x_half, -y_half, height + br),
                    )
                ),
            ]
        )
    commands.append("contact cmat apply")
    if contact["type"] == "linearpbond":
        commands.append(
            "contact method bond gap 0.0 range contact type 'ball-ball'"
        )
    zero_velocity = "(0,0)" if dimension == 2 else "(0,0,0)"
    commands.extend(
        [
            "cycle %d" % solve["settle_cycles"],
            "wall attribute velocity %s range name 'bottom'" % zero_velocity,
            "wall attribute velocity-%s -%g range name 'top'"
            % (loading["axis"], loading["top_velocity_m_s"]),
        ]
    )
    return commands


def _compile_legacy_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Legacy recipe-path ModelBuildSpec compiler (preserved verbatim for presets)."""
    if not isinstance(spec, dict):
        raise ModelBuildError("MODEL_SPEC_TYPE", "build_spec must be an object")
    _reject_unknown("build_spec", spec, _SPEC_KEYS)
    try:
        validate_document("model_build_spec", spec)
    except Exception as exc:  # HeadlessError carries structural details
        raise ModelBuildError("MODEL_SPEC_SCHEMA", str(exc)) from exc
    if spec.get("spec_version") != SPEC_VERSION:
        raise ModelBuildError(
            "MODEL_SPEC_VERSION_UNSUPPORTED",
            f"spec_version must be {SPEC_VERSION}",
            {"spec_version": spec.get("spec_version")},
        )
    recipe_id = str(spec.get("recipe_id") or "")
    recipe = RECIPES.get(recipe_id)
    if recipe is None:
        raise ModelBuildError(
            "MODEL_RECIPE_UNKNOWN",
            "unsupported recipe_id %r; supported recipes: %s"
            % (recipe_id, ", ".join(sorted(RECIPES))),
            {"recipe_id": recipe_id, "supported_recipes": sorted(RECIPES)},
        )
    recipe_version = str(recipe["version"])
    if spec.get("dimension") != recipe["dimension"]:
        raise ModelBuildError(
            "MODEL_RECIPE_UNSUPPORTED_DIMENSION",
            "recipe %s %s is PFC%dD only; dimension must be %s"
            % (recipe_id, recipe_version, recipe["dimension"], recipe["dimension"]),
            {"dimension": spec.get("dimension")},
        )
    particles_in = spec["particles"]
    if not isinstance(particles_in, dict):
        raise ModelBuildError("MODEL_SPEC_TYPE", "particles must be an object")
    _reject_unknown("particles", particles_in, _PARTICLE_KEYS)
    ball_radius = _number(
        "particles", "radius_m", particles_in.get("radius_m"), minimum=0
    )
    if ball_radius <= 0:
        raise ModelBuildError(
            "MODEL_PARTICLE_SIZE_INVALID", "particles.radius_m must be positive"
        )
    particles = {
        "radius_m": ball_radius,
        "density_kg_m3": _number(
            "particles",
            "density_kg_m3",
            particles_in.get("density_kg_m3"),
            minimum=0,
        ),
        "damping": _number(
            "particles",
            "damping",
            particles_in.get("damping"),
            minimum=0,
            maximum=1,
        ),
    }
    if particles["density_kg_m3"] <= 0:
        raise ModelBuildError(
            "MODEL_PARTICLE_SIZE_INVALID", "particles.density_kg_m3 must be positive"
        )
    geometry = _geometry(spec, ball_radius, recipe["dimension"])
    contact = _contact_model(spec)
    loading = _loading(spec, geometry, recipe_id)
    solve = _solve(spec)
    sampling = _sampling(spec, solve["segment_cycles"])
    if contact["type"] != "linearpbond" and sampling["fracture_observer"]:
        raise ModelBuildError(
            "MODEL_SAMPLING_INVALID",
            "fracture_observer requires linearpbond; set it to false for linear",
        )
    seed = _integer("build_spec", "seed", spec.get("seed"))

    commands = _commands(
        geometry,
        particles,
        contact,
        loading,
        solve,
        seed,
        recipe_id,
        recipe["dimension"],
    )
    bond_stiffness = _bond_stiffness(contact, ball_radius, recipe["dimension"])
    commands_sha = _canonical_sha256(commands)
    spec_sha = _canonical_sha256(spec)
    estimated_balls = int(geometry["box_count"])
    if geometry["shape"] == "cylinder":
        estimated_balls = int(round(estimated_balls * math.pi / 4.0))

    warnings: list[str] = [
        "cubic packing is deterministic but anisotropic; it is a mechanical "
        "baseline, not a calibrated geological fabric",
    ]
    if recipe["dimension"] == 3:
        warnings.append(
            "the recipe is command-form verified against PFC9 documentation; it "
            "is not a scientific validation of the chosen parameters"
        )
    else:
        warnings.append(
            "the PFC2D recipe uses PFC2D 9.0 command forms (the domain and "
            "wall-plane forms match the PFC2D Console smoke case), but the "
            "specimen build is NOT runtime-verified on a PFC2D 9.0 Console; "
            "treat the first Run as command-form verification, not as evidence"
        )
        warnings.append(
            "PFC2D responses are planar with unit out-of-plane thickness; "
            "stiffness and strength are not directly comparable with PFC3D or "
            "laboratory values without a documented mapping"
        )
    if estimated_balls < 100:
        warnings.append(
            "estimated ball count < 100; the specimen may be too small to "
            "represent a statistical material volume"
        )
    if estimated_balls > 200_000:
        warnings.append(
            "estimated ball count > 200000; use segment-boundary capture and "
            "expect long solve times"
        )
    if loading["target_strain"] > 0.05:
        warnings.append(
            "target_strain > 0.05; verify that large-strain loading is intended"
        )
    if loading["top_velocity_m_s"] > 0.5:
        warnings.append(
            "top velocity > 0.5 m/s; this is likely dynamic rather than "
            "quasi-static loading"
        )
    if recipe_id == "brazilian_disc":
        thickness_ratio = float(geometry["height_m"]) / (
            2.0 * float(geometry["radius_m"])
        )
        if not 0.2 <= thickness_ratio <= 1.0:
            warnings.append(
                "disc thickness/diameter ratio is %.3f; Brazilian splitting "
                "standards commonly use about 0.5" % thickness_ratio
            )
        warnings.append(
            "brazilian_disc applies a diametral line load; target_strain is "
            "defined on the loaded diameter, not the disc thickness"
        )
    if sampling["interval_cycles"] < solve["segment_cycles"]:
        warnings.append(
            "sampling.interval_cycles is smaller than solve.segment_cycles; "
            "the capture engine samples at segment boundaries, so the effective "
            "interval is solve.segment_cycles"
        )

    config_patch = {
        "setup": commands,
        "solve": "model solve time %g" % loading["duration_s"],
        "solve_segment_cycles": solve["segment_cycles"],
        "solve_max_segments": solve["max_segments"],
        "sample_mode": "cycle",
        "sample_stride_cycles": max(
            sampling["interval_cycles"], solve["segment_cycles"]
        ),
        "sample_interval": max(
            sampling["interval_cycles"], solve["segment_cycles"]
        ),
        "capture_contacts": sampling["capture_contacts"],
        "fracture_observer": sampling["fracture_observer"],
        "capture_engine": "python",
        "build_adjust_walls": True,
        "build_loading": {
            "target_strain": loading["target_strain"],
            "duration_s": loading["duration_s"],
            "axis": loading["axis"],
            "characteristic_length_m": loading["characteristic_length_m"],
        },
        "load_axis": loading["axis"],
        "top_wall_id": None,
        "bottom_wall_id": None,
        "save": "model save 'final'",
    }
    manifest = {
        "manifest_version": "1.0.0",
        "status": "COMPILED",
        "recipe_id": recipe_id,
        "recipe_version": recipe_version,
        "spec_version": SPEC_VERSION,
        "engine": "pfc%dd" % recipe["dimension"],
        "engine_version": ENGINE_VERSION,
        "command_source": "itasca-pfc-9.0-command-docs",
        "dimension": recipe["dimension"],
        "spec_sha256": spec_sha,
        "commands_sha256": commands_sha,
        "command_count": len(commands),
        "commands": commands,
        "solve": config_patch["solve"],
        "solve_segment_cycles": solve["segment_cycles"],
        "estimated_ball_count": estimated_balls,
        "geometry": {
            key: geometry[key]
            for key in geometry
            if key not in {"box_count"}
        },
        "particles": particles,
        "contact_model": contact,
        "bond_stiffness": bond_stiffness,
        "loading": loading,
        "sampling": sampling,
        "seed": seed,
        "warnings": warnings,
    }
    return {
        "status": "PASS",
        "recipe_id": recipe_id,
        "recipe_version": recipe_version,
        "spec_sha256": spec_sha,
        "commands_sha256": commands_sha,
        "config_patch": config_patch,
        "manifest": manifest,
        "warnings": warnings,
        "errors": [],
    }


def apply_compiled_build(
    config: dict[str, Any], compiled: dict[str, Any]
) -> dict[str, Any]:
    """Return a copy of ``config`` with the compiled build applied."""
    result = dict(config)
    patch = compiled.get("config_patch")
    if not isinstance(patch, dict):
        raise ModelBuildError("MODEL_BUILD_COMPILE_FAILED", "missing config_patch")
    result.update(patch)
    result["build_provenance"] = compiled["manifest"]
    return result


# ---------------------------------------------------------------------------
# Unified compiler entry (open program specifications + legacy recipe presets)
# ---------------------------------------------------------------------------

from .script_compiler.compiler import (  # noqa: E402
    is_program_spec,
    compile_program_spec,
    write_script_bundle,
)
from .script_compiler.spec import (  # noqa: E402
    PROGRAM_SPEC_SCHEMA,
    COMPILER_VERSION,
    ProgramCompileError,
)
from .script_compiler.manual import plan_manual_queries  # noqa: E402
from .script_compiler.presets import (  # noqa: E402
    PRESET_BUILDERS,
    build_brazilian_spec,
    build_direct_shear_spec,
    build_preset,
    build_triaxial_spec,
    build_ucs_spec,
)
from .script_compiler.planner import (  # noqa: E402
    PLAN_CONTRACT,
    apply_execution_plan_to_config,
    build_execution_plan,
    is_execution_plan,
    load_execution_plan,
    verify_execution_plan,
    write_execution_plan,
)


def compile_program(
    program_spec: dict[str, Any],
    *,
    manual_docs: Any = None,
    manual_lookup: Any = None,
    strict_manual: bool = False,
    strict_parameters: bool = False,
) -> dict[str, Any]:
    """Compile a host program specification into FISH/Python bundles and HL config.

manual_docs / spec['manual_evidence'] accept JSON responses from Itasca MCP manual tools."""
    try:
        return compile_program_spec(
            program_spec,
            manual_docs=manual_docs,
            manual_lookup=manual_lookup,
            strict_manual=strict_manual,
            strict_parameters=strict_parameters,
        )
    except ProgramCompileError as exc:
        raise ModelBuildError(exc.code, exc.message, exc.details) from exc


def compile_spec(
    spec: dict[str, Any],
    *,
    manual_docs: Any = None,
    manual_lookup: Any = None,
    strict_manual: bool = False,
) -> dict[str, Any]:
    """Compile an open program specification or a legacy recipe preset into HL build output."""
    if is_program_spec(spec):
        return compile_program(
            spec,
            manual_docs=manual_docs,
            manual_lookup=manual_lookup,
            strict_manual=strict_manual,
        )
    return _compile_legacy_spec(spec)

