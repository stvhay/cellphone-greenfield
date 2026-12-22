#!/bin/sh
# Initramfs hook for OpenPhone v1 (postmarketOS Alpine/musl):
#   1. Activate read-only dm-verity rootfs (root_a or root_b on U23).
#   2. Unseal LUKS2 userdata partition using TROPIC01 hardware secret + user PIN/passphrase.
#
# Reference: SOFTWARE.md sections 2-3 & userdata-luks2-policy.json.
# Note: Pre-fab skeleton; real U2 TROPIC01 SPI driver binding activates on Phase 5 hardware.

set -eu

VERITY_MAPPER="openphone-root"
USERDATA_MAPPER="openphone-userdata"
TROPIC01_DEV="${OPENPHONE_TROPIC01_DEV:-/dev/tropic0}"

log_info() {
	echo "[openphone-initfs] $*"
}

log_err() {
	echo "[openphone-initfs] ERROR: $*" >&2
}

read_cmdline_param() {
	key="$1"
	for token in $(cat /proc/cmdline 2>/dev/null || true); do
		case "$token" in
			"${key}="*)
				echo "${token#*=}"
				return 0
				;;
		esac
	done
	return 1
}

# Step 1: Verify and open read-only dm-verity root partition.
setup_dm_verity_root() {
	root_dev="$(read_cmdline_param openphone.root_dev || true)"
	verity_dev="$(read_cmdline_param openphone.verity_dev || true)"
	root_hash="$(read_cmdline_param openphone.verity_root_hash || true)"

	if [ -z "$root_dev" ] || [ -z "$verity_dev" ] || [ -z "$root_hash" ]; then
		log_err "missing openphone.root_dev / openphone.verity_dev / openphone.verity_root_hash on cmdline"
		return 1
	fi

	if ! command -v veritysetup >/dev/null 2>&1; then
		log_err "veritysetup not found in initramfs"
		return 1
	fi

	log_info "opening read-only dm-verity mapper '$VERITY_MAPPER' on $root_dev"
	veritysetup open \
		--readonly \
		--panic-on-corruption \
		"$root_dev" "$VERITY_MAPPER" "$verity_dev" "$root_hash"
	log_info "dm-verity root verified and mapped at /dev/mapper/$VERITY_MAPPER"
}

# Step 2: Unseal LUKS2 userdata using TROPIC01 hardware-bound key + interactive user PIN.
unseal_luks2_userdata() {
	userdata_dev="$(read_cmdline_param openphone.userdata_dev || true)"
	if [ -z "$userdata_dev" ]; then
		log_info "openphone.userdata_dev not set; skipping userdata unseal"
		return 0
	fi

	if ! command -v cryptsetup >/dev/null 2>&1; then
		log_err "cryptsetup not found in initramfs"
		return 1
	fi

	if [ -e "$TROPIC01_DEV" ]; then
		log_info "combining TROPIC01 hardware secret ($TROPIC01_DEV) with user PIN/passphrase"
		# On real hardware (Phase 5), openphone-tropic-unseal derives the keyfile from
		# TROPIC01 + user PIN and pipes it straight into cryptsetup --key-file=- (never stored on disk).
		if command -v openphone-tropic-unseal >/dev/null 2>&1; then
			openphone-tropic-unseal --device "$TROPIC01_DEV" --prompt-pin | \
				cryptsetup open --type luks2 --key-file=- "$userdata_dev" "$USERDATA_MAPPER"
		else
			log_info "openphone-tropic-unseal helper absent; falling back to interactive recovery passphrase"
			cryptsetup open --type luks2 "$userdata_dev" "$USERDATA_MAPPER"
		fi
	else
		log_info "TROPIC01 device $TROPIC01_DEV absent (pre-fab/recovery); prompting for break-glass passphrase"
		cryptsetup open --type luks2 "$userdata_dev" "$USERDATA_MAPPER"
	fi
	log_info "LUKS2 userdata unsealed at /dev/mapper/$USERDATA_MAPPER"
}

main() {
	setup_dm_verity_root
	unseal_luks2_userdata
}

if [ "${OPENPHONE_HOOK_SOURCE_ONLY:-0}" != "1" ]; then
	main "$@"
fi
