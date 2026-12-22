/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Hardware abstraction layer callbacks for Zephyr STM32U575 EC and host tests.
 */

#ifndef OPENPHONE_EC_HAL_H_
#define OPENPHONE_EC_HAL_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* U43 TMUX1574 NOR SPI mux ownership (PB3 SEL, ext 10k PD -> EC owns at reset). */
typedef enum ec_nor_mux_owner {
    EC_NOR_MUX_OWNER_EC = 0,
    EC_NOR_MUX_OWNER_AP = 1
} ec_nor_mux_owner_t;

typedef struct ec_hal {
    void *ctx;

    /* Read bytes from U24 (W25Q256JWEIQ) SPI NOR starting at byte offset. Returns 0 on success. */
    int (*nor_read)(void *ctx, uint32_t offset, uint8_t *buf, size_t len);

    /* Read the 32-byte RoT verification key or verify a 64-byte TROPIC01 signature over msg[0..msg_len].
     * Returns 0 if signature is VALID, non-zero if invalid or transport error. */
    int (*rot_verify_sig)(void *ctx,
                          const uint8_t *msg,
                          size_t msg_len,
                          const uint8_t sig[64]);

    /* Extend TROPIC01 PCR/boot measurement with 32-byte digest. Returns 0 on success. */
    int (*rot_extend_measurement)(void *ctx, uint32_t slot_id, const uint8_t digest[32]);

    /* U43 TMUX1574 EN_N control (PB4, active LOW). en_n=true -> Hi-Z isolated; en_n=false -> enabled. */
    int (*mux_set_en_n)(void *ctx, bool en_n);

    /* U43 TMUX1574 SEL control (PB3). Must only be toggled while EN_N is true (break-before-make). */
    int (*mux_set_sel)(void *ctx, ec_nor_mux_owner_t owner);

    /* EC_AP_RST_REL_H / AP_NPOR release (PB0). released=false holds AP in reset; true releases AP. */
    int (*ap_set_npor_released)(void *ctx, bool released);

    /* EC_AP_INT_N open-drain interrupt output (PB12). asserted=true pulls line LOW. */
    int (*ap_set_int_n_asserted)(void *ctx, bool asserted);

    /* Optional hook invoked when conservative charge limit changes (never exceeds BQ25890 ceilings). */
    int (*charger_set_conservative_limit)(void *ctx, uint16_t max_voltage_mv, uint16_t max_current_ma);

    /* Optional hook invoked when XTAL_32K RTC alarm offset is programmed (0 cancels). */
    int (*rtc_set_alarm_s)(void *ctx, uint32_t seconds_from_now);
} ec_hal_t;

#ifdef __cplusplus
}
#endif

#endif /* OPENPHONE_EC_HAL_H_ */
