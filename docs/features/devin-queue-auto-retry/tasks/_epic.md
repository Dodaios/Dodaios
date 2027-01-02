# Tasks — devin-queue-auto-retry

Compact breakdown; `tasks.json` is the machine contract. Each task cites the ACs in `spec.md` it satisfies.

| Id | Layer | Title | Deps | ACs |
|---|---|---|---|---|
| D1 | domain | Classify a Devin try outcome | - | AC-02, AC-09, AC-10, AC-11 |
| D2 | infra | Persist retry state on the pending record | - | AC-08 |
| D3 | app | Arm retry by default on Devin limits and absorb refused turns | D1, D2 | AC-01, AC-11, AC-12 |
| D4 | app | Run the 30 s retry loop, one try in flight | D3 | AC-02, AC-06, AC-09, AC-10b |
| D5 | app | Carry the person's message on the retry | D4 | AC-04 |
| D6 | app | Progress state, credit warning and Stop on the card | D4 | AC-03, AC-05, AC-07 |
| D7 | app | Restart-proof re-arm with in-doubt reconciliation | D4 | AC-08 |
| D8 | ui | Retry strings in four locales and the progress card in the frontend | D6, P6 | AC-03, AC-05, AC-07, AC-13 |
