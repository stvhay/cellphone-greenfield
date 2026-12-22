/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Portable C11 SHA-256 (FIPS 180-4), IEEE CRC-32, constant-time compare,
 * and shared mock TROPIC01 test-key signature helpers (zero dynamic allocation).
 */

#include <string.h>

#include "ec_core.h"

static const uint32_t SHA256_K[64] = {
    0x428a2f98U, 0x71374491U, 0xb5c0fbcfU, 0xe9b5dba5U,
    0x3956c25bU, 0x59f111f1U, 0x923f82a4U, 0xab1c5ed5U,
    0xd807aa98U, 0x12835b01U, 0x243185beU, 0x550c7dc3U,
    0x72be5d74U, 0x80deb1feU, 0x9bdc06a7U, 0xc19bf174U,
    0xe49b69c1U, 0xefbe4786U, 0x0fc19dc6U, 0x240ca1ccU,
    0x2de92c6fU, 0x4a7484aaU, 0x5cb0a9dcU, 0x76f988daU,
    0x983e5152U, 0xa831c66dU, 0xb00327c8U, 0xbf597fc7U,
    0xc6e00bf3U, 0xd5a79147U, 0x06ca6351U, 0x14292967U,
    0x27b70a85U, 0x2e1b2138U, 0x4d2c6dfcU, 0x53380d13U,
    0x650a7354U, 0x766a0abbU, 0x81c2c92eU, 0x92722c85U,
    0xa2bfe8a1U, 0xa81a664bU, 0xc24b8b70U, 0xc76c51a3U,
    0xd192e819U, 0xd6990624U, 0xf40e3585U, 0x106aa070U,
    0x19a4c116U, 0x1e376c08U, 0x2748774cU, 0x34b0bcb5U,
    0x391c0cb3U, 0x4ed8aa4aU, 0x5b9cca4fU, 0x682e6ff3U,
    0x748f82eeU, 0x78a5636fU, 0x84c87814U, 0x8cc70208U,
    0x90befffaU, 0xa4506cebU, 0xbef9a3f7U, 0xc67178f2U
};

static inline uint32_t rotr32(uint32_t x, uint32_t n)
{
    return (x >> n) | (x << (32U - n));
}

static void sha256_transform(ec_sha256_ctx_t *ctx, const uint8_t block[64])
{
    uint32_t w[64];
    uint32_t a, b, c, d, e, f, g, h;
    size_t i;

    for (i = 0U; i < 16U; ++i) {
        w[i] = ((uint32_t)block[i * 4U] << 24) |
               ((uint32_t)block[i * 4U + 1U] << 16) |
               ((uint32_t)block[i * 4U + 2U] << 8) |
               ((uint32_t)block[i * 4U + 3U]);
    }
    for (i = 16U; i < 64U; ++i) {
        uint32_t s0 = rotr32(w[i - 15U], 7U) ^ rotr32(w[i - 15U], 18U) ^ (w[i - 15U] >> 3);
        uint32_t s1 = rotr32(w[i - 2U], 17U) ^ rotr32(w[i - 2U], 19U) ^ (w[i - 2U] >> 10);
        w[i] = w[i - 16U] + s0 + w[i - 7U] + s1;
    }

    a = ctx->state[0];
    b = ctx->state[1];
    c = ctx->state[2];
    d = ctx->state[3];
    e = ctx->state[4];
    f = ctx->state[5];
    g = ctx->state[6];
    h = ctx->state[7];

    for (i = 0U; i < 64U; ++i) {
        uint32_t s1 = rotr32(e, 6U) ^ rotr32(e, 11U) ^ rotr32(e, 25U);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t temp1 = h + s1 + ch + SHA256_K[i] + w[i];
        uint32_t s0 = rotr32(a, 2U) ^ rotr32(a, 13U) ^ rotr32(a, 22U);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t temp2 = s0 + maj;

        h = g;
        g = f;
        f = e;
        e = d + temp1;
        d = c;
        c = b;
        b = a;
        a = temp1 + temp2;
    }

    ctx->state[0] += a;
    ctx->state[1] += b;
    ctx->state[2] += c;
    ctx->state[3] += d;
    ctx->state[4] += e;
    ctx->state[5] += f;
    ctx->state[6] += g;
    ctx->state[7] += h;
}

void ec_sha256_init(ec_sha256_ctx_t *ctx)
{
    ctx->datalen = 0U;
    ctx->bitlen = 0U;
    ctx->state[0] = 0x6a09e667U;
    ctx->state[1] = 0xbb67ae85U;
    ctx->state[2] = 0x3c6ef372U;
    ctx->state[3] = 0xa54ff53aU;
    ctx->state[4] = 0x510e527fU;
    ctx->state[5] = 0x9b05688cU;
    ctx->state[6] = 0x1f83d9abU;
    ctx->state[7] = 0x5be0cd19U;
}

void ec_sha256_update(ec_sha256_ctx_t *ctx, const uint8_t *data, size_t len)
{
    size_t i;

    for (i = 0U; i < len; ++i) {
        ctx->data[ctx->datalen] = data[i];
        ctx->datalen++;
        if (ctx->datalen == 64U) {
            sha256_transform(ctx, ctx->data);
            ctx->bitlen += 512U;
            ctx->datalen = 0U;
        }
    }
}

void ec_sha256_final(ec_sha256_ctx_t *ctx, uint8_t out[32])
{
    size_t i = ctx->datalen;

    if (ctx->datalen < 56U) {
        ctx->data[i++] = 0x80U;
        while (i < 56U) {
            ctx->data[i++] = 0x00U;
        }
    } else {
        ctx->data[i++] = 0x80U;
        while (i < 64U) {
            ctx->data[i++] = 0x00U;
        }
        sha256_transform(ctx, ctx->data);
        memset(ctx->data, 0, 56U);
    }

    ctx->bitlen += (uint64_t)ctx->datalen * 8U;
    ctx->data[63] = (uint8_t)(ctx->bitlen & 0xFFU);
    ctx->data[62] = (uint8_t)((ctx->bitlen >> 8) & 0xFFU);
    ctx->data[61] = (uint8_t)((ctx->bitlen >> 16) & 0xFFU);
    ctx->data[60] = (uint8_t)((ctx->bitlen >> 24) & 0xFFU);
    ctx->data[59] = (uint8_t)((ctx->bitlen >> 32) & 0xFFU);
    ctx->data[58] = (uint8_t)((ctx->bitlen >> 40) & 0xFFU);
    ctx->data[57] = (uint8_t)((ctx->bitlen >> 48) & 0xFFU);
    ctx->data[56] = (uint8_t)((ctx->bitlen >> 56) & 0xFFU);
    sha256_transform(ctx, ctx->data);

    for (i = 0U; i < 8U; ++i) {
        out[i * 4U] = (uint8_t)((ctx->state[i] >> 24) & 0xFFU);
        out[i * 4U + 1U] = (uint8_t)((ctx->state[i] >> 16) & 0xFFU);
        out[i * 4U + 2U] = (uint8_t)((ctx->state[i] >> 8) & 0xFFU);
        out[i * 4U + 3U] = (uint8_t)(ctx->state[i] & 0xFFU);
    }

    memset(ctx, 0, sizeof(*ctx));
}

void ec_sha256(const uint8_t *data, size_t len, uint8_t out[32])
{
    ec_sha256_ctx_t ctx;

    ec_sha256_init(&ctx);
    if (len > 0U && data != NULL) {
        ec_sha256_update(&ctx, data, len);
    }
    ec_sha256_final(&ctx, out);
}

uint32_t ec_crc32_ieee(const uint8_t *data, size_t len)
{
    uint32_t crc = 0xFFFFFFFFU;
    size_t i;
    int b;

    for (i = 0U; i < len; ++i) {
        crc ^= (uint32_t)data[i];
        for (b = 0; b < 8; ++b) {
            uint32_t mask = (uint32_t)(-(int32_t)(crc & 1U));
            crc = (crc >> 1) ^ (0xEDB88320U & mask);
        }
    }
    return ~crc;
}

bool ec_ct_equal(const uint8_t *a, const uint8_t *b, size_t len)
{
    volatile uint8_t diff = 0U;
    size_t i;

    for (i = 0U; i < len; ++i) {
        diff = (uint8_t)(diff | (uint8_t)(a[i] ^ b[i]));
    }
    return diff == 0U;
}

void ec_mock_rot_default_key(uint8_t key_out[32])
{
    static const char label[] = "openphone-revb-test-rot-key-v1";
    ec_sha256((const uint8_t *)label, sizeof(label) - 1U, key_out);
}

void ec_mock_rot_sign(const uint8_t key[32],
                      const uint8_t *msg,
                      size_t msg_len,
                      uint8_t sig_out[64])
{
    static const uint8_t domain_sep = 0x01U;
    ec_sha256_ctx_t ctx;

    ec_sha256_init(&ctx);
    ec_sha256_update(&ctx, key, 32U);
    if (msg_len > 0U && msg != NULL) {
        ec_sha256_update(&ctx, msg, msg_len);
    }
    ec_sha256_final(&ctx, &sig_out[0]);

    ec_sha256_init(&ctx);
    ec_sha256_update(&ctx, key, 32U);
    ec_sha256_update(&ctx, &domain_sep, 1U);
    if (msg_len > 0U && msg != NULL) {
        ec_sha256_update(&ctx, msg, msg_len);
    }
    ec_sha256_final(&ctx, &sig_out[32]);
}

bool ec_mock_rot_verify(const uint8_t key[32],
                        const uint8_t *msg,
                        size_t msg_len,
                        const uint8_t sig[64])
{
    uint8_t expected[64];
    bool ok;

    ec_mock_rot_sign(key, msg, msg_len, expected);
    ok = ec_ct_equal(expected, sig, 64U);
    memset(expected, 0, sizeof(expected));
    return ok;
}
