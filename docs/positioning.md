# Positioning: what Dodaios stands for

Decided by the maintainer on 15 November 2026; the promise was last changed on
25 November 2026. The README, the website and
every launch text follow this page. What a public text may and may not say is
in [positioning-claims.md](positioning-claims.md).

## Who it is for

People who work with AI all day and already pay more than one AI company.
Most are developers and technical founders. They run coding agents every day
and use a chat assistant, a dictation tool and a documents tool beside them.

They have enough tools. Each company they pay now builds its own app for
everything, around its own models and its own account. So they work in two or
three places, and none knows what happened in the others.

## The promise

> **One self-improving AI agent that manages them all.**

Use it word for word, and never alone: the vision line and a short intro, or
the definition, always follow. The vision line is "It sets its own goals,
and it learns how to learn." The README uses the vision line and the short
intro (two paragraphs, about 100 words); longer texts such as a launch post
can use the definition.

> Dodaios is a locally installed, open-source Python program that runs as a
> desktop app or as a headless server with a browser UI on Windows, macOS and
> Linux. It turns a personal AI assistant into the control center for the work
> you do on your computer.
>
> At its core is a "lead" assistant you can talk to by voice (wake word,
> dictation, real-time spoken conversation and, as an early preview, phone
> calls), by chat or from a paired phone. It isn't tied to one provider and
> works with Claude, OpenAI, Gemini or local Ollama models. It handles tasks
> itself through tools, computer use, plugins, CLIs and MCP servers. Above all,
> it hands work off to coding agents. They run side by side in a built-in
> Agentic IDE as real Claude Code or Codex terminals, on your computer or on
> your own servers over SSH, each with a call sign you can address by name, plus
> Git integration and task splitting. There is also a "society" of persistent,
> named agents that message each other.
>
> Long-running work is covered by memory (about you, the people around you and
> the assistant's own persona), standing tasks, workflows, skills and opt-in
> life admin. The assistant also makes its own outputs, such as documents,
> slides, sheets and dashboards, and can propose and build the skills, routines
> and agents it is missing. A trust layer sets hard limits: outside Bypass
> permissions, moving money, handling credentials, permanent deletion and first
> contact with someone new always need your confirmation. In short, Dodaios is
> a voice-driven, locally running operating system for AI agents that makes one
> assistant the conductor of your models, your coding agents and your own
> computer.

The maintainer wrote the definition himself and settled on it late in the
evening of 16 November 2026. On 25 November 2026 he put the one-liner above
it. "Manages them all" names the role Dodaios takes: like a chief of staff,
it takes the request, writes the brief for each coding agent, keeps watch
while they work and reports back, so the person decides and does not
babysit. "Self-improving" names what it does to itself while it is used; the
section "What the README says about self-improvement" says what that word
may claim.
A few places in the definition were
adjusted so that each sentence is true in the code on main: phone calls are a
preview, the coding agents (not the assistant) reach servers over SSH, life
admin is opt-in, the self-building loop makes skills, routines and agents, and
the hard limits do not hold in a chat set to Bypass permissions
([positioning-claims.md](positioning-claims.md)). "Operating system for AI
agents" is a figure of speech for what the app coordinates. Do not use it to
say that Dodaios is an operating system, and do not name another product as
the comparison.

The README is built on it: the one-liner and the vision line, a two-paragraph
intro, one recording that shows the assistant at work, what it does today in
two tables, two figures on how it learns and how the parts fit, the first
measured results, where the idea comes from, a short list of what is not
built, then the install commands and a few lines on plans and keys, data
and approvals. Everything else is in `docs/`.

Earlier promises:

- From 19 to 25 November 2026: "All your coding agents in one chat." The
  maintainer replaced it in the README with the self-improving line.
- On 19 November 2026: "Your chief of staff for coding agents."
  The maintainer replaced it the same day with the one-chat line and wrote
  a new first paragraph for the README to go with it.
- On 18 November 2026: "All your coding agents, managed from one chat."
  The maintainer replaced it the same evening with the chief-of-staff line.
- On 18 November 2026: "Be the CEO, not the babysitter of your coding agents."
  The maintainer replaced it the same evening with the one-chat line.
- Briefly on 18 November 2026: "Stop babysitting terminals. One assistant
  runs your coding agents for you." The maintainer replaced it the same day
  with a shorter line about the reader's role.
- From the evening of 16 November to 18 November 2026: "One voice-driven
  assistant that directs your models, your coding agents and your computer.",
  taken from the last sentence of the definition. The maintainer replaced it
  with a line that names the reader's problem first: watching one terminal per
  coding agent.
- Earlier in the evening of 16 November 2026: "Your AI-native office. Talk,
  write, build.", with the definition "Dodaios brings everything together: a
  voice assistant that knows your work, Nodes for docs, slides and sheets, and
  coding agents it runs for you. Open source, on your desktop, with the models
  you already use." The maintainer replaced it with his own definition, which
  says what the program is before what it holds.
- Until the evening of 16 November 2026: "Talk to one assistant. It runs your
  coding agents for you." It reduced Dodaios to one coding feature.
- Until the morning of 16 November 2026: "One workspace for everything you do
  with AI.", followed by a list of features in one sentence.

The problem it solves, in the reader's own day: the work is spread over a chat
app, a dictation app, a documents tool and a terminal per coding agent; none
of them knows what the others did; so the person copies between them and keeps
track. Dodaios puts it in one app on the computer, around one assistant that
keeps track.

Promise, definition and problem together hold the three things a model
maker's own app does not offer:

1. **Not one maker's.** Nine coding agents and eleven families of model
   providers work in one window.
2. **Yours.** Open source, on your computer, no Dodaios account, on the plans
   and keys you already have.
3. **One assistant, and you can talk to it.** It can look up what every agent
   did.

## What the README says about self-improvement

Asked for by the maintainer on 30 November 2026. The README leads with
Dodaios as a system that sets its own goals and learns to learn, and it says
what exists, in the present tense. Nobody installs an idea: a reader must be
able to tell from the page what the release does today. So every sentence
about self-improvement names something the code on main does, and says it
exactly: what it counts, when it runs, what decides, what the person can
undo.

Three pillars carry it, in this order:

1. **It sets its own goals.** What it works on next comes from what it sees:
   the work a person repeats, and what its benchmark still lacks.
2. **It learns to learn.** It changes how it works (settings, prompt lines,
   the steering of coding agents), and a measurement decides.
3. **It keeps what worked and corrects its mistakes.** Skills, routines and
   notes that held up stay; a change that stops paying is taken back.

What is not built has one short section near the end of the README, as a
plain list. Do not write the page as a plan, and do not mark sentences with
"today", "partly" or "vision".

The impulse is the paper "Voyager: An Open-Ended Embodied Agent with Large
Language Models" (2023): a curriculum that proposes the next task, a library
of skills that worked, and a loop that feeds errors back. Name the paper as
the impulse, after the page has said what Dodaios does, and never as a
comparison of results.

The sources are the table "What exists today" in
[self-improvement.md](self-improvement.md), together with
[self-change.md](self-change.md), [self-build.md](self-build.md) and
[coding-run-verification.md](coding-run-verification.md). A number names its
measure, its count of tasks, its range and its date; a gain whose range
includes zero is called not proven.

## Updating the README

The README is a living document, and it changes only when the maintainer
asks for an update, for example after new research or an architecture
decision. A pull request for a feature does not touch it. The one exception
is the contributors block, which its workflow rewrites.

When an update is asked for:

1. Read the sources named above and what has landed since the last update.
   A part moves out of "Not built yet" only when the code on main does it.
2. Bring in the new concepts or decisions the maintainer names. What exists
   goes into the tables; what does not goes into "Not built yet".
3. Make the two figures in `assets/readme/` again when a part or a mark changed:
   `learning-loop.png` and `system-overview.png`. An image model makes them from
   the prompts in [readme-figures.md](readme-figures.md), in the look of a figure
   in a research paper. Never draw them by hand as boxes. Read every label in
   the result against the prompt, and look at the figure at 880 pixels wide.
4. Keep the two tables, the list of what is not built and the numbers in
   step with the figures.
5. Run `python scripts/ci/check_readme_absolute_urls.py`.

The translations in `docs/i18n/` follow only when the maintainer asks for
them.

## The five pillars

Each is something a person would otherwise open another tool for.

| Pillar | What is there today |
| --- | --- |
| **An assistant that does the work** | Named by the person. 48 plugins, any MCP server, its own browser, computer use, a memory you can read, routines. It briefs coding agents and follows their work |
| **Your coding agents, side by side** | Nine agents as chat threads and terminals, four threads side by side, teams of two to eight, an editor and a Git client, terminal agents on your own servers |
| **Your voice, in every app** | A wake word, spoken conversation, dictation into any app. Wake word and dictation can run on the computer with no key |
| **Docs, decks, sheets and whiteboards** | Seven kinds of node, each with its own editor: made from a sentence, edited by hand |
| **With you when you leave the desk** | The same conversation in the phone app, in Telegram and in the person's own Slack app; with the person's Slack sign-in the assistant also reads and posts there |

## How it differs

The tool made for one job is usually better at that job. Dodaios differs in
what it joins, and in whose it is.

- **A model maker's own desktop app** covers much of the same ground with
  that maker's models and account. Dodaios runs that maker's coding agent
  too, next to the agents of other makers.
- **Most tools that run many coding agents** stop at code. Dodaios adds the
  assistant that briefs and follows them, the voice and the documents.
- **An AI code editor** is built around the file you edit. Dodaios is built
  around the work you hand out.
- **A dictation app** types what you say. Here the same voice also reaches
  an assistant that can act on it.
- **A launcher with AI** answers and starts things. Dodaios keeps the work:
  the threads, the documents, the memory.
- **Most assistants in a messenger** have no place to work in. Dodaios is
  the desktop that the messenger chat belongs to.

In November 2026 we knew of no product that joins all four of these:

- dictation into any app
- the coding agents of several makers
- documents that the assistant makes and a person edits
- a chat in a messenger

Each of the four has a strong specialist, and a reader judges each pillar
against it. So say what each part does, and never that it is the best at it.
