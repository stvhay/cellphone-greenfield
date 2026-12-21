#!/usr/bin/env python3
"""Export sanitized Phase 4a PartRecord snapshots into designs/phase4a-carrier/parts/.

Reads:
  - 3 existing sanitized DigiKey v4 snapshots from examples/phase0-sourcing/
  - 6 offline JLCPCB/LCSC parts read-only via electronics-part-finder (epf)

This script is an opt-in refresh helper (never invoked in CI). All generated
JSON files are validated against schemas/part-record.schema.json before writing.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
PHASE0_DIR = REPO_ROOT / "examples" / "phase0-sourcing"
OUT_DIR = REPO_ROOT / "designs" / "phase4a-carrier" / "parts"
EPF_BIN = Path("/Users/hays/Projects/electronics-part-finder/.venv/bin/epf")
SCHEMA_PATH = REPO_ROOT / "schemas" / "part-record.schema.json"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402

# Existing sanitized DigiKey v4 snapshots from Phase 0 shootout.
PHASE0_COPIES: list[tuple[str, str]] = [
    ("mikroe-6559-tropic01.part-record.json", "mikroe-6559.part-record.json"),
    ("quectel-eg25g.part-record.json", "eg25ggb-minipcie.part-record.json"),
    ("st-stm32u575rit6.part-record.json", "stm32u575rit6.part-record.json"),
]

# Offline JLCPCB/LCSC parts to fetch read-only from epf.
JLCPCB_PARTS: list[dict[str, Any]] = [
    {
        "mpn": "RK3588S",
        "filename": "rk3588s.part-record.json",
        "manufacturer_override": "Rockchip",
        "category": "Application Processors / SoCs",
        "mounting": "bga",
        "pin_count": 1253,
        "alternates": [
            {
                "mpn": "RK3588S2",
                "manufacturer": "Rockchip",
                "verified": False,
                "notes": "JLCPCB C55160500 (157 pcs in offline mirror); verify exact pin-for-pin compatibility in Slice 4a-2 before substitution.",
            }
        ],
    },
    {
        "mpn": "RK806S-5",
        "filename": "rk806s-5.part-record.json",
        "manufacturer_override": "Rockchip",
        "category": "Power Management ICs (PMIC)",
        "mounting": "qfn",
        "pin_count": 68,
        "alternates": [
            {
                "mpn": "RK806M-2",
                "manufacturer": "Rockchip",
                "verified": False,
                "notes": "JLCPCB offline mirror shows 108 pcs QFN-68(7x7); confirm rail variant defaults against RK3588S power tree in Slice 4a-2.",
            }
        ],
    },
    {
        "mpn": "FUSB302BMPX",
        "filename": "fusb302bmpx.part-record.json",
        "manufacturer_override": "onsemi",
        "category": "USB-C PD Controllers",
        "mounting": "qfn",
        "pin_count": 14,
        "alternates": [],
    },
    {
        "mpn": "BQ25792RQMR",
        "filename": "bq25792rqmr.part-record.json",
        "manufacturer_override": "Texas Instruments",
        "category": "Battery Management / Chargers",
        "mounting": "qfn",
        "pin_count": 29,
        "alternates": [],
    },
    {
        "mpn": "ES8316",
        "filename": "es8316.part-record.json",
        "manufacturer_override": "Everest Semiconductor",
        "category": "Audio Codecs",
        "mounting": "qfn",
        "pin_count": 32,
        "alternates": [],
    },
    {
        "mpn": "TPD4E05U06DQAR",
        "filename": "tpd4e05u06dqar.part-record.json",
        "manufacturer_override": "Texas Instruments",
        "category": "ESD / TVS Protection",
        "mounting": "smd",
        "pin_count": 10,
        "alternates": [],
    },
]

_ALLOWED_LIFECYCLES = {"active", "nrnd", "ltb", "eol", "obsolete", "preview", "unknown"}


def canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def normalize_utc_whole_seconds(raw_ts: str) -> str:
    text = raw_ts.strip()
    if text.endswith("Z"):
        text = text[:-1]
    if "." in text:
        text = text.split(".", 1)[0]
    if len(text) == 19 and text[10] == "T":
        return f"{text}Z"
    raise ValueError(f"unexpected timestamp format: {raw_ts!r}")


def fetch_epf_jlcpcb_part(mpn: str) -> dict[str, Any]:
    proc = subprocess.run(
        [str(EPF_BIN), "part", "get", mpn, "--source", "jlcpcb", "--json"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"epf part get {mpn} failed ({proc.returncode}): {proc.stderr.strip()}")
    payload = json.loads(proc.stdout)
    if not payload.get("ok") or not isinstance(payload.get("data"), dict):
        raise RuntimeError(f"unexpected epf payload for {mpn}: {proc.stdout[:400]}")
    return payload["data"]


def convert_epf_to_part_record(data: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    part = data["part"]
    offers_in = data.get("offers") or []
    if not offers_in:
        raise RuntimeError(f"no offers returned for {spec['mpn']}")

    lifecycle_raw = str(part.get("lifecycle_status") or "unknown").strip().lower()
    lifecycle = lifecycle_raw if lifecycle_raw in _ALLOWED_LIFECYCLES else "unknown"

    manufacturer_raw = str(part.get("manufacturer_display") or "").strip()
    manufacturer = spec["manufacturer_override"] if (
        not manufacturer_raw or manufacturer_raw.lower() == "everest semi everest semiconductor"
    ) else manufacturer_raw

    pkg_name = str(part.get("package_code") or "Unspecified").strip()
    package: dict[str, Any] = {
        "name": pkg_name,
        "mounting": spec["mounting"],
    }
    if spec.get("pin_count") is not None:
        package["pin_count"] = int(spec["pin_count"])

    offers_out: list[dict[str, Any]] = []
    fetched_at_candidates: list[str] = []
    for offer in offers_in:
        fetched_raw = str(offer.get("fetched_at") or part.get("updated_at") or "").strip()
        if fetched_raw:
            fetched_at_candidates.append(normalize_utc_whole_seconds(fetched_raw))
        price_breaks = []
        for pb in offer.get("price_breaks") or []:
            qty = int(pb["qty"])
            unit_price = float(pb["unit_price"])
            if qty >= 1 and unit_price >= 0.0:
                price_breaks.append({"qty": qty, "unit_price_usd": unit_price})
        if not price_breaks:
            raise RuntimeError(f"offer {offer.get('distributor_sku')} has no valid price breaks")
        lead_weeks = offer.get("lead_time_weeks")
        entry: dict[str, Any] = {
            "distributor": str(offer.get("provider") or "lcsc").upper(),
            "sku": str(offer["distributor_sku"]),
            "in_stock_qty": int(offer.get("stock_qty") or 0),
            "moq": max(1, int(offer.get("moq") or 1)),
            "currency": "USD",
            "price_breaks": price_breaks,
        }
        if lead_weeks is not None:
            entry["lead_time_days"] = max(0, round(float(lead_weeks) * 7))
        offers_out.append(entry)

    fetched_at_utc = max(fetched_at_candidates) if fetched_at_candidates else normalize_utc_whole_seconds(
        str(part["updated_at"])
    )

    compliance: dict[str, str] = {}
    if part.get("rohs_status"):
        compliance["rohs"] = str(part["rohs_status"])
    if part.get("reach_status"):
        compliance["reach"] = str(part["reach_status"])
    if part.get("aec_q_grade"):
        compliance["aec_q"] = str(part["aec_q_grade"])

    parametric_specs: list[dict[str, Any]] = []
    for claim in data.get("claims") or []:
        val_obj = claim.get("value") or {}
        if "value" in val_obj:
            item: dict[str, Any] = {"key": str(claim["attr_key"]), "value": val_obj["value"]}
            if val_obj.get("unit"):
                item["unit"] = str(val_obj["unit"])
            parametric_specs.append(item)
    if any(o.get("is_stale") for o in offers_in):
        parametric_specs.append({"key": "offline_mirror_stale", "value": True})
    pcba_tiers = sorted({str(o["pcba_tier"]) for o in offers_in if o.get("pcba_tier")})
    if pcba_tiers:
        parametric_specs.append({"key": "jlcpcb_pcba_tier", "value": pcba_tiers[0]})

    record: dict[str, Any] = {
        "schema_version": "0.1.0",
        "mpn": str(part["mpn_display"]),
        "manufacturer": manufacturer,
        "category": spec["category"],
        "package": package,
        "lifecycle": lifecycle,
        "offers": offers_out,
        "provenance": {
            "source_tool": "electronics-part-finder (jlcpcb offline mirror)",
            "snapshot_sha256": canonical_sha256(data),
            "fetched_at_utc": fetched_at_utc,
        },
    }
    if part.get("description"):
        record["description"] = str(part["description"])
    if compliance:
        record["compliance"] = compliance
    if parametric_specs:
        record["parametric_specs"] = parametric_specs
    if part.get("primary_datasheet_url"):
        record["assets"] = {"datasheet_url": str(part["primary_datasheet_url"])}
    if spec.get("alternates"):
        record["pin_compatible_alternates"] = spec["alternates"]
    return record


def main() -> int:
    if not EPF_BIN.is_file():
        print(f"ERROR: epf binary not found at {EPF_BIN}", file=sys.stderr)
        return 2

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    for src_name, dst_name in PHASE0_COPIES:
        src = PHASE0_DIR / src_name
        dst = OUT_DIR / dst_name
        shutil.copyfile(src, dst)
        rec = json.loads(dst.read_text(encoding="utf-8"))
        errs = validate_schemas.validate_instance(rec, schema, schema)
        if errs:
            print(f"ERROR: {dst.name} failed schema validation: {errs}", file=sys.stderr)
            return 1
        print(f"[COPIED] {dst.relative_to(REPO_ROOT)} ({rec['mpn']}, {rec['offers'][0]['distributor']})")

    for spec in JLCPCB_PARTS:
        data = fetch_epf_jlcpcb_part(spec["mpn"])
        rec = convert_epf_to_part_record(data, spec)
        errs = validate_schemas.validate_instance(rec, schema, schema)
        if errs:
            print(f"ERROR: {spec['filename']} failed schema validation: {errs}", file=sys.stderr)
            return 1
        dst = OUT_DIR / spec["filename"]
        dst.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
        print(
            f"[EXPORTED] {dst.relative_to(REPO_ROOT)} ({rec['mpn']}, "
            f"{rec['offers'][0]['sku']}, qty={rec['offers'][0]['in_stock_qty']}, "
            f"sha={rec['provenance']['snapshot_sha256'][:12]})"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
