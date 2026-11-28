---
status: Living
updated_at: "2026-11-28"
---

# Domain Context — devin-agent

## Glossary

- Devin — the coding agent made by Cognition, offered in a thread's agent picker as one entry that works on the computer where Dodaios runs, on the thread's project folder. NOT Devin Cloud, and NOT Devin Desktop, Cognition's code editor, which Dodaios does not drive.
- Devin Cloud — the second picker entry: the same agent working in a Devin cloud session on a machine Cognition runs, which keeps running when Dodaios is closed. NOT Devin, which edits the files on the computer running Dodaios.
- Devin CLI — the command-line program Cognition ships for both entries, installed on its own or inside Devin Desktop. Dodaios drives it; it is never rebuilt or bundled by Dodaios.
- Devin sign-in — the person's own login to their Devin account, held by the Devin CLI. Both entries use it. NOT an API key: this feature never asks for one.
- Devin conversation — Devin's own record of one thread's exchange with Devin or with Devin Cloud, which lets the next turn continue where the last one stopped. A thread keeps at most one per entry.
- Cloud session — the Devin Cloud work unit a Devin conversation runs in. It has its own page on Devin's site, uses the account's credit while it works, and can open pull requests.
- Credit — what the person's Devin plan counts usage in (ACUs, quota or on-demand usage, depending on the plan). Dodaios shows what Devin reports and never estimates it.
- Devin mode — what Devin may do without asking in one thread, shared by both Devin entries, one of Devin's own four: reads only (the default), also edits, also what Devin's quick safety check judges safe, or everything. NOT the permission steps the other coding agents use.
- Folder trust — the person's remembered acceptance that a project folder's own Devin settings (tools it starts, commands it allows) may take effect on the computer running Dodaios. Asked before Devin works there, and asked again when those settings change. NOT asked for Devin Cloud.
- Person — someone using Dodaios on the computer where it runs, as in the rest of the product.
- Remote viewer — someone using Dodaios from another device than the one it runs on, including any use of a server with no screen.
- Thread — a Dodaios conversation with a coding agent, tied to a project folder, where the person can change the coding agent between turns.
- Turn — one message from the person and the agent's work on it, which ends when the agent finishes, asks the person a question, fails, or is stopped. An approval request keeps the turn open. A Devin Cloud turn also ends after 10 minutes with no news, while its cloud session may go on working.
