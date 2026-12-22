/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Wake-source latch hub (SW1-SW5, BTN_POWER_N, BTN_VOLUME_N, FUSB302B,
 * SW1-isolated EG25-G RI on PC5, XTAL_32K RTC alarm) and EC_AP_INT_N (PB12 OD).
 */

#include <string.h>

#include "ec_core.h"

int ec_wake_sync_int_n(ec_core_state_t *state)
{
    bool should_assert;

    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    should_assert = (state->wake.wake_reason_mask != 0U);
    if (should_assert != state->wake.int_n_asserted) {
        if (state->hal != NULL && state->hal->ap_set_int_n_asserted != NULL) {
            if (state->hal->ap_set_int_n_asserted(state->hal->ctx, should_assert) != 0) {
                /* Leave int_n_asserted unchanged and mark retry pending until sync succeeds. */
                state->wake.int_n_sync_pending = true;
                return EC_RC_ERR_IO;
            }
        }
        state->wake.int_n_asserted = should_assert;
    }
    state->wake.int_n_sync_pending = false;
    return EC_RC_OK;
}

int ec_poll_gnss_and_retry_int(ec_core_state_t *state, int gnss_pin_val)
{
    int rc = EC_RC_OK;

    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    if (gnss_pin_val >= 0 && state->switch_mask_valid) {
        uint8_t next_mask = state->wake.switch_mask;
        if (gnss_pin_val > 0) {
            next_mask |= EC_SW5_GNSS_BIT;
        } else {
            next_mask &= (uint8_t)(~EC_SW5_GNSS_BIT);
        }
        if (next_mask != state->wake.switch_mask) {
            rc = ec_wake_update_switches(state, next_mask);
        }
    }
    if (state->wake.int_n_sync_pending) {
        rc = ec_wake_sync_int_n(state);
    }
    return rc;
}

void ec_wake_init(ec_wake_state_t *w, uint8_t initial_switch_mask)
{
    memset(w, 0, sizeof(*w));
    w->switch_mask = (uint8_t)(initial_switch_mask & 0x1FU);
}

int ec_wake_update_switches(ec_core_state_t *state, uint8_t new_switch_mask)
{
    uint8_t masked = (uint8_t)(new_switch_mask & 0x1FU);
    uint8_t changed;

    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    changed = (uint8_t)((state->wake.switch_mask ^ masked) & 0x1FU);
    state->wake.switch_mask = masked;
    if (changed != 0U) {
        state->wake.sw_transition_flags = (uint8_t)(state->wake.sw_transition_flags | changed);
        if ((changed & EC_SW1_CELL_BIT) != 0U) {
            state->wake.wake_reason_mask |= EC_WAKE_SW1_CELL;
        }
        if ((changed & EC_SW2_WIFI_BT_BIT) != 0U) {
            state->wake.wake_reason_mask |= EC_WAKE_SW2_WIFI_BT;
        }
        if ((changed & EC_SW3_MIC_BIT) != 0U) {
            state->wake.wake_reason_mask |= EC_WAKE_SW3_MIC;
        }
        if ((changed & EC_SW4_CAM_BIT) != 0U) {
            state->wake.wake_reason_mask |= EC_WAKE_SW4_CAM;
        }
        if ((changed & EC_SW5_GNSS_BIT) != 0U) {
            state->wake.wake_reason_mask |= EC_WAKE_SW5_GNSS;
        }
        return ec_wake_sync_int_n(state);
    }
    return EC_RC_OK;
}

int ec_wake_set_button(ec_core_state_t *state, bool is_power, bool pressed)
{
    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    if (is_power) {
        if (pressed && !state->wake.btn_power_pressed) {
            state->wake.wake_reason_mask |= EC_WAKE_BTN_POWER;
        }
        state->wake.btn_power_pressed = (uint8_t)(pressed ? 1U : 0U);
    } else {
        if (pressed && !state->wake.btn_volume_pressed) {
            state->wake.wake_reason_mask |= EC_WAKE_BTN_VOLUME;
        }
        state->wake.btn_volume_pressed = (uint8_t)(pressed ? 1U : 0U);
    }
    return ec_wake_sync_int_n(state);
}

int ec_wake_signal_fusb302b(ec_core_state_t *state)
{
    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    state->wake.wake_reason_mask |= EC_WAKE_FUSB302B_PD;
    return ec_wake_sync_int_n(state);
}

int ec_wake_signal_modem_ri(ec_core_state_t *state)
{
    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    /* Respect SW1 cellular kill-switch when switch_mask is valid.
     * When switch_mask_valid == false, pass RI through because hardware U46 physically gates RI with SW1. */
    if (state->switch_mask_valid && (state->wake.switch_mask & EC_SW1_CELL_BIT) == 0U) {
        return EC_RC_OK;
    }
    state->wake.wake_reason_mask |= EC_WAKE_MODEM_RI;
    return ec_wake_sync_int_n(state);
}

int ec_wake_signal_rtc_alarm(ec_core_state_t *state)
{
    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    state->wake.wake_reason_mask |= EC_WAKE_RTC_ALARM;
    return ec_wake_sync_int_n(state);
}

int ec_wake_clear(ec_core_state_t *state, uint32_t clear_mask)
{
    uint8_t clear_sw = 0U;

    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    if ((clear_mask & EC_WAKE_SW1_CELL) != 0U) {
        clear_sw |= EC_SW1_CELL_BIT;
    }
    if ((clear_mask & EC_WAKE_SW2_WIFI_BT) != 0U) {
        clear_sw |= EC_SW2_WIFI_BT_BIT;
    }
    if ((clear_mask & EC_WAKE_SW3_MIC) != 0U) {
        clear_sw |= EC_SW3_MIC_BIT;
    }
    if ((clear_mask & EC_WAKE_SW4_CAM) != 0U) {
        clear_sw |= EC_SW4_CAM_BIT;
    }
    if ((clear_mask & EC_WAKE_SW5_GNSS) != 0U) {
        clear_sw |= EC_SW5_GNSS_BIT;
    }
    return ec_wake_pop_mask(state, clear_mask, clear_sw);
}

int ec_wake_pop_mask(ec_core_state_t *state, uint32_t clear_mask, uint8_t clear_sw_flags)
{
    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    /* Clear ONLY the specified bits so any concurrently latched bits remain intact. */
    state->wake.wake_reason_mask &= ~clear_mask;
    state->wake.sw_transition_flags &= (uint8_t)(~clear_sw_flags);
    return ec_wake_sync_int_n(state);
}

int ec_wake_pop_all(ec_core_state_t *state,
                    uint32_t *reason_mask_out,
                    uint8_t *sw_transitions_out,
                    bool *pending_after_out)
{
    uint32_t snapped_mask;
    uint8_t snapped_sw;
    int rc;

    if (state == NULL) {
        if (reason_mask_out != NULL) {
            *reason_mask_out = 0U;
        }
        if (sw_transitions_out != NULL) {
            *sw_transitions_out = 0U;
        }
        if (pending_after_out != NULL) {
            *pending_after_out = false;
        }
        return EC_RC_ERR_ARG;
    }

    /* Callers in interrupt environments (zephyr_main.c) hold k_spinlock across this call. */
    snapped_mask = state->wake.wake_reason_mask;
    snapped_sw = state->wake.sw_transition_flags;

    rc = ec_wake_pop_mask(state, snapped_mask, snapped_sw);

    if (reason_mask_out != NULL) {
        *reason_mask_out = snapped_mask;
    }
    if (sw_transitions_out != NULL) {
        *sw_transitions_out = snapped_sw;
    }
    if (pending_after_out != NULL) {
        *pending_after_out = state->wake.int_n_asserted;
    }
    return rc;
}
