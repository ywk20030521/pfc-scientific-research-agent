#!/usr/bin/env python3
"""Compact-and-cure specimen builder (BUG-005 fix).

The freeze-thaw DEM live test (2026-11-30) showed that "inflate ball radius by
2%, then free-cycle" is an unsafe specimen-forming recipe: overlaps spring
apart, balls rearrange, parallel bonds tear (2961 -> 427 intact), the specimen
slumps, and the loading plate ends up ~2 mm above the specimen top so load
never transfers (stress ~= 0, ANOMALY_L3).

This module emits a PFC3D 9.0 command/script SEQUENCE that uses the verified
safe recipe instead:

    generate packing (no inflation) -> trim to geometry -> density/damp +
    model clean -> place walls matched to ACTUAL specimen extents -> install
    parallel bonds on the settled contact network -> gentle settle -> servo-load

It does NOT execute PFC (HL/itasca-mcp owns execution). It produces a
versioned, reviewable command script and a manifest with the exact geometry
and caveats, so the agent never has to hand-author the fragile sequence.

CLI:
    python specimen_builder.py '{"geometry":"cylinder","radius_m":0.025,
        "height_m":0.100,"ball_radius_m":0.002,"contact_model":"linearpbond",
        "pb_ten":4e6,"pb_coh":4e7,"pb_fa":30,"emod":1e10,"kratio":2.5}'
"""

from __future__ import annotations

import hashlib
import json
import sys
from typing import Any, Dict, List

SUPPORTED_GEOMETRIES = ("cylinder", "box")
SUPPORTED_CONTACT_MODELS = ("linearpbond", "linear")


def _validate(cfg: Dict[str, Any]) -> List[str]:
    errs: List[str] = []
    geom = cfg.get("geometry", "cylinder")
    if geom not in SUPPORTED_GEOMETRIES:
        errs.append("geometry must be one of %s" % (SUPPORTED_GEOMETRIES,))
    cm = cfg.get("contact_model", "linearpbond")
    if cm not in SUPPORTED_CONTACT_MODELS:
        errs.append("contact_model must be one of %s" % (SUPPORTED_CONTACT_MODELS,))
    for key in ("radius_m", "height_m", "ball_radius_m"):
        v = cfg.get(key)
        if not isinstance(v, (int, float)) or v <= 0:
            errs.append("%s must be a positive number" % key)
    # geometry sanity: height must exceed ~2 ball diameters, radius ~5 balls
    r = cfg.get("radius_m", 0); h = cfg.get("height_m", 0); br = cfg.get("ball_radius_m", 0)
    if all(isinstance(x, (int, float)) and x > 0 for x in (r, h, br)):
        if r < 5 * br:
            errs.append("radius_m too small for ball_radius_m (need >= 5 balls across)")
        if h < 4 * br:
            errs.append("height_m too small for ball_radius_m (need >= 2 ball diameters)")
    return errs


def build(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Return {script, manifest, warnings}. Pure: no PFC execution."""
    errs = _validate(cfg)
    if errs:
        return {"script": "", "manifest": {}, "warnings": [], "errors": errs}

    r = float(cfg["radius_m"]); h = float(cfg["height_m"]); br = float(cfg["ball_radius_m"])
    geom = cfg.get("geometry", "cylinder"); cm = cfg.get("contact_model", "linearpbond")
    emod = float(cfg.get("emod", 1e10)); kratio = float(cfg.get("kratio", 2.5))
    wall_name = str(cfg.get("wall_name", "load"))
    damping = float(cfg.get("damping", 0.7)); density = float(cfg.get("density", 2600))
    top_vel = float(cfg.get("top_velocity_m_s", 0.005))  # quasi-static by default

    lines: List[str] = []
    lines.append("# PFC3D 9.0 specimen — compact-and-cure (BUG-005 safe recipe)")
    lines.append("# Verified at PFC3D 9.0 GUI 2026-11-30; NOT a scientific validation.")
    lines.append("model new")
    lines.append("model domain extent %s" % " ".join(
        str(x) for x in (-2.5 * r, 2.5 * r, -2.5 * r, 2.5 * r, -br * 5, h + br * 10)))
    lines.append("model random 10001")
    lines.append("model large-strain on")  # 9.0 requires explicit (BUG-005 / behaviour diff)
    if cm == "linearpbond":
        pb_ten = float(cfg.get("pb_ten", 4e6)); pb_coh = float(cfg.get("pb_coh", 4e7))
        pb_fa = float(cfg.get("pb_fa", 30.0)); fric = float(cfg.get("fric", 0.5))
        lines.append(
            "contact cmat default model linearpbond method deformability emod %g kratio %g "
            "property pb_ten %g pb_coh %g pb_fa %g fric %g dp_nratio 0.7"
            % (emod, kratio, pb_ten, pb_coh, pb_fa, fric))
    else:
        lines.append("contact cmat default model linear method deformability emod %g kratio %g" % (emod, kratio))
    # Generate at target radius — NO inflation.
    lines.append("ball generate radius %g cubic box %g %g %g %g 0.0 %g"
                 % (br, -r, r, -r, r, h + br))
    lines.append("ball attribute density %g damp %g" % (density, damping))
    # Trim to cylinder if requested (Python side: delete balls outside radius).
    if geom == "cylinder":
        lines.append("# PY-SNIPPET (run via itasca_execute_code): delete balls with hypot(x,y) > radius_m")
        lines.append("#   for b in itasca.ball.list():")
        lines.append("#       p=b.pos()")
        lines.append("#       if (p[0]**2+p[1]**2)**0.5 > %g: b.delete()" % (r + 0.2 * br))
    lines.append("model clean")  # rebuild contact detection after geometry change
    # Walls matched to ACTUAL specimen extents (read z_max+r via ballarray.pos()).
    lines.append("# PY-SNIPPET: read zmin/zmax via ballarray.pos() and place walls at zmin-r, zmax+r")
    lines.append("wall generate name '%s' box %g %g %g %g %g %g"
                 % (wall_name, -r - br * 4, r + br * 4, -r - br * 4, r + br * 4,
                    -br * 2, h + br * 3))
    lines.append("# PY-SNIPPET: bwall.set_pos_z(zmin-r); twall.set_pos_z(zmax+r)")
    # Bond the settled contact network.
    if cm == "linearpbond":
        lines.append("contact cmat apply")  # install pb on existing contacts
        lines.append(
            "contact method bond gap 0.0 range contact type 'ball-ball'"
        )
        # ``method deformability`` sets only the linear stiffness.  Without
        # pb_deformability (or explicit pb_kn/pb_ks) the parallel bonds have
        # zero stiffness, which was the run-003 failure in the 2026-12-06
        # end-to-end validation.
        lines.append(
            "contact method pb_deformability emod %g kratio %g "
            "range contact type 'ball-ball'" % (emod, kratio)
        )
    lines.append("cycle 100")  # gentle settle, NO inflation -> contacts stay, bonds intact
    lines.append("# Servo-load: fix lateral+bottom vel=0 via wall.set_vel(); top wall vel_z=-%g" % top_vel)
    lines.append("# CORRECT bond-intact count: c.has_prop('pb_ten') and c.prop('pb_ten') > 0")
    lines.append("# Loading plate MUST touch specimen top; a gap => zero load (BUG-005).")

    script = "\n".join(lines) + "\n"
    manifest = {
        "recipe": "compact-and-cure",
        "geometry": geom, "radius_m": r, "height_m": h, "ball_radius_m": br,
        "contact_model": cm, "emod": emod, "kratio": kratio,
        "top_velocity_m_s": top_vel,
        "script_sha256": hashlib.sha256(script.encode("utf-8")).hexdigest(),
        "warnings": [
            "PY-SNIPPET lines require itasca_execute_code; do NOT copy them literally as PFC commands",
            "Loading rate default is quasi-static; using >=0.5 m/s gives rate effect, not valid UCS",
            "Freeze-thaw thermal phase change is NOT modelled; this builds the mechanical baseline",
            "verification=NOT_VERIFIED: command recipe is live-verified, not a scientific validation",
        ],
    }
    return {"script": script, "manifest": manifest, "warnings": manifest["warnings"], "errors": []}


def main() -> int:
    try:
        cfg = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
    except json.JSONDecodeError:
        print(json.dumps({"error": "invalid JSON arg"}, ensure_ascii=False))
        return 2
    print(json.dumps(build(cfg), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
