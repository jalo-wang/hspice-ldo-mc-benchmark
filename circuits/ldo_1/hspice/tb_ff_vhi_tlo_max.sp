.title ldo_1_asap7_tb
* Testbench for ldo_1 (ASAP7). Corner is selected by the .lib section below;
* run all 12 corners with run_corners.sh (see README.md).
.include "circuit_hspice.cir"
* ldo_1 migrated from sky130 (1.8V) to ASAP7 (0.7V)
* Devices: ASAP7 BSIM-CMG (level=72), parameterized by NFIN and L (nm)
* Feedback divider changed 300k/100k -> 40k/100k so that Vout = 1.4*Vref = 0.49V
* Iload max 100mA
***************************************
* Circuit netlist
***************************************
.include "../../../asap7_pdk/models/hspice/7nm_FF.pm"
.temp -40
.param vdd_scale=1.1
***************************************
* Circuit parameters
***************************************
.param L_M0=21n N_M0=64
.param L_M1=21n N_M1=N_M0
.param L_M2=35n N_M2=41
.param L_M3=35n N_M3=N_M2
.param L_M4=21n N_M4=63
.param L_M5=21n N_M5=N_M4
.param L_M6=21n N_M6=157
.param L_M7=21n N_M7=4
.param L_M8=21n N_M8=28265
.param current_0_bias=2.000e-06
.param C_LOAD=286.4
.param C_CC=5
.PARAM VDD_NOM = 0.7
.PARAM supply_voltage = 'VDD_NOM*vdd_scale'
.PARAM Vref = 0.35
.param PARAM_ILOAD=100m
V1 vdd 0 'supply_voltage'
V2 vss 0 0
Vindc vref_in 0 'Vref'
Vin signal_in 0 dc 'Vref' ac 1 sin('Vref' 10m 500)
***************************************
* Testbenches
***************************************
*    ADM TB
x1 vss vdd vref_in vout1 vfb1 vinp1 Ib ldo_1_asap7
Ib vdd Ib DC='current_0_bias'
Lfb vinp1 vfb1 1T
Cfb vinp1 signal_in 1T
CL1 vout1 0 'C_LOAD*1p'
Iload1 vout1 0 'PARAM_ILOAD'
.nodeset v(vout1)=0.49

* PSRR stimulus, lifted from tb_asap7.sp
VVDDApsrr vddpsrr 0 'supply_voltage' AC=1
Ib2 vdd Ib2 DC='current_0_bias'
CL2 ppsr1 0 'C_LOAD*1p'
x2 vss vddpsrr vref_in ppsr1 vfb2 vfb2 Ib2 ldo_1_asap7
Iload2 ppsr1 0 'PARAM_ILOAD'

* HSPICE analyses and measurements
.option post=0 accurate runlvl=5 brief measdgt=10
.dc v1 'supply_voltage' 'supply_voltage' 1
.ac dec 10 0.1 1G
.measure dc vout_max find v(vout1) at='supply_voltage'
.measure dc iq_max_raw find i(v1) at='supply_voltage'
.measure dc iq_max param='abs(iq_max_raw)'
.measure ac dcgain1 find vdb(vout1) at=0.1
.measure ac ugf1 when vdb(vout1)=0 cross=1
.measure ac pm1 find vp(vout1) when vdb(vout1)=0 cross=1
.measure ac gmarg1 find vdb(vout1) when vp(vout1)=0 fall=1
.measure ac psrr1 find vdb(ppsr1) at=0.1
.print dc v(vout1) i(v1)
.print ac vdb(vout1) vp(vout1)

.end
