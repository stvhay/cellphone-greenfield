/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * W25Q256JWEIQ 32 MiB SPI NOR 4-byte command wire framing (zero dynamic allocation).
 * Uses dedicated 4-byte opcodes (0x13, 0x21, 0x12) so the flash remains in its
 * default 3-byte addressing mode for RK3588S BootROM handoff.
 */

#include <string.h>

#include "ec_core.h"

static void write_be32(uint8_t out[4], uint32_t v)
{
    out[0] = (uint8_t)((v >> 24) & 0xFFU);
    out[1] = (uint8_t)((v >> 16) & 0xFFU);
    out[2] = (uint8_t)((v >> 8) & 0xFFU);
    out[3] = (uint8_t)(v & 0xFFU);
}

int ec_w25q_build_read_4b(uint32_t addr, uint8_t out_cmd[EC_W25Q_CMD_4B_HDR_LEN])
{
    if (out_cmd == NULL || addr >= EC_NOR_TOTAL_SIZE) {
        return EC_RC_ERR_ARG;
    }
    out_cmd[0] = EC_W25Q_CMD_READ_4B;
    write_be32(&out_cmd[1], addr);
    return EC_RC_OK;
}

int ec_w25q_build_write_enable(uint8_t out_cmd[1])
{
    if (out_cmd == NULL) {
        return EC_RC_ERR_ARG;
    }
    out_cmd[0] = EC_W25Q_CMD_WRITE_ENABLE;
    return EC_RC_OK;
}

int ec_w25q_build_read_sr1(uint8_t out_cmd[1])
{
    if (out_cmd == NULL) {
        return EC_RC_ERR_ARG;
    }
    out_cmd[0] = EC_W25Q_CMD_READ_SR1;
    return EC_RC_OK;
}

int ec_w25q_build_sector_erase_4b(uint32_t addr, uint8_t out_cmd[EC_W25Q_CMD_4B_HDR_LEN])
{
    if (out_cmd == NULL || addr >= EC_NOR_TOTAL_SIZE ||
        (addr & (EC_W25Q_SECTOR_SIZE - 1U)) != 0U) {
        return EC_RC_ERR_ARG;
    }
    out_cmd[0] = EC_W25Q_CMD_SECTOR_ERASE_4B;
    write_be32(&out_cmd[1], addr);
    return EC_RC_OK;
}

int ec_w25q_build_page_program_4b(uint32_t addr,
                                  const uint8_t *data,
                                  size_t len,
                                  uint8_t *out_frame,
                                  size_t out_cap,
                                  size_t *out_len)
{
    uint32_t page_off;

    if (out_len != NULL) {
        *out_len = 0U;
    }
    if (data == NULL || out_frame == NULL || out_len == NULL ||
        len == 0U || len > EC_W25Q_PAGE_SIZE ||
        addr >= EC_NOR_TOTAL_SIZE ||
        (uint64_t)addr + (uint64_t)len > (uint64_t)EC_NOR_TOTAL_SIZE ||
        out_cap < EC_W25Q_CMD_4B_HDR_LEN + len) {
        return EC_RC_ERR_ARG;
    }

    page_off = addr & (EC_W25Q_PAGE_SIZE - 1U);
    if ((size_t)page_off + len > EC_W25Q_PAGE_SIZE) {
        return EC_RC_ERR_ARG;
    }

    out_frame[0] = EC_W25Q_CMD_PAGE_PROGRAM_4B;
    write_be32(&out_frame[1], addr);
    memcpy(&out_frame[EC_W25Q_CMD_4B_HDR_LEN], data, len);
    *out_len = EC_W25Q_CMD_4B_HDR_LEN + len;
    return EC_RC_OK;
}

static int w25q_poll_wip_clear(ec_spi_xfer_fn xfer, void *spi_ctx)
{
    uint8_t sr_cmd[1];
    uint8_t sr1 = EC_W25Q_SR1_WIP_MASK;
    uint32_t attempt;

    if (ec_w25q_build_read_sr1(sr_cmd) != EC_RC_OK) {
        return EC_RC_ERR_ARG;
    }

    for (attempt = 0U; attempt < EC_W25Q_WIP_POLL_MAX; ++attempt) {
        if (xfer(spi_ctx, sr_cmd, sizeof(sr_cmd), NULL, 0U, &sr1, 1U) != 0) {
            return EC_RC_ERR_IO;
        }
        if ((sr1 & EC_W25Q_SR1_WIP_MASK) == 0U) {
            return EC_RC_OK;
        }
    }
    return EC_RC_ERR_IO;
}

int ec_w25q_read(ec_spi_xfer_fn xfer, void *spi_ctx, uint32_t offset, uint8_t *buf, size_t len)
{
    uint8_t cmd[EC_W25Q_CMD_4B_HDR_LEN];
    int rc;

    if (xfer == NULL || (len > 0U && buf == NULL) ||
        (uint64_t)offset + (uint64_t)len > (uint64_t)EC_NOR_TOTAL_SIZE) {
        return EC_RC_ERR_ARG;
    }
    if (len == 0U) {
        return EC_RC_OK;
    }

    rc = ec_w25q_build_read_4b(offset, cmd);
    if (rc != EC_RC_OK) {
        return rc;
    }
    if (xfer(spi_ctx, cmd, sizeof(cmd), NULL, 0U, buf, len) != 0) {
        return EC_RC_ERR_IO;
    }
    return EC_RC_OK;
}

int ec_w25q_erase_sector(ec_spi_xfer_fn xfer, void *spi_ctx, uint32_t offset)
{
    uint8_t we_cmd[1];
    uint8_t erase_cmd[EC_W25Q_CMD_4B_HDR_LEN];
    int rc;

    if (xfer == NULL) {
        return EC_RC_ERR_ARG;
    }
    rc = ec_w25q_build_write_enable(we_cmd);
    if (rc != EC_RC_OK) {
        return rc;
    }
    rc = ec_w25q_build_sector_erase_4b(offset, erase_cmd);
    if (rc != EC_RC_OK) {
        return rc;
    }

    if (xfer(spi_ctx, we_cmd, sizeof(we_cmd), NULL, 0U, NULL, 0U) != 0) {
        return EC_RC_ERR_IO;
    }
    if (xfer(spi_ctx, erase_cmd, sizeof(erase_cmd), NULL, 0U, NULL, 0U) != 0) {
        return EC_RC_ERR_IO;
    }
    return w25q_poll_wip_clear(xfer, spi_ctx);
}

int ec_w25q_program(ec_spi_xfer_fn xfer, void *spi_ctx, uint32_t offset, const uint8_t *data, size_t len)
{
    uint8_t we_cmd[1];
    uint8_t frame[EC_W25Q_MAX_PP_FRAME_LEN];
    size_t done = 0U;
    int rc;

    if (xfer == NULL || (len > 0U && data == NULL) ||
        (uint64_t)offset + (uint64_t)len > (uint64_t)EC_NOR_TOTAL_SIZE) {
        return EC_RC_ERR_ARG;
    }
    if (len == 0U) {
        return EC_RC_OK;
    }

    rc = ec_w25q_build_write_enable(we_cmd);
    if (rc != EC_RC_OK) {
        return rc;
    }

    while (done < len) {
        uint32_t cur = offset + (uint32_t)done;
        size_t page_rem = (size_t)(EC_W25Q_PAGE_SIZE - (cur & (EC_W25Q_PAGE_SIZE - 1U)));
        size_t rem = len - done;
        size_t chunk = (rem < page_rem) ? rem : page_rem;
        size_t frame_len = 0U;

        rc = ec_w25q_build_page_program_4b(cur, data + done, chunk, frame, sizeof(frame), &frame_len);
        if (rc != EC_RC_OK) {
            return rc;
        }
        if (xfer(spi_ctx, we_cmd, sizeof(we_cmd), NULL, 0U, NULL, 0U) != 0) {
            return EC_RC_ERR_IO;
        }
        if (xfer(spi_ctx, frame, frame_len, NULL, 0U, NULL, 0U) != 0) {
            return EC_RC_ERR_IO;
        }
        rc = w25q_poll_wip_clear(xfer, spi_ctx);
        if (rc != EC_RC_OK) {
            return rc;
        }
        done += chunk;
    }
    return EC_RC_OK;
}
