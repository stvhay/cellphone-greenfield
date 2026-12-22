/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Exhaustive ASan/UBSan host test suite for OpenPhone STM32U575 EC core.
 */

#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ec_core.h"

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
 * Mock HAL for NOR, TROPIC01, U43 TMUX1574 BBM mux, AP_NPOR, EC_AP_INT_N
 * ============================================================================ */
typedef struct mux_event {
    char kind; /* 'E'=EN_N, 'S'=SEL, 'N'=NPOR, 'X'=extend */
    int  val;
} mux_event_t;

typedef struct mock_hw {
    uint8_t           *nor;
    uint8_t            rot_key[32];
    bool               en_n;
    ec_nor_mux_owner_t sel;
    bool               ap_npor_released;
    bool               int_n_asserted;
    bool               bbm_violation;
    bool               npor_seen_high_before_extend;
    bool               extend_called;
    uint32_t           extended_slot;
    uint8_t            extended_digest[32];
    uint32_t           npor_low_count;
    uint32_t           npor_high_count;
    uint16_t           last_cap_mv;
    uint16_t           last_cap_ma;
    uint32_t           last_rtc_s;
    mux_event_t        events[64];
    size_t             event_count;
} mock_hw_t;

static void mock_log_event(mock_hw_t *hw, char kind, int val)
{
    if (hw->event_count < 64U) {
        hw->events[hw->event_count].kind = kind;
        hw->events[hw->event_count].val = val;
        hw->event_count++;
    }
}

static int mock_nor_read(void *ctx, uint32_t offset, uint8_t *buf, size_t len)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    if ((uint64_t)offset + (uint64_t)len > EC_NOR_TOTAL_SIZE) {
        return -1;
    }
    memcpy(buf, hw->nor + offset, len);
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
    hw->extend_called = true;
    hw->extended_slot = slot_id;
    memcpy(hw->extended_digest, digest, 32U);
    mock_log_event(hw, 'X', (int)slot_id);
    return 0;
}

static int mock_mux_set_en_n(void *ctx, bool en_n)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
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
    hw->int_n_asserted = asserted;
    return 0;
}

static int mock_charger_cap(void *ctx, uint16_t max_mv, uint16_t max_ma)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    hw->last_cap_mv = max_mv;
    hw->last_cap_ma = max_ma;
    return 0;
}

static int mock_rtc_set(void *ctx, uint32_t s)
{
    mock_hw_t *hw = (mock_hw_t *)ctx;
    hw->last_rtc_s = s;
    return 0;
}

static void mock_hw_init(mock_hw_t *hw, uint8_t *nor_buf)
{
    memset(hw, 0, sizeof(*hw));
    memset(nor_buf, 0xFF, EC_NOR_TOTAL_SIZE);
    hw->nor = nor_buf;
    hw->en_n = true;
    hw->sel = EC_NOR_MUX_OWNER_EC;
    hw->ap_npor_released = false;
    ec_mock_rot_default_key(hw->rot_key);
}

static ec_hal_t mock_make_hal(mock_hw_t *hw)
{
    ec_hal_t hal;
    memset(&hal, 0, sizeof(hal));
    hal.ctx = hw;
    hal.nor_read = mock_nor_read;
    hal.rot_verify_sig = mock_rot_verify_sig;
    hal.rot_extend_measurement = mock_rot_extend;
    hal.mux_set_en_n = mock_mux_set_en_n;
    hal.mux_set_sel = mock_mux_set_sel;
    hal.ap_set_npor_released = mock_ap_set_npor;
    hal.ap_set_int_n_asserted = mock_ap_set_int_n;
    hal.charger_set_conservative_limit = mock_charger_cap;
    hal.rtc_set_alarm_s = mock_rtc_set;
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

static void write_boot_slot(mock_hw_t *hw,
                            uint32_t slot_id,
                            uint32_t rollback_counter,
                            uint32_t flags,
                            const uint8_t *payload,
                            uint32_t payload_len)
{
    uint32_t slot_off = (slot_id == 0U) ? EC_NOR_BOOT_A_OFFSET : EC_NOR_BOOT_B_OFFSET;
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

    memcpy(hw->nor + slot_off, hdr_raw, EC_OPBN_HEADER_SIZE);
    memcpy(hw->nor + slot_off + EC_OPBN_HEADER_SIZE, payload, payload_len);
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
    assert(strcmp(hex, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855") == 0);

    ec_sha256((const uint8_t *)v2, strlen(v2), out);
    bytes_to_hex(out, 32U, hex);
    assert(strcmp(hex, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad") == 0);

    ec_sha256((const uint8_t *)v3, strlen(v3), out);
    bytes_to_hex(out, 32U, hex);
    assert(strcmp(hex, "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1") == 0);

    ec_sha256((const uint8_t *)v4, strlen(v4), out);
    bytes_to_hex(out, 32U, hex);
    assert(strcmp(hex, "cf5b16a778af8380036ce59e7b0492370b249b11e8f07a51afac45037afee9d1") == 0);

    assert(ec_crc32_ieee((const uint8_t *)crc_vec, strlen(crc_vec)) == 0xCBF43926U);
    printf("[PASS] test_sha256_and_crc32_vectors\n");
}

static void test_i2c_timingr(void)
{
    const uint32_t pclks[3] = { 16000000U, 48000000U, 160000000U };
    const uint32_t freqs[2] = { 100000U, 400000U };
    size_t i, j;

    for (i = 0U; i < 3U; ++i) {
        for (j = 0U; j < 2U; ++j) {
            ec_i2c_timing_params_t p;
            ec_i2c_timing_result_t r;
            ec_i2c_timing_result_t vr;

            p.pclk_hz = pclks[i];
            p.bus_freq_hz = freqs[j];
            p.min_hd_dat_ns = EC_I2C1_MIN_SDA_HOLD_NS;
            p.target_hd_dat_ns = EC_I2C1_TARGET_SDA_HOLD_NS;

            assert(ec_i2c_calc_timingr(&p, &r) == EC_RC_OK);
            assert(r.t_hd_dat_ns >= 100U);
            assert(r.t_hd_dat_ns >= 150U);
            assert(ec_i2c_validate_timingr(p.pclk_hz, p.bus_freq_hz, r.timingr, 100U, &vr) == EC_RC_OK);
            assert(vr.timingr == r.timingr);

            /* Reject timing with SDADEL = 0 (0 ns conservative hold). */
            {
                uint32_t bad_zero = r.timingr & ~(0x0FU << 16);
                assert(ec_i2c_validate_timingr(p.pclk_hz, p.bus_freq_hz, bad_zero, 100U, NULL) == EC_RC_ERR_I2C_HOLD);
            }
            /* Reject timing with SDADEL = 1 (< 100 ns at 16/48/160 MHz with chosen PRESC). */
            {
                uint32_t bad_one = (r.timingr & ~(0x0FU << 16)) | (1U << 16);
                if (r.t_presc_ns < 100U) {
                    assert(ec_i2c_validate_timingr(p.pclk_hz, p.bus_freq_hz, bad_one, 100U, NULL) == EC_RC_ERR_I2C_HOLD);
                }
            }
        }
    }
    /* Explicit 16 MHz SDADEL=1 -> 62.5 ns MUST fail. */
    assert(ec_i2c_validate_timingr(16000000U, 400000U, (0U << 28) | (3U << 20) | (1U << 16) | (16U << 8) | 22U, 100U, NULL) == EC_RC_ERR_I2C_HOLD);
    /* Explicit 160 MHz PRESC=0 SDADEL=15 -> 93.75 ns MUST fail. */
    assert(ec_i2c_validate_timingr(160000000U, 400000U, (0U << 28) | (15U << 16), 100U, NULL) == EC_RC_ERR_I2C_HOLD);
    /* Invalid zero PCLK rejected. */
    assert(ec_i2c_validate_timingr(0U, 400000U, 0U, 100U, NULL) == EC_RC_ERR_ARG);
    printf("[PASS] test_i2c_timingr (16/48/160 MHz SM+FM + <100 ns rejections)\n");
}

static void test_boot_verify_valid_and_bbm(uint8_t *nor_buf)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;
    ec_boot_result_t res;
    static const uint8_t payload_a[5000] = { 0xA5 }; /* > 1 chunk (4096 B) */
    static const uint8_t payload_b[128] = { 0x5A };
    size_t i;

    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 10U, 0U, 3U, 1U, 2U, 0U);
    write_env_record(hw.nor, EC_NOR_ENV_META_B_OFFSET, 9U, 0U, 3U, 1U, 1U, 0U);
    write_boot_slot(&hw, 0U, 2U, 0U, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 2U, 0U, payload_b, (uint32_t)sizeof(payload_b));

    ec_core_state_init(&st, &hal);
    assert(ec_boot_verify_and_release(&st, &hal, &res) == EC_RC_OK);
    assert(res.ok);
    assert(res.selected_slot == 0U);
    assert(res.rollback_counter == 2U);
    assert(!res.fallback_used);
    assert(res.ap_npor_released);
    assert(res.bbm_ok);
    assert(res.env_source == EC_ENV_SOURCE_A);
    assert(res.env_sequence == 10U);
    assert(hw.extend_called && hw.extended_slot == 0U);
    assert(!hw.bbm_violation);
    assert(!hw.npor_seen_high_before_extend);
    assert(hw.sel == EC_NOR_MUX_OWNER_AP);
    assert(!hw.en_n);
    assert(hw.ap_npor_released);

    /* Ensure AP_NPOR was never released before measurement extend event 'X'. */
    {
        bool seen_x = false;
        for (i = 0U; i < hw.event_count; ++i) {
            if (hw.events[i].kind == 'X') {
                seen_x = true;
            }
            if (hw.events[i].kind == 'N' && hw.events[i].val == 1) {
                assert(seen_x);
            }
        }
        assert(seen_x);
    }
    printf("[PASS] test_boot_verify_valid_and_bbm\n");
}

static void test_boot_verify_fallbacks_and_tamper(uint8_t *nor_buf)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;
    ec_boot_result_t res;
    static const uint8_t payload_a[256] = { 0x11, 0x22, 0x33 };
    static const uint8_t payload_b[256] = { 0x44, 0x55, 0x66 };

    /* 1. Tampered Slot A payload -> fallback to Slot B. */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 1U, 0U, 3U, 0U, 1U, 1U);
    write_boot_slot(&hw, 0U, 1U, 0U, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 1U, 0U, payload_b, (uint32_t)sizeof(payload_b));
    hw.nor[EC_NOR_BOOT_A_OFFSET + EC_OPBN_HEADER_SIZE + 5U] ^= 0x01U;

    ec_core_state_init(&st, &hal);
    assert(ec_boot_verify_and_release(&st, &hal, &res) == EC_RC_OK);
    assert(res.ok && res.selected_slot == 1U && res.fallback_used && res.ap_npor_released && res.bbm_ok);
    assert(st.watchdog_armed);

    /* 2. Tampered Slot A signature -> fallback to Slot B. */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 2U, 0U, 3U, 1U, 1U, 1U);
    write_boot_slot(&hw, 0U, 1U, 0U, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 1U, 0U, payload_b, (uint32_t)sizeof(payload_b));
    hw.nor[EC_NOR_BOOT_A_OFFSET + 60U] ^= 0x80U;

    ec_core_state_init(&st, &hal);
    assert(ec_boot_verify_and_release(&st, &hal, &res) == EC_RC_OK);
    assert(res.ok && res.selected_slot == 1U && res.fallback_used);

    /* 3. Non-zero reserved byte in Slot A -> fallback to Slot B. */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 3U, 0U, 3U, 1U, 1U, 1U);
    write_boot_slot(&hw, 0U, 1U, 0U, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 1U, 0U, payload_b, (uint32_t)sizeof(payload_b));
    hw.nor[EC_NOR_BOOT_A_OFFSET + 127U] = 0x01U;

    ec_core_state_init(&st, &hal);
    assert(ec_boot_verify_and_release(&st, &hal, &res) == EC_RC_OK);
    assert(res.ok && res.selected_slot == 1U && res.fallback_used);

    /* 4. Both slots tampered -> AP_NPOR strictly LOW, mux Hi-Z isolated. */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 4U, 0U, 3U, 1U, 1U, 0U);
    write_boot_slot(&hw, 0U, 1U, 0U, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 1U, 0U, payload_b, (uint32_t)sizeof(payload_b));
    hw.nor[EC_NOR_BOOT_A_OFFSET + EC_OPBN_HEADER_SIZE] ^= 0xFFU;
    hw.nor[EC_NOR_BOOT_B_OFFSET + EC_OPBN_HEADER_SIZE] ^= 0xFFU;

    ec_core_state_init(&st, &hal);
    assert(ec_boot_verify_and_release(&st, &hal, &res) != EC_RC_OK);
    assert(!res.ok && !res.ap_npor_released && !hw.ap_npor_released);
    assert(hw.en_n && st.halted_safe && !st.rot_verified && !hw.bbm_violation);

    /* 5. Corrupted env_meta_a -> failover to env_meta_b. */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 99U, 0U, 3U, 1U, 1U, 0U);
    hw.nor[EC_NOR_ENV_META_A_OFFSET + 10U] ^= 0x04U; /* break CRC & SHA-256 */
    write_env_record(hw.nor, EC_NOR_ENV_META_B_OFFSET, 5U, 1U, 3U, 1U, 1U, 1U);
    write_boot_slot(&hw, 0U, 1U, 0U, payload_a, (uint32_t)sizeof(payload_a));
    write_boot_slot(&hw, 1U, 1U, 0U, payload_b, (uint32_t)sizeof(payload_b));

    ec_core_state_init(&st, &hal);
    assert(ec_boot_verify_and_release(&st, &hal, &res) == EC_RC_OK);
    assert(res.env_source == EC_ENV_SOURCE_B && res.selected_slot == 1U && res.env_sequence == 5U);

    /* 6. Rollback counter regression rejected. */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    write_env_record(hw.nor, EC_NOR_ENV_META_A_OFFSET, 6U, 0U, 3U, 1U, 5U, 1U);
    write_boot_slot(&hw, 0U, 4U, 0U, payload_a, (uint32_t)sizeof(payload_a)); /* regressed! */
    write_boot_slot(&hw, 1U, 5U, 0U, payload_b, (uint32_t)sizeof(payload_b)); /* valid! */

    ec_core_state_init(&st, &hal);
    assert(ec_boot_verify_and_release(&st, &hal, &res) == EC_RC_OK);
    assert(res.selected_slot == 1U && res.fallback_used && res.rollback_counter == 5U);

    /* 7. Both slots regressed -> fail closed with EC_RC_ERR_ROLLBACK. */
    write_boot_slot(&hw, 1U, 3U, 0U, payload_b, (uint32_t)sizeof(payload_b));
    ec_core_state_init(&st, &hal);
    assert(ec_boot_verify_and_release(&st, &hal, &res) == EC_RC_ERR_ROLLBACK);
    assert(!res.ok && !hw.ap_npor_released && st.halted_safe);

    /* 8. Both env_meta corrupt -> fail closed with EC_RC_ERR_NO_VALID_ENV. */
    mock_hw_init(&hw, nor_buf);
    hal = mock_make_hal(&hw);
    ec_core_state_init(&st, &hal);
    assert(ec_boot_verify_and_release(&st, &hal, &res) == EC_RC_ERR_NO_VALID_ENV);
    assert(!res.ok && res.env_source == EC_ENV_SOURCE_NONE && !hw.ap_npor_released && st.halted_safe);

    printf("[PASS] test_boot_verify_fallbacks_and_tamper\n");
}

static void test_protocol_all_opcodes_and_limits(void)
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
    hal = mock_make_hal(&hw);
    ec_core_state_init(&st, &hal);

    st.rails[0].voltage_mv = 3850U;
    st.rails[0].current_ma = 420;
    st.rails[0].power_mw = 1617U;
    st.battery_pd.vbat_mv = 3920U;
    st.battery_pd.ibat_ma = -350;
    st.battery_pd.pd_contract_mv = 9000U;
    st.battery_pd.pd_contract_ma = 2000U;
    st.battery_pd.pd_attached = 1U;
    st.rot_verified = true;
    st.env.active_slot = 0U;
    st.env.last_good_slot = 1U;
    st.env.tries_remaining = 3U;
    st.env.boot_ok = 0U;
    st.watchdog_armed = true;

    /* 0x01 GET_SWITCH_STATE */
    assert(ec_protocol_handle_cmd(&st, EC_OP_GET_SWITCH_STATE, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    assert(resp_len == EC_RESP_LEN_SWITCH_STATE && resp[0] == 0x1FU);

    /* 0x02 GET_RAIL_TELEMETRY */
    assert(ec_protocol_handle_cmd(&st, EC_OP_GET_RAIL_TELEMETRY, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    assert(resp_len == EC_RESP_LEN_RAIL_TELEMETRY);
    assert(ec_read_le16(&resp[0]) == 3850U);
    assert(ec_read_le32(&resp[24]) == EC_I2C1_TARGET_SDA_HOLD_NS);

    /* 0x03 GET_BATTERY_PD */
    assert(ec_protocol_handle_cmd(&st, EC_OP_GET_BATTERY_PD, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    assert(resp_len == EC_RESP_LEN_BATTERY_PD && ec_read_le16(&resp[0]) == 3920U);

    /* 0x04 GET_BOOT_STATUS */
    assert(ec_protocol_handle_cmd(&st, EC_OP_GET_BOOT_STATUS, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    assert(resp_len == EC_RESP_LEN_BOOT_STATUS && resp[0] == 0U && resp[1] == 3U && resp[2] == 0U && resp[3] == 1U);

    /* 0x05 ACK_BOOT_OK */
    assert(ec_protocol_handle_cmd(&st, EC_OP_ACK_BOOT_OK, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    assert(resp_len == EC_RESP_LEN_ACK_BOOT_OK && resp[1] == 1U && resp[2] == 0U);
    assert(!st.watchdog_armed && st.env.last_good_slot == 0U);

    /* 0x06 GET_WAKE_REASON */
    assert(ec_protocol_handle_cmd(&st, EC_OP_GET_WAKE_REASON, NULL, 0U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    assert(resp_len == EC_RESP_LEN_WAKE_REASON && ec_read_le32(&resp[0]) == 0U);

    /* 0x07 SET_RTC_ALARM */
    ec_write_le32(req, 3600U);
    assert(ec_protocol_handle_cmd(&st, EC_OP_SET_RTC_ALARM, req, 4U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    assert(st.rtc_alarm_s == 3600U && hw.last_rtc_s == 3600U);
    ec_write_le32(req, EC_RTC_ALARM_MAX_SECONDS + 1U);
    assert(ec_protocol_handle_cmd(&st, EC_OP_SET_RTC_ALARM, req, 4U, resp, sizeof(resp), &resp_len) == EC_ERR_INVALID_ARG);
    assert(st.rtc_alarm_s == 3600U);

    /* 0x08 SET_CHARGE_LIMIT_CONSERVATIVE: valid tighten */
    ec_write_le16(&req[0], 4100U);
    ec_write_le16(&req[2], 1024U);
    assert(ec_protocol_handle_cmd(&st, EC_OP_SET_CHARGE_LIMIT_CONSERVATIVE, req, 4U, resp, sizeof(resp), &resp_len) == EC_STATUS_OK);
    assert(st.battery_pd.charge_cap_mv == 4100U && st.battery_pd.charge_cap_ma == 1024U);
    assert(hw.last_cap_mv == 4100U && hw.last_cap_ma == 1024U);

    /* 0x08 reject exceeding ceilings, zero, or nonsense low values with zero mutation */
    snapshot = st;
    {
        const uint16_t bad_cases[][2] = {
            { 4209U, 1024U },
            { 4400U, 2000U },
            { 4100U, 2049U },
            { 0U,    1024U },
            { 4100U, 0U    },
            { 3000U, 1024U },
            { 4100U, 32U   },
        };
        size_t k;
        for (k = 0U; k < sizeof(bad_cases) / sizeof(bad_cases[0]); ++k) {
            ec_write_le16(&req[0], bad_cases[k][0]);
            ec_write_le16(&req[2], bad_cases[k][1]);
            assert(ec_protocol_handle_cmd(&st, EC_OP_SET_CHARGE_LIMIT_CONSERVATIVE, req, 4U, resp, sizeof(resp), &resp_len) == EC_ERR_POLICY_DENIED);
            assert(memcmp(&st, &snapshot, sizeof(st)) == 0);
        }
    }

    /* ALL 248 unassigned opcodes (0x00, 0x09..0xFF) MUST return 0xFE with ZERO mutation */
    snapshot = st;
    for (op = 0; op <= 255; ++op) {
        if (op >= 0x01 && op <= 0x08) {
            continue;
        }
        assert(ec_protocol_handle_cmd(&st, (uint8_t)op, req, 4U, resp, sizeof(resp), &resp_len) == EC_ERR_UNSUPPORTED);
        assert(resp_len == 0U);
        assert(memcmp(&st, &snapshot, sizeof(st)) == 0);
    }

    printf("[PASS] test_protocol_all_opcodes_and_limits (8 allowed + 248 rejected w/ 0 mutation)\n");
}

static void test_wake_latch_and_clear(void)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;

    memset(&hw, 0, sizeof(hw));
    hal = mock_make_hal(&hw);
    ec_core_state_init(&st, &hal);

    assert(!hw.int_n_asserted && st.wake.wake_reason_mask == 0U);

    /* Kill SW1 (cellular) -> latches EC_WAKE_SW1_CELL and asserts EC_AP_INT_N. */
    ec_wake_update_switches(&st, 0x1EU);
    assert((st.wake.wake_reason_mask & EC_WAKE_SW1_CELL) != 0U);
    assert(hw.int_n_asserted);

    /* Spurious RI while SW1 is killed MUST be ignored. */
    ec_wake_signal_modem_ri(&st);
    assert((st.wake.wake_reason_mask & EC_WAKE_MODEM_RI) == 0U);

    /* Re-enable SW1 -> RI now latches cleanly. */
    ec_wake_update_switches(&st, 0x1FU);
    ec_wake_signal_modem_ri(&st);
    assert((st.wake.wake_reason_mask & EC_WAKE_MODEM_RI) != 0U);

    /* Buttons, FUSB302B, RTC alarm, SW2-SW5. */
    ec_wake_set_button(&st, true, true);
    ec_wake_set_button(&st, false, true);
    ec_wake_signal_fusb302b(&st);
    ec_wake_signal_rtc_alarm(&st);
    ec_wake_update_switches(&st, 0x01U); /* kill SW2..SW5 */
    assert(st.wake.wake_reason_mask == EC_WAKE_ALL_MASK);

    /* Partial clear keeps EC_AP_INT_N asserted. */
    ec_wake_clear(&st, EC_WAKE_MODEM_RI | EC_WAKE_BTN_POWER);
    assert(hw.int_n_asserted);

    /* Full clear deasserts EC_AP_INT_N. */
    ec_wake_clear(&st, EC_WAKE_ALL_MASK);
    assert(!hw.int_n_asserted && st.wake.wake_reason_mask == 0U && st.wake.sw_transition_flags == 0U);

    printf("[PASS] test_wake_latch_and_clear\n");
}

static void test_watchdog_rollback_and_ack(void)
{
    mock_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t st;

    memset(&hw, 0, sizeof(hw));
    hal = mock_make_hal(&hw);
    ec_core_state_init(&st, &hal);

    st.rot_verified = true;
    st.env.active_slot = 1U;
    st.env.last_good_slot = 0U;
    st.env.tries_remaining = 3U;
    st.env.boot_ok = 0U;
    st.watchdog_armed = true;
    st.ap_npor_released = true;

    /* 59.999 s -> still armed, 3 tries remaining. */
    assert(ec_watchdog_tick(&st, 59999U) == EC_RC_OK);
    assert(st.watchdog_armed && st.env.tries_remaining == 3U && st.reset_count == 0U && !st.rolled_back);

    /* +1 ms -> try 3->2, reset #1. */
    assert(ec_watchdog_tick(&st, 1U) == EC_RC_OK);
    assert(st.watchdog_armed && st.env.tries_remaining == 2U && st.reset_count == 1U && !st.rolled_back);

    /* +60 s -> try 2->1, reset #2. */
    assert(ec_watchdog_tick(&st, 60000U) == EC_RC_OK);
    assert(st.watchdog_armed && st.env.tries_remaining == 1U && st.reset_count == 2U && !st.rolled_back);

    /* +60 s -> try 1->0, reset #3, auto-rollback to last_good_slot (0). */
    assert(ec_watchdog_tick(&st, 60000U) == EC_RC_OK);
    assert(!st.watchdog_armed && st.rolled_back && st.reset_count == 3U);
    assert(st.env.active_slot == 0U && st.env.boot_ok == 1U && !hw.ap_npor_released);

    /* Verify ACK_BOOT_OK disarms watchdog before expiry. */
    ec_core_state_init(&st, &hal);
    st.rot_verified = true;
    st.env.active_slot = 1U;
    st.env.last_good_slot = 0U;
    st.env.tries_remaining = 3U;
    st.env.boot_ok = 0U;
    st.watchdog_armed = true;
    assert(ec_watchdog_tick(&st, 30000U) == EC_RC_OK);
    assert(ec_boot_ack_ok(&st) == EC_RC_OK);
    assert(!st.watchdog_armed && st.env.boot_ok == 1U && st.env.last_good_slot == 1U);
    assert(ec_watchdog_tick(&st, 240000U) == EC_RC_OK);
    assert(st.reset_count == 0U && !st.rolled_back);

    printf("[PASS] test_watchdog_rollback_and_ack\n");
}

int main(void)
{
    uint8_t *nor_buf = (uint8_t *)calloc(1U, EC_NOR_TOTAL_SIZE);
    if (nor_buf == NULL) {
        fprintf(stderr, "FATAL: failed to allocate 32 MiB test NOR buffer\n");
        return 1;
    }

    test_sha256_and_crc32_vectors();
    test_i2c_timingr();
    test_boot_verify_valid_and_bbm(nor_buf);
    test_boot_verify_fallbacks_and_tamper(nor_buf);
    test_protocol_all_opcodes_and_limits();
    test_wake_latch_and_clear();
    test_watchdog_rollback_and_ack();

    free(nor_buf);
    printf("[PASS] All test_ec_core suites passed.\n");
    return 0;
}
