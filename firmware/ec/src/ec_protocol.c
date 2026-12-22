/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * AP_EC_I2C (1.8 V, target 0x38) host-command dispatcher and I2C target framing.
 * Strictly implements the 8 allowlisted opcodes (0x01..0x08); rejects all
 * other 248 opcodes with EC_ERR_UNSUPPORTED (0xFE) and zero state mutation.
 */

#include <string.h>

#include "ec_core.h"

uint8_t ec_protocol_handle_cmd(ec_core_state_t *state,
                               uint8_t opcode,
                               const uint8_t *req,
                               size_t req_len,
                               uint8_t *resp,
                               size_t resp_cap,
                               size_t *resp_len_out)
{
    size_t i;

    if (resp_len_out != NULL) {
        *resp_len_out = 0U;
    }
    if (state == NULL || resp == NULL || resp_len_out == NULL) {
        return EC_ERR_INVALID_ARG;
    }
    if (req_len > 0U && req == NULL) {
        return EC_ERR_INVALID_ARG;
    }

    switch (opcode) {
    case EC_OP_GET_SWITCH_STATE:
        if (req_len != 0U || resp_cap < EC_RESP_LEN_SWITCH_STATE) {
            return EC_ERR_BAD_LEN;
        }
        if (!state->switch_mask_valid) {
            return EC_ERR_BAD_STATE;
        }
        resp[0] = state->wake.switch_mask;
        resp[1] = state->wake.btn_power_pressed;
        resp[2] = state->wake.btn_volume_pressed;
        resp[3] = state->wake.sw_transition_flags;
        *resp_len_out = EC_RESP_LEN_SWITCH_STATE;
        return EC_STATUS_OK;

    case EC_OP_GET_RAIL_TELEMETRY:
        if (req_len != 0U || resp_cap < EC_RESP_LEN_RAIL_TELEMETRY) {
            return EC_ERR_BAD_LEN;
        }
        for (i = 0U; i < 4U; ++i) {
            size_t off = i * 6U;
            ec_write_le16(&resp[off], state->rails[i].voltage_mv);
            ec_write_le16(&resp[off + 2U], (uint16_t)state->rails[i].current_ma);
            ec_write_le16(&resp[off + 4U], state->rails[i].power_mw);
        }
        ec_write_le32(&resp[24], state->ec_i2c1_sda_hold_ns);
        *resp_len_out = EC_RESP_LEN_RAIL_TELEMETRY;
        return EC_STATUS_OK;

    case EC_OP_GET_BATTERY_PD:
        if (req_len != 0U || resp_cap < EC_RESP_LEN_BATTERY_PD) {
            return EC_ERR_BAD_LEN;
        }
        ec_write_le16(&resp[0], state->battery_pd.vbat_mv);
        ec_write_le16(&resp[2], (uint16_t)state->battery_pd.ibat_ma);
        resp[4] = state->battery_pd.charge_status;
        resp[5] = state->battery_pd.jeita_fault;
        ec_write_le16(&resp[6], state->battery_pd.pd_contract_mv);
        ec_write_le16(&resp[8], state->battery_pd.pd_contract_ma);
        resp[10] = state->battery_pd.pd_attached;
        resp[11] = 0U;
        ec_write_le16(&resp[12], state->battery_pd.charge_cap_mv);
        ec_write_le16(&resp[14], state->battery_pd.charge_cap_ma);
        *resp_len_out = EC_RESP_LEN_BATTERY_PD;
        return EC_STATUS_OK;

    case EC_OP_GET_BOOT_STATUS:
        if (req_len != 0U || resp_cap < EC_RESP_LEN_BOOT_STATUS) {
            return EC_ERR_BAD_LEN;
        }
        resp[0] = state->recovery_active ? EC_BOOT_SLOT_RECOVERY : (uint8_t)state->env.active_slot;
        resp[1] = (uint8_t)state->env.tries_remaining;
        resp[2] = (uint8_t)state->env.boot_ok;
        resp[3] = (uint8_t)(state->rot_verified ? 1U : 0U);
        ec_write_le32(&resp[4], state->active_rollback_counter);
        ec_write_le32(&resp[8], state->env.min_rollback_counter);
        resp[12] = (uint8_t)(state->watchdog_armed ? 1U : 0U);
        resp[13] = (uint8_t)(state->rolled_back ? 1U : 0U);
        resp[14] = (uint8_t)state->env.last_good_slot;
        resp[15] = (uint8_t)((state->ap_npor_released ? EC_BOOT_STATUS_FLAG_NPOR_REL : 0U) |
                             (state->recovery_active ? EC_BOOT_STATUS_FLAG_RECOVERY : 0U));
        memcpy(&resp[16], state->measurement_sha256, 32U);
        *resp_len_out = EC_RESP_LEN_BOOT_STATUS;
        return EC_STATUS_OK;

    case EC_OP_ACK_BOOT_OK:
        if (req_len != 0U || resp_cap < EC_RESP_LEN_ACK_BOOT_OK) {
            return EC_ERR_BAD_LEN;
        }
        if (ec_boot_ack_ok(state) != EC_RC_OK) {
            return EC_ERR_BAD_STATE;
        }
        resp[0] = (uint8_t)state->env.active_slot;
        resp[1] = (uint8_t)state->env.boot_ok;
        resp[2] = (uint8_t)(state->watchdog_armed ? 1U : 0U);
        resp[3] = (uint8_t)state->env.tries_remaining;
        *resp_len_out = EC_RESP_LEN_ACK_BOOT_OK;
        return EC_STATUS_OK;

    case EC_OP_GET_WAKE_REASON: {
        uint32_t popped_mask = 0U;
        uint8_t popped_sw = 0U;
        bool pending_after = false;

        if (req_len != 0U || resp_cap < EC_RESP_LEN_WAKE_REASON) {
            return EC_ERR_BAD_LEN;
        }
        /* Atomic read-to-clear of ONLY the returned wake bits; preserves concurrent new bits.
         * If deasserting EC_AP_INT_N fails, pending_after truthfully stays true for retry. */
        (void)ec_wake_pop_all(state, &popped_mask, &popped_sw, &pending_after);
        ec_write_le32(&resp[0], popped_mask);
        resp[4] = (uint8_t)(pending_after ? 1U : 0U);
        resp[5] = popped_sw;
        resp[6] = 0U;
        resp[7] = 0U;
        *resp_len_out = EC_RESP_LEN_WAKE_REASON;
        return EC_STATUS_OK;
    }

    case EC_OP_SET_RTC_ALARM: {
        uint32_t alarm_s;
        if (req_len != 4U || resp_cap < EC_RESP_LEN_SET_RTC_ALARM) {
            return EC_ERR_BAD_LEN;
        }
        alarm_s = ec_read_le32(req);
        if (alarm_s > EC_RTC_ALARM_MAX_SECONDS) {
            return EC_ERR_INVALID_ARG;
        }
        /* Never report OK when RTC HAL hook is absent or fails. */
        if (state->hal == NULL || state->hal->rtc_set_alarm_s == NULL) {
            return EC_ERR_BAD_STATE;
        }
        if (state->hal->rtc_set_alarm_s(state->hal->ctx, alarm_s) != 0) {
            return EC_ERR_BAD_STATE;
        }
        state->rtc_alarm_s = alarm_s;
        ec_write_le32(resp, state->rtc_alarm_s);
        *resp_len_out = EC_RESP_LEN_SET_RTC_ALARM;
        return EC_STATUS_OK;
    }

    case EC_OP_SET_CHARGE_LIMIT_CONSERVATIVE: {
        uint16_t max_mv;
        uint16_t max_ma;
        if (req_len != 4U || resp_cap < EC_RESP_LEN_SET_CHARGE_LIMIT) {
            return EC_ERR_BAD_LEN;
        }
        max_mv = ec_read_le16(&req[0]);
        max_ma = ec_read_le16(&req[2]);

        /* Reject 0, nonsense lows, or any value exceeding BQ25890 JEITA/OVP ceilings. */
        if (max_mv < EC_CHARGE_MIN_VOLTAGE_MV || max_mv > EC_CHARGE_MAX_VOLTAGE_MV ||
            max_ma < EC_CHARGE_MIN_CURRENT_MA || max_ma > EC_CHARGE_MAX_CURRENT_MA) {
            return EC_ERR_POLICY_DENIED;
        }

        /* Never report OK when charger HAL hook is absent or fails. */
        if (state->hal == NULL || state->hal->charger_set_conservative_limit == NULL) {
            return EC_ERR_BAD_STATE;
        }
        if (state->hal->charger_set_conservative_limit(state->hal->ctx, max_mv, max_ma) != 0) {
            return EC_ERR_BAD_STATE;
        }
        state->battery_pd.charge_cap_mv = max_mv;
        state->battery_pd.charge_cap_ma = max_ma;
        ec_write_le16(&resp[0], state->battery_pd.charge_cap_mv);
        ec_write_le16(&resp[2], state->battery_pd.charge_cap_ma);
        *resp_len_out = EC_RESP_LEN_SET_CHARGE_LIMIT;
        return EC_STATUS_OK;
    }

    default:
        /* All other 248 opcodes (0x00, 0x09..0xFF): unsupported, zero state mutation. */
        return EC_ERR_UNSUPPORTED;
    }
}

/* ============================================================================
 * I2C target transaction framing (combined write->repeated-START->read & split)
 * ============================================================================ */
static void i2c_target_dispatch_pending(ec_i2c_target_ctx_t *t, ec_core_state_t *state)
{
    size_t resp_len = 0U;
    uint8_t status;

    if (!t->rx_pending_dispatch) {
        return;
    }

    if (t->rx_overflow || t->rx_len == 0U) {
        t->tx_buf[0] = EC_ERR_BAD_LEN;
        t->tx_len = 1U;
    } else {
        status = ec_protocol_handle_cmd(state,
                                        t->rx_buf[0],
                                        (t->rx_len > 1U) ? &t->rx_buf[1] : NULL,
                                        t->rx_len - 1U,
                                        &t->tx_buf[1],
                                        sizeof(t->tx_buf) - 1U,
                                        &resp_len);
        t->tx_buf[0] = status;
        t->tx_len = 1U + resp_len;
    }

    t->rx_len = 0U;
    t->rx_overflow = false;
    t->rx_pending_dispatch = false;
    t->tx_pos = 0U;
    t->tx_ready = true;
}

void ec_i2c_target_init(ec_i2c_target_ctx_t *t)
{
    if (t != NULL) {
        memset(t, 0, sizeof(*t));
    }
}

int ec_i2c_target_on_write_requested(ec_i2c_target_ctx_t *t)
{
    if (t == NULL) {
        return EC_RC_ERR_ARG;
    }
    t->rx_len = 0U;
    t->rx_overflow = false;
    t->rx_pending_dispatch = false;
    t->tx_ready = false;
    t->tx_reading = false;
    t->tx_len = 0U;
    t->tx_pos = 0U;
    return EC_RC_OK;
}

int ec_i2c_target_on_write_received(ec_i2c_target_ctx_t *t, uint8_t val)
{
    if (t == NULL) {
        return EC_RC_ERR_ARG;
    }
    t->rx_pending_dispatch = true;
    if (t->rx_len < sizeof(t->rx_buf)) {
        t->rx_buf[t->rx_len++] = val;
        return EC_RC_OK;
    }
    t->rx_overflow = true;
    return EC_RC_ERR_IO;
}

int ec_i2c_target_on_read_requested(ec_i2c_target_ctx_t *t,
                                    ec_core_state_t *state,
                                    uint8_t *val_out)
{
    if (t == NULL || state == NULL || val_out == NULL) {
        return EC_RC_ERR_ARG;
    }

    /* Combined write->repeated-START->read: dispatch pending RX buffer ONCE now. */
    if (t->rx_pending_dispatch) {
        i2c_target_dispatch_pending(t, state);
    }

    t->tx_pos = 0U;
    if (t->tx_ready && t->tx_len > 0U) {
        t->tx_reading = true;
        *val_out = t->tx_buf[t->tx_pos++];
    } else {
        t->tx_reading = true;
        *val_out = EC_ERR_UNSUPPORTED;
    }
    return EC_RC_OK;
}

int ec_i2c_target_on_read_processed(ec_i2c_target_ctx_t *t, uint8_t *val_out)
{
    if (t == NULL || val_out == NULL) {
        return EC_RC_ERR_ARG;
    }
    if (t->tx_ready && t->tx_pos < t->tx_len) {
        *val_out = t->tx_buf[t->tx_pos++];
    } else {
        *val_out = 0x00U;
    }
    return EC_RC_OK;
}

int ec_i2c_target_on_stop(ec_i2c_target_ctx_t *t, ec_core_state_t *state)
{
    if (t == NULL || state == NULL) {
        return EC_RC_ERR_ARG;
    }

    if (t->rx_pending_dispatch) {
        /* Split write-only transaction followed by STOP: dispatch ONCE and stage TX for next read. */
        i2c_target_dispatch_pending(t, state);
        t->tx_reading = false;
    } else if (t->tx_reading) {
        /* End of a read (combined or split): invalidate TX buffer so no stale bytes leak. */
        t->tx_ready = false;
        t->tx_reading = false;
        t->tx_len = 0U;
        t->tx_pos = 0U;
    }
    return EC_RC_OK;
}
