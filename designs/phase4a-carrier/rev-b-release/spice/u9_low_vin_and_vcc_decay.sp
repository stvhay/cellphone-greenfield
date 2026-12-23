U9 independent shutdown and low-VIN screening envelopes, TI SLVSH28A
* Hi-Z PG, no VCC load except 47k/100k. Worst initial VCC test value.
Cvcc1 vcc 0 10u IC=5.45
Cvcc2 vcc 0 10u IC=5.45
Rpu vcc pg 47k
Rpd pg 0 100k
Bpgmargin pgmargin 0 V=v(vcc)+0.3-v(pg)
* Q_BB_DISCHG ideal closed switch, no leakage or other loads.
Cbank bb 0 506u IC=3.8693
Rbleed bb 0 100
* Independent sag test: 4 A at high FB corner, 90% assumed efficiency.
* V(inamps) in A, V(headroom) in A relative to hypothetical 7 A ILIM.
* V(ocv) required for 2 A co-load and 60+34 milliohm total path.
Vloaded sys 0 PWL(0 3.4 10m 3.1)
Binput inamps 0 V=3.8693*4/(0.90*max(v(sys),1))
Blim headroom 0 V=7-v(inamps)
Bocv ocv 0 V=v(sys)+0.094*(2+v(inamps))
Bcap sysmargin 0 V=7.2-2-v(inamps)
* Independent inductor and Type-II component response screens.
* Nominal 400 kHz boost on-time at the 3.265 V inhibit and high VOUT corner.
* Isolated on-pulse. Fixed PWL breakpoints resolve the sub-us interval.
* DCR is omitted in the ideal ripple calculation; losses remain open.
Vsw sw1 0 PWL(0 0 1u 0 1.001u 3.265 1.100u 3.265 1.200u 3.265 1.300u 3.265 1.3915u 3.265 1.3925u 0)
L_BB sw1 0 4.7u
L_BB_eff sw1 0 3.5u
* COMP is pin 15, returned to AGND pin 17 per SLVSH28A Table 5-1.
Icomp 0 comp PWL(0 0 2u 0 2.001u 10u 3u 10u 4u 10u 6u 10u 10u 10u 12u 10u 12.001u 0)
R_COMP_U9 comp comp_series 10k
C_COMP_U9 comp_series 0 4.7n
C_HF_U9 comp 0 100p
.tran 50u 20 0 50u uic
.meas tran inductor_pulse_a MAX i(L_BB) FROM=1u TO=1.393u
.meas tran biased_inductor_pulse_a MAX i(L_BB_eff) FROM=1u TO=1.393u
.meas tran comp_step_v FIND v(comp) AT=10u
.meas tran pg_10mv WHEN v(pg)=0.01 FALL=1
.meas tran pg_margin MIN v(pgmargin)
.meas tran bleed_100mv WHEN v(bb)=0.1 FALL=1
.meas tran ilim_margin MIN v(headroom)
.meas tran sys_cap_margin MIN v(sysmargin)
.meas tran ocv_at_inhibit FIND v(ocv) WHEN v(sys)=3.265 FALL=1
.end
