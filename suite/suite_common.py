#!/usr/bin/env python3
"""Specifications, pass rules and statistics shared by both circuit families.

The two families are graded on the same three loop metrics -- gain, unity-gain
frequency, phase margin -- because those mean the same thing in both.  Beyond
that they differ for physical reasons, and pretending otherwise would be
wrong: an LDO is graded on how well it regulates (vout under load, and phase
margin at two load points), an amplifier has no regulation target but its
testbench already yields CMRR, PSRR, offset, slew rate and power.

Everything a testbench measures is reported.  Only the subset listed in SPECS
carries a bound.  Adding a bound later is then a one-line change here rather
than an edit to twenty testbenches.
"""
import math

# --- gain margin -----------------------------------------------------------
# HSPICE VP() wraps into (-180, 180], so a loop that has already lagged past
# -180 degrees before unity gain reappears with a large positive phase margin.
# Two of sixteen amplifier sizings passed pm > 60 while being conditionally
# unstable (measured +2.3 dB and +7.4 dB of gain at the phase crossing).
# gmarg is the gain where the phase crosses zero; it must be safely negative,
# and no crossing at all is the good case.
GAIN_MARGIN_DB = 6.0

AMP_SPECS = [
    # gain and ugf are AnalogGym's own numbers, kept: measured across the
    # sixteen under mismatch, per-circuit median gain is 64-86 dB, so 60 dB is
    # not what binds. Phase margin is.
    ("gain",  ">", 60.0),
    ("ugf",   ">", 1e6),
    # 60 deg comes from AnalogGym's sky130 configuration, at 1.8 V. Lu chose
    # 45 deg when he set the LDO specification for ASAP7, and this is his
    # number rather than an invented one -- the only threshold that moves.
    #
    # Calibration, from 300 mismatch samples per circuit at the shipped design
    # points. A gate is only useful if it is sensitive; the vendor tunes for
    # yield and learns nothing from a gate reading 0 % or 100 % everywhere:
    #
    #   60/1M/60 (sky130)  median 11.0 %, 3 circuits at 0 %
    #   60/1M/45 (here)    median 20.2 %, spread 0-96 %
    #
    # And it is improvable, which matters more than the median: the two
    # circuits at 0 % (HoiLee_AFFC, Leung_NMCF) both reach 100 % on the
    # corner-robust sizings, which were not even optimised for mismatch.
    ("pm",    ">", 45.0),
    ("gmarg", "<", -GAIN_MARGIN_DB),      # absent = pass
    # Without a power bound the search buys gain and bandwidth with current:
    # the first unconstrained run returned "passing" sizings drawing 111 A and
    # 33.6 A at 0.7 V.
    #
    # The bound is set to leave the benchmark's difficulty alone and only kill
    # the pathological. Measured across the sixteen: the shipped design points
    # draw 15 uW to 694 uW, and the corner-robust sizings 37 uW to 10.4 mW.
    # 1 mW therefore passes every shipped point with 1.4x to spare, while a
    # 78 W design misses by nearly five orders of magnitude. A tighter bound
    # (100 uW was tried) fails 9 of the 16 shipped points, which would be
    # changing the problem rather than closing a hole in it.
    ("power", "<", 1e-3),
]

# Lu's five, from MC_SIZING_BENCHMARK.md section 4 and run_mc_baseline.py.
# vout_max's bound is the only per-circuit number in the whole suite.
LDO_VOUT_TGT = {"ldo_1": 0.40, "ldo_2": 0.38, "ldo_simple": 0.35,
                "ldo_folded_cascode": 0.35, "ldo_tb": 0.42}
LDO_SPECS = [
    ("vout_max", ">", None),              # per circuit, see LDO_VOUT_TGT
    ("dcgain1",  ">", 40.0),
    ("ugf1",     ">", 1e6),
    ("pm1",      ">", 45.0),
    ("pm2",      ">", 45.0),
    # Same wrap hazard as the amplifiers, at both load points.
    ("gmarg1",   "<", -GAIN_MARGIN_DB),   # absent = pass
    ("gmarg2",   "<", -GAIN_MARGIN_DB),
]

# Measured and reported, deliberately ungraded. Listed so it is visible that
# the omission is a decision rather than an oversight -- in particular there is
# no bound on supply current, and an unconstrained search will happily buy
# gain and bandwidth with it (111 A was observed before power was added to the
# objective).
AMP_REPORTED = ["vos", "cmrr", "psrr_p", "psrr_n"]
# iq is deliberately still ungraded on the LDO side, unlike power on the
# amplifier side. iq_max is taken at maximum load, so it is dominated by the
# load current rather than the regulator's own draw, and iq_min would need a
# survey of what is achievable before a number could be defended. Adding an
# invented bound here would be the same mistake the amplifier 100 uW trial
# made, without even the measurement to catch it.
LDO_REPORTED = ["vout_min", "iq_max", "iq_min", "dcgain2", "ugf2",
                "psrr1", "psrr2"]


def specs_for(circuit, family):
    if family == "amp":
        return [(n, op, b) for n, op, b in AMP_SPECS]
    out = []
    for n, op, b in LDO_SPECS:
        out.append((n, op, LDO_VOUT_TGT[circuit] if b is None else b))
    return out


def absent(v):
    """A measure that produced no usable number.

    HSPICE reports a measure that found nothing as ``failed``, and the parsers
    turn that into NaN rather than None.  NaN then silently fails every
    comparison -- ``nan < -6`` is False -- so a gain margin that simply never
    crossed zero, which is the healthy case, was being scored as a failure.
    That alone took ldo_folded_cascode from 98 % yield to 0 %.
    """
    return v is None or v != v


def check(metrics, specs):
    """Per-spec verdict plus the overall pass.

    A missing value fails, with one exception: gmarg absent means the phase
    never crossed zero, which is the stable case.  Without that exception the
    healthiest designs would be marked failures.
    """
    out, ok = {}, True
    for name, op, bound in specs:
        v = metrics.get(name)
        if absent(v):
            v = None
            passed = name.startswith("gmarg")
            out[name] = {"value": None, "op": op, "bound": bound,
                         "pass": passed,
                         "note": "no phase crossing (good)" if passed
                                 else "not measured"}
        else:
            passed = (v > bound) if op == ">" else (v < bound)
            out[name] = {"value": v, "op": op, "bound": bound, "pass": passed}
        ok = ok and out[name]["pass"]
    return out, ok


def wilson(k, n, z=1.96):
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    d = 1.0 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def sigma_margins(samples, specs):
    """(mean - bound)/std per spec, over the samples that produced a value.

    A spec that produced no value anywhere gets None rather than being
    silently dropped: dropping it is how a design point that makes a metric
    unmeasurable scores a perfect margin and zero yield at the same time.
    """
    out = {}
    for name, op, bound in specs:
        if name.startswith("gmarg"):
            # A sigma-margin over gain margin would describe the wrong
            # population. Most samples have no zero-phase crossing at all, so
            # the statistic would be taken over the handful that do -- and
            # those are precisely the unhealthy ones. A run with 499 clean
            # samples and one crossing would report either nothing or a margin
            # computed from a single point, neither of which says anything
            # about the 500. Gain margin is a per-sample guard; it belongs in
            # the pass rule and in failure_counts, not here.
            out[name] = None
            continue
        vals = [s[name] for s in samples
                if s and not absent(s.get(name))]
        if len(vals) < 2:
            out[name] = None
            continue
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)
        sd = math.sqrt(var)
        if sd <= 0:
            out[name] = float("inf") if (
                (mean > bound) if op == ">" else (mean < bound)) else float("-inf")
            continue
        out[name] = ((mean - bound) / sd) if op == ">" else ((bound - mean) / sd)
    return out


def min_sigma_margin(margins, specs):
    """Worst margin, treating an unmeasurable spec as minus infinity.

    Taking the worst over only the metrics that produced a value lets a design
    point score well by making a metric unmeasurable: with ugf1 and pm1 no
    longer resolving, the remaining margins can read 4.47 while the yield is
    zero, since a sample passes only when every graded metric is present.
    Treating an absent one as -inf keeps the two consistent.
    """
    worst = None
    for name, _, _ in specs:
        m = margins.get(name)
        if absent(m):
            if name.startswith("gmarg"):
                continue                   # absent gmarg is the stable case
            return float("-inf")
        if worst is None or m < worst:
            worst = m
    return worst
