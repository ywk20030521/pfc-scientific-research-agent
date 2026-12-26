# assets

Reserved for output resources that are consumed or reproduced as artifacts,
not loaded into context on demand. Current content:

- `reports/surrogate_verification_2026-11-28.json` — raw verification results
  for the surrogate-model check (2026-11-28). The human-readable interpretation
  lives in `references/PFC-CV-surrogate-training-report.md`.

Keep large generated data out of `SKILL.md` and `references/`.

- `reports/sensitivity_2026-12-16.json` — CV-PR1 sensitivity by separated spaces: independent Morris/Sobol (raw + CI + convergence + true second-order), correlated conditional sensitivity/Shapley, collinearity and PR0 SVD cross-check on PFC300.
- `reports/surrogate_benchmark_2026-12-16.json` — CV-PR2 nested grouped 5-seed benchmark (dev selection / independent calibration / outer test), generalization status and gate.
- `reports/model_registry_2026-12-16.json` — CV-PR2 ModelCard registry (6 cards; quadratic ridge / RBF kernel ridge / GP mean × core5/full10).
- `reports/pr3_inversion_benchmark_2026-12-16.json` — CV-PR3 model-agnostic multi-model pseudo-oracle inversion benchmark (normalised coordinates, J2 lambda sensitivity, local effective rank, cluster stability).
- `reports/bo_benchmark_2026-12-16.json` — CV-PR4 offline pseudo-oracle BO benchmark (random/LHS/interval_conservative/interval_optimistic; eta + speedup; offline vs real PFC efficiency labels separated).
- `reports/pareto_2026-12-17.json` — CV-PR5 offline Pareto benchmark on PFC300 (preregistered reference point [1.0,1.0,1.0] + hard E cap 0.5 under relative-error normalization; hard constraints separated from soft objectives with `INFEASIBLE_HARD_CONSTRAINT` diagnostics; exact per-generation hypervolume curve against the fixed reference point; external nondominated archive; multi-dimensional identifiability components; 18 cases, seeds 42/49/61).
- `reports/explainability_2026-12-17.json` — CV-PR5 surrogate-only explainability (PDP-1D per core5 feature vs direct model averaging, seeded permutation importance per response, local attribution vs range-center reference with interaction residual, SHAP optional-dependency degradation); all outputs carry the model-attribution-not-causal disclaimer.
- `reports/pr6_readiness_2026-12-17.json` — CV-PR6 final-stage readiness gate: data-asset inventory, OPERATION_PERMIT / locked-preregistered-protocol artifact validation, E1-E4 gate status (currently all missing → NOT_READY), authorized-session execution runbook; real PFC E2E `NOT_RUN`.
- `permits/` + `protocols/` — reserved drop points for the future authorized session: `OPERATION_PERMIT_*.json` (validated against `closure.OperationPermit`) and `PREREGISTERED_PROTOCOL_*.json` (must be locked with a content hash and registered BEFORE any validation run).
