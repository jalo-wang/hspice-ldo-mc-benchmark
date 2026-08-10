#!/usr/bin/env python3
"""Generate HSPICE decks for the five ASAP7 LDO benchmark circuits.

The source package is written for ngspice/OSDI.  This generator converts the
cell device prefix to HSPICE MOS instances and rewrites the single-instance
MC testbench into separate max-load and min-load HSPICE decks.  Keeping the
loads in separate decks avoids relying on ngspice's interactive ``alter``
control language and matches the integration model required for an HSPICE-based flow.
"""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class CircuitSpec:
    max_load: str
    min_load: str
    output_node: str


CIRCUITS = {
    "ldo_1": CircuitSpec("100m", "1m", "vout1"),
    "ldo_2": CircuitSpec("100m", "1m", "vout1"),
    "ldo_simple": CircuitSpec("10m", "10u", "Vreg1"),
    "ldo_folded_cascode": CircuitSpec("10m", "10u", "Vreg1"),
    "ldo_tb": CircuitSpec("55m", "5m", "vout1"),
}


CORNERS = {
    "tt_nom": ("TT", 1.0, 27),
    "tt_vlo_tlo": ("TT", 0.9, -40),
    "tt_vhi_thi": ("TT", 1.1, 125),
    "tt_vlo_thi": ("TT", 0.9, 125),
    "ss_nom": ("SS", 1.0, 27),
    "ss_vlo_thi": ("SS", 0.9, 125),
    "ss_vlo_tlo": ("SS", 0.9, -40),
    "ss_vhi_tlo": ("SS", 1.1, -40),
    "ff_nom": ("FF", 1.0, 27),
    "ff_vhi_thi": ("FF", 1.1, 125),
    "ff_vlo_tlo": ("FF", 0.9, -40),
    "ff_vhi_tlo": ("FF", 1.1, -40),
}


def convert_cell(source: Path, destination: Path) -> None:
    """Convert ngspice OSDI ``N`` elements to HSPICE ``M`` elements."""

    output: list[str] = []
    for line in source.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^(\s*)(N\S+)(\s+.*)$", line, re.IGNORECASE)
        if match and not line.lstrip().startswith("*"):
            # NM8 -> MNM8 and NP3 -> MNP3.  The original suffix remains
            # visible, which is useful when matching MC mismatch variables.
            line = f"{match.group(1)}M{match.group(2)}{match.group(3)}"
        line = re.sub(r"\{([^{}]+)\}", r"'\1'", line)
        output.append(line)

    destination.write_text("\n".join(output) + "\n", encoding="utf-8")


def pre_control_testbench(source: Path) -> list[str]:
    lines = source.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if line.strip().lower() == ".control":
            return lines[:index]
    raise ValueError(f"No .control block found in {source}")


PSRR_START = re.compile(r"^\s*\*+\s*PSRR\b", re.IGNORECASE)
PSRR_END = re.compile(r"^\s*\*+\s*(DC|TRAN|LOAD|LINE|ADM|ACM)\b", re.IGNORECASE)


def psrr_block(circuit: str) -> tuple[list[str], str | None]:
    """The PSRR stimulus each deterministic testbench already carries.

    Supply rejection is one of the defining specifications of a regulator, and
    it is measured in tb_asap7.sp but absent from the MC testbench, so it never
    reaches an MC result. Lifting the block verbatim is safer than generating
    it: the port order, node names and subcircuit name differ per circuit, and
    re-deriving five circuits' wiring to save a copy is a poor trade.

    The block instantiates a second copy of the cell driven by an AC supply.
    In the MC deck both copies read the same dvt_* parameters, so the rejection
    is measured on the same mismatched device as the main path, which is what
    it should be.

    Returns the lines and the node PSRR is measured at, taken from the block's
    own load line -- uniform across all five.
    """
    text = (ROOT / "circuits" / circuit / "tb_asap7.sp").read_text(
        encoding="utf-8")
    lines: list[str] = []
    collecting = False
    for raw in text.splitlines():
        if PSRR_START.match(raw):
            collecting = True
            continue
        if collecting and PSRR_END.match(raw):
            break
        if collecting and raw.strip():
            lines.append(re.sub(r"\{([^{}]+)\}", r"'\1'", raw))

    node = None
    for line in lines:
        m = re.match(r"^\s*Iload2\s+(\S+)\s", line, re.IGNORECASE)
        if m:
            node = m.group(1)
            break
    return lines, node


def render_testbench(
    source: Path,
    circuit: str,
    spec: CircuitSpec,
    corner: str,
    load_name: str,
    load_value: str,
) -> str:
    process, vdd_scale, temperature = CORNERS[corner]
    lines: list[str] = []

    for raw in pre_control_testbench(source):
        stripped = raw.strip().lower()
        if stripped.startswith(".include") and "circuit_asap7.cir" in stripped:
            lines.append('.include "circuit_hspice.cir"')
            continue
        if stripped.startswith(".lib") and "asap7_osdi_corners.lib" in stripped:
            lines.extend(
                [
                    f'.include "../../../asap7_pdk/models/hspice/7nm_{process}.pm"',
                    f".temp {temperature}",
                    f".param vdd_scale={vdd_scale}",
                ]
            )
            continue
        if re.match(r"^\.param\s+param_iload\s*=", stripped, re.IGNORECASE):
            lines.append(f".param PARAM_ILOAD={load_value}")
            continue
        lines.append(re.sub(r"\{([^{}]+)\}", r"'\1'", raw))

    suffix = "1" if load_name == "max" else "2"
    node = spec.output_node

    # Supply rejection: reported, never graded. It is one of the few
    # specifications that decides whether a regulator is any use, and it was
    # measured in the deterministic testbench but dropped from the MC path.
    psrr_lines, psrr_node = psrr_block(circuit)
    if psrr_lines and psrr_node:
        # The MC testbench kept some of the PSRR instance's bias sources after
        # dropping the instance itself -- ldo_simple still carries
        # "Vb2 net2 0 'Vb'" with nothing connected to it. Re-adding the block
        # verbatim then defines that element twice and HSPICE aborts.
        #
        # An identical line is a no-op and is skipped. A same-named element
        # with different content is a real conflict, and guessing which one
        # was meant is how a deck ends up silently wired wrong, so raise.
        existing = {}
        for line in lines:
            m = re.match(r"^\s*([A-Za-z]\w*)\s", line)
            if m and not line.lstrip().startswith((".", "*")):
                existing.setdefault(m.group(1).lower(), line.strip())

        emit = []
        for line in psrr_lines:
            m = re.match(r"^\s*([A-Za-z]\w*)\s", line)
            name = m.group(1).lower() if m else None
            if name and name in existing:
                if " ".join(existing[name].split()) == " ".join(line.split()):
                    continue                      # already there, identical
                raise SystemExit(
                    f"{circuit}: PSRR block redefines {name!r} differently\n"
                    f"  deck : {existing[name]}\n  block: {line.strip()}")
            emit.append(line)

        if emit:
            lines.extend(["", "* PSRR stimulus, lifted from tb_asap7.sp"])
            lines.extend(emit)

    lines.extend(
        [
            "",
            "* HSPICE analyses and measurements",
            # POST=0: every number here comes from .measure, and the MC engine
            # stacks K samples as .ALTER sections. At POST=2 that writes one
            # waveform file per section -- a 500-sample run produces hundreds
            # of megabytes, and it has filled a root filesystem once already.
            ".option post=0 accurate runlvl=5 brief measdgt=10",
            # A single-point DC sweep of the supply, not a short transient.
            # The ngspice baseline measures at `op`, where capacitors are open
            # and inductors short. In a transient the 1T farad AC-injection
            # capacitor instead *holds* its charge, behaving like a voltage
            # source; at the nominal point the two agree to 7 digits, but under
            # mismatch that difference can settle the circuit in another state
            # entirely (measured: v(out) reaching -0.42 V on some samples).
            ".dc v1 'supply_voltage' 'supply_voltage' 1",
            ".ac dec 10 0.1 1G",
            f".measure dc vout_{load_name} find v({node}) at='supply_voltage'",
            # HSPICE ``PARAM='...'`` is an equation-evaluation measure: it may
            # only reference parameters and earlier measure results, never a
            # simulation quantity such as i(v1), and it does not accept AT=.
            # Take the raw branch current first, then fold in abs().
            f".measure dc iq_{load_name}_raw find i(v1) at='supply_voltage'",
            f".measure dc iq_{load_name} param='abs(iq_{load_name}_raw)'",
            f".measure ac dcgain{suffix} find vdb({node}) at=0.1",
            f".measure ac ugf{suffix} when vdb({node})=0 cross=1",
            f".measure ac pm{suffix} find vp({node}) when vdb({node})=0 cross=1",
            # Stability guard. VP() wraps into (-180, 180], so a loop that has
            # already lagged past -180 degrees before unity gain reappears with
            # a large positive phase margin -- pm alone cannot tell the two
            # apart. gmarg is the gain where the phase crosses zero; it has to
            # be safely negative. No result means no crossing, the good case.
            f".measure ac gmarg{suffix} find vdb({node}) when vp({node})=0 fall=1",
        ]
        + ([f".measure ac psrr{suffix} find vdb({psrr_node}) at=0.1"]
           if psrr_node else [])
        + [
            f".print dc v({node}) i(v1)",
            f".print ac vdb({node}) vp({node})",
            "",
            ".end",
        ]
    )
    return "\n".join(lines) + "\n"


def generate(circuit_names: list[str], corners: list[str]) -> None:
    for circuit in circuit_names:
        if circuit not in CIRCUITS:
            raise ValueError(f"Unknown circuit: {circuit}")
        spec = CIRCUITS[circuit]
        source_dir = ROOT / "circuits" / circuit
        out_dir = source_dir / "hspice"
        out_dir.mkdir(exist_ok=True)

        convert_cell(source_dir / "circuit_asap7.cir", out_dir / "circuit_hspice.cir")
        source_tb = source_dir / "tb_asap7_mc.sp"
        for corner in corners:
            for load_name, load_value in (("max", spec.max_load), ("min", spec.min_load)):
                text = render_testbench(
                    source_tb, circuit, spec, corner, load_name, load_value
                )
                (out_dir / f"tb_{corner}_{load_name}.sp").write_text(
                    text, encoding="utf-8"
                )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--circuits", nargs="+", default=list(CIRCUITS))
    parser.add_argument("--corners", nargs="+", default=list(CORNERS))
    args = parser.parse_args()
    unknown = sorted(set(args.corners) - set(CORNERS))
    if unknown:
        raise SystemExit(f"Unknown corners: {', '.join(unknown)}")
    generate(args.circuits, args.corners)


if __name__ == "__main__":
    main()
