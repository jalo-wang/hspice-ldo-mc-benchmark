#!/usr/bin/env python3
"""Mismatch Monte-Carlo for the sixteen amplifiers.

The corner result reported earlier is nominal: one simulation per corner, no
device mismatch anywhere.  It says nothing about yield, and it must not be
quoted as if it did.  This adds the missing axis using the LDO package's own
mismatch model, so the two sides are measured the same way.

Model (MC_SIZING_BENCHMARK.md section 2, verbatim):

    sigma_i = SIG_VT / sqrt(WEFF_UM * L_um * NFIN_i)
    SIG_VT  = 2e-3 V*um,  WEFF_UM = 0.07 um

with one addition the LDO cells never needed: the amplifier netlists carry a
device multiplier m=, and m devices in parallel average their mismatch, so the
area under the root includes it.  Leaving m out would overstate the spread on
every mirror that uses it.

Mechanics follow the LDO engine: every instance carries DELVTRAND=dvt_<n>, a
sample is a .param redefinition, and K samples ride in one deck as .ALTER
sections -- .ALTER cannot redefine an element inside a subcircuit but handles
.param cleanly.  One HSPICE invocation per (circuit, corner) covers all K
samples, which is what makes this affordable at twelve corners.

Draws are generated up front from random.Random(seed) in fixed (sample,
device) order, so two design points see the same numbers (common random
numbers) and only the sigmas differ.
"""
from __future__ import annotations

import math, os, re, random, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ampkit2 as A
import ampcorner

SIG_VT = 2e-3
WEFF_UM = 0.07

SUF = {"t": 1e12, "g": 1e9, "x": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6,
       "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18}

DEV_RE = re.compile(
    r"^(?P<name>m\S+)\s+(?P<rest>.*?)\b(?P<model>[np]mos_(?:rvt|lvt|slvt))\b"
    r"(?P<tail>.*)$", re.I)


def _num(tok):
    tok = tok.strip()
    m = re.match(r"^([-+]?[\d.]+(?:[eE][-+]?\d+)?)\s*([a-zA-Z]*)$", tok)
    if not m:
        return None
    v = float(m.group(1))
    s = m.group(2).lower()
    if not s:
        return v
    if s.startswith("meg"):
        return v * 1e6
    return v * SUF[s[0]] if s[0] in SUF else None


def evaluate_expr(expr, params):
    """Evaluate an HSPICE parameter expression numerically.

    Only the forms these netlists actually use: names, numbers with unit
    suffixes, * and parentheses.  Anything else raises rather than guessing.
    """
    toks = re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[\d.]+[a-zA-Z]*|[()*+\-/]", expr)
    out = []
    for t in toks:
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", t):
            if t not in params:
                raise KeyError(f"unknown parameter {t!r} in {expr!r}")
            out.append("(" + repr(float(_num(str(params[t])))) + ")")
        elif re.match(r"^[\d.]", t):
            v = _num(t)
            if v is None:
                raise ValueError(f"bad number {t!r} in {expr!r}")
            out.append("(" + repr(v) + ")")
        else:
            out.append(t)
    return float(eval("".join(out), {"__builtins__": {}}, {}))   # noqa: S307


def devices(circuit):
    """[(instance name, L expression, NFIN expression, m expression)]"""
    path = f"{A.ROOT}/netlist/{circuit}"
    out = []
    for line in open(path):
        s = line.strip()
        if not s or s.startswith("*") or s.startswith("."):
            continue
        if not re.match(r"^m\S*\s", s, re.I):
            continue
        l = re.search(r"\bl\s*=\s*'([^']*)'", s, re.I)
        n = re.search(r"\bnfin\s*=\s*'([^']*)'", s, re.I)
        mm = re.search(r"\bm\s*=\s*'([^']*)'", s, re.I)
        if not (l and n):
            continue
        out.append((s.split()[0], l.group(1), n.group(1),
                    mm.group(1) if mm else "1"))
    return out


def sigmas(circuit, params):
    out = []
    for name, le, ne, me in devices(circuit):
        L_m = evaluate_expr(le, params)          # metres
        nfin = evaluate_expr(ne, params)
        mult = evaluate_expr(me, params)
        L_um = L_m * 1e6
        area = WEFF_UM * L_um * max(nfin, 1e-9) * max(mult, 1e-9)
        out.append((name, SIG_VT / math.sqrt(area)))
    return out


def mc_cell(circuit):
    """Netlist with DELVTRAND=dvt_<n> appended to every device."""
    path = f"{A.ROOT}/netlist/{circuit}"
    out, i = [], 0
    for line in open(path):
        s = line.rstrip("\n")
        t = s.strip()
        if t and not t.startswith("*") and not t.startswith(".") \
                and re.match(r"^m\S*\s", t, re.I) \
                and re.search(r"\bnfin\s*=", t, re.I):
            s = s + f" DELVTRAND=dvt_{i}"
            i += 1
        out.append(s)
    return "\n".join(out) + "\n", i


def draws(ndev, nrun, seed):
    rng = random.Random(seed)
    return [[rng.gauss(0.0, 1.0) for _ in range(ndev)] for _ in range(nrun)]


def run(circuit, params, nrun=200, seed=987654, corner="tt_nom", workdir=None):
    """Returns a list of per-sample metric dicts (None for a dead sample)."""
    proc, scale, temp = ampcorner.CORNERS[corner]
    sig = sigmas(circuit, params)
    cell, ndev = mc_cell(circuit)
    assert ndev == len(sig), f"{ndev} devices tagged but {len(sig)} sigmas"
    dr = draws(ndev, nrun, seed)

    wd = workdir or f"/tmp/ampmc_{circuit}_{corner}"
    os.makedirs(wd, exist_ok=True)
    cellpath = os.path.join(wd, "cell.cir")
    open(cellpath, "w").write(cell)

    # Build from the fast nominal deck rather than the corner deck.  The corner
    # deck replaces the DC measures with per-temperature power probes named
    # pwr_*, so a deck built from it carries no Power and no vos25 at all --
    # every MC sample then fails a power bound for a reason that has nothing to
    # do with the circuit.  base_deck keeps them (they are FIND ... AT=25) and
    # collapses the temperature sweep to a single point, which is what a
    # single-corner MC run wants anyway.
    body = A.base_deck(circuit, fast=True)
    body = body.replace("7nm_TT_160803.pm", f"7nm_{proc}_160803.pm")
    body = re.sub(r"^\.include\s+'\.\./netlist/[^']*'", f".include '{cellpath}'",
                  body, flags=re.M | re.I)
    body = re.sub(r"(?im)^\.OPTION\b.*$",
                  ".OPTION POST=0 ACCURATE RUNLVL=5 BRIEF", body)
    body = re.sub(r"(?im)^\.PARAM\s+supply_voltage\s*=.*$",
                  ".PARAM supply_voltage = '0.7*vdd_scale'", body)
    # Put the single DC point at this corner's temperature, and move the two
    # measures that are pinned to 25 C along with it.
    body = re.sub(r"(?im)^\.DC\s+temp\b.*$", f".DC temp {temp} {temp} 1", body)
    body = re.sub(r"(?i)\bAT\s*=\s*25\b", f"AT={temp}", body)
    lines = [body, f".param vdd_scale={scale}"]
    lines += [f".param {k}={v}" for k, v in params.items()]

    def dvt(sample):
        return "\n".join(f".param dvt_{i}={s * d:.6e}"
                         for i, ((_, s), d) in enumerate(zip(sig, sample)))

    lines.append(dvt(dr[0]))
    for s in dr[1:]:
        lines.append(".alter")
        lines.append(dvt(s))
    lines.append(".end")

    sp = os.path.join(wd, "mc.sp")
    open(sp, "w").write("\n".join(lines) + "\n")
    subprocess.run([A.HSPICE, "-i", sp, "-o", os.path.join(wd, "mc")],
                   env=A.ENV, cwd=f"{A.ROOT}/tb",
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    lis = os.path.join(wd, "mc.lis")
    if not os.path.exists(lis):
        return [None] * nrun
    txt = open(lis, errors="replace").read()
    cols = {k: A.series(txt, v) for k, v in A.METRICS.items()}
    out = []
    for i in range(nrun):
        if any(i >= len(cols[k]) for k in ("gain", "ugf", "pm")):
            out.append(None)
            continue
        out.append({k: (cols[k][i] if i < len(cols[k]) else None)
                    for k in A.METRICS})
    return out


def sample_passes(m, gm_db=6.0):
    if m is None or m.get("gain") is None or m.get("ugf") is None \
            or m.get("pm") is None:
        return False
    if m["gain"] <= 60 or m["ugf"] <= 1e6 or m["pm"] <= 60:
        return False
    g = m.get("gmarg")
    return g is None or g < -gm_db


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))
