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
.tran 50u 20 0 50u uic
.meas tran pg_10mv WHEN v(pg)=0.01 FALL=1
.meas tran pg_margin MIN v(pgmargin)
.meas tran bleed_100mv WHEN v(bb)=0.1 FALL=1
.meas tran ilim_margin MIN v(headroom)
.meas tran sys_cap_margin MIN v(sysmargin)
.meas tran ocv_at_inhibit FIND v(ocv) WHEN v(sys)=3.265 FALL=1
.end
