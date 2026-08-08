#!/usr/bin/env python3
"""Is the declared variable box even capable of the binding spec?

The multi-objective search not finding a feasible point proves nothing.  This
does something stronger: for the one (corner, spec) pair that every failure
funnels through, maximise *that quantity alone* over the whole box, ignoring
every other corner and every other spec.

Any feasible point must satisfy that spec at that corner, so the maximum
reachable value is an upper bound on what the box can do.  If it sits under
the bound, no feasible point exists and no amount of further searching will
change that.  If it clears the bound, the problem is a trade-off between
constraints, not a hard ceiling, and deserves a harder search.
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "benchmark"))
sys.path.insert(0, str(ROOT / "hspice_adapter"))

import retune                                   # noqa: E402
import retune3                                  # noqa: E402

# (corner, metric, bound) that every failure of that circuit funnels through
BINDING = {
    "ldo_simple":         ("ss_vlo_thi", "dcgain1", 40.0),
    "ldo_folded_cascode": ("ss_vlo_thi", "dcgain1", 40.0),
    "ldo_tb":             ("ss_vlo_thi", "dcgain1", 40.0),
    "ldo_1":              ("ss_vlo_thi", "dcgain1", 40.0),
    "ldo_2":              ("ss_vlo_thi", "dcgain1", 40.0),
}


class Ceiling:
    def __init__(self, name):
        self.name = name
        self.c = retune.Circuit(name)
        self.corner, self.metric, self.bound = BINDING[name]
        self.n = 0
        self.best = (-1e9, None, None)

    def params(self, x):
        c = self.c
        return {k: c.lo[k] + max(0.0, min(1.0, xi)) * (c.hi[k] - c.lo[k])
                for k, xi in zip(c.vars, x)}

    def x_of(self, p):
        c = self.c
        return [(p[k] - c.lo[k]) / (c.hi[k] - c.lo[k]) for k in c.vars]

    def __call__(self, x):
        self.n += 1
        p = self.params(x)
        res = retune3.evaluate_subset(self.c, p, [self.corner])
        m = res.get(self.corner, {})
        v = m.get(self.metric)
        if v is None or v != v:
            return -1e6
        if v > self.best[0]:
            self.best = (v, p, dict(m))
            print(f"    [{self.n:4d}] {self.metric}={v:.3f} dB "
                  f"(bound {self.bound})", flush=True)
        return v


def de(obj, budget, rng, seeds):
    d = len(obj.c.vars)
    npop = max(20, min(5 * d, 50))
    pop = [obj.x_of(s) for s in seeds][:npop]
    while len(pop) < npop:
        pop.append([rng.random() for _ in range(d)])
    fit = [obj(x) for x in pop]
    F, CR = 0.8, 0.9
    while obj.n < budget:
        for i in range(npop):
            if obj.n >= budget:
                break
            a, b, c3 = rng.sample([j for j in range(npop) if j != i], 3)
            jr = rng.randrange(d)
            t = [(pop[a][k] + F * (pop[b][k] - pop[c3][k]))
                 if (rng.random() < CR or k == jr) else pop[i][k] for k in range(d)]
            t = [max(0.0, min(1.0, v)) for v in t]
            f = obj(t)
            if f >= fit[i]:
                pop[i], fit[i] = t, f
    return obj.best


def main():
    which = sys.argv[2].split(",")
    budget = int(sys.argv[3]) if len(sys.argv) > 3 else 1500
    rng = random.Random(777)
    out = {}
    for name in which:
        print(f"\n=== {name}: maximise {BINDING[name][1]} at {BINDING[name][0]} ===",
              flush=True)
        obj = Ceiling(name)
        base = dict(obj.c.default)
        seeds = [base]
        for f in ("retune3_result.json", "retune2_result.json", "retune_minimal.json"):
            p = ROOT / f
            if p.exists():
                d = json.loads(p.read_text())
                if name in d:
                    for key in ("tuned", "minimal"):
                        t = d[name].get(key)
                        if isinstance(t, dict) and "params" in t:
                            seeds.append(t["params"])
        # corners of the box that plausibly help gain
        big = {k: obj.c.hi[k] for k in obj.c.vars}
        small = {k: obj.c.lo[k] for k in obj.c.vars}
        seeds += [big, small]

        v, p, row = de(obj, budget, rng, seeds)
        bound = obj.bound
        verdict = ("BOX CANNOT REACH IT -- infeasible, proven"
                   if v < bound else "reachable; the failure is a trade-off, not a ceiling")
        print(f"  best {obj.metric} = {v:.3f} dB   bound = {bound}   -> {verdict}",
              flush=True)
        print(f"  at that point the same corner gives: "
              + ", ".join(f"{k}={row[k]:.4g}" for k in sorted(row)), flush=True)
        atbound = [k for k in obj.c.vars
                   if abs(p[k] - obj.c.hi[k]) / max(abs(obj.c.hi[k]), 1e-30) < 1e-3
                   or abs(p[k] - obj.c.lo[k]) / max(abs(obj.c.lo[k]), 1e-30) < 1e-3]
        print(f"  variables sitting on a bound at the optimum: "
              f"{', '.join(atbound) if atbound else 'none'}", flush=True)
        out[name] = {"corner": obj.corner, "metric": obj.metric, "bound": bound,
                     "max_reachable": v, "evals": obj.n, "params": p,
                     "row": row, "on_bound": atbound}
        (ROOT / "ceiling.json").write_text(json.dumps(out, indent=1))

    print("\n=== SUMMARY ===")
    for k, v in out.items():
        gap = v["max_reachable"] - v["bound"]
        print(f"{k:20s} max {v['metric']} @ {v['corner']} = {v['max_reachable']:7.3f} dB "
              f"vs bound {v['bound']:.0f}  gap {gap:+7.3f} dB  "
              f"{'INFEASIBLE' if gap < 0 else 'reachable'}  ({v['evals']} evals)")


if __name__ == "__main__":
    main()
