---
name: test-dodaios
description: >-
  Run end-to-end Dodaios QA verification for Live Calls (Google & OpenAI),
  Chat mode, and the isolated Dodaios Dev WebView UI. Use whenever a coding
  agent finishes building a Chat or Live-Call feature, or when the user asks
  to test Dodaios end-to-end.
---

# Test Dodaios End-to-End (`scripts/dodaios_qa.py`)

This skill drives the Dodaios QA harness (`dodaios/qa/`) against the isolated
**Dodaios Dev** instance (`data-dev/`, ports +100). It NEVER touches the live
Dodaios desktop app (`data/`).

## Quick Commands

```bash
# List all registered scenarios
python scripts/dodaios_qa.py --list

# Fast zero-quota invariant check (always safe in CI / pre-commit)
python scripts/dodaios_qa.py --mode fast --provider all

# Real Live-Call + Chat + UI test against Google and OpenAI on Dodaios Dev
python scripts/dodaios_qa.py --mode live --provider google,openai --surface all

# Targeted feature check
python scripts/dodaios_qa.py --mode live --surface chat --filter draft
python scripts/dodaios_qa.py --mode live --surface live --provider google --tag honesty

# Continuous scheduled watchdog (every 60 minutes)
python scripts/dodaios_qa.py --mode live --provider google,openai --interval 60
```

## Testing a Newly Built Feature

1. Start or reload **Dodaios Dev** (`python scripts/dev_preview.py <PR>` or `scripts/run-dev.bat`).
2. Add a declarative YAML scenario in `tests/qa_scenarios/` describing:
   - `surface`: `live`, `chat`, or `ui`
   - `providers`: `[google, openai]`
   - `turns`: user prompt, `expect_tools`, `forbid_tools`, `expect_contains`, `forbid_contains`, `max_latency_ms`, `require_honesty: true`
3. Run `python scripts/dodaios_qa.py --mode live --filter <your-scenario-id>`.
4. Inspect the generated report in `logs/dodaios_qa/<run_id>/`:
   - `report.md` — human-readable summary with Tool-Diff, latency, and failure reasons
   - `report.html` — visual dashboard
   - `report.json` — machine-readable verdict
   - `screenshots/` — WebView PNG captured automatically on every UI failure
