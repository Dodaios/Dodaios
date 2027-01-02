<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="72" height="72" alt="Dodaios logo">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<h3 align="center">Stop managing your coding agents by hand.</h3>

<p align="center">
  <strong>Dodaios</strong> is an open-source desktop app (Windows, macOS, Linux) with one personal assistant above your coding agents.<br>
  Describe what you need by text or voice. The assistant pulls earlier project decisions, writes repo-grounded briefs for Claude Code, Codex, Cursor CLI, and OpenCode on your own plans, keys, or local models, runs them in parallel, and brings the results back to one chat.
</p>

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?style=flat-square&label=release&labelColor=0A0A0A&color=FAFAFA" alt="Latest release"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Dodaios/Dodaios?style=flat-square&label=license&labelColor=0A0A0A&color=FAFAFA" alt="Apache 2.0 license"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md"><img src="https://img.shields.io/badge/platform-Windows_%7C_macOS_%7C_Linux-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Windows, macOS, and Linux"></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/Discord-community-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Discord community"></a>
</p>

<p align="center">
  <a href="#install"><strong>Install</strong></a> · <a href="https://github.com/Dodaios/Dodaios/releases/latest">Download</a> · <a href="#why-dodaios">Why Dodaios</a> · <a href="#documentation">Docs</a> · <a href="https://discord.gg/x7USduHxbc">Discord</a> · <a href="https://dodaios.ai/">Website</a>
</p>

<p align="center">
  <sub><strong>English</strong> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Bahasa Indonesia</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a></sub>
</p>

![Scripted walkthrough in the Dodaios desktop app: the assistant sends a repo-grounded brief to a GPT-6.3 Astra coding thread on its own branch to audit speed modes across ten runners, starts a parallel Gemini 4 Neon agent for inline reply quotes, and brings both summaries back to the main chat.](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>Scripted walkthrough in the Dodaios desktop app: one assistant briefs two parallel coding agents (shown here with GPT-6.3 Astra and Gemini 4 Neon) on separate tasks, opens a live coding thread to inspect the generated brief and test run, and reports both results back in the main chat.</sub>
</p>

## Install

Official sources only: github.com/Dodaios/Dodaios and dodaios.ai — Apache 2.0, free, no paid tier, no token.

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**Direct installers:** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) · [Linux .deb (Releases)](https://github.com/Dodaios/Dodaios/releases/latest)

[Installer source](https://github.com/Dodaios/Dodaios/tree/main/install) · [Manual setup](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [Verify download (`SHA256SUMS` & `gh attestation verify`)](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md#verify-a-download) · [Headless Linux](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

Open Dodaios from your applications menu or launch the desktop app from a terminal:

```sh
dodaios
```

Supports 64-bit [Windows, macOS, or glibc-based Linux](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md). The install scripts fetch an isolated Python 3.11–3.14 (and MinGit on Windows) automatically when missing; the macOS desktop launcher needs Xcode Command Line Tools. Windows installers are not yet code-signed ([Code signing policy](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)).

## Why Dodaios

Running five coding-agent tabs side by side still leaves you as the full-time project manager: repeating yesterday's decisions, writing prompts by hand, switching windows, and checking whether each tool actually tested what it changed.

Dodaios sits one layer above your coding tools and keeps the full Agentic IDE right beside the chat.

- **One assistant that remembers, clarifies, and delegates.** Describe a change by text or voice. The assistant looks up earlier project decisions in its [conversation log](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md), asks a focused question when requirements are ambiguous, writes [repo-grounded briefs](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) with real file paths and test commands, dispatches your coding tools, and reports back in the same thread.
- **Full Agentic IDE in the same window.** Click any delegated task to inspect its live [coding thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md), compare up to four threads side by side, read diffs, run tests in the terminal grid, isolate edits in Git worktrees, or review pull requests in [Code Review](https://github.com/Dodaios/Dodaios/blob/main/docs/code-review.md). Switching views never stops a running tool.
- **Multi-model Team Threads.** Give one prompt to 2–8 coding agents across different model families in a [Team Thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md). An app-level coordinator runs independent plans, mutual critiques, a shared master plan, implementation, and cross-model review until every reviewer explicitly approves, with no manual copy-pasting between models.
- **Your subscriptions, API keys, or local models.** Dodaios drives each coding CLI through its own official binary, keeping its native tools, skills, MCP servers, and logins. Switch providers mid-thread with automatic context handover (including optional failover on rate limits), or run locally with [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) models clearly labeled local vs. cloud.
- **Diff checks, not just "all tests passed".** For runs the assistant delegates, [coding-run verification](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) records the commit, CLI version, and diff, scans for weakened or deleted checks, and fetches GitHub check status for that commit before you merge.
- **Voice, phone, and remote machines.** [Dictate](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md) with optional offline local speech recognition (NVIDIA Parakeet), pair your phone via QR code with the [mobile web app](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) to approve commands and follow progress on the go, or hand off uncommitted work over SSH with [session handoff](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md).

## Works with

| Category | Supported out of the box |
| --- | --- |
| **Coding CLIs (10)** | Claude Code, OpenAI Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan *(runs Claude Code)*, Grok Build, Antigravity, DeepSeek Harness, Devin |
| **Model providers (11)** | OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter, NVIDIA NIM, LiteLLM, [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) *(local & cloud)*, Local OpenAI-compatible servers |

The same workspace also includes docs, decks, sheets, and whiteboards ([nodes](https://github.com/Dodaios/Dodaios/blob/main/docs/nodes.md)), browser automation, and measured prompt and routing tuning ([learning](https://github.com/Dodaios/Dodaios/blob/main/docs/dodaios-learning.md)). See the full [feature tour](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md).

## Quick start

1. **Launch Dodaios** from your applications menu or run `dodaios` in a terminal.
2. **Connect a model and a coding CLI** in [first-run setup](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md). Add an API key, sign in to an existing CLI (`claude`, `codex`, etc.), or pick a local Ollama model.
3. **Open a trusted repository and give it a real task** — or click **Try safe playground repo** to launch **Dodaios Playground**, a one-click offline sample repo with a failing test for a risk-free first run without connecting your own code. For a read-only run on an existing repo, choose **Plan** mode and ask the assistant to trace a bug or review an open branch without editing files.

## Good to know

**Do you resell tokens or require an account?**  
No. Dodaios is free and open source under Apache 2.0, with no Dodaios account and no paid tier. It runs each coding CLI's official binary using the plans, API keys, or local models you already have. Your use of each provider follows that provider's terms.

**What stays local and what leaves my computer?**  
Chats, memory, docs/decks/sheets/whiteboards (nodes), run records, and settings stay as files on your computer ([local data and privacy](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)). Cloud models, remote transcription, and connected CLIs receive the context needed for their part of a request. Optional Google, Slack, and Figma sign-ins use the project's OAuth token service. Fully offline inference works with a downloaded Ollama model and local speech recognition.

**What stops the assistant or a coding CLI from doing something destructive?**  
New interactive chats start in [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) (edits, shell commands, and high-risk actions such as money, credentials, permanent deletion, and first contact wait for your approval), and new coding threads you open start in a safe approval or sandboxed mode by default (CLIs without an ask mode keep their own policy), with one-click switching to **Auto** or **Bypass permissions**. Voice, background/Society automation, and chats from 7.4.0 or earlier use **Bypass permissions**, where almost nothing pauses (payments, administrator actions, commands that would wipe your files or read stored passwords, and a first message to someone new still ask); assistant-delegated coding threads also open with full access until lowered in the thread. Blocked actions are refused in every mode, and each coding CLI keeps its own [permission settings](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md).

**What is still rough?**  
Dodaios is in active beta. Windows installers are not yet code-signed so SmartScreen warns on first launch, macOS and Linux have fewer recorded live checks than Windows 11, long conversation recall relies on summarization and can miss older wording, and only runs delegated by the assistant go through diff verification.

## Documentation

| I want to… | Guide |
| --- | --- |
| Connect subscriptions, keys, or Ollama | [Providers and API keys](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) · [Local models](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) |
| Run parallel or multi-model coding threads | [Threads and workspaces](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Team threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| Inspect briefs, recall, and verification | [Agent briefs](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [Conversation recall](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [Verification](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| Use voice, phone, or SSH handoff | [Voice](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [Mobile companion](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) · [Session handoff](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) |
| Check CLI commands, security, or fixes | [CLI reference](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [Troubleshooting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [Security](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md) |

## Development

To run the test suite from source, install Git, Python 3.11–3.14, and [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[Contributing guide](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [Report a bug](https://github.com/Dodaios/Dodaios/issues/new/choose) · [Discussions](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc)

## Contributors

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/Krivoblotsky"><img src="https://avatars.githubusercontent.com/u/1411778?v=4&s=96" width="48" height="48" alt="Krivoblotsky" title="Krivoblotsky"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <!-- i18n-allow -->
<a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## License

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · Formerly *Personal Jarvis* ([rename note](https://dodaios.ai/renamed/)).
