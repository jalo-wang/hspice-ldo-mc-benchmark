#!/usr/bin/env python3
"""LDO side of the suite: nominal, twelve corners, mismatch MC.

Delegates to the package's own driver so a vendor's numbers here are the
numbers the acceptance protocol produces. Parameters are physical values keyed
by the names in config_asap7.json; the driver's normalised [0,1] interface is
still there for optimisers that prefer it.
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (HERE, os.path.join(ROOT, "benchmark"),
          os.path.join(ROOT, "hspice_adapter"),
          # the corner runner lives here; without it --corners raises
          # ModuleNotFoundError on every LDO
          os.path.join(ROOT, "hspice_adapter", "calibration_tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

CORNER_NAMES = ["tt_nom", "tt_vlo_tlo", "tt_vhi_thi", "tt_vlo_thi",
                "ss_nom", "ss_vlo_thi", "ss_vlo_tlo", "ss_vhi_tlo",
                "ff_nom", "ff_vhi_thi", "ff_vlo_tlo", "ff_vhi_tlo"]


def _config(circuit):
    p = os.path.join(ROOT, "circuits", circuit, "config_asap7.json")
    with open(p) as f:
        return json.load(f)


def defaults(circuit):
    return {k: v[0] for k, v in _config(circuit)["design_vars"].items()}


def _bench(circuit, K=30):
    from mc_benchmark import MCBenchmark
    return MCBenchmark(circuit, K=K, engine="hspice", corner="tt_nom")


def _as_deck_values(params):
    """Coerce parameter values to float.

    Two consumers disagree about types and only float satisfies both. The
    expression evaluator short-circuits on float and otherwise treats the value
    as a string, so an int reaches .strip() and raises; the deck injector
    formats with %g and so rejects a string. A JSON file naturally produces
    ints for whole numbers -- "N_M0": 48 -- which is exactly the case that
    breaks. Anything that will not convert is left alone.
    """
    out = {}
    for k, v in params.items():
        try:
            out[k] = float(v)
        except (TypeError, ValueError):
            out[k] = v
    return out


def _to_x(circuit, params):
    """Physical values -> the driver's normalised vector."""
    cfg = _config(circuit)["design_vars"]
    x = []
    for name, (dflt, lo, hi) in cfg.items():
        v = float(params.get(name, dflt))
        span = float(hi) - float(lo)
        x.append(0.0 if span == 0 else (v - float(lo)) / span)
    return x


def nominal(circuit, params):
    """TT, no mismatch: one MC sample with every draw forced to zero.

    Running the MC path with a zero draw rather than a separate deterministic
    deck guarantees the nominal number comes from the same netlist and the
    same measures as the MC numbers it will be compared against.
    """
    import mc_engine
    eng = _bench(circuit).hspice_engine()
    params = _as_deck_values(params)
    ndev = len(eng.sigmas(params))
    real = mc_engine.HspiceMCEngine.draws
    try:
        mc_engine.HspiceMCEngine.draws = (
            lambda self, nrun, seed: [[0.0] * ndev for _ in range(nrun)])
        rows = eng.run(params, 1, 0)
    finally:
        mc_engine.HspiceMCEngine.draws = real
    return rows[0] if rows else {}


def corners(circuit, params):
    """The same sizing at each of the twelve PVT corners."""
    _argv, sys.argv = sys.argv, [sys.argv[0]]
    try:
        import retune, retune3
    finally:
        sys.argv = _argv
    c = retune.Circuit(circuit)
    full = dict(c.default)
    full.update({k: v for k, v in params.items() if k in full})
    return retune3.evaluate_subset(c, full, CORNER_NAMES)


def mc(circuit, params, nrun=500, seed=987654, corner="tt_nom"):
    eng = _bench(circuit).hspice_engine()
    return eng.run(_as_deck_values(params), nrun, seed)
