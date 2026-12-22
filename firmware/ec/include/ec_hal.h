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

/* Return code for nv_load_journal() distinguishing explicit empty NV from I/O error (B01).
 *   0           : journal loaded (*len_out bytes written)
 *   EC_NV_EMPTY : NV storage read cleanly and holds no journal
 *   < 0         : I/O, integrity, or argument error (must fail closed)
 */
#define EC_NV_EMPTY                     1

/* U43 TMUX1574PWR NOR SPI mux ownership (TI Table 1 physical levels):
 *   PB3 SEL = 0 -> A-side (EC SPI3, ext 10k PD -> EC owns at reset)
 *   PB3 SEL = 1 -> B-side (AP FSPI_M2)
 *   PB4 EN_N = 1 -> Hi-Z isolated (ext 10k PU -> Hi-Z at reset)
 *   PB4 EN_N = 0 -> connected
 */
typedef enum ec_nor_mux_owner {
    EC_NOR_MUX_OWNER_EC = 0,
    EC_NOR_MUX_OWNER_AP = 1
} ec_nor_mux_owner_t;

typedef struct ec_hal {
    void *ctx;

    /* Read bytes from U24 (W25Q256JWEIQ) SPI NOR starting at 25-bit byte offset. Returns 0 on success. */
    int (*nor_read)(void *ctx, uint32_t offset, uint8_t *buf, size_t len);

    /* Erase a 4 KiB sector in U24 SPI NOR at 4 KiB-aligned byte offset (0x21 4-byte command). Returns 0 on success. */
    int (*nor_erase_sector)(void *ctx, uint32_t offset);

    /* Program bytes into erased U24 SPI NOR starting at byte offset (0x12 4-byte page program). Returns 0 on success. */
    int (*nor_program)(void *ctx, uint32_t offset, const uint8_t *data, size_t len);

    /* Verify a 64-byte TROPIC01 signature over msg[0..msg_len].
     * Returns 0 if signature is VALID, non-zero if invalid or transport error. */
    int (*rot_verify_sig)(void *ctx,
                          const uint8_t *msg,
                          size_t msg_len,
                          const uint8_t sig[64]);

    /* Extend TROPIC01 PCR/boot measurement with 32-byte digest. Returns 0 on success. */
    int (*rot_extend_measurement)(void *ctx, uint32_t slot_id, const uint8_t digest[32]);

    /* Read authoritative TROPIC01 monotonic rollback floor (>= 1). Returns 0 on success. */
    int (*rot_get_monotonic_floor)(void *ctx, uint32_t *out_floor);

    /* Advance TROPIC01 monotonic rollback floor (only invoked after ACK_BOOT_OK). Returns 0 on success. */
    int (*rot_commit_monotonic_floor)(void *ctx, uint32_t new_floor);

    /* Control U2 TROPIC01 TXU0304 bus-mux OEs (PB1 EC_OE, PB2 AP_OE) with break-before-make:
     * callers must disable both (false, false) before enabling one side. Both true is forbidden. */
    int (*rot_set_mux_oe)(void *ctx, bool ec_oe, bool ap_oe);

    /* U43 TMUX1574 EN_N physical level (PB4). en_n=true (HIGH) -> Hi-Z isolated; en_n=false (LOW) -> enabled. */
    int (*mux_set_en_n)(void *ctx, bool en_n);

    /* U43 TMUX1574 SEL physical level (PB3). Must only change while EN_N is true (break-before-make). */
    int (*mux_set_sel)(void *ctx, ec_nor_mux_owner_t owner);

    /* EC_AP_RST_REL_H / AP_NPOR physical level (PB0). released=false holds AP in reset; true releases AP. */
    int (*ap_set_npor_released)(void *ctx, bool released);

    /* EC_AP_INT_N open-drain interrupt output (PB12). asserted=true pulls line LOW. */
    int (*ap_set_int_n_asserted)(void *ctx, bool asserted);

    /* Program STM32U575 I2C1->TIMINGR and read back + validate against >= 100 ns t_HD;DAT. Returns 0 on success. */
    int (*i2c1_apply_and_verify_timingr)(void *ctx, uint32_t timingr, uint32_t pclk_hz);

    /* Optional readback of live STM32U575 I2C1->TIMINGR register for post-resume/clock-change revalidation. */
    int (*i2c1_read_timingr)(void *ctx, uint32_t *out_timingr);

    /* Program BQ25890 conservative charge limit (never exceeds hardware ceilings). Returns 0 on success. */
    int (*charger_set_conservative_limit)(void *ctx, uint16_t max_voltage_mv, uint16_t max_current_ma);

    /* Program XTAL_32K RTC wake alarm offset in seconds (0 cancels). Returns 0 on success. */
    int (*rtc_set_alarm_s)(void *ctx, uint32_t seconds_from_now);

    /* Optional EC-internal NV 2-phase ACK journal (OPAJ wire format, EC_ACK_JOURNAL_SIZE bytes)
     * for durably recording ACK_BOOT_OK + MC0/MC1 floor targets while AP owns U2 and U24.
     * nv_save_journal must persist before ACK returns; nv_clear_journal is invoked ONLY after
     * MC0/MC1 and alternate-NOR reconciliation all succeed on the next boot gate. */
    int (*nv_save_journal)(void *ctx, const uint8_t *raw, size_t len);
    int (*nv_load_journal)(void *ctx, uint8_t *raw_out, size_t cap, size_t *len_out);
    int (*nv_clear_journal)(void *ctx);

    /* Independent TROPIC01 monotonic counter (MC1) for non-A/B boot_idb.
     * Both getter and committer are REQUIRED whenever defer_rot_commit_to_gate == true (B01);
     * default-to-1 when NULL applies strictly to non-deferred offline test/CLI callers. */
    int (*rot_get_idb_monotonic_floor)(void *ctx, uint32_t *out_floor);
    int (*rot_commit_idb_monotonic_floor)(void *ctx, uint32_t new_floor);
} ec_hal_t;

#ifdef __cplusplus
}
#endif

#endif /* OPENPHONE_EC_HAL_H_ */
