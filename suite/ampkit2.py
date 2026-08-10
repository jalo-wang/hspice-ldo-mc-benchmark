#!/usr/bin/env python3
"""Sizing harness for the sixteen ASAP7 amplifiers.

Two jobs:
  * read HSPICE .lis measure blocks correctly (engineering suffixes, and one
    block per .ALTER rather than only the last one)
  * evaluate a whole population of sizings in a single HSPICE invocation by
    stacking .ALTER sections, the same lever the MC engine uses -- .ALTER may
    redefine a .param even though it may not redefine an element

Beyond the three specified metrics it also collects two guards:

  gmarg -- the gain where the loop phase crosses zero.  VP() wraps into
    (-180, 180], so an amplifier that lags past -180 before unity gain
    reappears with a large positive "phase margin"; if the loop still has
    gain at the zero-phase crossing it is unstable whatever pm reads.
  power -- the testbench's own .meas Power.  With only gain, ugf and pm
    specified, a search is free to buy all three with supply current, and
    it does: unconstrained solutions draw tens of amps.
"""
import os, re, shutil, subprocess, sys, tempfile

# Where the amplifier netlists, testbenches and variable files live. Defaults
# to the copy shipped inside this package; AMP_ROOT overrides it.
_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get(
    "AMP_ROOT",
    os.path.join(os.path.dirname(_HERE), "circuits", "_amps"))

# Both site-specific. Set HSPICE_BIN, or just have hspice on PATH.
HSPICE = os.environ.get("HSPICE_BIN") or shutil.which("hspice") or "hspice"

# The licence server is whatever SNPSLMD_LICENSE_FILE or LM_LICENSE_FILE says;
# this passes the environment through rather than naming one.
ENV = dict(os.environ)

CIRCUITS = ["Alfio_RAFFC_Pin_3", "Fan_SMC_Pin_3", "HoiLee_AFFC_Pin_3",
            "Leung_DFCFC1_Pin_3", "Leung_DFCFC2_Pin_3", "Leung_NMCF_Pin_3",
            "Leung_NMCNR_Pin_3", "Peng_ACBC_Pin_3", "Peng_IAC_Pin_3",
            "Peng_TCFC_Pin_3", "Qu2017_AZC_Pin_3", "Ramos_PFC_Pin_3",
            "Sau_CFCC_Pin_3", "Song_DACFC_Pin_3", "Tan_CLIA_Pin_3",
            "Yan_AZ_Pin_3"]

METRICS = {"gain": "dcgain", "ugf": "gain_bandwidth_product",
           "pm": "phase_in_deg", "gmarg": "gmarg", "power": "Power",
           "vos": "vos25",
           # Measured by the testbench all along, never extracted. Reported,
           # not graded -- an amplifier's rejection and offset belong in a
           # result even when nobody has set a bound on them.
           "cmrr": "cmrrdc", "psrr_p": "DCPSRp", "psrr_n": "DCPSRn"}
SPEC = {"gain": 60.0, "ugf": 1.0e6, "pm": 60.0}

GUARD_LINES = [".meas ac gmarg find vdb(opout) when vp(opout)=0 fall=1"]

SUFFIX = {"t": 1e12, "g": 1e9, "x": 1e6, "k": 1e3,
          "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18}


def to_float(tok):
    tok = tok.strip().lower()
    if not tok or "fail" in tok or "not found" in tok:
        return None
    m = re.match(r"^([-+]?[\d.]+(?:e[-+]?\d+)?)([a-z]*)$", tok)
    if not m:
        return None
    v, suf = float(m.group(1)), m.group(2)
    if not suf:
        return v
    if suf.startswith("meg"):
        return v * 1e6
    if suf[0] in SUFFIX:
        return v * SUFFIX[suf[0]]
    return None


def series(lis_text, name):
    # HSPICE echoes measure names folded to lower case, so .meas Power
    # comes back as "power=".
    return [to_float(m.group(1)) for m in
            re.finditer(rf"^\s*{re.escape(name)}\s*=\s*(\S+)", lis_text,
                        re.M | re.I)]


def read_tb(circuit):
    return open(f"{ROOT}/tb/TB_{circuit}_ACDC.sp").read()


def read_vars(circuit):
    vals = {}
    for m in re.finditer(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([-\d.eE+]+[a-zA-Z]*)",
                         open(f"{ROOT}/vars/{circuit}").read()):
        vals[m.group(1)] = m.group(2)
    return vals


def base_deck(circuit, fast=True):
    """Testbench, optionally with the temperature sweep collapsed to one point.

    .DC temp -40 125 0.1 is 1651 points and eats 4.5 of the 4.6 seconds a run
    takes, but only the temperature-drift measures need the range.  Collapsing
    it to a single point at 25 C leaves gain / ugf / pm bit-identical and keeps
    Ivdd25 and Power, which are FIND ... AT=25 and so still resolve.
    """
    txt = read_tb(circuit)
    keep = []
    for ln in txt.splitlines():
        s = ln.strip().lower()
        if s.startswith(".end"):
            continue
        if fast:
            if s.startswith(".dc temp"):
                keep.append(".DC temp 25 25 1")
                continue
            # these need the swept range; the single point cannot supply it
            if re.match(r"\.meas(ure)?\s+dc\s+(maxval|minval|avgval|ppavl|tc)\b", s):
                continue
            if s.startswith(".print"):
                continue
        keep.append(ln)
    keep += GUARD_LINES
    return "\n".join(keep)


def deck_with_population(circuit, pop, fast=True):
    chunks = [base_deck(circuit, fast)]
    chunks.append("\n".join(f".param {k}={v}" for k, v in pop[0].items()))
    for d in pop[1:]:
        chunks.append(".alter")
        chunks.append("\n".join(f".param {k}={v}" for k, v in d.items()))
    chunks.append(".end")
    return "\n".join(chunks) + "\n"


def evaluate(circuit, pop, fast=True, workdir=None):
    wd = workdir or tempfile.mkdtemp(prefix="amp_", dir="/tmp")
    os.makedirs(wd, exist_ok=True)
    sp = os.path.join(wd, "run.sp")
    open(sp, "w").write(deck_with_population(circuit, pop, fast))
    subprocess.run([HSPICE, "-i", sp, "-o", os.path.join(wd, "run")],
                   env=ENV, cwd=f"{ROOT}/tb",
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    lis = os.path.join(wd, "run.lis")
    if not os.path.exists(lis):
        return [None] * len(pop)
    txt = open(lis, errors="replace").read()
    cols = {k: series(txt, v) for k, v in METRICS.items()}
    out = []
    for i in range(len(pop)):
        # gain/ugf/pm must be present; gmarg is legitimately absent when the
        # phase never reaches zero, and that is the good case
        if any(i >= len(cols[k]) for k in ("gain", "ugf", "pm")):
            out.append(None)
            continue
        out.append({k: (cols[k][i] if i < len(cols[k]) else None)
                    for k in METRICS})
    return out


def stable(m):
    """No zero-phase crossing, or the loop has already lost gain by then."""
    if m is None:
        return False
    g = m.get("gmarg")
    return g is None or g < 0.0


def passes(m, gm_db=0.0):
    if m is None or not stable(m):
        return False
    if m.get("gmarg") is not None and m["gmarg"] > -gm_db:
        return False
    for k, lim in SPEC.items():
        if m.get(k) is None or m[k] <= lim:
            return False
    return True
