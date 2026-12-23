#!/usr/bin/env python3
"""FU-011 50-ohm SMA-to-GCPW coupon, using the ADR 0008 HDI stack."""
import argparse
import hashlib
import json
import math
import os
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
HALF, SLOT_EDGE = WIDTH / 2, WIDTH / 2 + GAP
PIN_RADIUS = .70
TOP_PAD_RADIUS, BOTTOM_PAD_RADIUS = .95, .90
GROUND_PIN_OFFSET, GROUND_PAD_RADIUS = 2.55, 1.10
ANTIPAD_RADIUS = 2.42
L1_RELIEF_RADIUS = 1.50
MIN_CLEARANCE = .075
TAPER_ROOT_X, TAPER_ROOT_HALF = .82, .42
MATCH_START, MATCH_STOP, MATCH_HALF = 1.17, 2.15, .27
TRACE_START, BOARD_END = 2.65, 16.
VIA_DRILL, VIA_PAD = .20, .40
VIA_WALL = .025
VIA_BARREL_RADIUS = (VIA_DRILL + VIA_WALL) / 2
VIA_Y, VIA_PITCH = .53, .75
BOARD_START, BOARD_HALF = -5.5, 5.
BOX_MIN = (-8., -8., -10.)
BOX_MAX = (BOARD_END, 8., 5.)
PML_CELLS = 8
PML = f"PML_{PML_CELLS}"
BOUNDARIES = (PML, "MUR", PML, PML, "MUR", PML)
FEED_SHIFT, MEAS_SHIFT = 2., 4.
GCPW_PORT_STOP = 8.
MAX_TIMESTEPS, END_CRITERIA = 120_000, 1e-4
F_MIN, F_MAX, POINTS = 700_000_000, 6_000_000_000, 531
REFERENCE_OHM = 50.
COAX_ER = 2.1
COAX_B = PIN_RADIUS * math.exp(REFERENCE_OHM * math.sqrt(COAX_ER) / 60)
COAX_SHELL = COAX_B + .30
# End the stitching before the port so its feed and probes see a uniform lead.
VIA_X = tuple(3.5 + i * VIA_PITCH for i in range(6))
GEOMETRY_ASSUMPTIONS = (
    "ADR 0008 and frozen KiCad nominal stack. Idealized BWSMA-KWE-Z001 coax and through-hole pins. "
    f"Signal land radii {TOP_PAD_RADIUS:.2f} mm on L1 and {BOTTOM_PAD_RADIUS:.2f} mm on L8, "
    f"with excess L8 copper removed and no internal signal lands. Radius {ANTIPAD_RADIUS:.2f} mm "
    f"on the L2/L5/L7/L8 antipads and {L1_RELIEF_RADIUS:.2f} mm on the L1 coplanar relief. "
    f"The L1 taper starts at x={TAPER_ROOT_X:.2f} mm at {2 * TAPER_ROOT_HALF:.2f} mm wide, "
    f"holds {2 * MATCH_HALF:.2f} mm width from x={MATCH_START:.2f} to {MATCH_STOP:.2f} mm, "
    f"then narrows to {WIDTH:.3f} mm at x={TRACE_START:.2f} mm. The slots track the transition "
    f"at a transverse {GAP:.3f} mm gap outside the L1 relief. "
    "The final J10/J11 footprint and plane cutouts must match the coupon. "
    "Zero-thickness planar PEC foils, lossy FR4 at nominal dielectric thicknesses, solder masks omitted."
)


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
    ground_pin_inner = math.hypot(GROUND_PIN_OFFSET, GROUND_PIN_OFFSET) - GROUND_PAD_RADIUS
    top_launch_radius = max(TOP_PAD_RADIUS, math.hypot(MATCH_START, MATCH_HALF))
    slot_slope = (MATCH_HALF - HALF) / (TRACE_START - MATCH_STOP)
    clearance = min(L1_RELIEF_RADIUS - top_launch_radius,
                    ANTIPAD_RADIUS - max(top_launch_radius, BOTTOM_PAD_RADIUS),
                    ground_pin_inner - ANTIPAD_RADIUS, GAP / math.hypot(1, slot_slope))
    checks = {
        "frozen stack parity": (coppers == (COPPER,) * 8 and masks == (MASK,) * 2 and
                                dielectrics == tuple((*layer, LOSS_TAN) for layer in DIELECTRICS)),
        "1.60 mm finished thickness": math.isclose(-copper[-1][1] + 2 * MASK, 1.6),
        "DRC trace/space": min(WIDTH, GAP, clearance) >= MIN_CLEARANCE,
        "annular lands": TOP_PAD_RADIUS >= PIN_RADIUS + .25 and BOTTOM_PAD_RADIUS >= PIN_RADIUS + .20,
        "launch/taper": (math.hypot(TAPER_ROOT_X, TAPER_ROOT_HALF) <= TOP_PAD_RADIUS
                         and HALF < MATCH_HALF < TAPER_ROOT_HALF
                         and 0 < TAPER_ROOT_X < TOP_PAD_RADIUS < MATCH_START < MATCH_STOP < TRACE_START
                         and L1_RELIEF_RADIUS <= ANTIPAD_RADIUS
                         and math.hypot(MATCH_STOP, MATCH_HALF) < ANTIPAD_RADIUS
                         and max(TRACE_START, ANTIPAD_RADIUS) < VIA_X[0] < VIA_X[-1]
                         and VIA_X[-1] + VIA_PAD / 2 < GCPW_PORT_STOP < BOARD_END),
        "ground pins and shell": (COAX_B <= ANTIPAD_RADIUS <= ground_pin_inner - MIN_CLEARANCE
                                  and ground_pin_inner < COAX_SHELL),
        "coax and board fit": (GROUND_PIN_OFFSET + GROUND_PAD_RADIUS < min(-BOARD_START, BOARD_HALF)
                               and BOX_MIN[2] < copper[-1][1] - 5),
        "via annulus and slot": (VIA_DRILL == .20 and VIA_PAD == .40 and
                                VIA_Y - VIA_PAD / 2 - SLOT_EDGE >= MIN_CLEARANCE
                                and VIA_PITCH - VIA_PAD >= MIN_CLEARANCE),
        "frequency grid": (F_MIN, F_MAX, POINTS) == (700_000_000, 6_000_000_000, 531),
    }
    failures = [name for name, ok in checks.items() if not ok]
    if failures:
        raise ValueError("Invalid coupon geometry: " + ", ".join(failures))
    return clearance


def sheet_elevations():
    """Collapse the foils while keeping the nominal dielectric intervals."""
    z = [0.]
    for thickness, _ in DIELECTRICS:
        z.append(round(z[-1] - thickness, 6))
    return z


def mesh_lines(z):
    """Use the same graded grid for offline checks and the live Yee mesh."""
    def span(start, stop, cells):
        return [start + i * (stop - start) / cells for i in range(cells + 1)]

    # Keep the graded launch mesh fixed across geometry sweeps. Place x lines
    # through the stitching barrel walls and leave the port lead uniform.
    via_x = [line for x in VIA_X for line in
             (x - VIA_BARREL_RADIUS, x + VIA_BARREL_RADIUS, x + VIA_PITCH / 2)]
    x = [*span(BOX_MIN[0], BOARD_START, PML_CELLS), *span(BOARD_START, -3., 9),
         *span(-3., -1.15, 9), *span(-1.15, -PIN_RADIUS, 2),
         *span(-PIN_RADIUS, PIN_RADIUS, 8), *span(PIN_RADIUS, 1.15, 2),
         *span(1.15, 1.70, 3), *span(1.70, 3., 7),
         3.18, *via_x, GCPW_PORT_STOP, 8.30, 8.65,
         *span(9., BOARD_END, 14)]

    # Straddle the strip and ground edges with fine cells, placing the edge
    # off-center to resolve the fringing field. The y grid also hits the via axis.
    y_positive = [.0175, .0525, .095, .140, .185, .230, .282, .347, .43,
                  VIA_Y, VIA_Y + VIA_BARREL_RADIUS, .78, .94,
                  *span(1.12, 3., 9), *span(3., BOARD_HALF, 7),
                  *span(BOARD_HALF, BOX_MAX[1], PML_CELLS + 1)]
    y = [-value for value in reversed(y_positive)] + y_positive

    # Use 0.5 mm in the uniform coax, then grade up to the stack. Keep two
    # cells across L1–L2 and the exact z line for every foil.
    axial = [*span(BOX_MIN[2], -2.5, 15), -2.10, -1.81, -1.61, -1.47, -1.37,
             *z, z[0] - .0325, z[1] - .045, z[1] - .105, z[2] - .087,
             z[3] - .190, z[4] - .128, z[5] - .0875]
    # Local refinement above the signal avoids a step from 0.0325 mm to air pitch.
    axial += [.045, .108, .195, .315, .48, .71, 1.03,
              *span(1.45, BOX_MAX[2], PML_CELLS)]
    return tuple(tuple(sorted({round(line, 9) for line in axis})) for axis in (x, y, axial))


def check_mesh(lines, z):
    steps = [tuple(right - left for left, right in zip(axis, axis[1:])) for axis in lines]
    # openEMS counts the outer grid lines in its reported FDTD dimensions.
    dims = tuple(map(len, lines))
    total_cells = math.prod(dims)
    min_dz = min(steps[2])
    if total_cells > 450_000 or min_dz < .030:
        raise ValueError(f"Invalid coupon mesh: {total_cells} cells, min_dz_mm={min_dz:.4f}")
    for widths, max_cell, ratio in zip(steps, (.8, .8, 1.), (1.45, 1.45, 1.5)):
        if max(widths) > max_cell + 1e-8 or any(
            max(a, b) > ratio * min(a, b) + 1e-8 for a, b in zip(widths, widths[1:])
        ):
            raise ValueError("Invalid coupon mesh grading")

    x, y, axial = lines
    if not (x[PML_CELLS] < -COAX_SHELL and y[PML_CELLS] < -COAX_SHELL
            and y[-1 - PML_CELLS] > COAX_SHELL and axial[-1 - PML_CELLS] > z[0]):
        raise ValueError("Transverse PML overlaps a port cross-section")

    # Both ports place three voltage probes on consecutive grid lines, with
    # current probes centered between them. Check the full probe span.
    for axis, start, stop, direction in ((0, BOARD_END, GCPW_PORT_STOP, -1),
                                         (2, BOX_MIN[2], z[-1], 1)):
        grid = lines[axis]
        feed = start + direction * FEED_SHIFT
        meas = grid.index(start + direction * MEAS_SHIFT)
        if BOUNDARIES[2 * axis + (direction < 0)] != "MUR" or feed not in grid:
            raise ValueError("Port feed must be on the grid inside its MUR termination")
        probes = sorted(direction * (pos - start) for pos in grid[meas - 1:meas + 2])
        if not 0 < FEED_SHIFT < probes[0] < probes[-1] < direction * (stop - start):
            raise ValueError("Port feed and probes must be inside the uniform lead")
        if not math.isclose(probes[1] - probes[0], probes[2] - probes[1]):
            raise ValueError("Port probes must have symmetric spacing")
    return (*dims, total_cells), min_dz


def simulate(work, source_port, z, lines):
    import numpy as np
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS
    from scipy.constants import epsilon_0

    csx = ContinuousStructure()
    fdtd = openEMS(NrTS=MAX_TIMESTEPS, EndCriteria=END_CRITERIA)
    fdtd.SetCSX(csx)
    # A sine-modulated pulse avoids leaving static charge on the PEC sheets.
    fdtd.SetGaussExcite((F_MIN + F_MAX) / 2, (F_MAX - F_MIN) / 2 + 400e6, dc_free=True)
    fdtd.SetBoundaryCond(list(BOUNDARIES))
    mesh = csx.GetGrid()
    mesh.SetDeltaUnit(1e-3)
    board_bottom = z[-1]
    for name, axis in zip("xyz", lines):
        mesh.AddLine(name, axis)

    def box(prop, x0, x1, y0, y1, z0, z1, priority):
        prop.AddBox([x0, y0, z0], [x1, y1, z1], priority=priority)

    def board_box(prop, z0, z1, priority):
        box(prop, BOARD_START, BOARD_END, -BOARD_HALF, BOARD_HALF, z0, z1, priority)

    def cylinder(prop, x, y, z0, z1, radius, priority):
        prop.AddCylinder([x, y, z0], [x, y, z1], radius, priority=priority)

    circle = np.linspace(0., 2 * np.pi, 64, endpoint=False)

    def disk(prop, x, y, height, radius, priority):
        prop.AddLinPoly([x + radius * np.cos(circle), y + radius * np.sin(circle)],
                        "z", height, 0., priority=priority)

    def launch_polygon(prop, xs, half_widths, priority):
        prop.AddLinPoly([(*xs, *reversed(xs)),
                         (*(-value for value in half_widths), *reversed(half_widths))],
                        "z", z[0], 0., priority=priority)

    # Conductivity represents the specified loss tangent at band center.
    laminates = []
    for i, (_, dk) in enumerate(DIELECTRICS):
        kappa = 2 * math.pi * ((F_MIN + F_MAX) / 2) * epsilon_0 * dk * LOSS_TAN
        laminate = csx.AddMaterial(f"FR4_{i + 1}", epsilon=dk, kappa=kappa)
        board_box(laminate, z[i + 1], z[i], 1)
        laminates.append(laminate)
    metal = csx.AddMetal("coupon_PEC")
    air = csx.AddMaterial("plane_clearance", epsilon=1)
    coax_fill = csx.AddMaterial("coax_PTFE", epsilon=COAX_ER)
    # Keep PTFE below the planar pad/plane priorities at the common termination.
    coax_fill.AddCylindricalShell([0., 0., BOX_MIN[2]], [0., 0., board_bottom],
                                  (PIN_RADIUS + COAX_B) / 2, COAX_B - PIN_RADIUS, priority=4)

    # L2/L7 ground, L5 power proxy, and back ground. L3/L4/L6 signal
    # layers have no local traces in this coupon. Keep the PTH clear on each plane
    # and keep the L8 ground out of the coax aperture.
    for index in (1, 4, 6, 7):
        board_box(metal, z[index], z[index], 5)
        disk(air if index == 7 else laminates[index - 1], 0., 0., z[index], ANTIPAD_RADIUS, 6)
    # Keep annular solder lands at the two exterior surfaces only.
    disk(metal, 0., 0., z[0], TOP_PAD_RADIUS, 10)
    disk(metal, 0., 0., board_bottom, BOTTOM_PAD_RADIUS, 10)
    cylinder(metal, 0., 0., board_bottom, 0., PIN_RADIUS, 10)
    for x in (-GROUND_PIN_OFFSET, GROUND_PIN_OFFSET):
        for y in (-GROUND_PIN_OFFSET, GROUND_PIN_OFFSET):
            cylinder(metal, x, y, board_bottom, 0., PIN_RADIUS, 5)
            disk(laminates[3], x, y, z[4], PIN_RADIUS + .25, 6)
            disk(metal, x, y, z[0], GROUND_PAD_RADIUS, 5)

    # The wider section reduces the impedance of the coplanar line over the
    # L2 void. Taper back to the uniform GCPW as the L2 reference resumes.
    launch_polygon(metal, (TAPER_ROOT_X, MATCH_START, MATCH_STOP, TRACE_START, GCPW_PORT_STOP),
                   (TAPER_ROOT_HALF, MATCH_HALF, MATCH_HALF, HALF, HALF), 10)
    board_box(metal, z[0], z[0], 5)
    launch_polygon(air, (0., MATCH_START, MATCH_STOP, TRACE_START, BOARD_END),
                   (MATCH_HALF + GAP, MATCH_HALF + GAP, MATCH_HALF + GAP, SLOT_EDGE, SLOT_EDGE), 6)
    disk(air, 0., 0., z[0], L1_RELIEF_RADIUS, 6)
    for x in VIA_X:
        for y in (-VIA_Y, VIA_Y):
            # The annular lands are within the coplanar and plane ground sheets.
            metal.AddCylindricalShell([x, y, board_bottom], [x, y, 0.],
                                     VIA_BARREL_RADIUS, VIA_WALL, priority=5)
            disk(laminates[3], x, y, z[4], VIA_PAD / 2 + .075, 6)
    ports = (
        fdtd.AddCoaxialPort(1, metal, None, [0., 0., BOX_MIN[2]], [0., 0., board_bottom],
                            "z", PIN_RADIUS, COAX_B, COAX_SHELL, excite=int(source_port == 0),
                            FeedShift=FEED_SHIFT, MeasPlaneShift=MEAS_SHIFT, priority=12),
        fdtd.AddMSLPort(2, metal, [BOARD_END, -HALF, z[0]], [GCPW_PORT_STOP, HALF, z[1]], "x", "z",
                       excite=int(source_port == 1), FeedShift=FEED_SHIFT,
                       MeasPlaneShift=MEAS_SHIFT, priority=10),
    )
    freq = np.linspace(F_MIN, F_MAX, POINTS)
    cwd = Path.cwd()
    try:
        status = fdtd.Run(str(work), verbose=1, dump_statistics=True, exact_endcriteria=True)
    finally:
        # The Python binding changes the process working directory to work.
        os.chdir(cwd)
    if status:
        raise ValueError(f"openEMS setup failed for port {source_port + 1}: {status}")
    stats = (work / "openEMS_stats.txt").read_text().splitlines()
    iterations = int(stats[2].split()[0])
    if iterations >= MAX_TIMESTEPS:
        raise ValueError(f"openEMS port {source_port + 1} reached the timestep cap")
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


def write_results(output, pcb, clearance, z, lines):
    import numpy as np
    import skrf

    with TemporaryDirectory(prefix="openems-gcpw-") as temp:
        forward, _ = simulate(Path(temp) / "coax_drive", 0, z, lines)
        reverse, z0 = simulate(Path(temp) / "gcpw_drive", 1, z, lines)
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
    z = sheet_elevations()
    lines = mesh_lines(z)
    dims, min_dz = check_mesh(lines, z)
    if args.dry_run:
        print(f"PASS GCPW geometry: 8L 1+N+1, 1.60 mm, {clearance:.3f} mm antipad clearance, 0.7–6.0 GHz")
        print(f"PASS GCPW mesh: (Nx, Ny, Nz, total_cells) = {dims}, min_dz_mm = {min_dz:.4f}")
        return
    write_results(args.output, args.pcb, clearance, z, lines)


if __name__ == "__main__":
    main()
