# Wave 2b analog checks

Run all three decks with `ngspice -b` or use the Rev B solver runner. The decks exercise behavioral screening cases. Stage A records static validation only.

## D6 and U51 power-down

U51 requires OUT ≤ IN + 0.30 V. Assert U3.PD2 (pin 54) to turn on Q_U51_DIS (DMN2058U) and pull EN low. R_PD2_PD holds the MOSFET off during reset. R_U51_EN_PU brings EN up with 1V8_AON at POR. Keep BUCK8 in regulation for at least 12 ms after U51 stops sourcing. With 47 µF, a 161.6 Ω worst-case preload and 0.86 V initially, the RC estimate is 0.177 V at release. Verify the ≤0.18 V orderly target, <0.20 V release threshold and absence of load injection. [TI SBVS295A](https://www.ti.com/lit/ds/symlink/tps7a52.pdf)

D6 (PMEG2020AEA, 2 A / 20 V) has its anode at VDD_USB3_PHY_0V85 and cathode at 1V8_AON. The 4 ms imposed fall exercises secondary clamping with a piecewise model from pulsed 25 °C forward-voltage limits. The model extrapolates beyond 2 A and excludes parasitic inductance, reverse LDO current and thermal effects. The 10 µs direct short at 1V8_AON is a sensitivity case. Phase 5 must characterize the direct short, bounded slew across temperature, interconnect, backfeed and loss of the upstream supply. A direct short can exceed 0.30 V at the LDO pins. [Nexperia PMEG2020AEA](https://assets.nexperia.com/documents/data-sheet/PMEG2020AEA.pdf)

## U51 startup

SBVS295A §6.5 and Eq. 1 give a 1.39 V maximum rising UVLO and an illustrative 1.29 ms reference ramp with 10 nF at 6.2 µA, before BUCK8 rise. The DNP case assumes a 330 µs post-UVLO ramp and follows the EN pull-up. Require settling by 0.65 ms and both modeled leads ≥1.00 ms. Verify with a regulator model or bench capture including effective capacitance, preload, inrush, post-ferrite feedback stability, overshoot, noise and USB jitter.

## U9

The deck exercises the 47 kΩ/100 kΩ PG divider, 20 µF VCC bank, 506 µF output bank and 100 Ω bleed. The Type-II network uses 10 kΩ and 4.7 nF in series and 100 pF in shunt on COMP pin 15, with AGND pin 17 as return. The independent COMP current step and ideal switch pulse through nominal 4.7 µH and effective 3.5 µH inductances check network response and ripple sizing. Buck and boost crossover, gain and phase margins still require a closed-loop model with measured effective L, COUT and ESR. [TI SLVSH28A](https://www.ti.com/lit/ds/symlink/tps552892.pdf)

The nominal PG time constant is 2.94 s and the bleed time constant is 50.6 ms. Check PG against VCC + 0.3 V and verify hot bleed dissipation. The 4 A low-VIN sweep spans inhibited points and uses a 7 A current-limit reference specified at 8 V input and 20 V output. Apply the M1 operating matrix, 3.280 V cutback, 3.265 V inhibit and 3.55 V idle readmission. Verify low-VIN current limit, VCC handover, bootstrap refresh and PG leakage in the real circuit.
