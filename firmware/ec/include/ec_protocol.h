/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * AP_EC_I2C (1.8 V, target 0x38) host-command protocol constants and payloads.
 * Kept strictly in sync with firmware/ec/protocol/ap_ec_i2c_protocol.json.
 */

#ifndef OPENPHONE_EC_PROTOCOL_H_
#define OPENPHONE_EC_PROTOCOL_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define EC_AP_I2C_TARGET_ADDR_7BIT      0x38U
#define EC_AP_I2C_IO_VOLTAGE_MV         1800U
#define EC_I2C1_TARGET_SDA_HOLD_NS      150U
#define EC_I2C1_MIN_SDA_HOLD_NS         100U

/* Exact 8-opcode allowlist (must match ap_ec_i2c_protocol.json). */
#define EC_OP_GET_SWITCH_STATE              0x01U
#define EC_OP_GET_RAIL_TELEMETRY            0x02U
#define EC_OP_GET_BATTERY_PD                0x03U
#define EC_OP_GET_BOOT_STATUS               0x04U
#define EC_OP_ACK_BOOT_OK                   0x05U
#define EC_OP_GET_WAKE_REASON               0x06U
#define EC_OP_SET_RTC_ALARM                 0x07U
#define EC_OP_SET_CHARGE_LIMIT_CONSERVATIVE 0x08U

/* Opcode directions (must match ap_ec_i2c_protocol.json "direction"). */
#define EC_OP_DIR_READ                          0U
#define EC_OP_DIR_WRITE                         1U
#define EC_OP_DIR_GET_SWITCH_STATE              EC_OP_DIR_READ
#define EC_OP_DIR_GET_RAIL_TELEMETRY            EC_OP_DIR_READ
#define EC_OP_DIR_GET_BATTERY_PD                EC_OP_DIR_READ
#define EC_OP_DIR_GET_BOOT_STATUS               EC_OP_DIR_READ
#define EC_OP_DIR_ACK_BOOT_OK                   EC_OP_DIR_WRITE
#define EC_OP_DIR_GET_WAKE_REASON               EC_OP_DIR_READ
#define EC_OP_DIR_SET_RTC_ALARM                 EC_OP_DIR_WRITE
#define EC_OP_DIR_SET_CHARGE_LIMIT_CONSERVATIVE EC_OP_DIR_WRITE

/* Status codes returned by AP_EC_I2C command handler. */
#define EC_STATUS_OK                    0x00U
#define EC_ERR_BAD_LEN                  0xFAU
#define EC_ERR_INVALID_ARG              0xFBU
#define EC_ERR_BAD_STATE                0xFCU
#define EC_ERR_POLICY_DENIED            0xFDU
#define EC_ERR_UNSUPPORTED              0xFEU

/* Conservative charge limits bounded by BQ25890 JEITA/OVP hardware ceilings. */
#define EC_CHARGE_MAX_VOLTAGE_MV        4208U
#define EC_CHARGE_MIN_VOLTAGE_MV        3500U
#define EC_CHARGE_MAX_CURRENT_MA        2048U
#define EC_CHARGE_MIN_CURRENT_MA        64U

/* Maximum RTC alarm offset (365 days in seconds). */
#define EC_RTC_ALARM_MAX_SECONDS        31536000U

/* Maximum response buffer size (bytes). */
#define EC_PROTO_MAX_RESP_LEN           64U

/* I2C target transaction framing buffers (zero dynamic allocation). */
#define EC_I2C_TARGET_RX_CAP            32U
#define EC_I2C_TARGET_TX_CAP            (1U + EC_PROTO_MAX_RESP_LEN)

/* Wake reason bitmask bits (GET_WAKE_REASON / ec_wake). */
#define EC_WAKE_BTN_POWER               (1U << 0)
#define EC_WAKE_BTN_VOLUME              (1U << 1)
#define EC_WAKE_SW1_CELL                (1U << 2)
#define EC_WAKE_SW2_WIFI_BT             (1U << 3)
#define EC_WAKE_SW3_MIC                 (1U << 4)
#define EC_WAKE_SW4_CAM                 (1U << 5)
#define EC_WAKE_SW5_GNSS                (1U << 6)
#define EC_WAKE_FUSB302B_PD             (1U << 7)
#define EC_WAKE_MODEM_RI                (1U << 8)
#define EC_WAKE_RTC_ALARM               (1U << 9)
#define EC_WAKE_ALL_MASK                0x000003FFU

/* Physical kill-switch bitmask (bit=1 means enabled/powered, bit=0 means killed). */
#define EC_SW1_CELL_BIT                 (1U << 0)
#define EC_SW2_WIFI_BT_BIT              (1U << 1)
#define EC_SW3_MIC_BIT                  (1U << 2)
#define EC_SW4_CAM_BIT                  (1U << 3)
#define EC_SW5_GNSS_BIT                 (1U << 4)

/* GET_BOOT_STATUS resp[0] slot discriminator & resp[15] flags (R3-1). */
#define EC_BOOT_SLOT_A                  0U
#define EC_BOOT_SLOT_B                  1U
#define EC_BOOT_SLOT_RECOVERY           2U
#define EC_BOOT_STATUS_FLAG_NPOR_REL    (1U << 0)
#define EC_BOOT_STATUS_FLAG_RECOVERY    (1U << 1)

/* Response lengths (little-endian packed wire formats). */
#define EC_RESP_LEN_SWITCH_STATE        4U
#define EC_RESP_LEN_RAIL_TELEMETRY      28U
#define EC_RESP_LEN_BATTERY_PD          16U
#define EC_RESP_LEN_BOOT_STATUS         48U
#define EC_RESP_LEN_ACK_BOOT_OK         4U
#define EC_RESP_LEN_WAKE_REASON         8U
#define EC_RESP_LEN_SET_RTC_ALARM       4U
#define EC_RESP_LEN_SET_CHARGE_LIMIT    4U

struct ec_core_state;

typedef struct ec_i2c_target_ctx {
    uint8_t rx_buf[EC_I2C_TARGET_RX_CAP];
    size_t  rx_len;
    bool    rx_overflow;
    bool    rx_pending_dispatch;
    uint8_t tx_buf[EC_I2C_TARGET_TX_CAP];
    size_t  tx_len;
    size_t  tx_pos;
    bool    tx_ready;
    bool    tx_reading;
} ec_i2c_target_ctx_t;

uint8_t ec_protocol_handle_cmd(struct ec_core_state *state,
                               uint8_t opcode,
                               const uint8_t *req,
                               size_t req_len,
                               uint8_t *resp,
                               size_t resp_cap,
                               size_t *resp_len_out);

/* Combined write->repeated-START->read and split write/read I2C target helpers. */
void ec_i2c_target_init(ec_i2c_target_ctx_t *t);
int  ec_i2c_target_on_write_requested(ec_i2c_target_ctx_t *t);
int  ec_i2c_target_on_write_received(ec_i2c_target_ctx_t *t, uint8_t val);
int  ec_i2c_target_on_read_requested(ec_i2c_target_ctx_t *t,
                                     struct ec_core_state *state,
                                     uint8_t *val_out);
int  ec_i2c_target_on_read_processed(ec_i2c_target_ctx_t *t, uint8_t *val_out);
int  ec_i2c_target_on_stop(ec_i2c_target_ctx_t *t, struct ec_core_state *state);

#ifdef __cplusplus
}
#endif

#endif /* OPENPHONE_EC_PROTOCOL_H_ */
