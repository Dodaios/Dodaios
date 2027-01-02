# Tasks — limit-resume-provider-picker

Compact breakdown; `tasks.json` is the machine contract. Each task cites the ACs in `spec.md` it satisfies.

| Id | Layer | Title | Deps | ACs |
|---|---|---|---|---|
| P1 | domain | Rank accounts and build provider rows | - | AC-02, AC-06, AC-07, AC-08, AC-09 |
| P2 | app | Emit the picker block and extended legacy spec on the card | P1 | AC-01, AC-02b, AC-11 |
| P3 | app | Preview a provider with a fresh read and its models | P1 | AC-03, AC-03b, AC-13 |
| P4 | app | Apply a final decision with re-validation, first answer wins | P2, P3 | AC-04, AC-05, AC-10, AC-11, AC-12, AC-13 |
| P5 | docs | Backend phrases for the new card text in four locales | P2 | AC-14 |
| P6 | ui | Two-step LimitResumeCard in the web frontend | P3, P4 | AC-01, AC-02, AC-02b, AC-03, AC-03b, AC-06, AC-09, AC-11, AC-13, AC-14 |
