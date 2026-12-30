# What Dodaios stands for

README direction, December 29, 2026. The [earlier positioning notes](https://github.com/Dodaios/Dodaios/blob/731e3b85885c5cf8fa464262efe813b7882494a9/docs/positioning.md) preserve previous decisions and the history of the technical illustrations. Use the [claims guide](positioning-claims.md) when checking a public statement.

## Who it is for

Developers who already use one or more coding CLIs (Claude Code, Codex, Cursor CLI, OpenCode) and spend too much time babysitting tabs, repeating earlier decisions, and stitching results back together by hand.

## The promise

> **Stop managing your coding agents by hand.**
>
> Dodaios is an open-source desktop app (Windows, macOS, Linux) with one personal assistant above your coding agents. Describe what you need by text or voice. The assistant pulls earlier project decisions, writes repo-grounded briefs for Claude Code, Codex, Cursor CLI, and OpenCode on your own plans, keys, or local models, runs them in parallel, and brings the results back to one chat.

The personal assistant can look up earlier decisions and pass them to coding tools. Long histories are summarized and can miss older wording. [Conversation history](adr/0045-lead-keeps-one-endless-conversation.md) and [recall](lead-recall.md) explain the scope.

## How the README is built

Lead with the core pain point and a concise definition of what Dodaios is, followed by four neutral trust badges, quick navigation links, and the top language bar linking all ten translations above the silent desktop walkthrough. Immediately below the walkthrough, place the official-sources notice, copyable macOS/Linux and Windows install commands, direct desktop installers (with download-verification links), and the standalone `dodaios` launch command.

Follow with concrete mechanisms ("Why Dodaios"), supported coding CLIs and model providers, a three-step quick start (including the one-click Dodaios Playground), and one candid "Good to know" section that answers subscription usage, local vs. cloud data flow, default permission modes, and current beta limits without hedging the opening. Preserve the top language bar and contributor markers.

## Updating the README

Update the README when the maintainer requests it. A feature pull request leaves it alone. The contributors workflow updates its own block across `README.md` and every `docs/i18n/README.*.md`. Keep those markers intact. Use absolute links in the root document and every translation because the root README also appears on the package page.

Whenever `README.md` changes, update all translations in `docs/i18n/` in the same pull request. Run `python scripts/ci/check_readme_i18n_sync.py --base origin/main` (also enforced by `scripts/ci/run_gates.py`) and check both mobile and desktop layouts.

Check claims against the stable build a visitor can install. Read the relevant technical sources and changes since the previous update. Before reusing a benchmark, repeat its commands in [README figures](readme-figures.md), update `assets/readme/results.json` and regenerate plots with `python scripts/readme_figures.py`. Keep the method, task count, uncertainty and date with each result. If a component changed, remake its illustration from the source prompt and verify its labels.

## The five pillars

| What the developer wants | What to show |
| --- | --- |
| Return to an earlier decision | The original exchange and the question that brings it back |
| Explain the goal naturally | [Voice](product/start-here/start-your-first-voice-conversation.md) or chat with the assistant |
| Hand work to a coding tool | A [brief](agent-briefs.md) with the relevant constraint and the developer's words |
| Inspect the work | [Coding threads](agentic-ide-threads.md), the actual diff and the command that ran |
| Decide what happens next | What failed, what is still unknown and what requires the person's judgment |

## How it differs

A developer with an efficient terminal workflow may have little reason to change. Parallel agents, model selection and voice input are available elsewhere. The question worth testing is whether returning to the same assistant saves someone from reconstructing a project decision without sacrificing accuracy.

Keep the model, task and permissions comparable. After an interruption, ask only whether the change can ship. Check the original decision, project, branch and actual output. Record every reminder. A correct guess from the code alone is weak evidence of recall. If an existing tool achieves the same result with the same effort, do not claim a switching advantage.

For [coding run verification](coding-run-verification.md), a local test pass cannot establish the full verdict. Never imply that the default policy blocks a merge or that connected tools share the same permissions.
