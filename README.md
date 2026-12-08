<!-- Living document. Change it only when the maintainer asks for an update. The steps
     are in docs/positioning.md, "Updating the README". The one exception is the
     contributors block: its workflow rewrites it. -->
<p align="center">
  <a href="https://dodaios.ai">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg" />
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" alt="Dodaios" width="96" />
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<p align="center">
  <strong>Stop being the copy-paste glue between your AI tools.</strong><br />
  One locally installed, open-source desktop assistant that directs every coding agent and model you already use.
</p>

<p align="center">
  <a href="https://dodaios.ai">dodaios.ai</a> ·
  <a href="#the-problem">the problem</a> ·
  <a href="#how-dodaios-solves-it">how it works</a> ·
  <a href="#install">install</a> ·
  <a href="#self-improvement">self-improvement</a> ·
  <a href="#docs">docs</a> ·
  <a href="https://discord.gg/x7USduHxbc">discord</a>
</p>

<p align="center">
  <sub>
    English ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> ·
    <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Indonesia</a>
  </sub>
</p>

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-555555?labelColor=222222" alt="Apache 2.0 license" /></a>
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?label=release&amp;labelColor=222222&amp;color=555555" alt="Latest release" /></a>
  <a href="https://github.com/Dodaios/Dodaios/releases"><img src="https://img.shields.io/github/downloads/Dodaios/Dodaios/total?labelColor=222222&amp;color=555555" alt="Total downloads" /></a>
  <a href="https://github.com/Dodaios/Dodaios/stargazers"><img src="https://img.shields.io/github/stars/Dodaios/Dodaios?labelColor=222222&amp;color=555555&amp;logo=github" alt="GitHub stars" /></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/discord-join-222222?logo=discord&amp;logoColor=white" alt="Discord" /></a>
</p>

---

https://github.com/user-attachments/assets/846e353a-558f-47a7-ba00-4f635d78a099

<p align="center">
  <sub>One spoken request, zero tab-switching: the assistant writes a codebase-grounded coding brief, launches a coding agent in an isolated Git worktree, queues a two-slide release note for when the change lands, and reports back when it is done.</sub>
</p>

## The problem

If you work with AI all day, you probably already pay two or three AI companies — and still end up doing the coordination work by hand:

- **You became the copy-paste glue.** Chat lives in one window, dictation in another, documents and slides in another, and each coding agent in its own terminal. Every model maker is building a walled app around its own models and its own account. None of them knows what happened in the others, so you re-explain the same project and carry context across windows yourself.
- **Running coding agents in parallel gave you a second job.** Firing off three or four tasks means writing detailed briefs by hand, flipping between terminals to see who stalled, and double-checking diffs to be sure a coding agent didn't quietly skip a test, silence a lint rule or claim "done" while CI is red.
- **Typing slows you down — and nothing carries over to tomorrow.** Explaining a change out loud takes fifteen seconds, yet most work still forces you back to a prompt box. And tomorrow you will write the same brief, give the same correction and run the same weekly chore all over again, because tools built for isolated prompts start from zero every time.
- **Every "all-in-one" shortcut demands lock-in.** Pulling your workflow together usually means committing to one vendor's models, paying a markup on plans you already have, or putting your chats, memory and files inside someone else's cloud.

## How Dodaios solves it

Dodaios is a locally installed, open-source desktop app (and headless server) for Windows, macOS and Linux. Instead of replacing the models and coding agents you already pay for, it puts **one assistant you can talk to** in charge of all of them — in one local workspace where context stays shared.

### Direct coding agents instead of babysitting terminals

Speak the goal — by wake word, live spoken conversation or dictation into any app — or type whenever you prefer (wake word and dictation can run locally with no API key). The assistant turns your request into a codebase-grounded brief and runs up to **four coding threads side by side** in the built-in Agentic IDE, in isolated Git worktrees, teams of two to eight or over SSH on your own servers.

You don't have to watch terminal scrollback or take a coding agent's word that it finished. Every order the assistant gives a coding agent is checked independently: Dodaios scans the diff for deleted or skipped tests, silenced lint checks or weakened gates, checks GitHub CI on the resulting commit, and returns a verdict before reporting back. [Coding run verification →](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md)

### Keep every model and coding agent you already pay for — with zero lock-in

No Dodaios account, no paid tier and no markup. Dodaios launches each coding agent's official CLI and you sign in yourself, so you can pick a different provider for chat, voice, computer use and coding — and swap any of them the day a better or cheaper model ships.

Out of the box it works with **10 coding agents** (Claude Code, Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan, Grok Build, Antigravity, DeepSeek Harness and Devin, plus custom CLIs) and **11 model provider families** (Claude, OpenAI, Google Gemini, xAI Grok, DeepSeek, OpenRouter, LiteLLM, Google Vertex AI, NVIDIA NIM, local Ollama and any OpenAI-compatible server).

### Keep work moving after the code is written

Real work doesn't stop at a pull request — you still need release slides, a spreadsheet, a browser check or a status update after you leave your desk. Instead of exporting context into four other apps, the same assistant creates editable docs, slides, sheets, analytics, whiteboards and clips (*nodes*), works inside a live built-in browser you can watch or take over, and acts across your desktop and connected tools (48 plugins plus any MCP server).

Everything stays anchored to a readable, quote-backed memory of your work, keeps moving on standing tasks in the background, and stays reachable when you step away from your desk via your phone (served web app), Telegram or your own Slack app.

### Stop repeating yourself — without trusting blind self-editing

When you repeat the same request on three different days, keep a weekly habit or give the same correction twice, Dodaios notices the pattern in your own work and builds the smallest helper that removes the repetition — a memory note, skill, routine or dedicated society agent — live on trial with one-click undo. [Self-building loop →](https://github.com/Dodaios/Dodaios/blob/main/docs/self-build.md)

While you are away, Dodaios also tunes its own memory recall, prompt lines and coding-agent steering on tasks built from your own past pull requests, memory and messages — without training or fine-tuning any model. An assistant that grades itself can talk itself into regressions, so every change is decided by a fixed judge kernel it cannot edit. To our knowledge, Dodaios is the first open-source desktop agent whose changes to itself are decided by measurement on your own past work. [Self-improvement →](#self-improvement)

---

**Built by shipping with itself:** Dodaios is developed the same way it works — one person directing coding agents through the same checks and merge queue: **1,665+ merged pull requests** (1,553 from the maintainer's account) and **73 releases** since 31 May 2026.

## Install

**macOS and Linux:**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell):**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

Start the desktop app:

```bash
dodaios            # start the desktop app
dodaios update     # install the newest release
```

On first start you name your assistant (also your wake word), connect any subscription, API key or local Ollama model, and pick how you want to talk to it.

**Desktop installers, `pipx` and servers:**
[Windows `.exe`](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) ·
[macOS Apple Silicon `.dmg`](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) ·
[macOS Intel `.dmg`](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) ·
[Linux `.AppImage`](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) ·
`pipx install dodaios` ·
`dodaios serve` *(browser UI for a headless server)*

<details>
<summary>Platform support, checksums and headless Linux</summary>

- **Platforms:** 64-bit Windows, macOS and glibc-based Linux (`x86_64` and `arm64`, Python 3.11–3.14 and Git; GPU optional). Windows 11 currently has the recorded live sign-off.
- **Checksums & signing:** Every release publishes SHA-256 checksums in `installers-SHA256SUMS.txt`. Installers are not code-signed yet ([code signing policy](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)).
- **Headless server:**
  ```bash
  curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash -s -- --headless
  dodaios serve
  ```
- Guides: [Install guide](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [Platform support](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md) · [Headless VPS deployment](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

</details>

## Self-improvement

Most tools never adapt to your codebase or habits unless you hand-edit prompts — while an assistant that rewrites itself unchecked quietly introduces regressions. Dodaios tunes its own settings, prompt lines and coding-agent steering from your own past pull requests, memory and messages — without training or fine-tuning any model. Proposals are evaluated by a fixed judge kernel that the assistant cannot edit, across four splits (40 % practice, 25 % deciding, 15 % re-check, 20 % sealed). A change stays only when it is measurably better, or as good and at least 5 % cheaper on at least 30 deciding tasks. Inspect every change and use **Stop**, **Take back** or **Lock** on the **Self-improvement** page.

Reproduce the offline seed benchmark (150 memories, 330 messages, zero model calls):

```bash
python -m dodaios.rsi.bench                                                   # as shipped
python -m dodaios.rsi.night --sandbox --nights 6                              # 6 learning rounds
python -m dodaios.rsi.night --sandbox --plant recall.min_score=12 --nights 6  # recover from planted fault
```

Measured 25–29 November 2026 on 54 sealed tasks: memory prompt text dropped **40 %** (116 → 70 tokens) with no measured loss of accuracy (**0.815 → 0.926**, range -4.0 to +29.5 points, so we report "no loss", not "better"), and across all four seed runs the judge declined **20 of 24** proposals. Learning rounds run only while you are away, only on a subscription or local model (never on a pay-per-token API key), and never past 20 % of a usage window.

**Current limits:** Dodaios does not yet write lessons from failed runs, revise skills by measurement, improve its own learners or edit its own source code. First-move and coding-brief judges still need more real-use tasks before deciding automatically. Tracked in [issue #1921](https://github.com/Dodaios/Dodaios/issues/1921).

## Good to know

- **Plans & keys:** Dodaios sells no model access and never signs in for you. It starts each coding agent's official command-line tool and you sign in yourself (for example, Claude Code requires a paid Claude plan, GLM Coding Plan runs Claude Code against Z.ai, and four agents run on API keys). Your use of each service follows that service's own terms. [Providers and API keys →](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md)
- **Local data & privacy:** Chats, memory, documents (nodes), settings and learned tuning stay as files on your computer. A model or connected service receives only what it needs for its part of a request. Signing in to the Google, Slack or Figma plugin goes through a small OAuth token service run by the project. [Privacy and local data →](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)
- **Permissions & safety:** A new chat starts at **Bypass permissions**, where nothing asks. In asking modes, moving money, handling credentials, permanent deletion and first contact with someone new always wait for your confirmation. [Safety and approvals →](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md)
- **Preview features:** Two plugins have passed a recorded end-to-end run; most others carry a Preview badge. Phone calls (own Twilio number) are an early preview. The phone app is a web app served by your computer. In Slack, only the owner of the Slack app receives answers.

## Docs

Searchable inside the app under **Docs**, or directly in the repository:
[Feature tour](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md) ·
[First-run setup](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md) ·
[Troubleshooting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) ·
[Architecture](https://github.com/Dodaios/Dodaios/blob/main/docs/architecture-overview.md) ·
[Self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-improvement.md) ·
[Self-building loop](https://github.com/Dodaios/Dodaios/blob/main/docs/self-build.md) ·
[Safe self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-change.md) ·
[Coding run verification](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md)

## Contributing

Fixes, tests, platform reports and documentation are welcome. Read the [contributing guide](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) and, if you are a coding agent working in this repository, read [`AGENTS.md`](https://github.com/Dodaios/Dodaios/blob/main/AGENTS.md) before making changes. Questions and ideas go to [Discord](https://discord.gg/x7USduHxbc).

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## License

Licensed under the [Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) ([NOTICE](https://github.com/Dodaios/Dodaios/blob/main/NOTICE), [trademark policy](https://github.com/Dodaios/Dodaios/blob/main/docs/legal/TRADEMARK.md), [sponsors](https://github.com/Dodaios/Dodaios/blob/main/docs/legal/SPONSORS.md)). Dodaios is an independent project; supporting a tool or model does not imply its maker's endorsement. Formerly Personal Jarvis ([why the name changed](https://dodaios.ai/blog/personal-jarvis-is-now-dodaios/)).
