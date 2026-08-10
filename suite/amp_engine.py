#!/usr/bin/env python3
"""Amplifier side of the suite: nominal, twelve corners, mismatch MC.

Thin wrapper over the tools that produced the measurements in the report, so
the numbers a vendor gets here are the numbers we quoted. It exists to give
the two families one shape; it does not re-implement anything.
"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ampkit2 as A          # noqa: E402
import ampcorner as AC       # noqa: E402
import ampmc as AM           # noqa: E402


def circuits():
    return sorted(os.listdir(os.path.join(A.ROOT, "netlist")))


def defaults(circuit):
    """Shipped parameter values, physical, keyed by the netlist's names."""
    return A.read_vars(circuit)


def nominal(circuit, params, workdir=None):
    """TT with no mismatch: the MC deck with every draw forced to zero.

    Deriving it from the MC deck rather than running the plain testbench keeps
    nominal and MC on the same netlist, the same measures and the same
    temperature.  Run separately they disagree slightly -- the testbench pins
    its power and offset measures to 25 C while tt_nom is 27 C -- and a
    nominal number that cannot be reproduced by a zero-draw MC sample is a
    number nobody can check.  This is the same construction the LDO side uses.
    """
    real = AM.draws
    try:
        AM.draws = lambda ndev, nrun, seed: [[0.0] * ndev for _ in range(nrun)]
        rows = AM.run(circuit, params, nrun=1, seed=0, corner="tt_nom",
                      workdir=workdir or f"/tmp/suite_nom_{circuit}")
    finally:
        AM.draws = real
    return rows[0] if rows else {}


def corners(circuit, params, workdir=None):
    """The same sizing at each of the twelve PVT corners."""
    per = AC.evaluate_corners(circuit, [params],
                              workdir or f"/tmp/suite_cor_{circuit}")
    return per[0] if per else {}


def mc(circuit, params, nrun=500, seed=987654, corner="tt_nom"):
    """Device Vth mismatch at one corner; a list of per-sample metric dicts.

    Sigma per device follows the LDO package's Pelgrom model, recomputed from
    the sizing being evaluated, so upsizing a device tightens its own spread.
    """
    return AM.run(circuit, params, nrun=nrun, seed=seed, corner=corner)


CORNER_NAMES = list(AC.CORNERS)
