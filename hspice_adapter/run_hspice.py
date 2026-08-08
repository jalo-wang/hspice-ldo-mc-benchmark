#!/usr/bin/env python3
"""Run generated HSPICE LDO decks and collect scalar measurements."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from generate_hspice import CIRCUITS, CORNERS, ROOT


SUFFIXES = {
    "a": 1e-18,
    "f": 1e-15,
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "x": 1e6,
    "g": 1e9,
    "t": 1e12,
}


def hspice_number(text: str) -> float:
    match = re.fullmatch(
        r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([afpnumkxgt]?)\s*",
        text,
        re.IGNORECASE,
    )
    if not match:
        raise ValueError(text)
    return float(match.group(1)) * SUFFIXES.get(match.group(2).lower(), 1.0)


def parse_measures(
    listing: str, names: set[str]
) -> tuple[dict[str, float], list[str]]:
    """Return parsed measures plus the ones HSPICE reported but we could not
    read.  HSPICE prints ``name= failed`` when a measure does not resolve, so a
    silent drop would make "the deck did not measure it" look exactly like
    "the metric legitimately missed spec"."""

    values: dict[str, float] = {}
    unreadable: list[str] = []
    for name in names:
        matches = re.findall(
            rf"(?im)^\s*{re.escape(name)}\s*=\s*([^\s]+)", listing
        )
        if not matches:
            continue
        try:
            values[name] = hspice_number(matches[-1])
        except ValueError:
            unreadable.append(f"{name}={matches[-1]}")
    return values, sorted(unreadable)


MEASURE_NAMES = {
    "vout_max", "iq_max", "iq_max_raw", "dcgain1", "ugf1", "pm1",
    "vout_min", "iq_min", "iq_min_raw", "dcgain2", "ugf2", "pm2",
}


def run_deck(hspice: str, deck: Path, output: Path, timeout: int) -> dict:
    output.parent.mkdir(parents=True, exist_ok=True)
    prefix = output.with_suffix("")
    try:
        proc = subprocess.run(
            [hspice, "-i", deck.name, "-o", str(prefix)],
            cwd=deck.parent,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        returncode: int | None = proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired:
        # One stuck deck must not take down the whole 120-deck batch.
        returncode = None
        timed_out = True

    listing = prefix.with_suffix(".lis")
    text = listing.read_text(errors="replace") if listing.exists() else ""
    measures, unreadable = parse_measures(text, MEASURE_NAMES)
    license_error = "Unable to checkout" in text
    fatal_error = bool(re.search(r"(?im)^\s*\*\*error\*\*", text))
    return {
        "returncode": returncode,
        "timed_out": timed_out,
        "measures": measures,
        "measure_unreadable": unreadable,
        "license_error": license_error,
        "fatal_error": fatal_error,
        # Single authoritative verdict.  HSPICE can exit 0 while the listing
        # holds a license-checkout refusal or a netlist **error**, so the exit
        # code alone is not a usable pass/fail signal.
        "failed": bool(
            timed_out or returncode != 0 or license_error or fatal_error
        ),
        "listing": str(listing),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hspice", default="hspice")
    parser.add_argument("--circuits", nargs="+", default=list(CIRCUITS))
    parser.add_argument("--corners", nargs="+", default=list(CORNERS))
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--out", type=Path, default=ROOT / "hspice_results.json")
    args = parser.parse_args()

    results: dict[str, dict] = {}
    any_failed = False
    for circuit in args.circuits:
        results[circuit] = {}
        directory = ROOT / "circuits" / circuit / "hspice"
        for corner in args.corners:
            corner_result: dict[str, dict] = {}
            for load in ("max", "min"):
                deck = directory / f"tb_{corner}_{load}.sp"
                prefix = directory / "results" / f"{corner}_{load}"
                deck_result = run_deck(
                    args.hspice, deck, prefix, args.timeout
                )
                corner_result[load] = deck_result
                any_failed |= deck_result["failed"]
            results[circuit][corner] = corner_result
            args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")

    if any_failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
