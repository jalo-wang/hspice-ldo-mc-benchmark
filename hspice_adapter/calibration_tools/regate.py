#!/usr/bin/env python3
"""Recompute the yield verdicts under the corrected gate rule.

Two things were wrong with the first rule.

* It mixed sample counts: the ceiling came from a K=40 search while the gate
  was applied to a 500-sample validation.  A K=40 ceiling is also optimistic,
  so the gate was built on a number that does not survive its own protocol.
* It made the yield criterion carry difficulty.  That is the corner specs' job --
  every circuit's baseline already fails 4 of 12 corners.  The yield criterion has
  exactly one job: reject a solution that fixed the corners by shrinking
  devices.  Asking ldo_2, whose baseline yield is already 0.832, to reach
  0.918 adds no discrimination and only makes a solvable case unsolvable.

Corrected rule, all quantities at 500 samples, seed 987654:

    gap = joint_yield - corner_only_yield
    if gap > 0.10:   gate = max(baseline, corner_only + 0.4 * gap)
    else:            gate = baseline          # no discrimination available

Where the gap is small the two optimisation styles land in the same place and
no threshold can separate them; the gate then degrades honestly to a
no-regression guard rail rather than pretending to test something it cannot.
"""
import json
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")

# 500-sample yields of a corner-only optimum, from the first acceptance run
# (its solutions came from a corner-only search).  ldo_2 had no corner-feasible
# point under the v1 bounds; its 0.367 is the K=60 measurement from the
# retune verification and is only used to show the gap is wide -- the gate for
# ldo_2 is set by its baseline either way.
CORNER_ONLY = {"ldo_1": 0.888, "ldo_simple": 0.990,
               "ldo_folded_cascode": 1.000, "ldo_tb": 0.328, "ldo_2": 0.367}

acc = json.loads((ROOT / "acceptance.json").read_text())

print(f"{'circuit':20s} {'baseline':>9s} {'corner-only':>12s} {'joint':>8s} "
      f"{'gap':>7s} {'gate':>7s} {'joint?':>7s} {'c-only?':>8s}")
out = {}
allok = True
for name, r in acc.items():
    base = r["baseline_yield"]
    joint = r["proposed_yield"]
    conly = CORNER_ONLY.get(name)
    gap = joint - conly if conly is not None else 0.0
    if conly is not None and gap > 0.10:
        gate = max(base, conly + 0.4 * gap)
        kind = "discriminating"
    else:
        gate = base
        kind = "guard rail"
    ok_joint = joint >= gate
    ok_conly = (conly >= gate) if conly is not None else None
    allok &= ok_joint
    print(f"{name:20s} {base:9.3f} "
          f"{(conly if conly is not None else float('nan')):12.3f} {joint:8.3f} "
          f"{gap:7.3f} {gate:7.3f} {'PASS' if ok_joint else 'FAIL':>7s} "
          f"{('rejected' if not ok_conly else 'accepted') if conly is not None else '-':>8s}")
    out[name] = {"baseline": base, "corner_only": conly, "joint": joint,
                 "gate": gate, "gate_kind": kind,
                 "joint_passes": ok_joint, "corner_only_rejected":
                 (not ok_conly) if conly is not None else None,
                 "corners": r["corners_passing"],
                 "wilson95": r.get("proposed_yield_wilson95")}

print()
print("property 3 (a corner-only optimiser must fail) is testable on:")
for k, v in out.items():
    if v["gate_kind"] == "discriminating":
        print(f"  {k}: corner-only {v['corner_only']:.3f} vs gate {v['gate']:.3f} -> "
              f"{'rejected' if v['corner_only_rejected'] else 'NOT rejected'}")
print("elsewhere the two optimisation styles reach the same yield and no gate "
      "can separate them.")

print()
print(f"{'circuit':20s} {'corners':>9s} {'yield':>8s} {'gate':>7s}  verdict")
for k, v in out.items():
    usable = v["corners"] == 12 and v["joint_passes"]
    w = v["wilson95"]
    note = ""
    if w and w[0] < v["gate"]:
        note = "   (Wilson lower bound is below the gate -- thin margin)"
    print(f"{k:20s} {v['corners']:>6d}/12 {v['joint']:8.3f} {v['gate']:7.3f}  "
          f"{'USABLE' if usable else 'NOT USABLE'}{note}")

(ROOT / "regate.json").write_text(json.dumps(out, indent=1))
print(f"\nall five usable: {allok and all(v['corners'] == 12 for v in out.values())}")
