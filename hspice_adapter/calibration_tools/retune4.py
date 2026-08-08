#!/usr/bin/env python3
"""Fourth pass: smallest change that meets the requirement, not the best point.

Handing over a maximally optimised design point is the wrong deliverable.  It
leaves an optimiser nothing to improve -- which makes acceptance
gate 3 ("beat the current baseline") either impossible or meaningless -- and
it produces a diff too large for the original author to review.

So this pass takes a point already known to pass and walks it back toward the
committed one: each variable in turn is restored to its original value and the
restore is kept if the point still passes.  What survives is the set of
variables that actually had to move, which is the thing worth reporting.

Feasible means: all 12 corners clear every spec with at least MARGIN_MIN of
normalised headroom, and the mismatch sigma-margin at TT nominal is no worse
than the committed point's.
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

import retune                                        # noqa: E402
import retune3                                       # noqa: E402
from mc_engine import HspiceMCEngine                 # noqa: E402

MARGIN_MIN = 0.02          # keep a little daylight above every bound
MC_SLACK = 0.02            # mismatch may not drop below the committed point


class Checker:
    def __init__(self, name: str):
        self.name = name
        self.c = retune.Circuit(name)
        self.eng = HspiceMCEngine(name, hspice=os.environ.get("HSPICE_BIN", "hspice"))
        self.base = dict(self.c.default)
        self.sm_ref, self.y_ref = retune3.mc_margin(name, self.eng, self.base)
        self.n = 0

    def feasible(self, p):
        """(ok, worst corner margin, sigma-margin, yield). Cheap corners first."""
        self.n += 1
        rh = retune3.evaluate_subset(self.c, p, retune3.HARD)
        wh = retune3.worst_over(self.name, rh, retune3.HARD)
        if wh < MARGIN_MIN:
            return False, wh, None, None
        rest = [k for k in retune.CORNERS if k not in retune3.HARD]
        wr = retune3.worst_over(self.name, retune3.evaluate_subset(self.c, p, rest), rest)
        w = min(wh, wr)
        if w < MARGIN_MIN:
            return False, w, None, None
        sm, y = retune3.mc_margin(self.name, self.eng, p)
        return (sm >= self.sm_ref - MC_SLACK), w, sm, y

    def dist(self, p):
        """How far p sits from the committed point, in units of each range."""
        c = self.c
        ds = [abs(p[k] - self.base[k]) / (c.hi[k] - c.lo[k]) for k in c.vars]
        moved = sum(1 for d in ds if d > 0.01)
        return moved, sum(ds) / len(ds)


def shrink(chk: Checker, p_ok: dict, rng: random.Random, rounds: int = 3):
    """Restore variables to their committed values while the point still passes."""
    best = dict(p_ok)
    order = list(chk.c.vars)
    for r in range(rounds):
        rng.shuffle(order)
        improved = False
        for k in order:
            if abs(best[k] - chk.base[k]) / (chk.c.hi[k] - chk.c.lo[k]) < 1e-4:
                continue
            # try full restore, then partial pull-backs
            for frac in (0.0, 0.25, 0.5, 0.75):
                cand = dict(best)
                cand[k] = chk.base[k] + frac * (best[k] - chk.base[k])
                ok, w, sm, y = chk.feasible(cand)
                if ok:
                    moved, mag = chk.dist(cand)
                    print(f"      restore {k:22s} -> {cand[k]:.5g} "
                          f"(frac {frac:.2f})  moved={moved} worst={w:+.3f} sigma={sm:+.2f}",
                          flush=True)
                    best = cand
                    improved = True
                    break
        if not improved:
            break
    return best


def main():
    which = sys.argv[2].split(",")
    rng = random.Random(4242)
    seeds_by_circuit = {}
    for f in ("retune3_result.json", "retune2_result.json", "retune_verified.json"):
        p = ROOT / f
        if not p.exists():
            continue
        d = json.loads(p.read_text())
        for name, rec in d.items():
            t = rec.get("tuned")
            if isinstance(t, dict) and "params" in t:
                t = t["params"]
            if isinstance(t, dict):
                seeds_by_circuit.setdefault(name, []).append((f, t))

    out = {}
    for name in which:
        print(f"\n=== {name} ===", flush=True)
        chk = Checker(name)
        okb, wb, _, _ = chk.feasible(chk.base)
        print(f"  committed point: worst corner margin {wb:+.3f}, "
              f"sigma-margin {chk.sm_ref:+.2f}, yield {chk.y_ref:.3f} "
              f"-> {'PASSES' if okb else 'FAILS'}", flush=True)
        if okb:
            print("  nothing to do", flush=True)
            continue

        start = None
        for tag, cand in seeds_by_circuit.get(name, []):
            ok, w, sm, y = chk.feasible(cand)
            print(f"  seed from {tag:24s} worst={w:+.3f} "
                  f"sigma={sm if sm is not None else float('nan'):+.2f} "
                  f"-> {'feasible' if ok else 'not feasible'}", flush=True)
            if ok:
                start = cand
                break
        if start is None:
            print("  no feasible seed available; skipping", flush=True)
            continue

        m0, g0 = chk.dist(start)
        print(f"  shrinking from a point that moves {m0}/{len(chk.c.vars)} variables"
              f" (mean |delta| {g0:.3f} of range)", flush=True)
        final = shrink(chk, start, rng)
        ok, w, sm, y = chk.feasible(final)
        m1, g1 = chk.dist(final)
        print(f"  minimal point: {m1}/{len(chk.c.vars)} variables moved "
              f"(mean |delta| {g1:.3f}), worst={w:+.3f} sigma={sm:+.2f} yield={y:.3f} "
              f"[{chk.n} evaluations]", flush=True)

        changed = {}
        for k in chk.c.vars:
            if abs(final[k] - chk.base[k]) / (chk.c.hi[k] - chk.c.lo[k]) > 0.01:
                changed[k] = {"from": chk.base[k], "to": final[k],
                              "bounds": [chk.c.lo[k], chk.c.hi[k]]}
        out[name] = {
            "committed": {"params": chk.base, "worst": wb,
                          "sigma_margin": chk.sm_ref, "yield": chk.y_ref},
            "minimal": {"params": final, "worst": w, "sigma_margin": sm, "yield": y,
                        "n_moved": m1, "n_vars": len(chk.c.vars)},
            "changed": changed,
        }
        (ROOT / "retune_minimal.json").write_text(json.dumps(out, indent=1))
        for k, v in changed.items():
            print(f"      {k:22s} {v['from']:>12.5g} -> {v['to']:>12.5g}   "
                  f"bounds[{v['bounds'][0]:g}, {v['bounds'][1]:g}]", flush=True)

    print("\n=== SUMMARY ===")
    for k, v in out.items():
        print(f"{k:20s} {v['minimal']['n_moved']}/{v['minimal']['n_vars']} vars moved  "
              f"worst={v['minimal']['worst']:+.3f}  "
              f"sigma {v['committed']['sigma_margin']:+.2f} -> {v['minimal']['sigma_margin']:+.2f}  "
              f"yield {v['committed']['yield']:.3f} -> {v['minimal']['yield']:.3f}")


if __name__ == "__main__":
    main()
