#!/usr/bin/env python3
"""The ASAP7 sizing box, derived from the defaults by one rule.

Rule, applied identically to all sixteen circuits:

    every variable ranges over [default/5, default*5]

with two physical qualifications:

    L multipliers are clamped to >= 1.0, because the multiplier is against
      ASAP7's 21 nm minimum channel and a shorter one does not exist;
    M multipliers are integers >= 1.

CLOAD and VCM are held fixed.  Neither is referenced by the testbench -- the
load is PARAM_CLOAD and the common mode is supply_voltage*VCM_ratio -- and the
load in particular is an operating condition of the specification, not
something a sizing search is entitled to move.

The upstream sky130 config.json cannot be used directly here: for every
capacitor and bias current it stores a box of [1e-10, 0.2*default], which
places the default outside its own range.  L is also unusable as stored,
since [0.333, 3.0] against a 21 nm minimum would ask for a 7 nm channel.
"""
import re

FIXED = {"CLOAD", "VCM"}

SUFFIX = {"t": 1e12, "g": 1e9, "x": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6,
          "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18}


def parse_value(tok):
    tok = tok.strip()
    m = re.match(r"^([-+]?[\d.]+(?:[eE][-+]?\d+)?)\s*([a-zA-Z]*)$", tok)
    if not m:
        return None, ""
    v = float(m.group(1))
    suf = m.group(2).lower()
    if suf.startswith("meg"):
        return v * 1e6, "meg"
    if suf and suf[0] in SUFFIX:
        return v * SUFFIX[suf[0]], suf[0]
    return v, ""


def kind(name):
    if "_L_" in name or name.endswith("_L"):
        return "L"
    if "_W_" in name or name.endswith("_W"):
        return "W"
    if "_M_" in name or name.endswith("_M"):
        return "M"
    return "other"


def build(defaults):
    """defaults: {name: raw token}.  Returns (names, lo, hi, is_int, fmt)."""
    names, lo, hi, isint, unit = [], [], [], [], []
    for n, tok in defaults.items():
        if n in FIXED:
            continue
        v, suf = parse_value(tok)
        if v is None or v == 0:
            continue
        k = kind(n)
        a, b = v / 5.0, v * 5.0
        if k == "L":
            a = max(a, 1.0)
            b = max(b, a * 1.0001)
        if k == "M":
            a = max(1.0, round(a))
            b = max(a + 1, round(b))
        names.append(n)
        lo.append(a)
        hi.append(b)
        isint.append(k == "M")
        unit.append(suf)
    return names, lo, hi, isint, unit


def render(names, unit, x):
    """Turn a raw vector back into HSPICE .param tokens."""
    out = {}
    for n, u, v in zip(names, unit, x):
        if u:
            out[n] = f"{v / SUFFIX[u] if u in SUFFIX else v:.6g}{u}"
        else:
            out[n] = f"{v:.6g}"
    return out
