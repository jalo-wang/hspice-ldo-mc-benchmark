#!/usr/bin/env python3
"""Worst-case-over-12-corners evaluation, batched.

Checking corners after optimising at TT does not work: the second pass drove
ugf and pm to sit exactly on their limits to save power, and those solutions
hold up at 1 to 4 corners out of 12.  The corner has to be inside the
objective, which is the same lesson the LDO side produced about yield.

Batching: one HSPICE call per process, with (population x that process's four
corners) stacked as .ALTER sections.  .ALTER may redefine .param and .temp,
so supply and temperature ride along with the sizing; only the model card
cannot change, which is why the split is by process.

The DC sweep is a three-point list rather than a range, so Power is available
at -40 / 27 / 125 C in every deck at almost no cost, and the right one is
picked per corner in Python.
"""
import os, re, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ampkit2 as A

# (process, vdd_scale, temperature)
CORNERS = {
    "tt_nom":     ("TT", 1.0, 27),
    "tt_vlo_tlo": ("TT", 0.9, -40),
    "tt_vhi_thi": ("TT", 1.1, 125),
    "tt_vlo_thi": ("TT", 0.9, 125),
    "ss_nom":     ("SS", 1.0, 27),
    "ss_vlo_thi": ("SS", 0.9, 125),
    "ss_vlo_tlo": ("SS", 0.9, -40),
    "ss_vhi_tlo": ("SS", 1.1, -40),
    "ff_nom":     ("FF", 1.0, 27),
    "ff_vhi_thi": ("FF", 1.1, 125),
    "ff_vlo_tlo": ("FF", 0.9, -40),
    "ff_vhi_tlo": ("FF", 1.1, -40),
}
BY_PROC = {}
for k, (p, s, t) in CORNERS.items():
    BY_PROC.setdefault(p, []).append((k, s, t))

TEMPS = [-40, 27, 125]
PWR = {-40: "pw_m40", 27: "pw_27", 125: "pw_125"}


def corner_base(circuit, proc):
    txt = A.read_tb(circuit)
    keep = []
    for ln in txt.splitlines():
        s = ln.strip().lower()
        if s.startswith(".end") or s.startswith(".print"):
            continue
        if s.startswith(".option"):
            # POST=2 writes a waveform file per .ALTER section.  With a few
            # hundred sections that is tens of megabytes per run and it filled
            # the root filesystem to 100 %.  Every number used here comes from
            # .measure, which does not need the waveforms.
            keep.append(".OPTION POST=0 ACCURATE RUNLVL=5 BRIEF")
            continue
        if s.startswith(".dc temp"):
            keep.append(".DC temp POI 3 -40 27 125")
            continue
        if re.match(r"\.meas(ure)?\s+dc\s+", s):
            continue          # replaced below with per-temperature versions
        if s.startswith(".param supply_voltage"):
            keep.append(".PARAM supply_voltage = '0.7*vdd_scale'")
            continue
        keep.append(ln.replace("7nm_TT_160803.pm", f"7nm_{proc}_160803.pm"))
    keep.append(".param vdd_scale=1.0")
    for t in TEMPS:
        keep.append(f".meas dc iv_{PWR[t]} find i(VVDDdc) at={t}")
        keep.append(f".meas dc {PWR[t]} param='-1*iv_{PWR[t]}*supply_voltage'")
    keep += A.GUARD_LINES
    return "\n".join(keep)


def evaluate_corners(circuit, pop, workdir):
    """Returns [{corner: metrics}] per population member."""
    os.makedirs(workdir, exist_ok=True)
    out = [dict() for _ in pop]
    for proc, cors in BY_PROC.items():
        chunks = [corner_base(circuit, proc)]
        order = []
        first = True
        for name, scale, temp in cors:
            for idx, d in enumerate(pop):
                blk = ([f".param vdd_scale={scale}", f".temp {temp}"]
                       + [f".param {k}={v}" for k, v in d.items()])
                if first:
                    first = False
                    chunks.append("\n".join(blk))
                else:
                    chunks.append(".alter")
                    chunks.append("\n".join(blk))
                order.append((idx, name, temp))
        chunks.append(".end")
        sp = os.path.join(workdir, f"c{proc}.sp")
        open(sp, "w").write("\n".join(chunks) + "\n")
        subprocess.run([A.HSPICE, "-i", sp,
                        "-o", os.path.join(workdir, f"c{proc}")],
                       env=A.ENV, cwd=f"{A.ROOT}/tb",
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        lis = os.path.join(workdir, f"c{proc}.lis")
        if not os.path.exists(lis):
            continue
        txt = open(lis, errors="replace").read()
        cols = {k: A.series(txt, v) for k, v in
                (("gain", "dcgain"), ("ugf", "gain_bandwidth_product"),
                 ("pm", "phase_in_deg"), ("gmarg", "gmarg"))}
        for t in TEMPS:
            cols[PWR[t]] = A.series(txt, PWR[t])
        for j, (idx, name, temp) in enumerate(order):
            m = {}
            for k in ("gain", "ugf", "pm", "gmarg"):
                s = cols[k]
                m[k] = s[j] if j < len(s) else None
            s = cols[PWR[temp]]
            m["power"] = s[j] if j < len(s) else None
            out[idx][name] = m
    return out


def worst_violation(per_corner, gm_db=6.0):
    """Largest normalised shortfall over the twelve corners."""
    import math
    worst = 0.0
    if len(per_corner) < len(CORNERS):
        return 1e3
    for name, m in per_corner.items():
        if m is None or m.get("gain") is None or m.get("ugf") is None \
                or m.get("pm") is None or m["ugf"] <= 0:
            return 1e3
        v = (max(0.0, (60.0 - m["gain"]) / 10.0)
             + max(0.0, 6.0 - math.log10(m["ugf"]))
             + max(0.0, (60.0 - m["pm"]) / 10.0))
        if m.get("gmarg") is not None:
            v += max(0.0, (m["gmarg"] + gm_db) / 10.0)
        worst = max(worst, v)
    return worst


def nominal_power(per_corner):
    m = per_corner.get("tt_nom") or {}
    p = m.get("power")
    return p if (p and p > 0) else None
