# ASAP7 sizing suite — 21 circuits, HSPICE

Give it a set of parameter values, get back every metric the testbench
measures, a per-spec verdict, and — if you ask for them — the twelve PVT
corners and the mismatch Monte-Carlo yield.

```bash
python3 suite/run.py ldo_1                                   # shipped design point
python3 suite/run.py ldo_1 --params my_sizing.json           # yours
python3 suite/run.py ldo_1 --params my_sizing.json --corners # + 12 PVT corners
python3 suite/run.py ldo_1 --params my_sizing.json --mc 500  # + mismatch MC
python3 suite/run.py --list                                  # circuits and variable names
```

`my_sizing.json` is physical values keyed by the names `--list` prints:

```json
{ "N_M0": 40, "N_M2": 64, "current_0_bias": 1.2e-05, "C_LOAD": 120 }
```

Anything you leave out keeps its shipped value. An unknown name is an error
rather than a silent no-op.

---

## What is in it

| | count | source |
|---|---|---|
| LDOs | 5 | the MC sizing benchmark package, unmodified |
| amplifiers | 16 | AnalogGym, converted to ASAP7 (see *Conversion* below) |

Both families run on ASAP7 (BSIM-CMG level 72) at 0.7 V through Synopsys
PrimeSim HSPICE.

## Three regimes, kept separate

| regime | what runs | flag |
|---|---|---|
| nominal | TT, one simulation | default |
| corners | the same sizing at 12 PVT corners, graded on the worst | `--corners` |
| mismatch MC | per-device Vth mismatch at TT | `--mc N` |

**MC and PVT are different axes and the suite does not cross them.**
`MC_SIZING_BENCHMARK.md` §2 puts process variation out of scope for MC:

> Process variation is covered separately by 12 PVT corners and is
> **out of scope** for this benchmark.

So `--mc 500` is 500 mismatch samples at TT — not 500 corners. The acceptance
protocol is 500 samples with seed 987654.

### The mismatch model

Per-device Vth shift through the BSIM-CMG instance parameter `DELVTRAND`,
with the sigma of §2:

```
sigma_i = SIG_VT / sqrt(WEFF_UM * L_um * NFIN_i)
SIG_VT = 2e-3 V*um     WEFF_UM = 0.07 um
```

Sigmas are recomputed from the sizing under evaluation, so upsizing a device
tightens its own spread — that coupling is the mechanism the benchmark exists
to exercise. The amplifier netlists also carry a device multiplier `m`, and
`m` devices in parallel average their mismatch, so `m` is inside the root
there; leaving it out would overstate the spread on every mirror.

Draws come from `random.Random(seed)` up front in fixed (sample, device)
order, so two design points see the same numbers and only the sigmas differ.
This is common random numbers, the same property the ngspice path gets from
`set seed=`. It is *not* the same number stream as ngspice's `sgauss`:
compare distributions across simulators, never sample by sample.

### Why it is affordable

All K samples of one run ride in a single deck as `.ALTER` sections. `.ALTER`
cannot redefine an element inside a subcircuit, but it redefines `.param`
cleanly, and the mismatch is parameterised — so 500 samples is 2 HSPICE
invocations and 2 licence seats, about 12 s per circuit, rather than 1000
decks.

---

## Specifications

Shared by both families, because the three loop metrics mean the same thing
in each:

| metric | LDO | amplifier |
|---|---|---|
| DC gain | > 40 dB | > 60 dB |
| unity-gain frequency | > 1 MHz | > 1 MHz |
| phase margin | > 45° | > 45° |
| **gain margin** | **≥ 6 dB** | **≥ 6 dB** |

Family-specific:

| metric | bound | why only one family |
|---|---|---|
| `vout_max` | > 0.40 / 0.38 / 0.35 / 0.35 / 0.42 V | regulation; an amplifier has no target output |
| `pm2` | > 45° | LDOs are graded at two load points |
| `power` | < 1 mW | amplifier only, see below |

Everything else the testbenches produce is **reported but not graded**:
LDO `vout_min iq_max iq_min dcgain2 ugf2 psrr1 psrr2`; amplifier
`vos cmrr psrr_p psrr_n`. Adding a bound later is one line in
`suite/suite_common.py`, not an edit to twenty testbenches.

### The two additions, and their evidence

**Gain margin.** HSPICE `VP()` wraps into (−180°, 180°], so a loop that has
already lagged past −180° before unity gain reappears with a large positive
phase margin. Phase margin alone cannot tell the two apart. Two of sixteen
amplifier sizings passed `pm > 60` while conditionally unstable, measured
+2.3 dB and +7.4 dB of gain at the phase crossing. One measure closes it:

```
.meas ac gmarg find vdb(<out>) when vp(<out>)=0 fall=1
```

Require `gmarg < −6`. **No result is the good case** — the phase never
crossed zero — and the suite scores it as a pass.

**Amplifier power.** With nothing bounding supply current, a search buys gain
and bandwidth with it: the first unconstrained run returned "passing" sizings
drawing 111 A and 33.6 A at 0.7 V. The bound is set to leave the difficulty
alone and only kill the pathological — measured across the sixteen, the
shipped design points draw 15 µW to 694 µW and the corner-robust sizings
37 µW to 10.4 mW, so 1 mW clears every shipped point with 1.4× to spare while
a 78 W design misses by five orders of magnitude. (100 µW was tried first and
fails 9 of the 16 shipped points — that would be changing the problem rather
than closing a hole in it.)

The equivalent LDO bound is deliberately **not** set: `iq_max` is taken at
maximum load and is dominated by the load current, and `iq_min` would need a
survey of what is achievable before a number could be defended.

---

## Reproducing the reference numbers

The shipped design points are the starting line, not the answer — the
package's own baseline table records them between 26 % and 99 % yield. Run
them first and check you get the same:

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
on the bottleneck spec for all five and on operating-point quantities to
0.1 %, small-signal to 2 %, bandwidth to 3 %, with identical pass/fail
verdicts at all 12 corners — but **yield can differ by up to 15 points**,
because yield counts threshold crossings and a metric sitting near its bound
flips many samples on a small difference. Fix one simulator for acceptance,
or build a baseline per simulator.

---

## Conversion of the 16 amplifiers

They came from AnalogGym (sky130, 1.8 V) and were converted to ASAP7. The
converter is included: `tools/convert_to_asap7_hspice.py`. Four defects in
the earlier conversion left all sixteen attenuating rather than amplifying
(−0.6 to −75 dB); all four are fixed in the version here:

| what | was | effect |
|---|---|---|
| L | `l='<var>*1e-9'`, reading AnalogGym's microns as nanometres | 1 nm channel against a 21 nm minimum; Vth fell from −304 mV to −32 mV, gm/gds to ≈2 |
| W → NFIN | renamed with no conversion | one fin is ~70 nm of effective width, so every device was 14× too narrow |
| load | read from the `CLOAD` variable, which sky130 never references | spread the load 10 pF to 15 nF, changing ugf/pm difficulty up to 50× per circuit |
| phase | kept ngspice's `×180/π` | HSPICE `VP()` is already in degrees — 57.3× |

The mapping is one rule for all sixteen, no per-circuit adjustment:

```
L    = <var> * 21n    (ASAP7 minimum channel; the AnalogGym default 1.0 lands on 21 nm)
NFIN = <var> * 14     (1 µm of sky130 width ≈ 14 fins)
```

There is no unit conversion between a 130 nm process and a 7 nm one; the
dimensions are re-mapped, which is what the LDO migration did by writing
`L=21n` directly. Ten variable defaults below the process minimum were raised
to it (7 devices in Peng_IAC at 7.3 nm, 3 in Tan_CLIA at 10–19 nm); Peng_IAC's
gain rose 52.8 → 85.8 dB as a result.

Verified: starting from the original AnalogGym netlists, running the fixed
converter, and feeding the output through this suite unmodified gives zero
errors on all sixteen.

---

## Environment

```bash
export HSPICE_BIN=/path/to/hspice          # or just have hspice on PATH
export SNPSLMD_LICENSE_FILE=<port>@<host>  # your licence server
python3 suite/run.py --list
```

Python 3.9+. No third-party packages are needed for `suite/run.py`.
`AMP_ROOT` overrides where the amplifier files are read from; by default they
are inside this package.

Ten of the metrics come from `.measure`, so the decks run with `POST=0` — no
waveform files. That matters at scale: with `POST=2` a 500-sample `.ALTER`
run writes a waveform file per section, tens of megabytes per run.

