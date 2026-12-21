.PHONY: check validate audit audit-knuth audit-json cad

check: validate
	python3 scripts/audit_tooling.py --summary

validate:
	python3 scripts/validate_schemas.py

cad:
	python3 scripts/build_mcad_proof.py

audit:
	python3 scripts/audit_tooling.py

audit-knuth:
	python3 scripts/audit_tooling.py --knuth

audit-json:
	python3 scripts/audit_tooling.py --json
