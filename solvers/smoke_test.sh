#!/usr/bin/env bash
# Headless functional smoke test for all 10 solvers in cellphone-solvers:v0.1.0.
set -euo pipefail

TMP="$(mktemp -d /tmp/cg-smoke.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

echo "=== cellphone-solvers headless smoke test ($(uname -m)) ==="

# 1. openEMS + CSXCAD Python bindings + minimal 3D FDTD run
openEMS --version 2>&1 | head -n 1 || true
python3 - <<'PY'
import os, tempfile, numpy as np
import CSXCAD
from openEMS import openEMS
from openEMS.physical_constants import C0

d = tempfile.mkdtemp(prefix="oems_")
FDTD = openEMS(NrTS=20, EndCriteria=1e-2)
CSX = CSXCAD.ContinuousStructure()
FDTD.SetCSX(CSX)
FDTD.SetGaussExcite(1e9, 5e8)
mesh = CSX.GetGrid()
mesh.SetLines("x", np.linspace(-10, 10, 5))
mesh.SetLines("y", np.linspace(-10, 10, 5))
mesh.SetLines("z", np.linspace(-10, 10, 5))
mesh.SetDeltaUnit(1e-3)
FDTD.SetBoundaryCond(["PEC", "PEC", "PEC", "PEC", "PEC", "PEC"])
start, stop = [-5, 0, 0], [5, 0, 0]
FDTD.AddLumpedPort(1, 50, start, stop, "x", 1.0, priority=5)
FDTD.Run(d, cleanup=True, verbose=0)
print("[PASS] openEMS + CSXCAD Python 3D FDTD solve")
PY

# 2. scikit-rf
python3 - <<'PY'
import numpy as np
import skrf as rf
freq = rf.Frequency(1, 2, 11, "GHz")
s = np.zeros((11, 2, 2), dtype=complex)
s[:, 0, 1] = 0.9
s[:, 1, 0] = 0.9
ntw = rf.Network(frequency=freq, s=s, z0=50)
assert abs(ntw.s21.s_mag.mean() - 0.9) < 1e-9
print(f"[PASS] scikit-rf {rf.__version__}")
PY

# 3. ElmerSolver + ElmerGrid minimal steady-state heat solve
ELMER_DIR="$TMP/elmer"
mkdir -p "$ELMER_DIR"
cat > "$ELMER_DIR/box.geo" <<'EOF'
SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 0.01, 0.01, 0.01};
Physical Surface(1) = {1};
Physical Surface(2) = {2};
Physical Volume(1) = {1};
Mesh.CharacteristicLengthMax = 0.01;
EOF
gmsh -3 -format msh2 "$ELMER_DIR/box.geo" -o "$ELMER_DIR/box.msh" >/dev/null 2>&1
echo "[PASS] gmsh $(gmsh --version 2>&1 | head -n 1) (.geo -> .msh2)"

(
  cd "$ELMER_DIR"
  ElmerGrid 14 2 box.msh -autoclean >/dev/null 2>&1
  cat > case.sif <<'EOF'
Header
  CHECK KEYWORDS Warn
  Mesh DB "." "box"
End
Simulation
  Coordinate System = Cartesian 3D
  Simulation Type = Steady state
  Steady State Max Iterations = 1
End
Body 1
  Equation = 1
  Material = 1
End
Equation 1
  Active Solvers(1) = 1
End
Solver 1
  Equation = Heat Equation
  Procedure = "HeatSolve" "HeatSolver"
  Variable = Temperature
  Linear System Solver = Direct
  Linear System Direct Method = Banded
End
Material 1
  Heat Conductivity = 1.0
  Density = 1000.0
End
Boundary Condition 1
  Target Boundaries(1) = 1
  Temperature = 300.0
End
Boundary Condition 2
  Target Boundaries(1) = 2
  Temperature = 310.0
End
EOF
  ElmerSolver case.sif > solver.log 2>&1
  grep -q "ELMER SOLVER FINISHED" solver.log
)
echo "[PASS] ElmerSolver $(ElmerSolver --version 2>&1 | head -n 1) steady-state heat solve"

# 4. CalculiX (ccx) minimal 1-element static solve
CCX_DIR="$TMP/ccx"
mkdir -p "$CCX_DIR"
cat > "$CCX_DIR/one.inp" <<'EOF'
*NODE
1, 0., 0., 0.
2, 1., 0., 0.
3, 1., 1., 0.
4, 0., 1., 0.
5, 0., 0., 1.
6, 1., 0., 1.
7, 1., 1., 1.
8, 0., 1., 1.
*ELEMENT, TYPE=C3D8, ELSET=EALL
1, 1, 2, 3, 4, 5, 6, 7, 8
*MATERIAL, NAME=AL6061
*ELASTIC
69000., 0.33
*SOLID SECTION, ELSET=EALL, MATERIAL=AL6061
*BOUNDARY
1, 1, 3
2, 1, 3
3, 1, 3
4, 1, 3
*STEP
*STATIC
*CLOAD
5, 3, -10.
6, 3, -10.
7, 3, -10.
8, 3, -10.
*NODE PRINT, NSET=EALL
U
*END STEP
EOF
(cd "$CCX_DIR" && ccx one > ccx.log 2>&1 && grep -q "Job finished" ccx.log)
echo "[PASS] CalculiX $(ccx -v 2>&1 | head -n 1)"

# 5. ngspice batch RC transient
cat > "$TMP/rc.cir" <<'EOF'
* Minimal RC transient
V1 in 0 PULSE(0 1 0 1n 1n 1m 2m)
R1 in out 1k
C1 out 0 1u
.tran 10u 1m
.print tran v(out)
.end
EOF
ngspice -b "$TMP/rc.cir" >/dev/null 2>&1
echo "[PASS] ngspice $(ngspice --version 2>&1 | grep -m1 -i ngspice || echo ok)"

# 6. Renode
RENODE_VER="$(renode --version 2>&1 | head -n 1)"
echo "[PASS] Renode ${RENODE_VER}"

# 7. freerouting-cli
FR_OUT="$(freerouting-cli --help 2>&1 | head -n 1 || true)"
test -n "$FR_OUT"
echo "[PASS] freerouting-cli (${FR_OUT})"

# 8. dtc
cat > "$TMP/test.dts" <<'EOF'
/dts-v1/;
/ {
    compatible = "openphone,smoke";
    model = "Smoke Test";
};
EOF
dtc -I dts -O dtb -o "$TMP/test.dtb" "$TMP/test.dts" >/dev/null 2>&1
test -s "$TMP/test.dtb"
echo "[PASS] dtc $(dtc --version 2>&1 | head -n 1)"

# 9. qemu-system-aarch64
QEMU_VER="$(qemu-system-aarch64 --version 2>&1 | head -n 1)"
echo "[PASS] qemu-system-aarch64 ${QEMU_VER}"

echo "=== ALL SMOKE CHECKS PASSED ==="
