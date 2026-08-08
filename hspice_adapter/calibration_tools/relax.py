#!/usr/bin/env python3
"""How far do the fin-count upper bounds have to move before the spec is reachable?

The declared bounds are not physics, they are a choice.  Fin count in
particular costs only area, so raising its ceiling is the cheapest thing to
ask for -- much cheaper than changing the spec, the corner definition or the
topology.

Stage A: reopen the N_* upper bounds by a large factor, maximise the binding
metric again, and read off how far past the *original* ceiling the optimum
actually needs to go.  That number is the ask.

C_LOAD is left alone: it is the load the regulator must drive, not a design
freedom, and it cannot affect a DC gain measured at 0.1 Hz anyway.  Bias
voltages are left alone: they are bounded by the supply.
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

import retune                                   # noqa: E402
import retune3                                  # noqa: E402
import ceiling                                  # noqa: E402

FACTOR = float(os.environ.get("RELAX_FACTOR", "8"))
FROZEN = ("C_LOAD",)          # a load spec, not a knob


def widen(c: retune.Circuit, factor: float):
    """Raise every fin-count ceiling; report what was touched."""
    touched = {}
    for k in c.vars:
        if not k.upper().startswith("N_") or k in FROZEN:
            continue
        old = c.hi[k]
        c.hi[k] = old * factor
        touched[k] = old
    return touched


def main():
    which = sys.argv[2].split(",")
    budget = int(sys.argv[3]) if len(sys.argv) > 3 else 1500
    rng = random.Random(9090)
    out = {}
    for name in which:
        corner, metric, bound = ceiling.BINDING[name]
        print(f"\n=== {name}: reopen N_* ceilings x{FACTOR:g}, "
              f"maximise {metric} at {corner} ===", flush=True)
        obj = ceiling.Ceiling(name)
        original_hi = widen(obj.c, FACTOR)
        print("  original ceilings: "
              + ", ".join(f"{k}<={v:g}" for k, v in original_hi.items()), flush=True)

        base = dict(obj.c.default)
        seeds = [base, {k: obj.c.hi[k] for k in obj.c.vars}]
        p = ROOT / "ceiling.json"
        if p.exists():
            d = json.loads(p.read_text())
            if name in d:
                seeds.append(d[name]["params"])

        v, params, row = ceiling.de(obj, budget, rng, seeds)
        print(f"  reachable {metric} = {v:.3f} dB (bound {bound})", flush=True)

        need = {}
        for k, old in original_hi.items():
            if params[k] > old * 1.001:
                need[k] = {"original_max": old, "wanted": params[k],
                           "factor": params[k] / old}
        if need:
            print("  the optimum goes past these original ceilings:", flush=True)
            for k, d_ in sorted(need.items(), key=lambda t: -t[1]["factor"]):
                print(f"      {k:22s} {d_['original_max']:>8g} -> {d_['wanted']:>10.4g}"
                      f"   x{d_['factor']:.2f}", flush=True)
        else:
            print("  the optimum stays inside the original ceilings", flush=True)
        still = [k for k in obj.c.vars
                 if abs(params[k] - obj.c.hi[k]) / max(abs(obj.c.hi[k]), 1e-30) < 1e-3]
        print(f"  still pinned at the widened ceiling: "
              f"{', '.join(still) if still else 'none'}", flush=True)
        out[name] = {"corner": corner, "metric": metric, "bound": bound,
                     "reachable": v, "original_hi": original_hi,
                     "needs": need, "still_pinned": still, "params": params,
                     "row": row, "evals": obj.n}
        (ROOT / "relax.json").write_text(json.dumps(out, indent=1))

    print("\n=== SUMMARY ===")
    for k, v in out.items():
        worst = max((d["factor"] for d in v["needs"].values()), default=1.0)
        print(f"{k:20s} {v['metric']} {v['reachable']:7.3f} dB vs {v['bound']:.0f}  "
              f"-> needs up to x{worst:.2f} on "
              f"{len(v['needs'])} fin-count ceiling(s)")


if __name__ == "__main__":
    main()
