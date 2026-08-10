** ASAP7 HSPICE Transient Testbench for Leung_DFCFC2_Pin_3
** ASAP7nm FinFET — BSIM-CMG Level 72
** PDK: 7nm_TT_160803.pm (TT corner)

.OPTION POST=2 ACCURATE RUNLVL=5 BRIEF

** Include circuit subckt and design variables
.include '../netlist/Leung_DFCFC2_Pin_3'
.include '../vars/Leung_DFCFC2_Pin_3'

** ASAP7 PDK model (TT corner)
.include '../asap7_pdk_r1p7/models/hspice/7nm_TT_160803.pm'

** Circuit parameters
.PARAM supply_voltage = 0.7
.PARAM VCM_ratio = 0.25
.PARAM PARAM_CLOAD = 100p
.PARAM val0 = 1.400000e-01
.PARAM val1 = 2.800000e-01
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
Xop6 vss vdd vout3 visr vout3 leung_dfcfc2_pin_3
CLoad6 vout3 0 'PARAM_CLOAD'

**==============================================
** Analysis
**==============================================
.TRAN 1u 4.01e-4

**==============================================
** Measurements — Slew Rate
**==============================================
.meas tran t_rise_edge when v(vout3)=0.2100 rise=1
.meas tran t_rise_ param='t_rise_edge-1u'
.meas tran t_rise param='t_rise_*1e6'
.meas tran sr_rise param='0.1400/t_rise'

.meas tran t_fall_edge when v(vout3)=0.2100 fall=1
.meas tran t_fall_ param='t_fall_edge-1u-STEP_TIME'
.meas tran t_fall param='t_fall_*1e6'
.meas tran sr_fall param='0.1400/t_fall'

** Output
.print tran V(visr) V(vout3)

.end
