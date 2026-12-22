/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Core EC logic types and APIs (strict C11, zero dynamic allocation).
 */

#ifndef OPENPHONE_EC_CORE_H_
#define OPENPHONE_EC_CORE_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "ec_hal.h"
#include "ec_protocol.h"

#ifdef __cplusplus
extern "C" {
#endif

/* ============================================================================
 * U24 (W25Q256JWEIQ) 32 MiB 64 KiB-aligned partition map
 * ============================================================================ */
#define EC_NOR_TOTAL_SIZE               0x02000000U /* 33,554,432 B (32 MiB) */

#define EC_NOR_HEADER_OFFSET            0x00000000U
#define EC_NOR_HEADER_SIZE              0x00010000U /* 65,536 B */

#define EC_NOR_BOOT_A_OFFSET            0x00010000U
#define EC_NOR_BOOT_A_SIZE              0x00400000U /* 4,194,304 B */

#define EC_NOR_BOOT_B_OFFSET            0x00410000U
#define EC_NOR_BOOT_B_SIZE              0x00400000U /* 4,194,304 B */

#define EC_NOR_RECOVERY_OFFSET          0x00810000U
#define EC_NOR_RECOVERY_SIZE            0x01700000U /* 24,117,248 B */

#define EC_NOR_ENV_META_A_OFFSET        0x01F10000U
#define EC_NOR_ENV_META_A_SIZE          0x00040000U /* 262,144 B */

#define EC_NOR_ENV_META_B_OFFSET        0x01F50000U
#define EC_NOR_ENV_META_B_SIZE          0x00040000U /* 262,144 B */

#define EC_NOR_TROPIC01_NV_OFFSET       0x01F90000U
#define EC_NOR_TROPIC01_NV_SIZE         0x00070000U /* 458,752 B */

/* ============================================================================
 * OPBN 128-byte LE boot_nor header
 * ============================================================================ */
#define EC_OPBN_MAGIC                   0x4E42504FU /* "OPBN" LE */
#define EC_OPBN_HEADER_VERSION          1U
#define EC_OPBN_HEADER_SIZE             128U
#define EC_OPBN_SIGNED_LEN              56U
#define EC_OPBN_MAX_PAYLOAD_SIZE        (EC_NOR_BOOT_A_SIZE - EC_OPBN_HEADER_SIZE)
#define EC_OPBN_FLAG_RECOVERY           (1U << 0)

typedef struct ec_opbn_header {
    uint32_t magic;
    uint32_t header_version;
    uint32_t slot_id;
    uint32_t rollback_counter;
    uint32_t payload_size;
    uint32_t flags;
    uint8_t  payload_sha256[32];
    uint8_t  tropic01_sig[64];
    uint8_t  reserved[8];
} ec_opbn_header_t;

/* ============================================================================
 * OPEM 64-byte LE env_meta record
 * ============================================================================ */
#define EC_OPEM_MAGIC                   0x4D45504FU /* "OPEM" LE */
#define EC_OPEM_RECORD_SIZE             64U
#define EC_OPEM_CRC_LEN                 28U
#define EC_OPEM_HASH_LEN                32U
#define EC_OPEM_MAX_TRIES               3U

#define EC_BOOT_WATCHDOG_TIMEOUT_MS     60000U

typedef enum ec_env_source {
    EC_ENV_SOURCE_NONE = 0,
    EC_ENV_SOURCE_A    = 1,
    EC_ENV_SOURCE_B    = 2
} ec_env_source_t;

typedef struct ec_opem_record {
    uint32_t magic;
    uint32_t sequence;
    uint32_t active_slot;
    uint32_t tries_remaining;
    uint32_t boot_ok;
    uint32_t min_rollback_counter;
    uint32_t last_good_slot;
    uint32_t header_crc32;
    uint8_t  record_sha256[32];
} ec_opem_record_t;

/* ============================================================================
 * Return codes for core helpers
 * ============================================================================ */
#define EC_RC_OK                        0
#define EC_RC_ERR_ARG                   (-1)
#define EC_RC_ERR_IO                    (-2)
#define EC_RC_ERR_FORMAT                (-3)
#define EC_RC_ERR_CRC                   (-4)
#define EC_RC_ERR_HASH                  (-5)
#define EC_RC_ERR_SIG                   (-6)
#define EC_RC_ERR_ROLLBACK              (-7)
#define EC_RC_ERR_MUX_BBM               (-8)
#define EC_RC_ERR_NO_VALID_ENV          (-9)
#define EC_RC_ERR_NO_VALID_SLOT         (-10)
#define EC_RC_ERR_I2C_HOLD              (-11)
#define EC_RC_ERR_I2C_RANGE             (-12)

/* ============================================================================
 * Little-endian encoding/decoding helpers
 * ============================================================================ */
static inline uint16_t ec_read_le16(const uint8_t *p)
{
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static inline uint32_t ec_read_le32(const uint8_t *p)
{
    return ((uint32_t)p[0]) |
           ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

static inline void ec_write_le16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)(v & 0xFFU);
    p[1] = (uint8_t)((v >> 8) & 0xFFU);
}

static inline void ec_write_le32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v & 0xFFU);
    p[1] = (uint8_t)((v >> 8) & 0xFFU);
    p[2] = (uint8_t)((v >> 16) & 0xFFU);
    p[3] = (uint8_t)((v >> 24) & 0xFFU);
}

/* ============================================================================
 * SHA-256, IEEE CRC-32, constant-time compare, mock TROPIC01 test signature
 * ============================================================================ */
typedef struct ec_sha256_ctx {
    uint32_t state[8];
    uint64_t bitlen;
    uint8_t  data[64];
    size_t   datalen;
} ec_sha256_ctx_t;

void ec_sha256_init(ec_sha256_ctx_t *ctx);
void ec_sha256_update(ec_sha256_ctx_t *ctx, const uint8_t *data, size_t len);
void ec_sha256_final(ec_sha256_ctx_t *ctx, uint8_t out[32]);
void ec_sha256(const uint8_t *data, size_t len, uint8_t out[32]);

uint32_t ec_crc32_ieee(const uint8_t *data, size_t len);
bool ec_ct_equal(const uint8_t *a, const uint8_t *b, size_t len);

/* Shared mock TROPIC01 test-key scheme:
 *   default key = SHA256("openphone-revb-test-rot-key-v1")
 *   sig[0..32]  = SHA256(key || msg[0..msg_len])
 *   sig[32..64] = SHA256(key || 0x01 || msg[0..msg_len])
 */
void ec_mock_rot_default_key(uint8_t key_out[32]);
void ec_mock_rot_sign(const uint8_t key[32],
                      const uint8_t *msg,
                      size_t msg_len,
                      uint8_t sig_out[64]);
bool ec_mock_rot_verify(const uint8_t key[32],
                        const uint8_t *msg,
                        size_t msg_len,
                        const uint8_t sig[64]);

/* ============================================================================
 * STM32U575 I2C_TIMINGR calculator & validator
 * ============================================================================ */
typedef struct ec_i2c_timing_params {
    uint32_t pclk_hz;
    uint32_t bus_freq_hz;       /* e.g. 100000 or 400000 */
    uint32_t min_hd_dat_ns;     /* TI INA232 U30: 100 ns minimum */
    uint32_t target_hd_dat_ns;  /* Rev B design target: 150 ns */
} ec_i2c_timing_params_t;

typedef struct ec_i2c_timing_result {
    uint32_t timingr;
    uint8_t  presc;
    uint8_t  scldel;
    uint8_t  sdadel;
    uint8_t  sclh;
    uint8_t  scll;
    uint32_t t_presc_ns;
    uint32_t t_hd_dat_ns;
    uint32_t t_su_dat_ns;
    uint32_t t_low_ns;
    uint32_t t_high_ns;
    uint32_t actual_bus_hz;
} ec_i2c_timing_result_t;

int ec_i2c_calc_timingr(const ec_i2c_timing_params_t *params,
                        ec_i2c_timing_result_t *out);
int ec_i2c_validate_timingr(uint32_t pclk_hz,
                            uint32_t bus_freq_hz,
                            uint32_t timingr,
                            uint32_t min_hd_dat_ns,
                            ec_i2c_timing_result_t *out);

/* ============================================================================
 * Break-before-make TMUX1574 audit tracker
 * ============================================================================ */
typedef struct ec_mux_tracker {
    bool               en_n;             /* true = Hi-Z, false = active */
    ec_nor_mux_owner_t sel;              /* EC (0) or AP (1) */
    bool               bbm_violation;    /* true if SEL ever changed while en_n == false */
    bool               ap_npor_released;
    bool               npor_before_verify;
    uint32_t           transition_count;
} ec_mux_tracker_t;

void ec_mux_tracker_init(ec_mux_tracker_t *t);
int ec_mux_bbm_switch(ec_mux_tracker_t *t,
                      const ec_hal_t *hal,
                      ec_nor_mux_owner_t target_owner);
int ec_mux_set_isolated(ec_mux_tracker_t *t, const ec_hal_t *hal);

/* ============================================================================
 * Rail telemetry, battery/PD, wake state, and consolidated EC state
 * ============================================================================ */
typedef struct ec_rail_sample {
    uint16_t voltage_mv;
    int16_t  current_ma;
    uint16_t power_mw;
} ec_rail_sample_t;

typedef struct ec_battery_pd_state {
    uint16_t vbat_mv;
    int16_t  ibat_ma;
    uint8_t  charge_status;
    uint8_t  jeita_fault;
    uint16_t pd_contract_mv;
    uint16_t pd_contract_ma;
    uint8_t  pd_attached;
    uint8_t  reserved;
    uint16_t charge_cap_mv;
    uint16_t charge_cap_ma;
} ec_battery_pd_state_t;

typedef struct ec_wake_state {
    uint8_t  switch_mask;          /* bits 0..4: SW1..SW5 (1=enabled, 0=killed) */
    uint8_t  btn_power_pressed;    /* 1 if BTN_POWER_N active */
    uint8_t  btn_volume_pressed;   /* 1 if BTN_VOLUME_N active */
    uint8_t  sw_transition_flags;  /* latched transition bits 0..4 */
    uint32_t wake_reason_mask;     /* EC_WAKE_* latched bitmask */
    bool     int_n_asserted;       /* EC_AP_INT_N driven LOW */
} ec_wake_state_t;

typedef struct ec_boot_result {
    bool            ok;
    uint32_t        selected_slot;
    uint32_t        rollback_counter;
    bool            fallback_used;
    bool            ap_npor_released;
    bool            bbm_ok;
    ec_env_source_t env_source;
    uint32_t        env_sequence;
    uint8_t         measurement_sha256[32];
    int             last_error;
} ec_boot_result_t;

typedef struct ec_core_state {
    /* Verified boot & A/B metadata */
    ec_opem_record_t      env;
    ec_env_source_t       env_source;
    bool                  env_dirty;
    bool                  rot_verified;
    uint32_t              active_rollback_counter;
    uint8_t               measurement_sha256[32];
    bool                  ap_npor_released;
    bool                  halted_safe;

    /* 60 s x try=3 rollback watchdog */
    bool                  watchdog_armed;
    uint32_t              watchdog_elapsed_ms;
    uint32_t              watchdog_timeout_ms;
    uint32_t              reset_count;
    bool                  rolled_back;

    /* Telemetry, power, wake, RTC */
    ec_rail_sample_t      rails[4]; /* U27, U28, U30, U31 */
    uint32_t              ec_i2c1_sda_hold_ns;
    ec_battery_pd_state_t battery_pd;
    ec_wake_state_t       wake;
    uint32_t              rtc_alarm_s;

    /* Optional HAL handle (for ACK_BOOT_OK / watchdog / wake / limits) */
    const ec_hal_t       *hal;
    ec_mux_tracker_t      mux;
} ec_core_state_t;

/* OPEM / OPBN helpers */
int ec_opem_decode(const uint8_t raw[EC_OPEM_RECORD_SIZE], ec_opem_record_t *out);
void ec_opem_encode(const ec_opem_record_t *rec, uint8_t out[EC_OPEM_RECORD_SIZE]);
int ec_opem_select_best(const uint8_t raw_a[EC_OPEM_RECORD_SIZE],
                        const uint8_t raw_b[EC_OPEM_RECORD_SIZE],
                        ec_opem_record_t *out,
                        ec_env_source_t *source_out);

int ec_opbn_decode(const uint8_t raw[EC_OPBN_HEADER_SIZE], ec_opbn_header_t *out);
void ec_opbn_encode(const ec_opbn_header_t *hdr, uint8_t out[EC_OPBN_HEADER_SIZE]);

/* Core boot verification orchestrator */
int ec_boot_verify_and_release(ec_core_state_t *state,
                               const ec_hal_t *hal,
                               ec_boot_result_t *result_out);

/* Watchdog & ACK_BOOT_OK */
int ec_boot_ack_ok(ec_core_state_t *state);
int ec_watchdog_tick(ec_core_state_t *state, uint32_t delta_ms);

/* State initialization */
void ec_core_state_init(ec_core_state_t *state, const ec_hal_t *hal);

/* Wake hub APIs (ec_wake.c) */
void ec_wake_init(ec_wake_state_t *w, uint8_t initial_switch_mask);
void ec_wake_update_switches(ec_core_state_t *state, uint8_t new_switch_mask);
void ec_wake_set_button(ec_core_state_t *state, bool is_power, bool pressed);
void ec_wake_signal_fusb302b(ec_core_state_t *state);
void ec_wake_signal_modem_ri(ec_core_state_t *state);
void ec_wake_signal_rtc_alarm(ec_core_state_t *state);
void ec_wake_clear(ec_core_state_t *state, uint32_t clear_mask);

/* Human-readable helpers */
const char *ec_env_source_str(ec_env_source_t src);
const char *ec_rc_str(int rc);

#ifdef __cplusplus
}
#endif

#endif /* OPENPHONE_EC_CORE_H_ */
