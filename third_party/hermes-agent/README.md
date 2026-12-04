# hermes-agent (adapted portions)

Upstream: <https://github.com/NousResearch/hermes-agent>, pinned at commit
`e473f5a`. License: MIT, Copyright (c) 2025 Nous Research — the full text is
in [`LICENSE`](LICENSE) next to this file.

Dodaios adapts a few well-separated parts of that project for its
agents (prompt texts, small data structures, guard patterns). Every adapted
block carries a header comment naming the upstream file, the commit and the
license. No upstream file is vendored unchanged, and the agent runtime itself
is not taken from upstream.

| Dodaios file | Upstream source |
| --- | --- |
| `dodaios/society/conversation.py` (`SUMMARY_SYSTEM`) | `agent/context_compressor.py` (structured summary sections) |
| `dodaios/society/review.py` (`_SYSTEM`) | `agent/background_review.py` (skill-update order, "do not capture" list) |
| `dodaios/society/skill_lifecycle.py` | `agent/curator.py` (`apply_automatic_transitions`), `tools/skill_usage.py` |
| `dodaios/ui/web/frontend/src/components/society/AgentSymbol.tsx` | `apps/desktop/src/plugins/hermes-bots/avatar.tsx` (`@ 4a2bd7406ee3e09bd30a42cf9a7b970aac6edf9e`, flat bot silhouettes and eye placement) |
