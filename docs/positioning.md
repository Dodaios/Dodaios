# What Dodaios stands for

Direction for the December 21, 2026 launch preview. The [earlier positioning notes](https://github.com/Dodaios/Dodaios/blob/731e3b85885c5cf8fa464262efe813b7882494a9/docs/positioning.md) preserve previous decisions and the history of the technical illustrations. Use the [claims guide](positioning-claims.md) when checking a public statement.

## Who it is for

Developers who return to a project after working on something else. They may already use a coding CLI, an editor and several chat threads. The costly part is reconstructing a decision, finding out which work followed it and checking whether the latest change still respects it.

## The promise

> **Your personal AI agent for software development.**
>
> Talk to Dodaios or type in chat. When you come back to a project, ask your agent to look up an earlier decision, brief your coding agents and bring their findings back to the same conversation.

“Personal” means the assistant can refer to an earlier exchange with you. It does not imply perfect recall or exclusive access to a model. [Conversation history](adr/0045-lead-keeps-one-endless-conversation.md) and [recall](lead-recall.md) explain the scope. Long histories are summarized. Ask for the source of a decision if accuracy matters.

## How the README is built

Open with the assistant, a decision and a later question. In the Relay example, the old worker must leave a reassigned job alone. The developer asks whether the change can ship. The interesting moment is when Dodaios connects that question to the earlier rule and explains why five passing tests are insufficient.

A visitor can reproduce the [test failure](branch-review/README.md) independently. Label the recorded conversation as scripted. A controlled walkthrough illustrates the interaction. Report actual model behavior only after a separate run, naming the release and the setup used.

Put installation, prerequisites, permissions and a first task within easy reach. Let readers inspect coding threads, verification and related features further down.

## Updating the README

Update the README when the maintainer requests it. A feature pull request leaves it alone. The contributors workflow updates its own block. Keep those markers intact. Use absolute links in the root document because it also appears on the package page. Run `python scripts/ci/check_readme_absolute_urls.py` and check both mobile and desktop layouts.

The translations in `docs/i18n/` follow only when the maintainer asks for them.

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
