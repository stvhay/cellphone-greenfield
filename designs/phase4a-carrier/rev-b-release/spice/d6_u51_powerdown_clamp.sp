U51 orderly shutdown and PMEG2020AEA secondary clamp screening
* Independent cases use 0.86 V initial OUT and +1% preload, with no load backfeed.
* PD2 drives Q_U51_DIS. Behavioral open drain uses 0.1 ohm ON for logic screening.
* IN remains valid for 12 ms after disable. A 1 us guard follows the gate edge.
Vpd2 pd2 0 PWL(0 0 50u 0 51u 1.8)
R_PD2_PD pd2 0 10k
Vhold hold 0 PWL(0 1.746 12.052m 1.746 12.062m 0)
R_U51_EN_PU hold en 100k
B_Q_U51_DIS en 0 I=v(en)*ternary_fcn(v(pd2)>0.9,10,0)
Chold heldout 0 47u IC=0.86
Rhold heldout 0 161.6
* U51 supplies the preload until the modeled end of turn-off at 52 us.
B_U51_source 0 heldout I=ternary_fcn(time<52u,v(heldout)/161.6,0)
Bdelta controlled 0 V=v(heldout,hold)
* Independent 4 ms bounded fall and 10 us direct IN short sensitivity.
* Table 7 piecewise forward I/V through 25 C pulsed VF maxima.
* Beyond 2 A this extrapolates; it supplies no fault or thermal rating.
.func clamp_i(dv) {max(0,dv)*(.01/.22)+max(0,dv-.22)*(.09/.07-.01/.22)+max(0,dv-.29)*(.9/.14-.09/.07)+max(0,dv-.43)*(1/.095-.9/.14)}
Vslow bounded_in 0 PWL(0 1.854 4m 0)
Cslow bounded_out 0 47u IC=0.86
Rslow bounded_out 0 161.6
Vsense_slow bounded_out d6_slow 0
B_D6_slow d6_slow bounded_in I=clamp_i(v(bounded_out,bounded_in))
Bslow_delta bounded_delta 0 V=v(bounded_out,bounded_in)
Vfast fault_in 0 PWL(0 1.854 10u 0)
Cfast fault_out 0 47u IC=0.86
Rfast fault_out 0 161.6
Vsense_fast fault_out d6_fast 0
B_D6_fast d6_fast fault_in I=clamp_i(v(fault_out,fault_in))
Bfast_delta fault_delta 0 V=v(fault_out,fault_in)
.tran 0.1u 14m 0 0.1u uic
.meas tran en_before_v FIND v(en) AT=40u
.meas tran en_disabled_v FIND v(en) AT=52u
.meas tran orderly_out_v FIND v(heldout) AT=12.052m
.meas tran controlled_max MAX v(controlled)
.meas tran bounded_delta_max MAX v(bounded_delta)
.meas tran bounded_clamp_peak MAX i(Vsense_slow)
.meas tran hard_short_delta_max MAX v(fault_delta)
.meas tran hard_short_clamp_peak MAX i(Vsense_fast)
.end
