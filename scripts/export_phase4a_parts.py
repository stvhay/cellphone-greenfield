#!/usr/bin/env python3
"""Export sanitized Phase 4a PartRecord snapshots into designs/phase4a-carrier/parts/.

Reads:
  - 3 existing sanitized DigiKey v4 snapshots from examples/phase0-sourcing/
  - 12 offline JLCPCB/LCSC rows read-only directly from jlcpcb.sqlite (?mode=ro)

This script is an opt-in refresh helper (never invoked in CI). It never invokes
the `epf` CLI or opens `kb.sqlite` (no writes, no migrations, no uuid4() IDs).
All generated JSON files are validated against schemas/part-record.schema.json
in memory before any destination file is written.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
PHASE0_DIR = REPO_ROOT / "examples" / "phase0-sourcing"
OUT_DIR = REPO_ROOT / "designs" / "phase4a-carrier" / "parts"
JLCPCB_DB = Path("/Users/hays/.local/share/epf/catalogs/jlcpcb.sqlite")
SCHEMA_PATH = REPO_ROOT / "schemas" / "part-record.schema.json"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402

# Existing sanitized DigiKey v4 snapshots from Phase 0 shootout.
PHASE0_COPIES: list[tuple[str, str]] = [
    ("mikroe-6559-tropic01.part-record.json", "mikroe-6559.part-record.json"),
    ("quectel-eg25g.part-record.json", "eg25ggb-minipcie.part-record.json"),
    ("st-stm32u575rit6.part-record.json", "stm32u575rit6.part-record.json"),
]

# Offline JLCPCB/LCSC parts queried read-only by exact lcsc_code.
JLCPCB_PARTS: list[dict[str, Any]] = [
    {
        "lcsc_code": "C7422743",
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
        "lcsc_code": "C49174044",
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
        "lcsc_code": "C130451",
        "mpn": "BQ25890RTWR",
        "filename": "bq25890rtwr.part-record.json",
        "manufacturer_override": "Texas Instruments",
        "category": "Battery Management / Chargers",
        "mounting": "qfn",
        "pin_count": 24,
        "alternates": [],
    },
    {
        "lcsc_code": "C132291",
        "mpn": "FUSB302BMPX",
        "filename": "fusb302bmpx.part-record.json",
        "manufacturer_override": "onsemi",
        "category": "USB-C PD Controllers",
        "mounting": "qfn",
        "pin_count": 14,
        "alternates": [],
    },
    {
        "lcsc_code": "C365735",
        "mpn": "ES8316",
        "filename": "es8316.part-record.json",
        "manufacturer_override": "Everest Semiconductor",
        "category": "Audio Codecs",
        "mounting": "qfn",
        "pin_count": 32,
        "alternates": [],
    },
    {
        "lcsc_code": "C138714",
        "mpn": "TPD4E05U06DQAR",
        "filename": "tpd4e05u06dqar.part-record.json",
        "manufacturer_override": "Texas Instruments",
        "category": "ESD / TVS Protection",
        "mounting": "smd",
        "pin_count": 10,
        "alternates": [],
    },
    {
        "lcsc_code": "C22365365",
        "mpn": "TPS62A06DRLR",
        "filename": "tps62a06drlr.part-record.json",
        "manufacturer_override": "Texas Instruments",
        "category": "DC-DC Buck Regulators",
        "mounting": "smd",
        "pin_count": 6,
        "alternates": [],
    },
    {
        "lcsc_code": "C128396",
        "mpn": "TS3USB221ARSER",
        "filename": "ts3usb221arser.part-record.json",
        "manufacturer_override": "Texas Instruments",
        "category": "USB Switches / Bus Isolators",
        "mounting": "qfn",
        "pin_count": 10,
        "alternates": [],
    },
    {
        "lcsc_code": "C4364118",
        "mpn": "TXU0304PWR",
        "filename": "txu0304pwr.part-record.json",
        "manufacturer_override": "Texas Instruments",
        "category": "Voltage Level Translators",
        "mounting": "smd",
        "pin_count": 14,
        "alternates": [],
    },
    {
        "lcsc_code": "C128405",
        "mpn": "TS5A3159ADBVR",
        "filename": "ts5a3159adbvr.part-record.json",
        "manufacturer_override": "Texas Instruments",
        "category": "Analog Switches",
        "mounting": "smd",
        "pin_count": 6,
        "alternates": [],
    },
    {
        "lcsc_code": "C131941",
        "mpn": "TPS22918DBVR",
        "filename": "tps22918dbvr.part-record.json",
        "manufacturer_override": "Texas Instruments",
        "category": "Load Switches",
        "mounting": "smd",
        "pin_count": 6,
        "alternates": [],
    },
    {
        "lcsc_code": "C7666",
        "mpn": "SN74LVC1G08DBVR",
        "filename": "sn74lvc1g08dbvr.part-record.json",
        "manufacturer_override": "Texas Instruments",
        "category": "Logic Gates (Single AND)",
        "mounting": "smd",
        "pin_count": 5,
        "alternates": [],
    },
]

_PROJECTION_COLUMNS = (
    "lcsc_code",
    "mpn_display",
    "manufacturer_display",
    "package_code",
    "pcba_tier",
    "stock_qty",
    "moq",
    "order_multiple",
    "price_breaks_json",
    "rohs_status",
    "datasheet_url",
    "description",
    "fetched_at",
)


def _reject_non_finite_constant(const: str) -> Any:
    raise ValueError(f"non-finite JSON constant: {const}")


def canonical_sha256(obj: Any) -> str:
    raw = json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def normalize_utc_whole_seconds(raw_ts: str) -> str:
    text = raw_ts.strip()
    if text.endswith("+00:00"):
        text = text[:-6]
    elif text.endswith("Z"):
        text = text[:-1]
    if "." in text:
        text = text.split(".", 1)[0]
    if len(text) == 19 and text[10] == "T":
        return f"{text}Z"
    raise ValueError(f"unexpected timestamp format: {raw_ts!r}")


def query_jlcpcb_row(conn: sqlite3.Connection, lcsc_code: str) -> dict[str, Any]:
    cols_sql = ", ".join(_PROJECTION_COLUMNS)
    cur = conn.execute(
        f"SELECT {cols_sql} FROM jlc_parts WHERE lcsc_code = ?",
        (lcsc_code,),
    )
    row = cur.fetchone()
    if row is None:
        raise RuntimeError(f"lcsc_code {lcsc_code} not found in {JLCPCB_DB}")
    return dict(zip(_PROJECTION_COLUMNS, row))


def convert_row_to_part_record(
    row: dict[str, Any],
    spec: dict[str, Any],
    provider_meta: str,
) -> dict[str, Any]:
    if provider_meta.strip().lower() != "lcsc":
        raise RuntimeError(f"unexpected catalog_meta provider: {provider_meta!r}")

    sku = str(row.get("lcsc_code") or "").strip()
    if not sku or not sku.startswith("C") or len(sku) <= 1:
        raise RuntimeError(f"invalid LCSC SKU for {spec['mpn']}: {sku!r}")

    mpn_display = str(row.get("mpn_display") or "").strip()
    if mpn_display != spec["mpn"]:
        raise RuntimeError(f"MPN mismatch for {sku}: db={mpn_display!r} expected={spec['mpn']!r}")

    fetched_raw = str(row.get("fetched_at") or "").strip()
    if not fetched_raw:
        raise RuntimeError(f"missing fetched_at for {sku}")
    fetched_at_utc = normalize_utc_whole_seconds(fetched_raw)

    price_breaks_raw = row.get("price_breaks_json")
    if not price_breaks_raw:
        raise RuntimeError(f"missing price_breaks_json for {sku}")
    parsed_pbs = json.loads(str(price_breaks_raw), parse_constant=_reject_non_finite_constant)
    if not isinstance(parsed_pbs, list) or not parsed_pbs:
        raise RuntimeError(f"empty price_breaks_json for {sku}")

    price_breaks: list[dict[str, Any]] = []
    for pb in parsed_pbs:
        if not isinstance(pb, dict):
            raise RuntimeError(f"invalid price break entry for {sku}: {pb!r}")
        raw_qty = pb.get("qty")
        if isinstance(raw_qty, bool) or not isinstance(raw_qty, int):
            raise RuntimeError(f"invalid qty for {sku}: {raw_qty!r}")
        raw_price = pb.get("unit_price")
        if isinstance(raw_price, bool) or not isinstance(raw_price, (int, float, str)):
            raise RuntimeError(f"invalid unit_price for {sku}: {raw_price!r}")
        if isinstance(raw_price, str):
            price_text = raw_price.strip()
            if not price_text or len(price_text) > 64:
                raise RuntimeError(f"invalid unit_price for {sku}: {raw_price!r}")
            try:
                unit_price = float(price_text)
            except (ValueError, OverflowError) as exc:
                raise RuntimeError(f"invalid unit_price for {sku}: {raw_price!r}") from exc
        else:
            try:
                unit_price = float(raw_price)
            except OverflowError as exc:
                raise RuntimeError(f"non-finite unit_price for {sku}: {raw_price!r}") from exc
        if not math.isfinite(unit_price) or unit_price < 0.0:
            raise RuntimeError(f"invalid/non-finite unit_price for {sku}: {raw_price!r}")
        if raw_qty < 1:
            raise RuntimeError(f"qty < 1 for {sku}: {raw_qty!r}")
        price_breaks.append({"qty": raw_qty, "unit_price_usd": unit_price})
    if not price_breaks:
        raise RuntimeError(f"no valid price breaks for {sku}")

    raw_stock = row.get("stock_qty")
    if isinstance(raw_stock, bool) or not isinstance(raw_stock, int) or raw_stock < 0:
        raise RuntimeError(f"invalid stock_qty for {sku}: {raw_stock!r}")
    raw_moq = row.get("moq")
    if raw_moq is None:
        moq_val = 1
    elif isinstance(raw_moq, bool) or not isinstance(raw_moq, int) or raw_moq < 1:
        raise RuntimeError(f"invalid moq for {sku}: {raw_moq!r}")
    else:
        moq_val = raw_moq

    manufacturer_raw = str(row.get("manufacturer_display") or "").strip()
    manufacturer = (
        spec["manufacturer_override"]
        if (not manufacturer_raw or manufacturer_raw.lower() == "everest semi everest semiconductor")
        else manufacturer_raw
    )

    pkg_name = str(row.get("package_code") or "").strip()
    if not pkg_name:
        raise RuntimeError(f"missing package_code for {sku}")
    package: dict[str, Any] = {
        "name": pkg_name,
        "mounting": spec["mounting"],
    }
    if spec.get("pin_count") is not None:
        package["pin_count"] = int(spec["pin_count"])

    pcba_tier = str(row.get("pcba_tier") or "").strip()
    parametric_specs: list[dict[str, Any]] = [
        {"key": "offline_mirror_stale", "value": True},
    ]
    if pcba_tier:
        parametric_specs.append({"key": "jlcpcb_pcba_tier", "value": pcba_tier})

    projection = {k: row[k] for k in _PROJECTION_COLUMNS}

    record: dict[str, Any] = {
        "schema_version": "0.1.0",
        "mpn": mpn_display,
        "manufacturer": manufacturer,
        "category": spec["category"],
        "package": package,
        "lifecycle": "unknown",
        "offers": [
            {
                "distributor": "LCSC",
                "sku": sku,
                "in_stock_qty": raw_stock,
                "moq": moq_val,
                "currency": "USD",
                "price_breaks": price_breaks,
            }
        ],
        "parametric_specs": parametric_specs,
        "provenance": {
            "source_tool": "electronics-part-finder (jlcpcb offline sqlite ro)",
            "snapshot_sha256": canonical_sha256(projection),
            "fetched_at_utc": fetched_at_utc,
        },
    }
    if row.get("description"):
        record["description"] = str(row["description"])
    if row.get("rohs_status"):
        record["compliance"] = {"rohs": str(row["rohs_status"])}
    if row.get("datasheet_url"):
        record["assets"] = {"datasheet_url": str(row["datasheet_url"])}
    if spec.get("alternates"):
        record["pin_compatible_alternates"] = spec["alternates"]
    return record


def main() -> int:
    if not JLCPCB_DB.is_file():
        print(f"ERROR: JLCPCB offline catalog not found at {JLCPCB_DB}", file=sys.stderr)
        return 2

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    staged: list[tuple[str, bytes, str]] = []

    # 1. Stage and validate Phase 0 DigiKey v4 byte-for-byte copies.
    for src_name, dst_name in PHASE0_COPIES:
        src = PHASE0_DIR / src_name
        raw = src.read_bytes()
        rec = json.loads(raw.decode("utf-8"), parse_constant=_reject_non_finite_constant)
        errs = validate_schemas.validate_instance(rec, schema, schema)
        if errs:
            print(f"ERROR: {dst_name} failed schema validation: {errs}", file=sys.stderr)
            return 1
        staged.append(
            (
                dst_name,
                raw,
                f"[COPIED] designs/phase4a-carrier/parts/{dst_name} ({rec['mpn']}, {rec['offers'][0]['distributor']})",
            )
        )

    # 2. Query JLCPCB offline catalog strictly read-only (?mode=ro) and validate all records in memory.
    conn = sqlite3.connect(f"file:{JLCPCB_DB}?mode=ro", uri=True)
    try:
        meta_row = conn.execute(
            "SELECT value FROM catalog_meta WHERE key = 'provider'"
        ).fetchone()
        if meta_row is None or not meta_row[0]:
            print("ERROR: missing catalog_meta.provider in JLCPCB SQLite", file=sys.stderr)
            return 1
        provider_meta = str(meta_row[0])

        for spec in JLCPCB_PARTS:
            row = query_jlcpcb_row(conn, spec["lcsc_code"])
            rec = convert_row_to_part_record(row, spec, provider_meta)
            errs = validate_schemas.validate_instance(rec, schema, schema)
            if errs:
                print(f"ERROR: {spec['filename']} failed schema validation: {errs}", file=sys.stderr)
                return 1
            raw = (json.dumps(rec, indent=2, allow_nan=False) + "\n").encode("utf-8")
            staged.append(
                (
                    spec["filename"],
                    raw,
                    f"[EXPORTED] designs/phase4a-carrier/parts/{spec['filename']} ({rec['mpn']}, "
                    f"{rec['offers'][0]['sku']}, qty={rec['offers'][0]['in_stock_qty']}, "
                    f"sha={rec['provenance']['snapshot_sha256'][:12]})",
                )
            )
    finally:
        conn.close()

    # 3. Atomic-style write only after every single record passed validation.
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for filename, raw, summary in staged:
        (OUT_DIR / filename).write_bytes(raw)
        print(summary)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
