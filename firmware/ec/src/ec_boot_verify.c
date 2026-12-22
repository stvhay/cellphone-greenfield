/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * EC-verified SPI NOR boot chain (OPEM env_meta + OPBN boot_nor),
 * strict break-before-make TMUX1574 mux switching, AP_NPOR gating,
 * Slot A <-> B fallback, anti-rollback, and 60 s x try=3 rollback watchdog.
 *
 * Zero dynamic allocation; safe for bare-metal / Zephyr RTOS.
 */

#include <string.h>

#include "ec_core.h"

#define NOR_STREAM_CHUNK_SIZE 4096U

const char *ec_env_source_str(ec_env_source_t src)
{
    switch (src) {
    case EC_ENV_SOURCE_A:
        return "env_meta_a";
    case EC_ENV_SOURCE_B:
        return "env_meta_b";
    default:
        return "none";
    }
}

const char *ec_rc_str(int rc)
{
    switch (rc) {
    case EC_RC_OK:
        return "ok";
    case EC_RC_ERR_ARG:
        return "err_arg";
    case EC_RC_ERR_IO:
        return "err_io";
    case EC_RC_ERR_FORMAT:
        return "err_format";
    case EC_RC_ERR_CRC:
        return "err_crc";
    case EC_RC_ERR_HASH:
        return "err_hash";
    case EC_RC_ERR_SIG:
        return "err_sig";
    case EC_RC_ERR_ROLLBACK:
        return "err_rollback";
    case EC_RC_ERR_MUX_BBM:
        return "err_mux_bbm";
    case EC_RC_ERR_NO_VALID_ENV:
        return "err_no_valid_env";
    case EC_RC_ERR_NO_VALID_SLOT:
        return "err_no_valid_slot";
    case EC_RC_ERR_I2C_HOLD:
        return "err_i2c_hold";
    case EC_RC_ERR_I2C_RANGE:
        return "err_i2c_range";
    default:
        return "err_unknown";
    }
}

void ec_core_state_init(ec_core_state_t *state, const ec_hal_t *hal)
{
    memset(state, 0, sizeof(*state));
    state->hal = hal;
    state->watchdog_timeout_ms = EC_BOOT_WATCHDOG_TIMEOUT_MS;
    state->ec_i2c1_sda_hold_ns = EC_I2C1_TARGET_SDA_HOLD_NS;
    state->battery_pd.charge_cap_mv = EC_CHARGE_MAX_VOLTAGE_MV;
    state->battery_pd.charge_cap_ma = EC_CHARGE_MAX_CURRENT_MA;
    ec_mux_tracker_init(&state->mux);
    ec_wake_init(&state->wake,
                 (uint8_t)(EC_SW1_CELL_BIT | EC_SW2_WIFI_BT_BIT | EC_SW3_MIC_BIT |
                           EC_SW4_CAM_BIT | EC_SW5_GNSS_BIT));
}

/* ============================================================================
 * Break-before-make U43 TMUX1574 tracker
 * ============================================================================ */
void ec_mux_tracker_init(ec_mux_tracker_t *t)
{
    memset(t, 0, sizeof(*t));
    /* Reset pull resistors: PB4 EN_N ext 10k PU -> Hi-Z; PB3 SEL ext 10k PD -> EC. */
    t->en_n = true;
    t->sel = EC_NOR_MUX_OWNER_EC;
}

int ec_mux_set_isolated(ec_mux_tracker_t *t, const ec_hal_t *hal)
{
    if (t == NULL || hal == NULL || hal->mux_set_en_n == NULL) {
        return EC_RC_ERR_ARG;
    }
    if (hal->mux_set_en_n(hal->ctx, true) != 0) {
        return EC_RC_ERR_IO;
    }
    t->en_n = true;
    t->transition_count++;
    return EC_RC_OK;
}

int ec_mux_bbm_switch(ec_mux_tracker_t *t,
                      const ec_hal_t *hal,
                      ec_nor_mux_owner_t target_owner)
{
    if (t == NULL || hal == NULL ||
        hal->mux_set_en_n == NULL || hal->mux_set_sel == NULL) {
        return EC_RC_ERR_ARG;
    }

    /* Step 1: Break (EN_N = 1 -> Hi-Z). */
    if (hal->mux_set_en_n(hal->ctx, true) != 0) {
        return EC_RC_ERR_IO;
    }
    t->en_n = true;
    t->transition_count++;

    /* Step 2: Select target ONLY while isolated. */
    if (!t->en_n) {
        t->bbm_violation = true;
        return EC_RC_ERR_MUX_BBM;
    }
    if (hal->mux_set_sel(hal->ctx, target_owner) != 0) {
        return EC_RC_ERR_IO;
    }
    t->sel = target_owner;
    t->transition_count++;

    /* Step 3: Make (EN_N = 0 -> connect selected bus). */
    if (hal->mux_set_en_n(hal->ctx, false) != 0) {
        return EC_RC_ERR_IO;
    }
    t->en_n = false;
    t->transition_count++;

    return EC_RC_OK;
}

/* ============================================================================
 * OPEM 64-byte LE env_meta record
 * ============================================================================ */
int ec_opem_decode(const uint8_t raw[EC_OPEM_RECORD_SIZE], ec_opem_record_t *out)
{
    ec_opem_record_t r;
    uint32_t calc_crc;
    uint8_t calc_sha[32];

    if (raw == NULL || out == NULL) {
        return EC_RC_ERR_ARG;
    }

    r.magic = ec_read_le32(&raw[0]);
    r.sequence = ec_read_le32(&raw[4]);
    r.active_slot = ec_read_le32(&raw[8]);
    r.tries_remaining = ec_read_le32(&raw[12]);
    r.boot_ok = ec_read_le32(&raw[16]);
    r.min_rollback_counter = ec_read_le32(&raw[20]);
    r.last_good_slot = ec_read_le32(&raw[24]);
    r.header_crc32 = ec_read_le32(&raw[28]);
    memcpy(r.record_sha256, &raw[32], 32U);

    if (r.magic != EC_OPEM_MAGIC ||
        r.active_slot > 1U ||
        r.last_good_slot > 1U ||
        r.tries_remaining > EC_OPEM_MAX_TRIES ||
        r.boot_ok > 1U) {
        return EC_RC_ERR_FORMAT;
    }

    calc_crc = ec_crc32_ieee(raw, EC_OPEM_CRC_LEN);
    if (calc_crc != r.header_crc32) {
        return EC_RC_ERR_CRC;
    }

    ec_sha256(raw, EC_OPEM_HASH_LEN, calc_sha);
    if (!ec_ct_equal(calc_sha, r.record_sha256, 32U)) {
        return EC_RC_ERR_HASH;
    }

    *out = r;
    return EC_RC_OK;
}

void ec_opem_encode(const ec_opem_record_t *rec, uint8_t out[EC_OPEM_RECORD_SIZE])
{
    uint32_t crc;
    uint8_t sha[32];

    ec_write_le32(&out[0], EC_OPEM_MAGIC);
    ec_write_le32(&out[4], rec->sequence);
    ec_write_le32(&out[8], rec->active_slot);
    ec_write_le32(&out[12], rec->tries_remaining);
    ec_write_le32(&out[16], rec->boot_ok);
    ec_write_le32(&out[20], rec->min_rollback_counter);
    ec_write_le32(&out[24], rec->last_good_slot);
    crc = ec_crc32_ieee(out, EC_OPEM_CRC_LEN);
    ec_write_le32(&out[28], crc);
    ec_sha256(out, EC_OPEM_HASH_LEN, sha);
    memcpy(&out[32], sha, 32U);
}

int ec_opem_select_best(const uint8_t raw_a[EC_OPEM_RECORD_SIZE],
                        const uint8_t raw_b[EC_OPEM_RECORD_SIZE],
                        ec_opem_record_t *out,
                        ec_env_source_t *source_out)
{
    ec_opem_record_t a, b;
    bool valid_a = false;
    bool valid_b = false;

    if (out == NULL || source_out == NULL) {
        return EC_RC_ERR_ARG;
    }

    if (raw_a != NULL && ec_opem_decode(raw_a, &a) == EC_RC_OK) {
        valid_a = true;
    }
    if (raw_b != NULL && ec_opem_decode(raw_b, &b) == EC_RC_OK) {
        valid_b = true;
    }

    if (!valid_a && !valid_b) {
        *source_out = EC_ENV_SOURCE_NONE;
        return EC_RC_ERR_NO_VALID_ENV;
    }
    if (valid_a && !valid_b) {
        *out = a;
        *source_out = EC_ENV_SOURCE_A;
        return EC_RC_OK;
    }
    if (!valid_a && valid_b) {
        *out = b;
        *source_out = EC_ENV_SOURCE_B;
        return EC_RC_OK;
    }
    if (b.sequence > a.sequence) {
        *out = b;
        *source_out = EC_ENV_SOURCE_B;
    } else {
        *out = a;
        *source_out = EC_ENV_SOURCE_A;
    }
    return EC_RC_OK;
}

/* ============================================================================
 * OPBN 128-byte LE boot_nor header
 * ============================================================================ */
int ec_opbn_decode(const uint8_t raw[EC_OPBN_HEADER_SIZE], ec_opbn_header_t *out)
{
    ec_opbn_header_t h;
    size_t i;

    if (raw == NULL || out == NULL) {
        return EC_RC_ERR_ARG;
    }

    h.magic = ec_read_le32(&raw[0]);
    h.header_version = ec_read_le32(&raw[4]);
    h.slot_id = ec_read_le32(&raw[8]);
    h.rollback_counter = ec_read_le32(&raw[12]);
    h.payload_size = ec_read_le32(&raw[16]);
    h.flags = ec_read_le32(&raw[20]);
    memcpy(h.payload_sha256, &raw[24], 32U);
    memcpy(h.tropic01_sig, &raw[56], 64U);
    memcpy(h.reserved, &raw[120], 8U);

    if (h.magic != EC_OPBN_MAGIC ||
        h.header_version != EC_OPBN_HEADER_VERSION ||
        h.slot_id > 1U ||
        h.rollback_counter == 0U ||
        h.payload_size == 0U ||
        h.payload_size > EC_OPBN_MAX_PAYLOAD_SIZE ||
        (h.flags & ~EC_OPBN_FLAG_RECOVERY) != 0U) {
        return EC_RC_ERR_FORMAT;
    }

    for (i = 0U; i < sizeof(h.reserved); ++i) {
        if (h.reserved[i] != 0U) {
            return EC_RC_ERR_FORMAT;
        }
    }

    *out = h;
    return EC_RC_OK;
}

void ec_opbn_encode(const ec_opbn_header_t *hdr, uint8_t out[EC_OPBN_HEADER_SIZE])
{
    ec_write_le32(&out[0], EC_OPBN_MAGIC);
    ec_write_le32(&out[4], hdr->header_version);
    ec_write_le32(&out[8], hdr->slot_id);
    ec_write_le32(&out[12], hdr->rollback_counter);
    ec_write_le32(&out[16], hdr->payload_size);
    ec_write_le32(&out[20], hdr->flags);
    memcpy(&out[24], hdr->payload_sha256, 32U);
    memcpy(&out[56], hdr->tropic01_sig, 64U);
    memset(&out[120], 0, 8U);
}

/* ============================================================================
 * Slot verification & EC boot orchestrator
 * ============================================================================ */
static int verify_single_slot(const ec_hal_t *hal,
                              uint32_t expected_slot,
                              uint32_t min_rollback_counter,
                              ec_opbn_header_t *hdr_out,
                              uint8_t measurement_out[32])
{
    uint32_t slot_offset = (expected_slot == 0U) ? EC_NOR_BOOT_A_OFFSET : EC_NOR_BOOT_B_OFFSET;
    uint8_t raw_hdr[EC_OPBN_HEADER_SIZE];
    uint8_t chunk[NOR_STREAM_CHUNK_SIZE];
    uint8_t digest[32];
    ec_opbn_header_t hdr;
    ec_sha256_ctx_t sha_ctx;
    uint32_t remaining;
    uint32_t cur_off;
    int rc;

    if (hal->nor_read(hal->ctx, slot_offset, raw_hdr, sizeof(raw_hdr)) != 0) {
        return EC_RC_ERR_IO;
    }

    rc = ec_opbn_decode(raw_hdr, &hdr);
    if (rc != EC_RC_OK) {
        return rc;
    }
    if (hdr.slot_id != expected_slot) {
        return EC_RC_ERR_FORMAT;
    }
    if (hdr.rollback_counter < min_rollback_counter) {
        return EC_RC_ERR_ROLLBACK;
    }

    /* Stream payload hash in fixed 4 KiB stack chunks (zero dynamic allocation). */
    ec_sha256_init(&sha_ctx);
    remaining = hdr.payload_size;
    cur_off = slot_offset + EC_OPBN_HEADER_SIZE;
    while (remaining > 0U) {
        size_t to_read = (remaining > sizeof(chunk)) ? sizeof(chunk) : (size_t)remaining;
        if (hal->nor_read(hal->ctx, cur_off, chunk, to_read) != 0) {
            return EC_RC_ERR_IO;
        }
        ec_sha256_update(&sha_ctx, chunk, to_read);
        cur_off += (uint32_t)to_read;
        remaining -= (uint32_t)to_read;
    }
    ec_sha256_final(&sha_ctx, digest);

    if (!ec_ct_equal(digest, hdr.payload_sha256, 32U)) {
        return EC_RC_ERR_HASH;
    }

    /* Verify TROPIC01 signature over raw header bytes [0..56]. */
    if (hal->rot_verify_sig(hal->ctx, raw_hdr, EC_OPBN_SIGNED_LEN, hdr.tropic01_sig) != 0) {
        return EC_RC_ERR_SIG;
    }

    /* Compute boot measurement = SHA256(raw_hdr[0..56] || payload_sha256[0..32]). */
    ec_sha256_init(&sha_ctx);
    ec_sha256_update(&sha_ctx, raw_hdr, EC_OPBN_SIGNED_LEN);
    ec_sha256_update(&sha_ctx, digest, 32U);
    ec_sha256_final(&sha_ctx, measurement_out);

    *hdr_out = hdr;
    return EC_RC_OK;
}

int ec_boot_verify_and_release(ec_core_state_t *state,
                               const ec_hal_t *hal,
                               ec_boot_result_t *result_out)
{
    uint8_t raw_env_a[EC_OPEM_RECORD_SIZE];
    uint8_t raw_env_b[EC_OPEM_RECORD_SIZE];
    ec_opem_record_t env;
    ec_env_source_t env_src = EC_ENV_SOURCE_NONE;
    uint32_t candidates[2];
    int last_err = EC_RC_ERR_NO_VALID_SLOT;
    size_t i;
    int rc;

    if (state == NULL || hal == NULL ||
        hal->nor_read == NULL ||
        hal->rot_verify_sig == NULL ||
        hal->rot_extend_measurement == NULL ||
        hal->mux_set_en_n == NULL ||
        hal->mux_set_sel == NULL ||
        hal->ap_set_npor_released == NULL) {
        return EC_RC_ERR_ARG;
    }

    state->hal = hal;
    state->rot_verified = false;
    state->halted_safe = false;
    state->watchdog_armed = false;
    state->watchdog_elapsed_ms = 0U;
    state->ap_npor_released = false;
    state->mux.ap_npor_released = false;
    state->mux.npor_before_verify = false;
    memset(state->measurement_sha256, 0, sizeof(state->measurement_sha256));

    if (result_out != NULL) {
        memset(result_out, 0, sizeof(*result_out));
        result_out->env_source = EC_ENV_SOURCE_NONE;
    }

    /* Strictly hold AP_NPOR LOW before touching U24. */
    if (hal->ap_set_npor_released(hal->ctx, false) != 0) {
        state->halted_safe = true;
        return EC_RC_ERR_IO;
    }

    /* Strictly acquire U24 NOR bus for EC using break-before-make. */
    rc = ec_mux_bbm_switch(&state->mux, hal, EC_NOR_MUX_OWNER_EC);
    if (rc != EC_RC_OK) {
        state->halted_safe = true;
        if (result_out != NULL) {
            result_out->last_error = rc;
        }
        return rc;
    }

    /* Read redundant OPEM records from env_meta_a and env_meta_b. */
    rc = hal->nor_read(hal->ctx, EC_NOR_ENV_META_A_OFFSET, raw_env_a, sizeof(raw_env_a));
    if (rc != 0) {
        memset(raw_env_a, 0, sizeof(raw_env_a));
    }
    rc = hal->nor_read(hal->ctx, EC_NOR_ENV_META_B_OFFSET, raw_env_b, sizeof(raw_env_b));
    if (rc != 0) {
        memset(raw_env_b, 0, sizeof(raw_env_b));
    }

    rc = ec_opem_select_best(raw_env_a, raw_env_b, &env, &env_src);
    if (rc != EC_RC_OK) {
        (void)ec_mux_set_isolated(&state->mux, hal);
        state->halted_safe = true;
        state->env_source = EC_ENV_SOURCE_NONE;
        if (result_out != NULL) {
            result_out->env_source = EC_ENV_SOURCE_NONE;
            result_out->bbm_ok = !state->mux.bbm_violation;
            result_out->last_error = rc;
        }
        return rc;
    }

    state->env = env;
    state->env_source = env_src;

    candidates[0] = env.active_slot;
    candidates[1] = 1U - env.active_slot;

    for (i = 0U; i < 2U; ++i) {
        uint32_t slot = candidates[i];
        ec_opbn_header_t hdr;
        uint8_t measurement[32];

        rc = verify_single_slot(hal, slot, env.min_rollback_counter, &hdr, measurement);
        if (rc != EC_RC_OK) {
            last_err = rc;
            continue;
        }

        /* Extend TROPIC01 measurement BEFORE handing off SPI bus or releasing AP. */
        if (hal->rot_extend_measurement(hal->ctx, slot, measurement) != 0) {
            last_err = EC_RC_ERR_IO;
            continue;
        }

        /* Guard invariant: AP_NPOR MUST still be LOW prior to mux handoff. */
        if (state->ap_npor_released || state->mux.ap_npor_released) {
            state->mux.npor_before_verify = true;
            state->halted_safe = true;
            return EC_RC_ERR_MUX_BBM;
        }

        /* Break-before-make handoff of U24 SPI mux to AP (U1). */
        rc = ec_mux_bbm_switch(&state->mux, hal, EC_NOR_MUX_OWNER_AP);
        if (rc != EC_RC_OK) {
            state->halted_safe = true;
            if (result_out != NULL) {
                result_out->last_error = rc;
            }
            return rc;
        }

        if (state->mux.bbm_violation) {
            (void)ec_mux_set_isolated(&state->mux, hal);
            state->halted_safe = true;
            return EC_RC_ERR_MUX_BBM;
        }

        /* Commit verified state and release AP_NPOR HIGH. */
        state->rot_verified = true;
        state->active_rollback_counter = hdr.rollback_counter;
        memcpy(state->measurement_sha256, measurement, 32U);
        if (slot != env.active_slot) {
            state->env.active_slot = slot;
            state->env_dirty = true;
        }
        if (hdr.rollback_counter > state->env.min_rollback_counter) {
            state->env.min_rollback_counter = hdr.rollback_counter;
            state->env_dirty = true;
        }

        if (hal->ap_set_npor_released(hal->ctx, true) != 0) {
            state->halted_safe = true;
            return EC_RC_ERR_IO;
        }
        state->ap_npor_released = true;
        state->mux.ap_npor_released = true;

        /* Arm 60 s boot-health watchdog if slot is pending ACK_BOOT_OK. */
        if (state->env.boot_ok == 0U) {
            state->watchdog_armed = true;
            state->watchdog_elapsed_ms = 0U;
            state->watchdog_timeout_ms = EC_BOOT_WATCHDOG_TIMEOUT_MS;
        }

        if (result_out != NULL) {
            result_out->ok = true;
            result_out->selected_slot = slot;
            result_out->rollback_counter = hdr.rollback_counter;
            result_out->fallback_used = (i > 0U);
            result_out->ap_npor_released = true;
            result_out->bbm_ok = (!state->mux.bbm_violation && !state->mux.npor_before_verify);
            result_out->env_source = env_src;
            result_out->env_sequence = env.sequence;
            memcpy(result_out->measurement_sha256, measurement, 32U);
            result_out->last_error = EC_RC_OK;
        }
        return EC_RC_OK;
    }

    /* Both slots failed: isolate mux Hi-Z and keep AP_NPOR strictly LOW. */
    (void)ec_mux_set_isolated(&state->mux, hal);
    state->halted_safe = true;
    if (result_out != NULL) {
        result_out->ok = false;
        result_out->ap_npor_released = false;
        result_out->bbm_ok = (!state->mux.bbm_violation && !state->mux.npor_before_verify);
        result_out->env_source = env_src;
        result_out->env_sequence = env.sequence;
        result_out->last_error = last_err;
    }
    return last_err;
}

int ec_boot_ack_ok(ec_core_state_t *state)
{
    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    if (!state->rot_verified) {
        return EC_RC_ERR_SIG;
    }

    state->env.boot_ok = 1U;
    state->env.last_good_slot = state->env.active_slot;
    state->env.tries_remaining = EC_OPEM_MAX_TRIES;
    state->env.sequence += 1U;
    state->env_dirty = true;
    state->watchdog_armed = false;
    state->watchdog_elapsed_ms = 0U;
    return EC_RC_OK;
}

int ec_watchdog_tick(ec_core_state_t *state, uint32_t delta_ms)
{
    uint32_t timeout;

    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    if (!state->watchdog_armed || state->env.boot_ok != 0U) {
        return EC_RC_OK;
    }

    timeout = (state->watchdog_timeout_ms > 0U)
                  ? state->watchdog_timeout_ms
                  : EC_BOOT_WATCHDOG_TIMEOUT_MS;

    if (UINT32_MAX - state->watchdog_elapsed_ms < delta_ms) {
        state->watchdog_elapsed_ms = UINT32_MAX;
    } else {
        state->watchdog_elapsed_ms += delta_ms;
    }

    while (state->watchdog_armed && state->watchdog_elapsed_ms >= timeout) {
        state->watchdog_elapsed_ms -= timeout;
        state->reset_count += 1U;

        if (state->hal != NULL && state->hal->ap_set_npor_released != NULL) {
            (void)state->hal->ap_set_npor_released(state->hal->ctx, false);
        }
        state->ap_npor_released = false;
        state->mux.ap_npor_released = false;

        if (state->env.tries_remaining > 0U) {
            state->env.tries_remaining -= 1U;
            state->env.sequence += 1U;
            state->env_dirty = true;
        }

        if (state->env.tries_remaining == 0U) {
            /* Exhausted all 3 tries -> auto-rollback to last_good_slot. */
            state->env.active_slot = state->env.last_good_slot;
            state->env.boot_ok = 1U;
            state->rolled_back = true;
            state->watchdog_armed = false;
            state->watchdog_elapsed_ms = 0U;
            state->env_dirty = true;
        } else {
            /* Retry same slot after reset pulse. */
            if (state->hal != NULL && state->hal->ap_set_npor_released != NULL) {
                (void)state->hal->ap_set_npor_released(state->hal->ctx, true);
            }
            state->ap_npor_released = true;
            state->mux.ap_npor_released = true;
        }
    }

    return EC_RC_OK;
}
