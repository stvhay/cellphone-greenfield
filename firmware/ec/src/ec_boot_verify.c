/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * EC-verified SPI NOR boot chain (OPEM env_meta + boot_idb + OPBN boot_nor),
 * strict break-before-make U43 TMUX1574 & U2 RoT TXU0304 OE mux switching,
 * single-gate AP_NPOR release, trusted TROPIC01 monotonic floor, durable
 * alternating OPEM commits, Slot A <-> B fallback, and 60 s x try=3 watchdog.
 *
 * Zero dynamic allocation; safe for bare-metal / Zephyr RTOS.
 */

#include <string.h>

#include "ec_core.h"

#define NOR_STREAM_CHUNK_SIZE 4096U

_Static_assert(EC_ACK_JOURNAL_SIZE == 128U, "OPAJ journal wire size must be 128 bytes");
_Static_assert(EC_OPBN_IDB_MIN_PAYLOAD_SIZE == 32644U, "boot_idb min payload must cover 0x8000 RKNS");
_Static_assert(EC_OPBN_IDB_MAX_PAYLOAD_SIZE == 524160U, "boot_idb max payload must fit 512 KiB");

const char *ec_env_source_str(ec_env_source_t src)
{
    switch (src) {
    case EC_ENV_SOURCE_A:
        return "env_meta_a";
    case EC_ENV_SOURCE_B:
        return "env_meta_b";
    default:
        return "none";
    }
}

const char *ec_rc_str(int rc)
{
    switch (rc) {
    case EC_RC_OK:
        return "ok";
    case EC_RC_ERR_ARG:
        return "err_arg";
    case EC_RC_ERR_IO:
        return "err_io";
    case EC_RC_ERR_FORMAT:
        return "err_format";
    case EC_RC_ERR_CRC:
        return "err_crc";
    case EC_RC_ERR_HASH:
        return "err_hash";
    case EC_RC_ERR_SIG:
        return "err_sig";
    case EC_RC_ERR_ROLLBACK:
        return "err_rollback";
    case EC_RC_ERR_MUX_BBM:
        return "err_mux_bbm";
    case EC_RC_ERR_NO_VALID_ENV:
        return "err_no_valid_env";
    case EC_RC_ERR_NO_VALID_SLOT:
        return "err_no_valid_slot";
    case EC_RC_ERR_I2C_HOLD:
        return "err_i2c_hold";
    case EC_RC_ERR_I2C_RANGE:
        return "err_i2c_range";
    case EC_RC_ERR_SEQ_OVERFLOW:
        return "err_seq_overflow";
    case EC_RC_ERR_BAD_STATE:
        return "err_bad_state";
    case EC_RC_ERR_IDB_VERIFY:
        return "err_idb_verify";
    default:
        return "err_unknown";
    }
}

void ec_core_state_init(ec_core_state_t *state, const ec_hal_t *hal)
{
    memset(state, 0, sizeof(*state));
    state->hal = hal;
    state->watchdog_timeout_ms = EC_BOOT_WATCHDOG_TIMEOUT_MS;
    /* Withheld (0) until ec_i2c1_configure_and_verify() passes TIMINGR readback. */
    state->ec_i2c1_sda_hold_ns = 0U;
    /* Host/CLI default; Zephyr explicitly sets this from device_is_ready(i2c2) && i2c_target_register() == 0. */
    state->i2c_target_ready = true;
    state->battery_pd.charge_cap_mv = EC_CHARGE_MAX_VOLTAGE_MV;
    state->battery_pd.charge_cap_ma = EC_CHARGE_MAX_CURRENT_MA;
    ec_mux_tracker_init(&state->mux);
    ec_wake_init(&state->wake,
                 (uint8_t)(EC_SW1_CELL_BIT | EC_SW2_WIFI_BT_BIT | EC_SW3_MIC_BIT |
                           EC_SW4_CAM_BIT | EC_SW5_GNSS_BIT));
}

/* ============================================================================
 * Break-before-make U43 TMUX1574 & U2 TROPIC01 TXU0304 OE trackers
 * ============================================================================ */
void ec_mux_tracker_init(ec_mux_tracker_t *t)
{
    memset(t, 0, sizeof(*t));
    /* Reset pull resistors: PB4 EN_N ext 10k PU -> Hi-Z; PB3 SEL ext 10k PD -> EC; PB1/PB2 OEs LOW. */
    t->en_n = true;
    t->sel = EC_NOR_MUX_OWNER_EC;
    t->rot_ec_oe = false;
    t->rot_ap_oe = false;
}

int ec_mux_set_isolated(ec_mux_tracker_t *t, const ec_hal_t *hal)
{
    if (t == NULL || hal == NULL || hal->mux_set_en_n == NULL) {
        return EC_RC_ERR_ARG;
    }
    if (hal->mux_set_en_n(hal->ctx, true) != 0) {
        return EC_RC_ERR_IO;
    }
    t->en_n = true;
    t->transition_count++;
    return EC_RC_OK;
}

int ec_mux_bbm_switch(ec_mux_tracker_t *t,
                      const ec_hal_t *hal,
                      ec_nor_mux_owner_t target_owner)
{
    if (t == NULL || hal == NULL ||
        hal->mux_set_en_n == NULL || hal->mux_set_sel == NULL) {
        return EC_RC_ERR_ARG;
    }

    /* Step 1: Break (EN_N = 1 -> Hi-Z). */
    if (hal->mux_set_en_n(hal->ctx, true) != 0) {
        return EC_RC_ERR_IO;
    }
    t->en_n = true;
    t->transition_count++;

    /* Step 2: Select target ONLY while isolated. */
    if (!t->en_n) {
        t->bbm_violation = true;
        return EC_RC_ERR_MUX_BBM;
    }
    if (hal->mux_set_sel(hal->ctx, target_owner) != 0) {
        (void)hal->mux_set_en_n(hal->ctx, true);
        t->en_n = true;
        return EC_RC_ERR_IO;
    }
    t->sel = target_owner;
    t->transition_count++;

    /* Step 3: Make (EN_N = 0 -> connect selected bus). */
    if (hal->mux_set_en_n(hal->ctx, false) != 0) {
        (void)hal->mux_set_en_n(hal->ctx, true);
        t->en_n = true;
        return EC_RC_ERR_IO;
    }
    t->en_n = false;
    t->transition_count++;

    return EC_RC_OK;
}

int ec_rot_mux_isolate(ec_mux_tracker_t *t, const ec_hal_t *hal)
{
    if (t == NULL || hal == NULL || hal->rot_set_mux_oe == NULL) {
        return EC_RC_ERR_ARG;
    }
    if (hal->rot_set_mux_oe(hal->ctx, false, false) != 0) {
        return EC_RC_ERR_IO;
    }
    t->rot_ec_oe = false;
    t->rot_ap_oe = false;
    t->transition_count++;
    return EC_RC_OK;
}

int ec_rot_mux_bbm_switch(ec_mux_tracker_t *t, const ec_hal_t *hal, bool to_ap)
{
    bool next_ec = !to_ap;
    bool next_ap = to_ap;

    if (t == NULL || hal == NULL || hal->rot_set_mux_oe == NULL) {
        return EC_RC_ERR_ARG;
    }

    /* Step 1: Break (disable BOTH PB1 EC_OE and PB2 AP_OE). */
    if (hal->rot_set_mux_oe(hal->ctx, false, false) != 0) {
        return EC_RC_ERR_IO;
    }
    t->rot_ec_oe = false;
    t->rot_ap_oe = false;
    t->transition_count++;

    /* Step 2: Make (enable strictly one side). */
    if (t->rot_ec_oe || t->rot_ap_oe) {
        t->rot_bbm_violation = true;
        return EC_RC_ERR_MUX_BBM;
    }
    if (hal->rot_set_mux_oe(hal->ctx, next_ec, next_ap) != 0) {
        (void)hal->rot_set_mux_oe(hal->ctx, false, false);
        t->rot_ec_oe = false;
        t->rot_ap_oe = false;
        return EC_RC_ERR_IO;
    }
    t->rot_ec_oe = next_ec;
    t->rot_ap_oe = next_ap;
    t->transition_count++;
    return EC_RC_OK;
}

/* ============================================================================
 * D3-R2: OPEM 64-byte LE env_meta record
 * ============================================================================ */
int ec_opem_decode(const uint8_t raw[EC_OPEM_RECORD_SIZE], ec_opem_record_t *out)
{
    ec_opem_record_t r;
    uint32_t calc_crc;
    uint8_t calc_sha[32];

    if (raw == NULL || out == NULL) {
        return EC_RC_ERR_ARG;
    }

    r.magic = ec_read_le32(&raw[0]);
    r.sequence = ec_read_le32(&raw[4]);
    r.active_slot = ec_read_le32(&raw[8]);
    r.tries_remaining = ec_read_le32(&raw[12]);
    r.boot_ok = ec_read_le32(&raw[16]);
    r.min_rollback_counter = ec_read_le32(&raw[20]);
    r.last_good_slot = ec_read_le32(&raw[24]);
    r.header_crc32 = ec_read_le32(&raw[28]);
    memcpy(r.record_sha256, &raw[32], 32U);

    /* D3-R2: min_rollback_counter MUST be >= 1 (0 is rejected). */
    if (r.magic != EC_OPEM_MAGIC ||
        r.active_slot > 1U ||
        r.last_good_slot > 1U ||
        r.tries_remaining > EC_OPEM_MAX_TRIES ||
        r.boot_ok > 1U ||
        r.min_rollback_counter == 0U) {
        return EC_RC_ERR_FORMAT;
    }

    calc_crc = ec_crc32_ieee(raw, EC_OPEM_CRC_LEN);
    if (calc_crc != r.header_crc32) {
        return EC_RC_ERR_CRC;
    }

    ec_sha256(raw, EC_OPEM_HASH_LEN, calc_sha);
    if (!ec_ct_equal(calc_sha, r.record_sha256, 32U)) {
        return EC_RC_ERR_HASH;
    }

    *out = r;
    return EC_RC_OK;
}

void ec_opem_encode(const ec_opem_record_t *rec, uint8_t out[EC_OPEM_RECORD_SIZE])
{
    uint32_t crc;
    uint8_t sha[32];

    ec_write_le32(&out[0], EC_OPEM_MAGIC);
    ec_write_le32(&out[4], rec->sequence);
    ec_write_le32(&out[8], rec->active_slot);
    ec_write_le32(&out[12], rec->tries_remaining);
    ec_write_le32(&out[16], rec->boot_ok);
    ec_write_le32(&out[20], rec->min_rollback_counter);
    ec_write_le32(&out[24], rec->last_good_slot);
    crc = ec_crc32_ieee(out, EC_OPEM_CRC_LEN);
    ec_write_le32(&out[28], crc);
    ec_sha256(out, EC_OPEM_HASH_LEN, sha);
    memcpy(&out[32], sha, 32U);
}

int ec_opem_select_best(const uint8_t raw_a[EC_OPEM_RECORD_SIZE],
                        const uint8_t raw_b[EC_OPEM_RECORD_SIZE],
                        ec_opem_record_t *out,
                        ec_env_source_t *source_out)
{
    ec_opem_record_t a, b;
    bool valid_a = false;
    bool valid_b = false;

    if (out == NULL || source_out == NULL) {
        return EC_RC_ERR_ARG;
    }

    if (raw_a != NULL && ec_opem_decode(raw_a, &a) == EC_RC_OK) {
        valid_a = true;
    }
    if (raw_b != NULL && ec_opem_decode(raw_b, &b) == EC_RC_OK) {
        valid_b = true;
    }

    if (!valid_a && !valid_b) {
        *source_out = EC_ENV_SOURCE_NONE;
        return EC_RC_ERR_NO_VALID_ENV;
    }
    if (valid_a && !valid_b) {
        *out = a;
        *source_out = EC_ENV_SOURCE_A;
        return EC_RC_OK;
    }
    if (!valid_a && valid_b) {
        *out = b;
        *source_out = EC_ENV_SOURCE_B;
        return EC_RC_OK;
    }
    if (b.sequence > a.sequence) {
        *out = b;
        *source_out = EC_ENV_SOURCE_B;
    } else {
        *out = a;
        *source_out = EC_ENV_SOURCE_A;
    }
    return EC_RC_OK;
}

static int opem_next_sequence(uint32_t current, uint32_t *next_out)
{
    /* Reject UINT32_MAX wraparound instead of wrapping to 0. */
    if (current == UINT32_MAX || next_out == NULL) {
        return EC_RC_ERR_SEQ_OVERFLOW;
    }
    *next_out = current + 1U;
    return EC_RC_OK;
}

static int opem_commit_alt(const ec_hal_t *hal,
                           ec_env_source_t current_src,
                           const ec_opem_record_t *rec,
                           ec_env_source_t *new_src_out)
{
    ec_env_source_t target_src = (current_src == EC_ENV_SOURCE_A)
                                     ? EC_ENV_SOURCE_B
                                     : EC_ENV_SOURCE_A;
    uint32_t target_offset = (target_src == EC_ENV_SOURCE_B)
                                 ? EC_NOR_ENV_META_B_OFFSET
                                 : EC_NOR_ENV_META_A_OFFSET;
    uint8_t encoded[EC_OPEM_RECORD_SIZE];
    uint8_t readback[EC_OPEM_RECORD_SIZE];

    if (hal == NULL || hal->nor_erase_sector == NULL ||
        hal->nor_program == NULL || hal->nor_read == NULL || rec == NULL) {
        return EC_RC_ERR_ARG;
    }

    ec_opem_encode(rec, encoded);

    if (hal->nor_erase_sector(hal->ctx, target_offset) != 0) {
        return EC_RC_ERR_IO;
    }
    if (hal->nor_program(hal->ctx, target_offset, encoded, sizeof(encoded)) != 0) {
        return EC_RC_ERR_IO;
    }
    if (hal->nor_read(hal->ctx, target_offset, readback, sizeof(readback)) != 0) {
        return EC_RC_ERR_IO;
    }
    if (!ec_ct_equal(encoded, readback, sizeof(encoded))) {
        return EC_RC_ERR_IO;
    }

    if (new_src_out != NULL) {
        *new_src_out = target_src;
    }
    return EC_RC_OK;
}

/* ============================================================================
 * D1-R3: OPAJ 128-byte LE 2-phase deferred ACK journal
 * ============================================================================ */
void ec_ack_journal_encode(const ec_ack_journal_t *j, uint8_t out[EC_ACK_JOURNAL_SIZE])
{
    uint32_t crc;
    uint8_t sha[32];

    ec_write_le32(&out[0], EC_ACK_JOURNAL_MAGIC);
    ec_write_le32(&out[4], EC_ACK_JOURNAL_VERSION);
    memcpy(&out[8], j->opem_raw, EC_OPEM_RECORD_SIZE);
    ec_write_le32(&out[72], j->target_mc0_floor);
    ec_write_le32(&out[76], j->target_mc1_floor);
    ec_write_le32(&out[80], j->acked_slot);
    ec_write_le32(&out[84], j->acked_boot_seq);
    ec_write_le32(&out[88], j->acked_idb_counter);
    crc = ec_crc32_ieee(out, EC_ACK_JOURNAL_CRC_LEN);
    ec_write_le32(&out[92], crc);
    ec_sha256(out, EC_ACK_JOURNAL_HASH_LEN, sha);
    memcpy(&out[96], sha, 32U);
}

int ec_ack_journal_decode(const uint8_t raw[EC_ACK_JOURNAL_SIZE], ec_ack_journal_t *out)
{
    ec_ack_journal_t j;
    ec_opem_record_t opem_check;
    uint32_t calc_crc;
    uint8_t calc_sha[32];

    if (raw == NULL || out == NULL) {
        return EC_RC_ERR_ARG;
    }

    j.magic = ec_read_le32(&raw[0]);
    j.version = ec_read_le32(&raw[4]);
    memcpy(j.opem_raw, &raw[8], EC_OPEM_RECORD_SIZE);
    j.target_mc0_floor = ec_read_le32(&raw[72]);
    j.target_mc1_floor = ec_read_le32(&raw[76]);
    j.acked_slot = ec_read_le32(&raw[80]);
    j.acked_boot_seq = ec_read_le32(&raw[84]);
    j.acked_idb_counter = ec_read_le32(&raw[88]);
    j.header_crc32 = ec_read_le32(&raw[92]);
    memcpy(j.record_sha256, &raw[96], 32U);

    if (j.magic != EC_ACK_JOURNAL_MAGIC ||
        j.version != EC_ACK_JOURNAL_VERSION ||
        j.target_mc0_floor == 0U ||
        j.target_mc1_floor == 0U ||
        j.acked_slot > 1U ||
        j.acked_idb_counter == 0U) {
        return EC_RC_ERR_FORMAT;
    }

    calc_crc = ec_crc32_ieee(raw, EC_ACK_JOURNAL_CRC_LEN);
    if (calc_crc != j.header_crc32) {
        return EC_RC_ERR_CRC;
    }

    ec_sha256(raw, EC_ACK_JOURNAL_HASH_LEN, calc_sha);
    if (!ec_ct_equal(calc_sha, j.record_sha256, 32U)) {
        return EC_RC_ERR_HASH;
    }

    if (ec_opem_decode(j.opem_raw, &opem_check) != EC_RC_OK) {
        return EC_RC_ERR_FORMAT;
    }

    *out = j;
    return EC_RC_OK;
}

/* ============================================================================
 * D2-R2: OPBN 128-byte LE header (boot_idb, boot_nor_a/b, recovery)
 * ============================================================================ */
static uint32_t opbn_max_payload_for_flags(uint32_t flags)
{
    switch (flags) {
    case EC_OPBN_FLAG_NORMAL:
        return EC_OPBN_SLOT_MAX_PAYLOAD_SIZE;
    case EC_OPBN_FLAG_RECOVERY:
        return EC_OPBN_RECOVERY_MAX_PAYLOAD_SIZE;
    case EC_OPBN_FLAG_IDB:
        return EC_OPBN_IDB_MAX_PAYLOAD_SIZE;
    default:
        return 0U;
    }
}

int ec_opbn_decode(const uint8_t raw[EC_OPBN_HEADER_SIZE], ec_opbn_header_t *out)
{
    ec_opbn_header_t h;
    uint32_t max_payload;
    size_t i;

    if (raw == NULL || out == NULL) {
        return EC_RC_ERR_ARG;
    }

    h.magic = ec_read_le32(&raw[0]);
    h.header_version = ec_read_le32(&raw[4]);
    h.slot_id = ec_read_le32(&raw[8]);
    h.rollback_counter = ec_read_le32(&raw[12]);
    h.payload_size = ec_read_le32(&raw[16]);
    h.flags = ec_read_le32(&raw[20]);
    memcpy(h.payload_sha256, &raw[24], 32U);
    memcpy(h.tropic01_sig, &raw[56], 64U);
    memcpy(h.reserved, &raw[120], 8U);

    max_payload = opbn_max_payload_for_flags(h.flags);

    if (h.magic != EC_OPBN_MAGIC ||
        h.header_version != EC_OPBN_HEADER_VERSION ||
        h.slot_id > 1U ||
        h.rollback_counter == 0U ||
        h.payload_size == 0U ||
        max_payload == 0U ||
        h.payload_size > max_payload) {
        return EC_RC_ERR_FORMAT;
    }

    /* boot_idb and recovery strictly require slot_id == 0; boot_idb must cover 0x8000 RKNS. */
    if ((h.flags == EC_OPBN_FLAG_IDB || h.flags == EC_OPBN_FLAG_RECOVERY) && h.slot_id != 0U) {
        return EC_RC_ERR_FORMAT;
    }
    if (h.flags == EC_OPBN_FLAG_IDB && h.payload_size < EC_OPBN_IDB_MIN_PAYLOAD_SIZE) {
        return EC_RC_ERR_FORMAT;
    }

    for (i = 0U; i < sizeof(h.reserved); ++i) {
        if (h.reserved[i] != 0U) {
            return EC_RC_ERR_FORMAT;
        }
    }

    *out = h;
    return EC_RC_OK;
}

int ec_opbn_decode_region(const uint8_t raw[EC_OPBN_HEADER_SIZE],
                          uint32_t expected_slot,
                          uint32_t expected_flags,
                          uint32_t max_payload_size,
                          ec_opbn_header_t *out)
{
    ec_opbn_header_t h;
    int rc;

    rc = ec_opbn_decode(raw, &h);
    if (rc != EC_RC_OK) {
        return rc;
    }
    if (h.slot_id != expected_slot ||
        h.flags != expected_flags ||
        h.payload_size > max_payload_size) {
        return EC_RC_ERR_FORMAT;
    }
    *out = h;
    return EC_RC_OK;
}

void ec_opbn_encode(const ec_opbn_header_t *hdr, uint8_t out[EC_OPBN_HEADER_SIZE])
{
    ec_write_le32(&out[0], EC_OPBN_MAGIC);
    ec_write_le32(&out[4], hdr->header_version);
    ec_write_le32(&out[8], hdr->slot_id);
    ec_write_le32(&out[12], hdr->rollback_counter);
    ec_write_le32(&out[16], hdr->payload_size);
    ec_write_le32(&out[20], hdr->flags);
    memcpy(&out[24], hdr->payload_sha256, 32U);
    memcpy(&out[56], hdr->tropic01_sig, 64U);
    memset(&out[120], 0, 8U);
}

/* ============================================================================
 * Region verification & single EC boot gate (SOLE caller of AP_NPOR=1)
 * ============================================================================ */
static int verify_opbn_region(const ec_hal_t *hal,
                              uint32_t region_offset,
                              uint32_t region_size,
                              uint32_t expected_slot,
                              uint32_t expected_flags,
                              uint32_t min_rollback_counter,
                              ec_opbn_header_t *hdr_out,
                              uint8_t measurement_out[32])
{
    uint8_t raw_hdr[EC_OPBN_HEADER_SIZE];
    uint8_t chunk[NOR_STREAM_CHUNK_SIZE];
    uint8_t digest[32];
    uint8_t rkns_bytes[4] = { 0U, 0U, 0U, 0U };
    uint8_t rkns_seen_mask = 0U;
    ec_opbn_header_t hdr;
    ec_sha256_ctx_t sha_ctx;
    uint32_t remaining;
    uint32_t cur_off;
    uint32_t payload_pos = 0U;
    int rc;

    if (region_size <= EC_OPBN_HEADER_SIZE) {
        return EC_RC_ERR_ARG;
    }
    if (hal->nor_read(hal->ctx, region_offset, raw_hdr, sizeof(raw_hdr)) != 0) {
        return EC_RC_ERR_IO;
    }

    rc = ec_opbn_decode_region(raw_hdr,
                               expected_slot,
                               expected_flags,
                               region_size - EC_OPBN_HEADER_SIZE,
                               &hdr);
    if (rc != EC_RC_OK) {
        return rc;
    }
    if (expected_flags == EC_OPBN_FLAG_IDB &&
        (hdr.payload_size < EC_OPBN_IDB_MIN_PAYLOAD_SIZE ||
         hdr.payload_size > EC_OPBN_IDB_MAX_PAYLOAD_SIZE)) {
        return EC_RC_ERR_FORMAT;
    }
    if (hdr.rollback_counter < min_rollback_counter) {
        return EC_RC_ERR_ROLLBACK;
    }

    /* Stream payload hash in fixed 4 KiB stack chunks (zero dynamic allocation). */
    ec_sha256_init(&sha_ctx);
    remaining = hdr.payload_size;
    cur_off = region_offset + EC_OPBN_HEADER_SIZE;
    while (remaining > 0U) {
        size_t to_read = (remaining > sizeof(chunk)) ? sizeof(chunk) : (size_t)remaining;
        if (hal->nor_read(hal->ctx, cur_off, chunk, to_read) != 0) {
            return EC_RC_ERR_IO;
        }
        ec_sha256_update(&sha_ctx, chunk, to_read);

        /* B10: capture bytes at file offset 0x00008000..0x00008003 (payload offset 0x7F80..0x7F83). */
        if (expected_flags == EC_OPBN_FLAG_IDB) {
            const uint32_t rkns_start = EC_NOR_BOOT_IDB_RKNS_FILE_OFFSET - EC_OPBN_HEADER_SIZE;
            uint32_t chunk_end = payload_pos + (uint32_t)to_read;
            if (chunk_end > rkns_start && payload_pos < rkns_start + 4U) {
                uint32_t k;
                for (k = 0U; k < 4U; ++k) {
                    uint32_t target = rkns_start + k;
                    if (target >= payload_pos && target < chunk_end) {
                        rkns_bytes[k] = chunk[target - payload_pos];
                        rkns_seen_mask |= (uint8_t)(1U << k);
                    }
                }
            }
        }

        cur_off += (uint32_t)to_read;
        payload_pos += (uint32_t)to_read;
        remaining -= (uint32_t)to_read;
    }
    ec_sha256_final(&sha_ctx, digest);

    if (!ec_ct_equal(digest, hdr.payload_sha256, 32U)) {
        return EC_RC_ERR_HASH;
    }

    /* Verify TROPIC01 signature over raw header bytes [0..56]. */
    if (hal->rot_verify_sig(hal->ctx, raw_hdr, EC_OPBN_SIGNED_LEN, hdr.tropic01_sig) != 0) {
        return EC_RC_ERR_SIG;
    }

    /* B10: boot_idb MUST contain RK3588S BootROM "RKNS" magic inside the verified extent at 0x8000. */
    if (expected_flags == EC_OPBN_FLAG_IDB) {
        if (rkns_seen_mask != 0x0FU ||
            rkns_bytes[0] != 0x52U ||
            rkns_bytes[1] != 0x4BU ||
            rkns_bytes[2] != 0x4EU ||
            rkns_bytes[3] != 0x53U) {
            return EC_RC_ERR_FORMAT;
        }
    }

    /* Measurement = SHA256(raw_hdr[0..56] || payload_sha256[0..32]). */
    ec_sha256_init(&sha_ctx);
    ec_sha256_update(&sha_ctx, raw_hdr, EC_OPBN_SIGNED_LEN);
    ec_sha256_update(&sha_ctx, digest, 32U);
    ec_sha256_final(&sha_ctx, measurement_out);

    *hdr_out = hdr;
    return EC_RC_OK;
}

int ec_boot_gate_release_ex(ec_core_state_t *state,
                            const ec_hal_t *hal,
                            bool allow_recovery,
                            ec_boot_result_t *result_out)
{
    uint8_t raw_env_a[EC_OPEM_RECORD_SIZE];
    uint8_t raw_env_b[EC_OPEM_RECORD_SIZE];
    ec_opem_record_t env;
    ec_env_source_t env_src = EC_ENV_SOURCE_NONE;
    uint32_t trusted_floor = 0U;
    uint32_t idb_floor = 1U;
    uint32_t effective_floor = 0U;
    ec_opbn_header_t idb_hdr;
    uint8_t idb_measurement[32];
    uint32_t candidates[2];
    bool rolled_back_now = false;
    bool journal_replayed = false;
    int last_err = EC_RC_ERR_NO_VALID_SLOT;
    size_t i;
    int rc = EC_RC_ERR_ARG;

    memset(&env, 0, sizeof(env));
    memset(idb_measurement, 0, sizeof(idb_measurement));

    if (result_out != NULL) {
        memset(result_out, 0, sizeof(*result_out));
        result_out->env_source = EC_ENV_SOURCE_NONE;
    }

    if (state == NULL || hal == NULL ||
        hal->nor_read == NULL ||
        hal->rot_verify_sig == NULL ||
        hal->rot_extend_measurement == NULL ||
        hal->rot_get_monotonic_floor == NULL ||
        hal->rot_set_mux_oe == NULL ||
        hal->mux_set_en_n == NULL ||
        hal->mux_set_sel == NULL ||
        hal->ap_set_npor_released == NULL) {
        if (state != NULL) {
            state->halted_safe = true;
            state->rot_verified = false;
            state->recovery_active = false;
            state->ap_npor_released = false;
            state->watchdog_armed = false;
        }
        if (result_out != NULL) {
            result_out->last_error = EC_RC_ERR_ARG;
        }
        return EC_RC_ERR_ARG;
    }

    state->hal = hal;
    state->boot_generation += 1U;
    if (state->boot_generation == 0U) {
        state->boot_generation = 1U;
    }
    state->idb_verified = false;
    state->rot_verified = false;
    state->recovery_active = false;
    state->halted_safe = false;
    state->watchdog_armed = false;
    state->watchdog_elapsed_ms = 0U;
    state->ap_npor_released = false;
    state->mux.ap_npor_released = false;
    state->mux.npor_before_verify = false;
    memset(state->idb_measurement_sha256, 0, sizeof(state->idb_measurement_sha256));
    memset(state->measurement_sha256, 0, sizeof(state->measurement_sha256));

    /* 1. Strictly hold AP_NPOR=0 before touching U2 RoT mux or U43/U24 NOR. */
    if (hal->ap_set_npor_released(hal->ctx, false) != 0) {
        rc = EC_RC_ERR_IO;
        goto fail_closed;
    }

    /* 2. Switch U2 TROPIC01 TXU0304 mux to EC using strict break-before-make. */
    rc = ec_rot_mux_bbm_switch(&state->mux, hal, false);
    if (rc != EC_RC_OK) {
        goto fail_closed;
    }

    /* 3. Acquire U43 TMUX1574 NOR bus for EC using strict break-before-make. */
    rc = ec_mux_bbm_switch(&state->mux, hal, EC_NOR_MUX_OWNER_EC);
    if (rc != EC_RC_OK) {
        goto fail_closed;
    }

    /* 3b. B01: In deferred mode, require ALL RoT counter, journal, and NOR persistence hooks
     * BEFORE reading floors, reading NOR, or replaying any journal (never fall back to MC1=1!). */
    if (state->defer_rot_commit_to_gate &&
        (hal->rot_get_idb_monotonic_floor == NULL ||
         hal->rot_commit_monotonic_floor == NULL ||
         hal->rot_commit_idb_monotonic_floor == NULL ||
         hal->nv_save_journal == NULL ||
         hal->nv_load_journal == NULL ||
         hal->nv_clear_journal == NULL ||
         hal->nor_erase_sector == NULL ||
         hal->nor_program == NULL)) {
        rc = EC_RC_ERR_BAD_STATE;
        goto fail_closed;
    }

    /* 4. Read authoritative monotonic rollback floors from TROPIC01 (MC0: boot_nor A/B, MC1: boot_idb). */
    if (hal->rot_get_monotonic_floor(hal->ctx, &trusted_floor) != 0) {
        rc = EC_RC_ERR_IO;
        goto fail_closed;
    }
    if (trusted_floor == 0U) {
        rc = EC_RC_ERR_ROLLBACK;
        goto fail_closed;
    }
    state->trusted_monotonic_floor = trusted_floor;

    if (hal->rot_get_idb_monotonic_floor != NULL) {
        if (hal->rot_get_idb_monotonic_floor(hal->ctx, &idb_floor) != 0) {
            rc = EC_RC_ERR_IO;
            goto fail_closed;
        }
        if (idb_floor == 0U) {
            rc = EC_RC_ERR_ROLLBACK;
            goto fail_closed;
        }
    }
    state->trusted_idb_floor = idb_floor;

    /* 5. Read BOTH redundant OPEM records from U24 FIRST (B01: never substitute zeros on read error!). */
    {
        int rc_read_a = hal->nor_read(hal->ctx, EC_NOR_ENV_META_A_OFFSET, raw_env_a, sizeof(raw_env_a));
        int rc_read_b = hal->nor_read(hal->ctx, EC_NOR_ENV_META_B_OFFSET, raw_env_b, sizeof(raw_env_b));
        if (rc_read_a != 0 || rc_read_b != 0) {
            rc = EC_RC_ERR_IO;
            goto fail_closed;
        }
    }

    rc = ec_opem_select_best(raw_env_a, raw_env_b, &env, &env_src);
    if (rc != EC_RC_OK) {
        goto fail_closed;
    }

    /* 5b. Replay OPAJ journal strictly before clearing (deferred hooks enforced at Step 3b). */
    if (hal->nv_load_journal != NULL) {
        uint8_t raw_journal[EC_ACK_JOURNAL_SIZE];
        size_t j_len = 0U;
        int j_rc = hal->nv_load_journal(hal->ctx, raw_journal, sizeof(raw_journal), &j_len);

        if (j_rc < 0) {
            rc = EC_RC_ERR_IO;
            goto fail_closed;
        }
        if (j_rc == 0) {
            ec_ack_journal_t journal;
            ec_opem_record_t j_env;

            if (j_len != EC_ACK_JOURNAL_SIZE ||
                ec_ack_journal_decode(raw_journal, &journal) != EC_RC_OK ||
                ec_opem_decode(journal.opem_raw, &j_env) != EC_RC_OK) {
                rc = EC_RC_ERR_IO;
                goto fail_closed;
            }

            /* Replay target_mc0_floor idempotently to TROPIC01 (keep journal intact on error). */
            if (journal.target_mc0_floor > trusted_floor) {
                if (hal->rot_commit_monotonic_floor == NULL) {
                    rc = EC_RC_ERR_BAD_STATE;
                    goto fail_closed;
                }
                if (hal->rot_commit_monotonic_floor(hal->ctx, journal.target_mc0_floor) != 0) {
                    rc = EC_RC_ERR_IO;
                    goto fail_closed;
                }
                trusted_floor = journal.target_mc0_floor;
                state->trusted_monotonic_floor = trusted_floor;
            }

            /* Replay target_mc1_floor idempotently to TROPIC01 (keep journal intact on error). */
            if (journal.target_mc1_floor > idb_floor) {
                if (hal->rot_commit_idb_monotonic_floor == NULL) {
                    rc = EC_RC_ERR_BAD_STATE;
                    goto fail_closed;
                }
                if (hal->rot_commit_idb_monotonic_floor(hal->ctx, journal.target_mc1_floor) != 0) {
                    rc = EC_RC_ERR_IO;
                    goto fail_closed;
                }
                idb_floor = journal.target_mc1_floor;
                state->trusted_idb_floor = idb_floor;
            }

            /* Reconcile journal.opem_raw to alternate NOR ONLY if strictly newer than NOR best. */
            if (j_env.sequence > env.sequence) {
                if (hal->nor_erase_sector == NULL || hal->nor_program == NULL) {
                    rc = EC_RC_ERR_BAD_STATE;
                    goto fail_closed;
                }
                rc = opem_commit_alt(hal, env_src, &j_env, &env_src);
                if (rc != EC_RC_OK) {
                    goto fail_closed;
                }
                env = j_env;
            }

            /* Clear journal ONLY after MC0, MC1, and NOR reconciliation ALL succeeded. */
            if (hal->nv_clear_journal != NULL) {
                if (hal->nv_clear_journal(hal->ctx) != 0) {
                    rc = EC_RC_ERR_IO;
                    goto fail_closed;
                }
            }
            state->env_dirty = false;
            journal_replayed = true;
        } else if (j_rc != EC_NV_EMPTY) {
            rc = EC_RC_ERR_IO;
            goto fail_closed;
        }
    }

    /* 5c. Warm re-entry without NV journal: flush RAM env_dirty ONLY if strictly newer than NOR best! */
    if (!journal_replayed && state->env_dirty) {
        if (state->env.sequence > env.sequence) {
            ec_env_source_t flushed_src = env_src;
            if (hal->nor_erase_sector == NULL || hal->nor_program == NULL) {
                rc = EC_RC_ERR_BAD_STATE;
                goto fail_closed;
            }
            rc = opem_commit_alt(hal, env_src, &state->env, &flushed_src);
            if (rc != EC_RC_OK) {
                goto fail_closed;
            }
            env = state->env;
            env_src = flushed_src;
        }
        state->env_dirty = false;
    }

    state->env = env;
    state->env_source = env_src;

    /* Authoritative effective_floor = max(trusted_floor, env.min_rollback_counter). */
    effective_floor = (trusted_floor > env.min_rollback_counter)
                          ? trusted_floor
                          : env.min_rollback_counter;

    /* 6. Verify boot_idb (0x00000000, slot_id=0, flags=EC_OPBN_FLAG_IDB) against independent MC1 idb_floor! */
    rc = verify_opbn_region(hal,
                            EC_NOR_BOOT_IDB_OFFSET,
                            EC_NOR_BOOT_IDB_SIZE,
                            0U,
                            EC_OPBN_FLAG_IDB,
                            idb_floor,
                            &idb_hdr,
                            idb_measurement);
    if (rc != EC_RC_OK) {
        goto fail_closed;
    }
    state->idb_verified = true;
    state->idb_rollback_counter = idb_hdr.rollback_counter;
    memcpy(state->idb_measurement_sha256, idb_measurement, 32U);

    /* 7. Pending slot accounting (boot_ok == 0) + durable OPEM commit BEFORE AP_NPOR release. */
    if (env.boot_ok == 0U) {
        ec_opem_record_t next_env = env;
        uint32_t next_seq = 0U;

        rc = opem_next_sequence(env.sequence, &next_seq);
        if (rc != EC_RC_OK) {
            goto fail_closed;
        }
        next_env.sequence = next_seq;

        if (env.tries_remaining == 0U) {
            /* Exhausted tries: immediately revert candidate to last_good_slot, leaving boot_ok=0. */
            next_env.active_slot = env.last_good_slot;
            next_env.boot_ok = 0U;
            rolled_back_now = true;
        } else {
            next_env.tries_remaining = env.tries_remaining - 1U;
        }

        rc = opem_commit_alt(hal, env_src, &next_env, &env_src);
        if (rc != EC_RC_OK) {
            goto fail_closed;
        }
        env = next_env;
        state->env = env;
        state->env_source = env_src;
        state->env_dirty = false;
        if (rolled_back_now) {
            state->rolled_back = true;
        }
    }

    /* 8. Verify candidate boot_nor_{a,b} (flags == 0) against effective_floor. */
    candidates[0] = env.active_slot;
    candidates[1] = 1U - env.active_slot;

    for (i = 0U; i < 2U; ++i) {
        uint32_t slot = candidates[i];
        uint32_t slot_offset = (slot == 0U) ? EC_NOR_BOOT_A_OFFSET : EC_NOR_BOOT_B_OFFSET;
        uint32_t slot_size = (slot == 0U) ? EC_NOR_BOOT_A_SIZE : EC_NOR_BOOT_B_SIZE;
        ec_opbn_header_t hdr;
        uint8_t slot_measurement[32];

        rc = verify_opbn_region(hal,
                                slot_offset,
                                slot_size,
                                slot,
                                EC_OPBN_FLAG_NORMAL,
                                effective_floor,
                                &hdr,
                                slot_measurement);
        if (rc != EC_RC_OK) {
            last_err = rc;
            continue;
        }

        /* Fallback to alternate slot requires real ACK_BOOT_OK (boot_ok = 0) & durable OPEM update. */
        if (i > 0U) {
            ec_opem_record_t fb_env = env;
            uint32_t next_seq = 0U;

            rc = opem_next_sequence(env.sequence, &next_seq);
            if (rc != EC_RC_OK) {
                goto fail_closed;
            }
            fb_env.sequence = next_seq;
            fb_env.active_slot = slot;
            fb_env.boot_ok = 0U;

            rc = opem_commit_alt(hal, env_src, &fb_env, &env_src);
            if (rc != EC_RC_OK) {
                goto fail_closed;
            }
            env = fb_env;
            state->env = env;
            state->env_source = env_src;
            state->env_dirty = false;
        }

        /* 9. Extend TROPIC01 measurement with BOTH boot_idb and selected boot_nor digests. */
        if (hal->rot_extend_measurement(hal->ctx, EC_ROT_MEAS_SLOT_IDB, idb_measurement) != 0) {
            rc = EC_RC_ERR_IO;
            goto fail_closed;
        }
        if (hal->rot_extend_measurement(hal->ctx, slot, slot_measurement) != 0) {
            rc = EC_RC_ERR_IO;
            goto fail_closed;
        }

        /* Guard invariant: AP_NPOR MUST still be LOW prior to mux handoff. */
        if (state->ap_npor_released || state->mux.ap_npor_released) {
            state->mux.npor_before_verify = true;
            rc = EC_RC_ERR_MUX_BBM;
            goto fail_closed;
        }

        /* 10. Break-before-make handoff of U2 RoT mux to AP (PB1/PB2). */
        rc = ec_rot_mux_bbm_switch(&state->mux, hal, true);
        if (rc != EC_RC_OK) {
            goto fail_closed;
        }

        /* 11. Break-before-make handoff of U43 SPI NOR mux to AP (PB3/PB4). */
        rc = ec_mux_bbm_switch(&state->mux, hal, EC_NOR_MUX_OWNER_AP);
        if (rc != EC_RC_OK) {
            goto fail_closed;
        }

        if (state->mux.bbm_violation || state->mux.rot_bbm_violation) {
            rc = EC_RC_ERR_MUX_BBM;
            goto fail_closed;
        }

        /* Commit verified state (NEVER advance min_rollback_counter or trusted_floor before ACK_BOOT_OK!). */
        state->rot_verified = true;
        state->recovery_active = false;
        state->active_rollback_counter = hdr.rollback_counter;
        memcpy(state->measurement_sha256, slot_measurement, 32U);

        /* 12. SOLE caller of ap_set_npor_released(ctx, true) for normal slots. */
        if (hal->ap_set_npor_released(hal->ctx, true) != 0) {
            rc = EC_RC_ERR_IO;
            goto fail_closed;
        }
        state->ap_npor_released = true;
        state->mux.ap_npor_released = true;

        /* 13. Arm 60 s boot-health watchdog whenever slot is pending ACK_BOOT_OK. */
        if (state->env.boot_ok == 0U) {
            state->watchdog_armed = true;
            state->watchdog_elapsed_ms = 0U;
            state->watchdog_timeout_ms = EC_BOOT_WATCHDOG_TIMEOUT_MS;
        }

        if (result_out != NULL) {
            result_out->ok = true;
            result_out->idb_verified = true;
            result_out->selected_slot = slot;
            result_out->rollback_counter = hdr.rollback_counter;
            result_out->trusted_floor = trusted_floor;
            result_out->trusted_idb_floor = idb_floor;
            result_out->fallback_used = (i > 0U);
            result_out->rolled_back = rolled_back_now;
            result_out->recovery_used = false;
            result_out->ap_npor_released = true;
            result_out->bbm_ok = (!state->mux.bbm_violation &&
                                  !state->mux.rot_bbm_violation &&
                                  !state->mux.npor_before_verify);
            result_out->env_source = env_src;
            result_out->env_sequence = env.sequence;
            memcpy(result_out->idb_measurement_sha256, idb_measurement, 32U);
            memcpy(result_out->measurement_sha256, slot_measurement, 32U);
            result_out->last_error = EC_RC_OK;
        }
        return EC_RC_OK;
    }

    /* 8b. Both normal slots failed: HALT SAFE by default; enter verified recovery ONLY when allow_recovery=true. */
    if (allow_recovery) {
        ec_opbn_header_t rec_hdr;
        uint8_t rec_measurement[32];

        /* R3-1: Hold AP_NPOR LOW if AP_EC_I2C target cannot convey EC_BOOT_SLOT_RECOVERY (2) to SPL. */
        if (!state->i2c_target_ready) {
            rc = EC_RC_ERR_BAD_STATE;
            goto fail_closed;
        }

        rc = verify_opbn_region(hal,
                                EC_NOR_RECOVERY_OFFSET,
                                EC_NOR_RECOVERY_SIZE,
                                0U,
                                EC_OPBN_FLAG_RECOVERY,
                                effective_floor,
                                &rec_hdr,
                                rec_measurement);
        if (rc != EC_RC_OK) {
            goto fail_closed;
        }

        if (hal->rot_extend_measurement(hal->ctx, EC_ROT_MEAS_SLOT_IDB, idb_measurement) != 0) {
            rc = EC_RC_ERR_IO;
            goto fail_closed;
        }
        if (hal->rot_extend_measurement(hal->ctx, EC_ROT_MEAS_SLOT_RECOVERY, rec_measurement) != 0) {
            rc = EC_RC_ERR_IO;
            goto fail_closed;
        }

        if (state->ap_npor_released || state->mux.ap_npor_released) {
            state->mux.npor_before_verify = true;
            rc = EC_RC_ERR_MUX_BBM;
            goto fail_closed;
        }

        rc = ec_rot_mux_bbm_switch(&state->mux, hal, true);
        if (rc != EC_RC_OK) {
            goto fail_closed;
        }
        rc = ec_mux_bbm_switch(&state->mux, hal, EC_NOR_MUX_OWNER_AP);
        if (rc != EC_RC_OK) {
            goto fail_closed;
        }
        if (state->mux.bbm_violation || state->mux.rot_bbm_violation) {
            rc = EC_RC_ERR_MUX_BBM;
            goto fail_closed;
        }

        state->rot_verified = true;
        state->recovery_active = true;
        state->active_rollback_counter = rec_hdr.rollback_counter;
        memcpy(state->measurement_sha256, rec_measurement, 32U);

        if (hal->ap_set_npor_released(hal->ctx, true) != 0) {
            rc = EC_RC_ERR_IO;
            goto fail_closed;
        }
        state->ap_npor_released = true;
        state->mux.ap_npor_released = true;

        if (result_out != NULL) {
            result_out->ok = true;
            result_out->idb_verified = true;
            result_out->selected_slot = EC_BOOT_SLOT_RECOVERY;
            result_out->rollback_counter = rec_hdr.rollback_counter;
            result_out->trusted_floor = trusted_floor;
            result_out->trusted_idb_floor = idb_floor;
            result_out->fallback_used = false;
            result_out->rolled_back = rolled_back_now;
            result_out->recovery_used = true;
            result_out->ap_npor_released = true;
            result_out->bbm_ok = (!state->mux.bbm_violation &&
                                  !state->mux.rot_bbm_violation &&
                                  !state->mux.npor_before_verify);
            result_out->env_source = env_src;
            result_out->env_sequence = env.sequence;
            memcpy(result_out->idb_measurement_sha256, idb_measurement, 32U);
            memcpy(result_out->measurement_sha256, rec_measurement, 32U);
            result_out->last_error = EC_RC_OK;
        }
        return EC_RC_OK;
    }

    rc = last_err;

fail_closed:
    (void)hal->ap_set_npor_released(hal->ctx, false);
    (void)ec_mux_set_isolated(&state->mux, hal);
    (void)ec_rot_mux_isolate(&state->mux, hal);
    state->ap_npor_released = false;
    state->mux.ap_npor_released = false;
    state->rot_verified = false;
    state->recovery_active = false;
    state->watchdog_armed = false;
    state->halted_safe = true;

    if (result_out != NULL) {
        result_out->ok = false;
        result_out->idb_verified = state->idb_verified;
        result_out->trusted_floor = trusted_floor;
        result_out->trusted_idb_floor = idb_floor;
        result_out->recovery_used = false;
        result_out->ap_npor_released = false;
        result_out->bbm_ok = (!state->mux.bbm_violation &&
                              !state->mux.rot_bbm_violation &&
                              !state->mux.npor_before_verify);
        result_out->env_source = env_src;
        result_out->env_sequence = env.sequence;
        result_out->last_error = rc;
    }
    return rc;
}

int ec_boot_gate_release(ec_core_state_t *state,
                         const ec_hal_t *hal,
                         ec_boot_result_t *result_out)
{
    return ec_boot_gate_release_ex(state, hal, false, result_out);
}

int ec_boot_verify_and_release(ec_core_state_t *state,
                               const ec_hal_t *hal,
                               ec_boot_result_t *result_out)
{
    return ec_boot_gate_release_ex(state, hal, false, result_out);
}

int ec_boot_ack_ok(ec_core_state_t *state)
{
    uint32_t next_seq = 0U;
    uint32_t new_floor;
    uint32_t new_idb_floor;
    ec_opem_record_t ack_env;
    uint8_t raw_ack[EC_OPEM_RECORD_SIZE];
    ec_ack_journal_t journal;
    uint8_t raw_journal[EC_ACK_JOURNAL_SIZE];
    bool floors_settled;
    int rc;

    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    if (!state->rot_verified || !state->ap_npor_released ||
        state->halted_safe || state->recovery_active) {
        return EC_RC_ERR_BAD_STATE;
    }

    /* D1-R3: Only treat ACK as idempotent when boot_ok == 1 AND this exact boot identity
     * was already ACKed AND (in synchronous mode) both MC0 and MC1 floors are already settled.
     * An idb-only upgrade on a healthy slot (idb_rollback_counter > trusted_idb_floor) is NOT skipped! */
    floors_settled = state->defer_rot_commit_to_gate ||
                     (state->active_rollback_counter <= state->trusted_monotonic_floor &&
                      state->idb_rollback_counter <= state->trusted_idb_floor);
    if (state->env.boot_ok == 1U &&
        state->last_acked_generation == state->boot_generation &&
        state->last_acked_slot == state->env.active_slot &&
        state->last_acked_rollback_counter == state->active_rollback_counter &&
        state->last_acked_idb_counter == state->idb_rollback_counter &&
        floors_settled) {
        state->watchdog_armed = false;
        state->watchdog_elapsed_ms = 0U;
        return EC_RC_OK;
    }

    if (state->hal == NULL) {
        return EC_RC_ERR_BAD_STATE;
    }

    rc = opem_next_sequence(state->env.sequence, &next_seq);
    if (rc != EC_RC_OK) {
        return rc;
    }

    new_floor = state->trusted_monotonic_floor;
    if (state->env.min_rollback_counter > new_floor) {
        new_floor = state->env.min_rollback_counter;
    }
    if (state->active_rollback_counter > new_floor) {
        new_floor = state->active_rollback_counter;
    }
    if (new_floor == 0U) {
        new_floor = 1U;
    }

    new_idb_floor = state->trusted_idb_floor;
    if (state->idb_rollback_counter > new_idb_floor) {
        new_idb_floor = state->idb_rollback_counter;
    }
    if (new_idb_floor == 0U) {
        new_idb_floor = 1U;
    }

    ack_env = state->env;
    ack_env.min_rollback_counter = new_floor;
    ack_env.boot_ok = 1U;
    ack_env.last_good_slot = state->env.active_slot;
    ack_env.tries_remaining = EC_OPEM_MAX_TRIES;
    ack_env.sequence = next_seq;
    ec_opem_encode(&ack_env, raw_ack);

    memset(&journal, 0, sizeof(journal));
    journal.magic = EC_ACK_JOURNAL_MAGIC;
    journal.version = EC_ACK_JOURNAL_VERSION;
    memcpy(journal.opem_raw, raw_ack, EC_OPEM_RECORD_SIZE);
    journal.target_mc0_floor = new_floor;
    journal.target_mc1_floor = new_idb_floor;
    journal.acked_slot = state->env.active_slot;
    journal.acked_boot_seq = state->env.sequence;
    journal.acked_idb_counter = (state->idb_rollback_counter > 0U)
                                    ? state->idb_rollback_counter
                                    : 1U;
    ec_ack_journal_encode(&journal, raw_journal);

    if (state->defer_rot_commit_to_gate) {
        /* ISR-safe deferred mode (Zephyr): persist 2-phase OPAJ journal FIRST, NEVER touch U2 RoT or U24 NOR! */
        if (state->hal->nv_save_journal == NULL ||
            state->hal->nv_load_journal == NULL ||
            state->hal->nv_clear_journal == NULL) {
            return EC_RC_ERR_BAD_STATE;
        }
        if (state->hal->nv_save_journal(state->hal->ctx, raw_journal, sizeof(raw_journal)) != 0) {
            return EC_RC_ERR_IO;
        }
        state->env = ack_env;
        state->watchdog_armed = false;
        state->watchdog_elapsed_ms = 0U;
        state->env_dirty = true;
        state->last_acked_generation = state->boot_generation;
        state->last_acked_slot = state->env.active_slot;
        state->last_acked_rollback_counter = state->active_rollback_counter;
        state->last_acked_idb_counter = state->idb_rollback_counter;
        return EC_RC_OK;
    }

    /* Synchronous host mode: require RoT commit hook, persist OPAJ journal FIRST before advancing floors. */
    if (state->hal->rot_commit_monotonic_floor == NULL) {
        return EC_RC_ERR_BAD_STATE;
    }
    if (state->hal->nv_save_journal != NULL) {
        if (state->hal->nv_save_journal(state->hal->ctx, raw_journal, sizeof(raw_journal)) != 0) {
            return EC_RC_ERR_IO;
        }
    }

    /* Advance MC0 then MC1; on any failure return EC_RC_ERR_IO leaving OPAJ journal intact for next-gate replay. */
    if (state->hal->rot_commit_monotonic_floor(state->hal->ctx, new_floor) != 0) {
        return EC_RC_ERR_IO;
    }
    if (state->hal->rot_commit_idb_monotonic_floor != NULL &&
        state->hal->rot_commit_idb_monotonic_floor(state->hal->ctx, new_idb_floor) != 0) {
        return EC_RC_ERR_IO;
    }

    state->trusted_monotonic_floor = new_floor;
    state->trusted_idb_floor = new_idb_floor;
    state->env = ack_env;
    state->watchdog_armed = false;
    state->watchdog_elapsed_ms = 0U;
    state->env_dirty = true;
    state->last_acked_generation = state->boot_generation;
    state->last_acked_slot = state->env.active_slot;
    state->last_acked_rollback_counter = state->active_rollback_counter;
    state->last_acked_idb_counter = state->idb_rollback_counter;

    return EC_RC_OK;
}

int ec_boot_flush_env(ec_core_state_t *state)
{
    ec_env_source_t new_src;
    int rc;

    if (state == NULL || state->hal == NULL) {
        return EC_RC_ERR_ARG;
    }
    if (!state->env_dirty) {
        return EC_RC_OK;
    }
    /* Refuse to touch U24 while AP is released or owns U43. */
    if (state->ap_npor_released ||
        state->mux.en_n ||
        state->mux.sel != EC_NOR_MUX_OWNER_EC) {
        return EC_RC_ERR_BAD_STATE;
    }

    new_src = state->env_source;
    rc = opem_commit_alt(state->hal, state->env_source, &state->env, &new_src);
    if (rc != EC_RC_OK) {
        return rc;
    }
    state->env_source = new_src;
    state->env_dirty = false;
    return EC_RC_OK;
}

int ec_watchdog_tick(ec_core_state_t *state, uint32_t delta_ms)
{
    uint32_t timeout;

    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }
    if (!state->watchdog_armed || state->env.boot_ok != 0U || state->halted_safe) {
        return EC_RC_OK;
    }

    timeout = (state->watchdog_timeout_ms > 0U)
                  ? state->watchdog_timeout_ms
                  : EC_BOOT_WATCHDOG_TIMEOUT_MS;

    if (UINT32_MAX - state->watchdog_elapsed_ms < delta_ms) {
        state->watchdog_elapsed_ms = UINT32_MAX;
    } else {
        state->watchdog_elapsed_ms += delta_ms;
    }

    while (state->watchdog_armed && !state->halted_safe && state->watchdog_elapsed_ms >= timeout) {
        uint32_t leftover = state->watchdog_elapsed_ms - timeout;
        int rc;

        state->reset_count += 1U;

        /* ALWAYS hold AP_NPOR=0 and invalidate prior verification before re-entering boot gate. */
        if (state->hal != NULL && state->hal->ap_set_npor_released != NULL) {
            (void)state->hal->ap_set_npor_released(state->hal->ctx, false);
        }
        state->ap_npor_released = false;
        state->mux.ap_npor_released = false;
        state->rot_verified = false;
        state->watchdog_elapsed_ms = 0U;

        rc = ec_boot_gate_release(state, state->hal, NULL);
        if (rc != EC_RC_OK) {
            return rc;
        }

        if (state->watchdog_armed) {
            state->watchdog_elapsed_ms = leftover;
        }
    }

    return EC_RC_OK;
}

int ec_run_aux_init_and_boot_gate(ec_core_state_t *state,
                                  const ec_hal_t *hal,
                                  const ec_aux_init_ops_t *ops,
                                  bool allow_recovery,
                                  ec_boot_result_t *br)
{
    uint8_t sw_mask = 0U;
    bool btn_pwr = false;
    bool btn_vol = false;
    bool ri_high = false;
    int rc;

    if (state == NULL) {
        return EC_RC_ERR_ARG;
    }

    /* 1. ec_i2c1 + TIMINGR validation (non-fatal; withhold hold telemetry on error). */
    if (ops != NULL && ops->i2c1_init_and_validate != NULL) {
        if (ops->i2c1_init_and_validate(ops->ctx, state) != 0) {
            state->ec_i2c1_sda_hold_ns = 0U;
        }
    } else {
        state->ec_i2c1_sda_hold_ns = 0U;
    }

    /* 2. Input GPIOs + unique EXTI IRQs + initial sample (non-fatal; withhold switch state on any error). */
    state->input_irq_ok = (ops != NULL &&
                           ops->input_irq_init != NULL &&
                           ops->input_irq_init(ops->ctx) == 0);
    if (ops != NULL && ops->input_sample != NULL) {
        rc = ops->input_sample(ops->ctx, &sw_mask, &btn_pwr, &btn_vol, &ri_high);
        state->input_sample_ok = (rc == 0);
    } else {
        state->input_sample_ok = false;
    }
    if (!state->input_sample_ok) {
        ec_wake_init(&state->wake, 0U);
    } else {
        ec_wake_init(&state->wake, sw_mask);
        state->wake.btn_power_pressed = (uint8_t)(btn_pwr ? 1U : 0U);
        state->wake.btn_volume_pressed = (uint8_t)(btn_vol ? 1U : 0U);
    }
    state->switch_mask_valid = (state->input_irq_ok && state->input_sample_ok);

    /* 3. AP_EC_I2C target registration (non-fatal for normal boot; required for explicit recovery handoff). */
    state->i2c_target_ready = (ops != NULL &&
                               ops->i2c2_target_register != NULL &&
                               ops->i2c2_target_register(ops->ctx) == 0);

    /* 4. Unconditionally invoke the boot gate. */
    if (ops != NULL && ops->run_boot_gate != NULL) {
        return ops->run_boot_gate(ops->ctx, state, hal, allow_recovery, br);
    }
    return ec_boot_gate_release_ex(state, hal, allow_recovery, br);
}

int ec_spl_resolve_boot_target(ec_core_state_t *state,
                               const uint8_t raw_env_a[EC_OPEM_RECORD_SIZE],
                               const uint8_t raw_env_b[EC_OPEM_RECORD_SIZE],
                               uint32_t *nor_offset_out,
                               uint32_t *slot_out)
{
    uint8_t resp[EC_PROTO_MAX_RESP_LEN];
    size_t resp_len = 0U;
    ec_opem_record_t env;
    ec_env_source_t src = EC_ENV_SOURCE_NONE;
    int rc;

    if (nor_offset_out == NULL || slot_out == NULL) {
        return EC_RC_ERR_ARG;
    }
    *nor_offset_out = 0U;
    *slot_out = 0U;

    /* R3-1: Recovery is selected ONLY when EC GET_BOOT_STATUS (0x04) explicitly signals it. */
    if (state != NULL &&
        ec_protocol_handle_cmd(state,
                               EC_OP_GET_BOOT_STATUS,
                               NULL,
                               0U,
                               resp,
                               sizeof(resp),
                               &resp_len) == EC_STATUS_OK &&
        resp_len == EC_RESP_LEN_BOOT_STATUS &&
        resp[0] == EC_BOOT_SLOT_RECOVERY &&
        (resp[15] & EC_BOOT_STATUS_FLAG_RECOVERY) != 0U) {
        *nor_offset_out = EC_NOR_RECOVERY_OFFSET;
        *slot_out = EC_BOOT_SLOT_RECOVERY;
        return EC_RC_OK;
    }

    if (raw_env_a == NULL || raw_env_b == NULL) {
        return EC_RC_ERR_ARG;
    }

    /* Normal boot: SPL follows strictly the highest-sequence valid OPEM active_slot (no autonomous fallback). */
    rc = ec_opem_select_best(raw_env_a, raw_env_b, &env, &src);
    if (rc != EC_RC_OK) {
        return rc;
    }
    *slot_out = env.active_slot;
    *nor_offset_out = (env.active_slot == 0U) ? EC_NOR_BOOT_A_OFFSET : EC_NOR_BOOT_B_OFFSET;
    return EC_RC_OK;
}
