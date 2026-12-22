/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Zephyr RTOS entry point and STM32U575 Rev B peripheral glue.
 * Guarded by __ZEPHYR__ so the core C11 files compile cleanly on host toolchains.
 */

#ifdef __ZEPHYR__

#include <zephyr/device.h>
#include <zephyr/drivers/clock_control.h>
#if DT_NODE_HAS_PROP(DT_NODELABEL(i2c1), clocks) && \
    DT_NODE_HAS_COMPAT(DT_CLOCKS_CTLR(DT_NODELABEL(i2c1)), st_stm32u5_rcc)
#include <zephyr/drivers/clock_control/stm32_clock_control.h>
#endif
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/i2c.h>
#include <zephyr/drivers/spi.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/sys_io.h>
#include <string.h>

#include "ec_core.h"

LOG_MODULE_REGISTER(openphone_ec, LOG_LEVEL_INF);

#define ZEPHYR_USER_NODE DT_PATH(zephyr_user)

/* Output GPIOs from zephyr,user (physical GPIO_ACTIVE_HIGH; PB12 OD active-LOW). */
static const struct gpio_dt_spec ap_npor_gpio       = GPIO_DT_SPEC_GET(ZEPHYR_USER_NODE, ap_rst_rel_gpios);
static const struct gpio_dt_spec rot_ec_oe_gpio     = GPIO_DT_SPEC_GET(ZEPHYR_USER_NODE, rot_ec_oe_gpios);
static const struct gpio_dt_spec rot_ap_oe_gpio     = GPIO_DT_SPEC_GET(ZEPHYR_USER_NODE, rot_ap_oe_gpios);
static const struct gpio_dt_spec nor_mux_sel_gpio   = GPIO_DT_SPEC_GET(ZEPHYR_USER_NODE, nor_mux_sel_gpios);
static const struct gpio_dt_spec nor_mux_en_n_gpio  = GPIO_DT_SPEC_GET(ZEPHYR_USER_NODE, nor_mux_en_n_gpios);
static const struct gpio_dt_spec audio_mux_sel_gpio = GPIO_DT_SPEC_GET(ZEPHYR_USER_NODE, audio_mux_sel_gpios);
static const struct gpio_dt_spec osc_12m288_en_gpio = GPIO_DT_SPEC_GET(ZEPHYR_USER_NODE, osc_12m288_en_gpios);
static const struct gpio_dt_spec ap_int_n_gpio      = GPIO_DT_SPEC_GET(ZEPHYR_USER_NODE, ap_int_n_gpios);

/* Input GPIOs from gpio-keys (SW1-SW5, BTN_POWER_N, BTN_VOLUME_N, EG25-G RI). */
static const struct gpio_dt_spec kill_sw_cell_gpio  = GPIO_DT_SPEC_GET(DT_NODELABEL(kill_sw_cell), gpios);
static const struct gpio_dt_spec kill_sw_wifi_gpio  = GPIO_DT_SPEC_GET(DT_NODELABEL(kill_sw_wifi), gpios);
static const struct gpio_dt_spec kill_sw_mic_n_gpio = GPIO_DT_SPEC_GET(DT_NODELABEL(kill_sw_mic_n), gpios);
static const struct gpio_dt_spec kill_sw_cam_gpio   = GPIO_DT_SPEC_GET(DT_NODELABEL(kill_sw_cam), gpios);
static const struct gpio_dt_spec kill_sw_gnss_gpio  = GPIO_DT_SPEC_GET(DT_NODELABEL(kill_sw_gnss), gpios);
static const struct gpio_dt_spec btn_power_gpio     = GPIO_DT_SPEC_GET(DT_NODELABEL(btn_power_n), gpios);
static const struct gpio_dt_spec btn_volume_gpio    = GPIO_DT_SPEC_GET(DT_NODELABEL(btn_volume_n), gpios);
static const struct gpio_dt_spec modem_ri_gpio      = GPIO_DT_SPEC_GET(DT_NODELABEL(modem_ri_wake), gpios);

static const struct device *i2c1_dev = DEVICE_DT_GET(DT_NODELABEL(i2c1));
static const struct device *i2c2_dev = DEVICE_DT_GET(DT_NODELABEL(i2c2));
static const struct device *spi1_dev = DEVICE_DT_GET(DT_NODELABEL(spi1));
static const struct spi_dt_spec u24_nor_spi =
    SPI_DT_SPEC_GET(DT_NODELABEL(u24_nor), SPI_WORD_SET(8) | SPI_TRANSFER_MSB, 0U);

/* STM32U575 I2C1 register offsets (RM0456) for TIMINGR programming & readback verification. */
#define STM32U5_I2C1_BASE    DT_REG_ADDR(DT_NODELABEL(i2c1))
#define STM32U5_I2C_CR1_OFF  0x00U
#define STM32U5_I2C_TIMINGR_OFF 0x10U
#define STM32U5_I2C_CR1_PE   BIT(0)
#define EC_I2C1_BUS_FREQ_HZ  400000U
#define EC_MAIN_POLL_MS      250U
#define EC_TICKS_PER_SEC     4U /* 4 x 250 ms = 1,000 ms watchdog tick */

static ec_core_state_t g_ec_state;
static ec_i2c_target_ctx_t g_i2c_target_ctx;
static struct k_spinlock g_ec_lock;
/* Phase 5 bring-up stubs (.bss RAM; see firmware/ec/README.md): replaced by SPI1 TROPIC01
 * monotonic counters + STM32U575 BKPSRAM/internal-flash NV journal on hardware bring-up. */
static uint32_t g_rot_monotonic_floor = 1U;
static uint32_t g_rot_idb_monotonic_floor = 1U;
static bool g_nv_journal_valid;
static uint8_t g_nv_journal_buf[EC_ACK_JOURNAL_SIZE];
static volatile bool g_cold_start_requested;
static volatile bool g_boot_gate_in_progress;

/* GPIO interrupt callbacks + deferred work item for sampling input pins safely. */
static struct gpio_callback g_gpio_cb_a;
static struct gpio_callback g_gpio_cb_c;
static struct k_work g_input_sample_work;
static volatile bool g_ri_irq_pending;

static int zephyr_spi3_xfer(void *spi_ctx,
                            const uint8_t *tx_hdr,
                            size_t tx_hdr_len,
                            const uint8_t *tx_payload,
                            size_t tx_payload_len,
                            uint8_t *rx_payload,
                            size_t rx_payload_len)
{
    ARG_UNUSED(spi_ctx);
    struct spi_buf tx_bufs[2];
    size_t tx_count = 0U;
    struct spi_buf rx_bufs[2];
    size_t rx_count = 0U;
    struct spi_buf_set tx_set;
    struct spi_buf_set rx_set;

    if (!spi_is_ready_dt(&u24_nor_spi)) {
        return -ENODEV;
    }

    if (tx_hdr != NULL && tx_hdr_len > 0U) {
        tx_bufs[tx_count].buf = (void *)tx_hdr;
        tx_bufs[tx_count].len = tx_hdr_len;
        tx_count++;
    }
    if (tx_payload != NULL && tx_payload_len > 0U) {
        tx_bufs[tx_count].buf = (void *)tx_payload;
        tx_bufs[tx_count].len = tx_payload_len;
        tx_count++;
    }

    tx_set.buffers = tx_bufs;
    tx_set.count = tx_count;

    if (rx_payload != NULL && rx_payload_len > 0U) {
        /* Discard exact TX header length (5 bytes for 0x13 4-byte READ) under single CS assertion. */
        rx_bufs[0].buf = NULL;
        rx_bufs[0].len = tx_hdr_len + tx_payload_len;
        rx_bufs[1].buf = rx_payload;
        rx_bufs[1].len = rx_payload_len;
        rx_count = 2U;
        rx_set.buffers = rx_bufs;
        rx_set.count = rx_count;
        return spi_transceive_dt(&u24_nor_spi, &tx_set, &rx_set);
    }

    return spi_write_dt(&u24_nor_spi, &tx_set);
}

static int zephyr_nor_read(void *ctx, uint32_t offset, uint8_t *buf, size_t len)
{
    ARG_UNUSED(ctx);
    return (ec_w25q_read(zephyr_spi3_xfer, NULL, offset, buf, len) == EC_RC_OK) ? 0 : -EIO;
}

static int zephyr_nor_erase_sector(void *ctx, uint32_t offset)
{
    ARG_UNUSED(ctx);
    return (ec_w25q_erase_sector(zephyr_spi3_xfer, NULL, offset) == EC_RC_OK) ? 0 : -EIO;
}

static int zephyr_nor_program(void *ctx, uint32_t offset, const uint8_t *data, size_t len)
{
    ARG_UNUSED(ctx);
    return (ec_w25q_program(zephyr_spi3_xfer, NULL, offset, data, len) == EC_RC_OK) ? 0 : -EIO;
}

static int zephyr_rot_verify_sig(void *ctx,
                                 const uint8_t *msg,
                                 size_t msg_len,
                                 const uint8_t sig[64])
{
    ARG_UNUSED(ctx);
    if (!device_is_ready(spi1_dev)) {
        return -ENODEV;
    }
    /* Production firmware replaces this with TROPIC01 L2 ECC verify APDU over SPI1. */
    uint8_t test_key[32];
    ec_mock_rot_default_key(test_key);
    return ec_mock_rot_verify(test_key, msg, msg_len, sig) ? 0 : -EACCES;
}

static int zephyr_rot_extend_measurement(void *ctx, uint32_t slot_id, const uint8_t digest[32])
{
    ARG_UNUSED(ctx);
    ARG_UNUSED(slot_id);
    ARG_UNUSED(digest);
    return device_is_ready(spi1_dev) ? 0 : -ENODEV;
}

static int zephyr_rot_get_monotonic_floor(void *ctx, uint32_t *out_floor)
{
    ARG_UNUSED(ctx);
    if (out_floor == NULL || !device_is_ready(spi1_dev)) {
        return -ENODEV;
    }
    /* Production firmware queries TROPIC01 monotonic counter over SPI1. */
    *out_floor = g_rot_monotonic_floor;
    return 0;
}

static int zephyr_rot_commit_monotonic_floor(void *ctx, uint32_t new_floor)
{
    ARG_UNUSED(ctx);
    if (!device_is_ready(spi1_dev) || new_floor < g_rot_monotonic_floor) {
        return -EINVAL;
    }
    /* Production firmware advances TROPIC01 monotonic counter over SPI1. */
    g_rot_monotonic_floor = new_floor;
    return 0;
}

static int zephyr_rot_get_idb_monotonic_floor(void *ctx, uint32_t *out_floor)
{
    ARG_UNUSED(ctx);
    if (out_floor == NULL || !device_is_ready(spi1_dev)) {
        return -ENODEV;
    }
    /* Production firmware queries TROPIC01 MC1 (independent boot_idb counter) over SPI1. */
    *out_floor = g_rot_idb_monotonic_floor;
    return 0;
}

static int zephyr_rot_commit_idb_monotonic_floor(void *ctx, uint32_t new_floor)
{
    ARG_UNUSED(ctx);
    if (!device_is_ready(spi1_dev) || new_floor < g_rot_idb_monotonic_floor) {
        return -EINVAL;
    }
    /* Production firmware advances TROPIC01 MC1 only after ACK_BOOT_OK. */
    g_rot_idb_monotonic_floor = new_floor;
    return 0;
}

static int zephyr_rot_set_mux_oe(void *ctx, bool ec_oe, bool ap_oe)
{
    int rc;

    ARG_UNUSED(ctx);
    if (ec_oe && ap_oe) {
        /* Never permit both TXU0304 OEs simultaneously. */
        return -EINVAL;
    }
    /* Physical GPIO_ACTIVE_HIGH: 0 disables OE, 1 enables OE. */
    rc = gpio_pin_set_dt(&rot_ec_oe_gpio, ec_oe ? 1 : 0);
    if (rc != 0) {
        (void)gpio_pin_set_dt(&rot_ec_oe_gpio, 0);
        (void)gpio_pin_set_dt(&rot_ap_oe_gpio, 0);
        return rc;
    }
    rc = gpio_pin_set_dt(&rot_ap_oe_gpio, ap_oe ? 1 : 0);
    if (rc != 0) {
        (void)gpio_pin_set_dt(&rot_ec_oe_gpio, 0);
        (void)gpio_pin_set_dt(&rot_ap_oe_gpio, 0);
        return rc;
    }
    return 0;
}

static int zephyr_mux_set_en_n(void *ctx, bool en_n)
{
    ARG_UNUSED(ctx);
    /* D6-R2 physical GPIO_ACTIVE_HIGH: en_n=true -> physical HIGH (Hi-Z isolated). */
    return gpio_pin_set_dt(&nor_mux_en_n_gpio, en_n ? 1 : 0);
}

static int zephyr_mux_set_sel(void *ctx, ec_nor_mux_owner_t owner)
{
    ARG_UNUSED(ctx);
    /* D6-R2 physical GPIO_ACTIVE_HIGH: 0 -> A-side (EC SPI3), 1 -> B-side (AP FSPI_M2). */
    return gpio_pin_set_dt(&nor_mux_sel_gpio, (owner == EC_NOR_MUX_OWNER_AP) ? 1 : 0);
}

static int zephyr_ap_set_npor_released(void *ctx, bool released)
{
    ARG_UNUSED(ctx);
    /* Physical GPIO_ACTIVE_HIGH: 0 holds AP in reset, 1 releases AP. */
    return gpio_pin_set_dt(&ap_npor_gpio, released ? 1 : 0);
}

static int zephyr_ap_set_int_n_asserted(void *ctx, bool asserted)
{
    ARG_UNUSED(ctx);
    /* Open-drain active LOW: logical 1 pulls PB12 LOW via DT GPIO_ACTIVE_LOW. */
    return gpio_pin_set_dt(&ap_int_n_gpio, asserted ? 1 : 0);
}

static int zephyr_nv_save_journal(void *ctx, const uint8_t *raw, size_t len)
{
    ARG_UNUSED(ctx);
    if (raw == NULL || len != EC_ACK_JOURNAL_SIZE) {
        return -EINVAL;
    }
    /* Phase 5 bring-up RAM stub; production writes STM32U575 BKPSRAM / internal flash. */
    memcpy(g_nv_journal_buf, raw, EC_ACK_JOURNAL_SIZE);
    g_nv_journal_valid = true;
    return 0;
}

static int zephyr_nv_load_journal(void *ctx, uint8_t *raw_out, size_t cap, size_t *len_out)
{
    ARG_UNUSED(ctx);
    if (raw_out == NULL || len_out == NULL || cap < EC_ACK_JOURNAL_SIZE) {
        return -EINVAL;
    }
    if (!g_nv_journal_valid) {
        *len_out = 0U;
        return -ENOENT;
    }
    memcpy(raw_out, g_nv_journal_buf, EC_ACK_JOURNAL_SIZE);
    *len_out = EC_ACK_JOURNAL_SIZE;
    return 0;
}

static int zephyr_nv_clear_journal(void *ctx)
{
    ARG_UNUSED(ctx);
    memset(g_nv_journal_buf, 0, sizeof(g_nv_journal_buf));
    g_nv_journal_valid = false;
    return 0;
}

static uint32_t zephyr_get_i2c1_pclk_hz(void)
{
#if DT_NODE_HAS_PROP(DT_NODELABEL(i2c1), clocks) && \
    DT_NODE_HAS_COMPAT(DT_CLOCKS_CTLR(DT_NODELABEL(i2c1)), st_stm32u5_rcc)
    const struct device *clk_dev = DEVICE_DT_GET(DT_CLOCKS_CTLR(DT_NODELABEL(i2c1)));
    uint32_t rate_hz = 0U;

    if (device_is_ready(clk_dev)) {
#if DT_NUM_CLOCKS(DT_NODELABEL(i2c1)) > 1
        /* Match Zephyr drivers/i2c/i2c_ll_stm32.c: prefer index-1 domain clock when present. */
        const struct stm32_pclken pclken_domain = {
            .bus = DT_CLOCKS_CELL_BY_IDX(DT_NODELABEL(i2c1), 1, bus),
            .enr = DT_CLOCKS_CELL_BY_IDX(DT_NODELABEL(i2c1), 1, bits),
        };
        if (clock_control_get_rate(clk_dev, (clock_control_subsys_t)&pclken_domain, &rate_hz) == 0 &&
            rate_hz > 0U) {
            return rate_hz;
        }
#endif
        const struct stm32_pclken pclken_pclk = {
            .bus = DT_CLOCKS_CELL_BY_IDX(DT_NODELABEL(i2c1), 0, bus),
            .enr = DT_CLOCKS_CELL_BY_IDX(DT_NODELABEL(i2c1), 0, bits),
        };
        if (clock_control_get_rate(clk_dev, (clock_control_subsys_t)&pclken_pclk, &rate_hz) == 0 &&
            rate_hz > 0U) {
            return rate_hz;
        }
    }
#endif
    /* B03: Return 0U when RCC clock rate cannot be determined (never silently assume 160 MHz). */
    return 0U;
}

static int zephyr_i2c1_read_timingr(void *ctx, uint32_t *out_timingr)
{
    ARG_UNUSED(ctx);
    if (out_timingr == NULL || !device_is_ready(i2c1_dev)) {
        return -ENODEV;
    }
    *out_timingr = sys_read32(STM32U5_I2C1_BASE + STM32U5_I2C_TIMINGR_OFF);
    return 0;
}

static int zephyr_i2c1_apply_and_verify_timingr(void *ctx, uint32_t timingr, uint32_t pclk_hz)
{
    uint32_t cr1;
    uint32_t readback;
    ec_i2c_timing_result_t verified;

    ARG_UNUSED(ctx);
    if (!device_is_ready(i2c1_dev) || pclk_hz == 0U) {
        return -ENODEV;
    }

    /* Disable PE, write TIMINGR, re-enable PE, read back and validate >= 100 ns hold. */
    cr1 = sys_read32(STM32U5_I2C1_BASE + STM32U5_I2C_CR1_OFF);
    sys_write32(cr1 & ~STM32U5_I2C_CR1_PE, STM32U5_I2C1_BASE + STM32U5_I2C_CR1_OFF);
    sys_write32(timingr, STM32U5_I2C1_BASE + STM32U5_I2C_TIMINGR_OFF);
    sys_write32(cr1 | STM32U5_I2C_CR1_PE, STM32U5_I2C1_BASE + STM32U5_I2C_CR1_OFF);

    readback = sys_read32(STM32U5_I2C1_BASE + STM32U5_I2C_TIMINGR_OFF);
    if (readback != timingr) {
        return -EIO;
    }
    if (ec_i2c_validate_timingr(pclk_hz,
                                EC_I2C1_BUS_FREQ_HZ,
                                readback,
                                EC_I2C1_MIN_SDA_HOLD_NS,
                                &verified) != EC_RC_OK) {
        return -EINVAL;
    }
    return 0;
}

static const ec_hal_t g_zephyr_hal = {
    .ctx = NULL,
    .nor_read = zephyr_nor_read,
    .nor_erase_sector = zephyr_nor_erase_sector,
    .nor_program = zephyr_nor_program,
    .rot_verify_sig = zephyr_rot_verify_sig,
    .rot_extend_measurement = zephyr_rot_extend_measurement,
    .rot_get_monotonic_floor = zephyr_rot_get_monotonic_floor,
    .rot_commit_monotonic_floor = zephyr_rot_commit_monotonic_floor,
    .rot_set_mux_oe = zephyr_rot_set_mux_oe,
    .mux_set_en_n = zephyr_mux_set_en_n,
    .mux_set_sel = zephyr_mux_set_sel,
    .ap_set_npor_released = zephyr_ap_set_npor_released,
    .ap_set_int_n_asserted = zephyr_ap_set_int_n_asserted,
    .i2c1_apply_and_verify_timingr = zephyr_i2c1_apply_and_verify_timingr,
    .i2c1_read_timingr = zephyr_i2c1_read_timingr,
    .charger_set_conservative_limit = NULL,
    .rtc_set_alarm_s = NULL,
    .nv_save_journal = zephyr_nv_save_journal,
    .nv_load_journal = zephyr_nv_load_journal,
    .nv_clear_journal = zephyr_nv_clear_journal,
    .rot_get_idb_monotonic_floor = zephyr_rot_get_idb_monotonic_floor,
    .rot_commit_idb_monotonic_floor = zephyr_rot_commit_idb_monotonic_floor,
};

/* Clock-change / PM resume hook: revalidates I2C1->TIMINGR and withholds hold telemetry on error. */
int openphone_ec_on_clock_or_resume(void)
{
    ec_i2c_timing_result_t tr;
    uint32_t pclk_hz = zephyr_get_i2c1_pclk_hz();
    k_spinlock_key_t key;
    int rc;

    key = k_spin_lock(&g_ec_lock);
    rc = ec_i2c1_revalidate_timing(&g_ec_state,
                                   &g_zephyr_hal,
                                   pclk_hz,
                                   EC_I2C1_BUS_FREQ_HZ,
                                   &tr);
    k_spin_unlock(&g_ec_lock, key);

    if (rc != EC_RC_OK) {
        LOG_ERR("ec_i2c1 TIMINGR revalidation FAILED (%s, pclk=%u Hz); hold telemetry withheld",
                ec_rc_str(rc), pclk_hz);
    } else {
        LOG_INF("ec_i2c1 TIMINGR=0x%08x revalidated t_HD;DAT=%uns (pclk=%u Hz)",
                tr.timingr, tr.t_hd_dat_ns, pclk_hz);
    }
    return rc;
}

static int sample_physical_inputs(uint8_t *switch_mask_out,
                                  bool *btn_power_out,
                                  bool *btn_volume_out,
                                  bool *modem_ri_out)
{
    int v_cell = gpio_pin_get_dt(&kill_sw_cell_gpio);
    int v_wifi = gpio_pin_get_dt(&kill_sw_wifi_gpio);
    int v_mic  = gpio_pin_get_dt(&kill_sw_mic_n_gpio);
    int v_cam  = gpio_pin_get_dt(&kill_sw_cam_gpio);
    int v_gnss = gpio_pin_get_dt(&kill_sw_gnss_gpio);
    int v_pwr  = gpio_pin_get_dt(&btn_power_gpio);
    int v_vol  = gpio_pin_get_dt(&btn_volume_gpio);
    int v_ri   = gpio_pin_get_dt(&modem_ri_gpio);
    uint8_t mask = 0U;

    if (v_cell < 0 || v_wifi < 0 || v_mic < 0 || v_cam < 0 ||
        v_gnss < 0 || v_pwr < 0 || v_vol < 0 || v_ri < 0) {
        return -EIO;
    }

    if (v_cell > 0) {
        mask |= EC_SW1_CELL_BIT;
    }
    if (v_wifi > 0) {
        mask |= EC_SW2_WIFI_BT_BIT;
    }
    if (v_mic > 0) {
        mask |= EC_SW3_MIC_BIT;
    }
    if (v_cam > 0) {
        mask |= EC_SW4_CAM_BIT;
    }
    if (v_gnss > 0) {
        mask |= EC_SW5_GNSS_BIT;
    }

    *switch_mask_out = mask;
    *btn_power_out = (v_pwr > 0);
    *btn_volume_out = (v_vol > 0);
    *modem_ri_out = (v_ri > 0);
    return 0;
}

static void input_sample_work_handler(struct k_work *work)
{
    uint8_t sw_mask = 0U;
    bool btn_pwr = false;
    bool btn_vol = false;
    bool ri_high = false;
    k_spinlock_key_t key;

    ARG_UNUSED(work);
    if (sample_physical_inputs(&sw_mask, &btn_pwr, &btn_vol, &ri_high) != 0) {
        LOG_ERR("Failed to sample EC input GPIOs");
        return;
    }

    key = k_spin_lock(&g_ec_lock);
    if (btn_pwr &&
        g_ec_state.wake.btn_power_pressed == 0U &&
        !g_boot_gate_in_progress &&
        (g_ec_state.halted_safe || !g_ec_state.ap_npor_released)) {
        g_cold_start_requested = true;
    }
    if (ec_wake_update_switches(&g_ec_state, sw_mask) != EC_RC_OK) {
        LOG_WRN("EC_AP_INT_N assert/sync failed after switch update");
    }
    if (ec_wake_set_button(&g_ec_state, true, btn_pwr) != EC_RC_OK ||
        ec_wake_set_button(&g_ec_state, false, btn_vol) != EC_RC_OK) {
        LOG_WRN("EC_AP_INT_N assert/sync failed after button update");
    }
    if (g_ri_irq_pending || ri_high) {
        g_ri_irq_pending = false;
        if (ec_wake_signal_modem_ri(&g_ec_state) != EC_RC_OK) {
            LOG_WRN("EC_AP_INT_N assert/sync failed after modem RI");
        }
    }
    k_spin_unlock(&g_ec_lock, key);
}

static void ec_input_gpio_isr(const struct device *port,
                              struct gpio_callback *cb,
                              uint32_t pins)
{
    ARG_UNUSED(cb);
    if (port == modem_ri_gpio.port && (pins & BIT(modem_ri_gpio.pin)) != 0U) {
        g_ri_irq_pending = true;
    }
    (void)k_work_submit(&g_input_sample_work);
}

static int ap_ec_i2c_write_requested(struct i2c_target_config *config)
{
    k_spinlock_key_t key = k_spin_lock(&g_ec_lock);
    ARG_UNUSED(config);
    (void)ec_i2c_target_on_write_requested(&g_i2c_target_ctx);
    k_spin_unlock(&g_ec_lock, key);
    return 0;
}

static int ap_ec_i2c_write_received(struct i2c_target_config *config, uint8_t val)
{
    k_spinlock_key_t key = k_spin_lock(&g_ec_lock);
    int rc;
    ARG_UNUSED(config);
    rc = ec_i2c_target_on_write_received(&g_i2c_target_ctx, val);
    k_spin_unlock(&g_ec_lock, key);
    return (rc == EC_RC_OK) ? 0 : -ENOMEM;
}

static int ap_ec_i2c_read_requested(struct i2c_target_config *config, uint8_t *val)
{
    k_spinlock_key_t key = k_spin_lock(&g_ec_lock);
    int rc;
    ARG_UNUSED(config);
    rc = ec_i2c_target_on_read_requested(&g_i2c_target_ctx, &g_ec_state, val);
    k_spin_unlock(&g_ec_lock, key);
    return (rc == EC_RC_OK) ? 0 : -EIO;
}

static int ap_ec_i2c_read_processed(struct i2c_target_config *config, uint8_t *val)
{
    k_spinlock_key_t key = k_spin_lock(&g_ec_lock);
    int rc;
    ARG_UNUSED(config);
    rc = ec_i2c_target_on_read_processed(&g_i2c_target_ctx, val);
    k_spin_unlock(&g_ec_lock, key);
    return (rc == EC_RC_OK) ? 0 : -EIO;
}

static int ap_ec_i2c_stop(struct i2c_target_config *config)
{
    k_spinlock_key_t key = k_spin_lock(&g_ec_lock);
    int rc;
    ARG_UNUSED(config);
    rc = ec_i2c_target_on_stop(&g_i2c_target_ctx, &g_ec_state);
    k_spin_unlock(&g_ec_lock, key);
    return (rc == EC_RC_OK) ? 0 : -EIO;
}

static const struct i2c_target_callbacks g_i2c_target_cbs = {
    .write_requested = ap_ec_i2c_write_requested,
    .write_received = ap_ec_i2c_write_received,
    .read_requested = ap_ec_i2c_read_requested,
    .read_processed = ap_ec_i2c_read_processed,
    .stop = ap_ec_i2c_stop,
};

static struct i2c_target_config g_i2c_target_cfg = {
    .address = EC_AP_I2C_TARGET_ADDR_7BIT,
    .callbacks = &g_i2c_target_cbs,
};

static int configure_output_gpios(void)
{
    static const struct {
        const struct gpio_dt_spec *spec;
        gpio_flags_t init_flags;
    } outputs[] = {
        { &ap_npor_gpio,       GPIO_OUTPUT_INACTIVE }, /* PB0=0: AP held in reset */
        { &rot_ec_oe_gpio,     GPIO_OUTPUT_INACTIVE }, /* PB1=0: RoT EC OE disabled */
        { &rot_ap_oe_gpio,     GPIO_OUTPUT_INACTIVE }, /* PB2=0: RoT AP OE disabled */
        { &nor_mux_en_n_gpio,  GPIO_OUTPUT_ACTIVE   }, /* PB4=1: U43 Hi-Z isolated */
        { &nor_mux_sel_gpio,   GPIO_OUTPUT_INACTIVE }, /* PB3=0: U43 A-side (EC SPI3) */
        { &audio_mux_sel_gpio, GPIO_OUTPUT_INACTIVE }, /* PB5=0: U45 default */
        { &osc_12m288_en_gpio, GPIO_OUTPUT_INACTIVE }, /* PB8=0: Y3 off */
        { &ap_int_n_gpio,      GPIO_OUTPUT_INACTIVE }, /* PB12 OD released */
    };
    size_t i;

    for (i = 0U; i < ARRAY_SIZE(outputs); ++i) {
        int rc;
        if (!gpio_is_ready_dt(outputs[i].spec)) {
            return -ENODEV;
        }
        rc = gpio_pin_configure_dt(outputs[i].spec, outputs[i].init_flags);
        if (rc != 0) {
            return rc;
        }
    }
    return 0;
}

static int configure_input_gpios_and_irqs(void)
{
    /* D2-R3 / B11: STM32 EXTI lines are shared across GPIO ports by pin number.
     * Register hardware EXTI interrupts ONLY on 7 pairwise-unique EXTI lines:
     *   PA0 (0), PA3 (3), PC5 (5), PC6 (6), PC7 (7), PC8 (8), PC9 (9).
     * PA8 (kill_sw_gnss, line 8) is configured as plain GPIO_INPUT and polled every 250 ms! */
    static const struct {
        const struct gpio_dt_spec *spec;
        gpio_flags_t irq_flags;
    } irq_inputs[] = {
        { &kill_sw_cell_gpio,  GPIO_INT_EDGE_BOTH     }, /* PC6 -> EXTI6 */
        { &kill_sw_wifi_gpio,  GPIO_INT_EDGE_BOTH     }, /* PC7 -> EXTI7 */
        { &kill_sw_mic_n_gpio, GPIO_INT_EDGE_BOTH     }, /* PC8 -> EXTI8 */
        { &kill_sw_cam_gpio,   GPIO_INT_EDGE_BOTH     }, /* PC9 -> EXTI9 */
        { &btn_power_gpio,     GPIO_INT_EDGE_BOTH     }, /* PA3 -> EXTI3 */
        { &btn_volume_gpio,    GPIO_INT_EDGE_BOTH     }, /* PA0 -> EXTI0 */
        { &modem_ri_gpio,      GPIO_INT_EDGE_TO_ACTIVE }, /* PC5 -> EXTI5 */
    };
    uint32_t mask_a = 0U;
    uint32_t mask_c = 0U;
    size_t i;
    int rc;

    /* Configure polled-only PA8 (kill_sw_gnss) as plain GPIO_INPUT (NO EXTI8 IRQ). */
    if (!gpio_is_ready_dt(&kill_sw_gnss_gpio)) {
        return -ENODEV;
    }
    rc = gpio_pin_configure_dt(&kill_sw_gnss_gpio, GPIO_INPUT);
    if (rc != 0) {
        return rc;
    }

    for (i = 0U; i < ARRAY_SIZE(irq_inputs); ++i) {
        if (!gpio_is_ready_dt(irq_inputs[i].spec)) {
            return -ENODEV;
        }
        rc = gpio_pin_configure_dt(irq_inputs[i].spec, GPIO_INPUT);
        if (rc != 0) {
            return rc;
        }
        rc = gpio_pin_interrupt_configure_dt(irq_inputs[i].spec, irq_inputs[i].irq_flags);
        if (rc != 0) {
            return rc;
        }
        if (irq_inputs[i].spec->port == btn_power_gpio.port) {
            mask_a |= BIT(irq_inputs[i].spec->pin);
        } else if (irq_inputs[i].spec->port == kill_sw_cell_gpio.port) {
            mask_c |= BIT(irq_inputs[i].spec->pin);
        } else {
            return -EINVAL;
        }
    }

    k_work_init(&g_input_sample_work, input_sample_work_handler);

    gpio_init_callback(&g_gpio_cb_a, ec_input_gpio_isr, mask_a);
    rc = gpio_add_callback(btn_power_gpio.port, &g_gpio_cb_a);
    if (rc != 0) {
        return rc;
    }

    gpio_init_callback(&g_gpio_cb_c, ec_input_gpio_isr, mask_c);
    rc = gpio_add_callback(kill_sw_cell_gpio.port, &g_gpio_cb_c);
    if (rc != 0) {
        return rc;
    }

    return 0;
}

static void poll_gnss_kill_switch_250ms(void)
{
    int v_gnss;
    k_spinlock_key_t key;

    if (!gpio_is_ready_dt(&kill_sw_gnss_gpio)) {
        return;
    }
    v_gnss = gpio_pin_get_dt(&kill_sw_gnss_gpio);
    if (v_gnss < 0) {
        return;
    }

    key = k_spin_lock(&g_ec_lock);
    if (g_ec_state.switch_mask_valid) {
        uint8_t next_mask = g_ec_state.wake.switch_mask;
        if (v_gnss > 0) {
            next_mask |= EC_SW5_GNSS_BIT;
        } else {
            next_mask &= (uint8_t)(~EC_SW5_GNSS_BIT);
        }
        if (next_mask != g_ec_state.wake.switch_mask) {
            (void)ec_wake_update_switches(&g_ec_state, next_mask);
        }
    }
    k_spin_unlock(&g_ec_lock, key);
}

static int run_boot_gate_guarded(ec_boot_result_t *br)
{
    k_spinlock_key_t key;
    int rc;

    key = k_spin_lock(&g_ec_lock);
    g_boot_gate_in_progress = true;
    g_cold_start_requested = false;
    k_spin_unlock(&g_ec_lock, key);

    rc = ec_boot_gate_release(&g_ec_state, &g_zephyr_hal, br);

    key = k_spin_lock(&g_ec_lock);
    g_boot_gate_in_progress = false;
    k_spin_unlock(&g_ec_lock, key);

    return rc;
}

int main(void)
{
    ec_i2c_timing_result_t tr;
    ec_boot_result_t br;
    uint8_t init_sw_mask = 0U;
    bool init_btn_pwr = false;
    bool init_btn_vol = false;
    bool init_ri = false;
    uint32_t poll_subtick = 0U;
    int rc;

    /* ONLY failed output GPIO setup (cannot guarantee AP_NPOR=0 / U43 Hi-Z) may halt before boot gate. */
    rc = configure_output_gpios();
    if (rc != 0) {
        LOG_ERR("EC output GPIO init failed (%d)", rc);
        return rc;
    }

    ec_core_state_init(&g_ec_state, &g_zephyr_hal);
    /* D1-R3 / N1: Defer TROPIC01 MC0/MC1 commits from I2C2 ISR to next boot gate (via OPAJ journal). */
    g_ec_state.defer_rot_commit_to_gate = true;
    ec_i2c_target_init(&g_i2c_target_ctx);

    /* Auxiliary init #1: ec_i2c1 + TIMINGR readback verification (non-fatal; withholds telemetry on error). */
    if (!device_is_ready(i2c1_dev)) {
        LOG_ERR("ec_i2c1 device not ready; hold telemetry withheld");
        g_ec_state.ec_i2c1_sda_hold_ns = 0U;
    } else {
        rc = i2c_configure(i2c1_dev, I2C_SPEED_SET(I2C_SPEED_FAST) | I2C_MODE_CONTROLLER);
        if (rc != 0) {
            LOG_ERR("ec_i2c1 configure failed (%d); hold telemetry withheld", rc);
            g_ec_state.ec_i2c1_sda_hold_ns = 0U;
        } else {
            uint32_t pclk_hz = zephyr_get_i2c1_pclk_hz();
            rc = ec_i2c1_revalidate_timing(&g_ec_state,
                                           &g_zephyr_hal,
                                           pclk_hz,
                                           EC_I2C1_BUS_FREQ_HZ,
                                           &tr);
            if (rc != EC_RC_OK) {
                LOG_ERR("ec_i2c1 TIMINGR verification FAILED (%s, pclk=%u Hz); hold telemetry withheld",
                        ec_rc_str(rc), pclk_hz);
                g_ec_state.ec_i2c1_sda_hold_ns = 0U;
            } else {
                LOG_INF("ec_i2c1 TIMINGR=0x%08x verified t_HD;DAT=%uns (min=%uns, pclk=%u Hz)",
                        tr.timingr, tr.t_hd_dat_ns, EC_I2C1_MIN_SDA_HOLD_NS, pclk_hz);
            }
        }
    }

    /* Auxiliary init #2: input GPIOs + unique EXTI IRQs + initial physical sample BEFORE I2C2 target. */
    rc = configure_input_gpios_and_irqs();
    if (rc != 0) {
        LOG_ERR("EC input GPIO/IRQ init failed (%d); switch telemetry marked invalid", rc);
        g_ec_state.switch_mask_valid = false;
    }
    rc = sample_physical_inputs(&init_sw_mask, &init_btn_pwr, &init_btn_vol, &init_ri);
    if (rc != 0) {
        LOG_ERR("Initial EC GPIO sample failed (%d); switch telemetry withheld", rc);
        ec_wake_init(&g_ec_state.wake, 0U);
        g_ec_state.switch_mask_valid = false;
    } else {
        ec_wake_init(&g_ec_state.wake, init_sw_mask);
        g_ec_state.wake.btn_power_pressed = (uint8_t)(init_btn_pwr ? 1U : 0U);
        g_ec_state.wake.btn_volume_pressed = (uint8_t)(init_btn_vol ? 1U : 0U);
        g_ec_state.switch_mask_valid = true;
    }

    /* Auxiliary init #3: AP_EC_I2C target registration (non-fatal; always reach boot gate). */
    if (!device_is_ready(i2c2_dev)) {
        LOG_ERR("AP_EC_I2C (i2c2) device not ready; continuing to boot gate");
    } else {
        rc = i2c_target_register(i2c2_dev, &g_i2c_target_cfg);
        if (rc != 0) {
            LOG_ERR("AP_EC_I2C target register failed (%d); continuing to boot gate", rc);
        }
    }

    /* Always reach ec_boot_gate_release() after output GPIOs guarantee AP_NPOR=0 & U43 Hi-Z. */
    if (run_boot_gate_guarded(&br) == EC_RC_OK) {
        LOG_INF("U24 boot verified: idb=%d slot=%u rollback=%u fallback=%d env=%s",
                br.idb_verified ? 1 : 0, br.selected_slot, br.rollback_counter,
                br.fallback_used ? 1 : 0, ec_env_source_str(br.env_source));
    } else {
        LOG_ERR("U24 boot verify FAILED (%s); AP_NPOR held LOW, U43 isolated",
                ec_rc_str(br.last_error));
    }

    while (1) {
        bool should_trigger_wdog = false;
        bool do_cold_start = false;
        k_spinlock_key_t key;

        /* 250 ms cadence: poll PA8 (SW5 kill_sw_gnss) and tick 1 s watchdog every 4 subticks. */
        k_sleep(K_MSEC(EC_MAIN_POLL_MS));
        poll_gnss_kill_switch_250ms();
        poll_subtick++;

        key = k_spin_lock(&g_ec_lock);
        if (g_cold_start_requested) {
            g_cold_start_requested = false;
            if (!g_boot_gate_in_progress &&
                (g_ec_state.halted_safe || !g_ec_state.ap_npor_released)) {
                do_cold_start = true;
            }
        }
        if (poll_subtick >= EC_TICKS_PER_SEC) {
            poll_subtick = 0U;
            if (g_ec_state.watchdog_armed && g_ec_state.env.boot_ok == 0U && !g_ec_state.halted_safe) {
                uint32_t timeout = (g_ec_state.watchdog_timeout_ms > 0U)
                                       ? g_ec_state.watchdog_timeout_ms
                                       : EC_BOOT_WATCHDOG_TIMEOUT_MS;
                if (timeout > 1000U && g_ec_state.watchdog_elapsed_ms < (timeout - 1000U)) {
                    g_ec_state.watchdog_elapsed_ms += 1000U;
                } else {
                    /* Atomically claim watchdog expiry under lock so racing ACK_BOOT_OK fails closed. */
                    g_ec_state.watchdog_armed = false;
                    g_ec_state.ap_npor_released = false;
                    g_ec_state.mux.ap_npor_released = false;
                    g_ec_state.rot_verified = false;
                    g_ec_state.reset_count += 1U;
                    g_ec_state.watchdog_elapsed_ms = 0U;
                    should_trigger_wdog = true;
                }
            }
        }
        k_spin_unlock(&g_ec_lock, key);

        if (should_trigger_wdog || do_cold_start) {
            /* Drive AP_NPOR=0 and run SPI3 NOR re-verification in thread context with IRQs enabled. */
            (void)zephyr_ap_set_npor_released(NULL, false);
            if (run_boot_gate_guarded(&br) == EC_RC_OK) {
                LOG_INF("U24 boot re-verified (%s): idb=%d slot=%u rollback=%u fallback=%d",
                        should_trigger_wdog ? "watchdog" : "cold-start",
                        br.idb_verified ? 1 : 0, br.selected_slot, br.rollback_counter,
                        br.fallback_used ? 1 : 0);
            } else {
                LOG_ERR("U24 boot re-verify FAILED (%s): %s; AP_NPOR held LOW",
                        should_trigger_wdog ? "watchdog" : "cold-start",
                        ec_rc_str(br.last_error));
            }
        }
    }
    return 0;
}

#endif /* __ZEPHYR__ */
