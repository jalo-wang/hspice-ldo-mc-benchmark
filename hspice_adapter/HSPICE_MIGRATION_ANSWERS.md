# Running the MC sizing benchmark under PrimeSim HSPICE

This answers the four points raised about migrating the benchmark package
from ngspice to HSPICE. Everything below was measured on PrimeSim HSPICE
V-2023.12-SP2 on 2026-08-08, against the same design points the ngspice
baseline was produced from.

---

## 1. Yes — there is an HSPICE path now, and the Python API is unchanged

```python
import sys; sys.path.insert(0, "benchmark")
from mc_benchmark import MCBenchmark

b = MCBenchmark("ldo_1", K=30, engine="hspice")   # the only new argument
names, lb, ub = b.get_design_space()
f    = b.objective(x_normalized)                  # scalar to MINIMISE
info = b.evaluate(x_normalized)                   # full statistics dict
val  = b.validate(x_normalized, nrun=500)         # 500-sample acceptance run
```

`engine="ngspice"` remains the default and the reference. Everything above
the simulator — design space, sigma model, spec set, FOM, yield, Wilson
interval, the four grading criteria — is shared code. The two engines differ
only in how one sample is simulated.

Prerequisites:

```bash
python3 hspice_adapter/generate_hspice.py     # writes circuits/*/hspice/*.sp
export PATH=/path/to/hspice/bin:$PATH         # or pass hspice="/full/path"
```

Deterministic corner runs, if you want them separately:

```bash
python3 hspice_adapter/run_hspice.py --hspice /path/to/hspice --circuits ldo_1
```

---

## 2. "Simulation results differ from your baseline"

They differ, but only slightly, and the size of the difference is now
measured rather than assumed. Same circuit, same committed design point,
same model cards, `ldo_1` at TT nominal:

| metric | ngspice 45.2 | HSPICE V-2023.12-SP2 | difference |
| --- | --- | --- | --- |
| `vout_max` | 0.485028 | 0.484557 | 0.10 % |
| `vout_min` | 0.485700 | 0.485333 | 0.08 % |
| `iq_max` | 0.100008 | 0.100008 | 0.00 % |
| `iq_min` | 0.00100785 | 0.00100795 | 0.01 % |
| `dcgain1` | 70.4242 | 70.5710 | 0.21 % |
| `dcgain2` | 82.2961 | 80.6306 | 2.07 % |
| `ugf1` | 3.06034e6 | 2.97197e6 | 2.97 % |
| `ugf2` | 4.00150e6 | 3.91332e6 | 2.25 % |
| `pm1` | 86.2322 | 86.7123 | 0.55 % |
| `pm2` | 73.2861 | 74.2247 | 1.26 % |

**Operating-point quantities agree to 0.1 %; small-signal quantities to 2 %;
bandwidth to 3 %.** That split is expected: the DC solution comes from I-V
equations both tools implement identically, while gm, gds and the charge
model are two independent implementations of the same BSIM-CMG — ngspice runs
the Verilog-A through OSDI, HSPICE uses its compiled level-72 model.

We checked one candidate explanation and ruled it out: the OSDI model card
has `version` stripped from all eight `.model` blocks while the HSPICE card
sets `version = 107`. Adding it back changes ngspice's results by exactly
zero, so it is not the source.

A stronger cross-check than the numbers: across all 12 PVT corners the two
simulators return **identical pass/fail verdicts, 12 out of 12**, including
which corners fail and by how much.

**If you see differences much larger than the table above**, the cause is
almost certainly one of these three:

**(a) `VP()` units.** ngspice returns radians by default, so the AnalogGym
testbenches carry `phase_in_deg = phase_in_rad*180/3.1416`. **HSPICE `VP()`
is already in degrees.** Keeping that multiply gives a 57.3x error. (This is
worth grepping for — it is present in ASAP7 HSPICE amplifier testbenches we
have seen.)

**(b) Operating point taken from a short transient.** The ngspice baseline
measures at `op`, where capacitors are open and inductors short. In a
transient the 1 T farad AC-injection capacitor instead *holds its charge* and
behaves like a voltage source. At the nominal point the two agree to seven
digits, but under mismatch they can settle into different states. Use a DC
solution, not a short transient:

```text
.dc v1 'supply_voltage' 'supply_voltage' 1
.measure dc vout_max find v(vout1) at='supply_voltage'
```

**(c) `.measure ... PARAM=`.** In HSPICE this is an equation-evaluation
measure. It may reference only parameters and *earlier measure results*,
never `i()` or `v()`, and it does not accept `AT=`. To take `abs()` of a
branch current, split it:

```text
.measure dc iq_max_raw find i(v1) at='supply_voltage'
.measure dc iq_max param='abs(iq_max_raw)'
```

---

## 3. You do **not** need a separate deck per alter case

This was the key blocker and it has a clean solution. `.ALTER` cannot
redefine elements inside a `.subckt`, which is presumably why per-sample
decks looked necessary — but it *can* redefine `.param`. So make the
mismatch a parameter:

In the cell, every device carries a per-device parameter:

```text
MNM8 vout net3 Vdd Vdd pmos_rvt L=L_M8 NFIN=N_M8 DELVTRAND=dvt_nm8
MNM1 net1 net1 Vdd Vdd pmos_rvt L=L_M1 NFIN=N_M1 DELVTRAND=dvt_nm1
...
```

In the deck, sample 0 is the base case and every later sample is one
`.ALTER` block that only re-assigns those parameters:

```text
<deck>
.param dvt_nm8=+1.234567890123e-04 dvt_nm1=-2.345678901234e-03 ...   * sample 0
.ALTER MC sample 1
.param dvt_nm8=-8.765432109876e-05 dvt_nm1=+1.098765432109e-03 ...
.ALTER MC sample 2
.param dvt_nm8=+3.210987654321e-04 dvt_nm1=-4.321098765432e-03 ...
...
.END
```

One HSPICE invocation then produces K measure blocks in the listing, and
occurrence *i* is sample *i*.

What this costs in practice, measured: a **500-sample validation run for one
circuit is 2 HSPICE invocations** (max load and min load), **2 licence seats,
and about 12 seconds of wall clock**. Not 1000 decks.

`hspice_adapter/mc_engine.py` implements this; you can use it directly or
just copy the pattern.

---

## 4. The measurement-extraction automation works

`run_hspice.py` parses the `.lis` listing rather than stdout, and the MC
engine collects **every** occurrence of each measure name in `.ALTER` order
instead of only the last one. That last detail matters: a parser that keeps
the final match silently collapses a K-sample sweep to its final sample.

Failure handling is explicit. A deck counts as failed on any of: non-zero
exit, timeout, `Unable to checkout` in the listing, or `**error**` in the
listing. HSPICE can exit 0 while the listing holds a licence refusal, so the
exit code alone is not a usable signal. Measures HSPICE reports as `failed`
are recorded separately from measures that resolved but missed spec.

---

## Common random numbers, and what may be compared

Python draws all standard normal values up front from `random.Random(seed)`,
in fixed (sample, device) order, before any deck is written. The draws
therefore do not depend on the design point or on scheduling — only the sigma
that scales them does. That gives the same CRN property the ngspice path gets
from `set seed=`, so two design points are directly comparable.

It is **not** the same number stream as ngspice's `sgauss`. Compare
distributions, yield and gate outcomes across simulators; never compare
sample by sample.

---

## One correction to the package documentation

`MC_SIZING_BENCHMARK.md` section 1 states that all simulations must go
through the `asap7_pdk/bin/ngspice` wrapper. That wrapper is a **macOS Docker
shim** — it maps `/tmp` to `/private/tmp` and calls `docker run`. On Linux it
will not work and it is not needed: a native ngspice 45.2 loads
`bsimcmg_va.osdi` directly via `pre_osdi`, which is how the ngspice numbers in
the table above were produced.

---

## What has been validated

PrimeSim HSPICE V-2023.12-SP2, 2026-08-08:

- all five circuits, TT nominal, both loads — 0 errors
- `ldo_1`, 12 corners x 2 loads (24 decks) — 0 failed decks
- `ldo_1` MC at K=6, 20, 30 and the full 500-sample validation protocol —
  `fail_fraction = 0.000`, exactly 500 measure blocks in the listing
- per-device Pelgrom sigma read back from the generated decks reproduces the
  values hardcoded in the ngspice testbench to within 2e-5 relative
- ngspice cross-check as tabulated above, plus 12/12 identical corner verdicts

See `VALIDATION_STATUS.md` for the full record, including what was fixed
along the way and what remains open.
