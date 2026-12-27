# Model Build Spec and Compiler

## Compiler architecture and responsibilities

The compiler is an embedded subpackage of HL (`pfc_headless.script_compiler`).
Its responsibility is translating a host-designed experiment program
specification into PFC-runnable FISH / Python script bundles with exact parameter
provenance. It never starts PFC, creates Run directories, or writes ledgers.

Terms used in code and files:
- **Program specification**: `schema = "pfc.program_spec/1.0"` (or `stages` list
  without `recipe_id`), `plan_id`, free-text `experiment_type`, `dimension`,
  `seed`, explicit `parameters`, ordered `stages`, optional `execution` and
  `measurement` contract.
- **Script bundle**: `experiment.dat` (PFC data/FISH text runnable via
  `program call`), `experiment_driver.py` (uses official `itasca.command`), and
  `parameter_mapping.json`, returned under `compiled["bundle"]["scripts"]` with
  SHA-256 hashes and exportable via `write_script_bundle(compiled, dir)`.
- **ExecutionPlan** (`contract = "pfc.hl.execution_plan/1.0"`): a single-compilation,
  content-addressed plan produced by `build_execution_plan(program_spec)` for HL
  approval and Run preparation.

Invariants:

1. **Open experiment types.** `experiment_type` is a free label; there is no
   `recipe_id` whitelist for program specifications, and extra top-level fields
   do not trigger `MODEL_SPEC_UNKNOWN_FIELD`.
2. **No hidden parameter overrides.** Values come from stage fields or `${param}`
   references into `parameters`. Missing references raise
   `SPEC_PARAMETER_REFERENCE_MISSING`; unreferenced root numeric parameters are
   reported in `manifest.unreferenced_numeric_parameters`.
3. **Exact stage order.** HL's capture runner runs `setup` then `solve`; non-final
   `solve` stages are placed in order into `config_patch.setup` and the final
   `solve` stage becomes `config_patch.solve` for segmented capture.
4. **Manual evidence via Itasca MCP.** Use `plan_manual_queries(spec)` for exact
   query arguments (`software="pfc"`, `version="9.0"`). Pass responses as
   `manual_evidence` in the spec or via `manual_docs` / `manual_lookup`. Without
   manual evidence, status is `NOT_VERIFIED_OFFLINE` (never fake PASS).

## Single compilation in HL `prepare_project_case` / `hl_prepare_run`

Passing an `ExecutionPlan` dict (or path to `plan.json`) as `build_spec` makes HL
verify content-addressed integrity hashes (`HL_PLAN_INTEGRITY_MISMATCH` on tamper,
before any Run directory is created) and expand `config_patch` verbatim **without
calling `compile_spec` again**. Passing a raw program specification compiles once.

`manifest.loading_control` explicitly states whether HL reseats walls and
reapplies velocity (`HL_PLATEN_SEATING` when `build_adjust_walls=True`) or uses
only the compiled commands (`EXPLICIT_SPEC_COMMANDS` when `False`).

## Offline CLI

```bash
python -m pfc_headless.script_compiler preset --name triaxial_compression --out-dir ./plans/tri01
python -m pfc_headless.script_compiler plan --spec-file ./my_spec.json --out-dir ./plans/custom01
python -m pfc_headless.script_compiler verify-plan --plan ./plans/tri01/plan.json
```

## Legacy recipe presets (backward compatibility)

Legacy `ModelBuildSpec` dictionaries with `recipe_id` keep their historical
compiler path unchanged. Formal `hl_compile_model` and `hl_prepare_run` also
accept program specifications in `build_spec` without `allow_freeform_model`.

## Spec 1.0.0 recipes

`spec_version` is `1.0.0` for every recipe. `recipe_id` selects the geometry
and loading topology. An unknown `recipe_id` fails with
`MODEL_RECIPE_UNKNOWN` and lists the supported recipes.

### `bonded_specimen`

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
`depth_m`). The loading axis is `z`. The top wall velocity is derived from
`target_strain * height_m / duration_s`; `duration_s` is the `model solve time`
accumulated during loading.

### `bonded_specimen_2d`

The PFC2D counterpart: a rectangular specimen in the x-y plane, loaded along
`y`. `geometry.shape` must be `rectangle` (`width_m`, `height_m`); `cylinder`
and `box` are PFC3D-only and `rectangle` is PFC2D-only.

```json
{
  "spec_version": "1.0.0",
  "recipe_id": "bonded_specimen_2d",
  "dimension": 2,
  "seed": 10001,
  "geometry": {
    "shape": "rectangle",
    "width_m": 0.050,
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
    "axis": "y",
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

`loading.axis` must be `y` (the default). The compiled manifest records
`engine: pfc2d` and `dimension: 2`. A Run using this recipe must be bound to a
PFC2D Console instance, and `hl_prepare_run` rejects a build spec whose
dimension disagrees with the case or the instance
(`MODEL_RECIPE_ENGINE_MISMATCH`).

**Verification status:** the 2D command forms follow PFC2D 9.0 syntax (the
domain and wall-plane forms match the PFC2D Console smoke case), but this
specimen recipe has NOT been run on a live PFC2D Console in this package. The
compiler emits a warning, and the first Run must be treated as command-form
verification, not as evidence. PFC2D responses are planar with unit
out-of-plane thickness; they are not directly comparable with PFC3D or
laboratory values without a documented mapping.

### `brazilian_disc`

The disc lies in the x-y plane and its cylinder axis is z. Loading is a
diametral line load along `x` or `y`.

```json
{
  "spec_version": "1.0.0",
  "recipe_id": "brazilian_disc",
  "dimension": 3,
  "seed": 20261207,
  "geometry": {
    "shape": "cylinder",
    "radius_m": 0.025,
    "height_m": 0.025
  },
  "particles": {
    "radius_m": 0.0012,
    "density_kg_m3": 2500.0,
    "damping": 0.7
  },
  "contact_model": {
    "type": "linearpbond",
    "emod_pa": 1.0e10,
    "kratio": 2.0,
    "friction": 0.5,
    "pb_tensile_pa": 5.0e6,
    "pb_cohesion_pa": 1.0e7,
    "pb_friction_deg": 30.0
  },
  "loading": {
    "axis": "x",
    "target_strain": 0.01,
    "duration_s": 20.0
  },
  "solve": {
    "settle_cycles": 1000,
    "segment_cycles": 5000,
    "max_segments": 200
  },
  "sampling": {
    "interval_cycles": 5000,
    "capture_contacts": false,
    "fracture_observer": true
  }
}
```

`loading.axis` must be `x` or `y`. `target_strain` is the diametral strain:
the top velocity is `target_strain * (2 * radius_m) / duration_s`, not the
thickness-based strain used by `bonded_specimen`. The compiler warns when the
thickness/diameter ratio is outside 0.2–1.0; a ratio near 0.5 is conventional.

## Compiled sequence

1. `model new`, domain, seed, large-strain. The domain uses 6 extents in
   PFC3D and 4 extents in PFC2D.
2. `contact cmat default model linearpbond ...` with the supplied parameters,
   including an explicit parallel-bond stiffness:
   `pb_kn = emod / (2 * r)` and `pb_ks = pb_kn / kratio`. PFC's parallel-bond
   properties `pb_kn`/`pb_ks` are stiffness per unit area (stress/displacement,
   Pa/m); PFC multiplies them by the bond area `A = pi * r^2`, so the bond
   effective modulus `pb_emod = pb_kn * (r1 + r2)` equals `emod` for
   equal-radius ball-ball bonds with `L = 2r` (PFC 9.0 linearparallelbond
   `pb_deformability` sets `pb_kn = emod / (r1 + r2)`). Do NOT pass the
   force/displacement stiffness `E*A/L`; that is ~2.2e5 times softer for
   r = 1.2 mm and lets a loaded disc squeeze out and lose platen contact
   (observed live: both platen forces collapsed to zero at cycle 18,000).
   PFC3D 9.0's `method deformability` derives only the linear contact
   stiffness; without `pb_kn`/`pb_ks` every bond is created with zero
   stiffness, so the specimen carries no load and no bond ever breaks
   (observed on a live PFC3D 9.0 pilot: 0 N through 9,269 bonds). The measured
   values are recorded in `manifest.bond_stiffness`.
3. `ball generate ... cubic box ...` (non-overlapping, fully inside the box).
   Cubic neighbours can sit a few ulps above exact tangency (measured up to
   1.3e-18 m for r = 1.2 mm); `brazilian_disc` therefore sets
   `contact cmat proximity r*1e-12` before `model clean` so those contacts are
   detected.
4. Cylinder only: `ball delete range cylinder ... not`.
5. Density/damping, `model clean` (with the proximity above, the disc packs
   every cubic neighbour).
6. Two platens:
   - `bonded_specimen`: polygonal walls at `z=0` and `z=height_m`.
   - `bonded_specimen_2d`: `wall generate ... plane position (0,y) dip 0` at
     `y=0` and `y=height_m`.
   - `brazilian_disc`: polygonal walls at the two tangent planes
     `+/- radius_m` on the load axis, spanning the disc thickness and the
     orthogonal in-plane direction.
7. After setup, `build_adjust_walls` moves both platens onto the actual
   particle envelope along `load_axis` (`min(p-r)`, `max(p+r)`) and re-applies
   the loading velocity from the measured length. This closes the
   cubic-packing plate gap without a hand-written Python snippet.
8. `contact cmat apply`, `contact method bond gap 0.0` (or the disc proximity)
   on ball-ball contacts.
9. Settle cycles, bottom fixed, top velocity applied on the load axis
   (`velocity (0,0,0)` in PFC3D, `velocity (0,0)` in PFC2D).
10. `model solve time duration_s`, segmented by `solve.segment_cycles`.

The compiled output records `load_axis` and `build_loading.axis`; the capture
layer uses them to resolve platen roles and to re-apply the velocity. A
Brazilian run therefore produces the same `top_force_magnitude` /
`bottom_force_magnitude` channels as an axial run, and BTS is computed by the
analysis layer as `2P/(pi*D*T)`.

Cubic packing is deterministic but anisotropic. It is a mechanical baseline,
not a calibrated geological fabric. A target-porosity recipe must be a new
versioned recipe, not an Agent-authored deviation.

The Brazilian recipe completed a real PFC3D 9.0 Run (2026-12-07, φ50×25 mm,
3,674 balls, 465,000 cycles, 94 frames) and its standardized delivery passed
`hl_verify_data` with every contract check. That verifies the compiled command
form and the capture/delivery path: `REAL_ENV_VERIFIED` for the mechanics.
Scientific claims are still `NOT_VERIFIED` — the pilot used a rate-affected
loading (0.1 s, strain rate 0.1/s) and the specimen did not reach bond
failure, so it produced no BTS result.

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
- `MODEL_RECIPE_ENGINE_MISMATCH` — the compiled dimension disagrees with the
  bound case or the instance engine type. The Run is not prepared.

A compile failure is an assumption/decision problem. It is never a reason to
ask the Agent to rewrite PFC syntax.

## Provenance

The Run records `build_provenance` with `spec_sha256`, `commands_sha256`,
`recipe_id`, `recipe_version`, `estimated_ball_count`, warnings and the full
command sequence. `input/build_manifest.json` is part of the immutable input
snapshot.
