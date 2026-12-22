.PHONY: check validate cad test-tools phase3-dry-run phase4a-check phase4a-bom-check phase4a-plates phase4a-plates-offline phase4a-plates-self-test phase4a-stage-a-check phase4a-kicad-check phase4a-kicad-self-test phase4a-kicad-knuth phase4a-release-check phase4a-release-self-test phase4a-smoke-knuth audit audit-knuth audit-json smoke-knuth rf-smoke-knuth thermal-smoke-knuth ee-smoke-knuth fw-smoke-knuth

CARGO_RUN := $(shell if command -v rustc >/dev/null 2>&1; then echo "cargo"; else echo "nix develop --command cargo"; fi)

check: validate
	python3 scripts/audit_tooling.py --summary

validate:
	python3 scripts/validate_schemas.py

cad:
	python3 scripts/build_mcad_proof.py

test-tools:
	$(CARGO_RUN) fmt --manifest-path tools/Cargo.toml --all -- --check
	$(CARGO_RUN) clippy --manifest-path tools/Cargo.toml --workspace --all-targets -- -D warnings
	$(CARGO_RUN) test --manifest-path tools/Cargo.toml --workspace
	python3 scripts/check_sec_arch_oracle.py
	python3 scripts/check_rf_mcp_oracle.py
	python3 scripts/check_thermal_mec_oracle.py
	python3 scripts/check_ee_verify_oracle.py
	python3 scripts/check_fw_hil_oracle.py
	python3 scripts/check_dfm_compliance_oracle.py
	python3 scripts/check_phone_orch_oracle.py
	python3 scripts/check_phase4a_carrier.py

phase4a-check:
	python3 scripts/check_phase4a_carrier.py
	python3 scripts/check_phase4a_bom.py
	python3 scripts/build_phase4a_plates.py --offline

phase4a-bom-check:
	python3 scripts/check_phase4a_bom.py

phase4a-plates:
	python3 scripts/build_phase4a_plates.py --check

phase4a-plates-offline:
	python3 scripts/build_phase4a_plates.py --offline

phase4a-plates-self-test:
	python3 scripts/build_phase4a_plates.py --self-test

phase4a-stage-a-check:
	python3 scripts/check_phase4a_stage_a.py

phase4a-kicad-check:
	python3 scripts/check_phase4a_kicad.py

phase4a-kicad-self-test:
	python3 scripts/check_phase4a_kicad.py --self-test

phase4a-kicad-knuth:
	python3 scripts/check_phase4a_kicad.py --knuth

phase4a-release-check:
	python3 scripts/check_phase4a_release.py

phase4a-release-self-test:
	python3 scripts/check_phase4a_release.py --self-test

phase4a-smoke-knuth:
	@set -e; \
	out_ee=$$(mktemp); out_th=$$(mktemp); out_fw=$$(mktemp); trap "rm -f $$out_ee $$out_th $$out_fw" EXIT; \
	truth_args=""; for f in designs/phase4a-carrier/truths/*.component-truth.json; do truth_args="$$truth_args --truth $$f"; done; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p ee-verify-mcp -- eval designs/phase4a-carrier/electrical-intent.json $$truth_args --budget designs/phase4a-carrier/phone-budget.json --run-ngspice --json > "$$out_ee"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="ngspice", r.get("facts"); print("[PASS] phase4a-smoke-knuth ee-verify-mcp (ngspice, exit 0)")' "$$out_ee"; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p thermal-mec-mcp -- eval designs/phase4a-carrier/mechanical-contract.json --budget designs/phase4a-carrier/phone-budget.json --intent designs/phase4a-carrier/electrical-intent.json $$truth_args --run-elmer --json > "$$out_th"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="ElmerSolver", r.get("facts"); print("[PASS] phase4a-smoke-knuth thermal-mec-mcp (ElmerSolver, exit 0)")' "$$out_th"; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p fw-hil-mcp -- eval designs/phase4a-carrier/electrical-intent.json $$truth_args --run-hil --json > "$$out_fw"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="dtc+qemu+renode", r.get("facts"); print("[PASS] phase4a-smoke-knuth fw-hil-mcp (dtc+qemu+renode, exit 0)")' "$$out_fw"

phase3-dry-run:
	@set -e; \
	out=$$(mktemp); trap "rm -f $$out" EXIT; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p phone-orch -- eval examples/phone-v1.budget.json --intent examples/sample-electrical-intent.json --mech examples/sample-mechanical-contract.json --truth examples/sample-component-truth.json --part examples/sample-part-record.json --json > "$$out"; \
	cat "$$out"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("ok") is True and r.get("strict_failed") is False, r; assert "tool" not in r and "errors" not in r and "warnings" not in r, r; expected=["dfm-compliance-mcp","ee-verify-mcp","fw-hil-mcp","rf-mcp","sec-arch-mcp","thermal-mec-mcp"]; got=sorted(r.get("facts",{}).get("verifiers_run",[])); assert got==expected, got; print("[PASS] phase3-dry-run: phone-orch evaluated all 6 native verifiers cleanly (exit 0, silent)")' "$$out"

audit:
	python3 scripts/audit_tooling.py

audit-knuth:
	python3 scripts/audit_tooling.py --knuth

smoke-knuth:
	./scripts/run_knuth_solver.sh --smoke

rf-smoke-knuth:
	@set -e; \
	out=$$(mktemp); trap "rm -f $$out" EXIT; \
	rc=0; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p rf-mcp -- eval examples/sample-electrical-intent.json --mech examples/sample-mechanical-contract.json --budget examples/phone-v1.budget.json --run-openems --no-strict --json > "$$out" || rc=$$?; \
	cat "$$out"; \
	if [ "$$rc" -ne 0 ] && [ "$$rc" -ne 3 ]; then exit "$$rc"; fi; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="openEMS"; print("[PASS] rf-smoke-knuth: live openEMS report valid against verifier-report.schema.json (exit "+sys.argv[2]+")")' "$$out" "$$rc"

thermal-smoke-knuth:
	@set -e; \
	out=$$(mktemp); trap "rm -f $$out" EXIT; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p thermal-mec-mcp -- eval examples/sample-mechanical-contract.json --budget examples/phone-v1.budget.json --intent examples/sample-electrical-intent.json --run-elmer --json > "$$out"; \
	cat "$$out"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="ElmerSolver", r.get("facts"); print("[PASS] thermal-smoke-knuth: live ElmerSolver report valid against verifier-report.schema.json (exit 0)")' "$$out"

ee-smoke-knuth:
	@set -e; \
	out=$$(mktemp); trap "rm -f $$out" EXIT; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p ee-verify-mcp -- eval examples/sample-electrical-intent.json --truth examples/sample-component-truth.json --budget examples/phone-v1.budget.json --run-ngspice --json > "$$out"; \
	cat "$$out"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="ngspice", r.get("facts"); print("[PASS] ee-smoke-knuth: live ngspice report valid against verifier-report.schema.json (exit 0)")' "$$out"

fw-smoke-knuth:
	@set -e; \
	out=$$(mktemp); trap "rm -f $$out" EXIT; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p fw-hil-mcp -- eval examples/sample-electrical-intent.json --truth examples/sample-component-truth.json --run-hil --json > "$$out"; \
	cat "$$out"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="dtc+qemu+renode", r.get("facts"); print("[PASS] fw-smoke-knuth: live dtc+qemu+renode report valid against verifier-report.schema.json (exit 0)")' "$$out"

audit-json:
	python3 scripts/audit_tooling.py --json
