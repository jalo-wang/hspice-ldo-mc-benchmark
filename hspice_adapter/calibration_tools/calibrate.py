#!/usr/bin/env python3
"""Measure what each circuit can actually do, so the spec set can be derived.

The point of this benchmark is to force multi-PVT optimisation under a yield
constraint.  For that, four things have to hold at once:

  1. a feasible point exists                      -> otherwise it is unsolvable
  2. the committed baseline fails                 -> otherwise nothing to optimise
  3. a corner-only optimiser fails                -> otherwise multi-PVT is untested
  4. a mismatch-blind optimiser fails             -> otherwise yield is untested

The current numbers guarantee none of them.  This script measures the two
quantities every sensible bound has to sit between:

  * the baseline's value at its own worst corner  (what we must be below)
  * the best value reachable there at all         (what we must be under)

A bound placed between them, with margin, makes the case hard but solvable.
Ranges are left at their declared values -- where the reachable ceiling is
too low, the honest fix is the spec, not an eightfold widening of fin count.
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
import retune3      # noqa: E402

METRICS = ["vout_max", "dcgain1", "ugf1", "pm1", "pm2"]
MARGIN = {"vout_max": 0.03, "dcgain1": 6.0, "ugf1": 3.0, "pm1": 12.0, "pm2": 12.0}
#            volts        dB          x-factor    degrees   degrees


class One:
    """Maximise one metric at one corner over the declared box."""

    def __init__(self, c, corner, metric):
        self.c, self.corner, self.metric = c, corner, metric
        self.n, self.best = 0, (-1e9, None)

    def x_of(self, p):
        return [(p[k] - self.c.lo[k]) / (self.c.hi[k] - self.c.lo[k]) for k in self.c.vars]

    def __call__(self, x):
        self.n += 1
        p = {k: self.c.lo[k] + max(0.0, min(1.0, xi)) * (self.c.hi[k] - self.c.lo[k])
             for k, xi in zip(self.c.vars, x)}
        res = retune3.evaluate_subset(self.c, p, [self.corner])
        v = res.get(self.corner, {}).get(self.metric)
        if v is None or v != v:
            return -1e6
        if v > self.best[0]:
            self.best = (v, p)
        return v


def de(obj, budget, rng, seeds):
    d = len(obj.c.vars)
    npop = max(16, min(4 * d, 40))
    pop = [obj.x_of(s) for s in seeds][:npop]
    while len(pop) < npop:
        pop.append([rng.random() for _ in range(d)])
    fit = [obj(x) for x in pop]
    while obj.n < budget:
        for i in range(npop):
            if obj.n >= budget:
                break
            a, b, c3 = rng.sample([j for j in range(npop) if j != i], 3)
            jr = rng.randrange(d)
            t = [max(0.0, min(1.0, pop[a][k] + 0.8 * (pop[b][k] - pop[c3][k])))
                 if (rng.random() < 0.9 or k == jr) else pop[i][k] for k in range(d)]
            f = obj(t)
            if f >= fit[i]:
                pop[i], fit[i] = t, f
    return obj.best


def main():
    which = sys.argv[2].split(",")
    budget = int(sys.argv[3]) if len(sys.argv) > 3 else 400
    base_all = json.loads((ROOT / "all_corners.json").read_text())
    out = {}
    for name in which:
        print(f"\n=== {name} ===", flush=True)
        c = retune.Circuit(name)
        base = dict(c.default)
        corners = base_all[name]
        rec = {}
        for m in METRICS:
            vals = {k: corners[k]["max"]["measures"].get(m,
                    corners[k]["min"]["measures"].get(m)) for k in corners}
            vals = {k: v for k, v in vals.items() if v is not None and v == v}
            if not vals:
                print(f"  {m:10s} baseline never measured", flush=True)
                continue
            worst_corner = min(vals, key=vals.get)
            base_worst = vals[worst_corner]
            rng = random.Random(5150)
            obj = One(c, worst_corner, m)
            ceil_v, ceil_p = de(obj, budget, rng, [base])
            rec[m] = {"worst_corner": worst_corner, "baseline_at_worst": base_worst,
                      "reachable_ceiling": ceil_v, "evals": obj.n}
            print(f"  {m:10s} worst corner {worst_corner:12s} "
                  f"baseline {base_worst:11.4g}   ceiling {ceil_v:11.4g}   "
                  f"span {ceil_v - base_worst:+.4g}", flush=True)
        out[name] = rec
        (ROOT / "calibrate.json").write_text(json.dumps(out, indent=1))

    print("\n=== A BOUND HAS TO SIT BETWEEN THESE TWO ===")
    print(f"{'circuit':20s} {'metric':10s} {'worst corner':13s} "
          f"{'baseline':>12s} {'ceiling':>12s}  proposed")
    for name, rec in out.items():
        for m, d in rec.items():
            b, cl = d["baseline_at_worst"], d["reachable_ceiling"]
            if m == "ugf1":
                prop = cl / MARGIN[m]
            else:
                prop = cl - MARGIN[m]
            ok = "" if b < prop < cl else "   <-- no room"
            print(f"{name:20s} {m:10s} {d['worst_corner']:13s} "
                  f"{b:12.4g} {cl:12.4g}  {prop:.4g}{ok}")


if __name__ == "__main__":
    main()
