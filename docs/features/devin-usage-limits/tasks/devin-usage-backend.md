# Task: Devin usage backend (`dodaios/agent_usage.py`)

- Decode signed 64-bit varints and IEEE-754 doubles from `PlanStatus`.
- Treat omitted proto3 zero remaining percents as `0%` remaining (`100%` used, `critical`) when the quota is not hidden and has a positive reset timestamp or `billing_strategy == 2`.
- Use `kind="session"` (`1440` min) for daily quota and emit optional ACU/dollar total windows.
- Add unit tests in `tests/unit/test_agent_usage.py`.
