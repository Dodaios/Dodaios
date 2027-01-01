# Tracker

T01 to T05, T09, T10, T15 and T16 done (T11 and T12 partly); every other task pending.

| ID | Task | Deps | Status |
|---|---|---|---|
| [T01](t01.md) | Confirm brownfield integration and baseline | — | done ([baseline](../baseline.md)) |
| [T02](t02.md) | Implement shared receipt and generation contract | T01 | done |
| [T03](t03.md) | Implement encrypted profile persistence and revocation | T01 | done |
| [T04](t04.md) | Implement optional pinned speaker model worker | T01 | done |
| [T05](t05.md) | Implement enrollment and calibrated multi-speaker scorer | T03, T04 | done |
| [T06](t06.md) | Bind speaker hint to the voice session and per-speaker memory | T05 | pending |
| [T07](t07.md) | Build voice settings and consent UX | T05, T06 | pending |
| [T08](t08.md) | Calibrate identity and verify privacy gates | T07, T27 | pending |
| [T09](t09.md) | Implement bounded Pilot stream parser | T01 | done |
| [T10](t10.md) | Integrate Pilot into existing POAV observation/lease | T02, T09 | done |
| [T11](t11.md) | Enforce exact desktop approvals and protected surfaces | T10 | pending |
| [T12](t12.md) | Implement desktop cancellation and human takeover | T10 | pending |
| [T13](t13.md) | Integrate Pilot mode UX and provider streaming | T11, T12 | pending |
| [T14](t14.md) | Benchmark and regression test desktop Pilot | T13 | pending |
| [T15](t15.md) | Create isolated native grant and pairing challenge | T01, T02 | done |
| [T16](t16.md) | Expose narrow native session and receipt API | T15 | done |
| [T17](t17.md) | Scaffold optional Android app and secure pairing | T15 | pending |
| [T18](t18.md) | Implement Android native session and disconnect UI | T16, T17 | pending |
| [T19](t19.md) | Implement deterministic native Android commands | T17 | pending |
| [T20](t20.md) | Implement foreground Android voice and optional model gate | T18 | pending |
| [T21](t21.md) | Implement explicit Android accessibility session | T17, T02 | pending |
| [T22](t22.md) | Implement Android local risk and confirmation policy | T21 | pending |
| [T23](t23.md) | Integrate Android Pilot UX and approved planning link | T18, T22 | pending |
| [T24](t24.md) | Validate native app on emulator and physical device | T19, T20, T23 | pending |
| [T25](t25.md) | Integrate diagnostics, rollback and cross-surface regressions | T08, T14, T24 | pending |
| [T26](t26.md) | Independent review and release evidence | T25 | pending |
| [T27](t27.md) | Recognize the erase-my-voice command | T03, T06 | pending |
