# PFC3D 9.0 Command and API Pitfalls

This reference combines live observations from a **real PFC3D 9.0 GUI engine**
(`pfc3d9_gui.exe`, embedded Python 3.10.5, bridge 0.6.17) with checks against
the PFC 9.0 command and Python API documentation. These are software usage
facts, not scientific validation.

## 1. parallel-bond friction angle is `pb_fa`, not `pb_fric` (BUG-002)

WRONG (fails live):
```
contact cmat default model linearpbond property pb_fric 30.0
```
Error: `Unused extra parameter (pb_fric)` / `Bad conversion of parameter (pb_fric)`.

CORRECT:
```
contact cmat default model linearpbond method deformability emod 1.0e10 kratio 2.5 \
  property pb_ten 4.0e6 pb_coh 4.0e7 pb_fa 30.0 fric 0.5 dp_nratio 0.7
...
contact cmat apply
contact method bond gap 0.0 range contact type 'ball-ball'
contact method pb_deformability emod 1.0e10 kratio 2.5 \
  range contact type 'ball-ball'
```
Verified valid pb_* properties on 9.0: `pb_ten`, `pb_coh`, `pb_fa`, `pb_kn`, `pb_ks`.
Note: in CV surrogate reports `pb_fric` is an internal feature-label name and is
legitimate there — do NOT rename those labels; only use `pb_fa` in PFC commands.

**Do not stop at `method deformability` (run-003 failure, 2026-12-06).**
`method deformability` sets only the linear contact stiffness; the parallel bond
keeps `pb_kn`/`pb_ks` at 0. The specimen is then bonded but has no bond
stiffness, and every gate can still pass. Set the bond stiffness explicitly with
`contact method pb_deformability emod E kratio K` after `contact method bond`
(or `property pb_kn/pb_ks`), as in PFC's own `parallel_bonded.dat` example.

## 2. ball radius: attribute vs property, and the Python setter (BUG-003)

WRONG (each fails live):
- `ball property radius 0.00202` — radius is NOT a property; error `Unused extra parameter (radius)`.
- `ball attribute radius 0.002 multiply 1.02` — `multiply` modifier rejected on this 9.0 build (`Unused extra parameter (multiply)`).
- `b.radius = new_r` in Python — `Ball.radius` is read-only (`AttributeError: ... is read-only`).

CORRECT:
- Command form: `ball attribute radius <f>` (modifier `replace` is default).
- Python form: `for b in itasca.ball.list(): b.set_radius(b.radius()*factor)`.
- After any geometry change: `model clean` to rebuild contact detection.

Also: `ball property density 2600` is valid (density IS a property here), while
`ball attribute density 2600 damp 0.7` is the common attribute form.

## 3. contact type / bond introspection (BUG-004)

WRONG:
- `c.type()` — no such method on 9.0 contacts (`AttributeError`).
- `hasattr(c, 'pb_ten')` — always False even on a bonded contact; misleading.

CORRECT:
- Contact kind is encoded in the class: `type(c).__name__` → `BallBallContact`,
  `BallFacetContact`, etc.
- Property presence: `c.has_prop('pb_ten')`; value: `c.prop('pb_ten')`.
- Intact parallel bond check: `c.has_prop('pb_ten') and c.prop('pb_ten') > 0`.
  A broken bond keeps `pb_ten` as a prop but its strength is 0 — counting with
  `has_prop` alone OVERCOUNTS intact bonds.

## 4. specimen forming: compact-and-cure, not expand-and-free-cycle (BUG-005)

WRONG (reproduces L3 anomaly): generate a cubic packing, inflate ball radius by
2%, then free-cycle. Overlaps spring apart, balls rearrange, parallel bonds
tear (2961 → 427 intact), the specimen slumps and the loading plate ends up
~2 mm above the specimen top → load never transfers, stress ≈ 0.

CORRECT (verified to build a stable bonded specimen):
1. Generate cubic/hexagonal packing at the target radius (no inflation).
2. Trim to geometry (e.g. cylinder) by deleting balls outside the radius.
3. `ball attribute density <f> damp 0.7`; `model clean`.
4. Place walls matched to the ACTUAL specimen extents: top face at
   `z_max(ball centers) + r`, bottom at `z_min - r` (read via `ballarray.pos()`).
5. `contact cmat default model linearpbond ...`; `contact cmat apply` on
   existing contacts, then activate the bond:
   ```
   contact method bond gap 0.0 range contact type 'ball-ball'
   ```
   `contact cmat apply` alone assigns the model but does not create bonds.
6. Gentle settle (`cycle ~100`) with NO inflation; contact count stays/grows,
   bonds stay intact.
7. Only then servo-load: fix lateral + bottom wall velocities to 0
   (`wall.set_vel((0,0,0))`), move the top wall at a controlled velocity.

Key: the loading plate must touch the specimen top; a gap means zero load.

## 5. PFC3D 9.0 behaviour differences (general)

- `model large-strain on|off` MUST be set explicitly before `cycle`; older
  builds defaulted it. Without it: `ValueError: Strain calculation mode is not specified`.
- `wall fix` command does not exist. Use Python `wall.set_vel()` and
  `wall.set_spin()`.
- `ballarray` has no `pos_x`/`pos_y`/`pos_z`; use `ballarray.pos()[:, i]`.
- Wall names from `wall generate ... name 'X' box ...` are `XBottom`, `XTop`,
  `XLeft`, `XRight`, `XFront`, `XBack`; wall names must be quoted in the command.
- `wall generate ...` name token must be quoted (`name 'load' ...`).

## 6. Loading-rate caveat (science, not software)

A 0.5 m/s top-wall velocity produced a monotonically rising stress (242 MPa)
with no bond failure — a rate effect, not a valid UCS. For quantitative UCS use
a quasi-static rate and a proper failure criterion; do NOT report such peak
stress as a material strength. This is a scientific-caveat note, not a pass.

## 7. Bond activation and Python API signatures

- `contact cmat apply` assigns the contact model. To activate a parallel bond,
  follow it with:
  ```
  contact method bond gap 0.0 range contact type 'ball-ball'
  ```
- `wall.set_vel(value: vec)` accepts one vector. Use
  `wall.set_vel((x, y))`; two separate scalar arguments are not part of the
  PFC 9.0 Python API.
- `Facet.active()` and `Facet.set_active()` use activity codes:
  `0 = both sides active`, `1 = top side active`, `-1 = bottom side active`,
  and `2 = neither side active`. Do not interpret `0` as inactive.
- `wall generate` accepts `id` and `name` as keywords that must precede the
  shape and its sub-keywords. They are not positional arguments to
  `wall create ... vertices`.

## 8. Ball generation capacity is geometry-dependent

PFC has no fixed maximum ball count for `ball generate`. The feasible count
depends on specimen volume, radius distribution, target porosity and packing
geometry. A non-overlapping `ball generate` can fail for one dense
configuration while `ball distribute` plus controlled overlap relaxation is
appropriate for another. Treat any observed count as a scenario result, not an
engine-wide limit.
