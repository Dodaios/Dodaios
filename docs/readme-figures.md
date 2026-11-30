# The README figures

The two figures in `README.md` are made by an image model, not drawn by hand: the
maintainer asked on 30 November 2026 for figures that look like the overview figure
of a research paper. This page keeps the prompts, so an update starts from them.

| Figure | File | Shows |
| --- | --- | --- |
| The goal and learning loop | `assets/readme/learning-loop.png` | five steps, the outer loop, the judge |
| How the parts fit | `assets/readme/system-overview.png` | the loop that works today and its kernel |

## How to make one again

1. Change the prompt below: the boxes and the list of exact text. A figure shows
   what exists; it carries no marks for planned parts.
   Keep the words in the image few and short; an image model misspells long text.
2. Give the prompt to a coding agent that has a built-in image tool, and ask for the
   newest image model, the highest quality and the largest landscape size.
   For the first figure, attach `system-overview.png` as the style reference.
3. Read every label in the result against the list of exact text, letter by letter.
   Check the arrows. Generate again when anything is wrong.
4. Add a white margin of 28 pixels on every side and save the file under its name
   in `assets/readme/`. The README shows it 880 pixels wide.
5. Keep the README text beside the figure in step with it
   ([positioning.md](positioning.md), "Updating the README").

## The goal and learning loop

```text
Use case: scientific-educational
Asset type: the main overview figure of a machine learning research paper, shown in a GitHub README at about 880 pixels wide, so every label must stay readable at that width.
Primary request: a system overview figure (no headline inside the image): a closed loop of five steps drawn clockwise around a central module, with one foundation bar under it.

Input images: Image 1 is a STYLE REFERENCE only. It is the second figure of the same paper. Match its look exactly: the same thin dark-grey outlines (about 2 px, never thick black), the same typeface and weights (bold dark names, regular grey lines), the same thin line-icon style in dark grey with little colour, the same soft pastel fills, the same slim arrows with small solid heads, the same white background and calm spacing. Do not copy its content, boxes or text.

Style/medium: a polished figure as in a top-tier machine learning paper (the kind of "Figure 1" overview that explains an agent architecture at a glance). Flat, clean vector-like illustration. Pure white background. Rounded panels with soft pastel fills and thin dark-grey outlines. One carefully drawn line icon per step. A clean geometric sans-serif typeface, dark text, generous whitespace, consistent line weights, careful alignment on a clear grid. No thick black borders, no cartoon look, no fat arrows, no 3D, no glossy effects, no gradients, no glow, no photo elements, no decorative background, no robots or faces, no stock "AI brain" art.

Composition/framing: landscape. Three panels in the top row (steps 1, 2, 3 from left to right), two panels in the bottom row (step 5 on the left, step 4 on the right), and between the two bottom panels, in the centre, one module with a thin blue outline that reaches up between the rows. Slim dark-grey loop arrows with small solid heads: step 1 to step 2, step 2 to step 3, step 3 down to step 4, step 4 to step 5 (routed along the bottom, under the central module), step 5 up to step 1. Five thin dashed blue arrows go from the central module out to each of the five steps. Under everything, across the full width, one flat light-grey foundation bar.

Each step panel holds, top to bottom: a numbered circle beside its icon, the step name in bold, and one grey line. No badges, no pills, no tags, no legend anywhere in the image.

Step 1, soft blue panel, icon: a flag on a target. Name "Set a goal". Line "spots the work you repeat".
Step 2, soft green panel, icon: a terminal window with a wrench. Name "Act". Line "tools, skills, coding agents".
Step 3, soft yellow panel, icon: a checklist with a magnifying glass. Name "Check". Line "tests, a judge, its own benchmark".
Step 4, soft orange panel, icon: a circular arrow with a small wrench. Name "Correct". Line "orders fixes, takes changes back".
Step 5, soft purple panel, icon: a shelf of books. Name "Keep what worked". Line "skills, routines, notes, settings".
Central module, white with a blue outline, icon: two gears inside a circular arrow. Small blue caps label "THE OUTER LOOP". Name "Learn to learn". Line "tunes its own settings and prompts".
Foundation bar, light grey, icon: a balance scale with a small padlock. Name "The judge". Line "a kernel the assistant cannot change".

Text (verbatim, nothing else may appear in the image):
"1", "2", "3", "4", "5"
"Set a goal", "spots the work you repeat"
"Act", "tools, skills, coding agents"
"Check", "tests, a judge, its own benchmark"
"Correct", "orders fixes, takes changes back"
"Keep what worked", "skills, routines, notes, settings"
"THE OUTER LOOP", "Learn to learn", "tunes its own settings and prompts"
"The judge", "a kernel the assistant cannot change"

Constraints: every text exactly as written, correct spelling, no extra text, no title, no caption, no figure number, no badge, no legend, no logo, no watermark, no signature. Text large enough to read at 880 pixels wide. Nothing touches the image edge; keep a clear white margin all around.
```

## How the parts fit

```text
Use case: scientific-educational
Asset type: the architecture figure of a machine learning research paper, shown in a GitHub README at about 880 pixels wide, so every label must stay readable at that width.
Primary request: an architecture figure of the loop that works today: nine boxes in a 3 by 3 grid inside one frame.

Style/medium: a polished figure as in a top-tier machine learning paper (the kind of system architecture figure that explains how the modules of an agent fit). Flat, clean vector-like illustration. Pure white background. Rounded boxes with soft pastel fills and thin dark outlines. One small, carefully drawn flat icon in each box. Bold arrows with solid heads. A clean geometric sans-serif typeface, dark text, generous whitespace, consistent line weights, careful grid alignment. Professional and calm, like a figure drawn by a designer for a paper. No 3D, no glossy effects, no heavy gradients, no glow, no photo elements, no decorative background, no robots or faces, no stock "AI brain" art.

Composition/framing: landscape.

THE FRAME: a large rounded frame with a thin solid grey outline. Top left inside it, a solid green pill badge with white text "WORKS TODAY".

The nine boxes, each with an icon, a bold name and one short grey line:

Row 1, left to right:
- "You" / "voice, chat, phone" (icon: a person with a speech bubble), soft grey box
- "The assistant" / "briefs, follows, reports" (icon: a conductor's baton over three dots), soft blue box
- "Work" / "coding agents, tools, skills" (icon: three small terminal windows), soft green box

Row 2, left to right:
- "What it has learned" / "settings, prompts, policies, skills" (icon: a shelf of books), soft purple box
- "Learners" / "propose, never decide" (icon: a light bulb with a small gear), soft orange box
- "Record" / "every turn and run, in SQLite" (icon: a database cylinder), soft grey box

Row 3, left to right, all three inside one dashed blue rounded frame, the kernel frame:
- "Registry" / "trial, live, undo" (icon: a ledger with an undo arrow), soft yellow box
- "Gate" / "better on unseen tasks?" (icon: a balance scale), soft yellow box
- "Benchmark" / "tasks from your own past work" (icon: a checklist with a target), soft yellow box
Under the three boxes, inside the kernel frame, a blue caps label with a small padlock: "KERNEL: THE ASSISTANT CANNOT CHANGE IT".

Arrows, all thick and dark with solid heads:
- "You" to "The assistant" (to the right)
- "The assistant" to "Work" (to the right)
- "Work" down to "Record"
- "Record" down to "Benchmark"
- "Benchmark" to "Gate" (to the left)
- "Gate" to "Registry" (to the left)
- "Registry" up to "What it has learned"
- "What it has learned" up to "The assistant", with the small label "runs on what it learned"
- "Learners" down to "Gate", with the small label "propose"
- "Record" to "Learners" (to the left)
No other arrows.

Text (verbatim, nothing else may appear in the image):
"WORKS TODAY"
"You", "voice, chat, phone"
"The assistant", "briefs, follows, reports"
"Work", "coding agents, tools, skills"
"What it has learned", "settings, prompts, policies, skills"
"Learners", "propose, never decide"
"Record", "every turn and run, in SQLite"
"Registry", "trial, live, undo"
"Gate", "better on unseen tasks?"
"Benchmark", "tasks from your own past work"
"KERNEL: THE ASSISTANT CANNOT CHANGE IT"
"runs on what it learned", "propose"

Constraints: every text exactly as written, correct spelling, no extra text, no title, no caption, no figure number, no logo, no watermark, no signature. Text large enough to read at 880 pixels wide. Nothing touches the image edge; keep a clear white margin all around.
```
