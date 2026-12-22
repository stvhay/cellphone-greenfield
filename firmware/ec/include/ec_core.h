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
 * D1-R2: U24 (W25Q256JWEIQ) 32 MiB 64 KiB-aligned partition map
 * ============================================================================ */
#define EC_NOR_TOTAL_SIZE               0x02000000U /* 33,554,432 B (32 MiB) */

#define EC_NOR_BOOT_IDB_OFFSET          0x00000000U
#define EC_NOR_BOOT_IDB_SIZE            0x00080000U /* 524,288 B (512 KiB); 0x8000 holds RKNS idblock */
#define EC_NOR_BOOT_IDB_RKNS_FILE_OFFSET 0x00008000U

#define EC_NOR_BOOT_A_OFFSET            0x00080000U
#define EC_NOR_BOOT_A_SIZE              0x00380000U /* 3,670,016 B (3.5 MiB) */

#define EC_NOR_BOOT_B_OFFSET            0x00400000U
#define EC_NOR_BOOT_B_SIZE              0x00380000U /* 3,670,016 B (3.5 MiB) */

#define EC_NOR_RECOVERY_OFFSET          0x00780000U
#define EC_NOR_RECOVERY_SIZE            0x01780000U /* 24,641,536 B (23.5 MiB) */

#define EC_NOR_ENV_META_A_OFFSET        0x01F00000U
#define EC_NOR_ENV_META_A_SIZE          0x00040000U /* 262,144 B (256 KiB) */

#define EC_NOR_ENV_META_B_OFFSET        0x01F40000U
#define EC_NOR_ENV_META_B_SIZE          0x00040000U /* 262,144 B (256 KiB) */

#define EC_NOR_TROPIC01_NV_OFFSET       0x01F80000U
#define EC_NOR_TROPIC01_NV_SIZE         0x00080000U /* 524,288 B (512 KiB) */

/* ============================================================================
 * D2-R2: OPBN 128-byte LE boot_nor / boot_idb / recovery header
 * ============================================================================ */
#define EC_OPBN_MAGIC                   0x4E42504FU /* "OPBN" LE */
#define EC_OPBN_HEADER_VERSION          1U
#define EC_OPBN_HEADER_SIZE             128U
#define EC_OPBN_SIGNED_LEN              56U

#define EC_OPBN_FLAG_NORMAL             0U
#define EC_OPBN_FLAG_RECOVERY           (1U << 0)   /* 1 */
#define EC_OPBN_FLAG_IDB                (1U << 1)   /* 2 */

#define EC_OPBN_IDB_MIN_PAYLOAD_SIZE      ((EC_NOR_BOOT_IDB_RKNS_FILE_OFFSET - EC_OPBN_HEADER_SIZE) + 4U) /* 32644U */
#define EC_OPBN_IDB_MAX_PAYLOAD_SIZE      (EC_NOR_BOOT_IDB_SIZE - EC_OPBN_HEADER_SIZE)
#define EC_OPBN_SLOT_MAX_PAYLOAD_SIZE     (EC_NOR_BOOT_A_SIZE - EC_OPBN_HEADER_SIZE)
#define EC_OPBN_RECOVERY_MAX_PAYLOAD_SIZE (EC_NOR_RECOVERY_SIZE - EC_OPBN_HEADER_SIZE)
#define EC_OPBN_MAX_PAYLOAD_SIZE          EC_OPBN_SLOT_MAX_PAYLOAD_SIZE

/* TROPIC01 measurement slot indices (normal slots use 0 and 1). */
#define EC_ROT_MEAS_SLOT_IDB            2U
#define EC_ROT_MEAS_SLOT_RECOVERY       3U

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
 * D3-R2: OPEM 64-byte LE env_meta record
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
 * D1-R3: OPAJ 128-byte LE 2-phase deferred ACK journal
 *   [0..4]   magic "OPAJ" (0x4A41504F LE)
 *   [4..8]   version = 1
 *   [8..72]  opem_raw[64] (encoded OPEM record)
 *   [72..76] target_mc0_floor (>= 1)
 *   [76..80] target_mc1_floor (>= 1)
 *   [80..84] acked_slot (0 or 1)
 *   [84..88] acked_boot_seq
 *   [88..92] acked_idb_counter (>= 1)
 *   [92..96] header_crc32 (IEEE CRC-32 of [0..92])
 *   [96..128] record_sha256[32] (SHA-256 of [0..96])
 * ============================================================================ */
#define EC_ACK_JOURNAL_MAGIC            0x4A41504FU /* "OPAJ" LE */
#define EC_ACK_JOURNAL_VERSION          1U
#define EC_ACK_JOURNAL_SIZE             128U
#define EC_ACK_JOURNAL_CRC_LEN          92U
#define EC_ACK_JOURNAL_HASH_LEN         96U

typedef struct ec_ack_journal {
    uint32_t magic;
    uint32_t version;
    uint8_t  opem_raw[EC_OPEM_RECORD_SIZE];
    uint32_t target_mc0_floor;
    uint32_t target_mc1_floor;
    uint32_t acked_slot;
    uint32_t acked_boot_seq;
    uint32_t acked_idb_counter;
    uint32_t header_crc32;
    uint8_t  record_sha256[32];
} ec_ack_journal_t;

/* ============================================================================
 * W25Q256JW 4-byte SPI wire commands (leaves chip in 3-byte default mode for BootROM)
 * ============================================================================ */
#define EC_W25Q_CMD_WRITE_ENABLE        0x06U
#define EC_W25Q_CMD_READ_SR1            0x05U
#define EC_W25Q_CMD_READ_3B             0x03U
#define EC_W25Q_CMD_READ_4B             0x13U
#define EC_W25Q_CMD_PAGE_PROGRAM_4B     0x12U
#define EC_W25Q_CMD_SECTOR_ERASE_4B     0x21U

#define EC_W25Q_SR1_WIP_MASK            0x01U
#define EC_W25Q_SR1_WEL_MASK            0x02U

#define EC_W25Q_SECTOR_SIZE             4096U
#define EC_W25Q_PAGE_SIZE               256U
#define EC_W25Q_CMD_4B_HDR_LEN          5U
#define EC_W25Q_MAX_PP_FRAME_LEN        (EC_W25Q_CMD_4B_HDR_LEN + EC_W25Q_PAGE_SIZE)
#define EC_W25Q_WIP_POLL_MAX            100000U

typedef int (*ec_spi_xfer_fn)(void *spi_ctx,
                              const uint8_t *tx_hdr,
                              size_t tx_hdr_len,
                              const uint8_t *tx_payload,
                              size_t tx_payload_len,
                              uint8_t *rx_payload,
                              size_t rx_payload_len);

int ec_w25q_build_read_4b(uint32_t addr, uint8_t out_cmd[EC_W25Q_CMD_4B_HDR_LEN]);
int ec_w25q_build_write_enable(uint8_t out_cmd[1]);
int ec_w25q_build_read_sr1(uint8_t out_cmd[1]);
int ec_w25q_build_sector_erase_4b(uint32_t addr, uint8_t out_cmd[EC_W25Q_CMD_4B_HDR_LEN]);
int ec_w25q_build_page_program_4b(uint32_t addr,
                                  const uint8_t *data,
                                  size_t len,
                                  uint8_t *out_frame,
                                  size_t out_cap,
                                  size_t *out_len);

int ec_w25q_read(ec_spi_xfer_fn xfer, void *spi_ctx, uint32_t offset, uint8_t *buf, size_t len);
int ec_w25q_erase_sector(ec_spi_xfer_fn xfer, void *spi_ctx, uint32_t offset);
int ec_w25q_program(ec_spi_xfer_fn xfer, void *spi_ctx, uint32_t offset, const uint8_t *data, size_t len);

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
#define EC_RC_ERR_SEQ_OVERFLOW          (-13)
#define EC_RC_ERR_BAD_STATE             (-14)
#define EC_RC_ERR_IDB_VERIFY            (-15)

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

struct ec_core_state;

uint32_t ec_i2c1_select_clock_hz(bool has_domain_clock,
                                 int domain_rc,
                                 uint32_t domain_hz,
                                 int pclk_rc,
                                 uint32_t pclk_hz);
int ec_i2c_calc_timingr(const ec_i2c_timing_params_t *params,
                        ec_i2c_timing_result_t *out);
int ec_i2c_validate_timingr(uint32_t pclk_hz,
                            uint32_t bus_freq_hz,
                            uint32_t timingr,
                            uint32_t min_hd_dat_ns,
                            ec_i2c_timing_result_t *out);
int ec_i2c1_configure_and_verify(struct ec_core_state *state,
                                 const ec_hal_t *hal,
                                 uint32_t pclk_hz,
                                 uint32_t bus_freq_hz,
                                 ec_i2c_timing_result_t *out);
int ec_i2c1_revalidate_timing(struct ec_core_state *state,
                              const ec_hal_t *hal,
                              uint32_t pclk_hz,
                              uint32_t bus_freq_hz,
                              ec_i2c_timing_result_t *out);

/* ============================================================================
 * Break-before-make TMUX1574 (U43) + TROPIC01 TXU0304 OE (PB1/PB2) tracker
 * ============================================================================ */
typedef struct ec_mux_tracker {
    bool               en_n;              /* true = Hi-Z, false = active */
    ec_nor_mux_owner_t sel;               /* EC (0) or AP (1) */
    bool               bbm_violation;     /* true if SEL ever changed while en_n == false */
    bool               rot_ec_oe;         /* PB1 EC->TROPIC01 OE */
    bool               rot_ap_oe;         /* PB2 AP->TROPIC01 OE */
    bool               rot_bbm_violation; /* true if both OEs asserted or switched without break */
    bool               ap_npor_released;
    bool               npor_before_verify;
    uint32_t           transition_count;
} ec_mux_tracker_t;

void ec_mux_tracker_init(ec_mux_tracker_t *t);
int ec_mux_bbm_switch(ec_mux_tracker_t *t,
                      const ec_hal_t *hal,
                      ec_nor_mux_owner_t target_owner);
int ec_mux_set_isolated(ec_mux_tracker_t *t, const ec_hal_t *hal);
int ec_rot_mux_bbm_switch(ec_mux_tracker_t *t, const ec_hal_t *hal, bool to_ap);
int ec_rot_mux_isolate(ec_mux_tracker_t *t, const ec_hal_t *hal);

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
    bool     int_n_sync_pending;   /* true after failed ap_set_int_n_asserted until retry succeeds */
} ec_wake_state_t;

typedef struct ec_boot_result {
    bool            ok;
    bool            idb_verified;
    uint32_t        selected_slot;
    uint32_t        rollback_counter;
    uint32_t        trusted_floor;
    uint32_t        trusted_idb_floor;
    bool            fallback_used;
    bool            rolled_back;
    bool            recovery_used;
    bool            ap_npor_released;
    bool            bbm_ok;
    ec_env_source_t env_source;
    uint32_t        env_sequence;
    uint8_t         idb_measurement_sha256[32];
    uint8_t         measurement_sha256[32];
    int             last_error;
} ec_boot_result_t;

typedef struct ec_core_state {
    /* Verified boot & A/B metadata */
    ec_opem_record_t      env;
    ec_env_source_t       env_source;
    bool                  env_dirty;
    bool                  idb_verified;
    bool                  rot_verified;
    bool                  recovery_active;
    uint32_t              trusted_monotonic_floor;
    uint32_t              active_rollback_counter;
    uint32_t              trusted_idb_floor;
    uint32_t              idb_rollback_counter;
    uint8_t               idb_measurement_sha256[32];
    uint8_t               measurement_sha256[32];
    bool                  ap_npor_released;
    bool                  halted_safe;

    /* Confirmed boot identity & deferred-ACK configuration (D1-R3) */
    uint32_t              boot_generation;
    uint32_t              last_acked_generation;
    uint32_t              last_acked_slot;
    uint32_t              last_acked_rollback_counter;
    uint32_t              last_acked_idb_counter;
    bool                  defer_rot_commit_to_gate;
    bool                  input_irq_ok;
    bool                  input_sample_ok;
    bool                  switch_mask_valid;
    bool                  i2c_target_ready;

    /* 60 s x try=3 rollback watchdog */
    bool                  watchdog_armed;
    uint32_t              watchdog_elapsed_ms;
    uint32_t              watchdog_timeout_ms;
    uint32_t              reset_count;
    bool                  rolled_back;

    /* Telemetry, power, wake, RTC */
    ec_rail_sample_t      rails[4]; /* U27 0x48, U28 0x49, U30 0x4a, U31 0x4b */
    uint32_t              ec_i2c1_sda_hold_ns;
    ec_battery_pd_state_t battery_pd;
    ec_wake_state_t       wake;
    uint32_t              rtc_alarm_s;

    /* Optional HAL handle (for ACK_BOOT_OK / watchdog / wake / limits) */
    const ec_hal_t       *hal;
    ec_mux_tracker_t      mux;
} ec_core_state_t;

/* OPEM / OPBN / OPAJ helpers */
int ec_opem_decode(const uint8_t raw[EC_OPEM_RECORD_SIZE], ec_opem_record_t *out);
void ec_opem_encode(const ec_opem_record_t *rec, uint8_t out[EC_OPEM_RECORD_SIZE]);
int ec_opem_select_best(const uint8_t raw_a[EC_OPEM_RECORD_SIZE],
                        const uint8_t raw_b[EC_OPEM_RECORD_SIZE],
                        ec_opem_record_t *out,
                        ec_env_source_t *source_out);

int ec_ack_journal_decode(const uint8_t raw[EC_ACK_JOURNAL_SIZE], ec_ack_journal_t *out);
void ec_ack_journal_encode(const ec_ack_journal_t *j, uint8_t out[EC_ACK_JOURNAL_SIZE]);

int ec_opbn_decode(const uint8_t raw[EC_OPBN_HEADER_SIZE], ec_opbn_header_t *out);
int ec_opbn_decode_region(const uint8_t raw[EC_OPBN_HEADER_SIZE],
                          uint32_t expected_slot,
                          uint32_t expected_flags,
                          uint32_t max_payload_size,
                          ec_opbn_header_t *out);
void ec_opbn_encode(const ec_opbn_header_t *hdr, uint8_t out[EC_OPBN_HEADER_SIZE]);

/* Host-testable auxiliary init + non-fatal boot-gate contract (B11/NEW-3/R3-1). */
typedef struct ec_aux_init_ops {
    void *ctx;
    int (*i2c1_init_and_validate)(void *ctx, ec_core_state_t *state);
    int (*input_irq_init)(void *ctx);
    int (*input_sample)(void *ctx,
                        uint8_t *sw_mask,
                        bool *btn_pwr,
                        bool *btn_vol,
                        bool *ri);
    int (*i2c2_target_register)(void *ctx);
    int (*run_boot_gate)(void *ctx,
                         ec_core_state_t *state,
                         const ec_hal_t *hal,
                         bool allow_recovery,
                         ec_boot_result_t *br);
} ec_aux_init_ops_t;

/* Core boot gate & release orchestrator (SOLE caller of ap_set_npor_released(true)) */
int ec_boot_gate_release_ex(ec_core_state_t *state,
                            const ec_hal_t *hal,
                            bool allow_recovery,
                            ec_boot_result_t *result_out);
int ec_boot_gate_release(ec_core_state_t *state,
                         const ec_hal_t *hal,
                         ec_boot_result_t *result_out);
int ec_run_aux_init_and_boot_gate(ec_core_state_t *state,
                                  const ec_hal_t *hal,
                                  const ec_aux_init_ops_t *ops,
                                  bool allow_recovery,
                                  ec_boot_result_t *br);
int ec_spl_resolve_boot_target(ec_core_state_t *state,
                               const uint8_t raw_env_a[EC_OPEM_RECORD_SIZE],
                               const uint8_t raw_env_b[EC_OPEM_RECORD_SIZE],
                               uint32_t *nor_offset_out,
                               uint32_t *slot_out);

/* Compatibility alias calling ec_boot_gate_release() */
int ec_boot_verify_and_release(ec_core_state_t *state,
                               const ec_hal_t *hal,
                               ec_boot_result_t *result_out);

/* Watchdog, ACK_BOOT_OK & deferred env flush */
int ec_boot_ack_ok(ec_core_state_t *state);
int ec_boot_flush_env(ec_core_state_t *state);
int ec_watchdog_tick(ec_core_state_t *state, uint32_t delta_ms);

/* State initialization */
void ec_core_state_init(ec_core_state_t *state, const ec_hal_t *hal);

/* Wake hub APIs (ec_wake.c) */
void ec_wake_init(ec_wake_state_t *w, uint8_t initial_switch_mask);
int  ec_wake_sync_int_n(ec_core_state_t *state);
int  ec_poll_gnss_and_retry_int(ec_core_state_t *state, int gnss_pin_val);
int  ec_wake_update_switches(ec_core_state_t *state, uint8_t new_switch_mask);
int  ec_wake_set_button(ec_core_state_t *state, bool is_power, bool pressed);
int  ec_wake_signal_fusb302b(ec_core_state_t *state);
int  ec_wake_signal_modem_ri(ec_core_state_t *state);
int  ec_wake_signal_rtc_alarm(ec_core_state_t *state);
int  ec_wake_clear(ec_core_state_t *state, uint32_t clear_mask);
int  ec_wake_pop_mask(ec_core_state_t *state, uint32_t clear_mask, uint8_t clear_sw_flags);
int  ec_wake_pop_all(ec_core_state_t *state,
                     uint32_t *reason_mask_out,
                     uint8_t *sw_transitions_out,
                     bool *pending_after_out);

/* Human-readable helpers */
const char *ec_env_source_str(ec_env_source_t src);
const char *ec_rc_str(int rc);

#ifdef __cplusplus
}
#endif

#endif /* OPENPHONE_EC_CORE_H_ */
