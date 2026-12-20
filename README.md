# Dodaios

[![Release](https://img.shields.io/github/v/release/Dodaios/Dodaios?style=flat-square&label=release&color=2563eb)](https://github.com/Dodaios/Dodaios/releases/latest)
[![CI](https://img.shields.io/github/actions/workflow/status/Dodaios/Dodaios/ci.yml?branch=main&style=flat-square&label=CI)](https://github.com/Dodaios/Dodaios/actions/workflows/ci.yml)
[![Downloads](https://img.shields.io/github/downloads/Dodaios/Dodaios/total?style=flat-square&label=downloads&color=15803d)](https://github.com/Dodaios/Dodaios/releases)
[![License](https://img.shields.io/badge/license-Apache%202.0-64748b?style=flat-square)](https://github.com/Dodaios/Dodaios/blob/main/LICENSE)

**Dodaios translates your ideas into better prompts for coding agents.** Turn rough ideas, messy prompts and voice notes into a separate brief for each agent. Dodaios can look up the matching files and your project's test commands first, and it attaches your own words to the brief. It runs the agents from one chat and brings their test results back to you.

[**Install**](#install) · [Coding agent orchestrator](#coding-agent-orchestrator) · [Agentic IDE](#agentic-ide) · [Quick start](#quick-start) · [Docs](#documentation) · [Discord](https://discord.gg/x7USduHxbc)

## Coding agent orchestrator

In this demo, one agent checks which of ten runners support faster responses on your current plan. A second adds inline replies to chat. Dodaios gives each agent a separate [brief](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) and brings both sets of test results back to you. You decide what to merge.

https://github.com/user-attachments/assets/4dbb2663-d81d-4182-9230-52a9b645eb92

## Install

Choose one command. You can [read the installer](https://github.com/Dodaios/Dodaios/tree/main/install) before running it.

**Windows** · PowerShell, as your regular user

```powershell
Invoke-RestMethod https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | Invoke-Expression
```

**macOS and Linux** · Terminal

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Linux server** · Headless

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash -s -- --headless
```

Prefer a direct download? [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [Mac with Apple silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [Intel Mac](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux x86_64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) · [Installation guide](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md)

## Agentic IDE

Five tests pass, but a reviewer spots a race. Can a late retry from one worker release a job that another worker already owns?

Follow the pull request from **Code Review** to a local commit. One agent writes a failing test. Another fixes the query. Compare their [threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) side by side, run the suite in the terminal, then inspect the stress test in the browser tab before staging the patch in Git.

![Agentic IDE showing an inline review, two coding agents, a failing test, a fix and a local commit](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/agents.webp)

The demo uses a local project with scripted agent messages and a simulated pull request. The Git history, diffs and test results come from the project. All six tests passed after the fix. Across 3,200 attempts by 32 workers, each of the 100 jobs was claimed exactly once.

## Quick start

1. **Connect a model** in [first-run setup](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md). You can also use a [local model](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md).
2. **Connect a coding agent.** Install a supported coding CLI on the same computer and sign in. One CLI can run both threads in the example below.
3. **Open a repository you trust.** Pick a feature branch with its test dependencies installed. Review the agent’s permissions first. Some agents run with full access by default.

Paste this into Dodaios Chat. Replace `main` if your base branch has a different name.

~~~text
Review this branch against main with two coding agents.

Ask one to find the change most likely to break an existing workflow.
Ask the other to run the relevant tests and look for a missing case.

Bring both findings back here with file paths and test output.
Do not edit files, commit, push or merge.
~~~

Open **Agents** to follow both threads, or stay in chat and wait for the review. You can also follow along from a [paired phone](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md).

<details>
<summary><strong>Check your setup from a terminal</strong></summary>

To start the desktop app from a terminal, run

```bash
dodaios
```

With Dodaios running, check the connection, the active model provider and the coding CLIs Dodaios can see.

```bash
dodaios system status
dodaios brain status
dodaios clis list
```

[CLI reference](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md)

</details>

## How Dodaios checks the work

If an agent edits the code after the tests pass, Dodaios keeps the check open until the tests pass again. You can ask for a rerun in the original chat.

> Rerun the affected tests on the latest revision. Show me the command and its output.

For a full [verification verdict](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md), Dodaios also scans the diff for weakened checks and looks up GitHub checks on the relevant commit. Local tests alone leave the run **unverified**.

## Access and privacy

Coding agents run with the permissions of their tools on your machine. For parallel edits, use [separate Git worktrees](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md#a-worktree-of-its-own-per-thread). Automatic worktrees are off by default.

Your choice of model and coding agent affects what leaves your computer. Enter credentials in **API Keys & Providers**. Keep secrets out of prompts and screenshots.

[Permissions](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md) · [Local data and privacy](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md) · [Security policy](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md)

## Documentation

[Website](https://dodaios.ai/) · [First-run setup](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md)

| I want to… | Start here |
| --- | --- |
| Connect a provider or subscription | [Models and accounts](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) |
| Work with coding agents | [Threads and workspaces](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Shared team threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| Start a task by voice | [First voice call](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) |
| Run Dodaios on a server | [Headless deployment](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md) |
| Extend Dodaios | [Plugins](https://github.com/Dodaios/Dodaios/blob/main/docs/product/extend-and-automate/plugins.md) · [Skills](https://github.com/Dodaios/Dodaios/blob/main/docs/product/extend-and-automate/skills.md) |
| Fix a setup problem | [Troubleshooting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) |

<details>
<summary><strong>Other languages</strong></summary>

[简体中文](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md) · [Español](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md) · [हिन्दी](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md) · [العربية](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md) · [Français](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md) · [বাংলা](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md) · [Português (Brasil)](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md) · [Русский](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md) · [Bahasa Indonesia](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md) · [日本語](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md)

</details>

## Development

To run the coding-agent tests from source, install Git, Python 3.11 through 3.14 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[Contributing guide](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [Report a bug](https://github.com/Dodaios/Dodaios/issues/new/choose) · [Discuss an idea](https://github.com/Dodaios/Dodaios/discussions)

## Contributors

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## License

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE)
