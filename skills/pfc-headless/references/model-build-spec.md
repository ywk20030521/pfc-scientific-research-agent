# Model Build Spec and Compiler

A formal Run must not ask the Agent to author PFC commands. The Agent supplies
scientific decisions in a `ModelBuildSpec`; the plugin compiles a deterministic,
versioned command sequence and records its provenance.

## Tools

- `hl_compile_model` — compile a spec and return the commands, manifest and
  warnings. It never executes PFC.
- `hl_prepare_run` — accepts `build_spec`. The compiled commands replace the
  case's freeform `setup`, `solve` and sampling fields before the immutable Run
  snapshot is written.

A formal Run without `build_spec` is rejected with
`MODEL_BUILD_SPEC_REQUIRED` unless the case uses `restore_initial: true`.
`parameters.allow_freeform_model=true` is a diagnostic escape hatch for a
reviewed legacy script; it is not a normal scientific path.

## Spec 1.0.0 (recipe `bonded_specimen`)

```json
{
  "spec_version": "1.0.0",
  "recipe_id": "bonded_specimen",
  "dimension": 3,
  "seed": 10001,
  "geometry": {
    "shape": "cylinder",
    "radius_m": 0.025,
    "height_m": 0.100
  },
  "particles": {
    "radius_m": 0.002,
    "density_kg_m3": 2600.0,
    "damping": 0.7
  },
  "contact_model": {
    "type": "linearpbond",
    "emod_pa": 1.0e10,
    "kratio": 2.5,
    "friction": 0.5,
    "pb_tensile_pa": 4.0e6,
    "pb_cohesion_pa": 4.0e7,
    "pb_friction_deg": 30.0
  },
  "loading": {
    "axis": "z",
    "target_strain": 0.02,
    "duration_s": 100.0
  },
  "solve": {
    "settle_cycles": 1000,
    "segment_cycles": 5000,
    "max_segments": 10000
  },
  "sampling": {
    "interval_cycles": 5000,
    "capture_contacts": false,
    "fracture_observer": true
  }
}
```

`geometry.shape` may be `cylinder` (`radius_m`) or `box` (`width_m`,
`depth_m`). The loading axis is `z` in recipe 1.0.0. The top wall velocity is
derived from `target_strain * height_m / duration_s`; `duration_s` is the
`model solve time` accumulated during loading.

## Compiled sequence

1. `model new`, domain, seed, large-strain.
2. `contact cmat default model linearpbond ...` with the supplied parameters.
3. `ball generate ... cubic box ...` (non-overlapping, fully inside the box).
4. Cylinder only: `ball delete range cylinder ... not`.
5. Density/damping, `model clean`.
6. Two polygonal platens at `z=0` and `z=height_m`.
7. After setup, `build_adjust_walls` moves both platens onto the actual
   particle envelope (`min(z-r)`, `max(z+r)`) and re-applies the loading
   velocity from the measured height. This closes the cubic-packing plate gap
   without a hand-written Python snippet.
8. `contact cmat apply`, `contact method bond gap 0.0` on ball-ball contacts,
   then `contact method pb_deformability emod kratio` so the parallel bonds get
   their stiffness (`method deformability` only sets the linear part).
9. Settle cycles, bottom fixed, top velocity applied.
10. `model solve time duration_s`, segmented by `solve.segment_cycles`.

Cubic packing is deterministic but anisotropic. It is a mechanical baseline,
not a calibrated geological fabric. A target-porosity recipe must be a new
versioned recipe, not an Agent-authored deviation.

## Error taxonomy

- `MODEL_SPEC_SCHEMA`, `MODEL_SPEC_TYPE`, `MODEL_SPEC_RANGE`,
  `MODEL_SPEC_UNKNOWN_FIELD` — malformed input.
- `MODEL_SPEC_VERSION_UNSUPPORTED`, `MODEL_RECIPE_UNKNOWN`,
  `MODEL_RECIPE_UNSUPPORTED_DIMENSION`, `MODEL_RECIPE_UNSUPPORTED_AXIS` —
  unsupported recipe capability.
- `MODEL_GEOMETRY_INVALID`, `MODEL_PARTICLE_SIZE_INVALID`,
  `MODEL_CONTACT_MODEL_INVALID`, `MODEL_LOADING_INVALID`,
  `MODEL_SAMPLING_INVALID` — scientifically inconsistent parameters. These
  return to the operator; the plugin must not patch them silently.

A compile failure is an assumption/decision problem. It is never a reason to
ask the Agent to rewrite PFC syntax.

## Provenance

The Run records `build_provenance` with `spec_sha256`, `commands_sha256`,
`recipe_id`, `recipe_version`, `estimated_ball_count`, warnings and the full
command sequence. `input/build_manifest.json` is part of the immutable input
snapshot.
