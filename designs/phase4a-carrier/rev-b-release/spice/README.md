# Wave 2b analog checks

These standalone decks are ready for Wave 2b live ngspice execution. Only static checks have run. From this directory use `ngspice -b <deck>.sp` for each deck. Require all measurements to resolve. Times are in seconds. No waveform or pass result is implied.

## D6 and U51 power-down

TI TPS7A52 SBVS295A §6.1 and §8.1.12 Fig. 33 require OUT ≤ IN + 0.30 V. Measure at the IC pins, including interconnect. Anode goes to OUT, cathode to IN. The illustrative 320 mV + 20 mΩ branch is a failing sensitivity case. It is neither a diode guarantee nor a model of reverse current through the LDO. The 10 µs fall is an imposed fault, not a bound on a short circuit. Sweep faster falls, board ESR/ESL, source sink impedance, effective capacitance including tolerance, ferrite energy and initial voltages. A positive violation measurement is a failure.

**Proposed controlled shutdown, not yet implemented.** Replace the hard EN tie with an independently powered, fail-low sequencer. Inhibit U51, prevent load backfeed, keep BUCK8 in regulation for at least 12 ms after sourcing stops and interlock its release on OUT ≤ 0.20 V. Reserve a local isolated IN hold-up path for upstream power loss. Size it from measured worst input demand including detection delay, isolation drop and leakage. For a constant post-disable input drain I, require C ≥ I × 12 ms / (1.746 V − 1.4 V − isolation drop), plus charge consumed before disable. An upstream short must not drain this reservoir. A direct short at IN bypasses this protection and requires a separate fault clamp or a reverse-safe LDO. The M1 tie alone cannot enforce the sequence. Block release until Wave 2b implements and verifies hardware or qualifies an alternate. The 12 ms case ignores beneficial internal discharge and assumes no load injection. Confirm minimum load, maximum effective C, rail removal and fault cases over −40 to +85 °C on the bench.

## Startup

SBVS295A §6.5 and Eq. 1 give a 1.39 V maximum rising UVLO and an illustrative 1.29 ms reference ramp with 10 nF at 6.2 µA, before adding BUCK8 time. No maximum DNP startup is established. Sweep the assumed rise. Require settling by 0.65 ms, both leads ≥ 1.00 ms and nonnegative margins. Verify with a regulator model or bench capture including capacitance, preload, inrush, post-ferrite feedback stability, overshoot, noise and USB jitter.

## U9

Check 2.94 s and 50.6 ms nominal time constants, PG below VCC + 0.3 V, and bleed power including hot derating. Treat negative SYS margin as a forbidden operating point. The continuous 4 A stress sweep intentionally includes inhibited states. Apply the M1 matrix, 3.280 V cutback, 3.265 V inhibit and 3.55 V idle readmission. The 7 A limit is specified at 8 V input, 20 V output and VCC 5.2 V. The sweep cannot prove it at low VIN. Verify converter efficiency, limit foldback, COMP network, internal VCC handover, BOOT refresh and PG leakage with switching models and bench data.
