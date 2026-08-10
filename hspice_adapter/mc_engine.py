#!/usr/bin/env python3
"""HSPICE execution engine for the MC-aware sizing benchmark.

`benchmark/mc_benchmark.py` drives ngspice: one process runs a `.control`
`while` loop that redraws `sgauss(0)` per sample.  HSPICE has no control
language, so this engine expresses the same sweep with `.ALTER`.

Layout of a generated deck:

    <base deck, sizes injected>
    .param dvt_<dev>=<sample 0 draw> ...      <- sample 0
    .ALTER
    .param dvt_<dev>=<sample 1 draw> ...      <- sample 1
    .ALTER
    ...
    .END

Every device instance in the MC cell carries ``DELVTRAND=dvt_<dev>``, so a
sample is just a `.param` redefinition — the one thing `.ALTER` handles
cleanly.  Redefining elements *inside* a subcircuit is not something `.ALTER`
supports, which is why the mismatch is parameterised rather than written onto
the instance line the way `run_hspice_mc.py` does it.

This matters for licences: one HSPICE invocation covers all K samples of one
load, so a K=30 evaluation checks out 2 seats (max load + min load) rather
than 2*K.

Common random numbers
---------------------
All standard normal draws come from `random.Random(seed)` and are generated
up front, in fixed (sample, device) order, before any deck is written.  The
draws therefore do not depend on the design point or on how the work is
scheduled; only the sigma that scales them does.  That is the same CRN
property the ngspice path gets from `set seed=`, and it is what makes two
design points comparable.  It is *not* the same number stream as ngspice's
`sgauss` — compare distributions across simulators, never sample by sample.
"""

from __future__ import annotations

import concurrent.futures as cf
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _path in (str(HERE), str(ROOT / "benchmark")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from gen_mc_tb import eval_num, parse_params, sigma_for  # noqa: E402
from run_mc_baseline import METRICS as GRADED_METRICS  # noqa: E402

# Everything the decks measure, not only what the reference grades. Supply
# rejection and the gain margin are measured now; extracting only the original
# ten would put them in the listing and nowhere else, which is the same as not
# measuring them. Names absent from a listing simply come back as None.
METRICS = list(GRADED_METRICS) + [
    "gmarg1", "gmarg2",     # gain at the phase crossing, per load
    "psrr1", "psrr2",       # supply rejection, per load
]
from run_hspice import hspice_number  # noqa: E402


# Device lines in the converted cell: ``MNM8 d g s b pmos_rvt L=... NFIN=...``
DEVICE_RE = re.compile(
    r"^(\s*)M(N\w+)(\s+\S+\s+\S+\s+\S+\s+\S+\s+(\w+)\s+L=(\S+)\s+NFIN=(\S+).*)$",
    re.IGNORECASE | re.MULTILINE,
)

MODEL_INCLUDE_RE = re.compile(r'(?im)^\.include\s+"[^"]*?([^"/\\]+\.pm)"')
CELL_INCLUDE_RE = re.compile(r'(?im)^\.include\s+"[^"]*circuit_hspice\.cir"')


class HspiceMCError(RuntimeError):
    pass


def _param_name(device: str) -> str:
    return f"dvt_{device.lower()}"


class HspiceMCEngine:
    """Runs the mismatch MC for one circuit through HSPICE.

    The public surface is deliberately narrow: :meth:`run` takes the same
    physical parameter dict `mc_benchmark.MCBenchmark` already builds and
    returns the same list-of-sample-dicts `parse_mcres` returns, so the
    statistics, FOM and validation code above it are untouched.
    """

    def __init__(self, circuit: str, corner: str = "tt_nom",
                 hspice: str = "hspice", timeout: int = 7200,
                 keep_work: bool = False):
        self.circuit = circuit
        self.corner = corner
        self.hspice = hspice
        self.timeout = timeout
        self.keep_work = keep_work

        self.hs_dir = ROOT / "circuits" / circuit / "hspice"
        cell_path = self.hs_dir / "circuit_hspice.cir"
        if not cell_path.exists():
            raise HspiceMCError(
                f"{cell_path} is missing; run hspice_adapter/generate_hspice.py first"
            )
        self.cell_text = cell_path.read_text(encoding="utf-8")
        self.decks = {}
        for load in ("max", "min"):
            deck = self.hs_dir / f"tb_{corner}_{load}.sp"
            if not deck.exists():
                raise HspiceMCError(f"{deck} is missing; regenerate the decks")
            self.decks[load] = deck.read_text(encoding="utf-8")

        self.devices = self._devices()
        if not self.devices:
            raise HspiceMCError(f"no devices matched in {cell_path}")
        self.base_params = parse_params(self.decks["max"])
        self.unit_map = self._unit_map(self.decks["max"])

    # ---- static inspection of the generated deck ---------------------------

    def _devices(self) -> list[tuple[str, str, str]]:
        """(name, L expression, NFIN expression) per device, netlist order."""
        found = []
        for match in DEVICE_RE.finditer(self.cell_text):
            if match.group(0).lstrip().startswith("*"):
                continue
            found.append((match.group(2).upper(), match.group(5), match.group(6)))
        return found

    @staticmethod
    def _unit_map(deck: str) -> dict[str, str]:
        """Unit suffix each ``.param`` currently uses, so injection keeps it."""
        units: dict[str, str] = {}
        for line in deck.splitlines():
            if not line.strip().lower().startswith(".param"):
                continue
            for kv in re.finditer(r"\b(\w+)\s*=\s*[-\d\.eE]+(\w*)", line):
                units.setdefault(kv.group(1), kv.group(2))
        return units

    # ---- deck construction --------------------------------------------------

    def sigmas(self, params: dict[str, float]) -> list[tuple[str, float]]:
        """Pelgrom sigma per device at this design point.

        Recomputed from the injected sizes rather than the deck's defaults --
        drawing mismatch for the previous sizing is a silent error, and the
        whole point of the benchmark is that sigma tracks the geometry.
        """
        merged = dict(self.base_params)
        merged.update(params)
        out = []
        for name, l_expr, n_expr in self.devices:
            length = eval_num(merged.get(l_expr.strip("{}"), l_expr.strip("{}")), merged)
            nfin = eval_num(merged.get(n_expr.strip("{}'"), n_expr.strip("{}'")), merged)
            if length is None or nfin is None:
                raise HspiceMCError(
                    f"cannot evaluate {name}: L={l_expr}, NFIN={n_expr}"
                )
            out.append((name, sigma_for(length * 1e6, nfin)))
        return out

    def draws(self, nrun: int, seed: int) -> list[list[float]]:
        """All standard normal draws, generated before any deck is written."""
        rng = random.Random(seed)
        return [[rng.gauss(0.0, 1.0) for _ in self.devices] for _ in range(nrun)]

    def mc_cell(self) -> str:
        """The converted cell with ``DELVTRAND=dvt_<dev>`` on every device."""
        def add(match: "re.Match[str]") -> str:
            indent, device, rest = match.group(1), match.group(2), match.group(3)
            return f"{indent}M{device}{rest} DELVTRAND={_param_name(device)}"

        text, count = DEVICE_RE.subn(add, self.cell_text)
        if count != len(self.devices):
            raise HspiceMCError(
                f"expected {len(self.devices)} devices, parameterised {count}"
            )
        return text

    def _inject(self, deck: str, params: dict[str, float]) -> str:
        out = []
        for line in deck.splitlines():
            if line.strip().lower().startswith(".param"):
                for name, value in params.items():
                    unit = self.unit_map.get(name, "")
                    line = re.sub(
                        rf"\b{re.escape(name)}\s*=\s*[-\d\.eE]+\w*",
                        f"{name}={value:.6g}{unit}",
                        line, count=1, flags=re.IGNORECASE,
                    )
            out.append(line)
        return "\n".join(out)

    def _dvt_line(self, sigmas, draw) -> str:
        pairs = " ".join(
            f"{_param_name(name)}={sigma * z:+.12e}"
            for (name, sigma), z in zip(sigmas, draw)
        )
        return f".param {pairs}"

    def build_deck(self, load: str, params, sigmas, draws, work: Path) -> str:
        """Base deck for sample 0 plus one ``.ALTER`` block per later sample."""
        deck = self._inject(self.decks[load], params)
        deck = CELL_INCLUDE_RE.sub('.include "circuit_hspice_mc.cir"', deck)
        models = (ROOT / "asap7_pdk" / "models" / "hspice").resolve()
        deck = MODEL_INCLUDE_RE.sub(
            lambda m: f'.include "{(models / m.group(1)).as_posix()}"', deck
        )

        body, _, _ = deck.rpartition(".end")
        lines = [body.rstrip(), "", "* --- MC sample 0 ---", self._dvt_line(sigmas, draws[0])]
        for index, draw in enumerate(draws[1:], start=1):
            lines += [f".ALTER MC sample {index}", self._dvt_line(sigmas, draw)]
        lines += ["", ".END", ""]
        return "\n".join(lines)

    # ---- execution ----------------------------------------------------------

    def _run_deck(self, work: Path, load: str) -> tuple[str, str]:
        deck = work / f"tb_{load}.sp"
        try:
            proc = subprocess.run(
                [self.hspice, "-i", deck.name, "-o", f"mc_{load}"],
                cwd=work, text=True, capture_output=True, timeout=self.timeout,
            )
            returncode = proc.returncode
        except subprocess.TimeoutExpired:
            returncode = None

        listing = work / f"mc_{load}.lis"
        text = listing.read_text(errors="replace") if listing.exists() else ""
        if "Unable to checkout" in text:
            raise HspiceMCError(
                "HSPICE licence checkout failed; the listing says:\n"
                + "\n".join(l for l in text.splitlines()
                            if "checkout" in l or "license" in l.lower())[:800]
            )
        if returncode is None:
            raise HspiceMCError(f"{deck} timed out after {self.timeout}s")
        return load, text

    @staticmethod
    def _measure_series(listing: str, name: str) -> list[float]:
        """Every occurrence of one measure, in `.ALTER` order.

        The single-deck parser in ``run_hspice.py`` keeps only the last match
        because each of its decks measures once.  Here each `.ALTER` emits
        another block, so occurrence *i* is sample *i* -- keeping only the last
        would silently collapse the whole sweep to its final sample.
        """
        values: list[float] = []
        for raw in re.findall(rf"(?im)^\s*{re.escape(name)}\s*=\s*(\S+)", listing):
            try:
                values.append(hspice_number(raw))
            except ValueError:
                values.append(float("nan"))
        return values

    def _samples_from(self, listings: dict[str, str], nrun: int) -> list[dict]:
        series = {}
        for load, listing in listings.items():
            for name in METRICS:
                if not name.endswith(load) and not name.endswith(
                        "1" if load == "max" else "2"):
                    continue
                series[name] = self._measure_series(listing, name)

        samples = []
        for index in range(nrun):
            sample = {}
            for name, values in series.items():
                if index < len(values):
                    sample[name] = values[index]
            if sample:
                samples.append(sample)
        return samples

    def run(self, params: dict[str, float], nrun: int, seed: int) -> list[dict]:
        """Run `nrun` mismatch samples at this design point.

        Returns the same shape as ``run_mc_baseline.parse_mcres``: one dict of
        metric -> value per surviving sample.  Samples HSPICE could not
        measure are simply absent, which is how the caller's statistics treat
        a non-converged ngspice sample too.
        """
        if nrun < 1:
            return []
        sigmas = self.sigmas(params)
        draws = self.draws(nrun, seed)

        work = Path(tempfile.mkdtemp(prefix=f"hsmc_{self.circuit}_", dir=self.hs_dir))
        try:
            (work / "circuit_hspice_mc.cir").write_text(self.mc_cell(), encoding="utf-8")
            for load in ("max", "min"):
                (work / f"tb_{load}.sp").write_text(
                    self.build_deck(load, params, sigmas, draws, work), encoding="utf-8"
                )
            listings = {}
            with cf.ThreadPoolExecutor(max_workers=2) as pool:
                for load, text in pool.map(
                        lambda l: self._run_deck(work, l), ("max", "min")):
                    listings[load] = text
            return self._samples_from(listings, nrun)
        finally:
            if not self.keep_work:
                shutil.rmtree(work, ignore_errors=True)
