# Factory

Factory is a playable 3D mission-control destination inside the Dodaios desktop
app. Coding threads are manufactured as real workpieces inside a bright,
metric-grid **Precision Gigafactory** hall where articulated robot teams
collaborate from the first streamed token to the delivered result.

Open it with the quick switcher or by voice ("open the factory"). The section opens
on Fjord Works (`components/alpine/`), a landscape that a separate local Unreal renderer
streams; its **Orders** button leads to the hall described here
([run the renderer](../unreal/FjordWorks/Tools/Run-FjordWorks.md)).

## The Production Chain (8 Real Stages)

Every active coding thread is assigned to a parallel production bay (`Bay 01` –
`Bay 03`) and flows West → East through eight CAD-aligned stations on a 1 m
metric snap-grid:

| Stage | Station | Real Evidence Driving It |
|---|---|---|
| 01 | **Repository Archive** | Inspection tool calls (`Read`, `Grep`, `Glob`, `view_file`) dispatch a quad-ducted **Repo Scout Drone** to the illuminated archive rack to fetch the referenced file cassette. |
| 02 | **Order Intake Console** | `turn_started`, `reasoning_delta`, and live order metadata illuminate the bay's diegetic telemetry screen while the **Lead Architect Robot** (wearing the coding agent's real 3D emblem from `mascotSpecs.ts`) oversees the line. |
| 03 | **CNC Laser Token Printer** | Live `text_delta` streams and editing diffs (`Edit`, `Write`, `replace_file_content`, `apply_patch`, etc.) drive a 3-axis CNC laser carriage that physically etches real words and diff lines onto 3D **Token Slabs** (`+` emerald, `-` crimson, live token cyan, file amber). |
| 04 | **6-Axis IK Robotic Assembly** | Slabs ride a zero-overlap backpressure conveyor (`sim/beltSolver.ts`) to an optical pick sensor, where a 6-axis articulated robot arm solves exact analytical Inverse Kinematics (`sim/ik.ts`), grips each slab, and welds it with physics-simulated sparks onto a **File PCB Chassis**. |
| 05 | **Compiler & Build Reactor** | Assembled File Chassis travel into the cylindrical fusion reactor to compile into a framed build core. |
| 06 | **QA Laser Inspection & Rework** | Verification runs (`test`, `types`, `lint`, `build`, `gate`) sweep a vertical laser curtain and update the 5-channel LED board. A failed check activates a mechanical **Rework Return Loop** that routes the chassis back to Assembly. |
| 07 | **Human Approval Gate** | Open `question_required`, `approval_required`, or `plan_ready` cards lower the striped safety barrier and summon the Lead Architect Robot with an amber beacon until answered on site or via the Handheld. |
| 08 | **East Showcase Atrium** | Delivered products are transferred across the yielding **Autonomous AGV Boulevard** (AGVs brake cleanly if the player steps in front of them) and lifted by the full-span **Overhead Bridge Crane** onto an illuminated glass Showcase Pedestal showing real generated images, 3D models, pages, or code diffs. |

When any coding agent spawns a sub-agent (`subagent_started`), one of four
glass-fronted **North-Wall Sub-Agent Docking Bays** slides open and deploys a
specialist robot to assist the parent line until `subagent_finished`.

## Real-Time WebSocket Stream & Runner Parity

`WS /api/agent-chat/factory/stream` (`dodaios/ui/web/agent_chat_routes/factory_stream.py`)
multiplexes live events (`text_delta`, `reasoning_delta`, `usage_delta`,
`tool_call`, `tool_result`, `subagent_*`, `approval_*`, `question_*`,
`turn_*`) from `AgentChatService.add_event_listener` across **all supported CLI
runners and ACP runtimes** alongside authoritative order snapshots from
`GET /api/agent-chat/factory/orders`. When WebSockets are unavailable, the
frontend falls back cleanly to HTTP polling.

## Controls & Camera Modes

| Key / Control | Action |
|---|---|
| `W A S D`, `Shift`, `Space` | Walk, run, and jump as the articulated Factory Director with exact capsule-vs-AABB collision sliding (`physics/collisionWorld.ts`). |
| Mouse drag / Arrow keys | Look around (walk) or orbit/pan (overview). |
| Mouse wheel | Smoothly zoom between third-person and first-person (walk), or zoom overview. |
| `V` | Cycle camera modes: **Catwalk (Walk)** → **Overview (Tactical Drone)** → **Follow Piece** → **Sky-Rail Tour**. |
| `P` | Pause or resume the simulation clock; HUD buttons switch `0.25x`, `1x`, `2x`. |
| `M` | Toggle spatial industrial soundscape. |
| `Tab` | Open or close the **Works Handheld** (orders, questions, new order dispatch, graphics settings). |
| Click 3D machine / slab / gate | Inspect order diffs, open delivered artifacts in `BenchViewer`, or answer open prompts. |

## Architecture & Anti-Clipping Guarantees

- **Pure renderer-agnostic simulation (`components/factory/sim/`):** Fixed-step
  60 Hz state machine (`factorySim.ts`), zero-overlap belt solver
  (`beltSolver.ts`), analytical 6-axis IK (`ik.ts`), and metric CAD single
  source of truth (`hallLayout.ts`).
- **Exact solid 3D physics (`components/factory/physics/collisionWorld.ts`):**
  Every wall, pilaster, dock, machine, conveyor, robot pedestal, and moving AGV
  registers a solid collider. Third-person camera rays clip cleanly against
  solids. Automated unit tests (`sim/factorySim.test.ts`) fail CI on any static
  collider overlap, blocked aisle, IK reach error, or conveyor item collision.
- **Real-time PBR & Shadows (`components/factory/render/`):** Multi-channel
  tileable Albedo + Sobel Normal + Roughness maps (`pbrMaterials.ts`), HDR
  architectural PMREM studio lighting (`studioEnv.ts`), calibrated
  `PCFSoftShadowMap` shadows (`2048` on High, `1024` on Balanced), GTAO ambient
  occlusion on High, selective ACES bloom, and physics-bouncing sparks.

## Sample Mode & Fallbacks

Append `?factoryFixture=1` to run a zero-cost deterministic replay with live
token streaming, file reads, sub-agent deployment, and QA checks. Without
WebGL, the section renders its accessible fallback while the Handheld remains
fully operational. Backend routes require no display or audio and work cleanly
on headless servers across Windows, macOS, and Linux.
