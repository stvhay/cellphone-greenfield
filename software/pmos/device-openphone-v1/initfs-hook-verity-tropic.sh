#!/bin/sh
# Initramfs hook for OpenPhone v1 (postmarketOS Alpine/musl):
#   1. Activate read-only dm-verity rootfs (root_a or root_b on U23) using ONLY
#      the signed FIT initramfs-baked /etc/openphone/verity-roots.env (NEVER /proc/cmdline).
#   2. Unseal LUKS2 userdata partition using TROPIC01 hardware secret + user PIN/passphrase,
#      failing closed if /usr/libexec/openphone-tropic-unseal or /dev/tropic0 is absent.
#      Offline 24-word break-glass recovery requires explicit opt-in.
#
# Reference: SOFTWARE.md sections 2-3 & userdata-luks2-policy.json.

VERITY_MAPPER="${OPENPHONE_VERITY_MAPPER:-openphone-root}"
USERDATA_MAPPER="${OPENPHONE_USERDATA_MAPPER:-openphone-userdata}"
TROPIC01_DEV="${OPENPHONE_TROPIC01_DEV:-/dev/tropic0}"
TROPIC_UNSEAL_BIN="${OPENPHONE_TROPIC_UNSEAL_BIN:-/usr/libexec/openphone-tropic-unseal}"
VERITY_ROOTS_FILE="${OPENPHONE_VERITY_ROOTS_FILE:-/etc/openphone/verity-roots.env}"
VERIFIED_ROOT_FILE="${OPENPHONE_VERIFIED_ROOT_FILE:-/run/openphone/verified-root.env}"
PROC_CMDLINE="${OPENPHONE_PROC_CMDLINE:-/proc/cmdline}"
FIT_SLOT_FILE="${OPENPHONE_SLOT_FILE:-/etc/openphone/fit-slot}"
BREAK_GLASS_FLAG_FILE="${OPENPHONE_BREAK_GLASS_FLAG_FILE:-/etc/openphone/break-glass-enabled}"
EC_I2C_ADDR="${OPENPHONE_EC_I2C_ADDR:-0x38}"
EC_GET_BOOT_STATUS_OPCODE="${OPENPHONE_EC_GET_BOOT_STATUS_OPCODE:-0x04}"
I2C_SYSFS_DIR="${OPENPHONE_I2C_SYSFS_DIR:-/sys/bus/i2c/devices}"

log_info() {
	echo "[openphone-initfs] $*"
}

log_err() {
	echo "[openphone-initfs] ERROR: $*" >&2
}

read_cmdline_param() {
	_key="$1"
	if [ ! -r "$PROC_CMDLINE" ]; then
		return 1
	fi
	for _token in $(cat "$PROC_CMDLINE" 2>/dev/null || true); do
		case "$_token" in
			"${_key}="*)
				printf '%s\n' "${_token#*=}"
				return 0
				;;
		esac
	done
	return 1
}

is_valid_sha256_hex() {
	_val="$1"
	if [ "${#_val}" -ne 64 ]; then
		return 1
	fi
	case "$_val" in
		*[!0-9a-fA-F]*) return 1 ;;
		*) return 0 ;;
	esac
}

is_positive_uint() {
	_val="$1"
	case "$_val" in
		''|0*|*[!0-9]*) return 1 ;;
		*) return 0 ;;
	esac
}

parse_hex_byte() {
	_raw="$1"
	case "$_raw" in
		0x[0-9a-fA-F]|0x[0-9a-fA-F][0-9a-fA-F]|0X[0-9a-fA-F]|0X[0-9a-fA-F][0-9a-fA-F])
			printf '%d\n' "$_raw"
			return 0
			;;
		*)
			return 1
			;;
	esac
}

resolve_ec_i2c_bus() {
	if [ -n "${OPENPHONE_EC_I2C_BUS:-}" ]; then
		printf '%s\n' "$OPENPHONE_EC_I2C_BUS"
		return 0
	fi

	_found_of_nodes=0
	_match_count=0
	_matched_bus=""

	for _dev in "$I2C_SYSFS_DIR"/i2c-*; do
		[ -e "$_dev" ] || continue
		_base="${_dev##*/}"
		_dev_matched=0
		for _node in "$_dev/of_node" "$_dev/device/of_node"; do
			if [ -e "$_node" ] || [ -L "$_node" ]; then
				_found_of_nodes=$((_found_of_nodes + 1))
				_is_match=0
				_target="$(readlink "$_node" 2>/dev/null || true)"
				case "$_target" in
					*ap_ec_i2c*|*i2c@feaa0000*)
						_is_match=1
						;;
				esac
				if [ "$_is_match" -eq 0 ] && [ -r "$_node/openphone,bus-id" ]; then
					_bus_id="$(tr -d '\0\r\n' < "$_node/openphone,bus-id" 2>/dev/null || true)"
					if [ "$_bus_id" = "ap_ec_i2c" ]; then
						_is_match=1
					fi
				fi
				if [ "$_is_match" -eq 0 ] && [ -r "$_node/name" ]; then
					_of_name="$(tr -d '\0\r\n' < "$_node/name" 2>/dev/null || true)"
					case "$_of_name" in
						ap_ec_i2c|*feaa0000*)
							_is_match=1
							;;
					esac
				fi
				if [ "$_is_match" -eq 1 ] && [ "$_dev_matched" -eq 0 ]; then
					_dev_matched=1
					_match_count=$((_match_count + 1))
					_matched_bus="/dev/$_base"
				fi
			fi
		done
	done

	if [ "$_match_count" -eq 1 ]; then
		printf '%s\n' "$_matched_bus"
		return 0
	fi
	if [ "$_match_count" -gt 1 ]; then
		log_err "ambiguous OF I2C adapter discovery in $I2C_SYSFS_DIR: multiple adapters match ap_ec_i2c / i2c@feaa0000"
		return 1
	fi
	if [ "$_found_of_nodes" -gt 0 ]; then
		log_err "contradictory OF I2C adapter discovery in $I2C_SYSFS_DIR: OF nodes exist but none match ap_ec_i2c / i2c@feaa0000"
		return 1
	fi

	# Explicit RK3588S I2C2_M0 default (i2c@feaa0000) ONLY when no OF nodes exist; never /dev/i2c-1
	printf '/dev/i2c-2\n'
	return 0
}

read_active_slot() {
	# 1. Resolve AP_EC_I2C bus strictly (fail closed on contradictory/ambiguous OF nodes).
	_ec_bus="$(resolve_ec_i2c_bus)" || return 1
	_ec_slot=""
	_fit_slot=""

	# Query EC GET_BOOT_STATUS (0x04) over AP_EC_I2C (target 0x38) when available.
	# Wire format from firmware/ec/src/zephyr_main.c + ec_protocol.c:
	#   byte[0] = status (0x00 == EC_STATUS_OK)
	#   byte[1] = active_slot (0x00 or 0x01)
	#   byte[2] = tries_remaining
	#   byte[3] = boot_ok
	#   byte[4] = rot_verified (0x01)
	if command -v i2ctransfer >/dev/null 2>&1; then
		if [ -c "$_ec_bus" ] || [ "${OPENPHONE_ALLOW_NONCHAR_I2C:-0}" = "1" ]; then
			_bus_num="${_ec_bus##*/i2c-}"
			case "$_bus_num" in
				''|*[!0-9]*)
					log_err "cannot parse numeric I2C bus index from '$_ec_bus'"
					return 1
					;;
				*)
					_resp="$(i2ctransfer -y "$_bus_num" "w1@${EC_I2C_ADDR}" "$EC_GET_BOOT_STATUS_OPCODE" "r49@${EC_I2C_ADDR}" 2>/dev/null || true)"
					if [ -n "$_resp" ]; then
						# shellcheck disable=SC2086
						set -- $_resp
						if [ "$#" -ne 49 ]; then
							log_err "EC GET_BOOT_STATUS returned unexpected length ($# bytes, expected 49)"
							return 1
						fi
						_st="$(parse_hex_byte "$1" 2>/dev/null || echo -1)"
						_sl="$(parse_hex_byte "$2" 2>/dev/null || echo -1)"
						_rv="$(parse_hex_byte "$5" 2>/dev/null || echo -1)"
						if [ "$_st" -eq 0 ] && [ "$_rv" -eq 1 ] && { [ "$_sl" -eq 0 ] || [ "$_sl" -eq 1 ]; }; then
							_ec_slot="$_sl"
						else
							log_err "EC GET_BOOT_STATUS returned invalid/unverified response (status=$_st slot=$_sl rot_verified=$_rv)"
							return 1
						fi
					fi
					;;
			esac
		fi
	fi

	# 2. Read FIT-authenticated slot marker baked inside the signed initramfs when present.
	if [ -r "$FIT_SLOT_FILE" ]; then
		_raw_slot="$(tr -d ' \t\r\n' < "$FIT_SLOT_FILE" 2>/dev/null || true)"
		case "$_raw_slot" in
			0|a|A|slot_a|boot_a)
				_fit_slot="0"
				;;
			1|b|B|slot_b|boot_b)
				_fit_slot="1"
				;;
			*)
				log_err "invalid FIT-authenticated slot marker in $FIT_SLOT_FILE: '$_raw_slot'"
				return 1
				;;
		esac
	fi

	# 3. When BOTH EC GET_BOOT_STATUS and FIT slot marker are readable, REQUIRE strict agreement!
	if [ -n "$_ec_slot" ] && [ -n "$_fit_slot" ]; then
		if [ "$_ec_slot" != "$_fit_slot" ]; then
			log_err "slot authority disagreement: EC GET_BOOT_STATUS reports slot $_ec_slot but $FIT_SLOT_FILE reports slot $_fit_slot (failing closed)"
			return 1
		fi
		printf '%s\n' "$_ec_slot"
		return 0
	fi
	if [ -n "$_ec_slot" ]; then
		printf '%s\n' "$_ec_slot"
		return 0
	fi
	if [ -n "$_fit_slot" ]; then
		printf '%s\n' "$_fit_slot"
		return 0
	fi

	log_err "unable to determine active slot from EC GET_BOOT_STATUS (0x04) or $FIT_SLOT_FILE"
	return 1
}

# Step 1: Verify and open read-only dm-verity root partition using initramfs-baked root hashes
# and per-slot appended superblock offsets inside /dev/disk/by-partlabel/root_{a,b}.
setup_dm_verity_root() {
	if [ ! -r "$VERITY_ROOTS_FILE" ]; then
		log_err "authenticated verity roots file missing: $VERITY_ROOTS_FILE"
		return 1
	fi

	ROOT_HASH_A=""
	ROOT_HASH_B=""
	VERITY_SALT=""
	VERITY_DATA_BLOCKS_A=""
	VERITY_DATA_BLOCKS_B=""
	VERITY_HASH_OFFSET_A=""
	VERITY_HASH_OFFSET_B=""
	# shellcheck disable=SC1090
	. "$VERITY_ROOTS_FILE"

	if ! is_valid_sha256_hex "${ROOT_HASH_A:-}" || ! is_valid_sha256_hex "${ROOT_HASH_B:-}"; then
		log_err "ROOT_HASH_A / ROOT_HASH_B in $VERITY_ROOTS_FILE are missing or not 64-hex SHA-256 digests"
		return 1
	fi

	_slot="$(read_active_slot)" || return 1
	if [ "$_slot" = "0" ]; then
		_auth_root_hash="$ROOT_HASH_A"
		_auth_data_blocks="${VERITY_DATA_BLOCKS_A:-}"
		_auth_hash_offset="${VERITY_HASH_OFFSET_A:-}"
		_default_root_dev="/dev/disk/by-partlabel/root_a"
	elif [ "$_slot" = "1" ]; then
		_auth_root_hash="$ROOT_HASH_B"
		_auth_data_blocks="${VERITY_DATA_BLOCKS_B:-}"
		_auth_hash_offset="${VERITY_HASH_OFFSET_B:-}"
		_default_root_dev="/dev/disk/by-partlabel/root_b"
	else
		log_err "unexpected active slot '$_slot'"
		return 1
	fi

	if ! is_positive_uint "$_auth_data_blocks"; then
		log_err "missing or invalid VERITY_DATA_BLOCKS for slot $_slot: '$_auth_data_blocks'"
		return 1
	fi
	if ! is_positive_uint "$_auth_hash_offset"; then
		log_err "missing or invalid VERITY_HASH_OFFSET for slot $_slot: '$_auth_hash_offset'"
		return 1
	fi
	if [ "$((_auth_hash_offset % 4096))" -ne 0 ]; then
		log_err "unaligned VERITY_HASH_OFFSET for slot $_slot (must be 4096-byte aligned): '$_auth_hash_offset'"
		return 1
	fi
	_expected_hash_offset="$((_auth_data_blocks * 4096))"
	if [ "$_auth_hash_offset" -ne "$_expected_hash_offset" ]; then
		log_err "VERITY_HASH_OFFSET ($_auth_hash_offset) != VERITY_DATA_BLOCKS * 4096 ($_expected_hash_offset) for slot $_slot"
		return 1
	fi
	if [ "$_auth_hash_offset" -gt 4294963200 ]; then
		log_err "VERITY_HASH_OFFSET ($_auth_hash_offset) exceeds 4 GiB GPT root partition bound"
		return 1
	fi

	# SECURITY INVARIANT: NEVER accept verity root hashes or offsets from untrusted /proc/cmdline.
	_cmdline_hash="$(read_cmdline_param openphone.verity_root_hash || true)"
	if [ -z "$_cmdline_hash" ]; then
		_cmdline_hash="$(read_cmdline_param verity_root_hash || true)"
	fi
	if [ -n "$_cmdline_hash" ]; then
		log_err "refusing /proc/cmdline verity_root_hash override ('$_cmdline_hash'); root hash must come strictly from signed initramfs $VERITY_ROOTS_FILE"
		return 1
	fi
	_cmdline_hoff="$(read_cmdline_param openphone.verity_hash_offset || true)"
	if [ -n "$_cmdline_hoff" ]; then
		log_err "refusing /proc/cmdline openphone.verity_hash_offset override ('$_cmdline_hoff')"
		return 1
	fi

	_root_dev="$(read_cmdline_param openphone.root_dev || true)"
	if [ -z "$_root_dev" ]; then
		_root_dev="$_default_root_dev"
	fi
	case "$_root_dev" in
		''|*[!a-zA-Z0-9_./:-]*)
			log_err "invalid root device path: '$_root_dev'"
			return 1
			;;
	esac

	if ! command -v veritysetup >/dev/null 2>&1; then
		log_err "veritysetup not found in initramfs"
		return 1
	fi

	log_info "opening read-only dm-verity mapper '$VERITY_MAPPER' for slot $_slot on $_root_dev (appended hash_offset=$_auth_hash_offset)"
	veritysetup open \
		--panic-on-corruption \
		--hash-offset="$_auth_hash_offset" \
		"$_root_dev" "$VERITY_MAPPER" "$_root_dev" "$_auth_root_hash"

	_verified_data_sectors="$((_auth_data_blocks * 8))"
	_verified_root_majmin=""
	if [ -b "$_root_dev" ] && command -v stat >/dev/null 2>&1; then
		_rdev_hex="$(stat -L -c '%t:%T' "$_root_dev" 2>/dev/null || true)"
		case "$_rdev_hex" in
			*:*)
				_rh_maj="${_rdev_hex%%:*}"
				_rh_min="${_rdev_hex#*:}"
				case "$_rh_maj:$_rh_min" in
					''|*[!0-9a-fA-F:]*|:|:*|*:) ;;
					*) _verified_root_majmin="$(printf '%d:%d' "0x$_rh_maj" "0x$_rh_min" 2>/dev/null || true)" ;;
				esac
				;;
		esac
	fi
	_vr_dir="$(dirname "$VERIFIED_ROOT_FILE")"
	mkdir -p "$_vr_dir"
	{
		printf 'VERIFIED_SLOT=%s\n' "$_slot"
		printf 'VERIFIED_ROOT_HASH=%s\n' "$_auth_root_hash"
		printf 'VERIFIED_DATA_SECTORS=%s\n' "$_verified_data_sectors"
		printf 'VERIFIED_ROOT_DEV=%s\n' "$_root_dev"
		printf 'VERIFIED_HASH_OFFSET=%s\n' "$_auth_hash_offset"
		if [ -n "$_verified_root_majmin" ]; then
			printf 'VERIFIED_ROOT_MAJMIN=%s\n' "$_verified_root_majmin"
		fi
	} > "$VERIFIED_ROOT_FILE"
	log_info "dm-verity root verified and mapped at /dev/mapper/$VERITY_MAPPER (recorded $VERIFIED_ROOT_FILE)"
}

# Step 2: Unseal LUKS2 userdata using TROPIC01 hardware-bound key + interactive user PIN.
# Fails closed if /usr/libexec/openphone-tropic-unseal or /dev/tropic0 is absent or fails.
# Break-glass 24-word offline recovery passphrase is ONLY allowed on explicit opt-in.
unseal_luks2_userdata() {
	_userdata_dev="$(read_cmdline_param openphone.userdata_dev || true)"
	if [ -z "$_userdata_dev" ]; then
		log_info "openphone.userdata_dev not set; skipping userdata unseal"
		return 0
	fi

	if ! command -v cryptsetup >/dev/null 2>&1; then
		log_err "cryptsetup not found in initramfs"
		return 1
	fi

	if [ "${OPENPHONE_BREAK_GLASS:-0}" = "1" ] || [ -f "$BREAK_GLASS_FLAG_FILE" ]; then
		log_info "explicit break-glass recovery mode enabled; prompting for 24-word break-glass recovery passphrase (NOT your daily PIN)"
		cryptsetup open --type luks2 "$_userdata_dev" "$USERDATA_MAPPER"
		log_info "LUKS2 userdata unsealed via break-glass recovery at /dev/mapper/$USERDATA_MAPPER"
		return 0
	fi

	if [ ! -e "$TROPIC01_DEV" ]; then
		log_err "TROPIC01 device $TROPIC01_DEV absent; failing closed (set OPENPHONE_BREAK_GLASS=1 for explicit 24-word recovery)"
		return 1
	fi

	if [ ! -x "$TROPIC_UNSEAL_BIN" ]; then
		log_err "required helper $TROPIC_UNSEAL_BIN missing or not executable; failing closed (no silent downgrade)"
		return 1
	fi

	log_info "combining TROPIC01 hardware secret ($TROPIC01_DEV) with user PIN/passphrase"
	_rc_file="$(mktemp /tmp/openphone-unseal-rc.XXXXXX)"
	_crypt_rc=0
	(
		_u_rc=0
		"$TROPIC_UNSEAL_BIN" --device "$TROPIC01_DEV" --prompt-pin || _u_rc=$?
		printf '%s\n' "$_u_rc" > "$_rc_file"
		exit "$_u_rc"
	) | cryptsetup open --type luks2 --key-file=- "$_userdata_dev" "$USERDATA_MAPPER" || _crypt_rc=$?

	_unseal_rc="$(cat "$_rc_file" 2>/dev/null || echo 1)"
	rm -f "$_rc_file"

	if [ "$_unseal_rc" -ne 0 ] || [ "$_crypt_rc" -ne 0 ]; then
		log_err "TROPIC01 LUKS2 unseal failed (unseal_rc=$_unseal_rc crypt_rc=$_crypt_rc); failing closed"
		return 1
	fi

	log_info "LUKS2 userdata unsealed at /dev/mapper/$USERDATA_MAPPER"
}

main() {
	setup_dm_verity_root
	unseal_luks2_userdata
}

if [ "${OPENPHONE_HOOK_SOURCE_ONLY:-0}" != "1" ]; then
	set -eu
	main "$@"
fi
