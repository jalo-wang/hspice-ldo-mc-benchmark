#!/usr/bin/env python3
"""Third pass: differential evolution over the same constrained space.

Passes 1 and 2 used a single-point random walk, which stalls in 8-23
dimensions.  DE keeps a population and recombines it, which is what the
remaining circuits need -- they are 6-13 % short on one spec at one corner,
not structurally hopeless.

Two cost tricks, because an evaluation is 24 corner decks plus an MC sweep:

* Staged evaluation.  Every failure seen so far sits at a low-supply /
  high-temperature corner, so a candidate is screened on those first and only
  earns a full 12-corner run if it clears them.  Most candidates die cheap.
* The MC term is only computed for candidates that already pass all corners,
  since a corner-failing point is rejected regardless of its mismatch.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Absolute, and derived from this file: see the note in retune.py.
ROOT = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1
        else Path(__file__).resolve().parents[2])
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "benchmark"))
sys.path.insert(0, str(ROOT / "hspice_adapter"))

import retune                                        # noqa: E402
from mc_engine import HspiceMCEngine                 # noqa: E402
from run_mc_baseline import METRICS, stats, margin   # noqa: E402

HARD = ["tt_vlo_thi", "ss_vlo_thi", "ff_vlo_tlo", "ff_vhi_thi",
        "tt_vhi_thi", "ss_vlo_tlo"]
TRAIN_SEED = 424242
K_MC = int(os.environ.get("RETUNE_K", "30"))


def evaluate_subset(c: retune.Circuit, params: dict, corners):
    work = tempfile.mkdtemp(prefix=f"de_{c.name}_", dir="/tmp")
    try:
        (Path(work) / "circuit_hspice.cir").write_text(c.cell)
        jobs = []
        for corner in corners:
            for load in ("max", "min"):
                name = f"{corner}_{load}.sp"
                text = c.inject(c.decks[(corner, load)], params)
                text = re.sub(
                    r'(?im)^\.include\s+"[^"]*?([^"/\\]+\.pm)"',
                    lambda m: f'.include "{ROOT / "asap7_pdk" / "models" / "hspice" / m.group(1)}"',
                    text)
                (Path(work) / name).write_text(text)
                jobs.append((work, name))
        res = {}
        with cf.ThreadPoolExecutor(max_workers=retune.WORKERS) as pool:
            for name, vals in pool.map(retune.run_one, jobs):
                corner = name[:-3].rsplit("_", 1)[0]
                res.setdefault(corner, {}).update(vals)
        return res
    finally:
        shutil.rmtree(work, ignore_errors=True)


def worst_over(circuit, res, corners):
    w = 10.0
    for corner in corners:
        m = res.get(corner, {})
        for spec, bound in retune.SPECS[circuit]:
            v = m.get(spec)
            if v is None or v != v:
                return -10.0
            if spec == "ugf1":
                w = min(w, math.log10(max(v, 1.0)) - math.log10(bound))
            else:
                w = min(w, (v - bound) / abs(bound))
    return w


def mc_margin(circuit, eng, params):
    samples = eng.run(params, K_MC, TRAIN_SEED)
    if not samples:
        return -10.0, 0.0
    st = {m: stats([s.get(m, float("nan")) for s in samples]) for m in METRICS}
    ms = []
    for name, bound in retune.SPECS[circuit]:
        if not st.get(name):
            return -10.0, 0.0
        ms.append(margin(">", bound, st[name]["mean"], st[name]["sigma"]))
    npass = sum(all(s.get(n, float("nan")) > b for n, b in retune.SPECS[circuit])
                for s in samples)
    return min(ms), npass / len(samples)


class Objective:
    def __init__(self, circuit, sm_ref):
        self.name = circuit
        self.c = retune.Circuit(circuit)
        self.eng = HspiceMCEngine(circuit, hspice=os.environ.get("HSPICE_BIN", "hspice"))
        self.sm_ref = sm_ref
        self.n = 0
        self.best = (-1e9, None, None, None, None)

    def to_params(self, x):
        c = self.c
        return {k: c.lo[k] + max(0.0, min(1.0, xi)) * (c.hi[k] - c.lo[k])
                for k, xi in zip(c.vars, x)}

    def to_x(self, p):
        c = self.c
        return [(p[k] - c.lo[k]) / (c.hi[k] - c.lo[k]) for k in c.vars]

    def __call__(self, x):
        self.n += 1
        p = self.to_params(x)
        rh = evaluate_subset(self.c, p, HARD)
        wh = worst_over(self.name, rh, HARD)
        if wh < 0.0:
            return wh - 1.0, None            # screened out, kept ordered by how close
        rest = [k for k in retune.CORNERS if k not in HARD]
        rr = evaluate_subset(self.c, p, rest)
        wa = min(wh, worst_over(self.name, rr, rest))
        if wa < 0.0:
            return wa - 0.5, None
        sm, y = mc_margin(self.name, self.eng, p)
        score = min(wa, (sm - self.sm_ref) / 3.0)
        if score > self.best[0]:
            self.best = (score, p, wa, sm, y)
            print(f"    [{self.n:4d}] score={score:+.4f} * corners={wa:+.3f} "
                  f"sigma={sm:+.2f} yield={y:.2f}", flush=True)
        return score, (wa, sm, y)


def de(obj, seeds, budget, rng):
    d = len(obj.c.vars)
    npop = max(16, min(4 * d, 40))
    pop = [obj.to_x(s) for s in seeds][:npop]
    while len(pop) < npop:
        pop.append([rng.random() for _ in range(d)])
    fit = [obj(x)[0] for x in pop]
    F, CR = 0.7, 0.9
    while obj.n < budget:
        for i in range(npop):
            if obj.n >= budget:
                break
            a, b, cc = rng.sample([j for j in range(npop) if j != i], 3)
            jr = rng.randrange(d)
            trial = [
                (pop[a][k] + F * (pop[b][k] - pop[cc][k])) if (rng.random() < CR or k == jr)
                else pop[i][k] for k in range(d)]
            trial = [max(0.0, min(1.0, t)) for t in trial]
            f = obj(trial)[0]
            if f >= fit[i]:
                pop[i], fit[i] = trial, f
        if obj.best[0] > 0.03:
            break
    return obj.best


def main():
    which = sys.argv[2].split(",")
    budget = int(sys.argv[3]) if len(sys.argv) > 3 else 900
    rng = random.Random(31337)
    seedsrc = {}
    for f in ("retune2_result.json", "retune_verified.json"):
        p = ROOT / f
        if p.exists():
            seedsrc[f] = json.loads(p.read_text())
    out = {}
    for name in which:
        print(f"\n=== {name} ===", flush=True)
        c = retune.Circuit(name)
        eng = HspiceMCEngine(name, hspice=os.environ.get("HSPICE_BIN", "hspice"))
        base = dict(c.default)
        sm_ref, y_ref = mc_margin(name, eng, base)
        r0 = retune.evaluate(c, base)
        n0, _ = retune.report(name, r0)
        print(f"  baseline corners={n0}/12  sigma={sm_ref:+.2f} yield={y_ref:.3f}", flush=True)

        seeds = [base]
        for f, d in seedsrc.items():
            if name in d:
                t = d[name].get("tuned")
                if isinstance(t, dict) and "params" in t:
                    seeds.append(t["params"])
                elif isinstance(t, dict):
                    seeds.append(t)
        grow = dict(base)
        for k in c.vars:
            if k.upper().startswith("N_"):
                grow[k] = min(base[k] * 2.0, c.hi[k])
        seeds.append(grow)

        obj = Objective(name, sm_ref)
        score, p, wa, sm, y = de(obj, seeds, budget, rng)
        if p is None:
            print("  no feasible point found", flush=True)
            continue
        r = retune.evaluate(c, p)
        n, bad = retune.report(name, r)
        print(f"  tuned    corners={n}/12  worst={wa:+.3f} sigma={sm:+.2f} yield={y:.3f} "
              f"({obj.n} evals)", flush=True)
        out[name] = {
            "baseline": {"corners": n0, "sigma_margin": sm_ref, "yield": y_ref, "params": base},
            "tuned": {"corners": n, "worst": wa, "sigma_margin": sm, "yield": y, "params": p},
            "bounds": {k: [c.lo[k], c.hi[k]] for k in c.vars},
            "evals": obj.n,
            "remaining_violations": [[a, b, v] for a, b, v in bad],
        }
        (ROOT / "retune3_result.json").write_text(json.dumps(out, indent=1))
    print("\n=== SUMMARY ===")
    for k, v in out.items():
        b, t = v["baseline"], v["tuned"]
        print(f"{k:20s} {b['corners']:2d}/12 -> {t['corners']:2d}/12 | "
              f"sigma {b['sigma_margin']:+.2f} -> {t['sigma_margin']:+.2f} | "
              f"yield {b['yield']:.3f} -> {t['yield']:.3f}")


if __name__ == "__main__":
    main()
