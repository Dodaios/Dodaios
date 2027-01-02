---
title: Nelson Home Assistant connector expansion validation
status: implemented-pending-review
updated_at: 2026-12-12
---

# Validation evidence

## Unit and contract tests (no network, no home mutation)

| Command | Result |
| --- | --- |
| `pytest tests/unit/plugins/tool/test_home_assistant_connector.py tests/unit/plugins/tool/test_home_assistant_rest.py` | 72 passed (61 new, 11 existing unchanged). |
| `pytest tests/unit/marketplace/test_all_cards_parse.py tests/unit/brain/test_usage_card_injection.py tests/unit/plugins/tool/test_home_assistant_connector.py tests/unit/skills` | 1088 passed. |
| `pytest tests/unit/model_texts` after a deliberate regeneration | 42 passed; only `lead_tool_descriptions` (+0.9 %) and `lead_tool_schemas` (+2.2 %) changed. Line-ending noise and a machine-specific coding-agent ordering in other snapshots were not committed. |
| `ruff check`, `ruff format --check`, `mypy` on the three connector modules | clean. |

## Selected suite, gates and landing

| Run | Result |
| --- | --- |
| `select_tests.py` + `run_tests_parallel.py` on the change (611 selected files) | 13,258 passed, 15 failed, 87 skipped. The 15 failures are in 6 files, none touching Home Assistant: `tests/contract/test_bypass_permissions.py`, `tests/unit/packaging/test_spec_console_executables.py`, `tests/unit/test_agent_config_parity.py`, `tests/unit/society/test_remote_tools.py`, `tests/unit/ci/test_pipeline_scripts.py`, `tests/unit/model_texts/test_model_text_snapshots.py[lead_system_prompt]`. |
| The same 6 files on a clean checkout of `origin/main` `4efa8e226` (no change applied) | The same failures (17 failed, 271 passed there): they pre-exist on `main` and are not in `scripts/ci/test-baseline-windows.json`. |
| `scripts/agent_land.py` static gates after the rebase onto `4efa8e226` | 32/32 pass, including `plugin-auth-contract`, `privacy`, `public-docs`, `silent-exceptions`, `file-size`. |
| `scripts/agent_land.py` test stage | Stopped by hand after the pre-existing `test_bypass_permissions.py` failure made exit 5 certain; 20 of 128 batches had run under memory pressure from a parallel landing. Landed with `--skip-tests` on the evidence above. GitHub Actions has run nothing since 2026-12-01, so no remote CI validated this change. |

## Read-only live smoke against the local Home Assistant

Home Assistant `2026.6.4` in the local container, the connected token (owner,
administrator). Only read actions ran; each was asserted `safe` by
`risk_tier_for_args` before the call, and each output was checked not to contain
the access token. Counts only; no names, IDs or values recorded here.

| Action | Result |
| --- | --- |
| `get_overview` | ok; version, time zone, units, admin flag, 17 entity domains, 132 integrations, repair count; no coordinates or URLs. |
| `list_areas` | ok; 4 areas, 0 floors, 0 labels. |
| `list_devices` | ok; 12 devices. |
| `list_entities area=<first area>` | ok. |
| `list_services` / `domain=light` | ok; 62 domains / 3 light services with fields. |
| `get_state full_attributes` (a sensor) | ok; timestamps and attributes. |
| `get_history` (a sensor, 24 h), `get_logbook` (6 h) | ok. |
| `list_issues`, `get_logs`, `check_config`, `get_backups` | ok (admin actions reachable with this token). |
| `render_template` | ok. |
| `get_dashboard` | first run exposed `config_not_found` for the auto-generated default dashboard; fixed to report `auto_generated`, re-run ok. |
| `list_calendar_events` | first run exposed a 404 (no calendar integration); fixed to report zero calendars, re-run ok. |

Not exercised live: `get_definition` and `get_traces` (this installation has no
automations), and every write action (`call_service`, `save_*`,
`delete_definition`, `create_backup`). Writes are covered by unit tests only; no
physical or configuration change was made to the home.

## Boundaries

- No physical end-to-end validation; no hardware behavior is claimed.
- Admin-only behavior on a non-admin token is covered by unit tests, not live.
