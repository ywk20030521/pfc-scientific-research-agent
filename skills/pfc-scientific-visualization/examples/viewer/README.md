# Viewer Examples

## Real-data reference case is not bundled

The former `../reference_3d_case/confined_break_6k/` fixture (about 38 MB) is no
longer committed, to keep clones and plugin packages small. It remains
available in the repository history before the 1.5.0 cleanup commit. It was a
complete PFC3D case with 6379 real balls, six finite walls, 19 real frames and
3721 real FISH bond-break events with endpoint Ball IDs.

## Full-capability regression dataset

`../build_fullcapability_mock.py` generates `standardized_data/FullCapability_Mock/`,
a MOCK contract that exercises every Viewer channel. It uses the real headless
converter field names plus explicitly labeled MOCK extensions to test bond
rendering and dynamic cracks. Rebuild and run the kernel with:

```bash
python examples/build_fullcapability_mock.py
PYTHONPATH=scripts python scripts/run_pipeline.py \
  --input examples/standardized_data/FullCapability_Mock \
  --output <AnalysisResult> --title "PFC-SV Full-Capability Mock"
```

Note: real headless deliveries now emit fracture endpoint Ball IDs and wall
face facets after the 2026-11-23 patches. A standalone bond array remains
`NOT_CAPTURED`. The mock still exercises the full-capability Viewer path and is
kept as a regression fixture.

## Other data example

`../standardized_data/Mock_Experiment/` is the small 4-frame data-contract
example. It is unchanged and still runs through `run_pipeline.py`.
