.PHONY: check validate cad test-tools audit audit-knuth audit-json smoke-knuth rf-smoke-knuth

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

audit-json:
	python3 scripts/audit_tooling.py --json
