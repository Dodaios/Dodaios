# Canopy in the Dodaios repository

The current build starts at [the native driver](Build.md). The host and the game
share a single checkout. The host offers a separate window and handles the
popup-blocked case in place. The independent game runs only after a user action.

The [verification workflow](../../.github/workflows/canopy.yml) runs the station
tests, a headless browser visit, the standalone C++ motion checks and an actual
Electron window lifecycle on desktop runners. The Unix launcher tests embed the
real web player with a synthetic game archive. A passing launcher test does not
establish that a native Unreal renderer was built or played on that machine.
Verify that separately with a native cook, a GPU and a supported display.

Each release below records its own measurements. Historical media and local
test reports under `Out/` are workstation artifacts, excluded from Git.
They are available only on machines that retained those specific runs.

# Canopy 0.6.4 on Windows

The campus opens in seconds. `Tools/opening.py` measured the time from the
start of the launcher to the open scene in 4K on a Ryzen 7 7800X3D with a
GeForce RTX 5070 Ti, with a real roster of 38 sessions and other builds that
kept the processor between 74 % and 100 % busy.

| | 0.6.2 | 0.6.4 |
| --- | --- | --- |
| First opening | 32 to 46 s | 5.0 s, median of five runs (4.8 to 6.1 s) |
| Build of the scene | 15 to 21 s | 0.2 to 0.4 s |
| Return to a parked campus | not measured | 0.7 s |
| Change of the district | not measured | 0.4 to 0.5 s |
| Setup file | 797 MB | 602 MB |

A second program that fills the graphics card still delays the first picture.
With another 4K campus beside it three openings took 13 to 20 s. Without the
raised priority the same openings took 18 to 32 s. An unwatched campus used
0.2 processor cores and drew no pictures.

`Tools/qualify_native.py` passed on the packaged game: four districts, three
resolutions, the four graphics profiles, every material and the display paint
on each start. Pictures of the old and the new game show the same scene. The
native game was not run on macOS or Linux.

# Canopy 0.6.3 on Windows

Every place where two paths or roads meet, and both ends of every bridge, is
marked in the exported scene: 115 joints in Redwood Grove, 20 at the circuit,
14 at the port and 12 in the canyon. `Tools/jointcheck.py` reads the same
files as the game and rejects a hole, a step above 15 mm, two surfaces within
2.5 mm, an edge course inside another way and an object standing in the way.
The same marks applied to 0.6.0 gave 119 faulty joints, to 0.6.2 it was 26,
and 0.6.3 has none. The build stops when a joint fails.

The photographs added three faults to that list. The audit now finds the first
two: a leg of the landing deck in front of the north footbridge, the shoulder
of an island that rose through the channel crossing, and an open wedge at the
rim ramp.

The audit covers 72 % of the width of each way, and a middle strip of the
station squares. 36 of the marks lie at a door or at a flight of stairs. A
step is right there, so only the level way in front of it is held to these
limits. The audit does not judge light, colour or plants at the edge of a way.
The release was therefore also photographed at each mark.

An installed campus is replaced by the pinned release when it is opened from
the Windows desktop app. On macOS and Linux an older campus still opens, and
the person installs the new package.

# Canopy 0.6.2 on Windows

The operators type the recorded edits and commands of their sessions. The
[standalone check](../Tests/typist.cpp) replays each script through the
kinematics of the hand. Every pad lands within its key cap and within 0.3 mm
of the row centre, 0.2 to 1.2 mm above the cap. No other finger touches a key.
Each character becomes visible at the stroke that produces it. The keyboard
map covers all printable ASCII characters.

The packaged Windows game ran on a real roster of 38 seats, read from the
session database without writing to it, at 1920 × 1080 and about 60 fps. A
photograph of every centre display showed the code editor on all 38 desks.
On 32 of them it held code or a file of that session. The other six sessions
had neither written nor opened a file that the station may read. One session
was filmed while it wrote a program: the same lines appeared character by
character in the editor, and the shell typed its command afterwards. Desks
whose operator had left kept their last code. Turning off the source switch
removed code and commands, and turning it on brought them back.

An earlier test used only a synthetic roster and missed that most real
sessions write code through shell programs, patches and separate working
copies. A scan of 28,436 recorded steps with 699,951 lines found no home
folder, issued token or complete address in the masked text. An earlier
furniture audit found no obstruction for the revised keyboard camera at any of the 38
desks. This run did not cover 4K, macOS or Linux rendering.

# Canopy 0.6.0 on Windows

The Windows x64 build uses Unreal 5.9 and Blender 5.0.1. The geometry audit
covered all 24 libraries and 18,641,148 placed rest-pose triangles. It found
no integrity failures or overlap candidates. Redwood uses 4,999,113 of its
5,000,000 triangle budget. The Blender check also traced the board surface
and all 99 drainage joints at the ferry landing. The two floor libraries
matched the clean surfaces from before the guide was introduced. Recessing
the case paint removed the four coplanar overlaps with its metal caps.

The graphics check uses the [native qualification route](Build.md#qualify-the-rendered-game-on-each-target).
Check the profile in the log after each restart. In Cinematic on the Windows
test GPU, the pavilion loaded 79 Nanite meshes, the rail works 113, the estuary
four and the canyon two. All 198 had distance fields and surface cards.
The low race car and train cameras and the cut from the path to the model
bench exposed a shadow marking overflow that was absent in the overhead
view. The native check now exercises the workshop transition on both
visits to Redwood, both vehicle cameras and the canyon cable car.

Two earlier Windows runs reported a first-frame D3D12 page fault in a transient
heap. Restricting only aliasing between the compute and graphics queues still
failed on a fourth start. The pooled rendering path passed ten consecutive
Ultra launches alternating between 2560 × 1440 and 3840 × 2160 on the test
machine during development. The player reached the visible scene in 17.2–18.2
seconds with a local synthetic roster. Startup times vary with system load.

# Canopy 0.5.4 on Windows

Open [Canopy](http://localhost:7820/) or watch the [4K production run](../Out/Showcase-054/Canopy-Production-4K.mp4). The recording uses 24 isolated test histories, a disposable source workspace and six real Blender outputs. It includes no personal conversation, computer screen capture or recorded microphone audio. The player score was rendered from the recorded scene cues.

| Film time | What to look for |
| --- | --- |
| 00:28 | [Thread, editor and terminal](../Out/Showcase-054/Frames/08-trio.png) on one desk |
| 00:39 | [Two removals and five additions](../Out/Showcase-054/Frames/11-diff.png) with the original editor font |
| 00:47 | [Saved source](../Out/Showcase-054/Frames/14-line-120.png) at the changed line |
| 01:06 | [The three displays](../Out/Showcase-054/Frames/17-three-displays.png) with the native model preview |
| 01:14 | [Contour travel](../Out/Showcase-054/Frames/21-bay0.png) at the first fabrication bay |
| 01:35 | [An image leaving the plotter](../Out/Showcase-054/Frames/27-sheet-41.png) |
| 02:22 | [Finished models](../Out/Showcase-054/Frames/38-output.png) on the display stands |
| 02:45 | [The studio after dark](../Out/Showcase-054/Frames/43-night-studio.png) |

## What runs on a workstation

All 47 original frontend files in the [display manifest](../Out/Showcase-054/Checks/Desktop.json) were compared with the host build. The [archive and installation check](../Out/Showcase-054/Checks/LocalInventory.json) matched the extracted Unreal document and all 300 installed files. The offline document retains the original navigation, Dev caption, project tree styling, thread presentation and Monaco editor. It has no account, browser tab preloading, cloud handoff, debugger attachment or permission to connect to the network. The short caption uses only the existing public badge and agent label, with the project as a fallback. Vacant desks have no open terminal or microphone status. Switching to the public roster, clearing the selection or receiving a newer malformed packet removes the caption.

The [source](../Out/Showcase-054/Desks/workstation.png) and [comparison](../Out/Showcase-054/Desks/comparison.png) layouts were also exercised directly in isolated Chromium at 3968 × 1152, the atlas dimensions before compositing. The shell checks covered 55 handovers across five languages, 38 populated seats and one vacant template, 1,100 read-only projections, three editor tests and 28 incremental steps. All 54 player tests and all 389 Python tests on each of Python 3.11 and 3.12 passed with Blender integration enabled.

## Browser walkthrough

[PR 2542](https://github.com/Dodaios/Dodaios/pull/2542) at `b68f38d29f27fa49c5ca56325c338aaa13bfbde5` passed 34 hosted checks including the CI gate and CodeQL. The [browser checks](../Out/Showcase-054/Checks/Browser-2542.json) used the same immutable host build on two loopback origins. The temporary review origin offered a separate tab. Retry, keyboard reopen, focus return, a missing opener and an empty referrer were verified. The supported test origin embedded the player, downloaded the exact 711,225,516-byte installer into a temporary browser directory and displayed a live 3840 × 2160 stream. Pause, resume, camera switching, hiding and restoring controls, and return to the title all succeeded. These checks used disposable Chromium profiles and did not interact with the personal desktop.

The [camera walkthrough](../Out/Showcase-054/Checks/CameraWalk.json) selected one of 24 test seats. The first run with the headless shell showed stale images even as the controls changed. Its worst sampled receive-to-presentation interval was 4,446 ms. In full Chromium using ANGLE on the RTX 5070 Ti, all four early captures matched the selected [three monitors](../Out/Showcase-054/Desks/browser-trio_first.png), [editor](../Out/Showcase-054/Desks/browser-code_first.png), [keyboard](../Out/Showcase-054/Desks/browser-hands_first.png) and [portrait](../Out/Showcase-054/Desks/browser-face_first.png). Median intervals over the last 35 frames at each checkpoint ranged from 7 to 37 ms. These measurements cover the receiver, excluding input scheduling, camera travel and display scanout. The decoder reported 3,191 frames and none dropped by the last sample.

The second-display pass kept 3840 × 2160 throughout. The browser reported 29–31 fps at the low-power checkpoints and 60 fps after the setting was reversed. Its cumulative drop count was already 14 at the first checkpoint and did not increase. The return to high refresh measured 237 ms of receiver delay after three seconds. No physical OLED or full native desktop session was measured.

## Rendering and distribution

The [geometry audit](../Out/Showcase-054/Checks/Geometry.md) found no integrity errors or overlapping candidates within its static checks. The [native run](../Out/Showcase-054/Checks/Photos.json) examined 43 UHD frames and found 403 samples with all three bays running simultaneously. The [independent movie pass](../Out/Showcase-054/Checks/MoviePixels.json) found 398 such samples. [Product checks](../Out/Showcase-054/Checks/BothProducts.json) compared all three delivered meshes and three full-size prints against a fresh import in both runs.

The [recorded run](../Out/Showcase-054/Checks/MovieDelivery.json) decoded 9,685 UHD frames in 167.624 seconds at 57.77 fps. No RTP loss was reported among 626,799 packets. The first frame took 33.82 seconds. [Every video packet](../Out/Showcase-054/Checks/Film.json) and timestamp matched the MP4, with a 17 ms median and a 345 ms maximum gap. The [final video and audio](../Out/Showcase-054/Checks/Decode.json) decoded without errors. A prior take stopped when its bounded copy queue filled during parallel tests. That partial recording was excluded. The [native photo run](../Out/Showcase-054/Checks/Photos-Delivery.json) with synchronous 4K readbacks averaged 39.81 fps. The hour-long performance data below belongs to 0.5.3.

The [unsigned installer](../Out/Canopy-0.5.4/Canopy-Setup.exe) and [release digests](../Out/Showcase-054/Checks/Distribution.json) are local. [Upgrade checks](../Out/Showcase-054/Checks/Upgrade.json) verified that the preceding station remained available for rollback and the workspace list and data path were unchanged. A [clean browser installation](../Out/Showcase-054/Checks/BrowserInstall.json) used the portable test station with the same verified game archive. It reached a 3840 × 2160 stream, then returned to the title. One earlier test station reported a process timeout after Unreal had logged its exit. The [menu exit](../Out/Showcase-054/Checks/Exit-menu.json) and [tab disconnect](../Out/Showcase-054/Checks/Exit-tab.json) repeated the two paths successfully. The process exited after 2.72 s and 100.58 s respectively, including the configured 98 s grace period in the latter case.

# Canopy 0.5.3 on Windows

The [local player](http://localhost:7820/) runs Unreal Engine 5.9 on Windows x64. The [installer](../Out/Canopy-0.5.3/Canopy-Setup.exe) is a local unsigned build. The [release hashes](../Out/Showcase-053/Checks/Distribution.json) identify its contents. Post-install checks covered the [launcher and nine web resources](../Out/Showcase-053/Checks/Installed.json) and [all 300 deployed game files](../Out/Showcase-053/Checks/LocalInventory.json). The [numeric connection probe](../Out/Showcase-053/Checks/LocalConnection.json) verified the observer with the actual local event store. All illustrated work below used isolated test profiles.

## Film and test evidence

The [installed version](../Out/Showcase-053/Checks/LocalPerformance.json) delivered its first 4K frame after 18.51 seconds on this computer. The receiver decoded 3,736 frames over the following 62 seconds with no reported packet loss, no camera commands and no saved pictures or video. The media clock measured 59.93 fps. The median interval at the receiver was 16.65 ms, p95 was 17.99 ms and the maximum was 46.41 ms. The separate one-hour test for 0.5.3 appears below.

The [team handoff](../Out/Showcase-053/Checks/Team.json) and [automatic follow](../Out/Showcase-053/Checks/Follow.json) passes covered grouping, three visible links between four seats, a changed receipt, source revocation and automatic return from an idle team to a solo task. All 20 team checks and 19 follow checks passed. The Python suite passed 389 tests each on 3.11 and 3.12. All 54 Node tests and all three Monaco integration tests passed.

The [2 min 44 s film](../Out/Showcase-053/Canopy-Production-4K.mp4) comes from an isolated installation of this build. The camera reaches the [three displays](../Out/Showcase-053/Frames/17-three-displays.png) around 00:28, the [comparison](../Out/Showcase-053/Frames/11-diff.png) at 00:38 and the [observed file change](../Out/Showcase-053/Frames/13-writing-120.png) at 00:45. The print head is visible around 01:11, the moving paper at 01:30 and the exhibition at 02:18. The stereo soundtrack was generated separately from 1,574 recorded scene events. No system or microphone audio was recorded.

The [recording verification](../Out/Showcase-053/Checks/Film.json) found that all 9,354 original H.264 frames and presentation times matched in the MP4. The video decoded in full. Its median frame spacing was 17 ms, with a longest gap of 340 ms. No duplicate or interpolated video was inserted. The [4K receiver](../Out/Showcase-053/Checks/MovieDelivery.json) decoded 57.14 fps on average and reported no lost RTP packets. The renderer reported a median of 59.74 fps. These numbers measure the recorded run.

The [decoded-frame checks](../Out/Showcase-053/Checks/MoviePixels.json) independently found the seven comparison signs, visible growth of line 120 and 410 samples with all three deposition stations active. [Product checks](../Out/Showcase-053/Checks/Products.json) matched a fresh import of each delivered GLB and every print pixel from the three original PNGs to the finished products in both captures. The [cold player checks](../Out/Showcase-053/Checks/StudioInteraction.json) used a fresh installation with the served player modules, a synthetic DOM and the actual Unreal stream. The [Dev resource check](../Out/Showcase-053/Checks/DevResourcesFinal.json) matches the actual served sidebar, styles and dialog to the preview's files and checks local readiness. It does not certify a manual walkthrough of the desktop window.

The host branch at `e81d630a34118ed88306430f6358dc2b23de5921` passed 53 hosted checks including the static gates, CI gate and CodeQL. The [installer handoff probe](../Out/Showcase-053/Checks/Download.json) called the release code twice with the actual cached setup file, redirecting only the destination to a temporary directory. It verified that the existing file was untouched, both calls referred to the same new copy and its SHA-256 digest matched. This probe exercised the Python service. The manual Dev window check remains a separate release requirement.

## What changed in the comparison view

A 4K crop revealed missing-glyph boxes beside additions and removals. The slim editor bundle had omitted Monaco's original Codicon stylesheet. The build now includes the font from the same host checkout and checks its contents before staging. Inspection of the file inside each [Unreal archive](../Out/Showcase-053/Checks/Font.json) confirmed that 0.5.3 contains the 153,228-byte font. All 46 frontend inputs still match. The [script comparison](../Out/Showcase-053/Checks/ScriptComparison.json) found 33 changed identifiers in unreferenced declarations. The desktop script retains its restrictive hash-based policy and cannot load a font from a network.

The missing-font test failed on the earlier image. It detected two horizontal minus signs and five crossed plus signs on the [new comparison](../Out/Showcase-053/Frames/11-diff.png). The [43 native viewport captures](../Out/Showcase-053/Frames) also cover the [selected desk](../Out/Showcase-053/Frames/17-three-displays.png), [real layer geometry](../Out/Showcase-053/Frames/35-upper-ribs.png), [image press](../Out/Showcase-053/Frames/27-sheet-41.png) and [exhibition](../Out/Showcase-053/Frames/38-output.png). The [pixel and machine checks](../Out/Showcase-053/Checks/Photos.json) found all three build heads active in 391 telemetry samples. The [4K photo pass](../Out/Showcase-053/Checks/Photos-Delivery.json) decoded 8,565 frames at 50.32 fps on average and a 59.49 fps median in the renderer. The cold district change contributed to a 5.62 s maximum receive interval. No RTP packet loss was reported in this pass.

All 24 geometry libraries match 0.5.2 byte for byte. The editable masters and geometry audit below therefore apply to the same scene. Performance measurements belong to the specific version and pass shown.

## One hour with the final package

The [second-display pass](../Out/Showcase-053/Checks/Hour.json) used a fresh install and 24 isolated session histories. It decoded 111,349 frames in 3,600.016 seconds at 3840 × 2160. It completed all 16 district changes, pause and resume, 106.711 hours of simulated time and the return to full refresh. Reported district loads took 36–91 ms after preloading. The receiver reported zero lost packets from 15,867,623. Median and p95 frame intervals were 33.24 and 37.44 ms with a longest interval of 226 ms.

| [Measurement window](../Out/Showcase-053/Checks/HourWindows.json) | Received fps | Mean GPU board power | Median whole-system CPU use |
| --- | ---: | ---: | ---: |
| Opening high-refresh window | 59.43 | 236 W | 92.2% |
| Middle interval with the 30 fps option | 29.95 | 142 W | 71.5% |
| Closing high-refresh window | 59.11 | 240 W | 90.6% |

Each five-minute window had a median renderer private memory value between 5,606 and 5,701 MiB. Peak private memory reached 6,100 MiB and the GPU reached 69 °C. These measurements include other applications' effects. The earlier 0.5.2 run below recorded heavier CPU contention and packet loss. The two trials do not isolate the effect of a software revision. For prolonged use alongside compilation the 30 fps option saved substantial GPU power here.

The latest build passed 389 tests each on Python 3.11 and 3.12. The editor integration verified both the embedded symbol font bytes and the separation between saved content and partial views. A visual regression test separately checked the seven rendered glyphs in the raw PNGs and decoded video.

# Canopy 0.5.2 on Windows

## Installed build

[Open the local player](http://localhost:7820/) or use the **Dodaios – Canopy** shortcut. The package is [available locally](../Out/Canopy-0.5.2/Canopy-Setup.exe). It is unsigned. The [distribution record](../Out/Showcase-052/Checks/Distribution.json) covers the 300 game files, 24 geometry libraries and the isolated browser runtime. The [installed check](../Out/Showcase-052/Checks/Installed.json) verified the desktop launcher, the pinned installer, all nine HTTP assets, the requested 4K mode, the retained project grants and the integrity of the history database.

The [local connection check](../Out/Showcase-052/Checks/LocalConnection.json) saw 38 recent sessions, four active and seven delegated at the time of observation. The groups can overlap. No names, identifiers, private messages, commands or source excerpts were saved by that check. The illustration and film runs use separately generated receipts, real 3D assets and a dedicated local event store.

## Native production pass

The [43 direct viewport exports](../Out/Showcase-052/Frames) cover the [three screens](../Out/Showcase-052/Frames/17-three-displays.png), [real source diff](../Out/Showcase-052/Frames/11-diff.png), [line 120 during the replay](../Out/Showcase-052/Frames/13-writing-120.png), [machine preview](../Out/Showcase-052/Frames/20-cad-plane.png), [moving paper](../Out/Showcase-052/Frames/27-sheet-41.png), [output stands](../Out/Showcase-052/Frames/38-output.png) and [night shift](../Out/Showcase-052/Frames/43-night-studio.png). The [image and motion report](../Out/Showcase-052/Checks/Photos.json) also contains the SHA-256 digest of each original file. In 402 simultaneous samples all three jobs were in progress. The test held and released the printer clocks and verified the products again after travel.

The [receiver](../Out/Showcase-052/Checks/Photos-Delivery.json) decoded 9,675 H.264 frames at 3840 × 2160 in 168.35 seconds with no reported packet loss. It averaged 57.46 fps. The engine reported a median of 59.00 fps. Median, p95 and longest receive intervals were 16.68, 27.41 and 485.18 ms respectively while saving full-size PNGs. The first frame arrived after 33.36 seconds. This run loaded all six optional travel libraries on entry. The subsequent map builds took 50 and 70 ms. With limited system memory, the renderer defers those libraries, which can add several seconds on the first visit to a district.

## Film and machine evidence

The [2 min 43 s recording](../Out/Showcase-052/Canopy-Production-4K.mp4) comes from an isolated installation of the same packaged game. The camera reaches the [three displays](../Out/Showcase-052/Frames/17-three-displays.png) around 00:27, the observed source change at 00:44 and the printing stations around 01:12. Exhibition starts around 02:17. Live play has its own sound engine. The file's 48 kHz stereo score was rendered offline from 1,558 recorded scene events.

[Frame verification](../Out/Showcase-052/Checks/Film.json) compared every original H.264 access unit and timestamp to the corresponding MP4 packet. All 8,275 matched, with no reordered timestamps and a 12 ms difference between track durations. The complete file decoded successfully. The [receiver](../Out/Showcase-052/Checks/MovieDelivery.json) recorded zero lost packets from 977,061, averaging 50.88 fps while the renderer reported a median of 59.68 fps. The longest interval between presentation timestamps was 332 ms. No interpolation or duplicate frames were added to smooth that interval.

The [decoded-frame checks](../Out/Showcase-052/Checks/MoviePixels.json) use video presentation time so that scheduling delays on the receiver do not select an earlier image. [Product checks](../Out/Showcase-052/Checks/Products.json) independently rebuilt all three meshes from the original GLBs and all three opaque BGRA sheets from the delivered PNGs. The finished products in the photograph and movie installations matched all six references by SHA-256. These comparisons include all pixels in the 3840 × 2160 prints.

The [player checks](../Out/Showcase-052/Checks/StudioInteraction.json) exercised a cold installation, document handoff, map changes, concurrent viewers and visibility budgets. The [team checks](../Out/Showcase-052/Checks/Team.json) covered four linked desks and three delegation links. [Automatic following](../Out/Showcase-052/Checks/Follow.json) covered a team finishing, a new single-agent turn and privacy revocation. These tests run the served player against a synthetic DOM and the actual Unreal stream over WebRTC. They do not represent a walkthrough of the Dodaios Dev window.

## Entrance stability

The first set of 70 uncompressed frames exposed a problem at the main entrance. The polished 18 mm strips could cover less than one pixel in the high camera. They were replaced by three matte textile panels in a satin sill. The detailed geometry, lights and camera positions outside the threshold were left in place.

The [paired views](../Out/Showcase-052/Checks/Threshold-A-B.png) use identical crops at native scale. For each interior frame of a seven-frame sequence, the test measures the largest RGB channel excursion outside the two adjacent values. The [comparison](../Out/Showcase-052/Checks/Comparison.json) counts pixels with at least three excursions of eight or more levels. The same 386 × 84 region went from 913 recurring pixels to five, with the largest deviation down from 79 to 16. The [retest](../Out/Showcase-052/Checks/ThresholdViews.json) also covers the wider district and railway. Small temporal changes remain at edges and highlights.

The [geometry audit](../Out/Showcase-052/Checks/Geometry.md) found 6,802,957 stored triangles and 18,580,526 placed triangles across the library set, including alternative detail levels. It flagged no overlapping pairs at the configured thresholds. [Linked vegetation](../Out/Showcase-052/Checks/Trail.json) retained matching roots and bounds. These measurements do not certify every possible camera position.

The [final paused-camera run](../Out/Showcase-052/Checks/Paused.json) captured seven uncompressed images from each of ten 4K cameras, across all four districts. One statistically unusual sample remained at the platform. At most 0.0541% of the platform pixels crossed the eight-level threshold in any of its centred samples. The inspection area includes a handrail, foliage and highlights. No cause was assigned from the statistic alone. The [entrance measurement](../Out/Showcase-052/Checks/FinalThreshold.json) again found five recurring pixels, with a peak deviation of 14 in the final build.

The [four editable files](../Art/Masters) reopened in Blender with scripts disabled. The [master inspection](../Out/Showcase-052/Checks/EditableMasters52.json) verified 114 physical displays, 38 desks, 51 characters and 72 archive volumes per map, with zero image texture nodes, packed images or external libraries. [Desktop fingerprints](../Out/Showcase-052/Checks/Desktop.json) match the same 46 host sources and isolated desktop document used for the previous production pass.

## One-hour second-display trial

The [one-hour summary](../Out/Showcase-052/Checks/Hour.json) records 108,902 decoded 4K frames across 16 district changes and 106.705 simulated hours, including pause, resume, camera travel and a return to the higher frame rate. The game used a private profile on the packaged 0.5.2 runtime. The median of its private memory measurements over each successive five-minute window stayed between 5,591 and 5,691 MiB. Peak private memory reached 6,091 MiB and the GPU reached 69 °C. The measurements cover one hour.

| [Measurement window](../Out/Showcase-052/Checks/HourWindows.json) | Received fps | Mean GPU board power | Median whole-system CPU use |
| --- | ---: | ---: | ---: |
| First minute at 60 fps target, excluding startup | 58.62 | 231.1 W | 85.2% |
| Middle interval at 30 fps target | 29.61 | 139.9 W | 99.6% |
| Last minute at 60 fps target | 38.93 | 229.8 W | 100% |

The receiver reported 23,493 missing RTP packets against about 12.1 million received, with a longest frame interval of 3.57 s. Other applications were active. Slow intervals coincided with CPU saturation and sometimes very little free memory. The test did not isolate a single cause. Board power includes other GPU work. The higher frame limit did not guarantee 60 fps at the receiver.

## Repeating the checks

The native project check is `Canopy.Workstations.ConfirmedSource` under Unreal Automation. It verifies both sides of non-contiguous source changes, unknown coordinates, source metadata and an author mismatch. The current development suite also covered 388 Python tests each in 3.11 and 3.12 with Blender and OptiX enabled, 54 Node tests, the bundled offline document in all five locales and a 38-seat public overview. The actual Dodaios integration has separate checks for the sidebar, the dialog, installation handoff and the pinned launcher.

Run `Tools/production_rehearsal.py` with a fresh `Tools/rehearsal.py --init --workspace-in` fixture on a separate local station. Use `--photos` on a staging station for the native exports and `--record` with another empty studio for the received H.264 recording. The scripts reject the person's player port. `Tools/production_checks.py` verifies the product views and the line change in the exports or the recorded frames. `Tools/commission_check.py` compares the display and press caches to the source files in both stations. `Tools/movie_check.py` checks the video after the separately generated audio is muxed. The local [inventory check](../Out/Showcase-052/Checks/LocalInventory.json) covers the deployed runtime independently of the development build.

# Canopy 0.5.1 on Windows

## Earlier installation

The [local player](http://localhost:7820/) serves the installed Unreal Engine 5.9 build on this Windows x64 workstation. Checks below refer to the 3840 × 2160 SDR stream on the Ryzen 7 7800X3D and RTX 5070 Ti. The packaged application is separate from the desktop app. The current installer is an unsigned local build. Its pinned hashes and file inventory are in the [release report](../Out/Showcase-051/Checks/Distribution.json).

The setup was run over the previous installation. The files selecting the data source and allowed workspaces retained their exact bytes. History was intact at the station swap. Connecting the controller recorded a new visit. The [post-install check](../Out/Showcase-051/Checks/Installed.json) covers the history database integrity, the presence of earlier visits, the launcher and all nine HTTP resources.

## The desktop and the workshop

The game runs an isolated read-only display built from the Dodaios frontend. [Source fingerprints](../Out/Showcase-051/Checks/Desktop.json) identify the 46 input files and the resulting document. Each of 38 desks has three screens. One focused desk receives an authorized excerpt. While that desk is open, distant monitors can keep the last public summary for the same turn. The confirmed work is replayed visually. No key logger, signed-in desktop capture or executable website preview is involved.

The example below used real geometry, three original Blender exports and three 4K prints with a disposable event database. None of the photographs or recordings are evidence of an account conversation. They exercise the same observer and renderer as the local installation.

| What to inspect | Original viewport frames |
| --- | --- |
| Woodland, transit and waterline | [District](../Out/Showcase-051/Frames/02-map.png) · [Railway](../Out/Showcase-051/Frames/04-tram.png) · [Ferry](../Out/Showcase-051/Frames/05-ferry.png) |
| Two patch columns, a saved window and the changed line | [Comparison](../Out/Showcase-051/Frames/11-diff.png) · [File](../Out/Showcase-051/Frames/12-saved-file.png) · [Replay](../Out/Showcase-051/Frames/13-writing-120.png) · [Line 120](../Out/Showcase-051/Frames/14-line-120.png) |
| Selected desk and model handoff | [Three displays](../Out/Showcase-051/Frames/17-three-displays.png) · [Lamp](../Out/Showcase-051/Frames/18-cad-lamp.png) · [Pavilion](../Out/Showcase-051/Frames/19-cad-pavilion.png) · [Plane](../Out/Showcase-051/Frames/20-cad-plane.png) |
| Nozzles, layer progress and three different products | [First layers](../Out/Showcase-051/Frames/22-bay1.png) · [Ribs](../Out/Showcase-051/Frames/35-upper-ribs.png) · [Last pass](../Out/Showcase-051/Frames/37-final-pass.png) · [Exhibition](../Out/Showcase-051/Frames/38-output.png) |
| Moving paper before and after cutting | [8%](../Out/Showcase-051/Frames/25-sheet-8.png) · [41%](../Out/Showcase-051/Frames/27-sheet-41.png) · [76%](../Out/Showcase-051/Frames/28-sheet-76.png) · [Output cart](../Out/Showcase-051/Frames/29-edition.png) · [Gallery](../Out/Showcase-051/Frames/39-finished-prints.png) |
| Leaving the studio after dark | [District](../Out/Showcase-051/Frames/42-night-map.png) · [Pavilion](../Out/Showcase-051/Frames/43-night-studio.png) |

The [native checks](../Out/Showcase-051/Checks/Photos.json) found 413 samples with all three stations operating. The paths used 64,182, 79,395 and 30,318 moves across 72, 47 and 54 layers. All three tips moved on all axes. Pausing held the reported fractions. The moving web covered 1.26%, 23.76% and 64.43% of a fixed high-luminance measurement region as it advanced. Those values measure visible stock in a camera crop, independent of the job percentages.

The first photo pass caught a stale comparison immediately after the receipt arrived. The new acceptance check rejects this frame by measuring both the removal highlight and text in the lower part of the editor. The repeated [43-photo run](../Out/Showcase-051/Checks/Photos-Delivery.json) decoded 9,651 frames in 175.18 seconds, 55.09 fps on average and zero lost RTP packets. The renderer median was 58.84 fps. The longest receiver gap was 3.70 seconds under system load while capturing full-size stills. The camera footage is checked separately.

## Scene and scope

The [four editable Blender files](../Art/Masters) were reopened with scripts disabled. [Inspection](../Out/Showcase-051/Checks/EditableMasters.json) found 38 desks, 114 physical displays and 51 figures in each scene, with no external libraries, packed images or image texture nodes. The offline masters illustrate the construction and use static fixtures. The live application supplies the desktop projection and new products.

The mesh audit covers 24 libraries, including separate levels of detail. It counted 6,801,017 stored and 18,578,586 placed triangles across these libraries, with zero integrity errors and no pairs flagged by its overlap thresholds. These counts include alternatives and exclude repeated runtime placements. [Trail continuity](../Out/Showcase-051/Checks/Trail.json) checked the root and extent of 37 linked models across 4,851 plantings. The [crown audit](../Out/Showcase-051/Checks/Cedars.txt) checked 32 prototypes per level. Sampled views and overlap thresholds cannot guarantee the absence of every rendering artifact.

The following sections preserve findings from earlier versions. Their frame times and links belong to those builds.

# Canopy 0.4.4 on Windows

This local build was exercised on Windows with an AMD Ryzen 7 7800X3D, 32 GB of RAM and an NVIDIA GeForce RTX 5070 Ti with 16 GB of graphics memory. The native application uses Unreal Engine 5.9.0, DirectX 12 and Pixel Streaming 2. Blender 5.0.1 with Cycles and OptiX produced the separate camera proofs. Measurements are specific to this machine and local workloads. The player targets a 3840 × 2160 SDR stream with a 60 fps ceiling. HDR output and an OLED display were not validated.

## Evidence you can inspect

- [Open the installed player](http://localhost:7820/?lang=de) while the station is running. The Windows shortcut is **Dodaios – Canopy**.
- [Four districts in 4K](../Out/Showcase/Canopy-Districts-4K.mp4) from 0.4.3, running in real time. The uninterrupted take starts in the timber atrium, moves to the circuit at 00:33, visits the port at 00:56, crosses the mesa at 01:19 and returns to the atrium at 01:41. The four locations were visited once before recording. The offline music and environmental mix follows 1,002 samples of the game clock, camera and district.
- [Native 4K session recording](../Out/Showcase/Canopy-4K.mp4) from a synthetic profile on 0.4.1. It contains actual UE frames received over WebRTC. All 4,893 video packets and their timestamps match the original receiver recording. The 48 kHz stereo score is a separate offline render of the player's audio graph.
- [Numerical checks](../Out/Showcase/Checks/) and [geometry audit](../Out/Showcase/Checks/summary.md). The distribution, recordings, rendered PNGs and reports are local build outputs outside source control.
- [Editable scenes](../Art/Masters/) and [Cycles camera proofs](../Out/Studio-OptiX-041/). Camera proofs are separate from the real-time executable. The in-game kiosks and prints use live drawing and the exhibited geometry.
- [Eleven native 4K photographs](../Out/Showcase/Frames/) from the new game executable. [Redwood](../Out/Showcase/Frames/01-Redwood.png), [monitor](../Out/Showcase/Frames/02-Dodaios.png), [model bench](../Out/Showcase/Frames/06-Model.png) and [night express](../Out/Showcase/Frames/08-Express.png) are direct viewport exports. They show an isolated studio, without personal session data.
- [Offline Windows distribution](../Out/Canopy-0.4.4/) with [the setup and runtime checksums](../Out/Showcase/Checks/distribution-044.json). The release is local and unsigned. The package verifier checked all 62 game files, including 21 mesh libraries, against the inventory and compared the player and station resources with the checkout.

## What changed in 0.4.4

- The station now checks the same catalog identity across all retries, including a complete restaging of the geometry. A file replacement during the wait invalidates a choice. The old selection stays visible if restoring the default model fails. Only the requesting controller receives the localized error.
- The station tells connected players where a shared camera is traveling. This covers two quick changes, including a destination superseded before its first frame. The receiving player follows the latest accepted district and waits for fresh video before the reveal.
- The [two-controller check](../Out/Showcase/Checks/SharedCases44.json) used a new installation with an empty temporary catalog. Both controllers received the same ordered map requests and the same model. An open Windows file handle prevented the reset. The original bytes and displayed selection survived. After release both controllers received the successful reset and the stored selection was cleared.
- The engine module and game build succeeded. The material fallback check found no substituted shaders. Compared to 0.4.3, the Windows executable and packed configuration changed. All 21 exported geometry libraries matched byte for byte. The [four editable Blender files and their 13 UHD renders](../Out/Showcase/Checks/ArtistSources.json) were also checked against their original files.
- The station, geometry and recording tests passed 260 cases on each of Python 3.11 and 3.12. All 44 JavaScript tests passed. These tests are separate from the desktop host's integration checks.

## What changed in 0.4.3

| Test | Result |
| --- | --- |
| [Same-seat camera path](../Out/Showcase/Checks/DeskFlight43.json) | The old interpolation passed through the head on some approaches. A cubic path now approaches the screen from beside the chair and reverses along the same curve. In Blender, 101 positions × 38 seated poses × 9 points per screen yielded 34,542 rays per path. Obstructions by the selected worker fell from 1,222 to zero. Minimum eye clearance rose from 0.01 mm to 165.17 mm. These samples cover the posed redwood master. |
| [Native photo sequence](../Out/Showcase/Checks/Photos043.json) | The new game executable completed all 11 native 3840 × 2160 exports. Median request time was 0.559 s, maximum 0.813 s. The camera test received 5,041 video frames, 58 sampled views and no reported packet loss during the run. The temporary capture directory was empty at the end. PNG dimensions, integrity and the SHA-256 of every delivered copy were checked. |
| Map transition | The player covers the old map immediately and checks the requested district and two fresh presentations before revealing it. A browser without video frame callbacks uses a timed fallback. Cold loads remain dependent on system pressure. |
| Model persistence | A Windows test failed while changing an index held by another reader. The catalog writer now retries specific transient Windows errors, verifies file identity across its wait and keeps the previous selection on failure. A live handoff checks the source bytes and active seat again on retry. |
| Packaging | Running a staged executable created an engine configuration manifest. The inventory verifier rejected the first bundle. The builder now excludes every Saved directory. A new bundle passed verification and installed into an empty QA folder. |

The previous photo writer sometimes produced a late file after a timeout. In one test it appeared about 43 seconds after dispatch. The new implementation gives a capture a short-lived worker and a unique directory. A timeout can revoke the empty destination while the worker is still writing outside it. Native photos use lossless PNG with zlib level zero, approximately 33 MB each at UHD. The test itinerary now waits for each camera and each export. Validation time is measured separately from the request. The game keeps running while the worker saves.

### Playback and work on the installed build

- The independent build passed 252 Python tests on Python 3.11 and again on 3.12. The player and sound tools passed 40 JavaScript tests. The native editor module and game build succeeded. The cook log passed the material substitution check. A Windows test kept the catalog open across the first real rename and confirmed persistence when the reader released its handle.

- The [public local player check](../Out/Showcase/Checks/Live043.json) used the installed Windows station and the existing live profile. The observer sent no camera commands and saved no pictures or video. The first 4K picture arrived after 10.33 s. There were 3,732 decoded pictures in 62.01 s, 59.85 fps on the source timeline and a median renderer rate of 59.99 fps. The 95th percentile of delivery intervals was 18.82 ms and the maximum was 50.06 ms. The receiver reported no lost packets.
- In the [four-district run](../Out/Showcase/Checks/Film-Districts-4K.json), the receiver decoded 6,792 frames in 113.51 s. Mean received rate was 59.83 fps, p95 delivery interval was 20.05 ms, maximum was 157.34 ms and reported loss was zero. The [video audit](../Out/Showcase/Checks/Film-Districts-check.json) matched all original picture payloads and clocks. The longest encoded picture interval was 136 ms. An earlier capture under heavy contention had dropped data. A second, first-visit take had a 1.28 s gap during a cold load. Both were excluded from the delivered film. A later warm-up run took 5.14 s to open the quay when memory was scarce. The test now waits for actual readiness before visiting the next district.
- The [served player integration](../Out/Showcase/Checks/UIFinal43.json) passed 36 steps, including the two file transfers, map switching, a hidden player and a second monitor without keyboard focus. The VP9 software receiver decoded 573 frames with zero reported loss. The [team test](../Out/Showcase/Checks/FinalTeamUI43.json) passed 20 steps with four visible desks, three relationships, source redaction and a changed assignment at the same seat. The [follow test](../Out/Showcase/Checks/FinalFollowUI43.json) passed 19 steps, including a settings interruption, privacy mode, a quiet period and a new activity. These checks used temporary synthetic profiles and a simulated DOM with a real WebRTC connection.
- The installed station's one-time download returned the expected 481,725,982 bytes. A second request with the same ticket was rejected with HTTP 403. The station executable, portal assets, inventory and setup checksums matched the release. The archive, workspace settings and data-path settings matched their pre-upgrade hashes before the new station started.

## What to look for in the recording

| Time | Observation |
| --- | --- |
| 00:00–00:08 | Overview of the redwood court followed by the elevated promenade |
| 00:08–00:21 | Desk, articulated hands, two different source files on a Dodaios display, a confirmed edit replay and a test invocation |
| 00:21–00:34 | HTML source moves to the studio's desktop and phone layouts |
| 00:34–00:48 | Default inspection subject, transfer of a 2,832-triangle OBJ, new bench geometry and a matching inspection display |
| 00:48–01:09 | Forming chamber, plotter, trolley, proof desk and wall prints derived from the new mesh |
| 01:09–01:27 | Archive reaches 16 observed completions, walking camera, restoration of the car and return to the overview |

This is a controlled rehearsal with sample receipts and no paid agent calls. Real sessions are observed read-only. Source is disclosed to the local player for the selected desk only, subject to filtering and the edit setting. The monitor renders a live projection of the Dodaios interface. Individual workers do not run additional copies of the desktop app. The interactive thread action belongs to the host. A typing animation replays confirmed work. Shell labels are restricted, and raw shell output, private prompts and exact keystrokes are excluded.

## Geometry and motion

| Check | Result and scope |
| --- | --- |
| Blender reopen | All four files opened independently. Seven cameras, 38 desks, 38 landscape displays, 12 portrait displays, 51 posed workers and 72 book slots per file. No external libraries, external or packed images, or material image texture nodes were found. |
| GPU renders | Thirteen 3840 × 2160 frames at 160 samples. Two views for every district and five additional redwood details. |
| Mesh audit | 5,117,837 stored triangles and 16,947,028 placed rest-pose triangles across the libraries. No integrity failures or flagged overlap pairs at the audit thresholds. This total includes alternate environments and detail levels. |
| Worker level of detail | The distant body goes from 49,592 to 10,954 triangles. The full head remains visible. In 54 pose/view samples at approximately 130 pixels, mean silhouette intersection-over-union was 99.01%, with at most 0.343 pixels of projected bounds change. |
| Stair gait | The C++ planner was sampled at 120 Hz for 38,030 poses across both paths in both halls. The test covered 154 rises and 154 descents. The checks found no sampled foot, shin, knee or opposite-leg intersections. Stance drift was zero. Measured support gaps were 0.50–2.64 mm. |
| Print hands | A separate 75,400-pose cycle at 120 Hz checks the proof desk. The thumb angle changed from 24° to 16°. The minimum sampled clearance over the native paper surface was 0.671 mm. |
| Proof readers | The two operators were sampled for 1,420 poses at 60 Hz. Minimum separation was 215.45 mm. |
| Publication | Four inspection cameras and eight display or print surfaces. The projection check covers 49,197 distinct default vertices at half-degree yaw intervals and 20,336 fits of imported bounding boxes. |
| Camera and props | The model, proof and plotter cameras clear the delivery vehicle at 2% overscan. Display and paper rays were checked in addition to the moving scanner. Thirty-five new planter and paper-stock placements were checked against the surrounding hard geometry. |

The four locations are separate C++ environment assemblies on a shared Unreal entry level. The operating floor plan is deliberately shared. Static overlap checks and sampled trajectories do not prove the absence of all clipping, temporal artifacts or user-controlled camera intersections.

## Performance

The following controlled comparison used the native renderer's CSV GPU timings at the nighttime redwood overview. Each pass sampled 490 frames after a 110-frame warm-up. The values are medians, in milliseconds. Final settings use hierarchical depth testing, two directional shadow cascades and less expensive reflections for distant views. Moving closer restores higher reflection quality and up to four cascades.

| Pass | GPU frame | Shadow depths | Screen-space reflections | Draw calls |
| --- | ---: | ---: | ---: | ---: |
| Initial night overview | 20.40 | 4.66 | 2.04 | 3,427 |
| Hierarchical depth | 18.06 | 5.02 | 2.06 | 2,797 |
| Two distant splits | 16.18 | 2.94 | 2.06 | 2,217 |
| Distant reflection setting | 14.19 | 3.31 | 0.20 | 2,217 |

In the 86.5-second studio recording, the H.264 hardware receiver decoded 56.55 frames/s on average. Median delivery interval was 17.16 ms, p95 was 25.63 ms and the longest interval was 99.30 ms. The transport reported zero lost packets. The first frame took 25.48 seconds on that launch. Early profiling under heavy CPU contention also produced occasional long gaps and lost packets. A steady 60 fps in all situations has not been demonstrated.

### Continuous 4K run

The [830-second 0.4.2 run](../Out/Showcase/Checks/Solar042.json) covered 25.12 simulated hours at normal speed. It went from Redwood Grove to the circuit, quay, mesa and back, followed all three vehicles and the footbridge courier, visited the desks and production line, changed the zoom and orbit, ran the 30 fps option for one minute and paused and resumed scene time. The 35 sample images were taken from the decoded WebRTC stream on an isolated test profile.

| Metric | Measurement |
| --- | ---: |
| First decoded frame | 17.91 s |
| Received frames including the one-minute 30 fps segment | 43,528 at 52.44 fps |
| Median renderer rate with 60 / 30 limits | 59.35 / 29.84 fps |
| Delivery interval median / p95 / maximum | 16.04 / 41.33 / 827.07 ms |
| Reported packet loss | 0 of 2,034,028 |
| Renderer private memory, first vs last 37 s of steady operation | 5,174 vs 5,227 MiB median |
| Peak private memory | 5,675 MiB |
| Maximum GPU temperature | 69 °C |
| Mean whole-board power during 60 / 30 segments | 221 / 149 W |

This is a stress run under other workloads. The machine was at a median 100% CPU load. Available RAM fell as low as 104 MiB. A separate local instance briefly started during the desktop button check. Power readings include all applications on the graphics card and the camera paths differed, so this is not a controlled comparison of the two limits. The stream had visible hitches despite the zero packet loss. The previous sustained memory growth did not recur. Fourteen minutes of real time cannot establish stability for an entire working day.

## Streaming memory and paused frames

The original Direct3D 12 encoder bridge on this computer showed growing private memory. A 218-second loop across 20 district changes reached 19,235 MiB of private commit. Resident process memory at that point was approximately 2,041 MiB. The distinction matters because a process can exhaust the system commit limit without keeping all its pages resident. A separate Unreal low-level memory trace attributed a rise of about 7,454 MiB over the comparison window to the NVENC allocation tag. There was no matching increase in scene geometry.

Version 0.4.2 keeps Direct3D 12 rendering and selects the engine's CUDA interoperability option for the NVIDIA encoder. A matched 110-second run and a subsequent video reconnect returned to approximately 4,471 MiB after disconnecting. These results identify a working mitigation for this workstation. They do not establish an exact driver defect or results on different hardware.

The [repeat travel run on 0.4.2](../Out/Showcase/Checks/Travel042.json) visited the four districts 20 times in 218 seconds. Median private memory was 5,282 MiB and the peak was 5,516 MiB, down 71% from the [previous peak](../Out/Showcase/Checks/Travel041.json). The receiver decoded 12,473 UHD frames at 57.21 fps. The renderer's median was 59.53 fps. No packets were reported lost among 789,158 received. The 95th percentile of the delivery interval was 34.36 ms and the longest gap was 173.38 ms. A prior attempt lost the receiver after 16 changes under severe memory pressure. The renderer remained alive. A repetition of the full sequence was required before accepting this measurement.

For a separate [read-only check of the actual installation](../Out/Showcase/Checks/Live042.json), the viewer connected to the existing workstation profile and sent no camera commands. It decoded 2,626 frames at 3840 × 2160 in 44.01 seconds, averaging 59.65 fps, with no reported packet loss and a 20.41-second first frame. No images, session identifiers, commands or source excerpts from that profile are included in the check.

The initial ten-view paused sweep inspected 1,200 decoded UHD frames and reported zero packet loss. It flagged two adjacent frames at the redwood overview. Inspection showed variation on a small worker silhouette and a thin floor joint. The update clears each moving instance's previous transform once on pause and clears the old velocity of a reassigned badge. The static mesh checker separately tests close parallel faces. Compressed video alone cannot distinguish every temporal edge from geometry overlap.

The [0.4.2 repeat](../Out/Showcase/Checks/TemporalCapture042.json) recorded 1,959 frames across the redwood overview, the elevated path and the glass fabrication bay. The last 120 stable frames before a 12-frame tail in each shot were compared at full resolution. Neither the difference between adjacent frames nor the deviation from neighboring frames flagged an unusual frame in these 360 samples. The test uses an eight-level channel threshold and a robust frame-mean test based on median absolute deviation. Small temporal differences remain. No packet loss was reported in these three captures.

## Reproducible media checks

The release review uses the shipped renderer and a separate temporary station. A marked rehearsal profile is validated against its 24 synthetic session keys before the recording tools send any commands. The private test port is distinct from the user station. No desktop video, image backdrop or game replay is fed into the renderer.

Use `Tools/movie_check.py <receiver.mkv> <scored.mp4>` alongside the original receiver report. The verifier checks UHD dimensions, ordered frame counts, random-access markers, exact compressed picture bytes, presentation and decoding times, and the 48 kHz stereo score's duration. A complete decode pass is checked separately. Verification of a recording does not imply a perfectly even frame cadence.

The game itself produces music on demand in the local player. For the scored shots, `node Tools/score.mjs <new.wav> <seconds> <seed> <report.json>` schedules the same instruments on an offline audio clock. It consumes only bounded fields from the synthetic recording report. No audio device opens. The score for the tour was checked at the transition into the rainy circuit and at the harbor. Complete video and audio decode passed after muxing.

## Test boundaries

The Windows game was started repeatedly offscreen. Two independent methods checked the actual streamed output. The Python receiver collected H.264 frames and performance counters. A Node WebRTC receiver ran the served player scripts in a simulated DOM and verified player actions against the renderer's responses. This second receiver negotiated VP9. It decoded all 594 delivered frames in the isolated 37-step installation test. The stream budget for this software path is 30 fps. When the test window was unfocused, the game rendered at a median of 60 fps and that receiver delivered 29.8 fps. When hidden, it delivered 12.1 fps.

The [36-step repeat on the installed 0.4.2 QA station](../Out/Showcase/Checks/UIFinal42.json) decoded all 535 VP9 frames. It exercised the German entry screen, roster, seat and monitor views, reversible HTML and OBJ handoffs, print views, travel, visibility and return to the title. With the window unfocused it measured 55 fps at the renderer and 22.4 fps in the software receiver. Both reported 12 fps when hidden. The higher H.264 throughputs elsewhere in this report should not be assumed for this path.

The installed Windows desktop showed the tree button beside the workspace title. A Computer Use click on that button coincided with the installed station launching its 4K renderer. The user ended Computer Use before a complete in-window playback check. The desktop's final player layout and color fidelity on an external monitor remain unverified. Component tests, the served application bundle, routes and the local host's save and start functions provide separate integration checks. There is no public marketplace listing. The Windows host can retrieve the verified setup from a separately staged offline package without an existing station.

For the bounded semantic HTML preview, supported static meshes, privacy controls and input limits, see the [operator guide](../GUIDE.md).
