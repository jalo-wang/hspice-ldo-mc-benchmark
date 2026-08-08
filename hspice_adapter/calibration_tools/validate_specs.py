#!/usr/bin/env python3
"""Check the proposed requirement set actually behaves like a benchmark.

Four properties have to hold, and a proposal that is merely "reasonable
looking" is worth nothing without them:

  1. a feasible point exists inside the declared variable box
  2. the committed baseline fails
  3. difficulty is retained -- the baseline fails at several corners, not one
  4. the bound sits strictly between the measured baseline and the measured
     ceiling at the worst corner

Property 1 is the expensive one and is checked by actually searching.
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
SPECFILE = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("/tmp/proposed_specs.json")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "benchmark"))
sys.path.insert(0, str(ROOT / "hspice_adapter"))

import retune       # noqa: E402
import retune3      # noqa: E402

SPEC = json.loads(SPECFILE.read_text())
CT = SPEC["corner_tier_per_circuit"]
NT = SPEC["nominal_tier"]
VOUT = {c: CT[c]["vout_max"] for c in CT}
PM_MIN = 45.0          # lower bound only; see PROPOSED_REQUIREMENTS.md on why
                       # the upper side of this metric is not trustworthy


def bounds_for(circuit, corner):
    ct = CT[circuit]
    gain = NT[circuit]["dcgain1"] if corner == "tt_nom" else ct["dcgain1"]
    ugf = NT[circuit]["ugf1"] if corner == "tt_nom" else ct["ugf1"]
    return [("vout_max", ct["vout_max"]), ("dcgain1", gain), ("ugf1", ugf),
            ("pm1", PM_MIN), ("pm2", PM_MIN)]


def worst_margin(circuit, res, corners):
    w, where = 10.0, None
    for corner in corners:
        m = res.get(corner, {})
        for spec, bound in bounds_for(circuit, corner):
            v = m.get(spec)
            if v is None or v != v:
                return -10.0, (corner, spec)
            n = (math.log10(max(v, 1.0)) - math.log10(bound)) if spec == "ugf1" \
                else (v - bound) / abs(bound)
            if n < w:
                w, where = n, (corner, spec)
    return w, where


def main():
    which = sys.argv[3].split(",") if len(sys.argv) > 3 else list(VOUT)
    budget = int(sys.argv[4]) if len(sys.argv) > 4 else 800
    base_all = json.loads((ROOT / "all_corners.json").read_text())
    rng = random.Random(20260808)
    out = {}

    for name in which:
        print(f"\n=== {name} ===", flush=True)
        c = retune.Circuit(name)
        base = dict(c.default)

        # --- property 2 and 3: does the committed point fail, and how widely
        fails = []
        for corner in retune.CORNERS:
            m = {**base_all[name][corner]["max"]["measures"],
                 **base_all[name][corner]["min"]["measures"]}
            bad = [s for s, b in bounds_for(name, corner)
                   if not (m.get(s, float("nan")) > b)]
            if bad:
                fails.append((corner, bad))
        print(f"  baseline fails {len(fails)}/12 corners under the proposal:", flush=True)
        for corner, bad in fails:
            print(f"      {corner:12s} {', '.join(bad)}", flush=True)

        # --- property 1: is there a point that passes everything
        class Obj:
            def __init__(self):
                self.n, self.best = 0, (-1e9, None, None)

            def x_of(self, p):
                return [(p[k] - c.lo[k]) / (c.hi[k] - c.lo[k]) for k in c.vars]

            def __call__(self, x):
                self.n += 1
                p = {k: c.lo[k] + max(0.0, min(1.0, xi)) * (c.hi[k] - c.lo[k])
                     for k, xi in zip(c.vars, x)}
                rh = retune3.evaluate_subset(c, p, retune3.HARD)
                wh, where_h = worst_margin(name, rh, retune3.HARD)
                if wh < 0:
                    # keep the near-miss too, otherwise an infeasible circuit
                    # reports -1e9 and says nothing about what is blocking it
                    if wh > self.best[0]:
                        self.best = (wh, p, where_h)
                    return wh - 1.0
                rest = [k for k in retune.CORNERS if k not in retune3.HARD]
                wr, where = worst_margin(name, retune3.evaluate_subset(c, p, rest), rest)
                w = min(wh, wr)
                if w > self.best[0]:
                    self.best = (w, p, where)
                    if w >= 0:
                        print(f"    [{self.n:4d}] feasible, worst margin {w:+.4f}", flush=True)
                return w

        obj = Obj()
        d = len(c.vars)
        npop = max(16, min(4 * d, 40))
        seeds = [base]
        for f in ("retune3_result.json", "retune2_result.json", "retune_minimal.json"):
            p = ROOT / f
            if p.exists():
                dd = json.loads(p.read_text())
                if name in dd:
                    for k in ("tuned", "minimal"):
                        t = dd[name].get(k)
                        if isinstance(t, dict) and "params" in t:
                            seeds.append(t["params"])
        pop = [obj.x_of(s) for s in seeds][:npop]
        while len(pop) < npop:
            pop.append([rng.random() for _ in range(d)])
        fit = [obj(x) for x in pop]
        while obj.n < budget and obj.best[0] < 0.05:
            for i in range(npop):
                if obj.n >= budget or obj.best[0] >= 0.05:
                    break
                a, b, c3 = rng.sample([j for j in range(npop) if j != i], 3)
                jr = rng.randrange(d)
                t = [max(0.0, min(1.0, pop[a][k] + 0.7 * (pop[b][k] - pop[c3][k])))
                     if (rng.random() < 0.9 or k == jr) else pop[i][k] for k in range(d)]
                f = obj(t)
                if f >= fit[i]:
                    pop[i], fit[i] = t, f

        w, p, where = obj.best
        verdict = "SOLVABLE" if w >= 0 else "UNSOLVABLE in the declared box"
        print(f"  best reachable worst-margin {w:+.4f} after {obj.n} evals -> {verdict}",
              flush=True)
        if where:
            print(f"      binding: {where[0]} / {where[1]}", flush=True)
        out[name] = {"baseline_fail_corners": len(fails),
                     "baseline_fails": [[a, b] for a, b in fails],
                     "solvable": w >= 0, "best_margin": w,
                     "binding": list(where) if where else None,
                     "solution": p, "evals": obj.n}
        (ROOT / "validate_specs.json").write_text(json.dumps(out, indent=1))

    print("\n=== DOES THE PROPOSAL BEHAVE LIKE A BENCHMARK ===")
    print(f"{'circuit':20s} {'baseline fails':>14s} {'solvable':>9s} {'margin':>9s}  binding")
    for k, v in out.items():
        print(f"{k:20s} {v['baseline_fail_corners']:>11d}/12 "
              f"{'yes' if v['solvable'] else 'NO':>9s} {v['best_margin']:+9.4f}  "
              f"{'/'.join(v['binding']) if v['binding'] else ''}")


if __name__ == "__main__":
    main()
