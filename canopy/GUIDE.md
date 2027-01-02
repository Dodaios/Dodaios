# Dodaios Canopy

Canopy is the optional 3D campus in the Dodaios repository. The frontend and the studio build together from a single checkout. The player receives the output of the local Unreal Engine 5.9 process through Pixel Streaming 2. Closing it releases the renderer after a short idle period. The main workspace stays open.

## First visit

1. Use a release built for this computer. Open **Canopy-Setup.exe** on Windows x64, **Canopy.pkg** on macOS or **Canopy.deb** on Debian-based Linux x64. These install the station. For a portable Unix release, keep the launcher beside its game archive and start it manually. The [build guide](Docs/Build.md) lists the host architectures and distribution limits.
2. Select the tree beside the Dodaios workspace title. The campus opens in its own resizable window. Select the tree again to focus the player while keeping its camera position. A browser can choose a tab or block popups. If a separate window cannot be created the player offers an in-app fallback. For a temporary preview address, choose **Open Canopy in this window** where offered. You can also use [the local player](http://localhost:7820/) with the station running.
3. Choose a district. The installation button verifies and unpacks the game from the local package. If it is already installed, enter the campus. Start with **Redwood Grove**.
4. Open the activity count and choose an active session. Pick **All three screens** to see a workstation. Select **Agent thread**, **Editor** or **Files & tools** to read an individual display. The camera can also move to the operator's shoulder, face or hands. An eligible task offers a direct transfer into the studio. The embedded host can open a recognized coding thread.
5. For a second display, move the standalone player to that display and press **F**. Use **T** for a guided camera tour or choose **Follow active agents** from the activity panel. Press **H** for an unobstructed view. The optional score and room sounds start only after an audio action.

Select **Kestrel 06** in the camera menu in any district to watch the rooftop transfer. The shuttle brings up to six active agents at a time. They walk down the ramp to the lift. Departing agents make the reverse trip after their session finishes or leaves the connected roster. Waiting for input keeps an agent on site. Flights follow scene time, including pause and speed controls. Desk activity stays live throughout the transfer. Choose 4K before entering for close inspection. The aircraft samples the district around the pad for paint, metal and cockpit reflections. That environment refreshes on a district or substantial lighting change. Screen-space reflections add moving details in view.

### Fly Kestrel 06

Select **Kestrel 06** in the camera list and choose **Board Kestrel 06**. The current service finishes first. Walk through the retractable hatch and choose **Cockpit**, **Cabin** or **Chase**. Drag to look around. Start the engines and wait for the spool readout to reach 100%. Sound follows the existing audio switch.

Hold **R** to add thrust and **F** to reduce it. Lift off near 60%, then trim to arrest the climb. **W/S** pitch, **A/D** bank and **Q/E** yaw. Inputs apply torques and returning the keys to neutral damps rotation without levelling the aircraft. **T/G** swing the engines toward cruise or vertical lift. Climb clear of trees before transitioning. Hold **Shift** for additional thrust and watch the heat gauge. **C** switches cameras, **I** shows the guide, **Space** pauses, **Z** resets and **Esc** returns control to the shuttle.

Follow the H 06 bearing back. For touchdown, keep the aircraft within 2.7 metres of the centre, below 2.25 m/s descent, below 2.6 m/s lateral speed, under eight degrees of pitch and bank and close to vertical thrust. Shut down and disembark. The connected roster continues to update during the flight.

This is a fictional flight model. District boundaries are 1,502 metres in Redwood, 990 at the harbor and 510 elsewhere. The ceiling is 360 metres above the pad. Ground contact uses sampled aircraft points and a two-metre elevation grid of static scenery. The grid approximates vegetation and excludes moving traffic. Condensation and exhaust are visual effects. An impact or boundary crossing ends the attempt and offers a reset.

For repeatable acceptance run `python -m Tools.flight_rehearsal --game <cooked-game> --channel chrome --out <new-directory>` in the campus checkout with the QA and Playwright dependencies. It runs two independent browser flights using temporary synthetic profiles and records screenshots and telemetry.

### Automatic camera

Automatic following waits for a connected roster. It prioritizes recent confirmed writes and checks, visits the selected desk, then switches to the hands or a monitor. A delegation can trigger an overhead team view. Matching production receipts take the camera from the author's display to the assigned machine and exhibition. A new task at the same seat cannot inherit a visit. The camera rests when work stops, pauses while a drawer is open and yields to manual camera input.

To see a specific collaboration, select a seat, open its details and choose **Show team on campus**. Numbered markers and lines represent confirmed assignments, including completed assignments still on the roster. A new task at the same anchor desk clears the old group. A user's own coding thread remains in Dodaios and can be reopened through the desktop header when the session is recognized.

The **30 fps** option reduces graphics work for extended observation. If all viewing pages report that they are hidden, the station requests 12 fps. Losing keyboard focus alone leaves the chosen rate unchanged. The default 4K mode requests 3840 × 2160 at up to 60 fps. 2560 × 1440 and 1920 × 1080 are also available. Changing the video resolution restarts the renderer. The readout separates renderer time from the receiving player's frame count. A first visit to a district can take several seconds. Mesh buffers are cached in memory until the renderer exits.

The renderer negotiates a local H.264 stream when the receiver advertises support. A launch from a VP-family receiver without H.264 uses a lower bandwidth profile with a 30 fps stream ceiling. The first client to start the renderer sets the shared stream profile. If controls keep updating while the picture stalls for seven seconds, the player attempts one video reconnection. Closing the studio and choosing a smaller resolution is available when playback keeps failing.

## Graphics profiles

Choose a profile next to the resolution on the title screen, or open **Settings**
in the campus. The profiles set the rendering effects, output resolution and
frame rate limit together. The rate is a ceiling. Camera position, graphics
hardware, concurrent work and decoder capabilities affect actual playback.

| Profile | Output | Limit | Rendering |
|---|---|---|---|
| Eco | 1920 × 1080 | 30 fps | Procedural surfaces, lower fog and shadow resolution |
| Balanced | 2560 × 1440 | 60 fps | Filtered wood and mineral detail with moderate reflection and shadow settings |
| Ultra | 3840 × 2160 | 60 fps | Full material relief, volumetric clouds and selected shadow-casting lights |
| Cinematic | 3840 × 2160 | 30 fps | Finer fog, a higher quality video preset on compatible receivers and enhanced architectural lighting on supported GPUs |

Ultra is the normal starting profile. Select a different resolution or the
30 fps switch to override those parts of the profile. Select its card again
to restore both defaults. All windows share the station's choices until it
exits. Changing profile or resolution restarts the renderer for all viewers.
If the picture stalls, return to the title screen and choose Eco.

The Cinematic renderer can use Nanite on prepared structural meshes, Virtual
Shadow Maps and software Lumen. On unsupported hardware the standard geometry,
cascaded shadows and screen space reflections remain available. Look for the
individual boards on the ferry landing, folded leaves on the promenade benches
and shifting highlights on a courier's enamel. The workstation display keeps
its own unlit material.

## Controls

| Gesture | Result |
| --- | --- |
| Click a robot, an active marker or an entry in the crew list | Go to that desk |
| V or Third person in the camera menu | Enter the studio as the guide. The camera menu and its arrows stay hidden until you leave. V returns to the overview. |
| WASD in third person | Move relative to the camera. Hold Shift to sprint or press Space to jump. Use the wheel to zoom. |
| Mouse in third person | Look around, no button needed. Escape frees the pointer to reach the controls, and a click on the image takes it back. A second Escape returns to the overview. Where the browser does not allow a captured pointer, moving it over the image turns the camera and one Escape leaves. On a touch screen, drag to look and tap the home button to leave. |
| Left drag or W A S D | Move across the floor plan |
| Right drag, Q E or up and down arrows | Orbit and tilt |
| Wheel or + and − | Zoom toward a point or along the camera axis |
| R and C | Raise and lower the focus |
| Left and right arrows | Previous and next camera, except in third person |
| 0 or Home | Studio overview |
| 1 through 4 | Change district |
| Space | Pause or resume scene time |
| T | Start or stop the tour |
| B | Open the workshop, inspect the three print beds and watch the image press |
| H | Hide or restore controls |
| F | Toggle full screen where the host permits |
| M | Toggle the score and environmental sound |
| P | Save a native lossless PNG from the Unreal viewport to Downloads. A 4K export uses about 33 MB. A compatible browser can fall back to the decoded frame if native export is unavailable. |
| Escape | Return to the controls, close a panel or leave a camera mode |

After entering third person, look for a taped carton (4 kg) and a metal case (24 kg) near the entrance. Walk into a load to push it. Sprint for a stronger push or make contact off centre to turn it. The loads fall, slide and collide with each other and nearby scenery. They keep their positions across camera changes and reset when the district is rebuilt. Buildings, benches, planters and tree trunks stay anchored. Staff and vehicles follow their routes. Walkers can yield to the guide.

Pausing freezes the loads as well as the world clock. The speed control sets the pace of scheduled motion, while the guide and loose objects use real time. The underlying coding sessions continue. All viewers of one station share the world, camera, selected seat, privacy setting and clock. A shared screen or frame export can include visible code and project names.

## Places

- **Redwood Grove** has a glazed timber pavilion, a branching elevated promenade, redwood and olive courts, a forest town and a tidal inlet. Take the elevated railway between four stations, follow the electric launch, cross the estuary on footbridges or follow a courier along the walkway. The distant mountain mesh extends beyond the reachable camera perimeter.
- **Rain Circuit** surrounds the studio with a wet test track, paddock, spectator stands and coastal structures. Follow the moving open-wheel car.
- **Foundry Quay** replaces the timber shell with a brick railway works around an oak courtyard, with warehouses and a waterfront skyline. Follow the train across the arch bridge.
- **Sienna Mesa** places the studio below stratified cliffs, solar arrays and a cable line. Ride with a suspended cabin to the upper station.

In Redwood Grove, open the camera menu and select **Ride the ferry** to follow the two hulls into the inlet. The launch slows down at the landing, rests for eight seconds and accelerates away. A moving surface grid simulates the wake and foam around the boat. Six points on the hulls sample the same swells as the water material. Press **W/S** to accelerate, brake or reverse and **A/D** to steer within the marked ferry channel. The available steering range narrows near the landing. Press **V** to cycle between the helm, passenger aisle, bow and chase cameras. Select the ferry again to return control to the automatic pilot.

In the ferry view, press **V** or tap the camera button next to pause to enter the helm. Drag the wheel around its hub to steer. Release it to center. Drag the throttle up for forward speed or below the middle mark for reverse. The lever holds the selected speed after release. Return it to the middle to stop. **W/S** take over from the lever. The three buttons below the chart switch propulsion, automatic pilot and lighting, from left to right. Tap the chart to change its scale. Switching cameras preserves the driving mode.

The [HORIZON 01 design notes](Docs/Horizon-01.md) include the river illustration and four-view blueprint for the catamaran.

Select **Follow the neighborhood couriers** to watch the town's parcel relay. The 38 residents walk the two promenades, turn towards an approaching partner, pass a parcel and continue on foot. Their routes and parcels are simulated independently of coding sessions. The space bar pauses the ferry, water and couriers together.

The districts share an operational floor plan so a live seat stays in a consistent place. Each has a separate environment and camera route. C++ assembles them from Blender geometry on the Unreal entry map. The game does not require the editor.

All connected windows follow the most recently accepted destination. A loading screen covers the previous map until the next scene and video are ready. When another window takes over during a transition, wait for the new district name. Closing a window leaves the other viewers connected.

## Live work and privacy

The extension reads local coding-session events through SQLite in read-only, query-only transactions. It does not send prompts or control an agent. On Windows and Linux the station answers only programs of the account it runs under; macOS offers no such check, so another account of the same Mac can reach it. The default profile is `~/.dodaios/data`. A separately installed launcher can read one absolute local directory from UTF-8 `data-path.txt` next to the `Station` directory. Optional `workspaces.json` there contains an array of up to eight local project roots for matching linked worktrees and independently confirmed edit paths. These user-specific files and the database are excluded from the build. Do not select a home directory or the root of a drive.

- Up to 38 desks reflect recent lead and delegate sessions. Active sessions take priority. A stable seat assignment keeps a worker at the same desk when the roster order changes. Participants joined by actual delegation events are grouped in the crew panel. The studio also has permanent fabrication, delivery and review staff. They are animated elements of the setting and do not count as active sessions.
- The 114 physical displays use a read-only build of the Dodaios Dev shell. Two isolated Chromium surfaces run the original React navigation, desktop typography, thread and editor presentation, including Monaco. One carries the desk in focus. The other carries a small view of every desk. The public view has no command history, source, paths or private conversation. Source and commands appear on the selected desk and on up to six occupied desks near the camera, for example while you walk past them. The native GPU composites live CAD and print previews into the tools display. Account actions, model controls and input are disabled. The in-world windows are independent of the person's signed-in desktop. Use the host's thread action for actual interaction.
- An operator types the code and the commands that the session recorded. The steps are real and the pace is the operator's, so a desk can run behind its session. The player never captures the person's screen, keys, microphone or clipboard.
- The code comes from the calls of the agent: edits, whole files, patches, and programs or files written through a shell command. Code appears while its call still runs. A rejected edit never appears. When a call names a file without its text, the station reads that file from the local disk and compares it with the version it saw before, or with the last commit. It reads only regular files up to 1 MB inside a Git working copy, and never a file that the project ignores, a linked file, a file with a private name or key material. Notes and data files are shown only when they belong to such a project. A desk without a recent change shows the last code of its session from up to 4,000 earlier events.
- The thread, the player's editor card and a document transfer keep stricter rules. There a name-only save needs an explicit workspace grant, matching call and result, a regular local file, recent matching disk times and a unique writer. The first accepted file view is static. A later receipt can type the first newly changed run of visible lines, including a change far below the beginning. Earlier visible lines are compared by short fingerprints in memory. An unclear writer, a pending write or a changed file can suppress the display.
- The observer normally samples every 1.1 seconds and can sample the selected desk every 0.24 seconds. It examines bounded windows of recent activity. A missing result, a rejected edit or a suppressed field can leave a detail blank. A session can become inactive after 15 minutes without relevant events. Counts can omit older events and tasks completed between visits.
- Desk changes wait for an acknowledgement from the native camera. A replaced agent, missing roster or lost viewer revokes the selection. A bounded lookback recovers delegation relationships during long turns without replaying older code. The monitor may omit a relationship when no confirmed parent can be found.
- **Show code and commands** controls the editor, the commands, the searches and the opened files on every desk. An editor page has at most 48 rows, 2,400 UTF-16 units and 140 units per line. The card in the player has a budget of 1,440 units, with at most 120 per line. Direct snippets and filtered files use up to 12 lines. Short lines in an eligible local file can fill up to 26 rows within the same budget. A watched desk receives its last six steps. A command shows at most four lines and 240 units. Passwords, tokens, keys, addresses, long identifiers and personal folders are replaced by three dots, and an absolute path keeps only its last part. Command output and private prompts are not shown, but a file that a command writes or prints opens in the editor like any other, also when it holds the output of a program. The browser player does not receive the commands or the editor pages. Desks without permission keep the recognized program names. Filtering cannot guarantee that visible code, commands or project names contain no private information.
- The local archive records numeric totals and hashed receipt markers. The activity board summarizes seven days of observed completions. The first 72 completed turns fill physical book slots on the archive shelves. The model catalogue and imported mesh caches are separate from the archive.

### Reading a desk

On a watched desk the centre screen is always the code editor. It shows the code as it is written, and otherwise the last file of the session. It stays open while commands run and after the operator has left. The editor is empty when the session has neither written nor opened a file. The left screen keeps the thread. The right screen has the file list, the search field and the shell, or the current workpiece. The nearest desk gets full detail. Its neighbours use smaller views of the same work.

Each step is played as one timeline for the hands and the screens:

- A character appears when a finger reaches its key. The key caps are printed with the US layout, and a light shows the key that is down. Shift is held by the opposite hand. Characters that the layout lacks and masked values arrive with Ctrl+V.
- For an edit, the operator takes the mouse, marks the old text or places the cursor, returns to the keyboard, types the difference and saves with Ctrl+S. Unchanged text in the same line is not typed again.
- In a long block the first 300 characters are typed. Later lines are accepted from a grey suggestion with Tab.
- For a command, the operator clicks into the shell, types it and presses Enter. The recorded result appears after Enter.
- Searches are typed into the search field. An opened file gets a double click and a short scroll, and comes up in the editor. A command that prints a file does the same after Enter.

The tempo follows measured operator times: about 0.4 seconds between mouse and keyboard, up to about one second to point, and 0.08 to 0.2 seconds per key. When steps queue up, the operator types up to a third faster. With more than four waiting steps, older commands go to the shell history without being typed. A person who arrives at a desk joins its two latest steps from the last minute.

The editor uses the coordinates of both sides of a unified patch, including any gaps between hunks. An unanchored snippet has no absolute row numbers. The status bar marks a partial view and marks a replay while it runs. After the save the thread shows the change as a comparison.

## Production

Open **Workshop** with **B**. Activity at the three build plates and the image press is independent. A job shows its operator when the current local session and its turn match the receipt. Each build plate shows its own progress and layer count. Use **Automatically print** to control collection of confirmed agent products separately from the source display. Manual upload is available on the same panel.

Automatic collection is limited to recent, uniquely associated model exports and authenticated local image artifacts while the viewer is present. Canopy verifies local event shape, source and ownership. It never follows an external image URL. A complete, confirmed HTML or OBJ write can also offer a button under the selected desk's details. That transfer rechecks the agent, turn, time and a whole document of at most 180,000 UTF-8 bytes within 15 minutes of the write. An excerpt alone cannot authorize transfer of a document.

The workshop also accepts explicit files. A modeling agent can deliver work to `%LOCALAPPDATA%\Dodaios\Canopy\Incoming` while a viewer is present. Use `python Tools/deliver.py Tests/fixtures/yard.html` for an atomic local handoff of the example page from this repository.

For 3D work, use a static self-contained GLB, OBJ or STL up to 64 MiB and 150,000 triangles. The importer preserves geometry, normals and supported material colors. Textures and alpha are excluded. Standalone OBJ uses Z-up coordinates and a neutral material. For Blender projects, use [Canopy Link](Docs/Blender.md) to submit the evaluated selection or finished render. The simulation never runs an incoming Blender or CAD project.

The inspection bench shows the current design as soon as it is available. The build plate follows contours of the actual mesh with three-axis movement, deposition and travel between strokes. Complex contours can be simplified to keep the motion legible. These paths are for visualization only. A finished job moves into the three-place exhibition only when its tool has cleared the surface. The original demonstration car stays available as a labeled sample.

PNG, JPEG or WebP prints may be up to 24 MiB and 24 million decoded pixels. Native 3840 × 2160 and portrait 2160 × 3840 are retained. Larger sheets are bounded by that pixel budget and 3840 pixels per edge. Transparency is composited on uncoated stock. The print head reverses on successive passes while the moving web exposes new material. Cutting hands the finished proof to the cart. The last three editions remain on the wall. The workshop retains queues and verified progress across restarts without persisting an editor authorization.

HTML uploads accept a single UTF-8 file up to 1 MiB. The presentation table builds desktop and phone layouts from headings, visible copy and selected colors. It never loads linked resources, runs page scripts, or submits forms. The layout is a semantic preview. Clearing the preview brings back the activity board.

## Optional installation

The Windows distribution includes an offline station and compressed game. The Windows host can save an existing verified setup from the optional offline package cache, the local installation or Downloads. The separate start button runs only the installed launcher after checking its release identity. A new machine needs a trusted copy of the offline installer. No online marketplace distribution is configured.

**Remove game files** removes the known installed runtime while preserving edits, saves, the station, archive and local exhibits. The setup program retains a previous station on upgrade. Platform notes and setup options are in [the packaging guide](Tools/Setup/USAGE.md).

## Rebuild and verification

Build from the Dodaios repository root using [the native driver](Docs/Build.md). The optional build locates the sibling frontend automatically. The studio renders approved desktop components inside a network-disabled document. The base app starts without Unreal Engine, Blender, Python graphics dependencies or a running station. A development override can select a trusted frontend with `DODAIOS_FRONTEND`.

For the focused checks below, work in `canopy/` with the QA dependencies installed and the host frontend prepared with its lock file.

~~~powershell
python -B -m unittest discover -s Tests -q
npm test
node DeskUI/build.mjs
node DeskUI/verify.mjs ../dodaios/ui/web/frontend
node DeskUI/wall.test.mjs --full
node DeskUI/thread/check.mjs ../dodaios/ui/web/frontend
.\Tools\Build.ps1 -Engine 'D:\Unreal\UE_5.9\Engine' -Blender 'C:\Program Files\Blender Foundation\Blender 5.0\blender.exe' -Python 'python'
.\Tools\Render.ps1 -Details
~~~

The versioned Blender construction modules under `Art` generate all four editable scenes. Use `blender --background --factory-startup --python-exit-code 1 --python Art/master.py -- --variant redwood --out Out/redwood --save`. Repeat with fresh output directories for `circuit`, `harbor` and `mesa`. The output is `Canopy.blend` in each directory. Store local artist copies under `Art/Masters`. Only changes made to the construction modules are reproduced by a fresh build. `Art/pavement.py` joins the strokes of a path or road network into one surface with rounded mouths and a kerb that follows the joined outline. Add a path to its district's network instead of laying a second strip over an existing one, and start a bridge deck where the network leaves a void for it. The network marks each of its mouths and openings by itself. Mark any other place where two ways meet with `pavement.joint`, so that `Tools/jointcheck.py` tests it. The geometry exports preserve evaluated triangle meshes, transforms, articulated parts and finish parameters. The floor contact pass samples the surrounding geometry using Blender's bounding volume hierarchy. The Unreal material graphs are in `Content/Surfaces`.

Adding `--preview` or `--render` selects a detected Cycles GPU. You can select one explicitly with `--device OPTIX`, `METAL`, `CUDA`, `HIP` or `ONEAPI`. Use `--device CPU` to opt into software rendering of the Blender proof only. This setting does not affect the real-time Unreal renderer.

The full build checks for material fallbacks during cooking and verifies the archive, installer and player source files. Re-run `python -B Tools/verify_release.py <release-directory>` against the original build checkout for its checksums and desktop pins. The Blender renders and the real-time Unreal captures serve different purposes. The Blender workspaces hold posed examples with editable reliefs. Only the running game receives live events and current exhibits.

[The verification notes](Docs/Verification.md) describe the checks, evidence and known limits of this build.
