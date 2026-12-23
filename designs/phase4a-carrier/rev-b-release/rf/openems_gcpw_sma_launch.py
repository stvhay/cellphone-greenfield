#!/usr/bin/env python3
"""FU-011 50-ohm SMA-to-GCPW coupon, using the ADR 0008 HDI stack."""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory

# Worksheet dimensions in mm. L1 top copper is z=0. Geometry extends to
# the absorbing boundaries at the two port ends.
COPPER = .035
MASK = .015
DIELECTRICS = ((.065, 4.1), (.175, 4.4), (.215, 4.3), (.380, 4.4),
               (.215, 4.3), (.175, 4.4), (.065, 4.1))
LOSS_TAN = .02
WIDTH, GAP = .120, .150
PAD_HALF, PIN_RADIUS = 1.15, .70
GROUND_PIN_OFFSET, GROUND_PAD_RADIUS = 2.55, 1.10
ANTIPAD_RADIUS = 1.90
VIA_DRILL, VIA_PAD = .20, .40
VIA_Y, VIA_PITCH = .53, .75
TRACE_START, BOARD_END = 3., 16.
BOARD_START, BOARD_HALF = -5.5, 5.
BOX_MIN = (-8., -8., -10.)
BOX_MAX = (BOARD_END, 8., 6.)
F_MIN, F_MAX, POINTS = 700_000_000, 6_000_000_000, 531
REFERENCE_OHM = 50.
COAX_ER = 2.1
COAX_B = PIN_RADIUS * math.exp(REFERENCE_OHM * math.sqrt(COAX_ER) / 60)
COAX_SHELL = COAX_B + .30
VIA_X = tuple(3.5 + i * VIA_PITCH for i in range(16))
GEOMETRY_ASSUMPTIONS = ("ADR 0008 and frozen KiCad nominal stack; idealized SMA coax and through-hole pins; "
                        "assumed coupon taper, stitching and plane antipad; PEC with lossy FR4")


def stack():
    """Return (top, bottom) copper intervals and (top, bottom, Dk) dielectric intervals."""
    copper, dielectric = [], []
    z = 0.
    for thickness, dk in (*DIELECTRICS, (0., 1.)):
        bottom = round(z - COPPER, 6)
        copper.append((z, bottom))
        if thickness:
            z = round(bottom - thickness, 6)
            dielectric.append((bottom, z, dk))
    return copper, dielectric


def geometry(pcb):
    """Check the nominal coupon against the frozen KiCad stack without solver imports."""
    block = pcb.read_text().partition("(stackup")[2].partition("(copper_finish")[0]
    coppers = tuple(map(float, re.findall(r'\(type "copper"\) \(thickness ([\d.]+)\)', block)))
    masks = tuple(map(float, re.findall(r'\(type "(?:Top|Bottom) Solder Mask"\).*?\(thickness ([\d.]+)\)', block)))
    dielectrics = tuple(tuple(map(float, row)) for row in re.findall(
        r'\(thickness ([\d.]+)\) \(material "FR4"\) \(epsilon_r ([\d.]+)\) \(loss_tangent ([\d.]+)\)', block))
    copper, _ = stack()
    clearance = ANTIPAD_RADIUS - math.hypot(PAD_HALF, PAD_HALF)
    slot_edge = WIDTH / 2 + GAP
    ground_pin_inner = math.hypot(GROUND_PIN_OFFSET, GROUND_PIN_OFFSET) - GROUND_PAD_RADIUS
    checks = {
        "frozen stack parity": (coppers == (COPPER,) * 8 and masks == (MASK,) * 2 and
                                dielectrics == tuple((*layer, LOSS_TAN) for layer in DIELECTRICS)),
        "1.60 mm finished thickness": math.isclose(-copper[-1][1] + 2 * MASK, 1.6),
        "DRC trace/space": min(WIDTH, GAP, clearance) >= .075,
        "launch/taper": PIN_RADIUS < PAD_HALF < TRACE_START < VIA_X[0] < VIA_X[-1] < BOARD_END,
        "ground pins and shell": ANTIPAD_RADIUS < COAX_B < ground_pin_inner < COAX_SHELL,
        "coax and board fit": (GROUND_PIN_OFFSET + GROUND_PAD_RADIUS < min(-BOARD_START, BOARD_HALF)
                               and BOX_MIN[2] < copper[-1][1] - 5),
        "via annulus and slot": (VIA_DRILL == .20 and VIA_PAD == .40 and
                                slot_edge < VIA_Y - VIA_PAD / 2 and VIA_PITCH > VIA_PAD),
        "frequency grid": (F_MIN, F_MAX, POINTS) == (700_000_000, 6_000_000_000, 531),
    }
    failures = [name for name, ok in checks.items() if not ok]
    if failures:
        raise ValueError("Invalid coupon geometry: " + ", ".join(failures))
    return clearance


def simulate(work, source_port):
    import numpy as np
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS
    from scipy.constants import epsilon_0

    csx = ContinuousStructure()
    fdtd = openEMS(NrTS=420000, EndCriteria=1e-6)
    fdtd.SetCSX(csx)
    fdtd.SetGaussExcite((F_MIN + F_MAX) / 2, (F_MAX - F_MIN) / 2 + 400e6)
    fdtd.SetBoundaryCond(["PML_8"] * 6)
    mesh = csx.GetGrid()
    mesh.SetDeltaUnit(1e-3)
    copper, dielectric = stack()
    board_bottom = copper[-1][1]
    ground_z = copper[1][0]

    def box(prop, x0, x1, y0, y1, z0, z1, priority):
        prop.AddBox([x0, y0, z0], [x1, y1, z1], priority=priority)

    def board_box(prop, z0, z1, priority):
        box(prop, BOARD_START, BOARD_END, -BOARD_HALF, BOARD_HALF, z0, z1, priority)

    def cylinder(prop, x, y, z0, z1, radius, priority):
        prop.AddCylinder([x, y, z0], [x, y, z1], radius, priority=priority)

    # Conductivity represents the specified loss tangent at band center.
    for i, (top, bottom, dk) in enumerate(dielectric, 1):
        kappa = 2 * math.pi * ((F_MIN + F_MAX) / 2) * epsilon_0 * dk * LOSS_TAN
        laminate = csx.AddMaterial(f"FR4_{i}", epsilon=dk, kappa=kappa)
        # Fill the etched-away portions of each inner foil with the adjacent
        # prepreg/core material. Plane openings therefore retain dielectric.
        lower_edge = copper[i][1] if i < 7 else bottom
        board_box(laminate, lower_edge, top, 1)
    mask = csx.AddMaterial("solder_mask", epsilon=3.3)
    board_box(mask, 0., MASK, 1)
    board_box(mask, board_bottom - MASK, board_bottom, 1)
    metal = csx.AddMetal("coupon_PEC")
    air = csx.AddMaterial("plane_clearance", epsilon=1)
    coax_fill = csx.AddMaterial("coax_PTFE", epsilon=COAX_ER)

    # L2/L7 ground, L5 power proxy, and back ground. L3/L4/L6 signal
    # layers have no local traces in this coupon. Keep the PTH clear on each plane.
    for index in (1, 4, 6, 7):
        top, bottom = copper[index]
        board_box(metal, bottom, top, 5)
        if index == 7:
            cylinder(air, 0., 0., bottom, top, ANTIPAD_RADIUS, 6)
        else:
            dk = dielectric[index - 1][2]
            kappa = 2 * math.pi * ((F_MIN + F_MAX) / 2) * epsilon_0 * dk * LOSS_TAN
            resin = csx.AddMaterial(f"plane_antipad_{index}", epsilon=dk, kappa=kappa)
            cylinder(resin, 0., 0., bottom, top, ANTIPAD_RADIUS, 6)
            if index == 4:
                l5_clearance = resin
    # Rectangular pad dimensions and pin locations follow the reference footprint.
    for top, bottom in (copper[0], copper[-1]):
        box(metal, -PAD_HALF, PAD_HALF, -PAD_HALF, PAD_HALF, bottom, top, 10)
    cylinder(air, 0., 0., board_bottom - MASK, board_bottom, COAX_SHELL, 4)
    cylinder(air, 0., 0., 0., MASK, ANTIPAD_RADIUS, 4)
    cylinder(metal, 0., 0., board_bottom, 0., PIN_RADIUS, 10)
    l5_top, l5_bottom = copper[4]
    for x in (-GROUND_PIN_OFFSET, GROUND_PIN_OFFSET):
        for y in (-GROUND_PIN_OFFSET, GROUND_PIN_OFFSET):
            cylinder(metal, x, y, board_bottom, 0., PIN_RADIUS, 10)
            cylinder(l5_clearance, x, y, l5_bottom, l5_top, PIN_RADIUS + .25, 6)
            for top, bottom in (copper[0], copper[-1]):
                cylinder(metal, x, y, bottom, top, GROUND_PAD_RADIUS, 10)

    # The GCPW widens into the land. The two ground polygons follow the taper
    # while the circular opening clears the pad corners.
    half = WIDTH / 2
    slot = half + GAP
    metal.AddLinPoly([[PAD_HALF, TRACE_START, TRACE_START, PAD_HALF],
                      [-PAD_HALF, -half, half, PAD_HALF]], "z", -COPPER, COPPER, priority=10)
    box(metal, TRACE_START, BOARD_END, -half, half, -COPPER, 0., 10)
    for sign in (-1, 1):
        metal.AddLinPoly([[BOARD_START, PAD_HALF, TRACE_START, BOARD_END, BOARD_END, BOARD_START],
                          [sign*y for y in (PAD_HALF + GAP, PAD_HALF + GAP, slot, slot,
                                            BOARD_HALF, BOARD_HALF)]],
                         "z", -COPPER, COPPER, priority=5)
    box(metal, BOARD_START, -ANTIPAD_RADIUS, -(PAD_HALF + GAP), PAD_HALF + GAP, -COPPER, 0., 5)
    cylinder(air, 0., 0., -COPPER, 0., ANTIPAD_RADIUS, 6)
    for x in VIA_X:
        for y in (-VIA_Y, VIA_Y):
            metal.AddCylindricalShell([x, y, board_bottom], [x, y, 0.], .1125, .025, priority=10)
            for top, bottom in (copper[0], copper[1], copper[6], copper[-1]):
                cylinder(metal, x, y, bottom, top, VIA_PAD / 2, 10)
            # Plane opening has lower priority than the plated barrel.
            cylinder(l5_clearance, x, y, l5_bottom, l5_top, VIA_PAD / 2 + .075, 6)

    # Coax and pad resolution, then locally resolve the uniform trace/gap and
    # small via fence. Smooth out to the air box instead of meshing air at trace pitch.
    pad_grid = np.linspace(-3.75, 3.75, 151)
    via_lines = [x + offset for x in VIA_X for offset in (-.20, -.10, 0., .10, .20)]
    mesh.AddLine("x", [BOX_MIN[0], BOARD_START, *pad_grid, *via_lines[5:], 12., BOARD_END])
    y_lines = [y for y in pad_grid if abs(y) >= .75]
    mesh.AddLine("y", [BOX_MIN[1], -BOARD_HALF, *y_lines, -.73, -.63, -.53, -.43, -.33,
                       -.21, -.135, -.06, 0., .06, .135, .21, .33, .43, .53, .63, .73,
                       BOARD_HALF, BOX_MAX[1]])
    z_lines = sorted({z for pair in copper for z in pair} |
                     {MASK, board_bottom - MASK, ground_z + .065 / 2})
    mesh.AddLine("z", [BOX_MIN[2], -8., -6., -4., *z_lines, 1., 3., BOX_MAX[2]])
    mesh.SmoothMeshLines("all", .55, ratio=1.4)
    ports = (
        fdtd.AddCoaxialPort(1, metal, coax_fill, [0., 0., BOX_MIN[2]], [0., 0., board_bottom],
                            "z", PIN_RADIUS, COAX_B, COAX_SHELL, excite=int(source_port == 0),
                            FeedShift=2., MeasPlaneShift=4., priority=12),
        fdtd.AddMSLPort(2, metal, [BOARD_END, -half, 0.], [8., half, ground_z], "x", "z",
                       excite=int(source_port == 1), FeedShift=3., MeasPlaneShift=5., priority=10),
    )
    freq = np.linspace(F_MIN, F_MAX, POINTS)
    fdtd.Run(str(work), verbose=1)
    column = []
    for index, port in enumerate(ports):
        # First extract port two's differential transmission-line characteristic
        # impedance. The second calculation uses 50 ohms for both S-reference planes.
        if index == 1:
            port.CalcPort(str(work), freq)
            z0 = port.Z_ref.copy().real
        port.CalcPort(str(work), freq, ref_impedance=REFERENCE_OHM)
        column.append(port.uf_ref)
    incident = ports[source_port].uf_inc
    if not np.all(np.isfinite(incident)) or np.min(np.abs(incident)) <= np.max(np.abs(incident)) * 1e-6:
        raise ValueError("Port excitation is absent or below the usable floor across the band")
    return np.column_stack(column) / incident[:, None], z0


def write_results(output, pcb, clearance):
    import numpy as np
    import skrf

    with TemporaryDirectory(prefix="openems-gcpw-") as temp:
        forward, _ = simulate(Path(temp) / "coax_drive", 0)
        reverse, z0 = simulate(Path(temp) / "gcpw_drive", 1)
    network = skrf.Network(f=np.linspace(F_MIN, F_MAX, POINTS), f_unit="hz",
                           s=np.stack((forward, reverse), axis=-1), z0=REFERENCE_OHM)
    if not np.all(np.isfinite(network.s)) or not np.all(np.isfinite(z0)) or np.min(z0) <= 0:
        raise ValueError("Invalid field-derived S-parameters or characteristic impedance")
    # Keep the verifier input exactly in the SmaLaunch shape. The sidecar carries
    # the band, Z0 extrema and provenance that the Rust type cannot represent.
    launch = dict(trace_width_mm=WIDTH, gap_mm=GAP, s11_db=float(np.max(network.s_db[:, 0, 0])),
                  z0_ohm=float(np.median(z0)), insertion_loss_db=float(np.max(-network.s_db[:, 1, 0])),
                  cutout_clearance_mm=clearance)
    details = dict(freq_min_hz=F_MIN, freq_max_hz=F_MAX, frequency_samples=POINTS,
                   s_ref_ohm=REFERENCE_OHM, z0_min_ohm=float(np.min(z0)), z0_max_ohm=float(np.max(z0)),
                   z0_nom_ohm=launch["z0_ohm"],
                   provenance=dict(model=GEOMETRY_ASSUMPTIONS,
                                   model_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                   stackup_pcb_sha256=hashlib.sha256(pcb.read_bytes()).hexdigest()))
    result_bytes = (json.dumps(launch, allow_nan=False, indent=2) + "\n").encode()
    details["provenance"]["sma_launch_sha256"] = hashlib.sha256(result_bytes).hexdigest()
    output.mkdir(parents=True, exist_ok=True)
    (output / "rf-gcpw-openems-details.json").write_text(json.dumps(details, allow_nan=False, indent=2) + "\n")
    (output / "rf-gcpw-openems.json").write_bytes(result_bytes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--pcb", type=Path,
                        default=Path(__file__).resolve().parent.parent.parent / "kicad/openphone-v1-phase4a.kicad_pcb")
    parser.add_argument("--output", type=Path, default=Path.cwd())
    args = parser.parse_args()
    if not args.pcb.is_file():
        parser.error("--pcb must name the frozen KiCad stackup source")
    clearance = geometry(args.pcb)
    if args.dry_run:
        print(f"PASS GCPW geometry: 8L 1+N+1, 1.60 mm, {clearance:.3f} mm antipad clearance, 0.7–6.0 GHz")
        return
    write_results(args.output, args.pcb, clearance)


if __name__ == "__main__":
    main()
