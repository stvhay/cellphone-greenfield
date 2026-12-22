/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Host C11 CLI invoking ec_boot_verify_and_release() against a real 32 MiB
 * U24 (W25Q256JWEIQ) NOR image file.
 *
 * Usage:
 *   ec_verify_cli --verify-nor-image <path> [--key-hex <64-hex>] [--expect-slot <0|1>] [--json]
 *
 * Exit codes:
 *   0  verified boot succeeded (and matched --expect-slot if provided)
 *   2  invalid CLI arguments
 *   3  image I/O error, verification failure, or rollback halt
 */

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ec_core.h"

typedef struct cli_hw {
    const uint8_t     *nor;
    size_t             nor_len;
    uint8_t            rot_key[32];
    bool               en_n;
    ec_nor_mux_owner_t sel;
    bool               ap_npor_released;
    bool               bbm_violation;
} cli_hw_t;

static int cli_nor_read(void *ctx, uint32_t offset, uint8_t *buf, size_t len)
{
    cli_hw_t *hw = (cli_hw_t *)ctx;
    if ((uint64_t)offset + (uint64_t)len > (uint64_t)hw->nor_len) {
        return -1;
    }
    memcpy(buf, hw->nor + offset, len);
    return 0;
}

static int cli_rot_verify_sig(void *ctx,
                              const uint8_t *msg,
                              size_t msg_len,
                              const uint8_t sig[64])
{
    cli_hw_t *hw = (cli_hw_t *)ctx;
    return ec_mock_rot_verify(hw->rot_key, msg, msg_len, sig) ? 0 : -1;
}

static int cli_rot_extend(void *ctx, uint32_t slot_id, const uint8_t digest[32])
{
    (void)ctx;
    (void)slot_id;
    (void)digest;
    return 0;
}

static int cli_mux_set_en_n(void *ctx, bool en_n)
{
    cli_hw_t *hw = (cli_hw_t *)ctx;
    hw->en_n = en_n;
    return 0;
}

static int cli_mux_set_sel(void *ctx, ec_nor_mux_owner_t owner)
{
    cli_hw_t *hw = (cli_hw_t *)ctx;
    if (!hw->en_n) {
        hw->bbm_violation = true;
    }
    hw->sel = owner;
    return 0;
}

static int cli_ap_set_npor(void *ctx, bool released)
{
    cli_hw_t *hw = (cli_hw_t *)ctx;
    hw->ap_npor_released = released;
    return 0;
}

static int parse_hex_nibble(char c)
{
    if (c >= '0' && c <= '9') {
        return (int)(c - '0');
    }
    if (c >= 'a' && c <= 'f') {
        return 10 + (int)(c - 'a');
    }
    if (c >= 'A' && c <= 'F') {
        return 10 + (int)(c - 'A');
    }
    return -1;
}

static bool parse_key_hex(const char *s, uint8_t out[32])
{
    size_t i;
    if (strlen(s) != 64U) {
        return false;
    }
    for (i = 0U; i < 32U; ++i) {
        int hi = parse_hex_nibble(s[i * 2U]);
        int lo = parse_hex_nibble(s[i * 2U + 1U]);
        if (hi < 0 || lo < 0) {
            return false;
        }
        out[i] = (uint8_t)((hi << 4) | lo);
    }
    return true;
}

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

static void emit_result(bool json_mode,
                        bool ok,
                        const ec_boot_result_t *res,
                        const char *err_str)
{
    char digest_hex[65];
    bytes_to_hex(res->measurement_sha256, 32U, digest_hex);

    if (json_mode) {
        printf("{\"ok\":%s,\"selected_slot\":%u,\"rollback_counter\":%u,"
               "\"ap_npor_released\":%s,\"bbm_ok\":%s,\"env_source\":\"%s\","
               "\"env_sequence\":%u,\"fallback_used\":%s,"
               "\"measurement_sha256\":\"%s\",\"error\":\"%s\"}\n",
               ok ? "true" : "false",
               res->selected_slot,
               res->rollback_counter,
               res->ap_npor_released ? "true" : "false",
               res->bbm_ok ? "true" : "false",
               ec_env_source_str(res->env_source),
               res->env_sequence,
               res->fallback_used ? "true" : "false",
               digest_hex,
               err_str);
    } else {
        printf("ok=%s selected_slot=%u rollback_counter=%u ap_npor_released=%s "
               "bbm_ok=%s env_source=%s fallback_used=%s error=%s\n",
               ok ? "true" : "false",
               res->selected_slot,
               res->rollback_counter,
               res->ap_npor_released ? "true" : "false",
               res->bbm_ok ? "true" : "false",
               ec_env_source_str(res->env_source),
               res->fallback_used ? "true" : "false",
               err_str);
    }
}

int main(int argc, char **argv)
{
    const char *img_path = NULL;
    const char *key_hex = NULL;
    bool have_expect_slot = false;
    uint32_t expect_slot = 0U;
    bool json_mode = false;
    int i;
    FILE *fp = NULL;
    long file_size;
    uint8_t *nor_buf = NULL;
    size_t nread;
    cli_hw_t hw;
    ec_hal_t hal;
    ec_core_state_t state;
    ec_boot_result_t res;
    int rc;
    bool ok;
    const char *err_str;

    memset(&res, 0, sizeof(res));
    res.env_source = EC_ENV_SOURCE_NONE;

    for (i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--verify-nor-image") == 0 && i + 1 < argc) {
            img_path = argv[++i];
        } else if (strcmp(argv[i], "--key-hex") == 0 && i + 1 < argc) {
            key_hex = argv[++i];
        } else if (strcmp(argv[i], "--expect-slot") == 0 && i + 1 < argc) {
            const char *s = argv[++i];
            if (strcmp(s, "0") == 0) {
                expect_slot = 0U;
                have_expect_slot = true;
            } else if (strcmp(s, "1") == 0) {
                expect_slot = 1U;
                have_expect_slot = true;
            } else {
                fprintf(stderr, "ERROR: --expect-slot must be 0 or 1\n");
                return 2;
            }
        } else if (strcmp(argv[i], "--json") == 0) {
            json_mode = true;
        } else {
            fprintf(stderr, "Usage: %s --verify-nor-image <path> [--key-hex <64-hex>] [--expect-slot <0|1>] [--json]\n",
                    argv[0]);
            return 2;
        }
    }

    if (img_path == NULL) {
        fprintf(stderr, "ERROR: missing required --verify-nor-image <path>\n");
        return 2;
    }

    memset(&hw, 0, sizeof(hw));
    hw.en_n = true;
    hw.sel = EC_NOR_MUX_OWNER_EC;
    if (key_hex != NULL) {
        if (!parse_key_hex(key_hex, hw.rot_key)) {
            fprintf(stderr, "ERROR: --key-hex must be exactly 64 hex characters\n");
            return 2;
        }
    } else {
        ec_mock_rot_default_key(hw.rot_key);
    }

    fp = fopen(img_path, "rb");
    if (fp == NULL) {
        emit_result(json_mode, false, &res, "err_open_image");
        return 3;
    }

    if (fseek(fp, 0, SEEK_END) != 0) {
        fclose(fp);
        emit_result(json_mode, false, &res, "err_seek_image");
        return 3;
    }
    file_size = ftell(fp);
    if (file_size != (long)EC_NOR_TOTAL_SIZE || fseek(fp, 0, SEEK_SET) != 0) {
        fclose(fp);
        emit_result(json_mode, false, &res, "err_bad_image_size");
        return 3;
    }

    nor_buf = (uint8_t *)malloc(EC_NOR_TOTAL_SIZE);
    if (nor_buf == NULL) {
        fclose(fp);
        emit_result(json_mode, false, &res, "err_oom");
        return 3;
    }

    nread = fread(nor_buf, 1U, EC_NOR_TOTAL_SIZE, fp);
    fclose(fp);
    if (nread != EC_NOR_TOTAL_SIZE) {
        free(nor_buf);
        emit_result(json_mode, false, &res, "err_short_read");
        return 3;
    }

    hw.nor = nor_buf;
    hw.nor_len = EC_NOR_TOTAL_SIZE;

    memset(&hal, 0, sizeof(hal));
    hal.ctx = &hw;
    hal.nor_read = cli_nor_read;
    hal.rot_verify_sig = cli_rot_verify_sig;
    hal.rot_extend_measurement = cli_rot_extend;
    hal.mux_set_en_n = cli_mux_set_en_n;
    hal.mux_set_sel = cli_mux_set_sel;
    hal.ap_set_npor_released = cli_ap_set_npor;

    ec_core_state_init(&state, &hal);
    rc = ec_boot_verify_and_release(&state, &hal, &res);
    res.bbm_ok = res.bbm_ok && !hw.bbm_violation;

    ok = (rc == EC_RC_OK) && res.ok && res.bbm_ok && res.ap_npor_released;
    err_str = ok ? "none" : ec_rc_str(rc);

    if (ok && have_expect_slot && res.selected_slot != expect_slot) {
        ok = false;
        err_str = "err_slot_mismatch";
    }

    emit_result(json_mode, ok, &res, err_str);
    free(nor_buf);
    return ok ? 0 : 3;
}
