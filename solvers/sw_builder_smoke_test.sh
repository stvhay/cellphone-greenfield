#!/usr/bin/env bash
# Headless functional smoke test for cellphone-sw-builder:v0.1.0 (works as non-root with HOME=/tmp).
set -euo pipefail

TMP="$(mktemp -d /tmp/cg-swbuild-smoke.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
export HOME="${HOME:-$TMP}"
export CCACHE_DIR="$TMP/ccache"
export XDG_CACHE_HOME="$TMP/cache"
export XDG_CONFIG_HOME="$TMP/config"
mkdir -p "$CCACHE_DIR" "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME"

echo "=== cellphone-sw-builder headless smoke test ($(uname -m), uid=$(id -u)) ==="

# 1. Core CLI tools & versions
WEST_VER="$(west --version 2>&1 | head -n 1)"
echo "[PASS] west: ${WEST_VER}"

ARM_GCC_VER="$(arm-zephyr-eabi-gcc --version 2>&1 | head -n 1)"
echo "[PASS] arm-zephyr-eabi-gcc: ${ARM_GCC_VER}"

VERITY_VER="$(veritysetup --version 2>&1 | head -n 1)"
echo "[PASS] veritysetup: ${VERITY_VER}"

CRYPT_VER="$(cryptsetup --version 2>&1 | head -n 1)"
echo "[PASS] cryptsetup: ${CRYPT_VER}"

MKIMAGE_VER="$(mkimage -V 2>&1 | head -n 1)"
echo "[PASS] mkimage: ${MKIMAGE_VER}"

if command -v fit_check_sign >/dev/null 2>&1; then
  echo "[PASS] fit_check_sign: present"
else
  echo "[INFO] fit_check_sign: not packaged in Ubuntu 24.04 u-boot-tools (mkimage/dumpimage present)"
fi

DTC_VER="$(dtc --version 2>&1 | head -n 1)"
cat > "$TMP/test.dts" <<'EOF'
/dts-v1/;
/ {
    compatible = "openphone,sw-builder-smoke";
    model = "SW Builder Smoke";
};
EOF
dtc -I dts -O dtb -o "$TMP/test.dtb" "$TMP/test.dts" >/dev/null 2>&1
test -s "$TMP/test.dtb"
echo "[PASS] dtc: ${DTC_VER} (.dts -> .dtb)"

AARCH64_GCC_VER="$(aarch64-linux-gnu-gcc --version 2>&1 | head -n 1)"
echo "[PASS] aarch64-linux-gnu-gcc: ${AARCH64_GCC_VER}"

QEMU_VER="$(qemu-system-aarch64 --version 2>&1 | head -n 1)"
echo "[PASS] qemu-system-aarch64: ${QEMU_VER}"

# 2. Storage, boot-image, and kernel/userspace utilities
for tool in mkfs.ext4 mkfs.vfat sgdisk mksquashfs cpio depmod mcopy parted busybox; do
  command -v "$tool" >/dev/null 2>&1 || { echo "[FAIL] missing tool: ${tool}" >&2; exit 1; }
done
echo "[PASS] image/kernel utilities: mkfs.ext4, mkfs.vfat, sgdisk, mksquashfs, cpio, depmod, mcopy, parted, busybox"

# 3. ALSA UCM tool
ALSAUCM_VER="$(alsaucm --version 2>&1 | head -n 1 || alsaucm --help 2>&1 | head -n 1)"
test -n "$ALSAUCM_VER"
echo "[PASS] alsaucm: ${ALSAUCM_VER}"

# 4. Headless GTK4 + libadwaita via xvfb-run + pytest
PYTEST_VER="$(pytest --version 2>&1 | head -n 1)"
echo "[PASS] pytest: ${PYTEST_VER}"

GTK_ADW_VER="$(xvfb-run -a python3 -c '
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw
print(f"Gtk {Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}, Adw {Adw.get_major_version()}.{Adw.get_minor_version()}.{Adw.get_micro_version()}")
')"
echo "[PASS] xvfb-run + PyGObject: ${GTK_ADW_VER}"

# 5. Zephyr v4.2.0 tree, SDK, hal_stm32 module, and live nucleo_u575zi_q build
test -n "${ZEPHYR_BASE:-}" && test -f "${ZEPHYR_BASE}/VERSION"
test -n "${ZEPHYR_SDK_INSTALL_DIR:-}" && test -f "${ZEPHYR_SDK_INSTALL_DIR}/sdk_version"
test -d "${ZEPHYR_BASE}/../modules/hal/stm32"
test -d "${ZEPHYR_BASE}/../modules/hal/cmsis"
test -d "${ZEPHYR_BASE}/../modules/hal/cmsis_6"

ZEPHYR_VER="$(tr '\n' ' ' < "${ZEPHYR_BASE}/VERSION" | sed 's/ *$//')"
SDK_VER="$(tr -d '\r\n' < "${ZEPHYR_SDK_INSTALL_DIR}/sdk_version")"
echo "[PASS] Zephyr VERSION: ${ZEPHYR_VER}; SDK: ${SDK_VER}"

# Build Zephyr samples/hello_world for nucleo_u575zi_q into /tmp (no extra flags) to confirm
# zero missing modules and seamless non-root execution under HOME=/tmp.
(
  cd "$TMP"
  west build -p always -b nucleo_u575zi_q -d "$TMP/zephyr-hello" "${ZEPHYR_BASE}/samples/hello_world" > "$TMP/west-build.log" 2>&1 \
    || { tail -n 80 "$TMP/west-build.log" >&2; exit 1; }
)
test -s "$TMP/zephyr-hello/zephyr/zephyr.elf"
ELF_SIZE="$(wc -c < "$TMP/zephyr-hello/zephyr/zephyr.elf" | tr -d ' ')"
echo "[PASS] west build -b nucleo_u575zi_q samples/hello_world (zephyr.elf=${ELF_SIZE} bytes)"

echo "=== ALL SW BUILDER SMOKE CHECKS PASSED ==="
