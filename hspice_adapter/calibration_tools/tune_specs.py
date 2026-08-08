#!/usr/bin/env python3
"""Derive per-circuit bounds from measurement instead of picking one number.

A single uniform bound cannot work here: it has to clear the weakest topology's
ceiling (ldo_simple tops out at 34.8 dB) and therefore stops constraining the
strong ones (ldo_2's baseline already sits at 31.2 dB). The first proposal did
exactly that and left two circuits failing only on `pm2`, the one metric that
is not trustworthy.

So each bound is placed per circuit, from two measured quantities:

    target  = the value that makes that circuit's baseline fail TARGET_FAILS
              of its 12 corners  (difficulty is retained)
    cap     = its reachable ceiling at the worst corner, minus HEADROOM
              (the case stays solvable)

    bound   = min(target, cap)

Nothing here is chosen by taste; both inputs come from simulation.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")

TARGET_FAILS = 4
# Headroom below the measured single-objective ceiling.  That ceiling is what
# the box reaches when *only* that metric matters; a point that also has to
# satisfy the other four specs at twelve corners never gets near it.  One
# decade proved too little for ugf -- ldo_2 came 0.063 decades short of a
# bound set at ceiling/10 after 3000 evaluations -- so the allowance is 1.5.
HEADROOM = {"dcgain1": 8.0, "ugf1": 1.5, "vout_max": 0.05}   # dB, decades, volts
CIRCUITS = ["ldo_1", "ldo_2", "ldo_simple", "ldo_folded_cascode", "ldo_tb"]
NOMINAL_FLOOR = {"dcgain1": 40.0, "ugf1": 1.0e6}


def per_corner(base_all, circuit, metric):
    out = {}
    for corner, loads in base_all[circuit].items():
        m = {**loads["max"]["measures"], **loads["min"]["measures"]}
        v = m.get(metric)
        if v is not None and v == v:
            out[corner] = v
    return out


def main():
    base_all = json.loads((ROOT / "all_corners.json").read_text())
    cal = json.loads((ROOT / "calibrate.json").read_text())
    spec = {"corner_tier_per_circuit": {}, "nominal_tier": {}, "evidence": {}}

    print(f"{'circuit':20s} {'metric':9s} {'4th-worst':>11s} {'ceiling':>11s} "
          f"{'cap':>11s} {'bound':>11s}  baseline fails")
    for c in CIRCUITS:
        spec["corner_tier_per_circuit"][c] = {}
        spec["evidence"][c] = {}
        nom = {**base_all[c]["tt_nom"]["max"]["measures"],
               **base_all[c]["tt_nom"]["min"]["measures"]}
        for metric in ("dcgain1", "ugf1", "vout_max"):
            vals = per_corner(base_all, c, metric)
            if len(vals) < 12:
                print(f"{c:20s} {metric:9s} baseline missing at "
                      f"{12 - len(vals)} corner(s)")
            srt = sorted(vals.values())
            kth = srt[min(TARGET_FAILS - 1, len(srt) - 1)]
            ceil = cal[c][metric]["reachable_ceiling"]
            if metric == "vout_max":
                # regulation accuracy, not a distribution percentile: hold the
                # output within 10 % of what this design actually regulates to
                # at nominal.  Deriving it from the corner spread instead makes
                # a whole cluster of corners flip at once (11/12 in one case).
                target = 0.90 * nom.get("vout_max", srt[-1])
                cap = ceil - HEADROOM[metric]
            elif metric == "ugf1":
                target = kth * 1.05
                cap = ceil / (10 ** HEADROOM[metric])
            else:
                target = kth + 0.5
                cap = ceil - HEADROOM[metric]
            bound = min(target, cap)
            nfail = sum(1 for v in vals.values() if not v > bound)
            spec["corner_tier_per_circuit"][c][metric] = bound
            spec["evidence"][c][metric] = {
                "baseline_per_corner_sorted": [round(v, 6) for v in srt],
                "kth_worst": kth, "ceiling_at_worst": ceil,
                "cap_from_ceiling": cap, "bound": bound,
                "baseline_fails": nfail,
            }
            print(f"{c:20s} {metric:9s} {kth:11.5g} {ceil:11.5g} "
                  f"{cap:11.5g} {bound:11.5g}  {nfail}/12")

    # nominal tier: keep the circuit a working regulator, but never above what
    # its own baseline already achieves at tt_nom
    for c in CIRCUITS:
        m = {**base_all[c]["tt_nom"]["max"]["measures"],
             **base_all[c]["tt_nom"]["min"]["measures"]}
        spec["nominal_tier"][c] = {
            "dcgain1": min(NOMINAL_FLOOR["dcgain1"], m.get("dcgain1", 0) - 0.5),
            "ugf1": min(NOMINAL_FLOOR["ugf1"], m.get("ugf1", 0) / 1.05),
            "_baseline_at_tt_nom": {k: m.get(k) for k in
                                    ("vout_max", "dcgain1", "ugf1", "pm1", "pm2")},
        }
    print("\nnominal tier (tt_nom, keeps the circuit functional):")
    for c, d in spec["nominal_tier"].items():
        print(f"  {c:20s} dcgain1 > {d['dcgain1']:.4g} dB   ugf1 > {d['ugf1']:.4g} Hz")

    # Difficulty is the union across metrics, not any single one: a circuit
    # whose gain is ceiling-limited can still be a hard case on bandwidth.
    print("\nunion of failing corners per circuit (this is the real difficulty):")
    for c in CIRCUITS:
        bad = set()
        for metric, bound in spec["corner_tier_per_circuit"][c].items():
            for corner, v in per_corner(base_all, c, metric).items():
                if not v > bound:
                    bad.add(corner)
        spec["evidence"][c]["_union_failing_corners"] = sorted(bad)
        print(f"  {c:20s} {len(bad):2d}/12   {', '.join(sorted(bad))}")

    (ROOT / "proposed_specs_v2.json").write_text(json.dumps(spec, indent=1))
    print(f"\nwrote {ROOT / 'proposed_specs_v2.json'}")


if __name__ == "__main__":
    main()
