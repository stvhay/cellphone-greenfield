.PHONY: venv check validate hygiene hygiene-self-test cad test-tools phase3-dry-run phase4a-check phase4a-bom-check phase4a-plates phase4a-plates-offline phase4a-plates-self-test phase4a-stage-a-check phase4a-kicad-check phase4a-kicad-self-test phase4a-kicad-remote phase4a-release-check phase4a-release-self-test phase4a-gate1-check phase4a-gate1-self-test prefab-sw-check phase4a-smoke-remote audit audit-remote audit-json smoke-remote rf-smoke-remote thermal-smoke-remote ee-smoke-remote fw-smoke-remote

CARGO_RUN := $(shell if command -v rustc >/dev/null 2>&1; then echo "cargo"; else echo "nix develop --command cargo"; fi)

venv:
	uv sync --frozen

check: validate hygiene
	python3 scripts/audit_tooling.py --summary

validate:
	python3 scripts/validate_schemas.py

hygiene:
	python3 scripts/check_repo_hygiene.py

hygiene-self-test:
	python3 scripts/check_repo_hygiene.py --self-test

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

phase4a-kicad-remote:
	python3 scripts/check_phase4a_kicad.py --remote

phase4a-release-check:
	python3 scripts/check_phase4a_release.py

phase4a-release-self-test:
	python3 scripts/check_phase4a_release.py --self-test

phase4a-gate1-check:
	python3 scripts/check_gate1_review_pack.py

phase4a-gate1-self-test:
	python3 scripts/check_gate1_review_pack.py --self-test

prefab-sw-check:
	$(CARGO_RUN) build --quiet --manifest-path tools/Cargo.toml -p sec-arch-mcp -p fw-hil-mcp -p ee-verify-mcp
	python3 -O scripts/check_prefab_sw_track.py

phase4a-smoke-remote:
	@set -e; \
	out_ee=$$(mktemp); out_th=$$(mktemp); out_fw=$$(mktemp); trap "rm -f $$out_ee $$out_th $$out_fw" EXIT; \
	truth_args=""; for f in designs/phase4a-carrier/truths/*.component-truth.json; do truth_args="$$truth_args --truth $$f"; done; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p ee-verify-mcp -- eval designs/phase4a-carrier/electrical-intent.json $$truth_args --budget designs/phase4a-carrier/phone-budget.json --run-ngspice --json > "$$out_ee"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="ngspice", r.get("facts"); print("[PASS] phase4a-smoke-remote ee-verify-mcp (ngspice, exit 0)")' "$$out_ee"; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p thermal-mec-mcp -- eval designs/phase4a-carrier/mechanical-contract.json --budget designs/phase4a-carrier/phone-budget.json --intent designs/phase4a-carrier/electrical-intent.json $$truth_args --run-elmer --json > "$$out_th"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="ElmerSolver", r.get("facts"); print("[PASS] phase4a-smoke-remote thermal-mec-mcp (ElmerSolver, exit 0)")' "$$out_th"; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p fw-hil-mcp -- eval designs/phase4a-carrier/electrical-intent.json $$truth_args --run-hil --json > "$$out_fw"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="dtc+qemu+renode", r.get("facts"); print("[PASS] phase4a-smoke-remote fw-hil-mcp (dtc+qemu+renode, exit 0)")' "$$out_fw"

phase3-dry-run:
	@set -e; \
	out=$$(mktemp); trap "rm -f $$out" EXIT; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p phone-orch -- eval examples/phone-v1.budget.json --intent examples/sample-electrical-intent.json --mech examples/sample-mechanical-contract.json --truth examples/sample-component-truth.json --part examples/sample-part-record.json --json > "$$out"; \
	cat "$$out"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("ok") is True and r.get("strict_failed") is False, r; assert "tool" not in r and "errors" not in r and "warnings" not in r, r; expected=["dfm-compliance-mcp","ee-verify-mcp","fw-hil-mcp","rf-mcp","sec-arch-mcp","thermal-mec-mcp"]; got=sorted(r.get("facts",{}).get("verifiers_run",[])); assert got==expected, got; print("[PASS] phase3-dry-run: phone-orch evaluated all 6 native verifiers cleanly (exit 0, silent)")' "$$out"

audit:
	python3 scripts/audit_tooling.py

audit-remote:
	python3 scripts/audit_tooling.py --remote

smoke-remote:
	./scripts/run_remote_solver.sh --smoke

rf-smoke-remote:
	@set -e; \
	out=$$(mktemp); trap "rm -f $$out" EXIT; \
	rc=0; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p rf-mcp -- eval examples/sample-electrical-intent.json --mech examples/sample-mechanical-contract.json --budget examples/phone-v1.budget.json --run-openems --no-strict --json > "$$out" || rc=$$?; \
	cat "$$out"; \
	if [ "$$rc" -ne 0 ] && [ "$$rc" -ne 3 ]; then exit "$$rc"; fi; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="openEMS"; print("[PASS] rf-smoke-remote: live openEMS report valid against verifier-report.schema.json (exit "+sys.argv[2]+")")' "$$out" "$$rc"

thermal-smoke-remote:
	@set -e; \
	out=$$(mktemp); trap "rm -f $$out" EXIT; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p thermal-mec-mcp -- eval examples/sample-mechanical-contract.json --budget examples/phone-v1.budget.json --intent examples/sample-electrical-intent.json --run-elmer --json > "$$out"; \
	cat "$$out"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="ElmerSolver", r.get("facts"); print("[PASS] thermal-smoke-remote: live ElmerSolver report valid against verifier-report.schema.json (exit 0)")' "$$out"

ee-smoke-remote:
	@set -e; \
	out=$$(mktemp); trap "rm -f $$out" EXIT; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p ee-verify-mcp -- eval examples/sample-electrical-intent.json --truth examples/sample-component-truth.json --budget examples/phone-v1.budget.json --run-ngspice --json > "$$out"; \
	cat "$$out"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="ngspice", r.get("facts"); print("[PASS] ee-smoke-remote: live ngspice report valid against verifier-report.schema.json (exit 0)")' "$$out"

fw-smoke-remote:
	@set -e; \
	out=$$(mktemp); trap "rm -f $$out" EXIT; \
	$(CARGO_RUN) run --quiet --manifest-path tools/Cargo.toml -p fw-hil-mcp -- eval examples/sample-electrical-intent.json --truth examples/sample-component-truth.json --run-hil --json > "$$out"; \
	cat "$$out"; \
	python3 -c 'import json,sys; sys.path.insert(0,"scripts"); import validate_schemas as vs; s=json.load(open("schemas/verifier-report.schema.json")); r=json.load(open(sys.argv[1])); reg,re=vs.load_contract_subcodes(); errs=re+vs.validate_instance(r,s,s)+vs.check_report_subcodes(r,reg); assert not errs, errs; assert r.get("facts",{}).get("solver_backend")=="dtc+qemu+renode", r.get("facts"); print("[PASS] fw-smoke-remote: live dtc+qemu+renode report valid against verifier-report.schema.json (exit 0)")' "$$out"

audit-json:
	python3 scripts/audit_tooling.py --json

.PHONY: phase4a-revb-stage-a-check phase4a-revb-kicad-check phase4a-revb-kicad-self-test phase4a-revb-check phase4a-revb-release-check phase4a-revb-release-self-test

phase4a-revb-stage-a-check:
	python3 -O scripts/check_phase4a_revb_stage_a.py

phase4a-revb-kicad-check:
	python3 -O scripts/check_phase4a_revb_kicad.py --offline

phase4a-revb-kicad-self-test:
	python3 -O scripts/check_phase4a_revb_kicad.py --offline --self-test

phase4a-revb-check: phase4a-revb-stage-a-check phase4a-revb-kicad-check phase4a-revb-kicad-self-test
	uv run --frozen python scripts/audit_revb_copper_physics.py --self-test
	python3 -O scripts/run_phase4a_revb_solvers.py --dry-run
	python3 -O scripts/run_phase4a_revb_solvers.py --self-test

phase4a-revb-release-check:
	uv run --frozen python -O scripts/check_phase4a_revb_release.py

phase4a-revb-release-self-test:
	uv run --frozen python -O scripts/check_phase4a_revb_release.py --self-test
