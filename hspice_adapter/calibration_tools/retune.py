#!/usr/bin/env python3
"""Re-tune the five ASAP7 LDO design points for 12-corner sign-off.

Only the variables each circuit's config_asap7.json already declares are
moved, and only inside the bounds it already declares.  Topology, testbench,
model cards and the spec set are untouched -- the point is to show whether the
committed design points fail because of the sizing choice or because of
something structural, and to hand back a point that can be re-checked.

Score is the worst normalised margin over all (corner, spec) pairs, so a
positive score means every corner passes every spec.  UGF is scored in decades
because it spans two orders of magnitude across corners.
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

# Absolute, and derived from this file rather than from the working directory.
# Corner decks are written to a temporary directory and run from there, so a
# relative root turns the model-card include into a path that does not exist
# once HSPICE has changed directory -- every measure then comes back empty and
# the corner result is silently blank.
ROOT = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1
        else Path(__file__).resolve().parents[2])
HSPICE = os.environ.get("HSPICE_BIN", "hspice")
WORKERS = int(os.environ.get("RETUNE_WORKERS", "12"))

CORNERS = ["tt_nom", "tt_vlo_tlo", "tt_vhi_thi", "tt_vlo_thi",
           "ss_nom", "ss_vlo_thi", "ss_vlo_tlo", "ss_vhi_tlo",
           "ff_nom", "ff_vhi_thi", "ff_vlo_tlo", "ff_vhi_tlo"]

SPECS = {
    "ldo_1":              [("vout_max", 0.40), ("dcgain1", 40), ("ugf1", 1e6), ("pm1", 45), ("pm2", 45)],
    "ldo_2":              [("vout_max", 0.38), ("dcgain1", 40), ("ugf1", 1e6), ("pm1", 45), ("pm2", 45)],
    "ldo_simple":         [("vout_max", 0.35), ("dcgain1", 40), ("ugf1", 1e6), ("pm1", 45), ("pm2", 45)],
    "ldo_folded_cascode": [("vout_max", 0.35), ("dcgain1", 40), ("ugf1", 1e6), ("pm1", 45), ("pm2", 45)],
    "ldo_tb":             [("vout_max", 0.42), ("dcgain1", 40), ("ugf1", 1e6), ("pm1", 45), ("pm2", 45)],
}
NAMES = {"vout_max", "iq_max", "dcgain1", "ugf1", "pm1",
         "vout_min", "iq_min", "dcgain2", "ugf2", "pm2"}
SUFFIX = {"a": 1e-18, "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6,
          "m": 1e-3, "k": 1e3, "x": 1e6, "g": 1e9, "t": 1e12}


def hnum(text: str) -> float:
    m = re.fullmatch(r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([afpnumkxgt]?)\s*",
                     text, re.IGNORECASE)
    if not m:
        raise ValueError(text)
    return float(m.group(1)) * SUFFIX.get(m.group(2).lower(), 1.0)


class Circuit:
    def __init__(self, name: str):
        self.name = name
        self.dir = ROOT / "circuits" / name / "hspice"
        cfg = json.loads((ROOT / "circuits" / name / "config_asap7.json").read_text())
        dv = cfg["design_vars"]
        self.vars = list(dv)
        self.default = {k: float(dv[k][0]) for k in self.vars}
        self.lo = {k: float(dv[k][1]) for k in self.vars}
        self.hi = {k: float(dv[k][2]) for k in self.vars}
        self.decks = {(c, l): (self.dir / f"tb_{c}_{l}.sp").read_text()
                      for c in CORNERS for l in ("max", "min")}
        self.cell = (self.dir / "circuit_hspice.cir").read_text()
        # unit suffix each var is written with, so injection keeps the scale
        self.unit = {}
        sample = self.decks[(CORNERS[0], "max")]
        for line in sample.splitlines():
            if line.strip().lower().startswith(".param"):
                for kv in re.finditer(r"\b(\w+)\s*=\s*[-\d.eE]+(\w*)", line):
                    if kv.group(1) in self.vars:
                        self.unit.setdefault(kv.group(1), kv.group(2))

    def inject(self, deck: str, params: dict) -> str:
        out = []
        for line in deck.splitlines():
            if line.strip().lower().startswith(".param"):
                for k, v in params.items():
                    line = re.sub(rf"\b{re.escape(k)}\s*=\s*[-\d.eE]+\w*",
                                  f"{k}={v:.6g}{self.unit.get(k, '')}",
                                  line, count=1, flags=re.IGNORECASE)
            out.append(line)
        return "\n".join(out)


def run_one(args):
    work, deck_name = args
    try:
        subprocess.run([HSPICE, "-i", deck_name, "-o", deck_name[:-3]],
                       cwd=work, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return deck_name, {}
    lis = Path(work) / (deck_name[:-3] + ".lis")
    text = lis.read_text(errors="replace") if lis.exists() else ""
    vals = {}
    for n in NAMES:
        m = re.findall(rf"(?im)^\s*{re.escape(n)}\s*=\s*(\S+)", text)
        if m:
            try:
                vals[n] = hnum(m[-1])
            except ValueError:
                pass
    return deck_name, vals


def evaluate(c: Circuit, params: dict) -> dict:
    work = tempfile.mkdtemp(prefix=f"rt_{c.name}_", dir="/tmp")
    try:
        (Path(work) / "circuit_hspice.cir").write_text(c.cell)
        jobs = []
        for corner in CORNERS:
            for load in ("max", "min"):
                name = f"{corner}_{load}.sp"
                text = c.inject(c.decks[(corner, load)], params)
                text = re.sub(r'(?im)^\.include\s+"[^"]*?([^"/\\]+\.pm)"',
                              lambda m: f'.include "{(ROOT / "asap7_pdk" / "models" / "hspice" / m.group(1))}"',
                              text)
                (Path(work) / name).write_text(text)
                jobs.append((work, name))
        res = {}
        with cf.ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for name, vals in pool.map(run_one, jobs):
                corner, load = name[:-3].rsplit("_", 1)
                res.setdefault(corner, {}).update(vals)
        return res
    finally:
        shutil.rmtree(work, ignore_errors=True)


def margins(circuit: str, res: dict):
    """Normalised margin per (corner, spec). Negative = violated."""
    out = []
    for corner in CORNERS:
        m = res.get(corner, {})
        for spec, bound in SPECS[circuit]:
            v = m.get(spec)
            if v is None or v != v:
                out.append((corner, spec, -10.0))
                continue
            if spec == "ugf1":
                out.append((corner, spec, math.log10(max(v, 1.0)) - math.log10(bound)))
            else:
                out.append((corner, spec, (v - bound) / abs(bound)))
    return out


def score(circuit: str, res: dict) -> float:
    ms = margins(circuit, res)
    worst = min(v for _, _, v in ms)
    mean = sum(min(v, 0.5) for _, _, v in ms) / len(ms)
    return worst + 0.05 * mean          # worst-case first, mild tiebreak


def clip(c: Circuit, p: dict) -> dict:
    return {k: min(max(v, c.lo[k]), c.hi[k]) for k, v in p.items()}


def search(c: Circuit, seeds, budget: int, rng: random.Random):
    best_p, best_s, best_r = None, -1e9, None
    evals = 0
    for s in seeds:
        p = clip(c, s)
        r = evaluate(c, p)
        sc = score(c.name, r)
        evals += 1
        print(f"    seed  score={sc:+.4f}", flush=True)
        if sc > best_s:
            best_p, best_s, best_r = p, sc, r
    step = 0.30
    stall = 0
    while evals < budget:
        cand = dict(best_p)
        k = max(1, int(len(c.vars) * rng.uniform(0.2, 0.7)))
        for name in rng.sample(c.vars, k):
            span = c.hi[name] - c.lo[name]
            if c.hi[name] / max(c.lo[name], 1e-30) > 50:      # log-scaled variable
                lo, hi = math.log10(c.lo[name]), math.log10(c.hi[name])
                cur = math.log10(max(best_p[name], c.lo[name]))
                cand[name] = 10 ** (cur + rng.gauss(0, step) * (hi - lo))
            else:
                cand[name] = best_p[name] + rng.gauss(0, step) * span
        cand = clip(c, cand)
        r = evaluate(c, cand)
        sc = score(c.name, r)
        evals += 1
        if sc > best_s:
            best_p, best_s, best_r = cand, sc, r
            step = min(step * 1.3, 0.5)
            stall = 0
            print(f"    [{evals:3d}] score={sc:+.4f} *", flush=True)
        else:
            stall += 1
            if stall > 12:
                step = max(step * 0.6, 0.02)
                stall = 0
        if best_s > 0.08:                 # comfortably passing everywhere
            break
    return best_p, best_s, best_r, evals


def report(circuit: str, res: dict):
    ms = margins(circuit, res)
    bad = [(c_, s_, v) for c_, s_, v in ms if v < 0]
    per = {}
    for c_, s_, v in ms:
        per.setdefault(c_, []).append(v)
    npass = sum(1 for c_ in CORNERS if min(per[c_]) >= 0)
    return npass, bad


def main():
    which = sys.argv[2].split(",") if len(sys.argv) > 2 else list(SPECS)
    budget = int(sys.argv[3]) if len(sys.argv) > 3 else 250
    rng = random.Random(20260808)
    summary = {}
    for name in which:
        print(f"\n=== {name} ===", flush=True)
        c = Circuit(name)
        base = dict(c.default)
        r0 = evaluate(c, base)
        s0 = score(name, r0)
        n0, bad0 = report(name, r0)
        print(f"  baseline: {n0}/12 corners pass, score={s0:+.4f}", flush=True)
        for cc, ss, vv in bad0[:8]:
            print(f"      {cc:12s} {ss:9s} margin={vv:+.3f}")

        seeds = [base]
        # physics-guided seeds: push the bias/compensation knobs the analysis
        # pointed at, then let the search take over from whichever wins
        for k in c.vars:
            if "bias" in k.lower():
                for f in (5.0, 10.0):
                    s = dict(base); s[k] = min(base[k] * f, c.hi[k]); seeds.append(s)
            if k.lower().startswith("c_c") or k.lower() == "c_fb":
                for f in (2.0, 0.5):
                    s = dict(base); s[k] = base[k] * f; seeds.append(s)
        mid = {k: (c.lo[k] + c.hi[k]) / 2 for k in c.vars}
        seeds.append(mid)

        p, s, r, ev = search(c, seeds, budget, rng)
        n, bad = report(name, r)
        print(f"  tuned:    {n}/12 corners pass, score={s:+.4f}  ({ev} evals)", flush=True)
        for cc, ss, vv in bad[:8]:
            print(f"      {cc:12s} {ss:9s} margin={vv:+.3f}")
        summary[name] = {
            "baseline_pass": n0, "baseline_score": s0,
            "tuned_pass": n, "tuned_score": s,
            "default": base, "tuned": p, "evals": ev,
            "bounds": {k: [c.lo[k], c.hi[k]] for k in c.vars},
            "remaining_violations": [[a, b, v] for a, b, v in bad],
        }
        (ROOT / "retune_result.json").write_text(json.dumps(summary, indent=1))
    print("\n=== SUMMARY ===")
    for k, v in summary.items():
        print(f"{k:20s} {v['baseline_pass']:2d}/12 -> {v['tuned_pass']:2d}/12   "
              f"score {v['baseline_score']:+.4f} -> {v['tuned_score']:+.4f}")


if __name__ == "__main__":
    main()
