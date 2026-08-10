# ASAP7 sizing suite — HSPICE

21 circuits (5 LDOs, 16 amplifiers) on ASAP7 at 0.7 V, driven through Synopsys
PrimeSim HSPICE. Give it a sizing, get back every metric the testbench
measures, a per-spec verdict, and optionally 12 PVT corners and mismatch
Monte-Carlo yield.

```bash
python3 suite/run.py --list                                # circuits and variable names
python3 suite/run.py ldo_1 --params sizing.json --mc 500    # your sizing, 500 mismatch samples
```

**[SUITE_README.md](SUITE_README.md) is the manual** — interface, specs,
mismatch model, and how to check your integration against the reference
numbers. Start there.

## What is in here

```
suite/run.py                one entry point for all 21 circuits
circuits/ldo_*/             5 LDOs: cell, testbenches, config, generated decks
circuits/_amps/             16 amplifiers: netlists, testbenches, variables
benchmark/                  the original driver; + engine="hspice", ngspice still the default
hspice_adapter/
  generate_hspice.py        LDO decks, 5 circuits x 12 corners x 2 loads
  mc_engine.py              mismatch MC via .ALTER: K samples in one deck, 2 licence seats
  run_hspice.py             batch runner, .lis parsing, failure verdicts
  calibration_tools/        corner runner
  measurements/             result JSON cited by the documents below
  HSPICE_MIGRATION_ANSWERS.md   answers to the four migration questions
  VALIDATION_STATUS.md          what was run and what is still open
  SIZING_MAINLINE_PLAN.md       porting the deterministic sizing testbench (not done)
tools/convert_to_asap7_hspice.py   AnalogGym sky130 -> ASAP7, used for the amplifiers
```

The ASAP7 model cards are not redistributed. See SUITE_README.md for where
they go.

## Status

**The five LDO design points and their specifications are unchanged** — every
value in `circuits/ldo_*/config_asap7.json`, `tb_asap7.sp`, `tb_asap7_mc.sp`
and `circuit_asap7.cir` is byte-identical to the original package.

One original file is modified: `benchmark/mc_benchmark.py`, additively, to
dispatch to the HSPICE engine. `engine="ngspice"` remains the default and that
path is unchanged.

The 16 amplifiers are new here. They come from AnalogGym and were converted to
ASAP7 by `tools/convert_to_asap7_hspice.py`; see SUITE_README.md for the
mapping and the four defects it fixes.

## Results

- 120 deterministic LDO decks, 5 circuits x 12 corners x 2 loads: 0 errors.
- ngspice vs HSPICE at the same design point: operating-point quantities agree
  to 0.1 %, small-signal to 2 %, bandwidth to 3 %, and all 12 corners return
  identical pass/fail verdicts.
- A 500-sample validation is 2 HSPICE invocations, 2 licence seats, ~12 s.
- `ldo_folded_cascode` at its shipped point returns 99.0 % yield, minimum
  sigma-margin 2.70, bottleneck `vout_max`, against the package's reference
  98.0 % / 2.73 / `vout_max`.
- All 16 amplifiers simulate clean and amplify. Under mismatch at their
  shipped points, yields spread from 0 % to 96 %.

Validated on PrimeSim HSPICE V-2023.12-SP2, cross-checked against
ngspice 45.2.
