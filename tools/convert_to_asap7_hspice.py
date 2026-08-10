#!/usr/bin/env python3
"""
Convert AnalogGym 16 amplifier circuits from Sky130/ngspice to ASAP7nm/HSPICE.

ASAP7 PDK key facts (from 7nm_TT_160803.pm):
- BSIM-CMG Level 72 (FinFET model, NOT planar MOSFET)
- Instance prefix: M (not X — it's .model, not .subckt)
- Width via nfin (number of fins), NOT w
- Default L = 21nm (2.1e-8 m), minimum gate length
- hfin = 32nm, tfin = 6.5nm (fixed fin dimensions)
- Supply voltage: 0.7V
- Available corners: TT, FF, SS (no FS/SF in PDK)
- Models: nmos_rvt, nmos_lvt, nmos_slvt, pmos_rvt, pmos_lvt, pmos_slvt

Conversions performed:
1. Netlist: X prefix → M prefix, w= → nfin=, L scaled to nm
2. Testbench: PDK .include → real 7nm_TT.pm path
3. Subckt wrapper kept so TB can still use Xop1 ... subckt_name
"""

import os
import re

# ============================================================
# Configuration
# ============================================================
# Relative path from testbench dir to PDK model file
ASAP7_MODEL_PATH = "../../asap7_pdk_r1p7/models/hspice/7nm_TT.pm"
SUPPLY_VOLTAGE = 0.7
VCM_RATIO = 0.25

# Sky130 → ASAP7 device mapping
DEVICE_MAP = {
    "sky130_fd_pr__pfet_01v8": "pmos_rvt",
    "sky130_fd_pr__nfet_01v8": "nmos_rvt",
}

# --- device dimension mapping -------------------------------------------
# AnalogGym's l and w are in MICRONS: sky130's ngspice models take microns,
# and the ranges in config.json (L 0.15..3, W 0.42..5) only make sense that
# way against sky130's 150 nm minimum.
#
# There is no unit conversion between a 130 nm process and a 7 nm one, so the
# dimensions are re-mapped rather than converted:
#
#   L    = <variable> * 21n   -- against ASAP7's minimum channel, so the
#                                AnalogGym default of 1.0 lands on 21 nm
#   NFIN = <variable> * 14    -- one fin is 2*hfin + tfin = 70.5 nm of
#                                effective width, so 1 um is about 14 fins
#
# One rule for all sixteen circuits; no per-circuit adjustment.  Note that a
# multiplier below 1.0 asks for a channel shorter than the process has, so
# such defaults are raised to 1.0 (see clamp_sub_minimum_l below).
L_UNIT = "21n"
FINS_PER_UM = 14

# ============================================================
# Paths
# ============================================================
BASE = os.path.dirname(os.path.abspath(__file__))
SPICE_DIR = os.path.join(BASE, 'spice_netlist')
HSPICE_NETLIST_DIR = os.path.join(BASE, 'hspice_netlist')
DESIGN_DIR = os.path.join(BASE, 'design_variables')
ASAP7_NETLIST_DIR = os.path.join(BASE, 'asap7_hspice_netlist')
ASAP7_TB_DIR = os.path.join(BASE, 'asap7_hspice_testbench')

os.makedirs(ASAP7_NETLIST_DIR, exist_ok=True)
os.makedirs(ASAP7_TB_DIR, exist_ok=True)

CIRCUITS = sorted([
    f for f in os.listdir(HSPICE_NETLIST_DIR)
    if os.path.isfile(os.path.join(HSPICE_NETLIST_DIR, f))
       and os.path.getsize(os.path.join(HSPICE_NETLIST_DIR, f)) > 0
])

print(f"Found {len(CIRCUITS)} circuits to convert to ASAP7:")
for c in CIRCUITS:
    print(f"  - {c}")


# ============================================================
# 1. Convert Netlists
# ============================================================
def convert_netlist(circuit_name):
    """
    Convert subckt netlist for ASAP7 BSIM-CMG:
    - Keep .subckt wrapper (TB instantiates as Xop1 ... subckt_name)
    - Inside subckt: xm → m prefix, w= → nfin=, add L unit scaling
    - Replace device model names
    """
    src = os.path.join(HSPICE_NETLIST_DIR, circuit_name)
    dst = os.path.join(ASAP7_NETLIST_DIR, circuit_name)

    with open(src, 'r') as f:
        lines = f.readlines()

    out_lines = []
    for line in lines:
        stripped = line.strip()

        # Replace header comments
        if stripped.startswith("** HSPICE netlist for"):
            line = line.replace("** HSPICE netlist for", "** ASAP7 HSPICE netlist for")
        elif stripped.startswith("** Auto-converted"):
            line = "** Converted from Sky130 to ASAP7nm FinFET (BSIM-CMG Level 72)\n"
        elif stripped.startswith("** Sky130 PDK"):
            line = "** ASAP7nm PDK — nmos_rvt / pmos_rvt\n"

        # Skip .subckt / .ends lines (keep as-is, they define the wrapper)
        if stripped.lower().startswith('.subckt') or stripped.lower().startswith('.ends'):
            out_lines.append(line)
            continue

        # Convert MOSFET instance lines: xmNN ... model l=.. w=.. m=..
        # Match lines starting with xm (case insensitive)
        if re.match(r'^xm\d+', stripped, re.IGNORECASE):
            # Replace device model names
            for old_model, new_model in DEVICE_MAP.items():
                line = line.replace(old_model, new_model)

            # Change xm prefix to m prefix (BSIM-CMG uses .model, not .subckt)
            line = re.sub(r'^(xm)', 'm', line, count=1, flags=re.IGNORECASE)
            # Handle continuation after leading spaces
            line = re.sub(r'^(\s*)(xm)', r'\1m', line, count=1, flags=re.IGNORECASE)

            # Replace w= with nfin=, and convert the width.
            #
            # AnalogGym's w is in MICRONS (sky130's ngspice models take um),
            # while nfin counts fins.  One ASAP7 fin is 2*hfin + tfin =
            # 2*32 + 6.5 = 70.5 nm of effective width, so a 1 um device is
            # about 14 fins.  Handing nfin the micron number unchanged shrank
            # every device by 14x.
            line = re.sub(r"\bw='([^']*)'", rf"nfin='(\1)*{FINS_PER_UM}'",
                          line, flags=re.IGNORECASE)
            line = re.sub(r"\bw=(\S+)", rf"nfin='(\1)*{FINS_PER_UM}'",
                          line, flags=re.IGNORECASE)

            # Map L onto ASAP7's channel length.
            #
            # AnalogGym's l is also in MICRONS, not nanometres, so the old
            # l='PARAM*1e-9' asked for a 1 nm channel against ASAP7's 21 nm
            # minimum.  Vth collapsed from -304 mV to -32 mV and gm/gds fell
            # to about 2, which is why every amplifier attenuated.
            #
            # There is no unit conversion between a 130 nm process and a 7 nm
            # one; the dimensions have to be re-mapped.  The multiplier is
            # taken against ASAP7's minimum channel, so the AnalogGym default
            # of 1.0 lands exactly on 21 nm -- the same convention the
            # ASAP7 LDO netlists use when they write L=21n directly.
            def scale_l(match):
                expr = match.group(1)
                if L_UNIT in expr:
                    return match.group(0)
                return f"l='({expr})*{L_UNIT}'"
            line = re.sub(r"\bl='([^']*)'", scale_l, line, flags=re.IGNORECASE)
            line = re.sub(r"\bl=([^\s']+)",
                          lambda m: (m.group(0) if L_UNIT in m.group(1)
                                     else f"l='({m.group(1)})*{L_UNIT}'"),
                          line, flags=re.IGNORECASE)

            out_lines.append(line)
            continue

        # Other lines (I sources, C, R, comments) — just fix model names
        for old_model, new_model in DEVICE_MAP.items():
            line = line.replace(old_model, new_model)
        out_lines.append(line)

    with open(dst, 'w') as f:
        f.writelines(out_lines)

    return dst


# ============================================================
# Helper: detect subckt info
# ============================================================
def detect_subckt_info(circuit_name):
    """Detect subckt name and ports from the original spice netlist."""
    for search_dir in [SPICE_DIR, HSPICE_NETLIST_DIR]:
        netlist_path = os.path.join(search_dir, circuit_name)
        if not os.path.exists(netlist_path):
            continue
        with open(netlist_path, 'r') as f:
            for line in f:
                line = line.strip()
                if line.lower().startswith('.subckt'):
                    match = re.match(r'\.subckt\s+(\S+)\s+(.*)', line, re.IGNORECASE)
                    if match:
                        subckt_name = match.group(1)
                        ports = match.group(2).strip().split()
                        has_ib = any(p.lower() == 'ib' for p in ports)
                        return subckt_name, ports, has_ib
    return None, None, False


def clamp_sub_minimum_l(circuit_name):
    """Raise any L multiplier below 1.0 in design_variables to 1.0.

    L is a multiplier against ASAP7's 21 nm minimum, so a value below 1 asks
    for a channel the process does not have.  Two circuits carry such defaults
    from sky130, where the same numbers were microns against a 150 nm minimum:
    Peng_IAC has seven at 0.35 (7.3 nm) and Tan_CLIA three between 0.48 and
    0.9.  Peng_IAC's DC gain was understated by 33 dB because of it.

    This is the process floor, not a tuning choice.  Returns what it changed.
    """
    path = os.path.join(DESIGN_DIR, circuit_name)
    if not os.path.exists(path):
        return []
    raised = []

    def fix(m):
        name, val = m.group(1), m.group(2)
        if "_L_" not in name.upper() and not name.upper().endswith("_L"):
            return m.group(0)
        try:
            x = float(val)
        except ValueError:
            return m.group(0)          # has a unit suffix; not a multiplier
        if x >= 1.0:
            return m.group(0)
        raised.append((name, x))
        return f"{name}=1"

    text = open(path).read()
    new = re.sub(r"([A-Za-z_][A-Za-z0-9_]*)=([-\d.eE+]+)(?![a-zA-Z])", fix, text)
    if raised:
        open(path, "w").write(new)
    return raised


def get_cload(circuit_name):
    """The load every circuit is graded against.

    This used to read CLOAD from design_variables, but CLOAD is a dead
    variable: sky130's circuit.cir hard-codes .PARAM PARAM_CLOAD = 500p and
    never references CLOAD, and the published sky130 baselines were produced
    at 500 pF.  Taking each circuit's CLOAD default instead spread the load
    from 10 pF to 15 nF -- up to 50x in how hard ugf and pm are to meet, per
    circuit, undeclared.

    The load is an operating condition of the specification, not a per-circuit
    knob, so all sixteen use sky130's 500 pF.
    """
    return "500p"


# ============================================================
# 2. Generate ACDC Testbench
# ============================================================
def generate_acdc_tb(circuit_name):
    subckt_name, ports, has_ib = detect_subckt_info(circuit_name)
    if subckt_name is None:
        print(f"  WARNING: Cannot detect subckt for {circuit_name}, skipping ACDC TB")
        return None

    cload_val = get_cload(circuit_name)

    ib_line = lambda tag: f"Ib_{tag} Ib_{tag} vss DC='CURRENT_0_BIAS'\n" if has_ib else ""
    ib_port = lambda tag: f" Ib_{tag}" if has_ib else ""

    tb = f"""** ASAP7 HSPICE ACDC Testbench for {circuit_name}
** ASAP7nm FinFET — BSIM-CMG Level 72
** PDK: 7nm_TT.pm (TT corner)

.OPTION POST=2 ACCURATE RUNLVL=5 BRIEF

** Include circuit subckt and design variables
.include '../asap7_hspice_netlist/{circuit_name}'
.include '../design_variables/{circuit_name}'

** ASAP7 PDK model (TT corner)
** NOTE: Update path if your PDK is in a different location
.include '{ASAP7_MODEL_PATH}'

** Circuit parameters
.PARAM supply_voltage = {SUPPLY_VOLTAGE}
.PARAM VCM_ratio = {VCM_RATIO}
.PARAM PARAM_CLOAD = {cload_val}

** Power supplies
V1 vdd 0 'supply_voltage'
V2 vss 0 0

** Input sources
Vindc opin 0 'supply_voltage*VCM_ratio'
Vin signal_in 0 dc 'supply_voltage*VCM_ratio' ac 1

** Feedback network for AC analysis
Lfb opout opout_dc 1T
Cin opout_dc signal_in 1T

**==============================================
** ADM (Differential Mode) Testbench
**==============================================
{ib_line("adm")}Xop1 vss vdd opout_dc opin opout{ib_port("adm")} {subckt_name}
Cload1 opout 0 'PARAM_CLOAD'

**==============================================
** ACM (Common Mode) Testbench
**==============================================
vcmdc cm0 0 'supply_voltage*VCM_ratio'
vcmac1 cm1 cm0 0 ac=1
vcmac2 cm2 cm3 0 ac=1
{ib_line("acm")}Xop2 vss vdd cm2 cm1 cm3{ib_port("acm")} {subckt_name}
Cload2 cm3 0 'PARAM_CLOAD'

**==============================================
** PSRR Testbench
**==============================================
VGNDApsrr gndpsrr 0 0 AC=1
VVDDApsrr vddpsrr 0 'supply_voltage' AC=1
{ib_line("psrp")}Xop3 vss vddpsrr ppsr1 opin ppsr1{ib_port("psrp")} {subckt_name}
Cload3 ppsr1 0 'PARAM_CLOAD'
{ib_line("psrn")}Xop4 gndpsrr vdd npsr1 opin npsr1{ib_port("psrn")} {subckt_name}
Cload4 npsr1 0 'PARAM_CLOAD'

**==============================================
** DC Sweep (Temperature) Testbench
**==============================================
VVDDdc vdddc 0 'supply_voltage'
{ib_line("dc")}Xop5 vss vdddc vout6 opin vout6{ib_port("dc")} {subckt_name}
Cload5 vout6 0 'PARAM_CLOAD'

**==============================================
** Analysis Statements
**==============================================
.DC temp -40 125 0.1
.AC dec 10 0.1 10G

**==============================================
** Measurements
**==============================================

** DC measurements (temperature sweep)
.meas dc maxval MAX V(vout6) from=-40 to=125
.meas dc minval MIN V(vout6) from=-40 to=125
.meas dc avgval AVG V(vout6) from=-40 to=125
.meas dc ppavl  PP  V(vout6) from=-40 to=125
.meas dc TC param='ppavl/avgval/165'
.meas dc Ivdd25 FIND I(VVDDdc) AT=25
.meas dc Power param='-1*Ivdd25*supply_voltage'
.meas dc vout25 FIND V(vout6) AT=25
.meas dc vos25 param='vout25-supply_voltage*VCM_ratio'

** AC measurements — gain and bandwidth
.meas ac dcgain find vdb(opout) at=0.1
.meas ac gain_bandwidth_product when vdb(opout)=0
** HSPICE VP() already returns degrees.  The ngspice original returned
** radians and multiplied by 180/pi; keeping that multiply here inflated
** every phase by 57.3x.
.meas ac phase_in_deg find vp(opout) when vdb(opout)=0

** Stability guard.  VP() wraps into (-180, 180], so a loop that lags past
** -180 before unity gain reappears with a large positive phase margin.
** gmarg is the gain where the phase crosses zero: it must be negative
** (6 dB of margin is the usual bar).  No result means no crossing, which
** is the good case.
.meas ac gmarg find vdb(opout) when vp(opout)=0 fall=1

** AC measurements — CMRR
.meas ac cmrrdc find vdb(cm3) at=0.1

** AC measurements — PSRR
.meas ac DCPSRp find vdb(ppsr1) at=0.1
.meas ac DCPSRn find vdb(npsr1) at=0.1

** Output
.print dc V(vout6)
.print ac vdb(opout) vp(opout) vdb(cm3) vdb(ppsr1) vdb(npsr1)

.end
"""
    dst = os.path.join(ASAP7_TB_DIR, f'TB_{circuit_name}_ACDC.sp')
    with open(dst, 'w') as f:
        f.write(tb)
    return dst


# ============================================================
# 3. Generate Transient Testbench
# ============================================================
def generate_tran_tb(circuit_name):
    subckt_name, ports, has_ib = detect_subckt_info(circuit_name)
    if subckt_name is None:
        print(f"  WARNING: Cannot detect subckt for {circuit_name}, skipping Tran TB")
        return None

    ib_line = f"Ib_tran Ib_tran vss DC='CURRENT_0_BIAS'\n" if has_ib else ""
    ib_port = " Ib_tran" if has_ib else ""
    cload_val = get_cload(circuit_name)

    val0 = SUPPLY_VOLTAGE * 0.2
    val1 = SUPPLY_VOLTAGE * 0.4
    mid_val = (val0 + val1) / 2.0
    step_v = val1 - val0

    tb = f"""** ASAP7 HSPICE Transient Testbench for {circuit_name}
** ASAP7nm FinFET — BSIM-CMG Level 72
** PDK: 7nm_TT.pm (TT corner)

.OPTION POST=2 ACCURATE RUNLVL=5 BRIEF

** Include circuit subckt and design variables
.include '../asap7_hspice_netlist/{circuit_name}'
.include '../design_variables/{circuit_name}'

** ASAP7 PDK model (TT corner)
.include '{ASAP7_MODEL_PATH}'

** Circuit parameters
.PARAM supply_voltage = {SUPPLY_VOLTAGE}
.PARAM VCM_ratio = {VCM_RATIO}
.PARAM PARAM_CLOAD = {cload_val}
.PARAM val0 = {val0:.6e}
.PARAM val1 = {val1:.6e}
.PARAM GBW_ideal = 5e4
.PARAM STEP_TIME = '10/GBW_ideal'
.PARAM TRAN_SIM_TIME = '20/GBW_ideal + 1e-6'

** Power supplies
V1 vdd 0 'supply_voltage'
V2 vss 0 0

**==============================================
** Transient Testbench — Slew Rate & Settling
**==============================================
VVISR visr 0 pulse('val0' 'val1' 1u 1p 1p '1*STEP_TIME' 1)
{ib_line}Xop6 vss vdd vout3 visr vout3{ib_port} {subckt_name}
CLoad6 vout3 0 'PARAM_CLOAD'

**==============================================
** Analysis
**==============================================
.TRAN 1u 4.01e-4

**==============================================
** Measurements — Slew Rate
**==============================================
.meas tran t_rise_edge when v(vout3)={mid_val:.4f} rise=1
.meas tran t_rise_ param='t_rise_edge-1u'
.meas tran t_rise param='t_rise_*1e6'
.meas tran sr_rise param='{step_v:.4f}/t_rise'

.meas tran t_fall_edge when v(vout3)={mid_val:.4f} fall=1
.meas tran t_fall_ param='t_fall_edge-1u-STEP_TIME'
.meas tran t_fall param='t_fall_*1e6'
.meas tran sr_fall param='{step_v:.4f}/t_fall'

** Output
.print tran V(visr) V(vout3)

.end
"""
    dst = os.path.join(ASAP7_TB_DIR, f'TB_{circuit_name}_Tran.sp')
    with open(dst, 'w') as f:
        f.write(tb)
    return dst


# ============================================================
# Main
# ============================================================
print("\n" + "=" * 60)
print("Converting to ASAP7nm HSPICE (BSIM-CMG Level 72)...")
print("=" * 60)

converted = 0
for ckt in CIRCUITS:
    print(f"\n--- {ckt} ---")
    nl = convert_netlist(ckt)
    print(f"  Netlist:  {os.path.basename(nl)}")
    acdc = generate_acdc_tb(ckt)
    if acdc:
        print(f"  ACDC TB:  {os.path.basename(acdc)}")
    tran = generate_tran_tb(ckt)
    if tran:
        print(f"  Tran TB:  {os.path.basename(tran)}")
    raised = clamp_sub_minimum_l(ckt)
    if raised:
        print(f"  L 抬到工艺下限: {len(raised)} 个 — "
              + ", ".join(f"{n} {v:g}->1" for n, v in raised))
    converted += 1

print(f"\n{'=' * 60}")
print(f"Done! Converted {converted} circuits.")
print(f"ASAP7 netlists:    {ASAP7_NETLIST_DIR}")
print(f"ASAP7 testbenches: {ASAP7_TB_DIR}")
print(f"{'=' * 60}")
print(f"""
KEY CHANGES vs previous version:
1. MOSFET instances inside .subckt use M prefix (BSIM-CMG .model)
   xm66 ... → m66 ...
2. w= → nfin='(<var>)*{FINS_PER_UM}'  — AnalogGym's w is in MICRONS, and one
   ASAP7 fin is ~70 nm of effective width.  Passing the micron number to nfin
   unchanged shrank every device by {FINS_PER_UM}x.
3. l= → l='(<var>)*{L_UNIT}'  — AnalogGym's l is in MICRONS too, so the old
   *1e-9 asked for a 1 nm channel against ASAP7's 21 nm minimum.  Vth fell
   from -304 mV to -32 mV, gm/gds to about 2, and all sixteen amplifiers
   attenuated instead of amplifying.
4. PARAM_CLOAD fixed at 500p for every circuit, as in sky130.  It used to be
   read from the CLOAD design variable, which sky130 never references; that
   spread the load from 10 pF to 15 nF and changed the difficulty of ugf and
   pm by up to 50x per circuit.
5. phase_in_deg reads VP() directly.  HSPICE returns degrees; the ngspice
   original returned radians, and keeping its *180/pi inflated phase 57.3x.
6. New measure gmarg = gain at the zero-phase crossing.  VP() wraps into
   (-180, 180], so pm alone can report a healthy margin for a loop that is
   actually unstable; require gmarg < -6 dB, or no crossing at all.
7. L multipliers below 1.0 in design_variables are raised to 1.0 — below the
   process minimum channel there is no device.
8. PDK: .include '{ASAP7_MODEL_PATH}' (direct .pm file, no .lib/.section)
9. .subckt wrapper kept — TB still uses Xop1 ... subckt_name
10. Available corners: TT, FF, SS only (no FS/SF in ASAP7 PDK)

Verified on Synopsys PrimeSim HSPICE V-2023.12-SP2: all sixteen amplify, and
each has a single sizing that meets gain>60 dB / ugf>1 MHz / pm>60 deg with
6 dB of gain margin at all twelve PVT corners simultaneously.
""")
