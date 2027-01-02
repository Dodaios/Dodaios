# T2 — Wire Nelson parity lists and verify suites

- Add `"nelson"` to `DEFAULT_PETS` in `dodaios/society/companion.py`.
- Add `"nelson"` to `DEFAULT_PETS` in `dodaios/ui/web/frontend/src/components/society/companion/appearance.ts`.
- Add `"nelson"` to `EXPECTED_PETS` in `tests/unit/ui/pets/test_builtin_pets.py`.
- Run Python pet/society tests, frontend pet/companion tests, `tsc -b`, `ruff`, `git diff --check`, and `run_gates.py --base origin/main`.
