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
  <a href="#what-it-does-today">What it does</a> ·
  <a href="#how-it-learns">How it learns</a> ·
  <a href="#what-it-has-learned-so-far">Results</a> ·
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

Dodaios is an open-source desktop app built around one assistant. You talk or
write to it. It briefs your coding agents, follows their work and reports
back, on your computer and on the plans and keys you already have.

And it improves itself while you use it. It notices the work you repeat and
builds a skill for it. It measures on your own past work whether a change
made it better. It takes back what did not. No model is trained for this:
what improves is everything around the model.

https://github.com/user-attachments/assets/37cdc5a5-30d6-49c8-92ff-3454a075569f

<p align="center">
  <sub>A real recording at 60 frames a second, played at the speed it was filmed; the waits for the models are cut out. It was recorded with Claude Fable 5.2 and Claude Opus 5.5 through Claude Code. The code change, test runs and commit are real. <a href="https://github.com/Dodaios/Dodaios/blob/main/assets/demo/readme/dodaios-demo.mp4"><b>Watch the video</b></a> (MP4, 42 s, 2.5 MB)</sub>
</p>

## What it does today

Everything in this section is in the release you install.

**It works for you**

| What | How it works today |
| --- | --- |
| **Runs your coding agents** | Claude Code, Codex, Cursor CLI and six more, as chat threads and terminals in one window. Four threads side by side, teams of two to eight, on your computer or on your own servers. The assistant writes the brief, follows the work and reports back. |
| **Talks and listens** | A wake word you choose, spoken conversation, and dictation into any app. |
| **Uses your computer** | Its own browser, a terminal, computer use, 48 plugins and any MCP server. |
| **Makes documents** | Docs, slides, sheets, analytics, whiteboards and clips, made from a sentence and edited by hand. |
| **Remembers** | A memory of you, your people and your projects that you can read and edit. |
| **Goes with you** | The same conversation in the phone app, in Telegram and in Slack. |

**It improves itself**

| What | How it works today |
| --- | --- |
| **It sets its own goals** | It counts what you ask for again and again, for example the same request on three days. Then it decides by itself what would take that work off you, and builds it: a note, a skill, a routine or an agent. Nobody has to ask, and no card waits for your approval. |
| **It tries what it built** | A build goes live on trial, marked as built by Dodaios. It stays only when you use it. One click takes it back. |
| **It learns to learn** | While you are away, a learning round runs, also with the window closed. It makes tasks with a known answer from your merged pull requests, your memory and your messages. Then it tries changes to itself: 13 settings of its memory recall, the standing lines of its prompt, and the way it steers coding agents. |
| **It measures before it changes** | A change goes in only when it is better, or as good and cheaper, on tasks that no learner has seen. Later rounds check it again on other tasks and take it back when it no longer pays. |
| **It corrects its mistakes** | When a tool failed and a later call worked, it writes itself a note for the next time. Every order it gives a coding agent gets a verdict: how the run ended, whether it weakened a check, whether the change landed. |
| **It shows its work** | The **Self-improvement** page lists every change it made to itself, with the measurement that let it in. You have two controls: **Stop** and **Take back**. |

## How it learns

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/learning-loop.png" alt="The goal and learning loop of Dodaios. Five steps in a circle: set a goal, act, check, correct, keep what worked. In the middle the outer loop, learn to learn, reaches every step. Below it the judge, a kernel the assistant cannot change." width="880" />
</p>

1. **Set a goal.** The assistant picks its next piece of work from what it
   sees: a request you keep repeating, an area with too few tasks to decide
   on, a setting that has not been tried.
2. **Act.** It works with tools, plugins and skills, and it hands longer work
   to coding agents.
3. **Check.** Tests, a judge and its own benchmark say whether it worked. The
   benchmark has a check for memory recall, for the first move on a request,
   and for the brief a coding agent gets.
4. **Correct.** It can wait for a coding agent's checks and order fixes. It
   turns that on for a kind of work only after it measured that more runs
   pass. A learned change that stops paying is taken back by itself.
5. **Keep what worked.** A solution that held up stays as a skill, a routine,
   a note or a setting, and the next goal builds on it.

**Learn to learn** is the loop around these steps. It does not solve a task.
It changes how the assistant works on every later task: how much of its
memory it brings up, which lines its prompt carries, how long it waits for a
coding agent's checks.

## How the parts fit

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/system-overview.png" alt="How the parts of Dodaios fit. You ask the assistant, it hands work to coding agents and tools, every turn and run is recorded, a benchmark is built from your own past work, learners propose changes, a gate measures them, a registry applies them on trial with an undo, and the assistant runs on what it learned. Benchmark, gate and registry are a kernel the assistant cannot change." width="880" />
</p>

- **Learners propose, the kernel decides.** The assistant cannot edit the
  benchmark, the gate or the registry, and it cannot edit what they read
  their evidence from.
- **"Better" has one meaning.** The assistant as it is now runs against the
  assistant as it ships, on the same tasks, with the same model. The
  difference is the *learned advantage*. A new model moves both sides alike,
  so it cannot pass as learning.
- **The tasks come from your own work.** Each task falls into one of four
  fixed groups: one to practise on, one to decide on, one to check again, and
  one that is only reported. A task a learner has seen is never a task the
  assistant is graded on.
- **A measurement, not an approval.** A change that can be measured needs
  nobody's yes, and no yes can replace a measurement. A change that cannot be
  measured is not applied. Changes to who the assistant is, or to how it is
  judged, wait for you.
- **Every change can be undone.** The registry keeps the exact text from
  before each change, and the evidence it was let in on.
- **On your computer, and it survives updates.** What it learned is in SQLite
  files in the data directory. Tasks from your memory are made with the model
  your assistant already answers on, on its subscription or a local model,
  never on a key that bills per token.

The details are in
[Self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-improvement.md),
[Self-building loop](https://github.com/Dodaios/Dodaios/blob/main/docs/self-build.md),
[Safe self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-change.md)
and
[Coding run verification](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md).

## What it has learned so far

The numbers are from the maintainer's own installation, five learning rounds
from 25 to 29 November 2026:

- The rounds built the tasks themselves, from the maintainer's memory,
  messages and merged pull requests.
- One change passed the gate and stayed: the memory recall now needs a
  minimum match before it shows a memory. It was as good on 54 tasks and
  31 % cheaper.
- On 35 tasks that are only reported, the assistant as it is now scored
  14.3 points above the assistant as it ships. The range is -5.5 to +32.0, so
  a gain in quality is not proven yet. The saving is: on the same tasks the
  memory text added to a message fell from 143 to 122 tokens.
- The first move and the brief have a check, but too few tasks from real use
  to decide on yet.

You can run the loop yourself, without the app, from a source checkout:

```bash
python -m dodaios.rsi.bench                        # the seed benchmark, the same numbers on every computer
python -m dodaios.rsi.night --sandbox --nights 3   # three learning rounds in a throwaway installation
```

## Where the idea comes from

The impulse is the paper
[Voyager: An Open-Ended Embodied Agent with Large Language Models](https://arxiv.org/abs/2305.16291)
(2023). Its agent explored a game world with no fixed end, and no model was
trained for it. It had a curriculum that proposed the next task, a library
that kept every solution that worked, and a loop that fed errors back into
the next attempt.

Dodaios takes these three ideas out of the game and into daily work on a
computer, and adds two things. A game says at once whether a task is done;
daily work has no scoreboard. So Dodaios has a judge: a benchmark built from
your own past work, and a gate the assistant cannot change. And the loop
itself is something to improve, which is what "learning to learn" means here.

## Not built yet

- Goals for its own abilities. Today its goals come from your repeated work
  and from what its benchmark lacks.
- Lessons from failed runs, each one measured before it stays.
- A measurement for coding tasks. The tasks from your past pull requests are
  stored; nothing runs them yet.
- Skills that are revised by a measurement. Today a skill stays by use.
- Learners that improve themselves. Today the learners are fixed code.
- Changes to its own code. That part only watches until a code change can be
  measured.

The work is tracked in
[issue #1921](https://github.com/Dodaios/Dodaios/issues/1921).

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
- **Previews.** Phone calls need your own Twilio number and are an early
  preview. Most plugins still carry a Preview badge. The phone app is a web
  app that your computer serves. In Slack only the owner of the Slack app
  gets answers.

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
