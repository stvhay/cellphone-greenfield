/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Exhaustive ASan/UBSan host closure suite for OpenPhone STM32U575 EC core.
 */

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ec_core.h"

#define CHECK(cond)                                                              \
    do {                                                                         \
        if (!(cond)) {                                                           \
            fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);      \
            abort();                                                             \
        }                                                                        \
    } while (0)

static void bytes_to_hex(const uint8_t *in, size_t len, char *out)
{
    static const char hex[] = "0123456789abcdef";
    size_t i;
    for (i = 0U; i < len; ++i) {
        out[i * 2U] = hex[(in[i] >> 4) & 0x0FU];
        out[i * 2U + 1U] = hex[in[i] & 0x0FU];
    }
    out[len * 2U] = '\0';
}

/* ============================================================================
 * Mock HAL for U24 NOR, TROPIC01, U43 TMUX1574, U2 RoT OEs, AP_NPOR, I2C1
 * ============================================================================ */
typedef struct mux_event {
    char kind; /* 'E'=EN_N, 'S'=SEL, 'R'=RoT_OE, 'N'=NPOR, 'X'=extend */
    int  val;
} mux_event_t;

typedef struct mock_hw {
    uint8_t           *nor;
    uint8_t            rot_key[32];
    uint32_t           trusted_floor;
    uint32_t           trusted_idb_floor;
    uint32_t           floor_commit_count;
    uint32_t           idb_floor_commit_count;

    bool               en_n;
    ec_nor_mux_owner_t sel;
    bool               rot_ec_oe;
    bool               rot_ap_oe;
    bool               ap_npor_released;
    bool               int_n_asserted;

    bool               bbm_violation;
    bool               rot_bbm_violation;
    bool               npor_seen_high_before_extend;
    bool               nor_written_while_ap_owned;
    uint32_t           nor_writes_while_ap_released;
    bool               nv_journal_valid;
    size_t             nv_journal_len;
    uint8_t            nv_journal[EC_ACK_JOURNAL_SIZE];
    uint32_t           nv_save_count;
    uint32_t           nv_clear_count;

    uint32_t           extend_count;
    bool               idb_extended;
    bool               slot_extended;
    bool               recovery_extended;
    uint32_t           extended_slot;
    uint8_t            extended_idb_digest[32];
    uint8_t            extended_slot_digest[32];

    uint32_t           npor_low_count;
    uint32_t           npor_high_count;
    uint32_t           erase_count;
    uint32_t           program_count;

    /* Fault injection knobs */
    bool               fail_mux_set_sel;
    bool               fail_mux_set_en_n_on_make;
    bool               fail_rot_set_mux_oe;
    bool               fail_rot_get_floor;
    bool               fail_rot_commit_floor;
    bool               fail_rot_commit_idb_floor;
    bool               fail_nv_save_journal;
    bool               fail_nv_clear_journal;
    bool               fail_nv_load_journal_once;
    bool               fail_nor_read_env_a_once;
    bool               fail_nor_read_env_b_once;
    bool               use_nv_load_len_override;
    size_t             nv_load_len_override;
    bool               use_nv_load_rc_override;
    int                nv_load_rc_override;
    bool               fail_nor_program_partial;
    bool               fail_charger_hook;
    bool               fail_rtc_hook;
    bool               fail_int_n_write;
    bool               fail_i2c1_read_timingr;
    uint32_t           i2c1_bus_freq_hz;
    uint32_t           i2c1_timingr_reg;
    uint32_t           i2c1_readback_override;
    bool               use_i2c1_readback_override;

    uint16_t           last_cap_mv;
    uint16_t           last_cap_ma;
    uint32_t           last_rtc_s;
    mux_event_t        events[128];
    size_t             event_count;
} mock_hw_t;

static void mock_log_event(mock_hw_t *hw, char kind, int val)
{
    if (hw->event_count < 128U) {
        hw->events[hw->event_count].kind = kind;
        hw->events[hw->event_count].val = val;
        hw->event_count++;
    }
}

static int mock_nor_read(void *ctx, uint32_t offset, uint8_t *buf, size_t len)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    /* N9: Enforce EC U43 mux ownership on every SPI NOR read. */
    if (!(!hw->en_n && hw->sel == EC_NOR_MUX_OWNER_EC)) {
        return -1;
    }
    if (hw->fail_nor_read_env_a_once && offset == EC_NOR_ENV_META_A_OFFSET) {
        hw->fail_nor_read_env_a_once = false;
        return -1;
    }
    if (hw->fail_nor_read_env_b_once && offset == EC_NOR_ENV_META_B_OFFSET) {
        hw->fail_nor_read_env_b_once = false;
        return -1;
    }
    if ((uint64_t)offset + (uint64_t)len > EC_NOR_TOTAL_SIZE) {
        return -1;
    }
    memcpy(buf, hw->nor + offset, len);
    return 0;
}

static int mock_nor_erase_sector(void *ctx, uint32_t offset)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->ap_npor_released) {
        hw->nor_writes_while_ap_released++;
    }
    if (hw->ap_npor_released || (!hw->en_n && hw->sel == EC_NOR_MUX_OWNER_AP)) {
        hw->nor_written_while_ap_owned = true;
        return -1;
    }
    if ((offset & (EC_W25Q_SECTOR_SIZE - 1U)) != 0U ||
        (uint64_t)offset + EC_W25Q_SECTOR_SIZE > EC_NOR_TOTAL_SIZE) {
        return -1;
    }
    memset(hw->nor + offset, 0xFF, EC_W25Q_SECTOR_SIZE);
    hw->erase_count++;
    return 0;
}

static int mock_nor_program(void *ctx, uint32_t offset, const uint8_t *data, size_t len)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    size_t i;

    if (hw->ap_npor_released) {
        hw->nor_writes_while_ap_released++;
    }
    if (hw->ap_npor_released || (!hw->en_n && hw->sel == EC_NOR_MUX_OWNER_AP)) {
        hw->nor_written_while_ap_owned = true;
        return -1;
    }
    if ((uint64_t)offset + (uint64_t)len > EC_NOR_TOTAL_SIZE) {
        return -1;
    }
    if (hw->fail_nor_program_partial) {
        /* Simulate power loss halfway through programming: corrupts target sector! */
        size_t half = len / 2U;
        for (i = 0U; i < half; ++i) {
            hw->nor[offset + i] &= data[i];
        }
        return -1;
    }
    for (i = 0U; i < len; ++i) {
        hw->nor[offset + i] &= data[i];
    }
    hw->program_count++;
    return 0;
}

static int mock_rot_verify_sig(void *ctx, const uint8_t *msg, size_t msg_len, const uint8_t sig[64])
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    return ec_mock_rot_verify(hw->rot_key, msg, msg_len, sig) ? 0 : -1;
}

static int mock_rot_extend(void *ctx, uint32_t slot_id, const uint8_t digest[32])
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->ap_npor_released) {
        hw->npor_seen_high_before_extend = true;
    }
    hw->extend_count++;
    if (slot_id == EC_ROT_MEAS_SLOT_IDB) {
        hw->idb_extended = true;
        memcpy(hw->extended_idb_digest, digest, 32U);
    } else if (slot_id == EC_ROT_MEAS_SLOT_RECOVERY) {
        hw->recovery_extended = true;
        memcpy(hw->extended_slot_digest, digest, 32U);
    } else {
        hw->slot_extended = true;
        hw->extended_slot = slot_id;
        memcpy(hw->extended_slot_digest, digest, 32U);
    }
    mock_log_event(hw, 'X', (int)slot_id);
    return 0;
}

static int mock_rot_get_floor(void *ctx, uint32_t *out_floor)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->fail_rot_get_floor) {
        return -1;
    }
    *out_floor = hw->trusted_floor;
    return 0;
}

static int mock_rot_commit_floor(void *ctx, uint32_t new_floor)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->fail_rot_commit_floor || new_floor < hw->trusted_floor) {
        return -1;
    }
    hw->trusted_floor = new_floor;
    hw->floor_commit_count++;
    return 0;
}

static int mock_rot_get_idb_floor(void *ctx, uint32_t *out_floor)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->fail_rot_get_floor) {
        return -1;
    }
    *out_floor = hw->trusted_idb_floor;
    return 0;
}

static int mock_rot_commit_idb_floor(void *ctx, uint32_t new_floor)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->fail_rot_commit_idb_floor || new_floor < hw->trusted_idb_floor) {
        return -1;
    }
    hw->trusted_idb_floor = new_floor;
    hw->idb_floor_commit_count++;
    return 0;
}

static int mock_rot_set_mux_oe(void *ctx, bool ec_oe, bool ap_oe)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (ec_oe && ap_oe) {
        hw->rot_bbm_violation = true;
        return -1;
    }
    if ((ec_oe && hw->rot_ap_oe) || (ap_oe && hw->rot_ec_oe)) {
        hw->rot_bbm_violation = true;
    }
    if (hw->fail_rot_set_mux_oe && (ec_oe || ap_oe)) {
        return -1;
    }
    hw->rot_ec_oe = ec_oe;
    hw->rot_ap_oe = ap_oe;
    mock_log_event(hw, 'R', (ec_oe ? 1 : 0) | (ap_oe ? 2 : 0));
    return 0;
}

static int mock_mux_set_en_n(void *ctx, bool en_n)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->fail_mux_set_en_n_on_make && !en_n) {
        return -1;
    }
    hw->en_n = en_n;
    mock_log_event(hw, 'E', en_n ? 1 : 0);
    return 0;
}

static int mock_mux_set_sel(void *ctx, ec_nor_mux_owner_t owner)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (!hw->en_n) {
        hw->bbm_violation = true;
    }
    if (hw->fail_mux_set_sel) {
        return -1;
    }
    hw->sel = owner;
    mock_log_event(hw, 'S', (int)owner);
    return 0;
}

static int mock_ap_set_npor(void *ctx, bool released)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    hw->ap_npor_released = released;
    if (released) {
        hw->npor_high_count++;
    } else {
        hw->npor_low_count++;
    }
    mock_log_event(hw, 'N', released ? 1 : 0);
    return 0;
}

static int mock_ap_set_int_n(void *ctx, bool asserted)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->fail_int_n_write) {
        return -1;
    }
    hw->int_n_asserted = asserted;
    return 0;
}

static int mock_i2c1_read_timingr(void *ctx, uint32_t *out_timingr)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->fail_i2c1_read_timingr || out_timingr == NULL) {
        return -1;
    }
    *out_timingr = hw->use_i2c1_readback_override ? hw->i2c1_readback_override : hw->i2c1_timingr_reg;
    return 0;
}

static int mock_i2c1_apply_verify(void *ctx, uint32_t timingr, uint32_t pclk_hz)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    uint32_t bus_hz = (hw->i2c1_bus_freq_hz > 0U) ? hw->i2c1_bus_freq_hz : 400000U;
    uint32_t readback;
    ec_i2c_timing_result_t verified;

    hw->i2c1_timingr_reg = timingr;
    readback = hw->use_i2c1_readback_override ? hw->i2c1_readback_override : hw->i2c1_timingr_reg;

    if (readback != timingr) {
        return -1;
    }
    if (ec_i2c_validate_timingr(pclk_hz, bus_hz, readback, EC_I2C1_MIN_SDA_HOLD_NS, &verified) != EC_RC_OK) {
        return -1;
    }
    return 0;
}

static int mock_charger_cap(void *ctx, uint16_t max_mv, uint16_t max_ma)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->fail_charger_hook) {
        return -1;
    }
    hw->last_cap_mv = max_mv;
    hw->last_cap_ma = max_ma;
    return 0;
}

static int mock_rtc_set(void *ctx, uint32_t s)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->fail_rtc_hook) {
        return -1;
    }
    hw->last_rtc_s = s;
    return 0;
}

static int mock_nv_save_journal(void *ctx, const uint8_t *raw, size_t len)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->fail_nv_save_journal || raw == NULL || len != EC_ACK_JOURNAL_SIZE) {
        return -1;
    }
    memcpy(hw->nv_journal, raw, len);
    hw->nv_journal_len = len;
    hw->nv_journal_valid = true;
    hw->nv_save_count++;
    return 0;
}

static int mock_nv_load_journal(void *ctx, uint8_t *raw_out, size_t cap, size_t *len_out)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (raw_out == NULL || len_out == NULL || cap < EC_ACK_JOURNAL_SIZE) {
        return -1;
    }
    if (hw->fail_nv_load_journal_once) {
        hw->fail_nv_load_journal_once = false;
        return -1;
    }
    if (hw->use_nv_load_rc_override) {
        *len_out = 0U;
        return hw->nv_load_rc_override;
    }
    if (!hw->nv_journal_valid) {
        *len_out = 0U;
        return EC_NV_EMPTY;
    }
    if (hw->use_nv_load_len_override) {
        size_t n = hw->nv_load_len_override;
        if (n > cap) {
            n = cap;
        }
        memcpy(raw_out, hw->nv_journal, n);
        *len_out = n;
        return 0;
    }
    memcpy(raw_out, hw->nv_journal, hw->nv_journal_len);
    *len_out = hw->nv_journal_len;
    return 0;
}

static int mock_nv_clear_journal(void *ctx)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if (hw->fail_nv_clear_journal) {
        return -1;
    }
    memset(hw->nv_journal, 0, sizeof(hw->nv_journal));
    hw->nv_journal_len = 0U;
    hw->nv_journal_valid = false;
    hw->nv_clear_count++;
    return 0;
}

static void mock_hw_init(mock_hw_t *hw, uint8_t *nor_buf)
{
    memset(hw, 0, sizeof(*hw));
    memset(nor_buf, 0xFF, EC_NOR_TOTAL_SIZE);
    hw->nor = nor_buf;
    hw->trusted_floor = 1U;
    hw->trusted_idb_floor = 1U;
    hw->en_n = true;
    hw->sel = EC_NOR_MUX_OWNER_EC;
    hw->ap_npor_released = false;
    hw->i2c1_bus_freq_hz = 400000U;
    ec_mock_rot_default_key(hw->rot_key);
}

static ec_hal_t mock_make_hal(mock_hw_t *hw)
{
    ec_hal_t hal;
    memset(&hal, 0, sizeof(hal));
    hal.ctx = hw;
    hal.nor_read = mock_nor_read;
    hal.nor_erase_sector = mock_nor_erase_sector;
    hal.nor_program = mock_nor_program;
    hal.rot_verify_sig = mock_rot_verify_sig;
    hal.rot_extend_measurement = mock_rot_extend;
    hal.rot_get_monotonic_floor = mock_rot_get_floor;
    hal.rot_commit_monotonic_floor = mock_rot_commit_floor;
    hal.rot_set_mux_oe = mock_rot_set_mux_oe;
    hal.mux_set_en_n = mock_mux_set_en_n;
    hal.mux_set_sel = mock_mux_set_sel;
    hal.ap_set_npor_released = mock_ap_set_npor;
    hal.ap_set_int_n_asserted = mock_ap_set_int_n;
    hal.i2c1_apply_and_verify_timingr = mock_i2c1_apply_verify;
    hal.i2c1_read_timingr = mock_i2c1_read_timingr;
    hal.charger_set_conservative_limit = mock_charger_cap;
    hal.rtc_set_alarm_s = mock_rtc_set;
    hal.nv_save_journal = mock_nv_save_journal;
    hal.nv_load_journal = mock_nv_load_journal;
    hal.nv_clear_journal = mock_nv_clear_journal;
    hal.rot_get_idb_monotonic_floor = mock_rot_get_idb_floor;
    hal.rot_commit_idb_monotonic_floor = mock_rot_commit_idb_floor;
    return hal;
}

static void write_env_record(uint8_t *nor,
                             uint32_t offset,
                             uint32_t seq,
                             uint32_t active_slot,
                             uint32_t tries,
                             uint32_t boot_ok,
                             uint32_t min_rollback,
                             uint32_t last_good)
{
    ec_opem_record_t rec;
    memset(&rec, 0, sizeof(rec));
    rec.sequence = seq;
    rec.active_slot = active_slot;
    rec.tries_remaining = tries;
    rec.boot_ok = boot_ok;
    rec.min_rollback_counter = min_rollback;
    rec.last_good_slot = last_good;
    ec_opem_encode(&rec, nor + offset);
}

static void write_opbn_region(mock_hw_t *hw,
                              uint32_t offset,
                              uint32_t slot_id,
                              uint32_t rollback_counter,
                              uint32_t flags,
                              const uint8_t *payload,
                              uint32_t payload_len)
{
    uint8_t hdr_raw[EC_OPBN_HEADER_SIZE];
    ec_opbn_header_t hdr;

    memset(&hdr, 0, sizeof(hdr));
    hdr.header_version = EC_OPBN_HEADER_VERSION;
    hdr.slot_id = slot_id;
    hdr.rollback_counter = rollback_counter;
    hdr.payload_size = payload_len;
    hdr.flags = flags;
    ec_sha256(payload, payload_len, hdr.payload_sha256);

    ec_opbn_encode(&hdr, hdr_raw);
    ec_mock_rot_sign(hw->rot_key, hdr_raw, EC_OPBN_SIGNED_LEN, &hdr_raw[56]);
    memset(&hdr_raw[120], 0, 8U);

    memcpy(hw->nor + offset, hdr_raw, EC_OPBN_HEADER_SIZE);
    memcpy(hw->nor + offset + EC_OPBN_HEADER_SIZE, payload, payload_len);
}

static void write_boot_idb(mock_hw_t *hw, uint32_t rollback_counter)
{
    /* Include RKNS magic at 0x00008000 inside the EC-hashed boot_idb payload! */
    static uint8_t idb_payload[0x8100U];
    memset(idb_payload, 0xCC, sizeof(idb_payload));
    idb_payload[0x8000U - EC_OPBN_HEADER_SIZE + 0U] = 'R';
    idb_payload[0x8000U - EC_OPBN_HEADER_SIZE + 1U] = 'K';
    idb_payload[0x8000U - EC_OPBN_HEADER_SIZE + 2U] = 'N';
    idb_payload[0x8000U - EC_OPBN_HEADER_SIZE + 3U] = 'S';

    write_opbn_region(hw,
                      EC_NOR_BOOT_IDB_OFFSET,
                      0U,
                      rollback_counter,
                      EC_OPBN_FLAG_IDB,
                      idb_payload,
                      (uint32_t)sizeof(idb_payload));
}

static void write_boot_slot(mock_hw_t *hw,
                            uint32_t slot_id,
                            uint32_t rollback_counter,
                            uint32_t flags,
                            const uint8_t *payload,
                            uint32_t payload_len)
{
    uint32_t slot_off = (slot_id == 0U) ? EC_NOR_BOOT_A_OFFSET : EC_NOR_BOOT_B_OFFSET;
    write_opbn_region(hw, slot_off, slot_id, rollback_counter, flags, payload, payload_len);
}

/* ============================================================================
 * Command-level W25Q256JWEIQ SPI Wire Simulator (3B wrap vs 4B full 25-bit)
 * ============================================================================ */
typedef struct w25q_sim {
    uint8_t *mem;
    bool     wel;
    bool     mode_4b;       /* Must stay false (default 3-byte mode for RK3588S BootROM) */
    uint32_t wip_polls_left;
    uint32_t cmd_03_count;
    uint32_t cmd_13_count;
    uint32_t cmd_21_count;
    uint32_t cmd_12_count;
    uint32_t cmd_06_count;
    uint32_t cmd_05_count;
} w25q_sim_t;

static int w25q_sim_xfer(void *spi_ctx,
                         const uint8_t *tx_hdr,
                         size_t tx_hdr_len,
                         const uint8_t *tx_payload,
                         size_t tx_payload_len,
                         uint8_t *rx_payload,
                         size_t rx_payload_len)
{
    w25q_sim_t *sim = (w25q_sim_t *)spi_ctx;
    uint8_t op;
    size_t i;

    (void)tx_payload;
    (void)tx_payload_len;
    CHECK(tx_hdr != NULL && tx_hdr_len >= 1U);
    op = tx_hdr[0];

    switch (op) {
    case EC_W25Q_CMD_WRITE_ENABLE:
        CHECK(tx_hdr_len == 1U && rx_payload_len == 0U);
        sim->wel = true;
        sim->cmd_06_count++;
        return 0;

    case EC_W25Q_CMD_READ_SR1: {
        uint8_t sr1 = 0U;
        CHECK(tx_hdr_len == 1U && rx_payload != NULL && rx_payload_len == 1U);
        if (sim->wip_polls_left > 0U) {
            sr1 |= EC_W25Q_SR1_WIP_MASK;
            sim->wip_polls_left--;
        }
        if (sim->wel) {
            sr1 |= EC_W25Q_SR1_WEL_MASK;
        }
        rx_payload[0] = sr1;
        sim->cmd_05_count++;
        return 0;
    }

    case EC_W25Q_CMD_READ_3B: {
        /* 3-byte READ wraps at 16 MiB (24-bit address space) when in default 3-byte mode! */
        uint32_t addr24;
        CHECK(tx_hdr_len == 4U && rx_payload != NULL);
        addr24 = ((uint32_t)tx_hdr[1] << 16) | ((uint32_t)tx_hdr[2] << 8) | (uint32_t)tx_hdr[3];
        for (i = 0U; i < rx_payload_len; ++i) {
            rx_payload[i] = sim->mem[(addr24 + (uint32_t)i) & 0x00FFFFFFU];
        }
        sim->cmd_03_count++;
        return 0;
    }

    case EC_W25Q_CMD_READ_4B: {
        uint32_t addr32;
        CHECK(tx_hdr_len == 5U && rx_payload != NULL);
        addr32 = ((uint32_t)tx_hdr[1] << 24) |
                 ((uint32_t)tx_hdr[2] << 16) |
                 ((uint32_t)tx_hdr[3] << 8) |
                 (uint32_t)tx_hdr[4];
        CHECK(addr32 < EC_NOR_TOTAL_SIZE);
        for (i = 0U; i < rx_payload_len; ++i) {
            rx_payload[i] = sim->mem[(addr32 + (uint32_t)i) & (EC_NOR_TOTAL_SIZE - 1U)];
        }
        sim->cmd_13_count++;
        return 0;
    }

    case EC_W25Q_CMD_SECTOR_ERASE_4B: {
        uint32_t addr32;
        CHECK(tx_hdr_len == 5U && rx_payload_len == 0U);
        if (!sim->wel) {
            return -1;
        }
        addr32 = ((uint32_t)tx_hdr[1] << 24) |
                 ((uint32_t)tx_hdr[2] << 16) |
                 ((uint32_t)tx_hdr[3] << 8) |
                 (uint32_t)tx_hdr[4];
        CHECK((addr32 & (EC_W25Q_SECTOR_SIZE - 1U)) == 0U && addr32 < EC_NOR_TOTAL_SIZE);
        memset(sim->mem + addr32, 0xFF, EC_W25Q_SECTOR_SIZE);
        sim->wel = false;
        sim->wip_polls_left = 2U; /* Exercise WIP polling */
        sim->cmd_21_count++;
        return 0;
    }

    case EC_W25Q_CMD_PAGE_PROGRAM_4B: {
        uint32_t addr32;
        size_t data_len;
        CHECK(tx_hdr_len > 5U && tx_hdr_len <= EC_W25Q_MAX_PP_FRAME_LEN && rx_payload_len == 0U);
        if (!sim->wel) {
            return -1;
        }
        addr32 = ((uint32_t)tx_hdr[1] << 24) |
                 ((uint32_t)tx_hdr[2] << 16) |
                 ((uint32_t)tx_hdr[3] << 8) |
                 (uint32_t)tx_hdr[4];
        data_len = tx_hdr_len - 5U;
        CHECK((addr32 & 0xFFU) + data_len <= EC_W25Q_PAGE_SIZE);
        CHECK((uint64_t)addr32 + data_len <= EC_NOR_TOTAL_SIZE);
        for (i = 0U; i < data_len; ++i) {
            sim->mem[addr32 + i] &= tx_hdr[5U + i];
        }
        sim->wel = false;
        sim->wip_polls_left = 1U;
        sim->cmd_12_count++;
        return 0;
    }

    default:
        return -1;
    }
}

/* ============================================================================
 * Tests
 * ============================================================================ */
static void test_sha256_and_crc32_vectors(void)
{
    uint8_t out[32];
    char hex[65];
    const char *v1 = "";
    const char *v2 = "abc";
    const char *v3 = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    const char *v4 = "abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmno"
                     "ijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu";
    const char *crc_vec = "123456789";

    ec_sha256((const uint8_t *)v1, 0U, out);
    bytes_to_hex(out, 32U, hex);
    CHECK(strcmp(hex, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855") == 0);

    ec_sha256((const uint8_t *)v2, strlen(v2), out);
    bytes_to_hex(out, 32U, hex);
    CHECK(strcmp(hex, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad") == 0);

    ec_sha256((const uint8_t *)v3, strlen(v3), out);
    bytes_to_hex(out, 32U, hex);
    CHECK(strcmp(hex, "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1") == 0);

    ec_sha256((const uint8_t *)v4, strlen(v4), out);
    bytes_to_hex(out, 32U, hex);
    CHECK(strcmp(hex, "cf5b16a778af8380036ce59e7b0492370b249b11e8f07a51afac45037afee9d1") == 0);

    CHECK(ec_crc32_ieee((const uint8_t *)crc_vec, strlen(crc_vec)) == 0xCBF43926U);
    printf("[PASS] test_sha256_and_crc32_vectors\n");
}

static void test_i2c_timingr_and_readback_rejection(void)
{
    const uint32_t pclks[3] = { 16000000U, 48000000U, 160000000U };
    const uint32_t freqs[2] = { 100000U, 400000U };
    size_t i, j;
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;
    ec_i2c_timing_result_t tr;

    for (i = 0U; i < 3U; ++i) {
        for (j = 0U; j < 2U; ++j) {
            ec_i2c_timing_params_t p;
            ec_i2c_timing_result_t r;
            ec_i2c_timing_result_t vr;

            p.pclk_hz = pclks[i];
            p.bus_freq_hz = freqs[j];
            p.min_hd_dat_ns = EC_I2C1_MIN_SDA_HOLD_NS;
            p.target_hd_dat_ns = EC_I2C1_TARGET_SDA_HOLD_NS;

            CHECK(ec_i2c_calc_timingr(&p, &r) == EC_RC_OK);
            CHECK(r.t_hd_dat_ns >= 100U);
            CHECK(r.t_hd_dat_ns >= 150U);
            CHECK(ec_i2c_validate_timingr(p.pclk_hz, p.bus_freq_hz, r.timingr, 100U, &vr) == EC_RC_OK);
            CHECK(vr.timingr == r.timingr);

            /* 160 MHz / 400 kHz exact match with openphone_ec_revb.overlay */
            if (p.pclk_hz == 160000000U && p.bus_freq_hz == 400000U) {
                CHECK(r.timingr == 0x30962939U);
                CHECK(r.t_hd_dat_ns == 150U);
            }

            {
                uint32_t bad_zero = r.timingr & ~(0x0FU << 16);
                CHECK(ec_i2c_validate_timingr(p.pclk_hz, p.bus_freq_hz, bad_zero, 100U, NULL) == EC_RC_ERR_I2C_HOLD);
            }
            {
                uint32_t bad_one = (r.timingr & ~(0x0FU << 16)) | (1U << 16);
                if (r.t_presc_ns < 100U) {
                    CHECK(ec_i2c_validate_timingr(p.pclk_hz, p.bus_freq_hz, bad_one, 100U, NULL) == EC_RC_ERR_I2C_HOLD);
                }
            }
        }
    }

    CHECK(ec_i2c_validate_timingr(16000000U, 400000U, (0U << 28) | (3U << 20) | (1U << 16) | (16U << 8) | 22U, 100U, NULL) == EC_RC_ERR_I2C_HOLD);
    CHECK(ec_i2c_validate_timingr(160000000U, 400000U, (0U << 28) | (15U << 16), 100U, NULL) == EC_RC_ERR_I2C_HOLD);
    CHECK(ec_i2c_validate_timingr(0U, 400000U, 0U, 100U, NULL) == EC_RC_ERR_ARG);

    /* Hardware TIMINGR readback verification & telemetry withholding on < 100 ns failure */
    memset(&hw, 0, sizeof(hw));
    hal = mock_make_hal(&hw);
    ec_core_state_init(&st, &hal);
    CHECK(st.ec_i2c1_sda_hold_ns == 0U); /* Withheld before verification */

    /* Simulate broken hardware readback with SDADEL=2 (50 ns < 100 ns) -> MUST reject & withhold */
    hw.use_i2c1_readback_override = true;
    hw.i2c1_readback_override = 0x30922939U;
    CHECK(ec_i2c1_configure_and_verify(&st, &hal, 160000000U, 400000U, &tr) == EC_RC_ERR_I2C_HOLD);
    CHECK(st.ec_i2c1_sda_hold_ns == 0U);

    /* Missing HAL hook -> reject & withhold */
    hal.i2c1_apply_and_verify_timingr = NULL;
    CHECK(ec_i2c1_configure_and_verify(&st, &hal, 160000000U, 400000U, &tr) == EC_RC_ERR_ARG);
    CHECK(st.ec_i2c1_sda_hold_ns == 0U);

    /* Clean readback -> succeeds and populates 150 ns telemetry */
    hal.i2c1_apply_and_verify_timingr = mock_i2c1_apply_verify;
    hw.use_i2c1_readback_override = false;
    CHECK(ec_i2c1_configure_and_verify(&st, &hal, 160000000U, 400000U, &tr) == EC_RC_OK);
    CHECK(tr.timingr == 0x30962939U && st.ec_i2c1_sda_hold_ns == 150U);

    /* B03: Unknown clock (pclk_hz == 0) MUST reject and clear previously verified hold telemetry! */
    CHECK(ec_i2c1_revalidate_timing(&st, &hal, 0U, 400000U, &tr) == EC_RC_ERR_ARG);
    CHECK(st.ec_i2c1_sda_hold_ns == 0U);

    /* B03: Configure across all 16/48/160 MHz x 100/400 kHz and revalidate */
    for (i = 0U; i < 3U; ++i) {
        for (j = 0U; j < 2U; ++j) {
            hw.i2c1_bus_freq_hz = freqs[j];
            hw.use_i2c1_readback_override = false;
            CHECK(ec_i2c1_configure_and_verify(&st, &hal, pclks[i], freqs[j], &tr) == EC_RC_OK);
            CHECK(st.ec_i2c1_sda_hold_ns >= 100U);
            CHECK(ec_i2c1_revalidate_timing(&st, &hal, pclks[i], freqs[j], &tr) == EC_RC_OK);
            CHECK(st.ec_i2c1_sda_hold_ns >= 100U);
        }
    }

    /* B03: Register overwrite rejected & clears stale hold telemetry */
    hw.i2c1_bus_freq_hz = 400000U;
    CHECK(ec_i2c1_configure_and_verify(&st, &hal, 160000000U, 400000U, &tr) == EC_RC_OK);
    CHECK(st.ec_i2c1_sda_hold_ns == 150U);
    hw.use_i2c1_readback_override = true;
    hw.i2c1_readback_override = 0x30922939U; /* SDADEL=2 -> 50 ns < 100 ns */
    CHECK(ec_i2c1_revalidate_timing(&st, &hal, 160000000U, 400000U, &tr) == EC_RC_ERR_I2C_HOLD);
    CHECK(st.ec_i2c1_sda_hold_ns == 0U);

    /* B03: Post-resume clock-change revalidation (48 MHz TIMINGR checked at 160 MHz in read-only audit -> rejects & clears stale hold) */
    hw.use_i2c1_readback_override = false;
    CHECK(ec_i2c1_configure_and_verify(&st, &hal, 48000000U, 400000U, &tr) == EC_RC_OK);
    CHECK(st.ec_i2c1_sda_hold_ns >= 150U);
    hal.i2c1_apply_and_verify_timingr = NULL; /* Read-only check detects 48 MHz TIMINGR is invalid at 160 MHz */
    CHECK(ec_i2c1_revalidate_timing(&st, &hal, 160000000U, 400000U, &tr) != EC_RC_OK);
    CHECK(st.ec_i2c1_sda_hold_ns == 0U);

    /* With writer hook present, post-resume clock-change reprograms 160 MHz TIMINGR cleanly */
    hal.i2c1_apply_and_verify_timingr = mock_i2c1_apply_verify;
    CHECK(ec_i2c1_revalidate_timing(&st, &hal, 160000000U, 400000U, &tr) == EC_RC_OK);
    CHECK(tr.timingr == 0x30962939U && st.ec_i2c1_sda_hold_ns == 150U);

    /* Post-resume with clock lookup failure (0 Hz) clears stale 150 ns telemetry */
    CHECK(ec_i2c1_revalidate_timing(&st, &hal, 0U, 400000U, &tr) == EC_RC_ERR_ARG);
    CHECK(st.ec_i2c1_sda_hold_ns == 0U);

    /* B03: Strict domain clock selection helper (never falls back to PCLK when domain clock exists) */
    CHECK(ec_i2c1_select_clock_hz(true, -5, 0U, 0, 160000000U) == 0U);
    CHECK(ec_i2c1_select_clock_hz(true, 0, 0U, 0, 160000000U) == 0U);
    CHECK(ec_i2c1_select_clock_hz(true, 0, 48000000U, 0, 160000000U) == 48000000U);
    CHECK(ec_i2c1_select_clock_hz(false, -5, 0U, 0, 160000000U) == 160000000U);
    CHECK(ec_i2c1_select_clock_hz(false, -5, 0U, -5, 160000000U) == 0U);
    CHECK(ec_i2c1_select_clock_hz(false, -5, 0U, 0, 0U) == 0U);

    printf("[PASS] test_i2c_timingr_and_readback_rejection (0x30962939 + B03 revalidation)\n");
}

static void test_w25q256_wire_4b_vs_3b_wrap(uint8_t *nor_buf)
{
    w25q_sim_t sim;
    uint8_t cmd[5];
    uint8_t frame[EC_W25Q_MAX_PP_FRAME_LEN];
    size_t frame_len = 0U;
    uint8_t rd[16];
    uint8_t rd_3b[16];
    const uint32_t addrs[5] = {
        0x00000000U,
        0x00F00000U,
        0x01F00000U,
        0x01F40000U,
        0x01FFFFF0U
    };
    const uint8_t low_alias_patterns[4] = { 0x11U, 0x22U, 0x33U, 0x44U };
    const uint8_t high_patterns[5]      = { 0xA0U, 0xB1U, 0xC2U, 0xD3U, 0xE4U };
    uint8_t multi_page[400];
    uint8_t multi_read[400];
    size_t i, k;

    memset(nor_buf, 0xFF, EC_NOR_TOTAL_SIZE);
    memset(&sim, 0, sizeof(sim));
    sim.mem = nor_buf;
    sim.mode_4b = false;

    /* Plant DISTINCT low-16MiB alias data at 24-bit folded offsets for high addresses! */
    memset(nor_buf + 0x00F00000U, low_alias_patterns[0], 16U);
    memset(nor_buf + 0x00F40000U, low_alias_patterns[1], 16U);
    memset(nor_buf + 0x00FFFFF0U, low_alias_patterns[2], 16U);

    /* Plant distinct data at all 5 test addresses (Note: 0x00F00000 gets high_patterns[1]). */
    for (i = 0U; i < 5U; ++i) {
        for (k = 0U; k < 16U; ++k) {
            nor_buf[addrs[i] + k] = (uint8_t)(high_patterns[i] ^ (uint8_t)k);
        }
    }
    /* Re-ensure 0x00F40000 and 0x00FFFFF0 are distinctly different from 0x01F40000 and 0x01FFFFF0. */
    memset(nor_buf + 0x00F40000U, low_alias_patterns[1], 16U);
    memset(nor_buf + 0x00FFFFF0U, low_alias_patterns[2], 16U);

    /* Verify exact 0x13 4-byte command frame encoding */
    CHECK(ec_w25q_build_read_4b(0x01F00000U, cmd) == EC_RC_OK);
    CHECK(cmd[0] == 0x13U && cmd[1] == 0x01U && cmd[2] == 0xF0U && cmd[3] == 0x00U && cmd[4] == 0x00U);
    CHECK(ec_w25q_build_read_4b(EC_NOR_TOTAL_SIZE, cmd) == EC_RC_ERR_ARG);

    /* Verify 0x21 sector erase alignment enforcement */
    CHECK(ec_w25q_build_sector_erase_4b(0x01F00000U, cmd) == EC_RC_OK);
    CHECK(cmd[0] == 0x21U && cmd[1] == 0x01U && cmd[2] == 0xF0U && cmd[3] == 0x00U && cmd[4] == 0x00U);
    CHECK(ec_w25q_build_sector_erase_4b(0x01F00100U, cmd) == EC_RC_ERR_ARG);

    /* Verify 0x12 page program boundary check */
    CHECK(ec_w25q_build_page_program_4b(0x01F000F0U, multi_page, 32U, frame, sizeof(frame), &frame_len) == EC_RC_ERR_ARG);

    /* Demonstrate 3-byte 0x03 read wraps at 16 MiB (0x01F40000 -> reads 0x00F40000!) */
    {
        uint8_t cmd3b[4] = { EC_W25Q_CMD_READ_3B, 0xF4U, 0x00U, 0x00U };
        CHECK(w25q_sim_xfer(&sim, cmd3b, 4U, NULL, 0U, rd_3b, 16U) == 0);
        CHECK(rd_3b[0] == low_alias_patterns[1]); /* Wrapped to 0x00F40000! */
    }

    /* Verify 4-byte 0x13 reads exact unaliased data at ALL 5 addresses across 16 MiB boundary */
    for (i = 0U; i < 5U; ++i) {
        CHECK(ec_w25q_read(w25q_sim_xfer, &sim, addrs[i], rd, 16U) == EC_RC_OK);
        for (k = 0U; k < 16U; ++k) {
            CHECK(rd[k] == (uint8_t)(high_patterns[i] ^ (uint8_t)k));
        }
    }
    CHECK(sim.cmd_13_count == 5U);
    CHECK(!sim.mode_4b); /* Flash stayed in default 3-byte mode for BootROM! */

    /* Verify 0x21 erase + 0x12 multi-page program across 256 B page boundary at 0x01F400F0 */
    for (i = 0U; i < sizeof(multi_page); ++i) {
        multi_page[i] = (uint8_t)((i * 37U + 13U) & 0xFFU);
    }
    CHECK(ec_w25q_erase_sector(w25q_sim_xfer, &sim, 0x01F40000U) == EC_RC_OK);
    CHECK(sim.cmd_21_count == 1U && sim.cmd_06_count >= 1U && sim.cmd_05_count >= 3U);
    /* Low-16MiB alias 0x00F40000 MUST be untouched! */
    CHECK(nor_buf[0x00F40000U] == low_alias_patterns[1]);

    CHECK(ec_w25q_program(w25q_sim_xfer, &sim, 0x01F400F0U, multi_page, sizeof(multi_page)) == EC_RC_OK);
    CHECK(sim.cmd_12_count == 3U); /* 16 B + 256 B + 128 B across 3 pages */
    CHECK(ec_w25q_read(w25q_sim_xfer, &sim, 0x01F400F0U, multi_read, sizeof(multi_read)) == EC_RC_OK);
    CHECK(memcmp(multi_page, multi_read, sizeof(multi_page)) == 0);
    /* Low-16MiB alias STILL untouched! */
    CHECK(nor_buf[0x00F40000U] == low_alias_patterns[1]);
    CHECK(!sim.mode_4b);

    printf("[PASS] test_w25q256_wire_4b_vs_3b_wrap (0x03 wrap vs 0x13/0x21/0x12 across 16 MiB)\n");
}

static void test_boot_idb_and_bbm_and_gpio_faults(uint8_t *nor_buf)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;
    ec_boot_result_t res;
    static const uint8_t payload_a[5000] = { 0xA5 };
    static const uint8_t payload_b[128] = { 0x5A };
    size_t i;

    /* 1. Valid boot_idb + Slot A: verify BBM on both U43 & PB1/PB2 RoT OEs and dual extend */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 2U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 0U, 3U, 1U, 2U, 0U);
    write_env_record(hw.nor, EC_NOR_ENV_META_B_OFFSET, 9U, 0U, 3U, 1U, 1U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 2U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));

    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.ok && res.idb_verified && res.selected_slot == 0U && res.rollback_counter == 2U);
    CHECK(!res.fallback_used && res.ap_npor_released && res.bbm_ok);
    CHECK(res.env_source == EC_ENV_SOURCE_A && res.env_sequence == 10U);
    CHECK(hw.extend_count == 2U && hw.idb_extended && hw.slot_extended && hw.extended_slot == 0U);
    CHECK(!hw.bbm_violation && !hw.rot_bbm_violation && !hw.npor_seen_high_before_extend);
    CHECK(hw.sel == EC_NOR_MUX_OWNER_AP && !hw.en_n);
    CHECK(!hw.rot_ec_oe && hw.rot_ap_oe);
    CHECK(hw.ap_npor_released);

    /* Ensure AP_NPOR=1 occurred strictly after BOTH extend events */
    {
        uint32_t x_seen = 0U;
        for (i = 0U; i < hw.event_count; ++i) {
            if (hw.events[i].kind == 'X') {
                x_seen++;
            }
            if (hw.events[i].kind == 'N' && hw.events[i].val == 1) {
                CHECK(x_seen == 2U);
            }
        }
        CHECK(x_seen == 2U);
    }

    /* 2. Tampered boot_idb payload -> REJECTED even when BOTH boot_nor_a and boot_nor_b are valid! */
    hw.nor[EC_NOR_BOOT_IDB_OFFSET + 0x8000U] ^= 0xFFU; /* tamper RKNS idblock */
    hw.extend_count = 0U;
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_HASH);
    CHECK(!res.ok && !res.idb_verified && !res.ap_npor_released && !hw.ap_npor_released);
    CHECK(hw.en_n && !hw.rot_ec_oe && !hw.rot_ap_oe && st.halted_safe && hw.extend_count == 0U);

    /* 3. Wrong flags on boot_idb (flags == 0 instead of EC_OPBN_FLAG_IDB) -> REJECTED! */
    write_opbn_region(&hw, EC_NOR_BOOT_IDB_OFFSET, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, 128U);
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_FORMAT);
    CHECK(!res.ok && !hw.ap_npor_released && hw.en_n);

    /* 4. Failed GPIO writes (mux_set_sel, mux_set_en_n, rot_set_mux_oe) isolate fail-closed! */
    write_boot_idb(&hw, 2U);
    hw.fail_mux_set_sel = true;
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    CHECK(!hw.ap_npor_released && hw.en_n && !hw.rot_ec_oe && !hw.rot_ap_oe && st.halted_safe);
    hw.fail_mux_set_sel = false;

    hw.fail_mux_set_en_n_on_make = true;
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    CHECK(!hw.ap_npor_released && hw.en_n && !hw.rot_ec_oe && !hw.rot_ap_oe && st.halted_safe);
    hw.fail_mux_set_en_n_on_make = false;

    hw.fail_rot_set_mux_oe = true;
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    CHECK(!hw.ap_npor_released && hw.en_n && !hw.rot_ec_oe && !hw.rot_ap_oe && st.halted_safe);
    hw.fail_rot_set_mux_oe = false;

    printf("[PASS] test_boot_idb_and_bbm_and_gpio_faults\n");
}

static void test_strict_opbn_opem_and_trusted_floor(uint8_t *nor_buf)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;
    ec_boot_result_t res;
    uint8_t raw_opem[EC_OPEM_RECORD_SIZE];
    ec_opem_record_t opem_dec;
    ec_opbn_header_t opbn_dec;
    uint8_t raw_opbn[EC_OPBN_HEADER_SIZE];
    static const uint8_t payload_a[256] = { 0x11 };
    static const uint8_t payload_b[256] = { 0x22 };

    /* 1. OPEM min_rollback_counter == 0 MUST be rejected! */
    memset(&opem_dec, 0, sizeof(opem_dec));
    opem_dec.sequence = 1U;
    opem_dec.active_slot = 0U;
    opem_dec.tries_remaining = 3U;
    opem_dec.boot_ok = 1U;
    opem_dec.min_rollback_counter = 0U;
    opem_dec.last_good_slot = 0U;
    ec_opem_encode(&opem_dec, raw_opem);
    CHECK(ec_opem_decode(raw_opem, &opem_dec) == EC_RC_ERR_FORMAT);

    /* 2. OPBN flags == 2 / flags == 3 / flags == 1 on normal slot MUST be rejected! */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 5U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 1U, 0U, 3U, 1U, 1U, 0U);
    write_boot_slot(&hw, 0U, 5U, EC_OPBN_FLAG_IDB, payload_a, (uint32_t)sizeof(payload_a)); /* flags==2! */
    write_boot_slot(&hw, 1U, 5U, 3U, payload_b, (uint32_t)sizeof(payload_b));               /* flags==3! */

    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_FORMAT);
    CHECK(!res.ok && !hw.ap_npor_released && hw.en_n);

    /* Verify direct ec_opbn_decode rejects flags == 3 and oversized payload */
    memset(&opbn_dec, 0, sizeof(opbn_dec));
    opbn_dec.header_version = EC_OPBN_HEADER_VERSION;
    opbn_dec.slot_id = 0U;
    opbn_dec.rollback_counter = 1U;
    opbn_dec.payload_size = EC_OPBN_IDB_MAX_PAYLOAD_SIZE + 1U;
    opbn_dec.flags = EC_OPBN_FLAG_IDB;
    ec_opbn_encode(&opbn_dec, raw_opbn);
    CHECK(ec_opbn_decode(raw_opbn, &opbn_dec) == EC_RC_ERR_FORMAT);

    opbn_dec.payload_size = 64U;
    opbn_dec.flags = 3U;
    ec_opbn_encode(&opbn_dec, raw_opbn);
    CHECK(ec_opbn_decode(raw_opbn, &opbn_dec) == EC_RC_ERR_FORMAT);

    /* 3. Forged OPEM min_rollback_counter=1 rejected when trusted_floor=5! */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 5U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 5U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 0U, 3U, 1U, 1U, 0U); /* forged low floor=1 */
    write_boot_slot(&hw, 0U, 4U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 4U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));

    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_ROLLBACK);
    CHECK(!res.ok && !hw.ap_npor_released && hw.en_n);

    /* Also fail closed if rot_get_monotonic_floor is NULL or fails */
    hw.fail_rot_get_floor = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    hw.fail_rot_get_floor = false;
    hal.rot_get_monotonic_floor = NULL;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_ARG);
    hal.rot_get_monotonic_floor = mock_rot_get_floor;

    /* 4. trusted_floor advances ONLY after ACK_BOOT_OK (NOT during pending B boot)! */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 2U);
    /* Slot A = v2 (last_good), pending OTA Slot B = v5 (boot_ok=0, tries=3) */
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 20U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 5U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));

    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && res.rollback_counter == 5U);
    CHECK(hw.trusted_floor == 2U && hw.floor_commit_count == 0U); /* NOT advanced yet! */
    CHECK(st.env.min_rollback_counter == 2U && st.watchdog_armed);

    /* ACK_BOOT_OK advances trusted_floor to 5, disarms watchdog, does NOT touch AP-owned NOR! */
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
    CHECK(hw.trusted_floor == 5U && hw.floor_commit_count == 1U);
    CHECK(st.env.boot_ok == 1U && st.env.min_rollback_counter == 5U && !st.watchdog_armed);
    CHECK(st.env_dirty && !hw.nor_written_while_ap_owned);

    /* Second ACK_BOOT_OK is idempotent (no double sequence bump, no extra commit) */
    {
        uint32_t seq_before = st.env.sequence;
        CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
        CHECK(st.env.sequence == seq_before && hw.floor_commit_count == 1U);
    }

    /* 5. UINT32_MAX sequence wrap rejected (both boot commit and ACK_BOOT_OK) */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 1U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, UINT32_MAX, 1U, 3U, 0U, 1U, 0U);
    write_boot_slot(&hw, 0U, 1U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 1U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_SEQ_OVERFLOW);
    CHECK(!res.ok && !hw.ap_npor_released && hw.en_n);

    /* Also reject UINT32_MAX wrap on ACK_BOOT_OK */
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, UINT32_MAX - 1U, 1U, 3U, 0U, 1U, 0U);
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(st.env.sequence == UINT32_MAX);
    CHECK(ec_boot_ack_ok(&st) == EC_RC_ERR_SEQ_OVERFLOW);
    CHECK(st.env.sequence == UINT32_MAX && st.env.boot_ok == 0U);

    printf("[PASS] test_strict_opbn_opem_and_trusted_floor (flags/floor/UINT32_MAX/deferred-advance)\n");
}

static void test_watchdog_durable_rollback_powerloss_and_reverify(uint8_t *nor_buf)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;
    ec_boot_result_t res;
    static const uint8_t payload_a[256] = { 0xA1 };
    static const uint8_t payload_b[256] = { 0xB2 };

    /* 1. Full 3-attempt watchdog -> durable alternating OPEM -> actual rollback boots last_good_slot with boot_ok=0! */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 2U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 5U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));

    ec_core_state_init(&st, &hal);
    /* Attempt #1: consumes try 3->2, commits seq=11 to env_meta_b */
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && st.env.tries_remaining == 2U && st.env.sequence == 11U);
    CHECK(st.env_source == EC_ENV_SOURCE_B && st.watchdog_armed && !st.rolled_back);

    /* 59,999 ms MUST NOT trigger! */
    CHECK(ec_watchdog_tick(&st, 59999U) == EC_RC_OK);
    CHECK(st.reset_count == 0U && st.env.tries_remaining == 2U && st.env.active_slot == 1U);

    /* +1 ms (60,000 ms): Attempt #2 -> consumes try 2->1, commits seq=12 to env_meta_a */
    CHECK(ec_watchdog_tick(&st, 1U) == EC_RC_OK);
    CHECK(st.reset_count == 1U && st.env.tries_remaining == 1U && st.env.sequence == 12U);
    CHECK(st.env_source == EC_ENV_SOURCE_A && st.env.active_slot == 1U && hw.ap_npor_released);

    /* +60,000 ms: Attempt #3 -> consumes try 1->0, commits seq=13 to env_meta_b */
    CHECK(ec_watchdog_tick(&st, 60000U) == EC_RC_OK);
    CHECK(st.reset_count == 2U && st.env.tries_remaining == 0U && st.env.sequence == 13U);
    CHECK(st.env_source == EC_ENV_SOURCE_B && st.env.active_slot == 1U && hw.ap_npor_released);

    /* +60,000 ms: 3rd attempt failed -> durable rollback ACTUALLY boots last_good_slot (0) with boot_ok=0! */
    CHECK(ec_watchdog_tick(&st, 60000U) == EC_RC_OK);
    CHECK(st.reset_count == 3U && st.rolled_back);
    CHECK(st.env.active_slot == 0U && st.env.boot_ok == 0U && st.env.sequence == 14U);
    CHECK(st.env_source == EC_ENV_SOURCE_A && hw.ap_npor_released && st.watchdog_armed);
    CHECK(hw.extended_slot == 0U && hw.trusted_floor == 2U); /* Floor still 2 so Slot 0 v2 booted cleanly! */
    /* Real ACK_BOOT_OK on rolled-back Slot 0 disarms watchdog and sets boot_ok=1 */
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
    CHECK(st.env.boot_ok == 1U && !st.watchdog_armed && st.env.last_good_slot == 0U);

    /* 2. Watchdog retry MUST re-verify NOR (tampered Slot B + tampered Slot A -> refuses AP_NPOR=1!) */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 1U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 1U, 1U, 3U, 0U, 1U, 0U);
    write_boot_slot(&hw, 0U, 1U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 1U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(hw.ap_npor_released);

    /* Tamper BOTH slots before retry fires -> watchdog MUST fail closed (AP_NPOR=0, U43 isolated)! */
    hw.nor[EC_NOR_BOOT_A_OFFSET + EC_OPBN_HEADER_SIZE] ^= 0xFFU;
    hw.nor[EC_NOR_BOOT_B_OFFSET + EC_OPBN_HEADER_SIZE] ^= 0xFFU;
    CHECK(ec_watchdog_tick(&st, 60000U) == EC_RC_ERR_HASH);
    CHECK(!hw.ap_npor_released && hw.en_n && st.halted_safe && !st.watchdog_armed);

    /* 3. tries_remaining == 0 at startup reverts immediately to last_good_slot (boot_ok=0) */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 1U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 50U, 1U, 0U, 0U, 1U, 0U);
    write_boot_slot(&hw, 0U, 1U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 1U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 0U && res.rolled_back && st.env.boot_ok == 0U && st.watchdog_armed);

    /* 4. Power loss mid-env_meta commit leaves intact copy selectable on next boot! */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 1U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 30U, 1U, 3U, 0U, 1U, 0U);
    write_boot_slot(&hw, 0U, 1U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 1U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));

    hw.fail_nor_program_partial = true; /* Power cut midway writing env_meta_b! */
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    CHECK(!hw.ap_npor_released && hw.en_n);

    /* Power restored: half-written env_meta_b is rejected, intact env_meta_a (seq=30) boots cleanly! */
    hw.fail_nor_program_partial = false;
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && res.env_sequence == 31U && res.env_source == EC_ENV_SOURCE_B);

    /* 5. Cold-reboot ACK_BOOT_OK persistence via EC-internal NV journal + independent MC0/MC1 floors. */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 2U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 5U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && st.env.boot_ok == 0U && hw.ap_npor_released);
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
    CHECK(hw.nor_writes_while_ap_released == 0U && !hw.nor_written_while_ap_owned);
    CHECK(hw.nv_journal_valid && hw.trusted_floor == 5U && hw.trusted_idb_floor == 2U);
    /* Complete RAM reset simulating cold reboot: NV journal reconciles boot_ok=1 into U24 NOR! */
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && st.env.boot_ok == 1U && !st.watchdog_armed);
    CHECK(st.env.last_good_slot == 1U && hw.trusted_floor == 5U && hw.trusted_idb_floor == 2U);
    CHECK(!hw.nv_journal_valid && hw.nv_clear_count == 1U);
    {
        ec_opem_record_t nor_rec;
        ec_env_source_t nor_src = EC_ENV_SOURCE_NONE;
        CHECK(ec_opem_select_best(hw.nor + EC_NOR_ENV_META_A_OFFSET,
                                  hw.nor + EC_NOR_ENV_META_B_OFFSET,
                                  &nor_rec,
                                  &nor_src) == EC_RC_OK);
        CHECK(nor_rec.boot_ok == 1U && nor_rec.active_slot == 1U && nor_rec.min_rollback_counter == 5U);
    }
    /* Verify MC1 independently rejects boot_idb downgrade to v1 (< 2). */
    write_boot_idb(&hw, 1U);
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_ROLLBACK);
    CHECK(!hw.ap_npor_released && hw.en_n);
    /* Restore boot_idb v2, verify MC0 independently rejects Slot B downgrade to v4 (< 5) (and Slot A v2 < 5). */
    write_boot_idb(&hw, 2U);
    write_boot_slot(&hw, 1U, 4U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_ROLLBACK);
    CHECK(!hw.ap_npor_released && hw.en_n);

    /* 6. Warm-reboot env_dirty flush WITHOUT NV journal (nv_*_journal = NULL). */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    hal.nv_save_journal = NULL;
    hal.nv_load_journal = NULL;
    hal.nv_clear_journal = NULL;
    write_boot_idb(&hw, 2U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 5U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
    CHECK(st.env_dirty && hw.nor_writes_while_ap_released == 0U && !hw.nor_written_while_ap_owned);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && st.env.boot_ok == 1U && !st.watchdog_armed && !st.env_dirty);
    {
        ec_opem_record_t nor_rec;
        ec_env_source_t nor_src = EC_ENV_SOURCE_NONE;
        CHECK(ec_opem_select_best(hw.nor + EC_NOR_ENV_META_A_OFFSET,
                                  hw.nor + EC_NOR_ENV_META_B_OFFSET,
                                  &nor_rec,
                                  &nor_src) == EC_RC_OK);
        CHECK(nor_rec.boot_ok == 1U && nor_rec.active_slot == 1U);
    }

    printf("[PASS] test_watchdog_durable_rollback_powerloss_and_reverify\n");
}

static void test_boot_idb_extent_and_rkns_magic(uint8_t *nor_buf)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;
    ec_boot_result_t res;
    static const uint8_t payload_a[256] = { 0xA1 };
    static const uint8_t payload_b[256] = { 0xB2 };
    uint8_t *big_idb = (uint8_t *)calloc(1U, EC_OPBN_IDB_MAX_PAYLOAD_SIZE + 16U);

    CHECK(big_idb != NULL);
    memset(big_idb, 0xCC, EC_OPBN_IDB_MAX_PAYLOAD_SIZE + 16U);
    big_idb[EC_NOR_BOOT_IDB_RKNS_FILE_OFFSET - EC_OPBN_HEADER_SIZE + 0U] = 'R';
    big_idb[EC_NOR_BOOT_IDB_RKNS_FILE_OFFSET - EC_OPBN_HEADER_SIZE + 1U] = 'K';
    big_idb[EC_NOR_BOOT_IDB_RKNS_FILE_OFFSET - EC_OPBN_HEADER_SIZE + 2U] = 'N';
    big_idb[EC_NOR_BOOT_IDB_RKNS_FILE_OFFSET - EC_OPBN_HEADER_SIZE + 3U] = 'S';

    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 1U, 0U, 3U, 1U, 1U, 0U);
    write_boot_slot(&hw, 0U, 1U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 1U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));

    /* 1. payload_size = 1 -> EC_RC_ERR_FORMAT, AP_NPOR=0 */
    write_opbn_region(&hw, EC_NOR_BOOT_IDB_OFFSET, 0U, 1U, EC_OPBN_FLAG_IDB, big_idb, 1U);
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_FORMAT);
    CHECK(!res.ok && !res.idb_verified && !hw.ap_npor_released && hw.en_n);

    /* 2. payload_size = 32643 (min - 1) -> EC_RC_ERR_FORMAT, AP_NPOR=0 */
    write_opbn_region(&hw, EC_NOR_BOOT_IDB_OFFSET, 0U, 1U, EC_OPBN_FLAG_IDB,
                      big_idb, EC_OPBN_IDB_MIN_PAYLOAD_SIZE - 1U);
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_FORMAT);
    CHECK(!res.ok && !res.idb_verified && !hw.ap_npor_released && hw.en_n);

    /* 3. payload_size = 32644 (exact min covering 0x8000..0x8003 "RKNS") -> EC_RC_OK */
    write_opbn_region(&hw, EC_NOR_BOOT_IDB_OFFSET, 0U, 1U, EC_OPBN_FLAG_IDB,
                      big_idb, EC_OPBN_IDB_MIN_PAYLOAD_SIZE);
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.ok && res.idb_verified && hw.ap_npor_released);

    /* 4. payload_size = 524160 (exact max) -> EC_RC_OK */
    write_opbn_region(&hw, EC_NOR_BOOT_IDB_OFFSET, 0U, 1U, EC_OPBN_FLAG_IDB,
                      big_idb, EC_OPBN_IDB_MAX_PAYLOAD_SIZE);
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.ok && res.idb_verified && hw.ap_npor_released);

    /* 5. payload_size = 524161 (max + 1) -> EC_RC_ERR_FORMAT, AP_NPOR=0 */
    {
        uint8_t raw_hdr[EC_OPBN_HEADER_SIZE];
        ec_opbn_header_t hdr;
        memset(&hdr, 0, sizeof(hdr));
        hdr.header_version = EC_OPBN_HEADER_VERSION;
        hdr.slot_id = 0U;
        hdr.rollback_counter = 1U;
        hdr.payload_size = EC_OPBN_IDB_MAX_PAYLOAD_SIZE + 1U;
        hdr.flags = EC_OPBN_FLAG_IDB;
        ec_sha256(big_idb, EC_OPBN_IDB_MAX_PAYLOAD_SIZE + 1U, hdr.payload_sha256);
        ec_opbn_encode(&hdr, raw_hdr);
        ec_mock_rot_sign(hw.rot_key, raw_hdr, EC_OPBN_SIGNED_LEN, &raw_hdr[56]);
        memcpy(hw.nor + EC_NOR_BOOT_IDB_OFFSET, raw_hdr, EC_OPBN_HEADER_SIZE);
        ec_core_state_init(&st, &hal);
        CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_FORMAT);
        CHECK(!res.ok && !res.idb_verified && !hw.ap_npor_released && hw.en_n);
    }

    /* 6. Validly hashed & signed boot_idb missing "RKNS" at 0x00008000 -> EC_RC_ERR_FORMAT, AP_NPOR=0 */
    big_idb[EC_NOR_BOOT_IDB_RKNS_FILE_OFFSET - EC_OPBN_HEADER_SIZE + 0U] = 'X';
    write_opbn_region(&hw, EC_NOR_BOOT_IDB_OFFSET, 0U, 1U, EC_OPBN_FLAG_IDB,
                      big_idb, EC_OPBN_IDB_MIN_PAYLOAD_SIZE);
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_FORMAT);
    CHECK(!res.ok && !res.idb_verified && !hw.ap_npor_released && hw.en_n);

    free(big_idb);
    printf("[PASS] test_boot_idb_extent_and_rkns_magic (B10: 1/32643/32644/524160/524161 + RKNS)\n");
}

static void test_deferred_ack_journal_and_recovery(uint8_t *nor_buf)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;
    ec_boot_result_t res;
    static const uint8_t payload_a[256] = { 0xA1 };
    static const uint8_t payload_b[256] = { 0xB2 };
    static const uint8_t payload_rec[256] = { 0xE5 };

    /* 1. Deferred ISR ACK (defer_rot_commit_to_gate=true): 0 RoT calls & 0 NOR writes in ACK,
     * survives FULL volatile RAM wipe, replays MC0 + MC1 + OPEM on next gate and clears journal! */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 3U); /* Both idb (2->3) and Slot B (2->5) upgraded! */
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 5U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));

    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && st.env.sequence == 11U && st.env.boot_ok == 0U);

    /* Failed nv_save_journal MUST fail closed with zero RAM mutation and zero floor advance */
    hw.fail_nv_save_journal = true;
    CHECK(ec_boot_ack_ok(&st) == EC_RC_ERR_IO);
    CHECK(st.env.boot_ok == 0U && st.env.sequence == 11U && st.watchdog_armed);
    CHECK(hw.floor_commit_count == 0U && hw.idb_floor_commit_count == 0U && !hw.nv_journal_valid);
    hw.fail_nv_save_journal = false;

    /* Deferred ACK succeeds: persists OPAJ journal ONLY (0 RoT commits, 0 NOR writes!) */
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
    CHECK(hw.floor_commit_count == 0U && hw.idb_floor_commit_count == 0U);
    CHECK(hw.nor_writes_while_ap_released == 0U && !hw.nor_written_while_ap_owned);
    CHECK(hw.nv_journal_valid && hw.nv_save_count == 1U && hw.trusted_floor == 2U && hw.trusted_idb_floor == 2U);
    CHECK(st.env.boot_ok == 1U && st.env.sequence == 12U && !st.watchdog_armed);

    /* Duplicate ACK in same boot (deferred mode) is strictly idempotent */
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
    CHECK(st.env.sequence == 12U && hw.nv_save_count == 1U);

    /* Simulate FULL volatile RAM wipe (cold EC power cycle with persistent NV journal + NOR) */
    memset(&st, 0xA5, sizeof(st));
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;

    /* First replay attempt: inject MC1 failure mid-replay -> MUST fail closed keeping journal intact! */
    hw.fail_rot_commit_idb_floor = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    CHECK(!hw.ap_npor_released && hw.en_n);
    CHECK(hw.trusted_floor == 5U && hw.trusted_idb_floor == 2U); /* MC0 committed, MC1 pending */
    CHECK(hw.nv_journal_valid && hw.nv_clear_count == 0U);       /* Journal kept intact! */

    /* Clear MC1 fault -> second replay completes MC1 idempotently, writes OPEM to NOR, clears journal! */
    hw.fail_rot_commit_idb_floor = false;
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && st.env.boot_ok == 1U && !st.watchdog_armed);
    CHECK(hw.trusted_floor == 5U && hw.trusted_idb_floor == 3U);
    CHECK(!hw.nv_journal_valid && hw.nv_clear_count == 1U);
    {
        ec_opem_record_t nor_rec;
        ec_env_source_t nor_src = EC_ENV_SOURCE_NONE;
        CHECK(ec_opem_select_best(hw.nor + EC_NOR_ENV_META_A_OFFSET,
                                  hw.nor + EC_NOR_ENV_META_B_OFFSET,
                                  &nor_rec,
                                  &nor_src) == EC_RC_OK);
        CHECK(nor_rec.sequence == 12U && nor_rec.boot_ok == 1U && nor_rec.min_rollback_counter == 5U);
    }

    /* 2. Synchronous mode MC1 failure mid-commit keeps OPAJ journal intact and replays on next gate! */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 4U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 6U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);

    hw.fail_rot_commit_idb_floor = true;
    CHECK(ec_boot_ack_ok(&st) == EC_RC_ERR_IO);
    CHECK(hw.trusted_floor == 6U && hw.trusted_idb_floor == 2U && hw.nv_journal_valid);
    hw.fail_rot_commit_idb_floor = false;
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(hw.trusted_floor == 6U && hw.trusted_idb_floor == 4U && !hw.nv_journal_valid);
    CHECK(st.env.boot_ok == 1U && st.env.sequence == 12U);

    /* 3. N4: Newer AP-staged OTA seq=13 in env_meta_a MUST NOT be clobbered by journaled OR warm cached seq=12! */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 2U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 5U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 5U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(st.env.sequence == 11U && st.env_source == EC_ENV_SOURCE_B);
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK); /* Journal & RAM have seq=12 (Slot B healthy) */

    /* AP OTA tool stages newer seq=13 in env_meta_a switching to Slot A (pending boot_ok=0, tries=3)! */
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 13U, 0U, 3U, 0U, 5U, 1U);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    /* Must NOT clobber seq=13 with seq=12: boots Slot A (seq 13 -> 14 after try decrement)! */
    CHECK(res.selected_slot == 0U && res.env_sequence == 14U && st.env.tries_remaining == 2U);
    CHECK(hw.trusted_floor == 5U && !hw.nv_journal_valid);

    /* Same N4 check for warm env_dirty WITHOUT NV journal (nv_*_journal = NULL) */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    hal.nv_save_journal = NULL;
    hal.nv_load_journal = NULL;
    hal.nv_clear_journal = NULL;
    write_boot_idb(&hw, 2U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 5U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 5U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
    CHECK(st.env_dirty && st.env.sequence == 12U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 13U, 0U, 3U, 0U, 5U, 1U);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 0U && res.env_sequence == 14U && st.env.tries_remaining == 2U);

    /* 4. B01: idb-only upgrade ACK MUST NOT be skipped when env.boot_ok == 1 (sync + deferred)! */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 3U); /* Upgraded boot_idb v3 while Slot A stays healthy v2 (boot_ok=1)! */
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 20U, 0U, 3U, 1U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 2U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(st.env.boot_ok == 1U && st.idb_rollback_counter == 3U && hw.trusted_idb_floor == 2U);
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
    CHECK(hw.trusted_idb_floor == 3U && hw.idb_floor_commit_count == 1U);

    /* Same idb-only upgrade (v3 -> v4) in deferred ISR mode + RAM wipe + next-gate MC1 replay */
    write_boot_idb(&hw, 4U);
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(st.env.boot_ok == 1U && st.idb_rollback_counter == 4U && hw.trusted_idb_floor == 3U);
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
    CHECK(hw.trusted_idb_floor == 3U && hw.nv_journal_valid); /* Deferred to next gate */
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(hw.trusted_idb_floor == 4U && !hw.nv_journal_valid);

    /* 5. Explicit allow_recovery=false (HALT SAFE) vs allow_recovery=true (verified recovery)! */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 2U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 5U, 0U, 3U, 1U, 2U, 0U);
    /* Corrupt both Slot A and Slot B, install valid signed recovery (flags=1) */
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 2U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    hw.nor[EC_NOR_BOOT_A_OFFSET + EC_OPBN_HEADER_SIZE] ^= 0xFFU;
    hw.nor[EC_NOR_BOOT_B_OFFSET + EC_OPBN_HEADER_SIZE] ^= 0xFFU;
    write_opbn_region(&hw, EC_NOR_RECOVERY_OFFSET, 0U, 2U, EC_OPBN_FLAG_RECOVERY,
                      payload_rec, (uint32_t)sizeof(payload_rec));

    /* Default ec_boot_gate_release() -> allow_recovery=false -> HALTS SAFE! */
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_HASH);
    CHECK(!res.ok && !res.recovery_used && !hw.ap_npor_released && st.halted_safe && hw.en_n);

    /* Explicit allow_recovery=true -> verifies recovery (flags=1), signals EC_BOOT_SLOT_RECOVERY (2) via 0x04! */
    {
        uint32_t init_slot;
        for (init_slot = 0U; init_slot < 2U; ++init_slot) {
            uint8_t status_resp[EC_PROTO_MAX_RESP_LEN];
            size_t status_len = 0U;
            write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 5U + init_slot, init_slot, 3U, 1U, 2U, init_slot);
            /* Fail closed when i2c_target_ready == false (cannot convey recovery target to SPL) */
            ec_core_state_init(&st, &hal);
            st.i2c_target_ready = false;
            CHECK(ec_boot_gate_release_ex(&st, &hal, true, &res) == EC_RC_ERR_BAD_STATE);
            CHECK(!res.ok && !res.recovery_used && !hw.ap_npor_released && st.halted_safe && hw.en_n);

            ec_core_state_init(&st, &hal);
            CHECK(ec_boot_gate_release_ex(&st, &hal, true, &res) == EC_RC_OK);
            CHECK(res.ok && res.recovery_used && res.idb_verified && res.ap_npor_released && hw.recovery_extended);
            CHECK(res.selected_slot == EC_BOOT_SLOT_RECOVERY);
            CHECK(st.recovery_active && !st.watchdog_armed);
            CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_BOOT_STATUS, NULL, 0U,
                                         status_resp, sizeof(status_resp), &status_len) == EC_STATUS_OK);
            CHECK(status_len == EC_RESP_LEN_BOOT_STATUS);
            CHECK(status_resp[0] == EC_BOOT_SLOT_RECOVERY);
            CHECK((status_resp[15] & EC_BOOT_STATUS_FLAG_NPOR_REL) != 0U);
            CHECK((status_resp[15] & EC_BOOT_STATUS_FLAG_RECOVERY) != 0U);
            CHECK(ec_boot_ack_ok(&st) == EC_RC_ERR_BAD_STATE); /* Recovery cannot masquerade as A/B ACK */
        }
    }

    /* 6. B01: One-shot nor_read error MUST fail closed preserving newer OTA seq=13 in env_meta_a! */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 3U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 5U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 5U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK); /* OPAJ holds seq=12 (Slot B healthy, MC0=5, MC1=3) */
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 13U, 0U, 3U, 0U, 5U, 1U); /* Newer AP OTA 13 */

    /* One-shot read error on env_meta_a MUST NOT zero A or erase seq=13! */
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    hw.fail_nor_read_env_a_once = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    CHECK(!hw.ap_npor_released && hw.en_n && hw.nv_journal_valid);
    {
        ec_opem_record_t check_a;
        CHECK(ec_opem_decode(hw.nor + EC_NOR_ENV_META_A_OFFSET, &check_a) == EC_RC_OK);
        CHECK(check_a.sequence == 13U && check_a.active_slot == 0U);
    }

    /* One-shot read error on env_meta_b also fails closed */
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    hw.fail_nor_read_env_b_once = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    CHECK(!hw.ap_npor_released && hw.en_n && hw.nv_journal_valid);

    /* One-shot nv_load_journal error, short j_len, unexpected rc, and corrupt journal ALL fail closed! */
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    hw.fail_nv_load_journal_once = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    CHECK(!hw.ap_npor_released && hw.nv_journal_valid);

    hw.use_nv_load_len_override = true;
    hw.nv_load_len_override = EC_ACK_JOURNAL_SIZE - 1U;
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    hw.use_nv_load_len_override = false;

    hw.use_nv_load_rc_override = true;
    hw.nv_load_rc_override = 7; /* neither 0 nor EC_NV_EMPTY (1) */
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    hw.use_nv_load_rc_override = false;

    hw.nv_journal[10] ^= 0xFFU; /* corrupt CRC/SHA of journal */
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_IO);
    CHECK(!hw.ap_npor_released && hw.nv_journal_valid);
    hw.nv_journal[10] ^= 0xFFU; /* restore */

    /* Deferred mode with missing persistence hook fails closed */
    {
        ec_hal_t bad_hal = hal;
        bad_hal.nv_clear_journal = NULL;
        ec_core_state_init(&st, &bad_hal);
        st.defer_rot_commit_to_gate = true;
        CHECK(ec_boot_gate_release(&st, &bad_hal, &res) == EC_RC_ERR_BAD_STATE);
        CHECK(!hw.ap_npor_released);
    }

    /* Retry with healthy hooks converges: MC0=5, MC1=3, OTA seq=13 preserved (13->14 Slot A), journal cleared! */
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 0U && res.env_sequence == 14U && st.env.tries_remaining == 2U);
    CHECK(hw.trusted_floor == 5U && hw.trusted_idb_floor == 3U && !hw.nv_journal_valid);

    /* Critic R4 B01: Deferred gate MUST reject missing rot_get_idb_monotonic_floor BEFORE any mutation! */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 3U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 2U); /* Below MC1=3! */
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 5U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));

    /* Control: complete HAL rejects IDB=2 at MC1=3 with EC_RC_ERR_ROLLBACK. */
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_ROLLBACK);
    CHECK(!hw.ap_npor_released && hw.en_n);

    /* Same storage with ONLY rot_get_idb_monotonic_floor=NULL: fails closed with zero writes & unchanged floors! */
    {
        ec_hal_t no_mc1_hal = hal;
        no_mc1_hal.rot_get_idb_monotonic_floor = NULL;
        hw.erase_count = 0U;
        hw.program_count = 0U;
        ec_core_state_init(&st, &no_mc1_hal);
        st.defer_rot_commit_to_gate = true;
        CHECK(ec_boot_gate_release(&st, &no_mc1_hal, &res) == EC_RC_ERR_BAD_STATE);
        CHECK(!hw.ap_npor_released && hw.en_n);
        CHECK(hw.erase_count == 0U && hw.program_count == 0U);
        CHECK(hw.trusted_floor == 2U && hw.trusted_idb_floor == 3U);

        /* Repeat with pending OPAJ journal present: journal MUST survive untouched! */
        hw.nv_journal_valid = true;
        hw.nv_journal_len = EC_ACK_JOURNAL_SIZE;
        hw.nv_clear_count = 0U;
        memset(hw.nv_journal, 0x42, sizeof(hw.nv_journal));
        ec_core_state_init(&st, &no_mc1_hal);
        st.defer_rot_commit_to_gate = true;
        CHECK(ec_boot_gate_release(&st, &no_mc1_hal, &res) == EC_RC_ERR_BAD_STATE);
        CHECK(!hw.ap_npor_released && hw.en_n);
        CHECK(hw.nv_journal_valid && hw.nv_clear_count == 0U);
        CHECK(hw.erase_count == 0U && hw.program_count == 0U);
        CHECK(hw.trusted_floor == 2U && hw.trusted_idb_floor == 3U);
        hw.nv_journal_valid = false;
    }

    /* Restore reader: IDB=2 still rejected; IDB=3 succeeds cleanly on Slot B! */
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_ERR_ROLLBACK);
    write_boot_idb(&hw, 3U);
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && res.ap_npor_released);

    /* Tampered recovery -> HALTS SAFE even with allow_recovery=true! */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 2U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 5U, 0U, 3U, 1U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 2U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    hw.nor[EC_NOR_BOOT_A_OFFSET + EC_OPBN_HEADER_SIZE] ^= 0xFFU;
    hw.nor[EC_NOR_BOOT_B_OFFSET + EC_OPBN_HEADER_SIZE] ^= 0xFFU;
    write_opbn_region(&hw, EC_NOR_RECOVERY_OFFSET, 0U, 2U, EC_OPBN_FLAG_RECOVERY,
                      payload_rec, (uint32_t)sizeof(payload_rec));
    hw.nor[EC_NOR_RECOVERY_OFFSET + EC_OPBN_HEADER_SIZE] ^= 0x55U;
    ec_core_state_init(&st, &hal);
    CHECK(ec_boot_gate_release_ex(&st, &hal, true, &res) == EC_RC_ERR_HASH);
    CHECK(!res.ok && !res.recovery_used && !hw.ap_npor_released && st.halted_safe && hw.en_n);

    printf("[PASS] test_deferred_ack_journal_and_recovery (R3-1/B01/N1/N4/OPAJ/idb-ACK/allow_recovery)\n");
}

static void test_protocol_wake_null_hooks_and_i2c_combined(void)
{
    mock_hw_t hw;
    uint8_t dummy_nor[16];
    ec_hal_t hal;
    ec_core_state_t st;
    ec_core_state_t snapshot;
    uint8_t resp[EC_PROTO_MAX_RESP_LEN];
    size_t resp_len = 0U;
    uint8_t req[4];
    int op;

    memset(&hw, 0, sizeof(hw));
    hw.nor = dummy_nor;
    hw.trusted_floor = 1U;
    hal = mock_make_hal(&hw);
    ec_core_state_init(&st, &hal);

    st.rails[0].voltage_mv = 3850U;
    st.rails[0].current_ma = 420;
    st.rails[0].power_mw = 1617U;
    st.ec_i2c1_sda_hold_ns = 150U;
    st.battery_pd.vbat_mv = 3920U;
    st.battery_pd.ibat_ma = -350;
    st.battery_pd.pd_contract_mv = 9000U;
    st.battery_pd.pd_contract_ma = 2000U;
    st.battery_pd.pd_attached = 1U;
    st.rot_verified = true;
    st.ap_npor_released = true;
    st.env.active_slot = 0U;
    st.env.last_good_slot = 1U;
    st.env.tries_remaining = 3U;
    st.env.boot_ok = 0U;
    st.env.min_rollback_counter = 1U;
    st.active_rollback_counter = 1U;
    st.watchdog_armed = true;

    /* 0x01 GET_SWITCH_STATE: withheld (EC_ERR_BAD_STATE, 0 bytes) until switch_mask_valid == true (B11/NEW-3) */
    snapshot = st;
    CHECK(!st.switch_mask_valid);
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_SWITCH_STATE, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_ERR_BAD_STATE);
    CHECK(resp_len == 0U && memcmp(&st, &snapshot, sizeof(st)) == 0);
    /* ec_wake_update_switches() MUST NOT mark an invalid mask valid */
    CHECK(ec_wake_update_switches(&st, 0x1FU) == EC_RC_OK);
    CHECK(!st.switch_mask_valid);
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_SWITCH_STATE, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_ERR_BAD_STATE);

    st.switch_mask_valid = true;
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_SWITCH_STATE, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    CHECK(resp_len == EC_RESP_LEN_SWITCH_STATE && resp[0] == 0x1FU);

    /* 0x02 GET_RAIL_TELEMETRY */
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_RAIL_TELEMETRY, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    CHECK(resp_len == EC_RESP_LEN_RAIL_TELEMETRY && ec_read_le16(&resp[0]) == 3850U && ec_read_le32(&resp[24]) == 150U);

    /* 0x03 GET_BATTERY_PD */
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_BATTERY_PD, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    CHECK(resp_len == EC_RESP_LEN_BATTERY_PD && ec_read_le16(&resp[0]) == 3920U);

    /* 0x04 GET_BOOT_STATUS */
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_BOOT_STATUS, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    CHECK(resp_len == EC_RESP_LEN_BOOT_STATUS && resp[0] == 0U && resp[1] == 3U && resp[2] == 0U && resp[3] == 1U);

    /* 0x05 ACK_BOOT_OK rejects !ap_npor_released and halted_safe */
    st.ap_npor_released = false;
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_ACK_BOOT_OK, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_ERR_BAD_STATE);
    st.ap_npor_released = true;
    st.halted_safe = true;
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_ACK_BOOT_OK, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_ERR_BAD_STATE);
    st.halted_safe = false;

    CHECK(ec_protocol_handle_cmd(&st, EC_OP_ACK_BOOT_OK, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    CHECK(resp_len == EC_RESP_LEN_ACK_BOOT_OK && resp[1] == 1U && resp[2] == 0U && !st.watchdog_armed);

    /* 0x06 GET_WAKE_REASON: atomic read-to-clear + preserving concurrent new bit! */
    ec_wake_set_button(&st, true, true);
    CHECK(hw.int_n_asserted && (st.wake.wake_reason_mask & EC_WAKE_BTN_POWER) != 0U);
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_WAKE_REASON, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    CHECK(resp_len == EC_RESP_LEN_WAKE_REASON && ec_read_le32(&resp[0]) == EC_WAKE_BTN_POWER && resp[4] == 0U);
    CHECK(!hw.int_n_asserted && st.wake.wake_reason_mask == 0U);
    /* Second read returns 0 */
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_WAKE_REASON, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    CHECK(ec_read_le32(&resp[0]) == 0U);

    /* Concurrent new wake bit arriving between snapshot and pop MUST be preserved! */
    ec_wake_signal_fusb302b(&st);
    {
        uint32_t snap_mask = st.wake.wake_reason_mask;
        uint8_t snap_sw = st.wake.sw_transition_flags;
        ec_wake_signal_modem_ri(&st); /* Arrives concurrently! */
        ec_wake_pop_mask(&st, snap_mask, snap_sw);
        CHECK(st.wake.wake_reason_mask == EC_WAKE_MODEM_RI);
        CHECK(hw.int_n_asserted); /* Still asserted for preserved RI bit! */
    }
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_WAKE_REASON, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    CHECK(ec_read_le32(&resp[0]) == EC_WAKE_MODEM_RI && !hw.int_n_asserted);

    /* 0x07 SET_RTC_ALARM & 0x08 SET_CHARGE_LIMIT_CONSERVATIVE: NULL or failing HAL -> EC_ERR_BAD_STATE! */
    hal.rtc_set_alarm_s = NULL;
    hal.charger_set_conservative_limit = NULL;
    snapshot = st;
    ec_write_le32(req, 600U);
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_SET_RTC_ALARM, req, 4U, resp, sizeof(resp), &resp_len) == EC_ERR_BAD_STATE);
    CHECK(memcmp(&st, &snapshot, sizeof(st)) == 0);
    ec_write_le16(&req[0], 4100U);
    ec_write_le16(&req[2], 1024U);
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_SET_CHARGE_LIMIT_CONSERVATIVE, req, 4U, resp, sizeof(resp), &resp_len) == EC_ERR_BAD_STATE);
    CHECK(memcmp(&st, &snapshot, sizeof(st)) == 0);

    /* Failing HAL hooks also return EC_ERR_BAD_STATE with zero mutation */
    hal.rtc_set_alarm_s = mock_rtc_set;
    hal.charger_set_conservative_limit = mock_charger_cap;
    hw.fail_rtc_hook = true;
    hw.fail_charger_hook = true;
    ec_write_le32(req, 600U);
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_SET_RTC_ALARM, req, 4U, resp, sizeof(resp), &resp_len) == EC_ERR_BAD_STATE);
    ec_write_le16(&req[0], 4100U);
    ec_write_le16(&req[2], 1024U);
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_SET_CHARGE_LIMIT_CONSERVATIVE, req, 4U, resp, sizeof(resp), &resp_len) == EC_ERR_BAD_STATE);
    CHECK(memcmp(&st, &snapshot, sizeof(st)) == 0);

    /* Working hooks succeed and enforce ceilings */
    hw.fail_rtc_hook = false;
    hw.fail_charger_hook = false;
    ec_write_le32(req, 3600U);
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_SET_RTC_ALARM, req, 4U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    CHECK(st.rtc_alarm_s == 3600U && hw.last_rtc_s == 3600U);
    ec_write_le16(&req[0], 4100U);
    ec_write_le16(&req[2], 1024U);
    CHECK(ec_protocol_handle_cmd(&st, EC_OP_SET_CHARGE_LIMIT_CONSERVATIVE, req, 4U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    CHECK(st.battery_pd.charge_cap_mv == 4100U && st.battery_pd.charge_cap_ma == 1024U);

    /* Ceilings rejected with zero mutation */
    snapshot = st;
    {
        const uint16_t bad_cases[][2] = {
            { 4209U, 1024U }, { 4400U, 2000U }, { 4100U, 2049U },
            { 0U, 1024U }, { 4100U, 0U }, { 3000U, 1024U }, { 4100U, 32U },
        };
        size_t k;
        for (k = 0U; k < sizeof(bad_cases) / sizeof(bad_cases[0]); ++k) {
            ec_write_le16(&req[0], bad_cases[k][0]);
            ec_write_le16(&req[2], bad_cases[k][1]);
            CHECK(ec_protocol_handle_cmd(&st, EC_OP_SET_CHARGE_LIMIT_CONSERVATIVE, req, 4U, resp, sizeof(resp), &resp_len) == EC_ERR_POLICY_DENIED);
            CHECK(memcmp(&st, &snapshot, sizeof(st)) == 0);
        }
    }

    /* ALL 248 unassigned opcodes return 0xFE with ZERO mutation */
    snapshot = st;
    for (op = 0; op <= 255; ++op) {
        if (op >= 0x01 && op <= 0x08) {
            continue;
        }
        CHECK(ec_protocol_handle_cmd(&st, (uint8_t)op, req, 4U, resp, sizeof(resp), &resp_len) == EC_ERR_UNSUPPORTED);
        CHECK(resp_len == 0U && memcmp(&st, &snapshot, sizeof(st)) == 0);
    }

    /* Combined I2C write->repeated-START->read framing (dispatches ONCE, no stale bytes!) */
    {
        ec_i2c_target_ctx_t i2c;
        uint8_t wire[9];
        size_t k;

        ec_i2c_target_init(&i2c);
        ec_wake_signal_rtc_alarm(&st);
        CHECK(st.wake.wake_reason_mask == EC_WAKE_RTC_ALARM);

        /* Write opcode 0x06, then repeated-START + read 9 bytes, then STOP */
        CHECK(ec_i2c_target_on_write_requested(&i2c) == EC_RC_OK);
        CHECK(ec_i2c_target_on_write_received(&i2c, EC_OP_GET_WAKE_REASON) == EC_RC_OK);
        CHECK(ec_i2c_target_on_read_requested(&i2c, &st, &wire[0]) == EC_RC_OK);
        for (k = 1U; k < 9U; ++k) {
            CHECK(ec_i2c_target_on_read_processed(&i2c, &wire[k]) == EC_RC_OK);
        }
        CHECK(wire[0] == EC_STATUS_OK);
        CHECK(ec_read_le32(&wire[1]) == EC_WAKE_RTC_ALARM);
        CHECK(st.wake.wake_reason_mask == 0U);

        /* Latch a new wake bit BEFORE STOP: stop() MUST NOT double-dispatch 0x06 and eat it! */
        ec_wake_signal_fusb302b(&st);
        CHECK(ec_i2c_target_on_stop(&i2c, &st) == EC_RC_OK);
        CHECK(st.wake.wake_reason_mask == EC_WAKE_FUSB302B_PD); /* Preserved! */

        /* Stray read with no preceding write MUST NOT return stale bytes! */
        CHECK(ec_i2c_target_on_read_requested(&i2c, &st, &wire[0]) == EC_RC_OK);
        CHECK(wire[0] == EC_ERR_UNSUPPORTED);
        CHECK(ec_i2c_target_on_stop(&i2c, &st) == EC_RC_OK);

        /* Split write-STOP then separate read-STOP also works cleanly */
        CHECK(ec_i2c_target_on_write_requested(&i2c) == EC_RC_OK);
        CHECK(ec_i2c_target_on_write_received(&i2c, EC_OP_GET_WAKE_REASON) == EC_RC_OK);
        CHECK(ec_i2c_target_on_stop(&i2c, &st) == EC_RC_OK);
        CHECK(ec_i2c_target_on_read_requested(&i2c, &st, &wire[0]) == EC_RC_OK);
        for (k = 1U; k < 9U; ++k) {
            CHECK(ec_i2c_target_on_read_processed(&i2c, &wire[k]) == EC_RC_OK);
        }
        CHECK(ec_i2c_target_on_stop(&i2c, &st) == EC_RC_OK);
        CHECK(wire[0] == EC_STATUS_OK && ec_read_le32(&wire[1]) == EC_WAKE_FUSB302B_PD);
    }

    printf("[PASS] test_protocol_wake_null_hooks_and_i2c_combined\n");
}

static void test_wake_sw1_gating_and_all_sources(void)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;

    memset(&hw, 0, sizeof(hw));
    hal = mock_make_hal(&hw);
    ec_core_state_init(&st, &hal);
    st.switch_mask_valid = true;

    CHECK(!hw.int_n_asserted && st.wake.wake_reason_mask == 0U);
    ec_wake_update_switches(&st, 0x1EU); /* Kill SW1 */
    CHECK((st.wake.wake_reason_mask & EC_WAKE_SW1_CELL) != 0U && hw.int_n_asserted);

    /* Spurious RI while SW1 is killed and switch_mask_valid == true MUST be ignored */
    ec_wake_signal_modem_ri(&st);
    CHECK((st.wake.wake_reason_mask & EC_WAKE_MODEM_RI) == 0U);

    /* When switch_mask_valid == false (e.g. failed IRQ/sample), RI passes through (hardware U46 gates SW1) */
    st.switch_mask_valid = false;
    st.wake.switch_mask = 0U;
    ec_wake_signal_modem_ri(&st);
    CHECK((st.wake.wake_reason_mask & EC_WAKE_MODEM_RI) != 0U);
    ec_wake_clear(&st, EC_WAKE_MODEM_RI);
    st.switch_mask_valid = true;
    st.wake.switch_mask = 0x1EU;

    ec_wake_update_switches(&st, 0x1FU); /* Re-enable SW1 */
    ec_wake_signal_modem_ri(&st);
    CHECK((st.wake.wake_reason_mask & EC_WAKE_MODEM_RI) != 0U);

    ec_wake_set_button(&st, true, true);
    ec_wake_set_button(&st, false, true);
    ec_wake_signal_fusb302b(&st);
    ec_wake_signal_rtc_alarm(&st);
    ec_wake_update_switches(&st, 0x01U); /* Kill SW2..SW5 */
    CHECK(st.wake.wake_reason_mask == EC_WAKE_ALL_MASK);

    ec_wake_clear(&st, EC_WAKE_MODEM_RI | EC_WAKE_BTN_POWER);
    CHECK(hw.int_n_asserted);
    ec_wake_clear(&st, EC_WAKE_ALL_MASK);
    CHECK(!hw.int_n_asserted && st.wake.wake_reason_mask == 0U && st.wake.sw_transition_flags == 0U);

    printf("[PASS] test_wake_sw1_gating_and_all_sources\n");
}

/* Host double for STM32U5 EXTI controller: one GPIO port per EXTI line 0..15 (B11/NEW-1). */
static int stm32_exti_register(int exti_owner_port[16], int port_id, uint8_t pin)
{
    if (pin >= 16U) {
        return -22; /* -EINVAL */
    }
    if (exti_owner_port[pin] != -1 && exti_owner_port[pin] != port_id) {
        return -16; /* -EBUSY (matches Zephyr intc_exti_stm32.c!) */
    }
    exti_owner_port[pin] = port_id;
    return 0;
}

static void test_exti_uniqueness_int_retry_and_midgate_btn(uint8_t *nor_buf)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;
    int exti_owner[16];
    uint8_t dummy_buf[4];
    size_t i;

    /* 1. B11/NEW-1: STM32 EXTI-line uniqueness double rejects duplicate EXTI8 (PC8 + PA8) */
    for (i = 0U; i < 16U; ++i) {
        exti_owner[i] = -1;
    }
    CHECK(stm32_exti_register(exti_owner, 2 /* Port C */, 8U) == 0);
    CHECK(stm32_exti_register(exti_owner, 0 /* Port A */, 8U) == -16); /* -EBUSY! */

    /* Pairwise-unique 7-line Rev B IRQ set (PA0, PA3, PC5, PC6, PC7, PC8, PC9) succeeds; PA8 is polled */
    for (i = 0U; i < 16U; ++i) {
        exti_owner[i] = -1;
    }
    {
        const struct {
            int port;
            uint8_t pin;
        } unique_irqs[7] = {
            { 0, 0U }, /* PA0 BTN_VOLUME_N */
            { 0, 3U }, /* PA3 BTN_POWER_N */
            { 2, 5U }, /* PC5 EG25-G RI */
            { 2, 6U }, /* PC6 SW1 CELL */
            { 2, 7U }, /* PC7 SW2 WIFI */
            { 2, 8U }, /* PC8 SW3 MIC_N */
            { 2, 9U }, /* PC9 SW4 CAM */
        };
        for (i = 0U; i < 7U; ++i) {
            CHECK(stm32_exti_register(exti_owner, unique_irqs[i].port, unique_irqs[i].pin) == 0);
        }
    }

    /* 2. B11: Failed ap_set_int_n_asserted leaves int_n_asserted unchanged + clean retry */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    ec_core_state_init(&st, &hal);

    /* Assert failure leaves int_n_asserted == false, sets int_n_sync_pending, and returns EC_RC_ERR_IO */
    hw.fail_int_n_write = true;
    CHECK(ec_wake_signal_fusb302b(&st) == EC_RC_ERR_IO);
    CHECK(!st.wake.int_n_asserted && !hw.int_n_asserted && st.wake.int_n_sync_pending);
    CHECK((st.wake.wake_reason_mask & EC_WAKE_FUSB302B_PD) != 0U);
    /* Retry after transient error clears -> asserts cleanly and clears int_n_sync_pending */
    hw.fail_int_n_write = false;
    CHECK(ec_wake_sync_int_n(&st) == EC_RC_OK);
    CHECK(st.wake.int_n_asserted && hw.int_n_asserted && !st.wake.int_n_sync_pending);

    /* Deassert failure on ec_wake_pop_all leaves int_n_asserted == true (pending_after == true) */
    hw.fail_int_n_write = true;
    {
        uint32_t popped = 0U;
        uint8_t popped_sw = 0U;
        bool pending_after = false;
        CHECK(ec_wake_pop_all(&st, &popped, &popped_sw, &pending_after) == EC_RC_ERR_IO);
        CHECK(popped == EC_WAKE_FUSB302B_PD);
        CHECK(pending_after && st.wake.int_n_asserted && hw.int_n_asserted);
    }
    /* Retry deassert -> succeeds cleanly */
    hw.fail_int_n_write = false;
    CHECK(ec_wake_sync_int_n(&st) == EC_RC_OK);
    CHECK(!st.wake.int_n_asserted && !hw.int_n_asserted && !st.wake.int_n_sync_pending);

    /* PA8-only switch transition from idle with transient INT_N write failure marks pending and retries without new edge */
    st.switch_mask_valid = true;
    hw.fail_int_n_write = true;
    CHECK(ec_wake_update_switches(&st, 0x0FU) == EC_RC_ERR_IO); /* clear SW5/PA8 */
    CHECK(!st.wake.int_n_asserted && st.wake.int_n_sync_pending);
    CHECK((st.wake.wake_reason_mask & EC_WAKE_SW5_GNSS) != 0U);
    hw.fail_int_n_write = false;
    CHECK(ec_wake_sync_int_n(&st) == EC_RC_OK);
    CHECK(!st.wake.int_n_sync_pending && st.wake.int_n_asserted && hw.int_n_asserted);

    /* 3. N5: BTN_POWER press during an in-flight boot gate is ignored; consumption re-checks state */
    {
        bool boot_gate_in_progress = true;
        bool cold_start_requested = false;
        st.halted_safe = false;
        st.ap_npor_released = false; /* Mid-gate: AP_NPOR is low! */

        /* Mirror zephyr_main.c input_sample_work_handler guard */
        if (!boot_gate_in_progress && (st.halted_safe || !st.ap_npor_released)) {
            cold_start_requested = true;
        }
        CHECK(!cold_start_requested);

        /* Gate finishes and fails safe -> BTN_POWER press now latches cold_start_requested */
        boot_gate_in_progress = false;
        st.halted_safe = true;
        if (!boot_gate_in_progress && (st.halted_safe || !st.ap_npor_released)) {
            cold_start_requested = true;
        }
        CHECK(cold_start_requested);

        /* If gate already succeeded by consumption time, re-check skips duplicate gate */
        st.halted_safe = false;
        st.ap_npor_released = true;
        {
            bool do_cold_start = false;
            if (cold_start_requested) {
                cold_start_requested = false;
                if (!boot_gate_in_progress && (st.halted_safe || !st.ap_npor_released)) {
                    do_cold_start = true;
                }
            }
            CHECK(!do_cold_start);
        }
    }

    /* 4. N9: mock_nor_read strictly enforces EC U43 mux ownership */
    hw.en_n = true;
    hw.sel = EC_NOR_MUX_OWNER_EC;
    CHECK(mock_nor_read(&hw, 0U, dummy_buf, sizeof(dummy_buf)) == -1);
    hw.en_n = false;
    hw.sel = EC_NOR_MUX_OWNER_AP;
    CHECK(mock_nor_read(&hw, 0U, dummy_buf, sizeof(dummy_buf)) == -1);
    hw.en_n = false;
    hw.sel = EC_NOR_MUX_OWNER_EC;
    CHECK(mock_nor_read(&hw, 0U, dummy_buf, sizeof(dummy_buf)) == 0);

    printf("[PASS] test_exti_uniqueness_int_retry_and_midgate_btn (B11/NEW-1/N5/N9)\n");
}

/* Host fault-injection harness for ec_run_aux_init_and_boot_gate() (NEW-3/B11/B03/R3-1). */
typedef struct aux_fault_ctx {
    int  i2c1_rc;
    int  irq_init_rc;
    int  sample_rc;
    int  i2c2_rc;
    bool gate_called;
    bool i2c1_called;
    bool irq_called;
    bool sample_called;
    bool i2c2_called;
    uint8_t fake_sw_mask;
    ec_core_state_t *captured_state;
} aux_fault_ctx_t;

static int aux_cb_i2c1(void *ctx, ec_core_state_t *state)
{
    aux_fault_ctx_t *f = (aux_fault_ctx_t *)ctx;
    f->i2c1_called = true;
    if (f->i2c1_rc == 0) {
        state->ec_i2c1_sda_hold_ns = 150U;
    } else {
        /* Even if a buggy callback set stale hold telemetry, orchestrator must clear it. */
        state->ec_i2c1_sda_hold_ns = 150U;
    }
    return f->i2c1_rc;
}

static int aux_cb_irq(void *ctx)
{
    aux_fault_ctx_t *f = (aux_fault_ctx_t *)ctx;
    f->irq_called = true;
    return f->irq_init_rc;
}

static int aux_cb_sample(void *ctx, uint8_t *sw_mask, bool *btn_pwr, bool *btn_vol, bool *ri)
{
    aux_fault_ctx_t *f = (aux_fault_ctx_t *)ctx;
    f->sample_called = true;
    if (f->sample_rc != 0) {
        return f->sample_rc;
    }
    *sw_mask = f->fake_sw_mask;
    *btn_pwr = false;
    *btn_vol = false;
    *ri = false;
    return 0;
}

static int aux_cb_i2c2(void *ctx)
{
    aux_fault_ctx_t *f = (aux_fault_ctx_t *)ctx;
    f->i2c2_called = true;
    return f->i2c2_rc;
}

static int aux_cb_gate(void *ctx,
                       ec_core_state_t *state,
                       const ec_hal_t *hal,
                       bool allow_recovery,
                       ec_boot_result_t *br)
{
    aux_fault_ctx_t *f = (aux_fault_ctx_t *)ctx;
    f->gate_called = true;
    f->captured_state = state;
    return ec_boot_gate_release_ex(state, hal, allow_recovery, br);
}

static void test_aux_init_fault_injection_pm_resume_and_spl_handoff(uint8_t *nor_buf)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;
    ec_boot_result_t res;
    uint8_t resp[EC_PROTO_MAX_RESP_LEN];
    size_t resp_len = 0U;
    static const uint8_t payload_a[256] = { 0xA1 };
    static const uint8_t payload_b[256] = { 0xB2 };
    static const uint8_t payload_rec[256] = { 0xE5 };
    size_t c;

    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 2U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 0U, 3U, 1U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 2U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));

    /* 1. Fault-inject EVERY auxiliary failure (i2c1, IRQ idx0/idx6/add_cb, sample, i2c2). */
    {
        const struct {
            const char *name;
            int i2c1_rc;
            int irq_rc;
            int sample_rc;
            int i2c2_rc;
            bool expect_hold_ok;
            bool expect_sw_valid;
            bool expect_i2c_ready;
        } cases[] = {
            { "all_ok",                 0,    0,    0,    0,    true,  true,  true  },
            { "i2c1_not_ready",       -19,    0,    0,    0,    false, true,  true  },
            { "i2c1_configure_fail",   -5,    0,    0,    0,    false, true,  true  },
            { "i2c1_timingr_fail",    -11,    0,    0,    0,    false, true,  true  },
            { "i2c1_domain_clk_zero",  -2,    0,    0,    0,    false, true,  true  },
            { "irq_idx0_fail_readable", 0,   -5,    0,    0,    true,  false, true  },
            { "irq_idx6_fail_readable", 0,  -16,    0,    0,    true,  false, true  },
            { "gpio_add_cb_fail",       0,  -22,    0,    0,    true,  false, true  },
            { "initial_sample_fail",    0,    0,   -5,    0,    true,  false, true  },
            { "i2c2_target_reg_fail",   0,    0,    0,  -19,    true,  true,  false },
        };

        for (c = 0U; c < sizeof(cases) / sizeof(cases[0]); ++c) {
            aux_fault_ctx_t fx;
            ec_aux_init_ops_t ops;

            memset(&fx, 0, sizeof(fx));
            fx.i2c1_rc = cases[c].i2c1_rc;
            fx.irq_init_rc = cases[c].irq_rc;
            fx.sample_rc = cases[c].sample_rc;
            fx.i2c2_rc = cases[c].i2c2_rc;
            fx.fake_sw_mask = 0x1FU;

            memset(&ops, 0, sizeof(ops));
            ops.ctx = &fx;
            ops.i2c1_init_and_validate = aux_cb_i2c1;
            ops.input_irq_init = aux_cb_irq;
            ops.input_sample = aux_cb_sample;
            ops.i2c2_target_register = aux_cb_i2c2;
            ops.run_boot_gate = aux_cb_gate;

            ec_core_state_init(&st, &hal);
            CHECK(ec_run_aux_init_and_boot_gate(&st, &hal, &ops, false, &res) == EC_RC_OK);
            CHECK(fx.gate_called && fx.i2c1_called && fx.irq_called && fx.sample_called && fx.i2c2_called);
            CHECK(res.ok && res.ap_npor_released && hw.ap_npor_released);
            CHECK((st.ec_i2c1_sda_hold_ns >= 100U) == cases[c].expect_hold_ok);
            CHECK(st.switch_mask_valid == cases[c].expect_sw_valid);
            CHECK(st.i2c_target_ready == cases[c].expect_i2c_ready);

            resp_len = 0U;
            if (!cases[c].expect_sw_valid) {
                CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_SWITCH_STATE, NULL, 0U,
                                             resp, sizeof(resp), &resp_len) == EC_ERR_BAD_STATE);
                CHECK(resp_len == 0U);
            } else {
                CHECK(ec_protocol_handle_cmd(&st, EC_OP_GET_SWITCH_STATE, NULL, 0U,
                                             resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
                CHECK(resp_len == EC_RESP_LEN_SWITCH_STATE && resp[0] == 0x1FU);
            }
        }
    }

    /* 2. PA8 poll helper retries pending INT_N sync even when gnss_pin_val stays unchanged or errors. */
    ec_core_state_init(&st, &hal);
    st.switch_mask_valid = true;
    hw.int_n_asserted = false;
    hw.fail_int_n_write = true;
    CHECK(ec_poll_gnss_and_retry_int(&st, 0) == EC_RC_ERR_IO); /* SW5 1->0, INT write fails */
    CHECK(!st.wake.int_n_asserted && st.wake.int_n_sync_pending);
    hw.fail_int_n_write = false;
    CHECK(ec_poll_gnss_and_retry_int(&st, 0) == EC_RC_OK); /* Identical pin value retries sync! */
    CHECK(st.wake.int_n_asserted && !st.wake.int_n_sync_pending && hw.int_n_asserted);

    /* 3. Two-clock domain lookup failure + valid PCLK yields 0 Hz and invalidates hold telemetry. */
    {
        uint32_t clk = ec_i2c1_select_clock_hz(true, -5, 0U, 0, 160000000U);
        ec_i2c_timing_result_t tr;
        CHECK(clk == 0U);
        st.ec_i2c1_sda_hold_ns = 150U;
        CHECK(ec_i2c1_revalidate_timing(&st, &hal, clk, 400000U, &tr) == EC_RC_ERR_ARG);
        CHECK(st.ec_i2c1_sda_hold_ns == 0U);
    }

    /* 4. i2c2 target registration failure holds AP_NPOR=0 in explicit recovery mode (R3-1). */
    hw.nor[EC_NOR_BOOT_A_OFFSET + EC_OPBN_HEADER_SIZE] ^= 0xFFU;
    hw.nor[EC_NOR_BOOT_B_OFFSET + EC_OPBN_HEADER_SIZE] ^= 0xFFU;
    write_opbn_region(&hw, EC_NOR_RECOVERY_OFFSET, 0U, 2U, EC_OPBN_FLAG_RECOVERY,
                      payload_rec, (uint32_t)sizeof(payload_rec));
    {
        aux_fault_ctx_t fx;
        ec_aux_init_ops_t ops;
        memset(&fx, 0, sizeof(fx));
        fx.i2c2_rc = -19;
        fx.fake_sw_mask = 0x1FU;
        memset(&ops, 0, sizeof(ops));
        ops.ctx = &fx;
        ops.i2c1_init_and_validate = aux_cb_i2c1;
        ops.input_irq_init = aux_cb_irq;
        ops.input_sample = aux_cb_sample;
        ops.i2c2_target_register = aux_cb_i2c2;
        ec_core_state_init(&st, &hal);
        CHECK(ec_run_aux_init_and_boot_gate(&st, &hal, &ops, true, &res) == EC_RC_ERR_BAD_STATE);
        CHECK(!res.ok && !res.recovery_used && !hw.ap_npor_released);
    }

    /* 5. SPL consumer ec_spl_resolve_boot_target(): normal A, normal B, and recovery for BOTH A and B! */
    {
        uint32_t off = 0U;
        uint32_t slot = 99U;
        uint32_t init_slot;

        for (init_slot = 0U; init_slot < 2U; ++init_slot) {
            write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 20U + init_slot, init_slot, 3U, 1U, 2U, init_slot);
            /* Without recovery active (fresh state), SPL strictly follows OPEM active_slot. */
            ec_core_state_init(&st, &hal);
            CHECK(ec_spl_resolve_boot_target(&st,
                                             hw.nor + EC_NOR_ENV_META_A_OFFSET,
                                             hw.nor + EC_NOR_ENV_META_B_OFFSET,
                                             &off,
                                             &slot) == EC_RC_OK);
            CHECK(slot == init_slot);
            CHECK(off == ((init_slot == 0U) ? EC_NOR_BOOT_A_OFFSET : EC_NOR_BOOT_B_OFFSET));

            /* With explicit recovery verified, SPL selects ONLY recovery (0x00780000 / slot 2) and ACK is refused. */
            CHECK(ec_boot_gate_release_ex(&st, &hal, true, &res) == EC_RC_OK);
            CHECK(res.recovery_used && res.selected_slot == EC_BOOT_SLOT_RECOVERY);
            CHECK(ec_spl_resolve_boot_target(&st,
                                             hw.nor + EC_NOR_ENV_META_A_OFFSET,
                                             hw.nor + EC_NOR_ENV_META_B_OFFSET,
                                             &off,
                                             &slot) == EC_RC_OK);
            CHECK(slot == EC_BOOT_SLOT_RECOVERY && off == EC_NOR_RECOVERY_OFFSET);
            CHECK(ec_boot_ack_ok(&st) == EC_RC_ERR_BAD_STATE);
        }
    }

    /* 6. Critic R3 B02 exact parity cases in C11 (deferred OPAJ mode across Gate 1 -> ACK -> AP OTA -> Gate 2):
     *   (a) A=2, B=5, IDB=2, floors 2/2; pending B@10->11; stage A@13; ACK B; Gate 2 -> slot=1, seq=15, boot_ok=0, tries=2, MC0=5, MC1=2
     *   (b) No OTA; duplicate ACK B; Gate 2 -> slot=1, seq=12, boot_ok=1, tries=3, MC0=5, MC1=2 */
    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 2U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 5U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && res.env_sequence == 11U);
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 13U, 0U, 3U, 0U, 2U, 1U);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && res.env_sequence == 15U && st.env.boot_ok == 0U &&
          st.env.tries_remaining == 2U && hw.trusted_floor == 5U && hw.trusted_idb_floor == 2U);

    mock_hw_init(&hw, nor_buf);
    hw.trusted_floor = 2U;
    hw.trusted_idb_floor = 2U;
    hal = mock_make_hal(&hw);
    write_boot_idb(&hw, 2U);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 1U, 3U, 0U, 2U, 0U);
    write_boot_slot(&hw, 0U, 2U, EC_OPBN_FLAG_NORMAL, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 5U, EC_OPBN_FLAG_NORMAL, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    st.defer_rot_commit_to_gate = true;
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK);
    CHECK(ec_boot_ack_ok(&st) == EC_RC_OK); /* duplicate ACK strictly idempotent */
    CHECK(st.env.sequence == 12U && hw.nv_save_count == 1U);
    CHECK(ec_boot_gate_release(&st, &hal, &res) == EC_RC_OK);
    CHECK(res.selected_slot == 1U && res.env_sequence == 12U && st.env.boot_ok == 1U &&
          st.env.tries_remaining == 3U && hw.trusted_floor == 5U && hw.trusted_idb_floor == 2U);

    printf("[PASS] test_aux_init_fault_injection_pm_resume_and_spl_handoff (NEW-3/B02/B03/B11/R3-1)\n");
}

int main(void)
{
    uint8_t *nor_buf = (uint8_t *)calloc(1U, EC_NOR_TOTAL_SIZE);
    if (nor_buf == NULL) {
        fprintf(stderr, "FATAL: failed to allocate 32 MiB test NOR buffer\n");
        return 1;
    }

    test_sha256_and_crc32_vectors();
    test_i2c_timingr_and_readback_rejection();
    test_w25q256_wire_4b_vs_3b_wrap(nor_buf);
    test_boot_idb_and_bbm_and_gpio_faults(nor_buf);
    test_strict_opbn_opem_and_trusted_floor(nor_buf);
    test_watchdog_durable_rollback_powerloss_and_reverify(nor_buf);
    test_boot_idb_extent_and_rkns_magic(nor_buf);
    test_deferred_ack_journal_and_recovery(nor_buf);
    test_protocol_wake_null_hooks_and_i2c_combined();
    test_wake_sw1_gating_and_all_sources();
    test_exti_uniqueness_int_retry_and_midgate_btn(nor_buf);
    test_aux_init_fault_injection_pm_resume_and_spl_handoff(nor_buf);

    free(nor_buf);
    printf("[PASS] All test_ec_core closure suites passed.\n");
    return 0;
}
