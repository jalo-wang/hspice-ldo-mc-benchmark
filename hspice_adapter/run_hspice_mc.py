#!/usr/bin/env python3
"""Explicit-sample HSPICE port of the ASAP7 Vth-mismatch benchmark.

The ngspice source uses a `.control` loop and `sgauss(0)`.  HSPICE decks are
generated one sample at a time instead: Python draws a deterministic standard
normal value for each device, scales it with the same Pelgrom-style sigma, and
adds a numeric BSIM-CMG `DELVTRAND` value to that device instance.  Max-load
and min-load decks for a sample use the same mismatch values.

The Python RNG is intentionally documented as a separate HSPICE CRN stream;
equal integer seeds do not reproduce ngspice's internal `sgauss` sequence.
Comparisons within HSPICE remain fair because every design point uses the same
seed and device ordering.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "benchmark"))

from gen_mc_tb import eval_num, parse_params, sigma_for  # noqa: E402
from run_mc_baseline import METRICS, SPECS, margin, stats  # noqa: E402
from generate_hspice import CORNERS  # noqa: E402
from run_hspice import run_deck  # noqa: E402


# Same shape as gen_mc_tb.devices_of, but reads the converted HSPICE cell
# (``MNM8 ...``) instead of the ngspice OSDI one (``NM8 ...``).
HSPICE_DEVICE_RE = re.compile(
    r"^\s*M(N\w+)\s+\S+\s+\S+\s+\S+\s+\S+\s+(\w+)\s+L=(\S+)\s+NFIN=(\S+)",
    re.IGNORECASE | re.MULTILINE,
)


def device_sigmas(circuit: str, corner: str) -> list[tuple[str, float]]:
    """Per-device Pelgrom sigma, derived from the deck that actually runs.

    Sizes live in two places once the decks are generated: the ngspice
    ``tb_asap7_mc.sp`` and the generated HSPICE deck.  Reading them back out
    of the HSPICE deck is what keeps sigma and geometry from drifting apart --
    editing the HSPICE ``.param`` lines directly would otherwise draw mismatch
    for the old sizing, silently and with nothing to notice it by.
    """

    directory = ROOT / "circuits" / circuit / "hspice"
    deck_text = (directory / f"tb_{corner}_max.sp").read_text(encoding="utf-8")
    cell_text = (directory / "circuit_hspice.cir").read_text(encoding="utf-8")
    params = parse_params(deck_text)
    result: list[tuple[str, float]] = []
    for match in HSPICE_DEVICE_RE.finditer(cell_text):
        name, _model, length_expr, nfin_expr = match.groups()
        length = eval_num(params.get(length_expr.strip("{}"), length_expr), params)
        nfin = eval_num(params.get(nfin_expr.strip("{}'"), nfin_expr), params)
        if length is None or nfin is None:
            raise ValueError(f"Cannot evaluate {name}: L={length_expr}, NFIN={nfin_expr}")
        result.append((name.upper(), sigma_for(length * 1e6, nfin)))
    if not result:
        raise ValueError(f"No devices matched in {directory / 'circuit_hspice.cir'}")
    return result


def mismatch_cell(nominal: str, values: dict[str, float]) -> str:
    output: list[str] = []
    seen: set[str] = set()
    for line in nominal.splitlines():
        match = re.match(r"^(\s*)M(N\w+)(\s+.*)$", line, re.IGNORECASE)
        if match and not line.lstrip().startswith("*"):
            original = match.group(2).upper()
            if original in values:
                line = f"{line} DELVTRAND={values[original]:+.12e}"
                seen.add(original)
        output.append(line)
    missing = sorted(set(values) - seen)
    if missing:
        raise ValueError(f"Devices missing from HSPICE cell: {', '.join(missing)}")
    return "\n".join(output) + "\n"


def absolute_model_include(deck: str) -> str:
    """Make the model include absolute, for any corner's model card.

    Sample decks sit two directories below the generated deck
    (``hspice/mc_work/<corner>/sample_NNNN``), so the original ``../../../``
    include no longer resolves.  Matching every ``*.pm`` rather than only
    ``7nm_TT.pm`` is what keeps SS/FF from breaking the moment MC is run on a
    corner other than tt_nom.
    """

    models = (ROOT / "asap7_pdk" / "models" / "hspice").resolve()

    def replace(match: "re.Match[str]") -> str:
        return f'.include "{(models / match.group(1)).as_posix()}"'

    return re.sub(r'(?im)^\.include\s+"[^"]*?([^"/\\]+\.pm)"', replace, deck)


def reduce_samples(circuit: str, samples: list[dict]) -> dict:
    result: dict = {"n_samples": len(samples), "metrics": {}, "specs": {}}
    for name in METRICS:
        metric_stats = stats([sample.get(name, float("nan")) for sample in samples])
        if metric_stats:
            result["metrics"][name] = metric_stats

    passes = 0
    margins: list[float] = []
    for name, op, bound in SPECS[circuit]:
        metric_stats = result["metrics"].get(name)
        if metric_stats:
            value = margin(op, bound, metric_stats["mean"], metric_stats["sigma"])
            result["specs"][name] = {
                "op": op,
                "bound": bound,
                "sigma_margin": value,
            }
            margins.append(value)

    for sample in samples:
        ok = True
        for name, op, bound in SPECS[circuit]:
            value = sample.get(name, float("nan"))
            ok &= value == value and (value > bound if op == ">" else value < bound)
        passes += int(ok)

    result["n_pass"] = passes
    result["yield_estimate"] = passes / len(samples) if samples else 0.0
    result["min_sigma_margin"] = min(margins) if margins else float("-inf")
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("circuit", choices=sorted(SPECS))
    parser.add_argument("--corner", default="tt_nom", choices=sorted(CORNERS))
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--hspice", default="hspice")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    circuit_dir = ROOT / "circuits" / args.circuit / "hspice"
    nominal_cell = (circuit_dir / "circuit_hspice.cir").read_text(encoding="utf-8")
    max_deck = absolute_model_include(
        (circuit_dir / f"tb_{args.corner}_max.sp").read_text(encoding="utf-8")
    )
    min_deck = absolute_model_include(
        (circuit_dir / f"tb_{args.corner}_min.sp").read_text(encoding="utf-8")
    )
    sigmas = device_sigmas(args.circuit, args.corner)
    rng = random.Random(args.seed)
    work_root = circuit_dir / "mc_work" / args.corner
    work_root.mkdir(parents=True, exist_ok=True)
    samples: list[dict] = []
    output = args.out or (
        ROOT / "results" / f"{args.circuit}_{args.corner}_hspice_mc.json"
    )

    for index in range(args.samples):
        sample_dir = work_root / f"sample_{index:04d}"
        sample_dir.mkdir(exist_ok=True)
        values = {name: sigma * rng.gauss(0.0, 1.0) for name, sigma in sigmas}
        (sample_dir / "circuit_hspice.cir").write_text(
            mismatch_cell(nominal_cell, values), encoding="utf-8"
        )
        (sample_dir / "tb_max.sp").write_text(max_deck, encoding="utf-8")
        (sample_dir / "tb_min.sp").write_text(min_deck, encoding="utf-8")

        if args.dry_run:
            continue

        max_result = run_deck(
            args.hspice, sample_dir / "tb_max.sp", sample_dir / "max", args.timeout
        )
        min_result = run_deck(
            args.hspice, sample_dir / "tb_min.sp", sample_dir / "min", args.timeout
        )
        sample = {**max_result["measures"], **min_result["measures"]}
        sample["sample"] = index
        sample["failed"] = bool(max_result["failed"] or min_result["failed"])
        unreadable = (
            max_result["measure_unreadable"] + min_result["measure_unreadable"]
        )
        if unreadable:
            # A measure HSPICE could not resolve is not the same thing as a
            # metric that legitimately missed spec.  Keep the distinction.
            sample["measure_unreadable"] = unreadable
        samples.append(sample)
        result = reduce_samples(args.circuit, samples)
        result.update(
            {
                "circuit": args.circuit,
                "corner": args.corner,
                "seed": args.seed,
                "rng": "Python random.Random (HSPICE CRN stream)",
                "samples": samples,
            }
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, indent=2), encoding="utf-8")
        if not args.keep:
            shutil.rmtree(sample_dir)

    if args.dry_run:
        print(f"Generated {args.samples} dry-run samples under {work_root}")


if __name__ == "__main__":
    main()
