#!/usr/bin/env python3
"""Corner + yield search under the v2 bounds, and the yield ceiling.

Two things the acceptance run exposed:

* `validate_specs.py` scored corners only, so the point it handed to
  acceptance was found the same way the very first pass was -- by shrinking
  devices.  ldo_tb duly cleared 12 corners and then returned 0.328 yield.
  The search has to carry the yield term, not check it afterwards.
* whether a 0.75 absolute yield floor is even reachable for every topology is
  an open question.  ldo_tb's baseline is 0.154.  So the ceiling is measured
  the same way the gain ceiling was: maximise yield alone over the box, and
  if the best is under the floor, the floor is wrong rather than the circuit.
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
import validate_specs as V                      # noqa: E402
from mc_engine import HspiceMCEngine            # noqa: E402
from run_mc_baseline import METRICS, stats      # noqa: E402

K_MC = int(os.environ.get("JOINT_K", "40"))
TRAIN_SEED = 424242
YIELD_TARGET = float(os.environ.get("YIELD_TARGET", "0.75"))


def yield_of(circuit, eng, params, k=K_MC, seed=TRAIN_SEED):
    samples = eng.run(params, k, seed)
    if not samples:
        return 0.0
    bounds = [(s, b) for s, b in V.bounds_for(circuit, "tt_nom")]
    npass = sum(all(s.get(n, float("nan")) > b for n, b in bounds) for s in samples)
    return npass / len(samples)


def worst_corners(circuit, c, params, corners):
    return V.worst_margin(circuit, retune3.evaluate_subset(c, params, corners), corners)


def main():
    mode = sys.argv[3]                     # "joint" or "ceiling"
    which = sys.argv[4].split(",")
    budget = int(sys.argv[5]) if len(sys.argv) > 5 else 1200
    rng = random.Random(606060)
    out = {}

    for name in which:
        print(f"\n=== {name} [{mode}] ===", flush=True)
        c = retune.Circuit(name)
        eng = HspiceMCEngine(name, hspice=os.environ.get("HSPICE_BIN", "hspice"))
        base = dict(c.default)
        y0 = yield_of(name, eng, base)
        print(f"  baseline yield (K={K_MC}) = {y0:.3f}", flush=True)

        state = {"n": 0, "best": (-1e9, None, None, None)}

        def score(x):
            state["n"] += 1
            p = {k: c.lo[k] + max(0.0, min(1.0, xi)) * (c.hi[k] - c.lo[k])
                 for k, xi in zip(c.vars, x)}
            if mode == "ceiling":
                y = yield_of(name, eng, p)
                s, w = y, None
            else:
                wh, _ = worst_corners(name, c, p, retune3.HARD)
                if wh < 0:
                    s, w, y = wh - 2.0, wh, None
                else:
                    rest = [k for k in retune.CORNERS if k not in retune3.HARD]
                    wr, _ = worst_corners(name, c, p, rest)
                    w = min(wh, wr)
                    if w < 0:
                        s, y = w - 1.0, None
                    else:
                        y = yield_of(name, eng, p)
                        s = min(w, (y - YIELD_TARGET) / YIELD_TARGET)
            if s > state["best"][0]:
                state["best"] = (s, p, w, y)
                print(f"    [{state['n']:4d}] score={s:+.4f}"
                      + (f" corners={w:+.3f}" if w is not None else "")
                      + (f" yield={y:.3f}" if y is not None else ""), flush=True)
            return s

        d = len(c.vars)
        npop = max(16, min(4 * d, 40))
        seeds = [base]
        for f in ("acceptance.json", "validate_specs.json", "retune3_result.json",
                  "retune2_result.json"):
            p = ROOT / f
            if p.exists():
                dd = json.loads(p.read_text())
                if name in dd:
                    for key in ("solution_rounded", "solution", "tuned"):
                        t = dd[name].get(key)
                        if isinstance(t, dict) and "params" in t:
                            t = t["params"]
                        if isinstance(t, dict):
                            seeds.append(t)
        grow = dict(base)
        for k in c.vars:
            if k.upper().startswith("N_"):
                grow[k] = min(base[k] * 2.0, c.hi[k])
        seeds.append(grow)

        pop = [[(s[k] - c.lo[k]) / (c.hi[k] - c.lo[k]) for k in c.vars]
               for s in seeds][:npop]
        pop = [[max(0.0, min(1.0, v)) for v in x] for x in pop]
        while len(pop) < npop:
            pop.append([rng.random() for _ in range(d)])
        fit = [score(x) for x in pop]
        stop = 1.0 if mode == "ceiling" else 0.03
        while state["n"] < budget and state["best"][0] < stop:
            for i in range(npop):
                if state["n"] >= budget or state["best"][0] >= stop:
                    break
                a, b, c3 = rng.sample([j for j in range(npop) if j != i], 3)
                jr = rng.randrange(d)
                t = [max(0.0, min(1.0, pop[a][k] + 0.75 * (pop[b][k] - pop[c3][k])))
                     if (rng.random() < 0.9 or k == jr) else pop[i][k] for k in range(d)]
                f = score(t)
                if f >= fit[i]:
                    pop[i], fit[i] = t, f

        s, p, w, y = state["best"]
        print(f"  result: score={s:+.4f} corners={w} yield={y} "
              f"({state['n']} evals)", flush=True)
        out[name] = {"mode": mode, "baseline_yield": y0, "score": s,
                     "corner_worst": w, "yield": y, "params": p,
                     "evals": state["n"]}
        (ROOT / f"joint_v2_{mode}.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
