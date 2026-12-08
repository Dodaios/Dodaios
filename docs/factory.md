# Factory

Factory is a section of the desktop app. It shows the work of the coding
agents as a walkable works in a deep, vertical cavern. Each coding thread's
current order is one workpiece on one production line. The person arrives by
works tram, gets off at a line, follows the piece from machine to machine up
three levels, and opens the real result at the test bench at the top.

The section is marked as a beta: its head carries a BETA badge, and each time
the section opens a notice says that the controls, the physics and the
visuals are still being built. The notice closes with one click.

Open it with the Factory button on the rail, from **Settings → Tools →
Factory**, with the quick switcher, or by voice ("open the factory"). The
Agents board stays as it is.

## The walk

| Key | What it does |
|-----|--------------|
| Click, then mouse | Look around. Where the shell does not capture the pointer, hold a mouse button and drag. The arrow keys turn the view too. |
| W A S D, Shift | Walk, run. Aboard the tram a walking key asks to get off: at once at a stop, else at the next one. |
| Space | Jump. |
| V | Switch between first person and third person. |
| E | The action in front of you: get off the tram (between stops: at the next stop), board it, call it, talk to an agent, open the result at the bench. |
| R | Aboard the tram at a stop: ride on. |
| F | At a casting stand: run the recorded order again from the first machine. |
| Tab or H | Take out the handheld. Esc puts it away. |

The person walks the works as their own figure: no free-flying camera. They
start in the middle, on the final assembly's overlook at the hub. The view is
third person behind the figure by default; V switches to first person, and the
mouse wheel moves the camera nearer or further.

A person can stand only on decks, stairs, the lift and the tram. A walking
step that would leave them is turned into a slide along the edge, and a seam
of up to 0.55 m between two platforms is walked across. A jump can leave the
footing: the person lands on any deck, stair or lift under them, and one who
drops 7 m below where they last stood is put back there. So nobody stays in
the shaft.

### Physics

- **Nobody walks through a machine.** At start-up every solid triangle of the
  works is clipped into a grid of 0.25 m cells with 128 height slices
  (`world/collision.ts`). A step is allowed only where the person's body, from
  knee height to the head, fits. Floors, beams overhead and railings low
  enough to step over do not block.
- **Sleds never pass through each other.** Each rail is a queue: a sled keeps
  at least 4.6 m to the one ahead, and where two rails join the trunk, the
  sled with less way left goes first (`world/orderFlow.ts`).
- **Sleds stop for the person.** A sled that would touch the person waits
  until the way is free; a person cannot walk into a moving sled either.
- **Rails and walkways never meet at head height.** The walk bridges reach the
  hub on their own side of each deck, away from the rail. Where a rail must
  cross a bridge, its height is worked out so that a loaded sled (4 m) passes
  under the bridge, or the person has 2.3 m of headroom under the rail
  (`clearOfWalkBridges` in `world/topology.ts`). The rails cross the hub ring
  on four level crossings with signal posts, at right angles, and no pier
  stands on a walkway.

The tram waits at a stop while the person is aboard. Each stop serves one
line. The lift carries the piece and the person together; a stair beside it
leads the same way.

## One line

A line has six machines on three levels. The piece travels upwards.

| Machine | What it stands for | The fact it needs |
|---------|--------------------|-------------------|
| Casting stand | The order was placed. The slab carries the order's own words. | A turn started in the thread. |
| Press | The output so far. For code: the changed file's name and its changed lines. | A recorded file change, or a produced file that exists. |
| Inspection bridge | A check ran, and how it ended. | A recorded test, type, lint, build or gate command with its result, with no change newer than it. |
| Transfer gripper | The order is released. | The turn ended well. |
| Freight lift | The change of level. | The same. |
| Test bench | The delivery. The person opens the real result here. | The same. |

The same frame carries a tool for each kind of output:

- **Code.** A die stamps the file name and the changed lines onto the plate.
- **Picture.** A glass exposure head lights the plate. The plate then shows
  the picture's own pixels.
- **3D model.** A hood comes down over the bed and lifts again. The model
  stands on its pallet from that moment on. It is shown only once its file
  exists. The machine never pretends that the model grows in it.

## What is real and what is staged

This is the rule the whole section is built on.

**Real, taken from the thread's event log:** the order's text, the agent, the
thread's code, every changed file and its lines, the order of the changes, a
check's command and result and time, an open question, how the turn ended,
and every produced file (which must exist on disk and be newer than the
order).

**Staged:** how a machine moves, and how long it takes. The pour, the press
stroke, the scan, the gripper and the lift are a picture of a fact, not a
recording of work. A stroke takes the same time for a one-line change as for
a large one.

Three things keep the two apart:

1. A carrier goes only as far as the order's facts reach
   (`line/choreo.ts`, `targetNode`). An order with no recorded change waits
   in front of the press. An order whose turn has not ended never reaches
   the bench.
2. Every machine has a console. It states the fact and its time, marked
   **Live** when it is fresh and **Recorded** when it is older. A machine
   with no fact says so ("No recorded check"). It never describes the
   animation.
3. A line without an order is dark and carries nothing. The hanging machine
   bodies and the idle conveyor bridges in the shaft are scenery. They carry
   no cargo, so a piece on a belt is always a real order.

When the person steps off at a stop for the first time, that line runs its
order's recorded stages once from the first machine, at walking pace. The
length of this run does not depend on how long the agent worked. The facts
are the recorded ones; the handheld and the casting stand's console can start
the run again.

A failed check holds the piece in the inspection bridge under a red lamp. A
change after it sends the piece back to the press for a new stamp, and the
next check marks it again. An open question turns the line's lamps amber and
makes the operator hop. A turn that failed or was stopped leaves the piece
where its last fact put it.

## The operators

An order's operator is its coding agent, drawn as that agent's own mark given
depth. It is the figure the Agents board's simulation already draws
(`sidePanel/sim/mascotSpecs.ts`), so an agent looks the same in both places.
It stands at the machine its piece is at and hops along the walkway when the
piece moves on. A ring under it, the stripe on its sled, the bar on every
console of its line and its row on the handheld share one colour, taken from
the thread's id. Two threads of the same agent have the same figure and
different colours and codes.

## The handheld

- **Orders** lists every order with its agent, state and stop. An order can
  be followed (a marker over its sled), the tram can be sent to its stop, its
  recorded run can be started again, and a message can be sent to its thread.
- **Questions** shows an agent's question the moment it is asked, wherever
  the person stands. An answer goes to the session that asked, by its id.
- **New order** starts an order with chosen coding agents in a chosen folder,
  one thread per agent, or hands the request to the assistant, which decides
  who works on it. Both paths create ordinary coding threads.
- **Settings** holds the graphics level, less camera motion, and "start the
  visit over".

An order the assistant starts, from its conversation or from a voice call,
appears on a line like any other.

## The order contract

`GET /api/agent-chat/factory/orders?limit=12` returns the newest coding
threads, each with its latest turn as one order. The reducer is
`dodaios/agent_chat/factory_orders.py` (`OrderTracker`), a pure function of
the event log:

- An **order** is one turn. A new `turn_started` starts a new order.
- A **revision** is a recorded file change. It has two sources. The first is
  a file-changing tool call whose result came back without an error; the
  order carries the agent's own call, so the frontend draws the same lines
  the thread draws (`agentchat/toolDiff.ts`). Every runner's editing tools
  count, by the names measured on real thread logs: `Edit`/`Write`,
  `apply_patch`, OpenCode's `edit` (`filePath`), Grok Build's
  `search_replace`, Antigravity's `edit_file`, `write_to_file` and
  `replace_file_content`, Codex's change list. A call that touches several
  files is one revision per file. A call that names only the file
  (Antigravity, Codex) carries no lines; its lines are Git's diff of the file
  as it is now (`lines_from: "git"`). The second covers an agent that
  writes a file with a shell command (a here-document, a redirect) and no
  editing tool: the file counts when a command of the order names it, it was
  written since the order began, and Git reports it as changed in the
  thread's folder. Its lines are then Git's diff (`factory_disk.py`). A
  folder that is no Git repository has no changes of this second kind.
- A **check** is a recorded command of a known kind with its result. It
  passed only when its output carries a result line that counts no failure
  ("13 passed"). It failed on an error or a counted failure. A run that ended
  without an error and printed no result line is shown as "ran, outcome
  unread", never as passed. A check counts for a line only while no change
  is newer than it (`current`).
- A **question** is an open question, approval or plan card. For a card the
  running service holds, the service is asked whether it still waits.
- An **artifact** is a picture, 3D model or page the order named that exists
  inside the thread's folder or a temp folder and is newer than the order.

Feeding the same events twice, late or in overlapping batches gives the same
order. The route keeps one tracker per thread and reads only new events.

Two more routes serve files, both limited to what the order names:

- `GET …/orders/{session}/artifacts/{id}` serves a listed artifact. A page
  is served with the app's sealed policy for pages an agent wrote
  (`ARTIFACT_PAGE_CSP`); the bench frames it with `sandbox="allow-scripts"`
  and runs it only after a click. An SVG is shown, never run.
- `GET …/orders/{session}/file?path=` returns the text of a file the order
  changed, when it lies in the thread's folder or a temp folder.

## Sample orders

`?factoryFixture=1` in the address (or the stored switch
`dodaios.factory.fixture`) replaces the app's threads by a script
(`data/fixture.ts`): a normal run, a run that asks a question, a run whose
first check fails and is retried, a picture order, a model order, and
readings that arrive late or twice. Nothing in this mode reaches a coding
agent, an account or a paid provider. It is what the automated checks and a
repeatable walkthrough use. The same four cases exist as event logs for the
reducer in `tests/fakes/factory_orders.py`.

## Graphics, motion, sound, fallback

| Level | Lines | Glow | Notes |
|-------|-------|------|-------|
| High | 6 | yes | The full shaft. |
| Balanced (default) | 4 | yes | Lighter scenery. |
| Reduced | 2 | no | Small textures, no multisampling. For slow graphics hardware. |

"Less camera motion" removes the head bob and the figures' swaying and puts
the tram at the first stop; the operating system's reduced-motion setting
turns it on by default. The Factory has no sound. Without WebGL the section
shows a sentence and the handheld still lists the orders and takes answers.
The backend routes need no graphics and no audio, so a headless server
answers them.

Leaving the section gives its WebGL context back. Coming back, or reloading
the window, restores the lines' threads, every carrier, the tram and the
person's place (`data/memory.ts`); no order restarts.

## Decisions

| Decision | Reason |
|----------|--------|
| three.js directly, one imperative scene and loop | It is already in the app. A walkable world needs movement, footing and every machine's stroke in one clock; a React scene graph adds cost per part and no gain. |
| Machines built in code from a small kit of parts (`world/parts.ts`, `world/batch.ts`) | No binary assets, no licences, nothing to load. Every joint, hook and lug reads its measure from `line/geometry.ts`, so contact is exact by construction. All parts of one material are welded into one mesh. |
| Surfaces painted at start-up from noise (`world/textures.ts`) | One palette across every machine, a few kilobytes of code. |
| Footing as decks and ramps (`world/walk.ts`), solids as a voxel grid (`world/collision.ts`) | A walking step cannot leave the footing, a railing needs no collider, and the rule is a pure function with tests. The grid is built from the same triangles that are drawn, clipped exactly per cell, in about 0.3 s, so no collider is drawn by hand and none can drift from the picture. A jump that misses every deck ends where the person last stood (`world/player.ts`). |
| A pure choreography between facts and motion (`line/choreo.ts`) | The line between real and staged is one small module that tests can hold. |
| The order contract in the backend, per thread, incremental | The frontend stays light, every coding agent's tool vocabulary is read in one place, and the rule "only what the log proves" has tests against recorded logs. |
| Operators are the agents' marks, not humanoid figures | Recognition and the link to the session matter most; the marks already exist and are already checked against their sources. |

## Code map

| Part | Where |
|------|-------|
| Order reducer, routes | `dodaios/agent_chat/factory_orders.py`, `dodaios/ui/web/agent_chat_routes/factory.py` |
| View, handheld, bench viewer | `views/FactoryView.tsx`, `components/factory/hud/` |
| Orders, sample orders, line assignment, memory | `components/factory/data/` |
| Shaft, tram, person, controls, engine | `components/factory/world/` |
| Line, machines, sled, operator, signs | `components/factory/line/` |

## What was checked, and where

Three kinds of evidence, kept apart.

**In the running desktop app** (the Dev instance on Windows 11, WebView2
Edg/158, NVIDIA GeForce RTX 5070 Ti, window content 1527 x 1295 CSS pixels at
a device pixel ratio of 1.1, graphics level Balanced unless stated; build
`99ae75d586`, 2026-11-30). Input was real key presses sent to the app's own
window; the walk was recorded as one continuous video.

| Checked | Result |
|---------|--------|
| One real order, placed from the handheld (one coding agent, one turn on a subscription, a scratch project) | The thread appeared on a line at its casting stand within seconds. |
| The agent's real question, answered on the handheld while the person sat in the tram, 27 m from the line | The answer reached that thread; the agent's tests name the chosen option. |
| The walk: arrive by tram, get off, change the view, follow that order's piece over casting stand, press, inspection bridge and gripper, ride the lift up one level, dock at the bench, open the result | 167 s, one take. The same change id and check id were read at every handoff; the bench opened both changed files, and "the file now" showed the agent's file with 29 of 41 lines marked as added. |
| Leaving with the section's button and coming back with the quick switcher; reloading the window | Same threads on the same lines, same carrier places, same place and view of the person. No canvas was left behind on leaving. |
| The three graphics levels, switched on the handheld | Reduced: 2 lines, no glow, 3 lights, pixel ratio 1. Balanced: 4 lines. High: 6 lines, 10 lights. |
| Less camera motion | The tram waits at the first stop; no head bob. |
| Sample orders: a failed check, a question, a picture, a 3D model | The failed check holds its piece in the inspection bridge under its "Failed" mark; the model stands on its pallet only after its export. |
| Frame times while the tram rides and the view pans across the shaft | Without a cap, per frame: High p50 2.1 ms, p95 4.2 ms, p99 4.3 ms; Balanced p99 6.2 ms; Reduced p99 2.2 ms. As shipped (60 a second): p50 16.7 ms, p95 and p99 16.8 ms on every level. Single frames of 120 to 180 ms occurred once per run. |

The budget is one frame in 16.7 ms. On this machine a frame costs about a
quarter of that on the highest level. No slower graphics hardware was
measured.

Two faults were found this way and fixed before the walk above: an agent
that wrote its files with a shell command showed no change at all (now the
second source of a revision), and a check whose interpreter could not start
was shown as passed (now "ran, outcome unread").

**In Chrome on the development server** (same machine, 2026-12-08), for the
walk and the physics: the scene is ready about 1.8 s after the page opens,
including the collision grid and compiling every shader before the first
frame. Static parts are drawn in batches per 36 m square, so the parts behind
the camera are skipped. Without a frame cap a frame takes 2.3 to 3.8 ms. All
ten workshops are reached on foot from the start, the closest two sleds ever
came was 4.6 m, and sleds stopped 2.6 m from a person standing on a level
crossing. In the Dodaios Dev app (pull request build) the scene was ready
after 2.8 s, the person stood in walk mode at the hub, third person, and
every workshop was reachable.

**Automated, without graphics** (run on Windows; CI runs them on Linux): the
order reducer against recorded and scripted logs, the three routes, the
choreography, line assignment, late and repeated readings, the sample orders,
footing and the shaft's plan, collision against machines, rail clearance under every walk bridge, the sled queue, the strings in five languages, where an answer
and a new order go, and the section without WebGL.

**Not checked on a physical machine:** macOS and Linux desktops, the pointer
capture in their shells (dragging and the arrow keys are the fallback), slow
or integrated graphics hardware, and a thread placed on another computer.
The backend routes need no display and no audio and are covered by tests; a
headless server was not started for this.

## Open

- A change whose call names only the file shows Git's diff of the file as it
  is now, which can hold more than that one call changed.
- A page that needs other files beside it (a multi-file web app) does not run
  in the sealed frame; the bench then shows its files and the thread opens it.
- The Factory has no sound.
- The world casts no shadows, and its painted surfaces are soft at arm's
  length. Contact between parts is exact; the light does not show it as well
  as shadows would.
- Starting an order by talking to the assistant was not run live for this
  section (it would start a paid turn of the assistant); the path it takes,
  the assistant's own conversation, has a test.
- Terminal panes (the grid) have no orders here; only coding threads do.
