# ASAP7 LDO mismatch-MC sizing benchmark — HSPICE edition

This package answers the four questions raised about migrating the benchmark
from ngspice to PrimeSim HSPICE, and proposes a corrected requirement set.

Validated on PrimeSim HSPICE V-2023.12-SP2 and cross-checked against
ngspice 45.2 on 2026-08-08.

---

## Start here

| you want to | read |
| --- | --- |
| run the benchmark in HSPICE | [`hspice_adapter/HSPICE_MIGRATION_ANSWERS.md`](hspice_adapter/HSPICE_MIGRATION_ANSWERS.md) |
| understand the proposed spec changes | [`hspice_adapter/PROPOSED_REQUIREMENTS.md`](hspice_adapter/PROPOSED_REQUIREMENTS.md) |
| know what has actually been simulated | [`hspice_adapter/VALIDATION_STATUS.md`](hspice_adapter/VALIDATION_STATUS.md) |
| check a number yourself | [`hspice_adapter/measurements/`](hspice_adapter/measurements/) + [`hspice_adapter/calibration_tools/`](hspice_adapter/calibration_tools/) |

## Running it

```bash
export SNPSLMD_LICENSE_FILE=<port>@<licence-host>
export PATH=<hspice-install>/bin:$PATH

python3 hspice_adapter/generate_hspice.py                    # 120 decks
python3 hspice_adapter/run_hspice.py --circuits ldo_1        # 12 corners
python3 benchmark/mc_benchmark.py ldo_1 --engine hspice --validate --nrun 500
```

The optimiser-facing API is unchanged; `engine` is the only new argument:

```python
b = MCBenchmark("ldo_1", K=30, engine="hspice")
f = b.objective(x)          # scalar to minimise
info = b.evaluate(x)
val = b.validate(x, nrun=500)
```

## What is in here

```
hspice_adapter/
  generate_hspice.py            ngspice OSDI -> HSPICE decks, 5 circuits x 12 corners x 2 loads
  run_hspice.py                 batch runner, .lis parsing, four-way failure verdict
  mc_engine.py                  mismatch MC via .ALTER: K samples in one deck, 2 licence seats
  run_hspice_mc.py              lower-level per-sample MC runner
  HSPICE_MIGRATION_ANSWERS.md   answers to the migration questions
  PROPOSED_REQUIREMENTS.md      proposed spec set, with the measurement behind every bound
  VALIDATION_STATUS.md          what was run, what was fixed, what is still open
  SIZING_MAINLINE_PLAN.md       porting the deterministic sizing testbench (not done)
  measurements/                 every result JSON these documents cite
  calibration_tools/            the scripts that produced them
benchmark/
  mc_benchmark.py               + engine="hspice"; ngspice remains the default
circuits/                       committed design points, unchanged, + generated decks
asap7_pdk/models/hspice/        ASAP7 BSIM-CMG model cards
```

## Status

**The committed design points are unchanged.** Every value in
`circuits/*/config_asap7.json`, `tb_asap7.sp`, `tb_asap7_mc.sp` and
`circuit_asap7.cir` is byte-identical to the original package. The re-tuned
points discussed in `PROPOSED_REQUIREMENTS.md` are evidence that the proposed
bounds are satisfiable, not a replacement baseline — handing an optimised
starting point to the team whose job is optimisation would leave nothing to
improve.

One original file is modified: `benchmark/mc_benchmark.py`, additively, to
dispatch to the HSPICE engine. `engine="ngspice"` is the default and that path
is unchanged.

## Headline results

- 120 deterministic decks, 5 circuits x 12 corners x 2 loads: 0 errors.
- ngspice vs HSPICE at the same design point: operating-point quantities agree
  to 0.1 %, small-signal to 2 %, bandwidth to 3 %, and **all 12 corners return
  identical pass/fail verdicts**.
- A 500-sample validation is 2 HSPICE invocations, 2 licence seats, ~12 s.
- All five committed design points fail 4-5 of 12 corners. This is a property
  of the design points, not of the port: both simulators agree.
- Under the proposed requirement set all five circuits have a verified
  solution — 12/12 corners after rounding fin counts to integers, and a
  500-sample yield above their gate.
