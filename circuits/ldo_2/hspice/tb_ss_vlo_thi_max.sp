.title ldo_2_asap7_tb
* Testbench for ldo_2 (ASAP7). Corner is selected by the .lib section below;
* run all 12 corners with run_corners.sh (see README.md).
.include "circuit_hspice.cir"
* ldo_2 migrated from sky130 (1.8V) to ASAP7 (0.7V)
* Devices: ASAP7 BSIM-CMG (level=72), parameterized by NFIN and L (nm)
* Passives: sky130 MIM caps / poly resistor replaced by ideal C / R
* Vout = Vref (unity feedback), target Vref = 0.45V, Iload max 100mA
***************************************
* Circuit netlist
***************************************
.include "../../../asap7_pdk/models/hspice/7nm_SS.pm"
.temp 125
.param vdd_scale=0.9
***************************************
* Circuit parameters
***************************************
.param L_NM0=21n N_NM0=30
.param L_NM1=21n N_NM1=21
.param L_NM2=21n N_NM2=50
.param L_NM3=21n N_NM3=252
.param L_NM4=21n N_NM4=N_NM3
.param L_NM6=21n N_NM6=25
.param L_NM7=21n N_NM7=31
.param L_NM8=21n N_NM8=57
.param L_NM9=21n N_NM9=N_NM8
.param L_NM10=21n N_NM10=104
.param L_PM0=21n N_PM0=36
.param L_PM1=21n N_PM1=10
.param L_PM2=21n N_PM2=29
.param L_PM3=21n N_PM3=26
.param L_PM4=21n N_PM4=13846
.param L_PM5=21n N_PM5=126
.param L_PM6=21n N_PM6=54
.param L_PM7=21n N_PM7=30
.param L_PM8=21n N_PM8=21
.param L_PM9=21n N_PM9=N_PM8
.param current_0_bias=1.707e-05
.param R_R0=345.1
.param C_C0=44.31
.param C_C1=2.427
.param C_C4=1.886
.param C_LOAD=871.7
.PARAM VDD_NOM = 0.7
.PARAM supply_voltage = 'VDD_NOM*vdd_scale'
.PARAM Vref = 0.45
.param PARAM_ILOAD=100m
V1 vdd 0 'supply_voltage'
V2 vss 0 0
Vindc vref_in 0 'Vref'
Vin signal_in 0 dc 'Vref' ac 1 sin('Vref' 10m 500)
***************************************
* Testbenches
***************************************
*    ADM TB
x1 vss vdd vref_in vout1 vfb1 vinp1 Ib ldo_2_asap7
Ib vdd Ib DC='current_0_bias'
Lfb vinp1 vfb1 1T
Cfb vinp1 signal_in 1T
CL1 vout1 0 'C_LOAD*1p'
Iload1 vout1 0 'PARAM_ILOAD'
.nodeset v(vout1)=0.45

* PSRR stimulus, lifted from tb_asap7.sp
VVDDApsrr vddpsrr 0 'supply_voltage' AC=1
Ib2 vdd Ib2 DC='current_0_bias'
CL2 ppsr1 0 'C_LOAD*1p'
x2 vss vddpsrr vref_in ppsr1 vfb2 vfb2 Ib2 ldo_2_asap7
Iload2 ppsr1 0 'PARAM_ILOAD'

* HSPICE analyses and measurements
.option post=2 accurate runlvl=5 brief measdgt=10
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
