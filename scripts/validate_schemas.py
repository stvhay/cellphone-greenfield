#!/usr/bin/env python3
"""Pure-stdlib validator for cellphone-greenfield JSON Schemas, examples,
domain physics/policy invariants, and upstream sculta-lint DiagnosticCode parity.
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = REPO_ROOT / "schemas"
EXAMPLES_DIR = REPO_ROOT / "examples"
CONTRACT_MD = REPO_ROOT / "CONTRACT.md"
UPSTREAM_SCULTA_LINT = Path(
    os.environ.get(
        "SCULTA_LINT_RS",
        str(REPO_ROOT.parent / "sculta-variants" / "sculta-core" / "crates" / "sculta-lint" / "src" / "lib.rs"),
    )
)
DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
EXPECTED_SUBCODE_COUNT = 52

EXPECTED_SCHEMAS = [
    "part-record.schema.json",
    "component-truth.schema.json",
    "phone-budget.schema.json",
    "mechanical-contract.schema.json",
    "electrical-intent.schema.json",
    "verifier-report.schema.json",
]

EXAMPLE_SCHEMA_MAP = {
    "phone-v1.budget.json": "phone-budget.schema.json",
    "sample-part-record.json": "part-record.schema.json",
    "sample-component-truth.json": "component-truth.schema.json",
    "sample-mechanical-contract.json": "mechanical-contract.schema.json",
    "sample-electrical-intent.json": "electrical-intent.schema.json",
    "sample-verifier-report.json": "verifier-report.schema.json",
}

PINNED_DIAGNOSTIC_CODES = {
    "OVERFLOW",
    "COLLISION",
    "CONTRAST",
    "CLEARANCE",
    "NEAR_GAP",
    "UNCONNECTED",
    "ERC_ERROR",
    "DRC_ERROR",
    "CLIPPING",
    "TIMING",
    "OCCLUSION",
    "PHASE",
    "LOUDNESS",
    "SEAM_DISCONTINUITY",
    "TYPOGRAPHY",
    "ALIGNMENT",
    "ASSET_INTEGRITY",
    "OVERCONSTRAINED",
    "CROSSING",
    "LEGIBILITY",
    "REPRODUCIBILITY",
    "SCALE_INTEGRITY",
    "EVIDENCE_COMPLETENESS",
    "PERCEPTUAL_ENCODING",
    "DATA_INK_HYGIENE",
}

OPENNESS_RANK = {"O0": 0, "O1": 1, "O2": 2, "O3": 3, "O4": 4}
BLOB_SEVERITY_RANK = {"B0": 0, "B1": 1, "B2": 2, "B3": 3, "B4": 4}
ALLOWED_JSON_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def matches_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "number":
        return is_number(value)
    if expected == "integer":
        return is_integer(value)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    raise ValueError(f"Unsupported JSON Schema type: {expected!r}")


def resolve_ref(root: dict[str, Any], ref: str) -> dict[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError(f"Only local JSON Pointer refs are supported, got {ref!r}")
    node: Any = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            raise ValueError(f"Unresolvable $ref: {ref!r}")
        node = node[part]
    if not isinstance(node, dict):
        raise ValueError(f"$ref target is not an object schema: {ref!r}")
    return node


def check_schema_structure(schema: Any, root: dict[str, Any], path: str = "$") -> list[str]:
    errors: list[str] = []
    if isinstance(schema, bool):
        return errors
    if not isinstance(schema, dict):
        return [f"{path}: schema node must be object or boolean"]

    if "$ref" in schema:
        ref = schema["$ref"]
        if not isinstance(ref, str):
            errors.append(f"{path}.$ref: must be a string")
        else:
            try:
                resolve_ref(root, ref)
            except ValueError as exc:
                errors.append(f"{path}.$ref: {exc}")

    if "type" in schema:
        t = schema["type"]
        if isinstance(t, str):
            if t not in ALLOWED_JSON_TYPES:
                errors.append(f"{path}.type: invalid type {t!r}")
        elif isinstance(t, list) and t and all(isinstance(x, str) and x in ALLOWED_JSON_TYPES for x in t):
            pass
        else:
            errors.append(f"{path}.type: must be valid type string or non-empty array")

    if "properties" in schema:
        if not isinstance(schema["properties"], dict):
            errors.append(f"{path}.properties: must be an object")
        else:
            for k, v in schema["properties"].items():
                errors.extend(check_schema_structure(v, root, f"{path}.properties.{k}"))

    if "$defs" in schema:
        if not isinstance(schema["$defs"], dict):
            errors.append(f"{path}.$defs: must be an object")
        else:
            for k, v in schema["$defs"].items():
                errors.extend(check_schema_structure(v, root, f"{path}.$defs.{k}"))

    if "items" in schema:
        errors.extend(check_schema_structure(schema["items"], root, f"{path}.items"))

    if "prefixItems" in schema:
        if not isinstance(schema["prefixItems"], list):
            errors.append(f"{path}.prefixItems: must be an array")
        else:
            for i, sub in enumerate(schema["prefixItems"]):
                errors.extend(check_schema_structure(sub, root, f"{path}.prefixItems[{i}]"))

    if "additionalProperties" in schema and isinstance(schema["additionalProperties"], dict):
        errors.extend(
            check_schema_structure(
                schema["additionalProperties"], root, f"{path}.additionalProperties"
            )
        )

    for comb in ("oneOf", "anyOf"):
        if comb in schema:
            if not isinstance(schema[comb], list) or not schema[comb]:
                errors.append(f"{path}.{comb}: must be a non-empty array")
            else:
                for i, sub in enumerate(schema[comb]):
                    errors.extend(check_schema_structure(sub, root, f"{path}.{comb}[{i}]"))

    if "pattern" in schema:
        try:
            re.compile(schema["pattern"])
        except re.error as exc:
            errors.append(f"{path}.pattern: invalid regex ({exc})")

    return errors


def validate_instance(
    instance: Any,
    schema: dict[str, Any] | bool,
    root: dict[str, Any],
    path: str = "$",
) -> list[str]:
    if schema is True:
        return []
    if schema is False:
        return [f"{path}: value is disallowed by false schema"]

    errors: list[str] = []

    if "$ref" in schema:
        target = resolve_ref(root, schema["$ref"])
        errors.extend(validate_instance(instance, target, root, path))

    if "const" in schema:
        expected = schema["const"]
        if instance != expected or type(instance) is not type(expected):
            # Allow 1 == 1.0 only if neither is bool? Keep exact for int/float distinction if needed
            if not (
                is_number(instance)
                and is_number(expected)
                and instance == expected
            ):
                errors.append(f"{path}: expected const {expected!r}, got {instance!r}")

    if "enum" in schema:
        matched = False
        for candidate in schema["enum"]:
            if instance == candidate and type(instance) is type(candidate):
                matched = True
                break
            if is_number(instance) and is_number(candidate) and instance == candidate:
                matched = True
                break
        if not matched:
            errors.append(f"{path}: value {instance!r} not in enum {schema['enum']!r}")

    if "type" in schema:
        expected_types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(matches_type(instance, t) for t in expected_types):
            errors.append(
                f"{path}: expected type {expected_types}, got {type(instance).__name__} ({instance!r})"
            )
            return errors

    if "oneOf" in schema:
        passing = sum(
            1 for sub in schema["oneOf"] if not validate_instance(instance, sub, root, path)
        )
        if passing != 1:
            errors.append(f"{path}: expected exactly 1 matching oneOf branch, got {passing}")

    if "anyOf" in schema:
        if not any(not validate_instance(instance, sub, root, path) for sub in schema["anyOf"]):
            errors.append(f"{path}: matched zero anyOf branches")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: string length {len(instance)} < minLength {schema['minLength']}")
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            errors.append(f"{path}: string {instance!r} does not match pattern {schema['pattern']!r}")

    if is_number(instance):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: value {instance} < minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: value {instance} > maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            errors.append(
                f"{path}: value {instance} <= exclusiveMinimum {schema['exclusiveMinimum']}"
            )

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: array length {len(instance)} < minItems {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: array length {len(instance)} > maxItems {schema['maxItems']}")
        prefix = schema.get("prefixItems", [])
        for idx, subschema in enumerate(prefix):
            if idx < len(instance):
                errors.extend(validate_instance(instance[idx], subschema, root, f"{path}[{idx}]"))
        if "items" in schema:
            item_schema = schema["items"]
            for idx in range(len(prefix), len(instance)):
                errors.extend(validate_instance(instance[idx], item_schema, root, f"{path}[{idx}]"))

    if isinstance(instance, dict):
        for req in schema.get("required", []):
            if req not in instance:
                errors.append(f"{path}: missing required property {req!r}")
        props = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        for key, val in instance.items():
            if key in props:
                errors.extend(validate_instance(val, props[key], root, f"{path}.{key}"))
            elif additional is False:
                errors.append(f"{path}: unexpected additional property {key!r}")
            elif isinstance(additional, dict):
                errors.extend(validate_instance(val, additional, root, f"{path}.{key}"))

    return errors


def check_budget_physics_and_policy(budget: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    z_max = budget["envelope"]["z_max_mm"]
    z_nominal = sum(layer["nominal_mm"] for layer in budget["z_stackup"])
    z_tol_plus = sum(layer["tol_plus_mm"] for layer in budget["z_stackup"])
    z_worst_max = z_nominal + z_tol_plus
    if z_worst_max > z_max + 1e-9:
        errors.append(
            f"Z_STACKUP_OVERFLOW: nominal ({z_nominal:.3f} mm) + tol_plus ({z_tol_plus:.3f} mm) "
            f"= {z_worst_max:.3f} mm > z_max_mm ({z_max:.3f} mm)"
        )

    mass_sum = sum(sub["mass_g"] for sub in budget["mass_budget"]["subsystems"])
    mass_max = budget["mass_budget"]["max_g"]
    if mass_sum > mass_max + 1e-9:
        errors.append(
            f"MASS_BUDGET_OVERFLOW: subsystem sum {mass_sum:.2f} g > max_g {mass_max:.2f} g"
        )

    if budget["bom_budget"]["target_unit_usd"] > budget["bom_budget"]["max_unit_usd"]:
        errors.append("BOM_BUDGET_INVALID: target_unit_usd exceeds max_unit_usd")

    for band in budget["rf_bands"]:
        if band["freq_low_mhz"] >= band["freq_high_mhz"]:
            errors.append(
                f"RF_BAND_INVALID({band['band_id']}): freq_low_mhz >= freq_high_mhz"
            )

    tier_map = budget["security_policy"]["max_openness_tier"]
    for critical_role in ("application_processor", "root_of_trust", "embedded_controller"):
        tier = tier_map[critical_role]
        if OPENNESS_RANK[tier] > OPENNESS_RANK["O1"]:
            errors.append(
                f"BLOB_POLICY_VIOLATION: {critical_role} allows tier {tier} (max permitted is O1)"
            )

    for exc in budget["security_policy"].get("allowed_blob_exceptions", []):
        role = exc["role"]
        max_sev = exc["max_severity"]
        if not str(exc.get("adr_ref", "")).strip():
            errors.append(f"BLOB_POLICY_VIOLATION: blob exception for {role} missing adr_ref")
        if role in ("root_of_trust", "embedded_controller"):
            if BLOB_SEVERITY_RANK[max_sev] > BLOB_SEVERITY_RANK["B1"]:
                errors.append(
                    f"BLOB_POLICY_VIOLATION: {role} blob exception '{exc['blob_name_pattern']}' "
                    f"grants severity {max_sev} (max permitted on RoT/EC is B1)"
                )
        elif role == "application_processor":
            if BLOB_SEVERITY_RANK[max_sev] > BLOB_SEVERITY_RANK["B2"]:
                errors.append(
                    f"BLOB_POLICY_VIOLATION: {role} blob exception '{exc['blob_name_pattern']}' "
                    f"grants severity {max_sev} (max permitted on AP is B2)"
                )
            elif max_sev == "B2" and exc.get("allow_non_redistributable_eula") is True:
                errors.append(
                    f"BLOB_POLICY_VIOLATION: {role} B2 exception '{exc['blob_name_pattern']}' "
                    f"must require redistributable firmware (allow_non_redistributable_eula cannot be true)"
                )

    energy_mwh = budget["battery"]["min_capacity_mah"] * budget["battery"]["nominal_v"]
    for profile in budget["power_profiles"]:
        required_mwh = profile["avg_power_mw"] * profile["min_runtime_hours"]
        if required_mwh > energy_mwh + 1e-6:
            errors.append(
                f"POWER_BUDGET_OVERFLOW({profile['state']}): "
                f"{profile['avg_power_mw']:.1f} mW * {profile['min_runtime_hours']:.1f} h "
                f"= {required_mwh:.1f} mWh > battery energy {energy_mwh:.1f} mWh"
            )

    return errors


def check_component_truth_invariants(truth: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    groups: dict[str, list[str]] = {}
    for idx, pin in enumerate(truth.get("pins", [])):
        group = pin.get("diff_pair_group")
        polarity = pin.get("diff_polarity")
        if group is not None:
            if polarity not in ("P", "N"):
                errors.append(
                    f"DIFF_PAIR_POLARITY_INVALID(pins[{idx}] {pin.get('name')}): "
                    f"group {group!r} requires diff_polarity 'P' or 'N', got {polarity!r}"
                )
            else:
                groups.setdefault(group, []).append(polarity)
    for group, polarities in sorted(groups.items()):
        if sorted(polarities) != ["N", "P"]:
            errors.append(
                f"DIFF_PAIR_UNPAIRED({group}): expected exactly one 'P' and one 'N' pin, "
                f"got {sorted(polarities)}"
            )
    return errors


def load_contract_subcodes(contract_path: Path = CONTRACT_MD) -> tuple[dict[str, str], list[str]]:
    errors: list[str] = []
    registry: dict[str, str] = {}
    if not contract_path.is_file():
        return registry, [f"Missing contract file: {contract_path}"]
    text = contract_path.read_text(encoding="utf-8")
    pattern = re.compile(r"^\|\s*`([A-Z][A-Z0-9_]+)`\s*\|\s*`([A-Z][A-Z0-9_]+)`\s*\|", re.MULTILINE)
    for match in pattern.finditer(text):
        subcode, canonical_code = match.group(1), match.group(2)
        if subcode in registry:
            errors.append(f"Duplicate subcode in {contract_path.name}: {subcode}")
        else:
            registry[subcode] = canonical_code
    if len(registry) != EXPECTED_SUBCODE_COUNT:
        errors.append(
            f"Expected {EXPECTED_SUBCODE_COUNT} unique subcodes in {contract_path.name}, "
            f"found {len(registry)}"
        )
    return registry, errors


def check_report_subcodes(report: dict[str, Any], registry: dict[str, str]) -> list[str]:
    errors: list[str] = []
    for bucket in ("errors", "warnings"):
        for idx, diag in enumerate(report.get(bucket, [])):
            subcode = diag.get("subcode")
            if subcode is None:
                continue
            if subcode not in registry:
                errors.append(f"{bucket}[{idx}]: unregistered subcode {subcode!r}")
            elif diag.get("code") != registry[subcode]:
                errors.append(
                    f"{bucket}[{idx}]: subcode {subcode!r} must map to canonical code "
                    f"{registry[subcode]!r}, got {diag.get('code')!r}"
                )
    return errors


def load_upstream_diagnostic_codes() -> tuple[set[str], str]:
    masked_source = "<sibling>/sculta-lint/src/lib.rs"
    if not UPSTREAM_SCULTA_LINT.is_file():
        return set(PINNED_DIAGNOSTIC_CODES), "pinned fallback (upstream repo not found)"
    text = UPSTREAM_SCULTA_LINT.read_text(encoding="utf-8")
    match = re.search(
        r"pub const fn as_str\(self\) -> &'static str\s*\{\s*match self\s*\{(.*?)\n\s*\}",
        text,
        re.DOTALL,
    )
    if not match:
        raise RuntimeError(f"Could not locate DiagnosticCode::as_str in {masked_source}")
    codes = set(re.findall(r'Self::\w+\s*=>\s*"([A-Z0-9_]+)"', match.group(1)))
    if len(codes) != 25:
        raise RuntimeError(f"Expected 25 upstream DiagnosticCode entries, parsed {len(codes)}")
    return codes, masked_source


def run_negative_self_tests(
    schemas: dict[str, dict[str, Any]],
    budget_example: dict[str, Any],
    truth_example: dict[str, Any],
    subcode_registry: dict[str, str],
) -> list[str]:
    failures: list[str] = []

    # 1. Invalid DiagnosticCode must fail verifier-report schema
    bad_report = {
        "ok": False,
        "strict_failed": True,
        "summary": {"errors": 1, "warnings": 0},
        "errors": [
            {
                "code": "NOT_A_REAL_CODE",
                "severity": "error",
                "message": "Invalid code test",
            }
        ],
    }
    if not validate_instance(
        bad_report, schemas["verifier-report.schema.json"], schemas["verifier-report.schema.json"]
    ):
        failures.append("Negative test 1 failed: invalid DiagnosticCode was accepted")

    # 2. Z-stackup overflow must fail physics check
    overflow_budget = copy.deepcopy(budget_example)
    overflow_budget["z_stackup"].append(
        {"layer_id": "extra_spacer", "nominal_mm": 1.0, "tol_plus_mm": 0.1, "tol_minus_mm": 0.0}
    )
    if not any("Z_STACKUP_OVERFLOW" in e for e in check_budget_physics_and_policy(overflow_budget)):
        failures.append("Negative test 2 failed: Z_STACKUP_OVERFLOW was not detected")

    # 3. O3 openness tier on application_processor must fail policy check
    bad_openness_budget = copy.deepcopy(budget_example)
    bad_openness_budget["security_policy"]["max_openness_tier"]["application_processor"] = "O3"
    if not any(
        "BLOB_POLICY_VIOLATION" in e for e in check_budget_physics_and_policy(bad_openness_budget)
    ):
        failures.append("Negative test 3 failed: O3 application_processor was not rejected")

    # 4. Extra field on Keepout3D must fail mechanical-contract schema
    bad_mech = {
        "schema_version": "0.1.0",
        "contract_id": "mech-test",
        "units": "mm",
        "coord_frame": "right_handed_z_up_pcb_top_center",
        "pcb_thickness_mm": 0.8,
        "board_outline_mm": {"outer_polygon": [[0, 0], [10, 0], [10, 10]]},
        "mounting_holes": [],
        "external_datums": [],
        "keepouts_3d": [
            {
                "refdes": "U1",
                "bbox_mm": [0, 0, 0, 5, 5, 1],
                "layer": "top",
                "unexpected_extra": True,
            }
        ],
        "upstream_meta_sha256": {},
    }
    if not validate_instance(
        bad_mech,
        schemas["mechanical-contract.schema.json"],
        schemas["mechanical-contract.schema.json"],
    ):
        failures.append("Negative test 4 failed: extra Keepout3D property was accepted")

    # 5. Impossible power-profile runtime must fail battery energy check
    bad_power_budget = copy.deepcopy(budget_example)
    bad_power_budget["power_profiles"].append(
        {
            "state": "impossible_burst",
            "avg_power_mw": 5000.0,
            "min_runtime_hours": 10.0,
        }
    )
    if not any(
        "POWER_BUDGET_OVERFLOW" in e for e in check_budget_physics_and_policy(bad_power_budget)
    ):
        failures.append("Negative test 5 failed: POWER_BUDGET_OVERFLOW was not detected")

    # 6. Unregistered subcode must fail CONTRACT.md subcode registry check
    bad_subcode_report = {
        "ok": False,
        "strict_failed": True,
        "summary": {"errors": 1, "warnings": 0},
        "errors": [
            {
                "code": "ERC_ERROR",
                "subcode": "TOTALLY_MADE_UP_SUBCODE",
                "severity": "error",
                "message": "Unregistered subcode test",
            }
        ],
    }
    if not check_report_subcodes(bad_subcode_report, subcode_registry):
        failures.append("Negative test 6 failed: unregistered subcode was accepted")

    # 7. Unpaired diff_pair_group pin in component-truth must fail invariant check
    bad_truth = copy.deepcopy(truth_example)
    bad_truth["pins"] = [
        p for p in bad_truth["pins"] if p.get("diff_polarity") != "N"
    ]
    if not any("DIFF_PAIR_UNPAIRED" in e for e in check_component_truth_invariants(bad_truth)):
        failures.append("Negative test 7 failed: unpaired diff_pair_group was accepted")

    # 8. Core silicon blob exception above B1 must fail policy check
    bad_blob_budget = copy.deepcopy(budget_example)
    bad_blob_budget["security_policy"].setdefault("allowed_blob_exceptions", []).append(
        {
            "role": "application_processor",
            "blob_name_pattern": "mali_csffw*",
            "max_severity": "B3",
            "adr_ref": "ADR-BAD",
            "justification": "Should be rejected by core B1 ceiling",
        }
    )
    if not any(
        "BLOB_POLICY_VIOLATION" in e for e in check_budget_physics_and_policy(bad_blob_budget)
    ):
        failures.append("Negative test 8 failed: B3 application_processor blob exception was accepted")

    return failures


def main() -> int:
    errors: list[str] = []
    schemas: dict[str, dict[str, Any]] = {}

    # 1. Load & validate schemas
    for name in EXPECTED_SCHEMAS:
        path = SCHEMAS_DIR / name
        if not path.is_file():
            errors.append(f"Missing schema: {path}")
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("$schema") != DRAFT_2020_12:
            errors.append(f"{name}: $schema must be {DRAFT_2020_12!r}")
        if not str(data.get("$id", "")).startswith("https://cellphone-greenfield.local/schemas/"):
            errors.append(f"{name}: invalid or missing $id")
        struct_errs = check_schema_structure(data, data)
        if struct_errs:
            errors.extend(f"{name}: {e}" for e in struct_errs)
        schemas[name] = data

    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(f"[PASS] Loaded and validated {len(schemas)} Draft 2020-12 JSON Schemas")

    # 2. Validate examples (assert 6/6 schema coverage)
    if set(EXAMPLE_SCHEMA_MAP.values()) != set(EXPECTED_SCHEMAS):
        uncovered = sorted(set(EXPECTED_SCHEMAS) - set(EXAMPLE_SCHEMA_MAP.values()))
        extra = sorted(set(EXAMPLE_SCHEMA_MAP.values()) - set(EXPECTED_SCHEMAS))
        print(
            f"ERROR: Example coverage mismatch: uncovered={uncovered}, extra={extra}",
            file=sys.stderr,
        )
        return 1

    loaded_examples: dict[str, dict[str, Any]] = {}
    for ex_name, schema_name in EXAMPLE_SCHEMA_MAP.items():
        ex_path = EXAMPLES_DIR / ex_name
        if not ex_path.is_file():
            errors.append(f"Missing example: {ex_path}")
            continue
        ex_data = json.loads(ex_path.read_text(encoding="utf-8"))
        loaded_examples[ex_name] = ex_data
        schema = schemas[schema_name]
        ex_errs = validate_instance(ex_data, schema, schema)
        if ex_errs:
            errors.extend(f"{ex_name} vs {schema_name}: {e}" for e in ex_errs)

    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(f"[PASS] Validated {len(loaded_examples)} example payloads against their schemas")

    # 2b. Validate any live Phase 0 sourcing PartRecord snapshots against part-record.schema.json
    phase0_dir = EXAMPLES_DIR / "phase0-sourcing"
    phase0_files = sorted(phase0_dir.glob("*.part-record.json")) if phase0_dir.is_dir() else []
    if phase0_files:
        part_schema = schemas["part-record.schema.json"]
        for p_path in phase0_files:
            p_data = json.loads(p_path.read_text(encoding="utf-8"))
            p_errs = validate_instance(p_data, part_schema, part_schema)
            if p_errs:
                errors.extend(f"phase0-sourcing/{p_path.name}: {e}" for e in p_errs)
        if errors:
            for e in errors:
                print(f"ERROR: {e}", file=sys.stderr)
            return 1
        print(
            f"[PASS] Validated {len(phase0_files)} live Phase 0 sourcing PartRecord snapshots"
        )

    # 3. Physics & policy checks on phone-v1.budget.json
    budget = loaded_examples["phone-v1.budget.json"]
    budget_errs = check_budget_physics_and_policy(budget)
    if budget_errs:
        for e in budget_errs:
            print(f"ERROR: phone-v1.budget.json: {e}", file=sys.stderr)
        return 1
    z_nom = sum(layer["nominal_mm"] for layer in budget["z_stackup"])
    z_tol = sum(layer["tol_plus_mm"] for layer in budget["z_stackup"])
    mass_sum = sum(sub["mass_g"] for sub in budget["mass_budget"]["subsystems"])
    energy_mwh = budget["battery"]["min_capacity_mah"] * budget["battery"]["nominal_v"]
    print(
        f"[PASS] Budget physics/policy checks "
        f"(Z={z_nom:.2f}+{z_tol:.2f}={z_nom + z_tol:.2f} mm <= {budget['envelope']['z_max_mm']:.2f} mm, "
        f"mass={mass_sum:.1f} g <= {budget['mass_budget']['max_g']:.1f} g, "
        f"battery={energy_mwh:.0f} mWh, AP/RoT/EC <= O1)"
    )

    # 4. Component truth differential-pair invariants
    truth = loaded_examples["sample-component-truth.json"]
    truth_errs = check_component_truth_invariants(truth)
    if truth_errs:
        for e in truth_errs:
            print(f"ERROR: sample-component-truth.json: {e}", file=sys.stderr)
        return 1
    diff_groups = sorted({p["diff_pair_group"] for p in truth["pins"] if "diff_pair_group" in p})
    print(
        f"[PASS] Component truth invariants ({len(truth['pins'])} pins, "
        f"{len(diff_groups)} complete diff pair(s): {', '.join(diff_groups) or 'none'})"
    )

    # 5. Upstream sculta-lint DiagnosticCode parity
    upstream_codes, source_desc = load_upstream_diagnostic_codes()
    schema_codes = set(
        schemas["verifier-report.schema.json"]["$defs"]["diagnostic_code"]["enum"]
    )
    if schema_codes != upstream_codes:
        missing = sorted(upstream_codes - schema_codes)
        extra = sorted(schema_codes - upstream_codes)
        print(
            f"ERROR: DiagnosticCode mismatch vs {source_desc}: missing={missing}, extra={extra}",
            file=sys.stderr,
        )
        return 1
    print(f"[PASS] DiagnosticCode parity: {len(schema_codes)}/25 exact match ({source_desc})")

    # 6. CONTRACT.md subcode registry parity + sample verifier report subcode check
    subcode_registry, subcode_errs = load_contract_subcodes()
    for subcode, canonical_code in sorted(subcode_registry.items()):
        if canonical_code not in upstream_codes:
            subcode_errs.append(
                f"Subcode {subcode!r} maps to unknown canonical code {canonical_code!r}"
            )
    report_subcode_errs = check_report_subcodes(
        loaded_examples["sample-verifier-report.json"], subcode_registry
    )
    subcode_errs.extend(
        f"sample-verifier-report.json: {err}" for err in report_subcode_errs
    )
    if subcode_errs:
        for e in subcode_errs:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(
        f"[PASS] CONTRACT.md subcode registry parity: "
        f"{len(subcode_registry)}/{EXPECTED_SUBCODE_COUNT} unique subcodes mapped to canonical DiagnosticCodes"
    )

    # 7. Negative self-tests
    neg_failures = run_negative_self_tests(schemas, budget, truth, subcode_registry)
    if neg_failures:
        for f in neg_failures:
            print(f"ERROR: {f}", file=sys.stderr)
        return 1
    print("[PASS] Negative self-tests passed (8/8 rejected invalid inputs)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
