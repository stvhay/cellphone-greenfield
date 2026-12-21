.PHONY: check validate audit audit-json

check: validate
	python3 scripts/audit_tooling.py --summary

validate:
	python3 scripts/validate_schemas.py

audit:
	python3 scripts/audit_tooling.py

audit-json:
	python3 scripts/audit_tooling.py --json
