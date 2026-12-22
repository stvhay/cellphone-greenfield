/*
 * Copyright (c) 2026 cellphone-greenfield contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * STM32U575 I2C_TIMINGR calculator and validator enforcing TI INA232 U30 (0x4a)
 * >= 100 ns t_HD;DAT SDA hold time (ADR 0008 §3 #4, Rev B invariant).
 */

#include <string.h>

#include "ec_core.h"

/* RM0456 I2C_TIMINGR bitfields */
#define TIMINGR_PRESC_SHIFT     28U
#define TIMINGR_SCLDEL_SHIFT    20U
#define TIMINGR_SDADEL_SHIFT    16U
#define TIMINGR_SCLH_SHIFT      8U
#define TIMINGR_SCLL_SHIFT      0U

#define PS_PER_SEC              1000000000000ULL
#define PS_PER_NS               1000ULL

/* I2C specification ceilings & floors (Standard 100 kHz / Fast 400 kHz). */
static void bus_spec_limits(uint32_t bus_freq_hz,
                            uint32_t *min_low_ns,
                            uint32_t *min_high_ns,
                            uint32_t *min_su_ns,
                            uint32_t *max_hd_ns)
{
    if (bus_freq_hz <= 100000U) {
        *min_low_ns = 4700U;
        *min_high_ns = 4000U;
        *min_su_ns = 250U;
        *max_hd_ns = 3450U;
    } else {
        *min_low_ns = 1300U;
        *min_high_ns = 600U;
        *min_su_ns = 100U;
        *max_hd_ns = 900U;
    }
}

static uint32_t pack_timingr(uint8_t presc,
                             uint8_t scldel,
                             uint8_t sdadel,
                             uint8_t sclh,
                             uint8_t scll)
{
    return ((uint32_t)presc << TIMINGR_PRESC_SHIFT) |
           ((uint32_t)scldel << TIMINGR_SCLDEL_SHIFT) |
           ((uint32_t)sdadel << TIMINGR_SDADEL_SHIFT) |
           ((uint32_t)sclh << TIMINGR_SCLH_SHIFT) |
           ((uint32_t)scll << TIMINGR_SCLL_SHIFT);
}

static uint64_t div_ceil_u64(uint64_t num, uint64_t den)
{
    return (num + den - 1ULL) / den;
}

uint32_t ec_i2c1_select_clock_hz(bool has_domain_clock,
                                 int domain_rc,
                                 uint32_t domain_hz,
                                 int pclk_rc,
                                 uint32_t pclk_hz)
{
    /* Match Zephyr v4.2.0 drivers/i2c/i2c_ll_stm32.c: when a domain clock is configured,
     * never fall back to the bus clock (PCLK) on failed or zero domain lookup. */
    if (has_domain_clock) {
        return (domain_rc == 0 && domain_hz > 0U) ? domain_hz : 0U;
    }
    return (pclk_rc == 0 && pclk_hz > 0U) ? pclk_hz : 0U;
}

int ec_i2c_validate_timingr(uint32_t pclk_hz,
                            uint32_t bus_freq_hz,
                            uint32_t timingr,
                            uint32_t min_hd_dat_ns,
                            ec_i2c_timing_result_t *out)
{
    uint8_t presc = (uint8_t)((timingr >> TIMINGR_PRESC_SHIFT) & 0x0FU);
    uint8_t scldel = (uint8_t)((timingr >> TIMINGR_SCLDEL_SHIFT) & 0x0FU);
    uint8_t sdadel = (uint8_t)((timingr >> TIMINGR_SDADEL_SHIFT) & 0x0FU);
    uint8_t sclh = (uint8_t)((timingr >> TIMINGR_SCLH_SHIFT) & 0xFFU);
    uint8_t scll = (uint8_t)((timingr >> TIMINGR_SCLL_SHIFT) & 0xFFU);
    uint64_t t_presc_ps;
    uint64_t t_hd_ps;
    uint64_t t_su_ps;
    uint64_t t_low_ps;
    uint64_t t_high_ps;
    uint64_t t_period_ps;
    uint32_t min_low_ns, min_high_ns, min_su_ns, max_hd_ns;

    if (pclk_hz == 0U || bus_freq_hz == 0U || bus_freq_hz > 1000000U) {
        return EC_RC_ERR_ARG;
    }

    /* Conservative lower bound: zero analog/digital filter delay assumed. */
    t_presc_ps = ((uint64_t)(presc + 1U) * PS_PER_SEC) / (uint64_t)pclk_hz;
    t_hd_ps = (uint64_t)sdadel * t_presc_ps;
    t_su_ps = (uint64_t)(scldel + 1U) * t_presc_ps;
    t_low_ps = (uint64_t)(scll + 1U) * t_presc_ps;
    t_high_ps = (uint64_t)(sclh + 1U) * t_presc_ps;
    t_period_ps = t_low_ps + t_high_ps;

    if (out != NULL) {
        memset(out, 0, sizeof(*out));
        out->timingr = timingr;
        out->presc = presc;
        out->scldel = scldel;
        out->sdadel = sdadel;
        out->sclh = sclh;
        out->scll = scll;
        out->t_presc_ns = (uint32_t)(t_presc_ps / PS_PER_NS);
        out->t_hd_dat_ns = (uint32_t)(t_hd_ps / PS_PER_NS);
        out->t_su_dat_ns = (uint32_t)(t_su_ps / PS_PER_NS);
        out->t_low_ns = (uint32_t)(t_low_ps / PS_PER_NS);
        out->t_high_ns = (uint32_t)(t_high_ps / PS_PER_NS);
        out->actual_bus_hz = (t_period_ps > 0ULL) ? (uint32_t)(PS_PER_SEC / t_period_ps) : 0U;
    }

    /* Check mandatory minimum SDA hold time (e.g., TI INA232 >= 100 ns). */
    if (t_hd_ps < (uint64_t)min_hd_dat_ns * PS_PER_NS) {
        return EC_RC_ERR_I2C_HOLD;
    }

    bus_spec_limits(bus_freq_hz, &min_low_ns, &min_high_ns, &min_su_ns, &max_hd_ns);

    if (t_hd_ps > (uint64_t)max_hd_ns * PS_PER_NS ||
        t_su_ps < (uint64_t)min_su_ns * PS_PER_NS ||
        t_low_ps < (uint64_t)min_low_ns * PS_PER_NS ||
        t_high_ps < (uint64_t)min_high_ns * PS_PER_NS) {
        return EC_RC_ERR_I2C_RANGE;
    }

    /* Ensure actual SCL frequency does not exceed requested bus rate by > 2%. */
    if (t_period_ps == 0ULL ||
        (PS_PER_SEC / t_period_ps) > ((uint64_t)bus_freq_hz * 102ULL) / 100ULL) {
        return EC_RC_ERR_I2C_RANGE;
    }

    return EC_RC_OK;
}

int ec_i2c_calc_timingr(const ec_i2c_timing_params_t *params,
                        ec_i2c_timing_result_t *out)
{
    uint32_t min_low_ns, min_high_ns, min_su_ns, max_hd_ns;
    uint32_t desired_hd_ns;
    uint64_t target_period_ps;
    uint8_t presc;
    bool found = false;
    ec_i2c_timing_result_t best;
    uint64_t best_freq_err = UINT64_MAX;

    if (params == NULL || out == NULL ||
        params->pclk_hz == 0U || params->bus_freq_hz == 0U ||
        params->bus_freq_hz > 1000000U) {
        return EC_RC_ERR_ARG;
    }

    bus_spec_limits(params->bus_freq_hz, &min_low_ns, &min_high_ns, &min_su_ns, &max_hd_ns);
    desired_hd_ns = (params->target_hd_dat_ns > params->min_hd_dat_ns)
                        ? params->target_hd_dat_ns
                        : params->min_hd_dat_ns;

    if (desired_hd_ns > max_hd_ns) {
        return EC_RC_ERR_I2C_RANGE;
    }

    target_period_ps = PS_PER_SEC / (uint64_t)params->bus_freq_hz;
    memset(&best, 0, sizeof(best));

    for (presc = 0U; presc <= 15U; ++presc) {
        uint64_t t_presc_ps = ((uint64_t)(presc + 1U) * PS_PER_SEC) / (uint64_t)params->pclk_hz;
        uint64_t sdadel_u64;
        uint64_t scldel_u64;
        uint64_t total_ticks;
        uint64_t scll_ticks;
        uint64_t sclh_ticks;
        uint32_t cand_timingr;
        ec_i2c_timing_result_t cand;
        uint64_t freq_err;

        if (t_presc_ps == 0ULL) {
            continue;
        }

        sdadel_u64 = div_ceil_u64((uint64_t)desired_hd_ns * PS_PER_NS, t_presc_ps);
        if (sdadel_u64 > 15ULL) {
            continue;
        }
        /* Reject if rounded-up SDADEL exceeds bus maximum t_HD;DAT/t_VD;DAT. */
        if (sdadel_u64 * t_presc_ps > (uint64_t)max_hd_ns * PS_PER_NS) {
            continue;
        }

        /* Target >= max(min_su_ns, 250 ns) setup time for clean rising-edge margin. */
        scldel_u64 = div_ceil_u64((uint64_t)((min_su_ns > 250U) ? min_su_ns : 250U) * PS_PER_NS,
                                  t_presc_ps);
        if (scldel_u64 == 0ULL) {
            scldel_u64 = 1ULL;
        }
        if (scldel_u64 > 16ULL) {
            continue;
        }

        total_ticks = div_ceil_u64(target_period_ps, t_presc_ps);
        /* Choose ~58% low / ~42% high split (matches I2C FM 1.3us / 0.6us ratio). */
        scll_ticks = div_ceil_u64(total_ticks * 58ULL, 100ULL);
        if (scll_ticks * t_presc_ps < (uint64_t)min_low_ns * PS_PER_NS) {
            scll_ticks = div_ceil_u64((uint64_t)min_low_ns * PS_PER_NS, t_presc_ps);
        }
        if (scll_ticks == 0ULL || scll_ticks > 256ULL) {
            continue;
        }

        sclh_ticks = (total_ticks > scll_ticks) ? (total_ticks - scll_ticks) : 1ULL;
        if (sclh_ticks * t_presc_ps < (uint64_t)min_high_ns * PS_PER_NS) {
            sclh_ticks = div_ceil_u64((uint64_t)min_high_ns * PS_PER_NS, t_presc_ps);
        }
        if (sclh_ticks == 0ULL || sclh_ticks > 256ULL) {
            continue;
        }

        cand_timingr = pack_timingr(presc,
                                    (uint8_t)(scldel_u64 - 1ULL),
                                    (uint8_t)sdadel_u64,
                                    (uint8_t)(sclh_ticks - 1ULL),
                                    (uint8_t)(scll_ticks - 1ULL));

        if (ec_i2c_validate_timingr(params->pclk_hz,
                                    params->bus_freq_hz,
                                    cand_timingr,
                                    params->min_hd_dat_ns,
                                    &cand) != EC_RC_OK) {
            continue;
        }

        freq_err = (cand.actual_bus_hz > params->bus_freq_hz)
                       ? (uint64_t)(cand.actual_bus_hz - params->bus_freq_hz)
                       : (uint64_t)(params->bus_freq_hz - cand.actual_bus_hz);
        if (!found || freq_err < best_freq_err) {
            best = cand;
            best_freq_err = freq_err;
            found = true;
        }
    }

    if (!found) {
        return EC_RC_ERR_I2C_HOLD;
    }

    *out = best;
    return EC_RC_OK;
}

int ec_i2c1_configure_and_verify(ec_core_state_t *state,
                                 const ec_hal_t *hal,
                                 uint32_t pclk_hz,
                                 uint32_t bus_freq_hz,
                                 ec_i2c_timing_result_t *out)
{
    ec_i2c_timing_params_t params;
    ec_i2c_timing_result_t tr;
    int rc;

    if (state == NULL || hal == NULL || hal->i2c1_apply_and_verify_timingr == NULL) {
        if (state != NULL) {
            state->ec_i2c1_sda_hold_ns = 0U;
        }
        return EC_RC_ERR_ARG;
    }

    /* Withhold success telemetry until hardware readback passes validation. */
    state->ec_i2c1_sda_hold_ns = 0U;

    params.pclk_hz = pclk_hz;
    params.bus_freq_hz = bus_freq_hz;
    params.min_hd_dat_ns = EC_I2C1_MIN_SDA_HOLD_NS;
    params.target_hd_dat_ns = EC_I2C1_TARGET_SDA_HOLD_NS;

    rc = ec_i2c_calc_timingr(&params, &tr);
    if (rc != EC_RC_OK) {
        return rc;
    }

    if (hal->i2c1_apply_and_verify_timingr(hal->ctx, tr.timingr, pclk_hz) != 0) {
        state->ec_i2c1_sda_hold_ns = 0U;
        return EC_RC_ERR_I2C_HOLD;
    }

    state->ec_i2c1_sda_hold_ns = tr.t_hd_dat_ns;
    if (out != NULL) {
        *out = tr;
    }
    return EC_RC_OK;
}

int ec_i2c1_revalidate_timing(ec_core_state_t *state,
                              const ec_hal_t *hal,
                              uint32_t pclk_hz,
                              uint32_t bus_freq_hz,
                              ec_i2c_timing_result_t *out)
{
    ec_i2c_timing_params_t params;
    ec_i2c_timing_result_t expected;
    ec_i2c_timing_result_t live_res;
    uint32_t live_timingr = 0U;
    int rc;

    if (state != NULL) {
        /* Always invalidate stale hold telemetry before revalidation. */
        state->ec_i2c1_sda_hold_ns = 0U;
    }
    if (state == NULL || hal == NULL || pclk_hz == 0U || bus_freq_hz == 0U) {
        return EC_RC_ERR_ARG;
    }

    params.pclk_hz = pclk_hz;
    params.bus_freq_hz = bus_freq_hz;
    params.min_hd_dat_ns = EC_I2C1_MIN_SDA_HOLD_NS;
    params.target_hd_dat_ns = EC_I2C1_TARGET_SDA_HOLD_NS;

    rc = ec_i2c_calc_timingr(&params, &expected);
    if (rc != EC_RC_OK) {
        return rc;
    }

    if (hal->i2c1_read_timingr != NULL) {
        if (hal->i2c1_read_timingr(hal->ctx, &live_timingr) != 0) {
            return EC_RC_ERR_IO;
        }
        if (live_timingr == expected.timingr &&
            ec_i2c_validate_timingr(pclk_hz,
                                    bus_freq_hz,
                                    live_timingr,
                                    EC_I2C1_MIN_SDA_HOLD_NS,
                                    &live_res) == EC_RC_OK) {
            state->ec_i2c1_sda_hold_ns = live_res.t_hd_dat_ns;
            if (out != NULL) {
                *out = live_res;
            }
            return EC_RC_OK;
        }
        /* Live TIMINGR drifted, was overwritten, or clock changed:
         * reapply & verify if writer hook is present; otherwise audit read-only and reject if invalid. */
        if (hal->i2c1_apply_and_verify_timingr == NULL) {
            rc = ec_i2c_validate_timingr(pclk_hz,
                                         bus_freq_hz,
                                         live_timingr,
                                         EC_I2C1_MIN_SDA_HOLD_NS,
                                         &live_res);
            if (rc != EC_RC_OK) {
                return rc;
            }
            state->ec_i2c1_sda_hold_ns = live_res.t_hd_dat_ns;
            if (out != NULL) {
                *out = live_res;
            }
            return EC_RC_OK;
        }
    }

    return ec_i2c1_configure_and_verify(state, hal, pclk_hz, bus_freq_hz, out);
}
