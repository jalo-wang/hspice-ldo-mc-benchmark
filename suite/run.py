#!/usr/bin/env python3
"""One entry point for all 21 circuits: parameters in, metrics out.

    python3 suite/run.py <circuit> --params my_sizing.json
    python3 suite/run.py <circuit> --params my_sizing.json --corners
    python3 suite/run.py <circuit> --params my_sizing.json --mc 500

--params takes physical values keyed by the names in the circuit's config
(omit it to evaluate the shipped design point).  The result is JSON on stdout:
every metric the testbench measured, a per-spec verdict, and -- when asked for
-- the twelve corners and the mismatch Monte-Carlo yield.

Three regimes, deliberately separate:

  nominal   TT, one simulation. What the specification is written against.
  corners   the same sizing at twelve PVT corners, graded on the worst.
  mc        device Vth mismatch at TT. MC_SIZING_BENCHMARK.md section 2 puts
            process corners out of scope for MC, so this does not cross the
            two: it is 500 mismatch samples at TT, not 500 corners.

Run `--list` to see the circuits and their variable names.
"""
import argparse, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (HERE, os.path.join(ROOT, "benchmark"),
          os.path.join(ROOT, "hspice_adapter")):
    if p not in sys.path:
        sys.path.insert(0, p)

import suite_common as C   # noqa: E402

LDOS = ["ldo_1", "ldo_2", "ldo_simple", "ldo_folded_cascode", "ldo_tb"]


def family_of(circuit):
    return "ldo" if circuit in LDOS else "amp"


def load_params(path, defaults):
    if not path:
        return dict(defaults)
    with open(path) as f:
        user = json.load(f)
    unknown = [k for k in user if k not in defaults]
    if unknown:
        raise SystemExit(
            "unknown parameter(s): %s\nvalid names for this circuit:\n  %s"
            % (", ".join(sorted(unknown)), "\n  ".join(sorted(defaults))))
    out = dict(defaults)
    out.update(user)
    return out


def run_amp(circuit, params, want_corners, mc_n, mc_seed):
    import amp_engine as E
    specs = C.specs_for(circuit, "amp")
    res = {"circuit": circuit, "family": "amp", "params": params}

    nom = E.nominal(circuit, params)
    verdict, ok = C.check(nom, specs)
    res["nominal"] = {"metrics": nom, "specs": verdict, "pass": ok}

    if want_corners:
        per = E.corners(circuit, params)
        worst = {}
        for name, op, bound in specs:
            vals = [(c, (m or {}).get(name)) for c, m in per.items()]
            got = [(c, v) for c, v in vals if v is not None]
            if not got:
                worst[name] = None
                continue
            worst[name] = (min(got, key=lambda t: t[1]) if op == ">"
                           else max(got, key=lambda t: t[1]))
        wv, wok = C.check({k: (v[1] if v else None) for k, v in worst.items()},
                          specs)
        res["corners"] = {
            "per_corner": per,
            "worst": {k: {"value": v[1], "corner": v[0]} if v else None
                      for k, v in worst.items()},
            "specs": wv, "pass": wok,
            "n_pass": sum(1 for c, m in per.items()
                          if C.check(m or {}, specs)[1]),
            "n_corners": len(per),
        }

    if mc_n:
        samples = E.mc(circuit, params, nrun=mc_n, seed=mc_seed)
        res["mc"] = summarise_mc(samples, specs, mc_n, mc_seed, "tt_nom")
    return res


def run_ldo(circuit, params, want_corners, mc_n, mc_seed):
    import ldo_engine as E
    specs = C.specs_for(circuit, "ldo")
    res = {"circuit": circuit, "family": "ldo", "params": params}

    nom = E.nominal(circuit, params)
    verdict, ok = C.check(nom, specs)
    res["nominal"] = {"metrics": nom, "specs": verdict, "pass": ok}

    if want_corners:
        per = E.corners(circuit, params)
        worst = {}
        for name, op, bound in specs:
            got = [(c, (m or {}).get(name)) for c, m in per.items()
                   if (m or {}).get(name) is not None]
            worst[name] = (min(got, key=lambda t: t[1]) if got and op == ">"
                           else (max(got, key=lambda t: t[1]) if got else None))
        wv, wok = C.check({k: (v[1] if v else None) for k, v in worst.items()},
                          specs)
        res["corners"] = {
            "per_corner": per,
            "worst": {k: {"value": v[1], "corner": v[0]} if v else None
                      for k, v in worst.items()},
            "specs": wv, "pass": wok,
            "n_pass": sum(1 for c, m in per.items()
                          if C.check(m or {}, specs)[1]),
            "n_corners": len(per),
        }

    if mc_n:
        samples = E.mc(circuit, params, nrun=mc_n, seed=mc_seed)
        res["mc"] = summarise_mc(samples, specs, mc_n, mc_seed, "tt_nom")
    return res


def summarise_mc(samples, specs, nrun, seed, corner):
    # A sample HSPICE could not measure at all is dropped rather than returned
    # as None, so the list can be shorter than what was asked for. Counting
    # only the Nones would leave those samples out of the accounting entirely:
    # the yield would still divide by nrun, but nothing in failure_counts would
    # say where the difference went. Pad first, then everything downstream sees
    # one entry per requested sample.
    samples = list(samples) + [None] * max(0, nrun - len(samples))

    ok = [s for s in samples if s is not None]
    npass = sum(1 for s in samples if s is not None and C.check(s, specs)[1])
    lo, hi = C.wilson(npass, nrun)
    marg = C.sigma_margins(samples, specs)
    worst = C.min_sigma_margin(marg, specs)
    # Bottleneck: the worst margin. An absent gmarg means the phase never
    # crossed zero, which is the good case, so it is not the bottleneck --
    # any other absent spec is, because it cannot be scored at all.
    bott, best = None, None
    for name, _, _ in specs:
        m = marg.get(name)
        if m is None:
            if name.startswith("gmarg"):
                continue
            bott = name
            break
        if best is None or m < best:
            best, bott = m, name
    # why did the failures fail
    why = {}
    for s in samples:
        if s is None:
            why["did_not_converge"] = why.get("did_not_converge", 0) + 1
            continue
        v, good = C.check(s, specs)
        if good:
            continue
        for k, d in v.items():
            if not d["pass"]:
                why[k] = why.get(k, 0) + 1
    return {"n_requested": nrun, "n_converged": len(ok), "n_pass": npass,
            "seed": seed, "corner": corner,
            "yield": npass / nrun if nrun else 0.0,
            "yield_wilson95": [lo, hi],
            "sigma_margins": marg,
            "min_sigma_margin": worst,
            "bottleneck": bott,
            "failure_counts": why}


def main():
    ap = argparse.ArgumentParser(
        description="Evaluate a sizing for one of the 21 ASAP7 circuits.")
    ap.add_argument("circuit", nargs="?")
    ap.add_argument("--params", help="JSON file of physical parameter values")
    ap.add_argument("--corners", action="store_true",
                    help="also evaluate the twelve PVT corners")
    ap.add_argument("--mc", type=int, default=0, metavar="N",
                    help="also run N mismatch Monte-Carlo samples at TT "
                         "(acceptance protocol uses 500)")
    ap.add_argument("--mc-seed", type=int, default=987654,
                    help="MC seed; 987654 is the validation seed")
    ap.add_argument("--out", help="write the result JSON here")
    ap.add_argument("--list", action="store_true",
                    help="list circuits and their parameter names")
    a = ap.parse_args()

    if a.list:
        import amp_engine, ldo_engine
        for c in LDOS:
            print("ldo  %-22s %s" % (c, ",".join(ldo_engine.defaults(c))))
        for c in amp_engine.circuits():
            print("amp  %-22s %s" % (c, ",".join(amp_engine.defaults(c))))
        return
    if not a.circuit:
        ap.error("circuit is required (or use --list)")

    fam = family_of(a.circuit)
    if fam == "amp":
        import amp_engine as E
    else:
        import ldo_engine as E
    params = load_params(a.params, E.defaults(a.circuit))

    run = run_amp if fam == "amp" else run_ldo
    res = run(a.circuit, params, a.corners, a.mc, a.mc_seed)

    text = json.dumps(res, indent=1, default=float)
    if a.out:
        with open(a.out, "w") as f:
            f.write(text + "\n")
        print("written to " + a.out)
    print(text)


if __name__ == "__main__":
    main()
