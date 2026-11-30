<!-- Living document. Change it only when the maintainer asks for an update. The steps
     are in docs/positioning.md, "Updating the README". The one exception is the
     contributors block: its workflow rewrites it. -->
<div align="center">
<a href="https://dodaios.ai">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg" />
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" alt="Dodaios" width="112" />
  </picture>
</a>

<h1>Dodaios</h1>

<!-- the promise: word for word everywhere (docs/positioning.md) -->
<p><b>One self-improving AI agent that manages them all.</b></p>

<p>It sets its own goals, and it learns how to learn.</p>

<p>
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?label=release&amp;labelColor=0A0A0A&amp;color=FAFAFA" alt="Latest release" /></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-FAFAFA?labelColor=0A0A0A" alt="MIT" /></a>
  <a href="https://github.com/Dodaios/Dodaios/stargazers"><img src="https://img.shields.io/github/stars/Dodaios/Dodaios?labelColor=0A0A0A&amp;color=FAFAFA&amp;logo=github" alt="GitHub stars" /></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/discord-join-FAFAFA?labelColor=0A0A0A&amp;logo=discord&amp;logoColor=white" alt="Discord" /></a>
</p>

<p>
  <a href="https://trendshift.io/repositories/91076?utm_source=repository-badge&amp;utm_medium=badge&amp;utm_campaign=badge-repository-91076" target="_blank" rel="noopener noreferrer"><img src="https://trendshift.io/api/badge/repositories/91076" alt="Dodaios%2FDodaios | Trendshift" width="250" height="55"/></a>
</p>

<p>
  <a href="#the-idea">The idea</a> ·
  <a href="#the-loop-at-a-glance">The loop</a> ·
  <a href="#where-it-stands">Where it stands</a> ·
  <a href="#install">Install</a> ·
  <a href="#your-plans-and-keys">Your plans</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="https://dodaios.ai">Website</a> ·
  <a href="https://discord.gg/x7USduHxbc">Discord</a>
</p>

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

</div>

Dodaios is an open-source desktop app built around one assistant. Today it
briefs your coding agents, follows their work and reports back, on your
computer and on the plans and keys you already have.

This page is about where it is going: an assistant that picks its own next
goals, keeps what worked as skills it can use again, corrects its own
mistakes, and gets better at getting better. No model is trained for this.
What improves is everything around the model.

> **Where this stands.** This is research and building in progress, not a
> finished system. The part that measures whether a change made the assistant
> better runs today. Open-ended goals and the level that improves the learning
> itself are still research. Every part below is marked **today**, **partly**
> or **vision**.

## The idea

| Pillar | What it means | State |
| --- | --- | --- |
| **Its own goals** | The assistant decides what to work on next, from its state, its progress and the gaps it sees. Nobody has to ask. | partly |
| **Learning to learn** | It does not only collect results. It improves how it works: its strategies, its prompts, its procedures and its checks. | partly |
| **Skills it keeps, mistakes it corrects** | A solution that held up becomes a skill it can use again. A failure goes back into the next attempt. | partly |

The impulse is the paper
[Voyager: An Open-Ended Embodied Agent with Large Language Models](https://arxiv.org/abs/2305.16291)
(2023). Its agent explored a game world with no fixed end, and no model was
trained for it. It had three parts:

- a **curriculum** that proposed the next task from what the agent could already do;
- a **skill library** that kept every solution that worked, as code to call again;
- a **loop** that fed errors and a self-check back into the next attempt.

Dodaios takes these three ideas out of the game and into daily work on a
computer. Two things change on the way.

1. **Daily work has no scoreboard.** A game says at once whether a task is
   done. An assistant that judges its own work can talk itself into anything.
   So Dodaios got the judge first: a benchmark built from your own past work,
   and a gate that the assistant cannot change.
2. **The loop itself can improve.** This is the meta level. The assistant
   should get better at setting goals, at briefing and at checking, and not
   only at single tasks.

## The loop at a glance

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/learning-loop-dark.svg" />
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/learning-loop-light.svg" alt="The goal and learning loop: set a goal, act, check, correct, keep what worked. An outer loop, learn to learn, improves the loop itself. A kernel the assistant cannot change judges every change." width="880" />
  </picture>
</p>

- **1 Set a goal** (partly). Today the assistant counts what you do again and
  again, and decides by itself what would take that work off you: a note, a
  skill, a routine or an agent. A learning round also decides by itself what
  to measure and what to try. It does not yet set goals for its own abilities.
- **2 Act** (today). It works with tools, plugins and skills, and it hands
  longer work to coding agents.
- **3 Check** (today, in three areas). Memory recall, the first move on a
  request and the brief for a coding agent are measured on tasks with a known
  answer. Every coding run gets a verdict.
- **4 Correct** (today). Where it has proved to pay, the assistant waits for a
  coding agent's checks and orders fixes. A learned change that stops paying
  is taken back by itself. You can undo any change with one click.
- **5 Keep what worked** (partly). Skills, routines and agents go live on
  trial and stay only when you use them. After a tool failed and a later call
  worked, the assistant writes itself a note. Settings that passed the gate
  stay. Skills and notes are kept today, but not measured yet.
- **The outer loop: learn to learn** (partly, the rest is vision). Today the
  gate lets in measured changes to 13 settings of the memory recall, to the
  standing lines of the prompt, and to how coding agents are steered. The
  learners that propose these changes are fixed code. An assistant that
  improves its own learners is the vision.

## How the parts fit

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/system-overview-dark.svg" />
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/system-overview-light.svg" alt="How the parts fit. Works today: you, the assistant, the work, the record, the benchmark, the gate, the registry, what it has learned, and the learners. Benchmark, gate and registry are a kernel the assistant cannot change. Vision, in research: its own goals, lessons and skills, learning to learn, and a wider reach." width="880" />
  </picture>
</p>

- **Learners propose, the kernel decides.** The assistant cannot edit the
  benchmark, the gate or the registry, and it cannot edit what they read
  their evidence from.
- **"Better" has one meaning.** The assistant as it is now runs against the
  assistant as it ships, on the same tasks, with the same model. The
  difference is the *learned advantage*. A new model moves both sides alike,
  so it cannot pass as learning.
- **The tasks come from your own work**: your merged pull requests, your
  memory and your messages. A task that a learner has seen is never a task
  the assistant is graded on.
- **A measurement, not an approval.** A change that can be measured needs
  nobody's yes, and no yes can replace a measurement. A change that cannot be
  measured is not applied. Changes to who the assistant is, or to how it is
  judged, wait for you. You can always stop and undo.
- **On your computer, and it survives updates.** What it learned is in SQLite
  files in the data directory. Tasks from your memory are made with the model
  your assistant already answers on, on its subscription or a local model,
  never on a key that bills per token.

## Where it stands

| Part | State | What exists |
| --- | --- | --- |
| The judge: benchmark, gate, registry, learning rounds | today | Runs while you are away, also with the window closed. A page in the app shows every change with its numbers. [How it works](https://github.com/Dodaios/Dodaios/blob/main/docs/self-improvement.md) |
| A verdict for every coding run | today | Which model and tool, how it ended, whether it weakened a check, whether it landed. [Coding run verification](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| Measured learning | today, narrow | Three areas: memory recall, the first move, the brief for a coding agent. |
| Self-built skills, routines, agents and notes | today, not measured | They go live on trial and stay by use. [Self-building loop](https://github.com/Dodaios/Dodaios/blob/main/docs/self-build.md) |
| Every self-change recorded, with an exact undo | today | [Safe self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-change.md) |
| Lessons from failed runs, measured skills | next | Planned as learners. Not in the app yet. |
| Changes to its own code | paused | The loop only watches until a code change can be measured. |
| Open-ended goals of its own | vision | Research. The open question: how does an assistant propose a goal whose success it can check? |
| The meta level: improving the learners | vision | Research. |

First numbers, small on purpose: in five learning rounds on a copy of the
maintainer's own data (24 November 2026) the gate let in two changes and
turned one down. The learned advantage on 36 sealed tasks went from 0 to
+11.1 points, and the memory text added to a message fell from 112 to 43
tokens on average. That is one computer and one area. It shows that the loop
closes. It does not show how far it carries.

**What comes next**

1. Lessons from failed runs, each one measured before it stays.
2. A check for coding tasks. The tasks from past pull requests are stored;
   nothing measures them yet.
3. Checks for whole turns and for answers, the second by a blind jury of
   other model families.
4. Skills that are revised by a measurement, not only kept by use.
5. The meta level, and goals the assistant sets for its own abilities.

**Try it and follow along**

- In the app, open **Self-improvement** in the workspace: the state, the
  learned advantage per area, every change with its measurement, and
  **Take back**.
- From a source checkout, the loop runs without the app:

  ```bash
  python -m dodaios.rsi.bench                        # the seed benchmark, the same numbers on every computer
  python -m dodaios.rsi.night --sandbox --nights 3   # three learning rounds in a throwaway installation
  ```

- The work is tracked in
  [issue #1921](https://github.com/Dodaios/Dodaios/issues/1921). Questions
  and ideas go to [Discord](https://discord.gg/x7USduHxbc).

## What you can use today

https://github.com/user-attachments/assets/37cdc5a5-30d6-49c8-92ff-3454a075569f

<p align="center">
  <sub>A real recording at 60 frames a second, played at the speed it was filmed; the waits for the models are cut out. It was recorded with Claude Fable 5.2 and Claude Opus 5.5 through Claude Code. The code change, test runs and commit are real. <a href="https://github.com/Dodaios/Dodaios/blob/main/assets/demo/readme/dodaios-demo.mp4"><b>Watch the video</b></a> (MP4, 42 s, 2.5 MB)</sub>
</p>

One assistant that you name and talk to by voice or chat. It runs your coding
agents side by side, makes docs, decks, sheets and whiteboards, and keeps a
memory you can read. The
[feature tour](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md)
shows every part on one page.

## Install

macOS and Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

Windows, in PowerShell:

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

The installer sets up its own Python environment, adds a launcher and opens
the app. On the first start you give the assistant a name (it is also the
wake word), connect one model and choose how you want to talk to it. For
coding work, install at least one coding agent, such as Claude Code or Codex,
and sign in to it.

```bash
dodaios            # start the desktop app
dodaios update     # install the newest release
```

<details>
<summary>Desktop installers, pipx and servers</summary>

<br />

Download the installer for your system from the latest release:

| Windows | macOS | Linux |
| --- | --- | --- |
| [Dodaios-Setup-x64.exe](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) | [Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) | [AppImage, x86_64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) |

Each release lists the checksums in `installers-SHA256SUMS.txt`. The
installers are not signed yet: Windows shows a warning, and macOS asks you to
allow the app once in System Settings, under Privacy & Security. The
[code signing policy](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)
says where that stands.

With pipx you get the smaller server package, without a desktop launcher. On a
Linux server without a screen, the installer takes `--headless`, and
`dodaios serve` starts only the browser interface:

```bash
pipx install dodaios
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash -s -- --headless
dodaios serve      # browser interface only, for a server without a screen
```

Dodaios runs on 64-bit Windows, macOS and glibc-based Linux. The terminal
installer works on x86-64 and Arm64 and needs Python 3.11 to 3.14 and Git; it
fetches a missing Python and offers to install a missing Git. A graphics card
is optional. So far only Windows 11 has a recorded live sign-off.
[Install guide](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) ·
[Platform support](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md) ·
[Running it on a server](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

</details>

## Your plans and keys

Dodaios costs nothing: no Dodaios account, no paid tier. It sells no model
access and never signs in for you. It starts each coding agent's official
command-line tool, and you sign in to each one yourself, so the agents run on
the plans and keys you already have. Claude Code, for example, needs a paid
Claude plan. Your use of each service follows that service's own terms.
[Providers and API keys](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md)

## Good to know

- **Your data.** Chats, memory, documents, settings and everything the
  assistant learned are files on the computer that runs Dodaios. A model or a
  connected service gets what it needs for its part of a request. Signing in
  to the Google, Slack or Figma plugin goes through a small token service
  that the project runs.
  [Privacy and local data](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)
- **Asking first.** A new chat starts at Bypass permissions, where nothing
  asks. In an asking mode, moving money, handling credentials, permanent
  deletion and first contact with someone new always wait for your yes.
  [Safety and approvals](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md)
- **Not finished.** Besides the research above: phone calls need your own
  Twilio number and are an early preview, most plugins still carry a Preview
  badge, and the phone app is a web app that your computer serves.

## Documentation

The [feature tour](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md)
shows every part on one page, with pictures. The same guides are in the app
under **Docs**, with search.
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
