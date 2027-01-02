---
status: Living
updated_at: "2026-12-12"
---

# Context & Glossary — devin-queue-auto-retry

Extends [devin-agent CONTEXT](../devin-agent/CONTEXT.md) (Devin, Devin Cloud, Devin CLI, Devin
sign-in, credit, folder trust, person, remote viewer, thread, turn) and
[limit-auto-resume CONTEXT](../limit-auto-resume/CONTEXT.md) (usage limit, reset time, pending
resume, deferred question card). Per-feature terms below win on conflict.

## Glossary

| Term | Meaning |
|---|---|
| **Devin queue** | Devin's own waiting line (Devin service or CLI side) where a request goes when the account's allowance is spent or capacity is short, to run when capacity returns. NOT Dodaios's pending resume. |
| **Continuation** | The app-authored message that tells the agent to go on where it stopped (the limit-auto-resume resume prompt). It lands without a bubble from the person. |
| **Auto-retry** | The default choice on a Devin limit card, already running when the card appears: send the continuation again every 30 seconds until one try goes through. Wait, another provider or No on the card stops it. |
| **Try** | One real send to Devin during an auto-retry: the continuation, or, once the person wrote in the thread, the person's waiting message(s) in its place. It ends as: went through (the auto-retry ends); refused for spent allowance (the next try follows after 30 s); queued by Devin (counts as in flight until Devin runs or refuses it, so no new try is sent); or failed for another reason (the auto-retry stops). |
| **Progress state** | What the limit card becomes while the auto-retry runs: try count, next try time, and a "Stop retrying" choice. Not a second question. |
| **Devin thread** | A Dodaios thread whose coding agent is Devin or Devin Cloud. NOT the Devin conversation, which is Devin's own record. |
| **Went through** | Devin accepted the try and answered in the conversation. Ends the auto-retry. |
| **On-demand credit** | Usage Devin charges beyond the plan's included quota, for example when auto-reload is on. Dodaios warns about it and never turns it on. |
