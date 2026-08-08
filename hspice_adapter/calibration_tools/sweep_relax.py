#!/usr/bin/env python3
"""Smallest relaxation of the fin-count ceilings that makes the spec reachable.

Opening the ceilings 8x showed both circuits *can* reach the gain bound, but
the optimiser spent the whole allowance because more gain is always better.
That answers "is it reachable", not "how little is enough".  So sweep the
factor and report the gain ceiling at each, which is the number to take to
the benchmark maintainer.

Reported alongside: how much headroom above the bound each factor buys.
ldo_folded_cascode needed roughly 12 dB of headroom above its 40 dB bound
before a point satisfying all 12 corners *and* mismatch existed, so a factor
that only just reaches 40 dB is not expected to be enough.
"""
from __future__ import annotations

import json
import os
import random
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "benchmark"))
sys.path.insert(0, str(ROOT / "hspice_adapter"))

import retune       # noqa: E402
import ceiling      # noqa: E402

FACTORS = [1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0]
FROZEN = ("C_LOAD",)


def main():
    which = sys.argv[2].split(",")
    budget = int(sys.argv[3]) if len(sys.argv) > 3 else 600
    out = {}
    for name in which:
        corner, metric, bound = ceiling.BINDING[name]
        print(f"\n=== {name}: {metric} ceiling at {corner} vs fin-count relaxation ===",
              flush=True)
        rows = []
        for f in FACTORS:
            rng = random.Random(1234)
            obj = ceiling.Ceiling(name)
            touched = {}
            for k in obj.c.vars:
                if k.upper().startswith("N_") and k not in FROZEN:
                    touched[k] = obj.c.hi[k]
                    obj.c.hi[k] = obj.c.hi[k] * f
            base = dict(obj.c.default)
            seeds = [base, {k: obj.c.hi[k] for k in obj.c.vars}]
            v, p, row = ceiling.de(obj, budget, rng, seeds)
            used = {k: p[k] / old for k, old in touched.items() if p[k] > old * 1.001}
            rows.append({"factor": f, "reachable": v, "headroom": v - bound,
                         "used": used, "params": p})
            tag = "OK " if v >= bound else "no "
            umax = max(used.values(), default=1.0)
            print(f"  x{f:<4g} {metric} = {v:7.3f} dB   headroom {v - bound:+7.3f}  "
                  f"{tag}  (largest ceiling actually used: x{umax:.2f})", flush=True)
        out[name] = {"corner": corner, "metric": metric, "bound": bound, "rows": rows}
        (ROOT / "sweep_relax.json").write_text(json.dumps(out, indent=1))

    print("\n=== SUMMARY: smallest factor reaching the bound, and reaching +12 dB ===")
    for name, d in out.items():
        hit = next((r["factor"] for r in d["rows"] if r["reachable"] >= d["bound"]), None)
        comf = next((r["factor"] for r in d["rows"]
                     if r["reachable"] >= d["bound"] + 12), None)
        print(f"{name:20s} reaches {d['bound']:.0f} dB at x{hit}   "
              f"reaches +12 dB headroom at x{comf}")


if __name__ == "__main__":
    main()
