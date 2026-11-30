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

<h3>A Self-Improving Agent That Sets Its Own Goals<br />and Directs Your Coding Agents</h3>

<!-- the promise: word for word everywhere (docs/positioning.md) -->
<p><b>One self-improving AI agent that manages them all.</b></p>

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
  <a href="#abstract">Abstract</a> ·
  <a href="#2-method">Method</a> ·
  <a href="#3-experiments">Experiments</a> ·
  <a href="#4-limitations-and-future-work">Limitations</a> ·
  <a href="#install">Install</a> ·
  <a href="#your-plans-and-keys">Your plans</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="https://dodaios.ai">Website</a> ·
  <a href="https://discord.gg/x7USduHxbc">Discord</a>
</p>

<p><sub>Only here to run it? <a href="#install">Install</a> is one command.</sub></p>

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

## Abstract

We introduce **Dodaios**, to our knowledge the first open-source desktop agent
that improves itself by measurement on its user's own work, with nobody in
the loop.

Dodaios consists of three key components: 1) a **curriculum of its own**,
which finds its next goal in the work you repeat and in what it cannot
measure yet; 2) a **working loop**, which briefs coding agents side by side,
checks what they did and corrects it; and 3) an ever-growing **skill
library** of the skills, routines, notes and settings that held up.

A judge that Dodaios cannot change stands around these three. It tests every
change Dodaios makes to itself on tasks built from your own past work. A
change stays only when it is better, or as good and cheaper. Dodaios uses its
models as black boxes, on the plans and keys you already have. No model is
trained or fine-tuned.

We measure this on a benchmark that anyone can rerun with one command. There
Dodaios cuts the memory text it adds to a prompt by 40 %, with no measured
loss of accuracy (0.815 → 0.926 on held-out tasks). It wins its accuracy back
each of the three times we break one of its settings on purpose. And it
turns down 20 of the 24 changes its own learner proposed.

Dodaios itself is built this way: one person directing coding agents has
merged 1,393 pull requests into this repository, up to 488 in a single week.

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/results-learning.png" alt="Two plots. Left: recall accuracy on sealed tasks over six learning rounds, from four starting points. As shipped it rises from 0.815 to 0.926; from three planted faults it rises from 0.787 to 0.917, from 0.722 to 0.852 and from 0.611 to 0.778. Right: the 24 changes the learner proposed, the gain it saw on its practice tasks against the gain measured on tasks it never saw, each with its range. Four were admitted and twenty declined." width="880" />
</p>
<p align="center">
  <sub><b>Figure 1:</b> Dodaios improves itself round by round and wins accuracy back after planted faults, with no person in the loop (<b>a</b>). Its learner proposed 24 changes; the judge measured each one on tasks the learner never saw and let 4 in (<b>b</b>). Reproduce it with <code>python -m dodaios.rsi.night --sandbox --nights 6</code>.</sub>
</p>

## 1 Introduction

Coding agents are good at one task. They are not lifelong learners. The
hundredth task starts where the first one did: somebody has to say what comes
next, and somebody has to watch the terminal until it is done.

Consider how a good engineer works after joining your team. They (1) pick up
the next piece of work from what they see, without being told; (2) check
their own result, fix what failed, and keep what worked for the next time;
(3) get better at the job itself, and not only at single tasks. And nobody
takes their word for it: their work is reviewed.

Towards these goals we built Dodaios. It is one assistant on your computer
that you talk or write to. It sets its own goals, directs many coding agents
at once, and keeps what worked. What makes it more than a wrapper is a fourth
part: a judge that measures whether a change to Dodaios made Dodaios better,
on tasks from your own work, before the change may stay (Fig. 2). The
inspiration is the open-ended agent of Wang et al.,
[Voyager](https://arxiv.org/abs/2305.16291) (2023), which explored a game
with a curriculum, a skill library and a loop that fed errors back. A game
says at once whether a task is done. Daily work has no scoreboard, so
Dodaios builds one.

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/method-overview.png" alt="The three key components of Dodaios side by side. Sets its own goals: its own curriculum, with example goals such as building a skill for the weekly report. Acts, checks, corrects: the working loop, with coding agents side by side. Keeps what worked: its skill library of skills, routines, notes and settings. Below them, learns to learn: a judge it cannot change measures every change to itself on your own past work." width="880" />
</p>
<p align="center">
  <sub><b>Figure 2:</b> Dodaios consists of three key components: a curriculum of its own, a working loop that directs coding agents, and a skill library. A judge it cannot change measures every change it makes to itself.</sub>
</p>

## 2 Method

### 2.1 A curriculum of its own

Dodaios does not wait for a prompt to decide what to do next. Its goals come
from two places.

**The work you repeat.** Dodaios counts your requests: the same request on
three days, the same habit on the same weekday for three weeks, the same
correction twice. When a need crosses its threshold, Dodaios decides by
itself what would take that work off you, and builds the smallest thing that
does: a note, a skill, a routine or an agent. "Build nothing" is a valid
answer. Dodaios does not ask you first. What it builds goes live on trial,
and one click takes it back.

**What it cannot measure yet.** While you are away, Dodaios runs a learning
round. It looks for the places where it still lacks evidence, and sets
itself a goal that fills the gap. It builds more tasks where a part of its
benchmark is too thin. It tries a setting that nobody has tried. It checks
last week's change again.

### 2.2 A working loop that directs many agents

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/method-orchestration.png" alt="A pipeline from left to right. You say what you want. Dodaios writes a brief for each agent. Three coding agents work in parallel. A verdict follows: tests, checks, landed. The result is a pull request and a report. Dodaios follows every run, so you do not have to watch a terminal." width="880" />
</p>
<p align="center">
  <sub><b>Figure 3:</b> From one sentence to a pull request. Dodaios writes the brief, runs coding agents in parallel, follows every run and gives each one a verdict.</sub>
</p>

You say what you want. Dodaios writes a brief for each coding agent, starts
them side by side and follows their work, so you do not have to watch a
terminal. It runs Claude Code, Codex, Cursor CLI and six more, as chat
threads and terminals in one window, in teams of two to eight, on your
computer or on your own servers.

Every order Dodaios gives a coding agent gets a verdict: how the run ended,
whether it weakened a check, whether the change landed, and what the
repository's checks say. Dodaios can also wait for those checks and order
fixes. It switches this on for a kind of work only after it has measured
that more runs pass with it.

This is how your product gets built while you decide what it should be.

### 2.3 A skill library that grows

What held up is kept and used again.

- **Skills, routines and agents** that Dodaios built go live on trial, marked
  as built by Dodaios. They stay when you use them and are archived when you
  do not. One click takes any of them back.
- **Notes to itself.** When a tool failed and a later call worked, Dodaios
  writes down how, and the note rides along in later prompts.
- **Settings that passed the judge**: how much of its memory a message brings
  up, which fixed instructions its prompt carries, and how it steers coding
  agents.
- **A memory of you** that you can read and edit, learned from what you said
  and backed by a quote of your own words.

### 2.4 Learning to learn

An agent that judges its own work can talk itself into anything. So the part
of Dodaios that decides is a kernel that Dodaios cannot edit.

- **A benchmark from your own work.** Dodaios makes tasks with a known answer
  from your merged pull requests, your memory and your messages. Each task
  falls into one of four fixed groups: 40 % to practise on, 25 % to decide
  on, 15 % to check a change again, 20 % sealed and only reported. A task a
  learner has seen is never a task Dodaios is graded on.
- **A gate with fixed rules.** A change goes in only when it is better on the
  deciding tasks, or as good and at least 5 % cheaper. With fewer than 30
  tasks, nothing is decided. One group of tasks may be used for twelve
  decisions. After that it needs new tasks, so Dodaios cannot fit itself to
  the tasks it is judged on.
- **A second look.** Every change that went in is checked again in later
  rounds on other tasks, and taken back when it no longer pays.
- **A registry.** It keeps the exact text from before each change and the
  evidence that let the change in.

"Better" has one meaning: Dodaios as it is now against Dodaios as it ships,
on the same tasks, with the same model. A new model moves both sides alike,
so it cannot pass as learning. A change that can be measured needs nobody's
approval, and no approval can replace a measurement. You keep two controls:
**Stop** and **Take back**.

## 3 Experiments

### 3.1 Setup

**The reproducible benchmark.** The repository ships a seed suite: the memory
of one invented person (150 memories) and 330 messages she might send. Of
those, 60 need no memory, 40 ask for the newer of two facts, and 62 share
more words with a wrong memory than with the right one. A message scores by
how many of the memories it needs reach the model. A message that needs no
memory scores 1 only when none is shown. The suite calls no model, so every
number below is the same on every computer:

```bash
python -m dodaios.rsi.bench                        # Dodaios as it ships
python -m dodaios.rsi.night --sandbox --nights 6   # six learning rounds in a throwaway installation
python -m dodaios.rsi.night --sandbox --plant recall.min_score=12 --nights 6   # start from a planted fault
```

**A real installation.** We also report the maintainer's own installation of
release 5.7.0: five learning rounds from 25 to 29 November 2026, on tasks
Dodaios built there from the maintainer's memory, messages and merged pull
requests.

### 3.2 Results

**It improves itself.** Starting from the settings it ships with, Dodaios
proposed a stricter match for its memory recall in the first round. The gate
admitted it as "as good on 84 tasks, and 51 % cheaper". On the 54 sealed
tasks, accuracy went from 0.815 to 0.926 and the memory text added to a
prompt fell from 116 to 70 tokens (Fig. 1a). The saving is certain. The gain
of 11.1 points has a range of -4.0 to +29.5, so on a suite this small we
claim "no loss", not "better".

**It recovers from faults.** We planted three faults. Each one is a setting
pushed to the bad end of its allowed range. Then we let Dodaios run alone
(Table 1). Accuracy
came back within one or two rounds every time, and in two of the three
cases it ended above Dodaios as it ships. From the worst fault, the first
repair was proven better on 84 tasks: +11.9 points, range +2.0 to +21.0.

<p align="center"><sub><b>Table 1:</b> Recall accuracy on 54 sealed tasks before and after six learning rounds. Dodaios as it ships scores 0.815.</sub></p>

| Starting point | Before | After | Change | Memory text per message |
| --- | --- | --- | --- | --- |
| As shipped | 0.815 | **0.926** | +11.1 points | 116 → 70 tokens |
| Fault: at most two memories per message | 0.787 | **0.917** | +13.0 points | 73 → 52 tokens |
| Fault: only near-best matches are shown | 0.722 | **0.852** | +13.0 points | 61 → 45 tokens |
| Fault: almost nothing is recalled | 0.611 | **0.778** | +16.7 points | 20 → 32 tokens |

**The judge is what makes it safe.** Across the four runs the learner
proposed 24 changes, each of which looked like a gain or a saving on its
practice tasks. The gate let in 4 and turned down 20 (Fig. 1b). When we
remove the judge and apply every proposal of the first run, sealed accuracy
is 0.889 instead of 0.926 (a difference that is itself within the range of a
suite this small). Taking everything the learner likes was not better than
taking what was measured, and it is how a fault gets in. A proposal that is
turned down is not asked again for 30 days.

**It holds on real data.** On the maintainer's installation Dodaios built 476
tasks by itself (199 for recall, 142 for briefs, 126 for coding, 9 for the
first move); nobody wrote one by hand. One change passed the gate and stayed:
as good on 54 tasks and 31 % cheaper, and it held again on 21 new tasks. On
35 sealed tasks the memory text per message fell from 143 to 122 tokens, and
accuracy stood at 0.500 against 0.357 as shipped (range -5.5 to +32.0 points,
so not proven yet). Five further proposals were turned down.

**It serves the person it works for.** Dodaios scores every turn of its lead
conversation from what happened next: did the turn finish, did a tool fail,
did the person correct it, ask again or undo it. Over 303 real turns in 12
rated weeks the lifetime score is 89.3 %. When Dodaios states how sure it is,
it is right about as often as it claims: 29 scored predictions, Brier score
0.065.

**It ships.** Dodaios is built with coding agents that one person directs.
Since 31 May 2026 this repository has merged 1,500 pull requests and cut 72
releases; 1,393 of the pull requests came from the maintainer's account, up
to 488 in one week (Fig. 4). Every one passed the same checks and the same
merge queue.

<p align="center">
  <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/readme/results-shipping.png" alt="A bar chart of pull requests merged into Dodaios per week from 21 September to 30 November 2026: 10, 80, 76, 144, 104, 195, 90, 488, 139, 125 and 26 in the last, unfinished week. 1,500 in total, 1,393 of them by one person directing coding agents." width="880" />
</p>
<p align="center">
  <sub><b>Figure 4:</b> Pull requests merged into this repository per week. One person directs the coding agents that write them.</sub>
</p>

## 4 Limitations and future work

**Small benchmarks prove only large effects.** On 54 sealed tasks a gain of
11 points still has a range that includes zero. To show "as good and
cheaper" when the true difference is zero, a real installation needs about
120 tasks to decide on. One person's use builds tasks slowly.

**One area has decided so far.** The first move on a request and the brief
for a coding agent have a check and tasks, but too few tasks from real use
to decide on. Coding tasks from past pull requests are stored; nothing runs
them yet.

**The learners are fixed code.** Dodaios tunes its settings, its prompt
lines and its steering. It does not yet write lessons from failed runs,
revise a skill by measurement, improve its own learners, or change its own
code. Its goals come from your repeated work and from what its benchmark
lacks, not yet from a view of its own abilities.

**Cost.** A learning round spends model calls. It runs only while you are
away, only on a subscription or a local model, never on a key that bills per
token, and never more than 20 % of a usage window.

The work is tracked in
[issue #1921](https://github.com/Dodaios/Dodaios/issues/1921). The method is
described in full in
[Self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-improvement.md),
[Self-building loop](https://github.com/Dodaios/Dodaios/blob/main/docs/self-build.md),
[Safe self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-change.md)
and
[Coding run verification](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md).

## 5 Getting started

https://github.com/user-attachments/assets/37cdc5a5-30d6-49c8-92ff-3454a075569f

<p align="center">
  <sub>A real recording at 60 frames a second, played at the speed it was filmed; the waits for the models are cut out. It was recorded with Claude Fable 5.2 and Claude Opus 5.5 through Claude Code. The code change, test runs and commit are real. <a href="https://github.com/Dodaios/Dodaios/blob/main/assets/demo/readme/dodaios-demo.mp4"><b>Watch the video</b></a> (MP4, 42 s, 2.5 MB)</sub>
</p>

### Install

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

### See it learn

Open **Self-improvement** in the app. The page shows what Dodaios changed in
itself, the measurement that let each change in, and the two controls,
**Stop** and **Take back**.

### What else is in the app

| Part | What it does |
| --- | --- |
| **Voice** | A wake word you choose, spoken conversation, and dictation into any app. |
| **Your computer** | Its own browser, a terminal, computer use, 48 plugins and any MCP server. |
| **Documents** | Docs, slides, sheets, analytics, whiteboards and clips, made from a sentence and edited by hand. |
| **On the way** | The same conversation in the phone app, in Telegram and in Slack. |

The [feature tour](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md)
shows every part on one page, with pictures.

## Your plans and keys

Dodaios costs nothing: no Dodaios account, no paid tier. It sells no model
access and never signs in for you. It starts each coding agent's official
command-line tool, and you sign in to each one yourself, so the agents run on
the plans and keys you already have. Claude Code, for example, needs a paid
Claude plan. Your use of each service follows that service's own terms.
[Providers and API keys](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md)

## Good to know

- **Your data.** Chats, memory, documents, settings and everything Dodaios
  learned are files on the computer that runs it. A model or a connected
  service gets what it needs for its part of a request. Signing in to the
  Google, Slack or Figma plugin goes through a small token service that the
  project runs.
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

The same guides are in the app under **Docs**, with search.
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
