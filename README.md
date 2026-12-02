<!-- Living document. Change it only when the maintainer asks for an update. The steps
     are in docs/positioning.md, "Updating the README". The one exception is the
     contributors block: its workflow rewrites it. -->
<div align="center">
<a href="https://dodaios.ai">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg" />
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" alt="Dodaios" width="104" />
  </picture>
</a>

<h1>Dodaios</h1>

<!-- the promise: word for word everywhere (docs/positioning.md) -->
<h3>One desktop assistant for every model and coding agent you already use.</h3>

<p>
  Dodaios solves the fragmentation of daily AI work across isolated chat, dictation, document, and coding-agent tools from different providers that know nothing about each other — bringing everything together locally in one open-source desktop app around a central, self-improving assistant that keeps track and directs your coding agents for you.
</p>

<p>
  Built for Windows, macOS and Linux. Talk or write to your assistant, run on the plans and keys you already pay for, and let it improve itself by measurement on your own work.
</p>

<p>
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?label=release&amp;labelColor=0A0A0A&amp;color=FAFAFA" alt="Latest release" /></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-FAFAFA?labelColor=0A0A0A" alt="Apache 2.0" /></a>
  <a href="https://github.com/Dodaios/Dodaios/stargazers"><img src="https://img.shields.io/github/stars/Dodaios/Dodaios?labelColor=0A0A0A&amp;color=FAFAFA&amp;logo=github" alt="GitHub stars" /></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/discord-join-FAFAFA?labelColor=0A0A0A&amp;logo=discord&amp;logoColor=white" alt="Discord" /></a>
</p>

<p>
  <a href="https://trendshift.io/repositories/91076?utm_source=repository-badge&amp;utm_medium=badge&amp;utm_campaign=badge-repository-91076" target="_blank" rel="noopener noreferrer"><img src="https://trendshift.io/api/badge/repositories/91076" alt="Dodaios%2FDodaios | Trendshift" width="230" height="51" /></a>
</p>

<p>
  <a href="#quick-install">Install</a> ·
  <a href="#why-dodaios">Why Dodaios</a> ·
  <a href="#inside-the-app">Inside the app</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#self-improvement-and-benchmarks">Benchmarks</a> ·
  <a href="#your-plans-and-keys">Your plans</a> ·
  <a href="#documentation">Docs</a> ·
  <a href="https://dodaios.ai">Website</a> ·
  <a href="https://discord.gg/x7USduHxbc">Discord</a>
</p>

<details>
  <summary><sub>Read in 10 other languages</sub></summary>
  <p>
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Bahasa Indonesia</a>
  </p>
</details>

</div>

---

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/blob/main/assets/demo/readme/dodaios-demo.mp4">
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp" alt="Dodaios desktop app walkthrough: one prompt to Nova briefs two parallel coding agents side by side in the Agentic IDE, verifies both branches and opens a generated Release Notes slide deck, inspects the Self-improvement page with real 6-round benchmark measurements (+11.1 points, 40% shorter memory prompts, Stop and Take back controls), and opens the 48-plugin catalog." width="880" />
  </a>
</p>
<p align="center">
  <sub>Captured from the desktop app at 1920 × 1080, 60 fps: one request to Nova → two coding agents side by side → verified report &amp; release-notes slide deck → Self-improvement judge (real 6-round benchmark) → plugins catalog. <a href="https://github.com/Dodaios/Dodaios/blob/main/assets/demo/readme/dodaios-demo.mp4"><b>Watch / download full 1080p MP4</b></a> (55 s, 4.5 MB)</sub>
</p>

## Quick install

**macOS and Linux:**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell):**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

The installer sets up its own Python environment, adds a launcher and opens the desktop app. On first start you name your assistant (that name is also the wake word), connect any subscription, API key or free local Ollama model, and choose how you want to talk to it. No Dodaios account, no paid tier.

```bash
dodaios            # start the desktop app
dodaios update     # install the newest release
```

<details>
<summary>Desktop installers (.exe, .dmg, AppImage), pipx and headless Linux servers</summary>

<br />

Download a desktop installer from the latest release:

| Windows | macOS | Linux |
| --- | --- | --- |
| [Dodaios-Setup-x64.exe](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) | [Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) | [AppImage, x86_64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) |

Each release lists SHA-256 checksums in `installers-SHA256SUMS.txt`. The installers are not signed yet: Windows shows a warning, and macOS asks you to allow the app once in System Settings under Privacy & Security ([code signing policy](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)).

For the smaller server package or a headless Linux box without a screen:

```bash
pipx install dodaios
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash -s -- --headless
dodaios serve      # browser interface only, for a server without a screen
```

Dodaios runs on 64-bit Windows, macOS and glibc-based Linux (x86-64 and Arm64, Python 3.11–3.14 and Git; the installer fetches missing Python and offers to install Git; a GPU is optional). So far only Windows 11 has a recorded live sign-off.
[Install guide](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) ·
[Platform support](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md) ·
[Running it on a server](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

</details>

## Why Dodaios

If you work with AI all day, your work is split across a chat app, a dictation tool, a documents tool and one terminal per coding agent. None of them knows what the others did, so you end up copying context between windows and watching terminals until they finish.

Dodaios puts it all into **one locally installed desktop app** around **one assistant** you can talk or write to:

| | What Dodaios does | Proof |
| --- | --- | --- |
| **Directs coding agents** | Writes briefs for **9 coding agents**, runs them side by side locally or over SSH, checks every order it gives them and reports back. | Built with itself: **1,500 merged PRs** since 31 May 2026 — **1,393** from the maintainer's account directing coding agents, up to **488 in one week**. |
| **Improves itself safely** | To our knowledge the first open-source desktop agent whose changes to itself are decided by measurement on your own past work — gated by a judge it cannot edit. | Cuts memory prompt text by **40 %** with no measured loss of accuracy (0.815 → 0.926 on 54 sealed tasks, range -4.0 to +29.5) and turned down **20 of 24** proposals. |
| **Uses your plans & keys** | Works with **11 model provider families** and local Ollama models. No Dodaios account, no markup, no vendor lock-in. | Starts each coding agent's official CLI; you sign in yourself on the plans and keys you already pay for. |
| **One app for the rest** | Wake-word voice and dictation into any app, its own browser, computer use, **48 plugins** + any MCP server, live docs/decks/sheets/whiteboards, plus phone web app, Telegram and Slack. | All chats, memory, documents and settings stay as files on your own computer. |

## Inside the app

### Run coding agents side by side — without watching terminals

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/agentic-ide.png" alt="The Agentic IDE with a connected project: a coding agent thread, model and permission pickers, branch selector, worktree button, and an embedded terminal with passing tests" width="880" />
</p>

Say or type what you want built. Dodaios writes the brief, starts coding agents in parallel in a built-in Agentic IDE — **Claude Code, Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan, Grok Build, Antigravity and DeepSeek Harness** — on your computer or on your own servers over SSH, in isolated Git worktrees and teams of two to eight agents.

Every order Dodaios gives a coding agent gets a verdict: how the run ended, whether it weakened a check, whether the change landed, and what the repository's checks say. Dodaios can also wait for those checks and order fixes once it has measured that more runs pass with it.

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/method-orchestration.png" alt="Pipeline from left to right: You say what you want -> Dodaios writes a brief for each agent -> Coding agents run in parallel -> Verdict checks tests, checks and whether it landed -> Result is a pull request and a report back to you, while Dodaios follows every run." width="880" />
</p>

### Connect the subscriptions and keys you already pay for — or run free locally

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/connect.png" alt="Onboarding screen showing Claude, OpenAI, Google Gemini, xAI Grok with subscription sign-in or API key, plus a free local model via Ollama" width="880" />
</p>

Mix providers freely across chat, voice, computer use and coding agents: Claude, OpenAI, Google Gemini, xAI Grok, OpenRouter, LiteLLM, Google Vertex AI, NVIDIA NIM, or local models through Ollama and any OpenAI-compatible server. API keys are stored in your operating system's keychain.

### Voice, computer use, 48 plugins, documents and mobile

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/plugins.png" alt="Dodaios plugin catalog showing GitHub, Vercel, Notion, Slack, Linear, Google Calendar, AgentMail, Cal.com, Gmail, Outlook, Dropbox and Google Drive" width="880" />
</p>

| Area | What is built in |
| --- | --- |
| **Voice & dictation** | A wake word you choose, live spoken conversation, and dictation into any app on your computer. Wake word and dictation can run locally with no API key. |
| **Your computer & tools** | Its own live browser beside the chat, desktop computer use, **48 plugins** in the catalog (GitHub, Slack, Notion, Linear, Gmail, Calendar and more), any **MCP server**, and the `dodaios` CLI. |
| **Documents (Nodes)** | Docs, slides, sheets, analytics, whiteboards and clips — created from a sentence, edited by hand, run in a sandbox with network off, and undoable across the last 12 versions. |
| **With you away from the desk** | Continue the same conversation in the paired phone web app (served from your computer), your own Telegram bot or your own Slack app. |
| **Memory & background work** | Readable, editable memory backed by quotes of your own words, plus standing tasks, scheduled routines and background agents. |

See every screen and live clip in the [Feature tour](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md).

## How it works

### Built by shipping with itself

Dodaios is built the way it works: one person directing coding agents through the same checks and merge queue. Since 31 May 2026 this repository has merged **1,500 pull requests** and cut **72 releases** — **1,393** of those pull requests came from the maintainer's account, up to **488 in a single week**.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/results-shipping-dark.png" />
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/results-shipping.png" alt="Bar chart of pull requests merged into Dodaios per week from 21 September to 30 November 2026: 10, 80, 76, 144, 104, 195, 90, 488, 139, 125 and 26 in the unfinished week. 1,500 in total, 1,393 by one person directing coding agents." width="880" />
  </picture>
</p>

### Three components — plus a judge it cannot edit

Coding agents are good at a single task, not at learning across months of work. Inspired by Wang et al., [Voyager](https://arxiv.org/abs/2305.16291) (2023), Dodaios combines three components around an immutable evaluation kernel:

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/method-overview.png" alt="Three components of Dodaios side by side: Sets its own goals (its own curriculum), Acts, checks, corrects (the working loop with coding agents side by side), and Keeps what worked (its skill library of skills, routines, notes and settings). Underneath: Learns to learn, a judge it cannot change measures every change to itself on your own past work." width="880" />
</p>

1. **A curriculum of its own.** Dodaios notices what you repeat (the same request on three days, the same weekday habit for three weeks, the same correction twice) and builds the smallest thing that removes the work — a note, skill, routine or agent — on trial, with one-click undo. While you are away, it runs learning rounds to fill gaps where its benchmark is still thin.
2. **A working loop that directs coding agents.** Briefs coding agents in parallel, checks every order it gave them, corrects failures and reports back.
3. **A skill library that grows.** Keeps skills, routines, agents, tool-recovery notes, proven settings and a quote-backed memory of you.
4. **A judge that Dodaios cannot edit.** An agent judging its own work can talk itself into anything, so decisions live in a kernel Dodaios cannot modify. Dodaios uses models as black boxes — no model is trained or fine-tuned. Every change is tested on tasks built from your own past pull requests, memory and messages, split into four fixed groups (40 % practice, 25 % deciding, 15 % re-check, 20 % sealed). A change stays only when it is measurably better, or as good and at least 5 % cheaper on at least 30 deciding tasks. Open **Self-improvement** in the app to inspect every change, its measurement, and your two controls: **Stop** and **Take back**.

## Self-improvement and benchmarks

Anyone can rerun the offline seed benchmark (150 memories, 330 messages, no model calls — identical numbers on every computer):

```bash
python -m dodaios.rsi.bench                                                   # Dodaios as it ships
python -m dodaios.rsi.night --sandbox --nights 6                              # 6 learning rounds in a throwaway install
python -m dodaios.rsi.night --sandbox --plant recall.min_score=12 --nights 6  # recover from a planted fault
```

Starting from shipped settings, Dodaios cut the memory text added to each prompt by **40 %** (116 → 70 tokens) with no measured loss of accuracy (**0.815 → 0.926** on 54 sealed tasks, range -4.0 to +29.5 points, so we claim "no loss", not "better"). When we broke three settings on purpose, it recovered within one or two rounds each time. Across all four runs, the learner proposed **24 changes** and the judge **turned down 20** (letting 4 in).

| Starting point | Before | After (6 rounds) | Change (54 sealed tasks) | Memory text per message |
| --- | --- | --- | --- | --- |
| As shipped | 0.815 | **0.926** | +11.1 points *(range -4.0 to +29.5)* | 116 → 70 tokens |
| Fault: at most two memories per message | 0.787 | **0.917** | +13.0 points | 73 → 52 tokens |
| Fault: only near-best matches are shown | 0.722 | **0.852** | +13.0 points | 61 → 45 tokens |
| Fault: almost nothing is recalled | 0.611 | **0.778** | +16.7 points *(+11.9 proven on 84 tasks)* | 20 → 32 tokens |

<details>
<summary>View benchmark plots and real-installation results (measured 25–29 November 2026)</summary>

<br />

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/results-learning-dark.png" />
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/results-learning.png" alt="Two plots. Left: recall accuracy on 54 sealed tasks over six learning rounds from four starting points. Right: 24 learner proposals comparing practice gain against unseen gain with range; 4 admitted and 20 declined." width="880" />
  </picture>
</p>

- **Without the judge:** Applying every proposal from the first run yields 0.889 sealed accuracy instead of 0.926 (within the range of a small suite) — accepting unmeasured changes is how regressions enter. Declined proposals are not asked again for 30 days.
- **Real installation (release 5.7.0, 25–29 November 2026):** Dodaios built **476 tasks** automatically from the maintainer's memory, messages and merged PRs (199 recall, 142 briefs, 126 coding, 9 first move). One change passed and stayed: as good on 54 tasks and **31 % cheaper**, holding again on 21 new tasks (memory text fell from 143 to 122 tokens; 35 sealed tasks stood at 0.500 vs. 0.357 as shipped, range -5.5 to +32.0, not proven yet). Five further proposals were declined.
- **Lead conversation scoring:** Over 303 real turns across 12 rated weeks, the lifetime score is **89.3 %**, with calibrated confidence across 29 scored predictions (Brier score 0.065).

</details>

### Limitations (plainly stated)

- **Small benchmarks prove only large effects.** On 54 sealed tasks an 11-point shift still includes zero in its range; proving "as good and cheaper" cleanly in real use takes roughly 120 deciding tasks.
- **One area has decided so far.** First-move and coding-brief checks have tasks, but too few from real use to decide yet; coding tasks from past pull requests are stored and not yet executed automatically.
- **The learners are fixed code.** Dodaios tunes settings, prompt lines and coding-agent steering today. It does not yet write lessons from failed runs, revise skills by measurement, improve its own learners or edit its own source code.
- **Cost guardrails.** Learning rounds run only while you are away, only on a subscription or local model, never on a pay-per-token API key, and never past 20 % of a usage window.

Tracked in [issue #1921](https://github.com/Dodaios/Dodaios/issues/1921). Full design docs:
[Self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-improvement.md) ·
[Self-building loop](https://github.com/Dodaios/Dodaios/blob/main/docs/self-build.md) ·
[Safe self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-change.md) ·
[Coding run verification](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md)

## Your plans and keys

Dodaios is free and open source (MIT): no Dodaios account, no paid tier. It sells no model access and never signs in for you. It starts each coding agent's official command-line tool, and you sign in to each one yourself, so agents run on the plans and keys you already have (for example, Claude Code requires a paid Claude plan, and four agents run on API keys). Your use of each service follows that service's own terms.
[Providers and API keys](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md)

## Good to know

- **Your data stays local.** Chats, memory, documents (nodes), settings and everything Dodaios learned are stored as files on the computer that runs it. A model or connected service receives what it needs for its part of a request. Signing in to the Google, Slack or Figma plugin goes through a small OAuth token service that the project runs.
  [Privacy and local data](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)
- **Permissions and approvals.** A new chat starts at **Bypass permissions**, where nothing asks. In an asking mode, moving money, handling credentials, permanent deletion and first contact with someone new always wait for your yes.
  [Safety and approvals](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md)
- **Preview features.** Phone calls need your own Twilio number and are an early preview. Two plugins passed a recorded end-to-end run; most others carry a Preview badge in the app. The phone app is a web app served by your computer. In Slack, only the owner of the Slack app gets answers.

## Documentation

Every guide is also searchable inside the app under **Docs**.
[Feature tour](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md) ·
[First-run setup](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md) ·
[Troubleshooting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) ·
[Architecture](https://github.com/Dodaios/Dodaios/blob/main/docs/architecture-overview.md) ·
[Self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-improvement.md)

## Contributing

Fixes, tests, platform reports and documentation are welcome. The
[contributing guide](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md)
gets you from a fork to a passing check in about ten minutes. Questions and
ideas go to [Discord](https://discord.gg/x7USduHxbc).

Thanks to everyone who has shipped something here:

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <!-- i18n-allow -->
<a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <!-- i18n-allow -->
<a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## License

The license is in [LICENSE](https://github.com/Dodaios/Dodaios/blob/main/LICENSE),
with the attribution in
[NOTICE](https://github.com/Dodaios/Dodaios/blob/main/NOTICE). The name and
the logo are covered by the
[trademark policy](https://github.com/Dodaios/Dodaios/blob/main/docs/legal/TRADEMARK.md).
Dodaios is an independent project: the products it works with belong to their
makers, and supporting a tool does not mean its maker approves of Dodaios.
Until October 2026 it was called Personal Jarvis
([why the name changed](https://dodaios.ai/blog/personal-jarvis-is-now-dodaios/)).
Sponsors are in [SPONSORS.md](https://github.com/Dodaios/Dodaios/blob/main/docs/legal/SPONSORS.md).
