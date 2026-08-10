.title ldo_simple_asap7_tb
* Testbench for ldo_simple (ASAP7). Corner is selected by the .lib section below;
* run all 12 corners with run_corners.sh (see README.md).
.include "circuit_hspice.cir"
* ldo_simple migrated from sky130 (1.8/2V) to ASAP7 (0.7V)
* Devices: ASAP7 BSIM-CMG (level=72), parameterized by NFIN and L (nm)
* Passives: sky130 MIM caps / poly resistors replaced by ideal C / R
* Vout = Vref (unity feedback), target Vref = 0.4V, Iload max 10mA
***************************************
* Circuit netlist
***************************************
.include "../../../asap7_pdk/models/hspice/7nm_FF.pm"
.temp -40
.param vdd_scale=1.1
***************************************
* Circuit parameters
***************************************
.param L_M1=21n N_M1=11
.param L_M2=21n N_M2=N_M1
.param L_M3=21n N_M3=51
.param L_M4=21n N_M4=N_M3
.param L_M5=21n N_M5=69
.param L_M6=21n N_M6=1896
.param Vb=0.3962
.param R_FB=961.4
.param C_FB=3.369
.param C_LOAD=408.3
.PARAM VDD_NOM = 0.7
.PARAM supply_voltage = 'VDD_NOM*vdd_scale'
.PARAM Vref = 0.4
.param PARAM_ILOAD=10u
V1 vdd 0 'supply_voltage'
V2 vss 0 0
Vindc vref_in 0 'Vref'
Vin signal_in 0 dc 'Vref' ac 1 sin('Vref' 10m 500)
***************************************
* Testbenches
***************************************
*    ADM TB
x1 vdd vinp1 vref_in net1 vss Vreg1 ldo_simple_asap7
Vb net1 0 'Vb'
CL1 Vreg1 0 'C_LOAD*1p'
Iload1 Vreg1 0 'PARAM_ILOAD'
Lfb vinp1 Vreg1 1T
Cfb vinp1 signal_in 1T
Vb2 net2 0 'Vb'
.nodeset v(Vreg1)=0.4

* PSRR stimulus, lifted from tb_asap7.sp
VVDDApsrr vddpsrr 0 'supply_voltage'  AC=1
x2 vddpsrr Vreg2 vref_in net2 vss Vreg2 ldo_simple_asap7
CL2 Vreg2 0 'C_LOAD*1p'
Iload2 Vreg2 0 'PARAM_ILOAD'

* HSPICE analyses and measurements
.option post=0 accurate runlvl=5 brief measdgt=10
.dc v1 'supply_voltage' 'supply_voltage' 1
.ac dec 10 0.1 1G
.measure dc vout_min find v(Vreg1) at='supply_voltage'
.measure dc iq_min_raw find i(v1) at='supply_voltage'
.measure dc iq_min param='abs(iq_min_raw)'
.measure ac dcgain2 find vdb(Vreg1) at=0.1
.measure ac ugf2 when vdb(Vreg1)=0 cross=1
.measure ac pm2 find vp(Vreg1) when vdb(Vreg1)=0 cross=1
.measure ac gmarg2 find vdb(Vreg1) when vp(Vreg1)=0 fall=1
.measure ac psrr2 find vdb(Vreg2) at=0.1
.print dc v(Vreg1) i(v1)
.print ac vdb(Vreg1) vp(Vreg1)

.end
