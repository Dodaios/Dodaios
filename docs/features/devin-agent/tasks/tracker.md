# Tracker — devin-agent

| # | Task | Layer | Owner | Estimate | Blocked by | Status | Step |
|---|---|---|---|---|---|---|---|
| T01 | Register and install the Devin CLI | wiring | Tech Lead | M | — | done | COMMIT |
| T02 | Connect the shared Devin account | app | Tech Lead | M | T01 | done | COMMIT |
| T03 | Persist Devin thread and folder state | migration | Tech Lead | M | — | done | COMMIT |
| T04 | Gate local Devin on folder trust | domain | Tech Lead | M | T03 | done | COMMIT |
| T05 | Drive a local Devin turn over ACP | app | Tech Lead | M | T01, T04 | done | COMMIT |
| T06 | Apply Devin models, modes and approval requests | app | Tech Lead | M | T05, T03 | done | COMMIT |
| T07 | Check git state and local-history consent | domain | Tech Lead | M | T03 | done | COMMIT |
| T08 | Start or resume one Cloud session per thread | app | Tech Lead | M | T05, T07 | done | COMMIT |
| T09 | Watch a quiet Cloud relay | app | Tech Lead | M | T08, T03 | done | COMMIT |
| T10 | Stop local work and cancel a Cloud reply | app | Tech Lead | M | T05, T08, T09 | done | COMMIT |
| T11 | Resume conversations and guard handoff | app | Tech Lead | M | T08, T06 | done | COMMIT |
| T12 | Expose Devin state and gate answers | ports | Tech Lead | M | T04, T07, T08 | done | COMMIT |
| T13 | Show install and account connection in the UI | ui | Tech Lead | M | T01, T02 | in_progress | Dev preview pending |
| T14 | Show local mode, model and folder controls | ui | Tech Lead | M | T06, T04 | in_progress | Dev preview pending |
| T15 | Build folder trust and Cloud send dialogs | ui | Tech Lead | M | T12 | done | COMMIT |
| T16 | Render Cloud turn and Stop notices | ui | Tech Lead | M | T09, T10, T11 | in_progress | Dev preview pending |
| T17 | Verify platform, locale and paid-call safety | tests | Tech Lead | M | T13, T14, T15, T16, T19 | in_progress | Dev preview and owner-account acceptance pending |
| T19 | Render Devin approval cards | ui | Tech Lead | M | T06, T09 | in_progress | Dev preview pending |
| T18 | Run bounded owner-account acceptance | tests | Tech Lead | M | T17 | in_progress | Bounded turns recorded; Cloud answer and remaining UI acceptance unresolved |

**Total:** 19 tasks.
