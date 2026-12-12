"""P0: build the frozen group/metadata table for PFC300 v1.0.

PFC300 is a 300-record numerical PFC parameter scan.  Several parameter
vectors are exact or near duplicates (normalised L2 <= 1%), and the published
180/60/60 split lets some of them cross train/test.  This script assigns a
stable group id so every downstream split can keep a group together.

Output: training/PFC300_metadata_v1_0.csv (300 rows, one per record).
The canonical PFC300.csv is NOT modified, so its published SHA-256 stays valid.
"""

from __future__ import annotations

import csv
import os
import sys
from typing import Dict, List, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import train_pfc300_surrogate as t  # noqa: E402
from pfc_calibration import pr0_audit as p0  # noqa: E402

OUT = os.path.join(t.ROOT, "training", "PFC300_metadata_v1_0.csv")
COLUMNS = [
    "sample_id", "csv_row_id", "group_id", "group_size", "leakage_group",
    "near_dup_group_core5", "near_dup_group_full10",
    "fidelity", "contact_model", "data_version", "source_record", "notes",
]


def _group_maps(samples) -> Tuple[Dict[str, str], Dict[str, str], Dict[str, int]]:
    """Union core5 and full10 near-duplicate groups into one stable group id."""
    n = len(samples)
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    idx = {s.sample_id: i for i, s in enumerate(samples)}
    per_set: Dict[str, Dict[str, str]] = {}
    for label, feats in (("core5", t.FEATURE_SETS["core5"]),
                         ("full10", t.FEATURE_SETS["full10"])):
        dup = p0.duplicate_groups(samples, feats)
        mapping: Dict[str, str] = {}
        for k, group in enumerate(sorted(dup["groups"], key=lambda g: idx[g[0]]), 1):
            gid = "%s%02d" % ("C" if label == "core5" else "F", k)
            for sid in group:
                mapping[sid] = gid
                for other in group:
                    union(idx[sid], idx[other])
        per_set[label] = mapping

    roots: Dict[int, List[str]] = {}
    for s in samples:
        roots.setdefault(find(idx[s.sample_id]), []).append(s.sample_id)
    group_id: Dict[str, str] = {}
    group_size: Dict[str, int] = {}
    for members in roots.values():
        members = sorted(members, key=lambda x: int(x[1:]))
        gid = ("G%03d" % int(members[0][1:])) if len(members) > 1 else ("S%03d" % int(members[0][1:]))
        for sid in members:
            group_id[sid] = gid
            group_size[sid] = len(members)
    return group_id, per_set, group_size


def build() -> List[Dict[str, object]]:
    samples = t.load_samples()
    if len(samples) != 300:
        raise ValueError("PFC300 must have 300 records, got %d" % len(samples))
    group_id, per_set, group_size = _group_maps(samples)
    rows = []
    for s in samples:
        rows.append({
            "sample_id": s.sample_id,
            "csv_row_id": int(s.sample_id[1:]),
            "group_id": group_id[s.sample_id],
            "group_size": group_size[s.sample_id],
            "leakage_group": "true" if group_size[s.sample_id] > 1 else "false",
            "near_dup_group_core5": per_set["core5"].get(s.sample_id, ""),
            "near_dup_group_full10": per_set["full10"].get(s.sample_id, ""),
            "fidelity": "NUMERICAL_PFC_SCAN",
            "contact_model": "PB_SJ_GBM_PFC3D",
            "data_version": "pfc300-v1.0",
            "source_record": "Zenodo21868039/PFC300.csv",
            "notes": "group by normalised-L2<=0.01 on core5+full10",
        })
    return rows


def main() -> int:
    rows = build()
    with open(OUT, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    multi = sum(1 for r in rows if r["leakage_group"] == "true")
    print("wrote %s" % OUT)
    print("rows=%d  records in multi-groups=%d  groups=%d" % (
        len(rows), multi, len({r["group_id"] for r in rows})))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
