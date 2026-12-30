# The README figures

From 30 November to December 2026 `README.md` was built like a research paper, with
figures that prove what the text claims and figures that explain a method. The README
of 23 December 2026 shows none of them ([positioning](positioning.md)). The files
stay here, with the way to make them again, for the next text that needs one.

| Figure | File | Made by |
| --- | --- | --- |
| Results of the learning rounds | `assets/readme/results-learning.png` | `scripts/readme_figures.py` |
| The three key components | `assets/readme/method-overview.png` | an image model, prompt below |
| From a sentence to a pull request | `assets/readme/method-orchestration.png` | an image model, prompt below |
| Pull requests merged per week | `assets/readme/results-shipping.png` | `scripts/readme_figures.py` |

`scripts/readme_figures.py` also draws a `-dark.png` variant of both plots; only the
light ones are kept here.

## Figures of measured values

A plot of measured values is drawn by code and never by an image model: a generated
picture cannot be trusted to place a point. The values are in
`assets/readme/results.json`, and `python scripts/readme_figures.py` draws light and
dark variants of both plots from it (it needs matplotlib, which the app does not depend
on).

Where each value comes from:

| Value in `results.json` | How to measure it again |
| --- | --- |
| `benchmark`, the run `shipped` | `python -m dodaios.rsi.bench` and `python -m dodaios.rsi.night --sandbox --nights 6` |
| the runs `limit`, `floor`, `minscore` | the same command with `--plant recall.turn_limit=2`, `--plant recall.relative_floor=0.9`, `--plant recall.min_score=12`; the score before round 1 is `python -m dodaios.rsi.bench --set <the same value>` |
| `proposals` | every "Proposed" line of the four runs with its "Measured" line: the gain on the practice tasks, the measured difference and its range |
| `every_proposal_score` | `python -m dodaios.rsi.bench` with every value the run `shipped` proposed as `--set` |
| `pull_requests` | `gh pr list --state merged --limit 2500 --json number,mergedAt,author`, counted per week that starts on Monday |
| `installation` | the newest row of `series` and the newest `nights` body in the maintainer's `bench.db`, the `changes` table of `self_changes.db`, and `python -m dodaios.evals.agent_score --no-write` |

The seed suite calls no model, so the first four rows give the same numbers on every
computer. The last two rows change with time: write the day into `as_of`.

## Figures that explain

1. Change the prompt below: the panels and the list of exact text. A figure shows what
   exists. Keep the words in the image few and short; an image model misspells long text.
2. Give the prompt to a coding agent that has a built-in image tool, and ask for the
   newest image model, the highest quality and the largest landscape size. For the
   second figure, attach the first one as the style reference.
3. Read every label in the result against the list of exact text, letter by letter, and
   check the arrows. Generate again when anything is wrong.
4. Add a white margin of 28 pixels on every side and save the file under its name in
   `assets/readme/`. The README shows it 880 pixels wide.

### The three key components

```text
Use case: scientific-educational
Asset type: "Figure 2" of a machine learning research paper: the method overview that shows the three key components of an agent side by side. It is shown in a GitHub README at about 880 pixels wide, so every label must stay readable at that width.

Primary request: a method overview figure with three large panels side by side and one bar under them, in the manner of the classic three-component overview figures of agent papers: each panel has a coloured header strip with its name, real content inside it (a list of cards or a small loop), and a small italic caption under it.

Style/medium: a polished vector figure as in a top-tier machine learning paper (NeurIPS, ICLR). Pure white background. Rounded panels with a thin outline in the panel's colour and a very light tint of it inside. Flat, precise line icons with a little colour. Slim dark-grey arrows with small solid heads. A clean sans-serif typeface (like Helvetica or Inter): bold dark names, regular grey lines. Generous whitespace, exact alignment, consistent line weights. Calm and precise, drawn by a designer for a paper. No 3D, no glossy effects, no gradients, no glow, no drop shadows, no photo elements, no decorative background, no robots, no faces, no brains, no sparkles, no stock "AI" art.

Composition/framing: landscape, about 16:9.

LEFT PANEL, blue. Header strip text: "Sets its own goals". Inside: a vertical list of four small white cards, each with a small line icon on the left and one line of text:
- icon of a document with a star: "Build a skill for the weekly report"
- icon of a merge arrow: "Make tasks from merged pull requests"
- icon of a slider: "Try a stricter memory match"
- icon of a circular arrow with a check mark: "Check last week's change again"
Small italic caption under the panel: "its own curriculum"

MIDDLE PANEL, green. Header strip text: "Acts, checks, corrects". Inside, upper part: a small triangle loop of three round nodes joined by arrows that run clockwise: "Act" (terminal icon), "Check" (checklist icon), "Correct" (wrench icon). Inside, lower part: a row of four small identical terminal windows side by side, and under the row one line of text: "coding agents, side by side".
Small italic caption under the panel: "the working loop"

RIGHT PANEL, purple. Header strip text: "Keeps what worked". Inside: a shelf drawn as four stacked labelled drawers or cards, each with a small line icon:
- puzzle piece: "Skills"
- clock: "Routines"
- note: "Notes"
- slider: "Settings"
Small italic caption under the panel: "its skill library"

ARROWS BETWEEN THE PANELS:
- from the left panel to the middle panel, label above it: "next goal"
- from the middle panel to the right panel, label above it: "what held up"
- one long thin curved arrow over the top, from the right panel back to the left panel, label on it: "the next goal builds on it"

BOTTOM BAR, light grey, across the full width, under the three panels. Left in it an icon of a balance scale with a small padlock. Bold text: "Learns to learn". Regular text after it: "a judge it cannot change measures every change to itself on your own past work". Three thin dashed blue arrows go from the bar up to the three panels.

Text (verbatim, nothing else may appear in the image):
"Sets its own goals", "Acts, checks, corrects", "Keeps what worked"
"Build a skill for the weekly report"
"Make tasks from merged pull requests"
"Try a stricter memory match"
"Check last week's change again"
"Act", "Check", "Correct"
"coding agents, side by side"
"Skills", "Routines", "Notes", "Settings"
"its own curriculum", "the working loop", "its skill library"
"next goal", "what held up", "the next goal builds on it"
"Learns to learn"
"a judge it cannot change measures every change to itself on your own past work"

Constraints: every text exactly as written, correct spelling, no extra text, no title, no caption other than the three small ones, no figure number, no logo, no watermark, no signature. Text large enough to read at 880 pixels wide. Nothing touches the image edge; keep a clear white margin all around.
```

### From a sentence to a pull request

```text
Use case: scientific-educational
Asset type: a pipeline figure of a machine learning research paper. It is shown in a GitHub README at about 880 pixels wide, so every label must stay readable at that width.

Input images: Image 1 is a STYLE REFERENCE only. It is another figure of the same paper. Match its look exactly: the same coloured header strips and light tints, the same thin outlines, the same typeface and weights, the same line-icon style, the same slim dark-grey arrows with small solid heads, the same dashed blue arrows, the same white background and spacing. Do not copy its content, panels or text.

Primary request: a left-to-right pipeline with five stages. The middle stage fans out into three parallel workers. One wide bar runs under the whole pipeline.

Style/medium: a polished vector figure as in a top-tier machine learning paper. Pure white background. Flat, precise line icons with a little colour. A clean sans-serif typeface: bold dark names, regular grey lines. Generous whitespace, exact alignment. No 3D, no glossy effects, no gradients, no glow, no drop shadows, no photo elements, no decorative background, no robots, no faces, no brains, no sparkles, no stock "AI" art.

Composition/framing: landscape, wide and low, about 2.2:1.

STAGE 1, a rounded grey card. Icon: a person with a speech bubble. Bold name "You". Grey line "say what you want".

STAGE 2, a rounded blue card. Icon: a conductor's baton over three dots. Bold name "Dodaios". Grey line "writes a brief for each agent".

STAGE 3, a tall rounded green panel with the header strip text "Coding agents". Inside it three small white cards stacked vertically, each with a terminal-window icon and the text "agent 1", "agent 2", "agent 3". Under the three cards, inside the panel, one grey line: "in parallel".

STAGE 4, a rounded yellow card. Icon: a checklist with a check mark. Bold name "Verdict". Grey line "tests, checks, landed?".

STAGE 5, a rounded purple card. Icon: a merge arrow into a document. Bold name "Result". Grey line "a pull request and a report".

ARROWS, slim and dark grey with small solid heads:
- stage 1 to stage 2
- stage 2 to stage 3: one arrow that splits into three, one to each of the three small cards
- stage 3 to stage 4: three lines from the three small cards that join into one arrow
- stage 4 to stage 5
- one long thin curved arrow under the pipeline from stage 5 back to stage 1, with the label "reports back"

BOTTOM BAR, light grey, across the full width, under everything. Left in it an icon of an eye. Bold text: "Dodaios follows every run". Regular text after it: "so you do not have to watch a terminal". Three thin dashed blue arrows go from the bar up to stage 3.

Text (verbatim, nothing else may appear in the image):
"You", "say what you want"
"Dodaios", "writes a brief for each agent"
"Coding agents", "agent 1", "agent 2", "agent 3", "in parallel"
"Verdict", "tests, checks, landed?"
"Result", "a pull request and a report"
"reports back"
"Dodaios follows every run"
"so you do not have to watch a terminal"

Constraints: every text exactly as written, correct spelling, no extra text, no title, no caption, no figure number, no logo, no watermark, no signature. Text large enough to read at 880 pixels wide. Nothing touches the image edge; keep a clear white margin all around.
```
