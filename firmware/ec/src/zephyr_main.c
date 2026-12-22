/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Zephyr RTOS entry point and STM32U575Rev B peripheral glue.
 * Guarded by __ZEPHYR__ so the core C11 files compile cleanly on host toolchains.
 */

#ifdef __ZEPHYR__

#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/i2c.h>
#include <zephyr/drivers/spi.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <string.h>

#include "ec_core.h"

LOG_MODULE_REGISTER(openphone_ec, LOG_LEVEL_INF);

static const struct gpio_dt_spec ap_npor_gpio = GPIO_DT_SPEC_GET(DT_ALIAS(ap_rst_rel), gpios);
static const struct gpio_dt_spec ap_int_n_gpio = GPIO_DT_SPEC_GET(DT_ALIAS(ap_int_n), gpios);
static const struct gpio_dt_spec nor_mux_sel_gpio = GPIO_DT_SPEC_GET(DT_ALIAS(nor_mux_sel), gpios);
static const struct gpio_dt_spec nor_mux_en_n_gpio = GPIO_DT_SPEC_GET(DT_ALIAS(nor_mux_en_n), gpios);
static const struct gpio_dt_spec audio_mux_sel_gpio = GPIO_DT_SPEC_GET(DT_ALIAS(audio_mux_sel), gpios);
static const struct gpio_dt_spec osc_12m288_en_gpio = GPIO_DT_SPEC_GET(DT_ALIAS(osc_12m288_en), gpios);

static const struct device *i2c1_dev = DEVICE_DT_GET(DT_NODELABEL(i2c1));
static const struct device *i2c2_dev = DEVICE_DT_GET(DT_NODELABEL(i2c2));
static const struct device *spi1_dev = DEVICE_DT_GET(DT_NODELABEL(spi1));
static const struct device *spi3_dev = DEVICE_DT_GET(DT_NODELABEL(spi3));

static ec_core_state_t g_ec_state;

/* I2C2 target (AP_EC_I2C @ 0x38) transaction staging buffer. */
static uint8_t g_i2c_rx_buf[32];
static size_t g_i2c_rx_len;
static uint8_t g_i2c_tx_buf[1U + EC_PROTO_MAX_RESP_LEN];
static size_t g_i2c_tx_len;
static size_t g_i2c_tx_pos;

static int zephyr_nor_read(void *ctx, uint32_t offset, uint8_t *buf, size_t len)
{
    ARG_UNUSED(ctx);
    uint8_t cmd[4] = {
        0x03U, /* W25Q256 READ */
        (uint8_t)((offset >> 16) & 0xFFU),
        (uint8_t)((offset >> 8) & 0xFFU),
        (uint8_t)(offset & 0xFFU),
    };
    struct spi_buf tx_bufs[1] = { { .buf = cmd, .len = sizeof(cmd) } };
    struct spi_buf rx_bufs[2] = {
        { .buf = NULL, .len = sizeof(cmd) },
        { .buf = buf, .len = len },
    };
    struct spi_buf_set tx = { .buffers = tx_bufs, .count = 1 };
    struct spi_buf_set rx = { .buffers = rx_bufs, .count = 2 };
    struct spi_config cfg = { .frequency = 16000000U, .operation = SPI_WORD_SET(8) };

    if (!device_is_ready(spi3_dev)) {
        return -ENODEV;
    }
    return spi_transceive(spi3_dev, &cfg, &tx, &rx);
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

static int zephyr_mux_set_en_n(void *ctx, bool en_n)
{
    ARG_UNUSED(ctx);
    return gpio_pin_set_dt(&nor_mux_en_n_gpio, en_n ? 1 : 0);
}

static int zephyr_mux_set_sel(void *ctx, ec_nor_mux_owner_t owner)
{
    ARG_UNUSED(ctx);
    return gpio_pin_set_dt(&nor_mux_sel_gpio, (owner == EC_NOR_MUX_OWNER_AP) ? 1 : 0);
}

static int zephyr_ap_set_npor_released(void *ctx, bool released)
{
    ARG_UNUSED(ctx);
    return gpio_pin_set_dt(&ap_npor_gpio, released ? 1 : 0);
}

static int zephyr_ap_set_int_n_asserted(void *ctx, bool asserted)
{
    ARG_UNUSED(ctx);
    /* Open-drain active LOW: logical 1 drives LOW via DT GPIO_ACTIVE_LOW. */
    return gpio_pin_set_dt(&ap_int_n_gpio, asserted ? 1 : 0);
}

static const ec_hal_t g_zephyr_hal = {
    .ctx = NULL,
    .nor_read = zephyr_nor_read,
    .rot_verify_sig = zephyr_rot_verify_sig,
    .rot_extend_measurement = zephyr_rot_extend_measurement,
    .mux_set_en_n = zephyr_mux_set_en_n,
    .mux_set_sel = zephyr_mux_set_sel,
    .ap_set_npor_released = zephyr_ap_set_npor_released,
    .ap_set_int_n_asserted = zephyr_ap_set_int_n_asserted,
    .charger_set_conservative_limit = NULL,
    .rtc_set_alarm_s = NULL,
};

static int ap_ec_i2c_write_requested(struct i2c_target_config *config)
{
    ARG_UNUSED(config);
    g_i2c_rx_len = 0U;
    return 0;
}

static int ap_ec_i2c_write_received(struct i2c_target_config *config, uint8_t val)
{
    ARG_UNUSED(config);
    if (g_i2c_rx_len < sizeof(g_i2c_rx_buf)) {
        g_i2c_rx_buf[g_i2c_rx_len++] = val;
        return 0;
    }
    return -ENOMEM;
}

static int ap_ec_i2c_read_requested(struct i2c_target_config *config, uint8_t *val)
{
    ARG_UNUSED(config);
    g_i2c_tx_pos = 0U;
    *val = (g_i2c_tx_len > 0U) ? g_i2c_tx_buf[g_i2c_tx_pos++] : EC_ERR_UNSUPPORTED;
    return 0;
}

static int ap_ec_i2c_read_processed(struct i2c_target_config *config, uint8_t *val)
{
    ARG_UNUSED(config);
    *val = (g_i2c_tx_pos < g_i2c_tx_len) ? g_i2c_tx_buf[g_i2c_tx_pos++] : 0x00U;
    return 0;
}

static int ap_ec_i2c_stop(struct i2c_target_config *config)
{
    ARG_UNUSED(config);
    if (g_i2c_rx_len > 0U) {
        size_t resp_len = 0U;
        uint8_t status = ec_protocol_handle_cmd(&g_ec_state,
                                                g_i2c_rx_buf[0],
                                                (g_i2c_rx_len > 1U) ? &g_i2c_rx_buf[1] : NULL,
                                                g_i2c_rx_len - 1U,
                                                &g_i2c_tx_buf[1],
                                                sizeof(g_i2c_tx_buf) - 1U,
                                                &resp_len);
        g_i2c_tx_buf[0] = status;
        g_i2c_tx_len = 1U + resp_len;
        g_i2c_rx_len = 0U;
    }
    return 0;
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

int main(void)
{
    ec_i2c_timing_params_t tp = {
        .pclk_hz = 160000000U,
        .bus_freq_hz = 400000U,
        .min_hd_dat_ns = EC_I2C1_MIN_SDA_HOLD_NS,
        .target_hd_dat_ns = EC_I2C1_TARGET_SDA_HOLD_NS,
    };
    ec_i2c_timing_result_t tr;
    ec_boot_result_t br;

    /* Enforce U30 INA232 >= 100 ns SDA hold time on ec_i2c1. */
    if (ec_i2c_calc_timingr(&tp, &tr) != EC_RC_OK) {
        LOG_ERR("ec_i2c1 TIMINGR invariant failed");
        return -EINVAL;
    }
    LOG_INF("ec_i2c1 TIMINGR=0x%08x t_HD;DAT=%uns (min=%uns)",
            tr.timingr, tr.t_hd_dat_ns, EC_I2C1_MIN_SDA_HOLD_NS);

    gpio_pin_configure_dt(&ap_npor_gpio, GPIO_OUTPUT_INACTIVE);
    gpio_pin_configure_dt(&ap_int_n_gpio, GPIO_OUTPUT_INACTIVE);
    gpio_pin_configure_dt(&nor_mux_en_n_gpio, GPIO_OUTPUT_ACTIVE);
    gpio_pin_configure_dt(&nor_mux_sel_gpio, GPIO_OUTPUT_INACTIVE);
    gpio_pin_configure_dt(&audio_mux_sel_gpio, GPIO_OUTPUT_INACTIVE);
    gpio_pin_configure_dt(&osc_12m288_en_gpio, GPIO_OUTPUT_INACTIVE);

    ec_core_state_init(&g_ec_state, &g_zephyr_hal);
    g_ec_state.ec_i2c1_sda_hold_ns = tr.t_hd_dat_ns;

    if (device_is_ready(i2c1_dev)) {
        (void)i2c_configure(i2c1_dev, I2C_SPEED_SET(I2C_SPEED_FAST) | I2C_MODE_CONTROLLER);
    }
    if (device_is_ready(i2c2_dev)) {
        (void)i2c_target_register(i2c2_dev, &g_i2c_target_cfg);
    }

    if (ec_boot_verify_and_release(&g_ec_state, &g_zephyr_hal, &br) == EC_RC_OK) {
        LOG_INF("U24 boot verified: slot=%u rollback=%u fallback=%d env=%s",
                br.selected_slot, br.rollback_counter, br.fallback_used,
                ec_env_source_str(br.env_source));
    } else {
        LOG_ERR("U24 boot verify FAILED (%s); AP_NPOR held LOW", ec_rc_str(br.last_error));
    }

    while (1) {
        k_sleep(K_MSEC(1000));
        (void)ec_watchdog_tick(&g_ec_state, 1000U);
    }
    return 0;
}

#endif /* __ZEPHYR__ */
