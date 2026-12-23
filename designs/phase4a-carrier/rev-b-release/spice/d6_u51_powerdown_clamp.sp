U51 reverse stress - TI SBVS295A 6.1, 8.1.12 - envelope only
* t=0 regulator stops sourcing. Fast fault starts at 1.854 V, ends in 10 us.
* Assumed 320 mV knee is an illustrative failing clamp, NOT a BAT54 model.
* Positive branch currents are from OUT to IN. Ideal VIN can sink current.
Vfast vin 0 PWL(0 1.854 10u 0)
C25 out25 0 25u IC=0.86
C47 out47 0 47u IC=0.86
R25 out25 0 160
R47 out47 0 160
Vsense25 out25 a25 0
B25 a25 vin I=max(0,(v(out25,vin)-0.320)/0.02)
Vsense47 out47 a47 0
B47 a47 vin I=max(0,(v(out47,vin)-0.320)/0.02)
Bvf25 vf25 0 V=v(out25,vin)
Bvf47 vf47 0 V=v(out47,vin)
Bstress excess 0 V=v(out47,vin)-0.30
* Independent controlled case, hold IN after EN low, worst +1% preload.
Vhold hold 0 PWL(0 1.746 12m 1.746 12.01m 0)
Chold heldout 0 47u IC=0.86
Rhold heldout 0 161.6
Bdelta controlled 0 V=v(heldout,hold)
.tran 0.1u 13m 0 0.1u uic
.meas tran vf25max MAX v(vf25)
.meas tran vf47max MAX v(vf47)
.meas tran violation MAX v(excess)
.meas tran controlled_max MAX v(controlled)
.meas tran clamp47_peak MAX i(Vsense47)
.meas tran clamp25_peak MAX i(Vsense25)
.end
