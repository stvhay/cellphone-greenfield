#!/usr/bin/env python3
"""Strictly budgeted live DigiKey API v4 Phase 0 silicon & RoT sourcing probe.

Pure Python 3 standard library. Reads DigiKey credentials strictly in memory from
~/.local/share/dev-pass (`projects/electronics-part-finder/digikey/client-{id,secret}`).
Never logs, prints, or persists client IDs, secrets, bearer tokens, account/customer IDs,
MyPricing, cookies, request IDs, emails, JWTs, or UUIDs.

Hard caps: MAX_REQUESTS = 20 (planned 17: 1 OAuth2 token + 16 KeywordSearch queries).
Never retries on 4xx/429.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "examples" / "phase0-sourcing"
SUMMARY_PATH = Path("/tmp/cg-phase0-digikey-summary.json")

BASE_URL = "https://api.digikey.com"
MAX_REQUESTS = 20
MIN_REMAINING_QUOTA = 25

PASS_STORE_DIR = Path.home() / ".local" / "share" / "dev-pass"
CLIENT_ID_PATH = "projects/electronics-part-finder/digikey/client-id"
CLIENT_SECRET_PATH = "projects/electronics-part-finder/digikey/client-secret"

SOURCE_TOOL = "cellphone-greenfield/probe_phase0_silicon.py (DigiKey API v4)"

# 16 targeted Phase 0 queries (group, query, role_slug, emit_part_record)
QUERIES: list[tuple[str, str, str, bool]] = [
    # AP SoCs (6)
    ("ap_soc", "MIMX8ML8", "nxp-imx8mp", True),
    ("ap_soc", "MIMX95", "nxp-imx95", True),
    ("ap_soc", "RK3588S", "rockchip-rk3588s", False),
    ("ap_soc", "RK3566", "rockchip-rk3566", False),
    ("ap_soc", "AM62P54", "ti-am62p", True),
    ("ap_soc", "AM67A", "ti-am67a", True),
    # Discrete Open RoT & Commercial Fallbacks (4)
    ("root_of_trust", "OpenTitan", "opentitan", False),
    ("root_of_trust", "TROPIC01", "tropic01", False),
    ("root_of_trust", "MIKROE-6559", "mikroe-6559-tropic01", True),
    ("root_of_trust", "SLB9672", "infineon-slb9672", True),
    # Zephyr EC MCUs (3)
    ("zephyr_ec", "STM32U575RIT6", "st-stm32u575rit6", True),
    ("zephyr_ec", "RP2350A", "rpi-rp2350a", True),
    ("zephyr_ec", "NRF54L15", "nordic-nrf54l15", True),
    # Isolated Cellular Baseband Modules (3)
    ("cellular_baseband", "EG25-G", "quectel-eg25g", True),
    ("cellular_baseband", "RM520N-GL", "quectel-rm520ngl", True),
    ("cellular_baseband", "LARA-R6001D", "ublox-lara-r6001d", True),
]

SENSITIVE_KEY_RE = re.compile(
    r"^(access_token|refresh_token|id_token|client_id|client_secret|authorization|"
    r"account_id|accountid|accountidused|customer_id|customerid|customeridused|"
    r"email|user_id|userid|cookie|set-cookie|mypricing|my_pricing|token|password|secret|"
    r"x-digikey-request-id)$",
    re.IGNORECASE,
)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b")
BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")
FORBIDDEN_TEXT_MARKERS = (
    "AccountIdUsed",
    "CustomerIdUsed",
    "MyPricing",
    "access_token",
    "x-digikey-request-id",
)


def read_dev_pass(entry_path: str) -> str:
    env = dict(os.environ)
    env["PASSWORD_STORE_DIR"] = str(PASS_STORE_DIR)
    proc = subprocess.run(
        ["pass", "show", entry_path],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    lines = proc.stdout.splitlines()
    if not lines or not lines[0].strip():
        raise RuntimeError(f"Empty dev-pass entry: {entry_path}")
    return lines[0].strip()


def sanitize_string(text: str, secrets: tuple[str, ...]) -> str:
    out = text
    for sec in secrets:
        if sec and len(sec) >= 6:
            out = out.replace(sec, "[REDACTED_SECRET]")
    out = BEARER_RE.sub("Bearer [REDACTED_TOKEN]", out)
    out = JWT_RE.sub("[REDACTED_JWT]", out)
    out = EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    out = UUID_RE.sub("[REDACTED_UUID]", out)
    return out


def sanitize_obj(obj: Any, secrets: tuple[str, ...]) -> Any:
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            if SENSITIVE_KEY_RE.match(str(k)):
                continue
            cleaned[k] = sanitize_obj(v, secrets)
        return cleaned
    if isinstance(obj, list):
        return [sanitize_obj(item, secrets) for item in obj]
    if isinstance(obj, str):
        return sanitize_string(obj, secrets)
    return obj


def scan_files_for_leaks(paths: list[Path], secrets: tuple[str, ...]) -> list[str]:
    findings: list[str] = []
    for path in paths:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for sec in secrets:
            if sec and len(sec) >= 6 and sec in text:
                findings.append(f"{path}: matched runtime secret value")
        for marker in FORBIDDEN_TEXT_MARKERS:
            if marker in text:
                findings.append(f"{path}: matched forbidden key marker {marker!r}")
        for label, pat in (
            ("JWT", JWT_RE),
            ("Bearer", BEARER_RE),
            ("Email", EMAIL_RE),
            ("UUID", UUID_RE),
        ):
            if pat.search(text):
                findings.append(f"{path}: matched {label} pattern")
    return findings


def http_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    body_bytes: bytes | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            data = json.loads(raw) if raw.strip() else {}
            return resp.status, resp_headers, data
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        try:
            data = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            data = {"raw_error": raw[:400]}
        return exc.code, resp_headers, data


def map_lifecycle(prod: dict[str, Any]) -> str:
    if prod.get("Discontinued"):
        return "obsolete"
    if prod.get("EndOfLife"):
        return "eol"
    status_obj = prod.get("ProductStatus") or {}
    status_text = str(status_obj.get("Status") or "").strip().lower()
    if "active" in status_text:
        return "active"
    if "not for new" in status_text or "nrnd" in status_text:
        return "nrnd"
    if "last time buy" in status_text or "ltb" in status_text:
        return "ltb"
    if "end of life" in status_text or "eol" in status_text:
        return "eol"
    if "obsolete" in status_text or "discontinued" in status_text:
        return "obsolete"
    if "preview" in status_text or "preliminary" in status_text:
        return "preview"
    return "unknown"


def get_param_map(prod: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in prod.get("Parameters") or []:
        k = str(p.get("ParameterText") or "").strip()
        v = str(p.get("ValueText") or "").strip()
        if k and v and v != "-":
            out[k] = v
    return out


def infer_mounting(pkg_name: str, mounting_param: str) -> str:
    joined = f"{pkg_name} {mounting_param}".lower()
    if "m.2" in joined or "m2" in joined or "ngff" in joined:
        return "m2"
    if "lga" in joined:
        return "lga"
    if "bga" in joined or "fbga" in joined or "vfbga" in joined or "tfbga" in joined:
        return "bga"
    if "qfn" in joined or "dfn" in joined or "vqfn" in joined:
        return "qfn"
    if "module" in joined or "sip" in joined or "eval" in joined or "click" in joined:
        return "module"
    if "through hole" in joined or "dip" in joined:
        return "through_hole"
    if "fpc" in joined or "ffc" in joined:
        return "fpc"
    if "surface mount" in joined or "lqfp" in joined or "qfp" in joined or "soic" in joined or "smd" in joined:
        return "smd"
    return "other"


def extract_pin_count(pkg_name: str) -> int | None:
    m = re.search(r"\b(\d{2,4})[- ]?(?:BGA|FBGA|VFBGA|TFBGA|LGA|QFN|VQFN|DFN|LQFP|QFP|WLCSP|LFBGA|FCBGA|Pin|PIN)\b", pkg_name)
    if not m:
        m = re.search(r"\b(?:BGA|FBGA|VFBGA|TFBGA|LGA|QFN|VQFN|DFN|LQFP|QFP|WLCSP|LFBGA|FCBGA)[- ]?(\d{2,4})\b", pkg_name)
    if m:
        val = int(m.group(1))
        if val >= 1:
            return val
    return None


def parse_lead_days(raw_weeks: Any) -> int | None:
    if raw_weeks is None:
        return None
    s = str(raw_weeks).strip()
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    days = int(round(float(m.group(1)) * 7.0))
    return max(0, days)


def is_marketplace_variation(var: dict[str, Any]) -> bool:
    return bool(var.get("MarketPlace"))


def build_offers(prod: dict[str, Any]) -> list[dict[str, Any]]:
    offers: list[dict[str, Any]] = []
    lead_days = parse_lead_days(prod.get("ManufacturerLeadWeeks"))
    fallback_unit_price = prod.get("UnitPrice")
    try:
        fallback_price = float(fallback_unit_price) if fallback_unit_price is not None else 0.0
    except (TypeError, ValueError):
        fallback_price = 0.0
    total_qty = int(prod.get("QuantityAvailable") or 0)

    for var in prod.get("ProductVariations") or []:
        sku = str(var.get("DigiKeyProductNumber") or "").strip()
        if not sku:
            continue
        pkg_type = str((var.get("PackageType") or {}).get("Name") or "Unknown").strip()
        distributor = "DigiKey Marketplace" if is_marketplace_variation(var) else "DigiKey"
        if is_marketplace_variation(var) and var.get("Supplier", {}).get("Name"):
            distributor = f"DigiKey Marketplace ({var['Supplier']['Name']})"
        elif pkg_type and pkg_type != "Unknown":
            distributor = f"DigiKey ({pkg_type})"

        moq = int(var.get("MinimumOrderQuantity") or 1)
        if moq < 1:
            moq = 1
        qty_avail = int(var.get("QuantityAvailableforPackageType") or 0)
        if qty_avail == 0 and total_qty > 0 and not is_marketplace_variation(var):
            # DigiKey sometimes reports aggregate stock at product level only.
            qty_avail = total_qty

        breaks: list[dict[str, Any]] = []
        for pb in var.get("StandardPricing") or []:
            bq = int(pb.get("BreakQuantity") or 0)
            up = pb.get("UnitPrice")
            if bq >= 1 and up is not None:
                breaks.append({"qty": bq, "unit_price_usd": round(float(up), 5)})
        breaks.sort(key=lambda x: x["qty"])
        if not breaks:
            breaks = [{"qty": moq, "unit_price_usd": round(max(0.0, fallback_price), 5)}]

        offer: dict[str, Any] = {
            "distributor": distributor,
            "sku": sku,
            "in_stock_qty": max(0, qty_avail),
            "moq": moq,
            "currency": "USD",
            "price_breaks": breaks,
        }
        if lead_days is not None:
            offer["lead_time_days"] = lead_days
        offers.append(offer)

    if not offers:
        offers.append(
            {
                "distributor": "DigiKey",
                "sku": str(prod.get("ManufacturerProductNumber") or "UNLISTED"),
                "in_stock_qty": max(0, total_qty),
                "moq": 1,
                "currency": "USD",
                "price_breaks": [{"qty": 1, "unit_price_usd": round(max(0.0, fallback_price), 5)}],
                **({"lead_time_days": lead_days} if lead_days is not None else {}),
            }
        )
    return offers


def build_part_record(prod: dict[str, Any], fetched_at_utc: str) -> dict[str, Any]:
    canonical_raw = json.dumps(prod, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    snap_sha = hashlib.sha256(canonical_raw.encode("utf-8")).hexdigest()

    mpn = str(prod.get("ManufacturerProductNumber") or "").strip()
    mfr = str((prod.get("Manufacturer") or {}).get("Name") or "Unknown").strip()
    desc_obj = prod.get("Description") or {}
    desc = str(desc_obj.get("DetailedDescription") or desc_obj.get("ProductDescription") or "").strip()
    cat_obj = prod.get("Category") or {}
    category = str(cat_obj.get("Name") or "Electronic Components").strip()

    params = get_param_map(prod)
    pkg_name = (
        params.get("Supplier Device Package")
        or params.get("Package / Case")
        or params.get("Mounting Type")
        or "Unspecified"
    )
    mounting = infer_mounting(
        f"{pkg_name} {params.get('Package / Case', '')}",
        params.get("Mounting Type", ""),
    )
    pkg: dict[str, Any] = {"name": pkg_name, "mounting": mounting}
    pin_count = extract_pin_count(pkg_name) or extract_pin_count(params.get("Package / Case", ""))
    if pin_count is not None:
        pkg["pin_count"] = pin_count

    specs: list[dict[str, Any]] = []
    for k, v in sorted(params.items()):
        specs.append({"key": k, "value": v})
    if prod.get("ManufacturerLeadWeeks"):
        specs.append({"key": "manufacturer_lead_weeks_raw", "value": str(prod["ManufacturerLeadWeeks"])})
    if prod.get("NormallyStocking") is not None:
        specs.append({"key": "normally_stocking", "value": bool(prod["NormallyStocking"])})
    if prod.get("Ncnr") is not None:
        specs.append({"key": "ncnr", "value": bool(prod["Ncnr"])})

    assets: dict[str, str] = {}
    ds_url = str(prod.get("DatasheetUrl") or "").strip()
    if ds_url and ds_url.startswith("http"):
        assets["datasheet_url"] = ds_url

    compliance: dict[str, str] = {}
    rohs = str((prod.get("Classifications") or {}).get("RoHSStatus") or "").lower()
    if "compliant" in rohs and "non" not in rohs:
        compliance["rohs"] = "compliant"
    elif "exempt" in rohs:
        compliance["rohs"] = "exempt"
    elif "non" in rohs:
        compliance["rohs"] = "non_compliant"
    elif rohs:
        compliance["rohs"] = "unknown"
    reach = str((prod.get("Classifications") or {}).get("ReachStatus") or "").lower()
    if "unaffected" in reach:
        compliance["reach"] = "unaffected"
    elif "affected" in reach:
        compliance["reach"] = "affected"
    elif reach:
        compliance["reach"] = "unknown"

    rec: dict[str, Any] = {
        "schema_version": "0.1.0",
        "mpn": mpn,
        "manufacturer": mfr,
        "category": category,
        "package": pkg,
        "lifecycle": map_lifecycle(prod),
        "offers": build_offers(prod),
        "provenance": {
            "source_tool": SOURCE_TOOL,
            "snapshot_sha256": snap_sha,
            "fetched_at_utc": fetched_at_utc,
        },
    }
    if desc:
        rec["description"] = desc
    if compliance:
        rec["compliance"] = compliance
    if specs:
        rec["parametric_specs"] = specs
    if assets:
        rec["assets"] = assets
    return rec


def summarize_product(prod: dict[str, Any]) -> dict[str, Any]:
    params = get_param_map(prod)
    vars_summary: list[dict[str, Any]] = []
    direct_stock = 0
    mp_stock = 0
    for v in prod.get("ProductVariations") or []:
        is_mp = is_marketplace_variation(v)
        q = int(v.get("QuantityAvailableforPackageType") or 0)
        if is_mp:
            mp_stock = max(mp_stock, q)
        else:
            direct_stock = max(direct_stock, q)
        pbs = sorted(
            [
                {"qty": int(pb["BreakQuantity"]), "unit_price_usd": float(pb["UnitPrice"])}
                for pb in (v.get("StandardPricing") or [])
                if pb.get("BreakQuantity") and pb.get("UnitPrice") is not None
            ],
            key=lambda x: x["qty"],
        )
        vars_summary.append(
            {
                "sku": v.get("DigiKeyProductNumber"),
                "pkg_type": (v.get("PackageType") or {}).get("Name"),
                "marketplace": is_mp,
                "moq": v.get("MinimumOrderQuantity"),
                "qty": q,
                "reel_fee": v.get("DigiReelFee"),
                "price_breaks": pbs[:5],
            }
        )
    agg_qty = int(prod.get("QuantityAvailable") or 0)
    desc_obj = prod.get("Description") or {}
    return {
        "mpn": prod.get("ManufacturerProductNumber"),
        "manufacturer": (prod.get("Manufacturer") or {}).get("Name"),
        "description": desc_obj.get("ProductDescription") or desc_obj.get("DetailedDescription"),
        "category": (prod.get("Category") or {}).get("Name"),
        "lifecycle": map_lifecycle(prod),
        "status_raw": (prod.get("ProductStatus") or {}).get("Status"),
        "normally_stocking": prod.get("NormallyStocking"),
        "ncnr": prod.get("Ncnr"),
        "qty_available_total": agg_qty,
        "direct_stock_max_var": direct_stock,
        "marketplace_stock_max_var": mp_stock,
        "unit_price": prod.get("UnitPrice"),
        "lead_weeks": prod.get("ManufacturerLeadWeeks"),
        "package": params.get("Supplier Device Package") or params.get("Package / Case"),
        "package_case": params.get("Package / Case"),
        "datasheet_url": prod.get("DatasheetUrl"),
        "product_url": prod.get("ProductUrl"),
        "variations": vars_summary,
    }


def pick_best_candidate(products: list[dict[str, Any]], query: str) -> dict[str, Any] | None:
    if not products:
        return None
    q_up = query.upper()

    def score(p: dict[str, Any]) -> tuple[int, int, int, int, int]:
        mpn = str(p.get("ManufacturerProductNumber") or "").upper()
        # Filter out pure dev boards unless query itself is a board/kit (MIKROE-6559)
        cat = str((p.get("Category") or {}).get("Name") or "").lower()
        is_eval = ("eval" in cat or "development" in cat) and "MIKROE" not in q_up
        is_exact_prefix = int(mpn.startswith(q_up) or q_up in mpn)
        is_active = int(map_lifecycle(p) == "active")
        has_direct = int(
            any(
                not is_marketplace_variation(v) and int(v.get("QuantityAvailableforPackageType") or 0) > 0
                for v in (p.get("ProductVariations") or [])
            )
            or (int(p.get("QuantityAvailable") or 0) > 0 and not all(is_marketplace_variation(v) for v in (p.get("ProductVariations") or [])))
        )
        stock = int(p.get("QuantityAvailable") or 0)
        return (int(not is_eval), is_exact_prefix, has_direct, is_active, stock)

    return max(products, key=score)


def main() -> int:
    parser = argparse.ArgumentParser(description="Budgeted DigiKey v4 Phase 0 sourcing probe.")
    parser.add_argument(
        "--leak-scan-only",
        action="store_true",
        help="Scan existing examples/phase0-sourcing/*.part-record.json without network calls.",
    )
    args = parser.parse_args()

    client_id = read_dev_pass(CLIENT_ID_PATH)
    client_secret = read_dev_pass(CLIENT_SECRET_PATH)
    secrets: tuple[str, ...] = (client_id, client_secret)

    if args.leak_scan_only:
        files = sorted(OUT_DIR.glob("*.part-record.json")) + sorted(
            (REPO_ROOT / "docs" / "reports").glob("*phase0*.md")
        )
        leaks = scan_files_for_leaks(files, secrets)
        if leaks:
            for item in leaks:
                print(f"LEAK: {item}", file=sys.stderr)
            return 1
        print(f"[PASS] Leak scan clean across {len(files)} file(s)")
        return 0

    fetched_at_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    req_count = 0

    # 1. OAuth2 2-legged client_credentials
    req_count += 1
    token_body = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "client_credentials",
        }
    ).encode("utf-8")
    status, hdrs, token_json = http_json(
        "POST",
        f"{BASE_URL}/v1/oauth2/token",
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        body_bytes=token_body,
    )
    print(f"[{req_count:02d}/{MAX_REQUESTS}] POST /v1/oauth2/token -> HTTP {status}")
    access_token = str(token_json.get("access_token") or "")
    if status != 200 or not access_token:
        print(f"ERROR: OAuth2 failed with HTTP {status}; aborting without retry.", file=sys.stderr)
        return 1
    secrets = (client_id, client_secret, access_token)

    api_headers = {
        "Authorization": f"Bearer {access_token}",
        "X-DIGIKEY-Client-Id": client_id,
        "X-DIGIKEY-Locale-Site": "US",
        "X-DIGIKEY-Locale-Language": "en",
        "X-DIGIKEY-Locale-Currency": "USD",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {
        "fetched_at_utc": fetched_at_utc,
        "source_tool": SOURCE_TOOL,
        "requests_used": 0,
        "quota_remaining_end": None,
        "quota_limit": None,
        "queries": {},
        "emitted_part_records": [],
    }
    emitted_paths: list[Path] = []

    for group, query, slug, emit_record in QUERIES:
        if req_count >= MAX_REQUESTS:
            print(f"ERROR: Hit MAX_REQUESTS={MAX_REQUESTS}; stopping.", file=sys.stderr)
            break
        req_count += 1
        payload = json.dumps(
            {
                "Keywords": query,
                "Limit": 10,
                "Offset": 0,
                "FilterOptionsRequest": {
                    "MarketPlaceFilter": "NoFilter",
                },
            }
        ).encode("utf-8")
        st, rh, data = http_json(
            "POST",
            f"{BASE_URL}/products/v4/search/keyword",
            headers=api_headers,
            body_bytes=payload,
        )
        rl_lim = rh.get("x-ratelimit-limit")
        rl_rem = rh.get("x-ratelimit-remaining")
        summary["quota_limit"] = rl_lim or summary["quota_limit"]
        summary["quota_remaining_end"] = rl_rem or summary["quota_remaining_end"]
        print(
            f"[{req_count:02d}/{MAX_REQUESTS}] keyword {query!r:14s} -> HTTP {st} "
            f"(count={data.get('ProductsCount') if isinstance(data, dict) else 'err'}, "
            f"rem={rl_rem}/{rl_lim})"
        )
        if st in (401, 403, 429):
            print(f"ERROR: Received HTTP {st}; stopping immediately without retry.", file=sys.stderr)
            return 2
        if rl_rem is not None and rl_rem.isdigit() and int(rl_rem) < MIN_REMAINING_QUOTA:
            print(f"ERROR: Quota remaining ({rl_rem}) below safety floor {MIN_REMAINING_QUOTA}.", file=sys.stderr)
            return 2

        raw_products = (data.get("Products") or []) if st == 200 else []
        clean_products = [sanitize_obj(p, secrets) for p in raw_products]
        summarized = [summarize_product(p) for p in clean_products]
        best = pick_best_candidate(clean_products, query)

        entry: dict[str, Any] = {
            "group": group,
            "query": query,
            "http_status": st,
            "products_count_total": data.get("ProductsCount", 0) if st == 200 else 0,
            "returned_count": len(clean_products),
            "top_matches": summarized[:6],
            "selected_mpn": best.get("ManufacturerProductNumber") if best else None,
            "emitted_file": None,
        }

        if emit_record and best is not None:
            record = sanitize_obj(build_part_record(best, fetched_at_utc), secrets)
            out_path = OUT_DIR / f"{slug}.part-record.json"
            out_path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            entry["emitted_file"] = str(out_path.relative_to(REPO_ROOT))
            emitted_paths.append(out_path)
            summary["emitted_part_records"].append(entry["emitted_file"])

        summary["queries"][slug] = entry

    summary["requests_used"] = req_count
    SUMMARY_PATH.write_text(json.dumps(sanitize_obj(summary, secrets), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    leaks = scan_files_for_leaks(emitted_paths + [SUMMARY_PATH], secrets)
    if leaks:
        for item in leaks:
            print(f"LEAK DETECTED: {item}", file=sys.stderr)
        return 3

    print(
        f"[PASS] Completed {req_count} HTTP calls; quota remaining={summary['quota_remaining_end']}/{summary['quota_limit']}; "
        f"emitted {len(emitted_paths)} PartRecord file(s); leak scan clean."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
