# ASAP7 sizing suite

21 circuits (5 LDOs, 16 amplifiers) on ASAP7 at 0.7 V, driven through Synopsys
PrimeSim HSPICE. Give it a sizing, get back every metric the testbench
measures, a per-spec verdict, and optionally 12 PVT corners and mismatch
Monte-Carlo yield.

```bash
python3 suite/run.py --list                                   # circuits and variable names
python3 suite/run.py ldo_1                                    # shipped design point
python3 suite/run.py ldo_1 --params sizing.json               # your sizing
python3 suite/run.py ldo_1 --params sizing.json --corners     # + 12 PVT corners
python3 suite/run.py ldo_1 --params sizing.json --mc 500      # + mismatch MC
```

`sizing.json` holds physical values keyed by the names `--list` prints:

```json
{ "N_M0": 48, "N_M2": 64, "current_0_bias": 1.2e-05, "C_LOAD": 120 }
```

Omitted variables keep their shipped value. An unknown name is an error, not a
silent no-op. Output is JSON on stdout, or to `--out FILE`.

## Setup

```bash
export HSPICE_BIN=/path/to/hspice        # or have hspice on PATH
export SNPSLMD_LICENSE_FILE=port@host    # your licence server
```

Python 3.9+. The LDO path needs numpy; the amplifier path needs nothing beyond
the standard library.

The ASAP7 model cards are not redistributed here. Put them where the decks
look for them:

```
asap7_pdk/models/hspice/7nm_{TT,SS,FF}.pm             LDO decks
circuits/_amps/asap7_pdk_r1p7/models/hspice/7nm_TT_160803.pm   amplifier decks
```

A symlink is fine for either. `AMP_ROOT` overrides where the amplifier files
are read from.

## The three regimes

| | what runs | flag |
|---|---|---|
| nominal | TT, one simulation | default |
| corners | same sizing at 12 PVT corners, graded on the worst | `--corners` |
| mismatch | per-device Vth mismatch at TT | `--mc N` |

MC and PVT are separate axes and the suite does not cross them.
`MC_SIZING_BENCHMARK.md` §2 puts process variation out of scope for MC, so
`--mc 500` means 500 mismatch samples at TT, not 500 corners. The acceptance
protocol is 500 samples, seed 987654.

### Mismatch model

Per-device Vth shift through `DELVTRAND`, sigma from §2:

```
sigma_i = SIG_VT / sqrt(WEFF_UM * L_um * NFIN_i * m_i)
SIG_VT = 2e-3 V*um     WEFF_UM = 0.07 um
```

Sigmas are recomputed from the sizing under evaluation, so upsizing a device
tightens its own spread. `m` appears because the amplifier netlists use a
device multiplier and `m` devices in parallel average their offsets; the LDO
cells express width entirely through `NFIN` and are unaffected.

Draws come from `random.Random(seed)`, generated up front in fixed
(sample, device) order, so two sizings see the same numbers and only the
sigmas differ. This is not the same stream as ngspice's `sgauss`: compare
distributions across simulators, not sample by sample.

All K samples of a run ride in one deck as `.ALTER` sections. `.ALTER` cannot
redefine an element inside a subcircuit but redefines `.param` cleanly, and
the mismatch is parameterised, so 500 samples is 2 HSPICE invocations and
2 licence seats, roughly 12 s per circuit.

## Specifications

| metric | LDO | amplifier |
|---|---|---|
| DC gain | > 40 dB | > 60 dB |
| unity-gain frequency | > 1 MHz | > 1 MHz |
| phase margin | > 45° | > 45° |
| gain margin | ≥ 6 dB | ≥ 6 dB |
| `vout_max` | > 0.40 / 0.38 / 0.35 / 0.35 / 0.42 V | — |
| `pm2` (min load) | > 45° | — |
| power | — | < 1 mW |

A sample passes only if every graded metric is present and clears its bound.
Gain margin is the exception: no result means the phase never crossed zero,
which is the healthy case and scores as a pass.

Reported but not graded: LDO `vout_min iq_max iq_min dcgain2 ugf2 psrr1 psrr2`;
amplifier `vos cmrr psrr_p psrr_n`. Adding a bound is one line in
`suite/suite_common.py`.

### Gain margin

HSPICE `VP()` wraps into (−180°, 180°]. A loop that has already lagged past
−180° before unity gain reappears with a large positive phase margin, and
phase margin alone cannot tell that apart from a stable design. Two of sixteen
amplifier sizings passed `pm > 60` while conditionally unstable, measuring
+2.3 dB and +7.4 dB of gain at the phase crossing. One measure closes it:

```
.meas ac gmarg find vdb(<out>) when vp(<out>)=0 fall=1
```

### Power

Nothing otherwise bounds supply current, and an unconstrained search buys gain
and bandwidth with it — the first run here returned passing sizings drawing
111 A at 0.7 V. The shipped amplifier points draw 15–695 µW and corner-robust
sizings 37 µW – 10.4 mW, so 1 mW leaves the problem alone and only rules out
the pathological.

## Checking your integration

Run the shipped design points first and compare. They are the starting line,
not the answer; the package's own baseline table has them between 26 % and
99 %.

```bash
python3 suite/run.py <circuit> --mc 500
```

| circuit | 500-sample yield, seed 987654 |
|---|---|
| ldo_folded_cascode | 98 % |
| ldo_2 | 92 % |
| ldo_simple | 86 % |
| ldo_1 | 66 % |
| ldo_tb | 26 % |

Those are ngspice figures from the original package. This HSPICE path agrees
on the bottleneck spec for all five, on operating-point quantities to 0.1 %,
small-signal to 2 % and bandwidth to 3 %, with identical pass/fail verdicts at
all 12 corners. Yield can still differ by up to 15 points, because yield counts
threshold crossings and a metric sitting near its bound flips many samples on
a small difference. Fix one simulator for acceptance, or keep a baseline per
simulator.

## The 16 amplifiers

Converted from AnalogGym (sky130, 1.8 V) by `tools/convert_to_asap7_hspice.py`.
Four defects in an earlier conversion left all sixteen attenuating instead of
amplifying (−0.6 to −75 dB); the converter here fixes all four:

| | was | effect |
|---|---|---|
| L | `l='<var>*1e-9'`, reading AnalogGym's microns as nanometres | 1 nm channel against a 21 nm minimum; Vth −304 mV to −32 mV, gm/gds ≈ 2 |
| W → NFIN | renamed, no conversion | one fin is ~70 nm of effective width, so every device was 14× too narrow |
| load | read from `CLOAD`, which sky130 never references | 10 pF to 15 nF, changing ugf/pm difficulty up to 50× per circuit |
| phase | kept ngspice's `×180/π` | HSPICE `VP()` is already in degrees, so 57.3× |

One mapping for all sixteen, no per-circuit adjustment:

```
L    = <var> * 21n    ASAP7 minimum channel; AnalogGym's default 1.0 lands on 21 nm
NFIN = <var> * 14     1 um of sky130 width is about 14 fins
```

There is no unit conversion between a 130 nm process and a 7 nm one, so the
dimensions are re-mapped rather than converted. Ten variable defaults sat below
the process minimum and were raised to it — seven devices in Peng_IAC at
7.3 nm, three in Tan_CLIA at 10–19 nm. Peng_IAC's gain went 52.8 to 85.8 dB.

Starting from the original AnalogGym netlists, running the converter, and
feeding the output through this suite unmodified gives zero errors on all
sixteen.

## Notes

Decks run with `POST=0`. Every number comes from `.measure`, and with `POST=2`
a 500-sample `.ALTER` run writes a waveform file per section — tens of
megabytes per run.

Temperature is 27 °C throughout, which is what the `tt_nom` library section
sets.
