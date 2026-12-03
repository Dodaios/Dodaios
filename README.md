<!-- Living document. Change it only when the maintainer asks for an update. The steps
     are in docs/positioning.md, "Updating the README". The one exception is the
     contributors block: its workflow rewrites it. -->
<div align="center">
<a href="https://dodaios.ai">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg" />
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" alt="Dodaios" width="88" />
  </picture>
</a>

<h1>Dodaios</h1>

<!-- the promise: word for word everywhere (docs/positioning.md) -->
<h3>Say it out loud. Walk away. Come back to a smarter agent.</h3>

<p>
  Most AI tools wake up with amnesia every morning. Dodaios doesn't. You talk to it, and it runs your models, coding agents, tools, and documents inside one local open-source desktop app. It spots what you repeat, sets its own learning goals, and builds the skills it is missing. When you step away from your desk, it runs controlled experiments on your own past work and keeps only what beats yesterday.
</p>

<p>
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?label=release&amp;labelColor=0A0A0A&amp;color=FAFAFA" alt="Latest release" /></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-FAFAFA?labelColor=0A0A0A" alt="Apache 2.0" /></a>
  <a href="https://github.com/Dodaios/Dodaios/stargazers"><img src="https://img.shields.io/github/stars/Dodaios/Dodaios?labelColor=0A0A0A&amp;color=FAFAFA&amp;logo=github" alt="GitHub stars" /></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/discord-join-FAFAFA?labelColor=0A0A0A&amp;logo=discord&amp;logoColor=white" alt="Discord" /></a>
</p>

<p>
  <a href="#install">Install</a> ·
  <a href="#01--talk-dont-tab-switch">Voice &amp; Agents</a> ·
  <a href="#02--it-sets-its-own-goals">Self-Set Goals</a> ·
  <a href="#03--while-youre-away-it-tries-to-beat-itself">Self-Improvement</a> ·
  <a href="#04--one-local-app-for-the-whole-desk">Inside the App</a> ·
  <a href="#built-with-itself">Proof</a> ·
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

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/blob/main/assets/demo/readme/dodaios-demo.mp4">
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp" alt="Dodaios desktop app walkthrough: one spoken request briefs two parallel coding agents side by side, verifies both branches, generates a release-notes slide deck, opens the Self-improvement judge with real 6-round benchmark measurements, and browses the 48-plugin catalog." width="900" />
  </a>
</p>
<p align="center">
  <sub>Real 1080p capture at 60 fps: one request → two coding agents in parallel → verified report &amp; slide deck → Self-improvement judge → plugins catalog. <a href="https://github.com/Dodaios/Dodaios/blob/main/assets/demo/readme/dodaios-demo.mp4"><b>Watch full 1080p MP4</b></a> (55 s, 4.5 MB)</sub>
</p>

## Install

**macOS & Linux**
```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**
```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

Then launch or update from any terminal:

```bash
dodaios            # start the desktop app
dodaios update     # install the newest release
```

On first start you pick your assistant's name (which becomes your wake word), connect any subscription, API key, or free local Ollama model, and start talking. No Dodaios account. No paid tier.

<details>
<summary>Desktop installers (.exe, .dmg, AppImage), pipx, and headless Linux servers</summary>

<br />

| Windows | macOS | Linux |
| --- | --- | --- |
| [Dodaios-Setup-x64.exe](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) | [Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) | [AppImage (x86_64)](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) |

Every release ships SHA-256 checksums in `installers-SHA256SUMS.txt`. Installers are not signed yet ([code signing policy](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)).

For a headless Linux server or minimal install:

```bash
pipx install dodaios
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash -s -- --headless
dodaios serve
```

Runs on 64-bit Windows, macOS, and glibc-based Linux (x86-64 and Arm64, Python 3.11–3.14, Git; GPU optional). [Install guide](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md)

</details>

---

## 01 · Talk, don't tab-switch

Say your wake word from anywhere on your computer, hold a live spoken conversation, or dictate straight into any window. Both wake word and dictation can run locally with no API key. Away from your desk, pick up the exact same conversation in the paired phone web app, your own Telegram bot, or your own Slack app.

One assistant sits above **11 model provider families** and **9 coding agents**. Mix providers freely across chat, voice, computer use, and coding runs on the plans, API keys, or local Ollama models you already use. Your assistant writes the brief, dispatches coding agents side by side, checks every order it gave them, and reports back.

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/agentic-ide.png" alt="Dodaios Agentic IDE running coding agents side by side with a built-in editor and Git view" width="900" />
</p>

## 02 · It sets its own goals

Static prompts never notice when you do the same chore ten times. Dodaios tracks its own curriculum from how you actually work:

- Ask for the same thing on three separate days, repeat a weekday habit for three weeks, or correct the assistant twice, and it builds the smallest thing that removes the work: a note, a skill, a scheduled routine, or a dedicated background agent.
- Every self-built item goes on trial with one-click undo.
- While you are away, Dodaios schedules learning rounds to fill the exact areas where its own benchmark is still thin.

## 03 · While you're away, it tries to beat itself

An agent grading its own homework can talk itself into anything. Dodaios separates the learners from the judge: no model weights are trained, and every proposed change to settings, prompt lines, or coding-agent steering must pass an **immutable evaluation kernel** that Dodaios cannot modify.

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/method-overview.png" alt="Three components of Dodaios around an immutable judge: Sets its own goals, Acts checks and corrects with parallel coding agents, Keeps what worked, and Learns to learn on your own past work." width="900" />
</p>

Every learning round builds tasks from your own past pull requests, memory, and messages, split into four fixed buckets (40% practice, 25% deciding, 15% re-check, 20% sealed). A change survives only when it scores higher, or scores equally well while cutting cost by at least 5% on at least 30 deciding tasks. Open **Self-improvement** in the app to inspect every measurement and hit **Stop**, **Take back**, or **Lock**.

### Verify it on your own CPU in 30 seconds

The offline seed benchmark (150 memories, 330 messages, zero model calls) produces the exact same numbers on every machine:

```bash
python -m dodaios.rsi.bench                                                   # baseline as shipped
python -m dodaios.rsi.night --sandbox --nights 6                              # 6 learning rounds in a sandbox
python -m dodaios.rsi.night --sandbox --plant recall.min_score=12 --nights 6  # recover from a planted fault
```

Across four 6-round runs (as shipped plus three deliberately broken configs), the learner proposed **24 changes** and the judge **rejected 20**, keeping only 4. Starting from shipped defaults, it cut memory prompt overhead by **40%** (116 → 70 tokens) with no loss of accuracy (**0.815 → 0.926** on 54 sealed tasks, range -4.0 to +29.5 points, so we report "no loss", not "better"), and recovered from all three planted faults within 1 to 2 rounds.

<details>
<summary>Benchmark table, plots, and real-installation numbers (25–29 November 2026)</summary>

<br />

| Starting point | Before | After (6 rounds) | Change (54 sealed tasks) | Memory text / message |
| --- | --- | --- | --- | --- |
| As shipped | 0.815 | **0.926** | +11.1 points *(range -4.0 to +29.5)* | 116 → 70 tokens |
| Fault: at most 2 memories | 0.787 | **0.917** | +13.0 points | 73 → 52 tokens |
| Fault: only near-best matches | 0.722 | **0.852** | +13.0 points | 61 → 45 tokens |
| Fault: almost nothing recalled | 0.611 | **0.778** | +16.7 points *(+11.9 proven on 84 tasks)* | 20 → 32 tokens |

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/results-learning-dark.png" />
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/results-learning.png" alt="Left: recall accuracy on 54 sealed tasks across six learning rounds from four starting points. Right: 24 proposals comparing practice gain against unseen gain, with 4 admitted and 20 rejected." width="900" />
  </picture>
</p>

- **Without the judge:** Accepting every proposal drops sealed accuracy from 0.926 to 0.889. Rejected proposals are cooled down for 30 days.
- **Real installation (25–29 Nov 2026):** Dodaios automatically built **476 tasks** from real work (199 recall, 142 briefs, 126 coding, 9 first move). One change passed and stayed: equal accuracy on 54 deciding tasks and **31% cheaper** (143 → 122 tokens; 35 sealed tasks moved 0.357 → 0.500, range -5.5 to +32.0, not proven yet). Five other proposals were rejected.
- **Lead conversation scoring:** 89.3% lifetime score across 303 real turns over 12 rated weeks.

Full design docs: [Self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-improvement.md) · [Self-building loop](https://github.com/Dodaios/Dodaios/blob/main/docs/self-build.md) · [Safe self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-change.md) · [Coding run verification](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md)

</details>

## 04 · One local app for the whole desk

Everything that normally splits across six disconnected windows lives inside one desktop app on Windows, macOS, and Linux:

- **Agentic IDE:** 9 coding agents as chats or real terminals, up to 4 threads side by side, teams of 2 to 8, built-in code editor, Git client, and terminal agents over SSH on your own servers.
- **Docs, decks, sheets, and whiteboards (Nodes):** 7 node types generated from one sentence, editable by hand, sandboxed with network off, with 12-version undo.
- **Real hands:** its own live browser next to the chat, desktop computer use, **48 plugins** in the catalog, any **MCP server**, and a readable, editable memory backed by quotes of your own words.
- **Open-source and local-first:** Apache 2.0, runs on your hardware, and works as a headless server (`dodaios serve`) when there is no screen.

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/plugins.png" alt="Dodaios plugin catalog showing GitHub, Vercel, Notion, Slack, Linear, Google Calendar, Gmail, Outlook, Dropbox, and Google Drive" width="900" />
</p>

---

## Built with itself

**1,500 merged pull requests. 72 releases. Up to 488 pull requests in a single week.**

Since 31 May 2026, Dodaios has been built the same way it works: **1,393** of those pull requests came from the maintainer's account directing coding agents through the same checks and merge queue.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/results-shipping-dark.png" />
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/results-shipping.png" alt="Weekly pull requests merged into Dodaios from September to November 2026: 10, 80, 76, 144, 104, 195, 90, 488, 139, 125, and 26 in the unfinished week. 1,500 total." width="900" />
  </picture>
</p>

## Straight answers

- **Your plans and keys:** Dodaios sells no model access and never signs in for you. It launches each coding agent's official CLI and you sign in yourself (some require a paid plan; four run on API keys). Your use of each service follows its own terms. ([Providers and API keys](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md))
- **What stays on disk vs. what leaves:** Chats, memory, nodes, settings, and learned state are stored as local files on your machine. Models and connected services receive what their part of a request needs. Signing in to Google, Slack, or Figma goes through a small OAuth token service that the project runs. ([Privacy and local data](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md))
- **Permissions and brakes:** A new chat starts in **Bypass permissions**, where nothing asks. Switch to an asking mode and moving money, handling credentials, permanent deletion, and first contact with someone new always wait for your yes. ([Safety and approvals](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md))
- **What self-improvement does *not* do yet:** Today it tunes settings, prompt lines, and coding-agent steering; only recall has enough real deciding tasks to land changes so far (first-move, brief, and coding tasks are collected and growing). It does not yet write lessons from failed runs, revise skills by measurement, improve its own learners, or edit its own source code. Learning rounds run only while you are away, only on a subscription or local model (never a pay-per-token API key), and never past 20% of a usage window.
- **Previews and platforms:** Twilio phone calls are an early preview. The phone companion is a local web app served by your computer. In Slack, only the owner of the Slack app gets replies. Two of the 48 catalog plugins passed a recorded end-to-end run; the rest carry a Preview badge. Windows 11 has the deepest recorded live sign-off so far.

## Docs, contributing, and license

Every guide is also searchable inside the app under **Docs**:
[Feature tour](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md) ·
[First-run setup](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md) ·
[Architecture](https://github.com/Dodaios/Dodaios/blob/main/docs/architecture-overview.md) ·
[Troubleshooting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) ·
[Contributing](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) ·
[Discord](https://discord.gg/x7USduHxbc)

Thanks to everyone who has shipped something here:

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <!-- i18n-allow -->
<a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <!-- i18n-allow -->
<a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

Apache 2.0 ([LICENSE](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · [NOTICE](https://github.com/Dodaios/Dodaios/blob/main/NOTICE) · [Trademark](https://github.com/Dodaios/Dodaios/blob/main/docs/legal/TRADEMARK.md) · [Sponsors](https://github.com/Dodaios/Dodaios/blob/main/docs/legal/SPONSORS.md)). Dodaios is an independent project: the third-party tools it runs belong to their makers, and supporting a tool does not imply endorsement. Until October 2026 Dodaios was called Personal Jarvis ([why the name changed](https://dodaios.ai/blog/personal-jarvis-is-now-dodaios/)).
