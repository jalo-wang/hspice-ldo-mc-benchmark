# HSPICE adapter validation status

Date: 2026-08-07 (updated after static review)

## Implemented

- Converted all five LDO cell netlists from ngspice OSDI `N` devices to
  HSPICE BSIM-CMG `M` devices.
- Generated separate maximum-load and minimum-load decks for all 12 PVT
  combinations: 120 deterministic decks in total.
- Added a batch HSPICE runner using the server-required
  `hspice -i <deck> -o <prefix>` command form.
- Added an explicit-sample Monte Carlo runner. It recomputes Pelgrom-style
  per-device Vth sigma from each sizing point and writes a numeric
  `DELVTRAND` value on every device instance.

## Scope boundary

The decks come from `tb_asap7_mc.sp`, which keeps only the `x1` loop
testbench. They therefore reproduce the mismatch-MC metric set
(`vout`, `iq`, `dcgain`, `ugf`, `pm` at both loads) and **not** the
deterministic sizing testbench `tb_asap7.sp`: PSRR, line regulation, load
regulation, dropout sweep, power and output error are absent, and the metric
names the optimizer configs expect (`gain_bandwidth_product1`,
`phase_margin1`) are not the names these decks emit (`ugf1`, `pm1`).

There is no `HspiceBenchmark`. The sizing loop still runs on ngspice only.
See `SIZING_MAINLINE_PLAN.md` in this directory for what porting it would
take.

## Checks that passed

- Local Python compilation for all adapter scripts.
- Local generation and static scans for residual ngspice-only syntax.
- Local MC dry-runs for all five LDOs, on `tt_nom` and on a non-TT corner.
- Server-side Python compilation, generation, and one-sample MC dry-run.
- Server-side output counts: 5 converted cell netlists and 120 deterministic
  HSPICE decks. The `ldo_1` MC sample injected `DELVTRAND` on all 9 devices;
  `ldo_tb` on all 24.
- HSPICE accepted `tb_tt_nom_max.sp` as a valid input filename and started
  PrimeSim HSPICE U-2023.03-1.
- Per-device sigma read back out of the generated HSPICE decks reproduces the
  values hardcoded in the ngspice `tb_asap7_mc.sp` control block to within
  2e-5 relative, for all 9 `ldo_1` devices.

## Fixed after static review (2026-08-07)

The first version's static checks did not cover `.measure` statement
legality. These were found by review, not by simulation:

1. `.measure tran iq_<load> param='abs(i(v1))' at=1n` was invalid on all 120
   decks. HSPICE `PARAM='...'` evaluates an equation over parameters and
   earlier measure results only; it cannot reference `i()`/`v()` and does not
   take `AT=`. Split into a `FIND i(v1) AT=1n` plus a `PARAM='abs(...)'`.
2. `run_hspice.py` decided pass/fail from the exit code alone, ignoring the
   `license_error` and `fatal_error` it had already computed. A license
   refusal could therefore have exited 0. Now a single `failed` verdict covers
   exit code, timeout, license refusal and `**error**`.
3. `run_deck` did not catch `TimeoutExpired`, so one stuck deck aborted the
   whole 120-deck batch. Timeouts are now per-deck.
4. Measures HSPICE reports as `failed` were silently dropped by the number
   parser, which made "the deck did not measure it" indistinguishable from
   "the metric missed spec". They are now recorded in `measure_unreadable`.
5. MC hardcoded `tb_tt_nom_*.sp` and rewrote only `7nm_TT.pm` to an absolute
   path. Sample decks sit two directories deeper, so any non-TT corner would
   have loaded no model at all. MC now takes `--corner` and rewrites any
   `*.pm` include.
6. Sigma was derived from `tb_asap7_mc.sp` while the simulated sizes live in
   the generated HSPICE deck. Editing the deck directly would have drawn
   mismatch for the old sizing with nothing to notice it by. Sigma is now read
   from the deck that runs.

## Environment requirements

```bash
export SNPSLMD_LICENSE_FILE=<port>@<licence-host>
unset LM_LICENSE_FILE                 # if it points somewhere unrelated
export PATH=<hspice-install>/bin:$PATH
python3 --version                     # 3.7+ required; numpy needed for the MC driver
```

Two environment traps cost a day here and are worth knowing about, because
neither produces a useful error message:

- **A licence feature that `lmstat` lists is not necessarily one you can check
  out.** Use `lmutil lmdiag -c <server> hspice`, which attempts a real checkout
  and explains the refusal. A vendor daemon older than the tool's FLEXlm client
  returns error `-25` ("server does not support this version of this feature")
  while `lmstat` cheerfully reports the feature as available and idle.
- **HSPICE can exit 0 with a licence refusal in the listing.** The exit code
  alone is not a usable pass/fail signal; `run_hspice.py` therefore also greps
  the `.lis` for `Unable to checkout` and `**error**`.

Where several HSPICE installations coexist, they are not interchangeable: a
client built against FLEXlm SDK 12.11.6 was refused by a licence server that
accepted a 12.11.9.5 client, on the same features.

## Validated on real HSPICE (2026-08-08)

PrimeSim HSPICE V-2023.12-SP2.

- All five circuits, TT nominal, both loads: **0 errors, 0 licence failures**,
  every measure resolved.
- `ldo_1`, all 12 corners x both loads (24 decks): **0 failed decks**.
- `ldo_1` MC through `mc_benchmark.py --engine hspice`: K=6, K=20, K=30 and
  the full 500-sample validation protocol, `fail_fraction = 0.000` throughout.
  The listing carried exactly 500 measure blocks, confirming the `.ALTER`
  sweep is read back one sample per block.
- 500 samples take about 12 s of wall clock and 2 licence seats.

`ldo_1` nominal (TT, max load): `vout_max` 484.557 mV, `dcgain1` 70.571 dB,
`ugf1` 2.972 MHz, `pm1` 86.712 deg, `iq_max` 100.008 mA. All five specs pass.

Cross-simulator agreement at the default design point, `vout_max` over 500
HSPICE samples versus the 200-sample ngspice baseline:

| | ngspice (200) | HSPICE (499, see below) |
| --- | --- | --- |
| mean | 0.482450 | 0.483704 |
| sigma | 0.017278 | 0.017851 |
| min | 0.441376 | 0.433557 |
| max | 0.534873 | 0.536531 |

## Two findings that are results, not defects

**Four corners miss spec.** `ldo_1` at its committed design point fails at
125 C: `tt_vhi_thi`, `tt_vlo_thi`, `ss_vlo_thi` and `ff_vhi_thi` land at
26-38 dB gain and 33-72 kHz UGF against `dcgain1 > 40` and `ugf1 > 1e6`;
`tt_vlo_thi` also drops `vout_max` to 0.397 against a 0.40 bound. This is
what a 5-corner sign-off is supposed to surface.

**One sample in 500 doubles the sigma.** Sample 451 converges — HSPICE
reports no convergence error — to a second DC operating point with
`vout_max = -0.42 V` and `dcgain1 = -49 dB`. Its mismatch draw puts NM7 at
-2.83 sigma and NM5 at +1.97 sigma, which destroys the bias mirror ratio.
That single point lifts the `vout_max` sigma from 0.0179 to 0.0442.

The yield criterion handles this correctly: the sample fails its specs and is
counted as a failure. The **sigma-margin gate does not** — a 0.2 % outlier
inflates the denominator and makes the margin look far worse than the
distribution warrants. Whether the acceptance criteria should use a robust
scale estimate, or exclude non-functional operating points from the sigma,
is a decision for whoever owns `MC_SIZING_BENCHMARK.md` section 6. Nothing
here has been changed to paper over it.

## Corrections to earlier claims in this file

- The first version's watchlist suspected the 2 ns transient of distorting
  `v(out)` under mismatch. It does not. Switching to a single-point DC sweep
  (which is the right thing regardless: it reproduces the ngspice `op`
  semantics, where the 1 T farad injection capacitor is open rather than
  charge-holding) left `vout_max` mean and sigma unchanged to six digits and
  moved `iq` only in the fifth. The outlier above is a genuine second DC
  solution.
- Scale suffixes inside quoted expressions (`'C_CC*1p'`) parse correctly.
- `.option accurate runlvl=5` produces one warning and is otherwise
  harmless: "runlvl smaller than 5, reset to 5 when accurate turned on".
- `DELVTRAND` is accepted by HSPICE's level-72 BSIM-CMG, both on the instance
  line and as a `.param` reference.
- The 0 dB crossing is found in every corner and in every MC sample except
  the degenerate one.

## Server staging directories

```text
The scripts take the working directory as their first argument; nothing is
hardcoded to a particular machine.
```
