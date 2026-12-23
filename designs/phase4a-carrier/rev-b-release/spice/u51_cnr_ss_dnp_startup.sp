U51 startup budget - behavioral envelope, not measured LDO dynamics
* BUCK8 slot 3, nominal and -3% ramp, max rising UVLO 1.39 V.
* DNP (0 nF): 330 us post-UVLO rise is a design assumption to test.
* 10 nF comparison via SBVS295A eq 1, 0.8 V and typical 6.2 uA.
.param rise=330u
Vbuck buck 0 PWL(0 0 400u 1.8)
Vlow low 0 PWL(0 0 400u 1.746)
Btarget dnp 0 V=0.85333*min(1,max(0,(time-400u*1.39/1.746)/{rise}))
Bslow nr10 0 V=0.85333*min(1,max(0,(time-400u*1.39/1.746)*6.2u/(10n*0.8)))
Vh34 h34 0 PWL(0 0 1.92m 0 1.921m 1.8)
Vio io 0 PWL(0 0 2m 0 2.001m 3.3)
.tran 0.5u 3m
.meas tran uvlo WHEN v(buck)=1.39 RISE=1
.meas tran late_uvlo WHEN v(low)=1.39 RISE=1
.meas tran settle WHEN v(dnp)=0.85332 RISE=1
.meas tran slow_settle WHEN v(nr10)=0.85332 RISE=1
.meas tran budget_left PARAM='0.65m-settle'
.meas tran h34_lead PARAM='1.92m-settle'
.meas tran io_lead PARAM='2m-settle'
.meas tran min_lead_margin PARAM='1.92m-settle-1m'
.end
