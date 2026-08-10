** ASAP7 HSPICE ACDC Testbench for Leung_DFCFC2_Pin_3
** ASAP7nm FinFET — BSIM-CMG Level 72
** PDK: 7nm_TT_160803.pm (TT corner)

.OPTION POST=2 ACCURATE RUNLVL=5 BRIEF

** Include circuit subckt and design variables
.include '../netlist/Leung_DFCFC2_Pin_3'
.include '../vars/Leung_DFCFC2_Pin_3'

** ASAP7 PDK model (TT corner)
** NOTE: Update path if your PDK is in a different location
.include '../asap7_pdk_r1p7/models/hspice/7nm_TT_160803.pm'

** Circuit parameters
.PARAM supply_voltage = 0.7
.PARAM VCM_ratio = 0.25
.PARAM PARAM_CLOAD = 500p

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
Xop1 vss vdd opout_dc opin opout leung_dfcfc2_pin_3
Cload1 opout 0 'PARAM_CLOAD'

**==============================================
** ACM (Common Mode) Testbench
**==============================================
vcmdc cm0 0 'supply_voltage*VCM_ratio'
vcmac1 cm1 cm0 0 ac=1
vcmac2 cm2 cm3 0 ac=1
Xop2 vss vdd cm2 cm1 cm3 leung_dfcfc2_pin_3
Cload2 cm3 0 'PARAM_CLOAD'

**==============================================
** PSRR Testbench
**==============================================
VGNDApsrr gndpsrr 0 0 AC=1
VVDDApsrr vddpsrr 0 'supply_voltage' AC=1
Xop3 vss vddpsrr ppsr1 opin ppsr1 leung_dfcfc2_pin_3
Cload3 ppsr1 0 'PARAM_CLOAD'
Xop4 gndpsrr vdd npsr1 opin npsr1 leung_dfcfc2_pin_3
Cload4 npsr1 0 'PARAM_CLOAD'

**==============================================
** DC Sweep (Temperature) Testbench
**==============================================
VVDDdc vdddc 0 'supply_voltage'
Xop5 vss vdddc vout6 opin vout6 leung_dfcfc2_pin_3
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
* HSPICE VP() is already in degrees. The ngspice original returned
* radians and multiplied by 180/pi; keeping that multiply here would
* inflate the phase by 57.3x.
.meas ac phase_in_deg find vp(opout) when vdb(opout)=0
** AC measurements — CMRR
.meas ac cmrrdc find vdb(cm3) at=0.1

** AC measurements — PSRR
.meas ac DCPSRp find vdb(ppsr1) at=0.1
.meas ac DCPSRn find vdb(npsr1) at=0.1

** Output
.print dc V(vout6)
.print ac vdb(opout) vp(opout) vdb(cm3) vdb(ppsr1) vdb(npsr1)

.end
