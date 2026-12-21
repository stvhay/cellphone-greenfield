.PHONY: check validate cad test-tools audit audit-knuth audit-json smoke-knuth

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

audit:
	python3 scripts/audit_tooling.py

audit-knuth:
	python3 scripts/audit_tooling.py --knuth

smoke-knuth:
	./scripts/run_knuth_solver.sh --smoke

audit-json:
	python3 scripts/audit_tooling.py --json
