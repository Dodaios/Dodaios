# Continuous voice

GPT-Live is an experimental voice path with a separately selected Responses
thinking model. Both use the same OpenAI credential. Voice duration and backend
tokens are accounted for separately. The application does not enable cloud
recording (`store: false`).

## Settings and migration

Select the voice, thinking model, reasoning effort and web search in API Keys.
Saving creates a pre-migration configuration backup and applies to the next
call. A model is never chosen or upgraded automatically. Gemini/Vertex and local
realtime remain available. Provider-specific function schemas are translated at
the adapter boundary.

Text chat and background work follow the active Agents selection. The OpenAI
voice thinking model is also used for voice-triggered computer control without
another model key. Connected services retain their own credentials.

Voice setup is a single provider panel with a shared credential, conversation
settings and thinking/tool settings. Inspecting a provider does not activate it;
the Live profile saves its provider and model together. The separate Tool Model
tab and inline computer-control model pickers are removed. Saving only refreshes
the affected voice queries and preserves a draft when a key becomes available.

## Execution and media

The `dodaios/live` package separates the provider connection, transcript stream,
tool receipts and execution. GPT-Live uses WebRTC media plus a server-side
control connection, or a primary WebSocket for server audio integrations.
Browser/WebView capture owns echo cancellation; the voice engine does not mute
the microphone merely because it is speaking.

A call started on purpose (the call button, the call shortcut, the bar) plays
a short local ringback while it connects; a wake-word call does not. The sound
is `dodaios/assets/audio/outgoing-ringback.wav` (48 kHz mono). It starts after
250 ms, repeats with a 0.9 s pause, and stops when the provider connection is
up, on an error or on a hang-up. It follows the Sound effects switch, the
speaker mute, the microphone mute and the voice volume. The ring never reaches
the provider: on the native path the microphone chunks captured while it
sounded are dropped (`RealtimeSessionRunner._contains_ringback`), and in the
WebView the microphone gain is closed for each ring
(`lib/outgoingRingback.ts`).

Tool execution remains behind the supervisor gateway and ToolExecutor. The
Responses adapter retains complete function calls, sends all required outputs
and explicitly continues the response. Discovery keeps tools reachable beyond
the initial declaration set. Screenshots enter a vision-capable backend as
images, with existing privacy settings enforced at capture.

Operation receipts prevent the same call ID from executing twice. Uncertain
results are not retried automatically. Confirmations belong to the application,
and already-started work can finish after speech closes. Subscription tasks use
the same gateway with a scoped tool grant; unsupported isolation is reported
instead of silently using another account.

### Gemini tool schema restrictions

Gemini accepts `enum` only on `type: "string"` nodes with string members.
Passing an integer or numeric enum (such as the clip tool's `fps` values
`24, 30, 60`) fails the entire `GenerateContentConfig`, and stringifying
members on a numeric type is rejected by the API (`enum: only allowed for
STRING type`). Both `dodaios/plugins/brain/gemini.py` (`_sanitize_for_gemini`
and `_gemini_enum`) and `dodaios/plugins/realtime/gemini_live.py`
(`_sanitize_schema_for_gemini` and `_string_only_enum`) rewrite tool parameter
schemas at the adapter boundary:

- String enums retain `enum` with stringified members.
- Non-string enums (integer, number, boolean) keep their JSON type and move the
  allowed values into `description` (`One of: ...`) so the model still sees
  them while the tool receives the expected typed value.
- An untyped enum infers its type from its members in the brain adapter (or
  defaults to `string` in the Live adapter), and a `null` member becomes
  `nullable: true`.

An explicit task cancellation invalidates queued calls and pending approvals.
The next user request gets a new cancellation token, while interrupted work
retains its cancelled token. Scheduled turns keep their starting agent selection
through settings changes, including nested computer-control calls.

Transcripts keep their original fragments and timestamps. The legacy archive
stores one compatibility group at close, not a fabricated provider turn boundary.
Voice duration updates are cumulative snapshots. Backend completion, generated
speech and actual playback are separate states.

A call belongs to one chat: the chat the page bound, else the lead's
conversation. Its spoken turns are filed there as context for the next typed
turn, marked with the call id (`voice_transcript`), and are not drawn as
messages. When the call ends, `dodaios/agent_chat/voice_mirror.py` posts one
recap card (a `call_recap` notice written by `agent_chat/call_recap.py`): what
the caller wanted and what came of it, in the language most of the call was
held in, at most 700 characters. If no model can write it, the card shows the
first and the last line of the call. The card opens the full transcript in a
window of its own (`view=call-transcript`). A message the assistant sends on
purpose with `show_on_screen` appears in that chat as a `call_message`
notice, and a coding agent's report that was ordered in the call and not
spoken before the hang-up is posted there too (`core/call_reports.py`).

### Diagnosing gaps during speech

Subscription and API-key calls play source-timed PCM through the WebView.
A blocked assistant caption write used to hold up the next audio packet.
The receive loop now forwards PCM and playback clears while the caption
worker persists and publishes earlier text. The worker keeps up to 32
captions queued before applying backpressure. Each desktop call also owns
its playback slot even when two windows share a conversation ID.

For consecutive packets with adjacent source timestamps, the backend logs
`Live audio arrival gap` when the arrival interval exceeds the previous
packet's duration by at least 750 ms. The durations show time spent awaiting
transport reads and time spent handling events locally. A long read can
include provider, network and event-loop scheduling delays. These timings
measure delivery to the application. Confirming a pause at the speaker
requires a playout measurement. The diagnostic records only durations.

During a GPT Live call, say **“Mark this spot”** or **“Markier die Stelle”** when
you hear a gap or two voices at once. The app writes one JSON file under
`diagnostics/live-marks/` in its data directory. Each call keeps the preceding
15 seconds of observations, up to 1,024 entries per stream. The marker freezes
the wire window immediately. The WebView snapshots its own window when it
receives the request. Disk I/O runs separately from playback.

| Timing field (milliseconds) | What it measures |
|---|---|
| `wire_gap` | Longest interval between backend packet arrivals beyond the preceding packet's PCM duration. It can include a natural conversational pause. |
| `max_playout_delay` | Longest delay from a packet reaching the WebView to its first rendered samples on the estimated device clock. |
| `playout_overlap` | Longest intersection between two observed playback intervals, including browser speech synthesis. |

For a closer look, each wire row contains arrival time and PCM duration.
The device's arrival rows contain packet number, arrival time and duration.
Its playback rows contain packet number, start and end. Packet zero denotes
browser speech synthesis. Times are offsets from each surface's marker.
A missing measurement is `null`. If the WebView disconnects, the wire
window is still saved. These records contain only timing metadata. Voices
already mixed in one audio packet and sound from other apps are outside
the renderer's observations.

Playback clears (`flush` or output mute changes) cancel queued audio and
captions, but already-rendered timing observations stay in the marker window —
including late worklet reports that arrive after a generation bump. The marker
capture lives in `dodaios/live/playback_marker.py` on the backend and
`dodaios/ui/web/frontend/src/lib/livePlaybackMarker.ts`, `pcm-worklet.ts`,
`realtimeAudio.ts`, and `browserSpeechFallback.ts` in the WebView.

## Gemini Live defaults and access modes

Gemini Live (`gemini-live`) defaults to `gemini-4-live` (`_MODEL` in
`dodaios/plugins/realtime/gemini_live.py`). Its curated catalog in
`dodaios/brain/model_catalog.py` (`REALTIME_MODELS["gemini-live"]`) lists only
the two flagship Live models — `gemini-4-live` (default) and `gemini-3.8-live`
— omitting legacy 3.1/2.5/2.0 previews and translation-only variants.

Under **API Keys & Providers → Live calls** (which the call-window settings
buttons open directly), `GeminiLiveAccess.tsx`
(`dodaios/ui/web/frontend/src/views/apikeys/GeminiLiveAccess.tsx`) groups both
access modes on the Gemini Live card:

- **Access mode persistence and discovery.** `GET /api/voice/gemini/access`
  reports `{mode, installed}` (`"api_key"` or `"subscription"`). A backend
  that predates the route answers 404, for example when a rebuilt frontend is
  served before the app restarted. The card then treats the mode as API key,
  sends the switch without `gemini_access`, and offers a restart instead of
  the subscription choice. Saving calls `POST /api/realtime/switch` with
  `gemini_access`. In API-key mode the route checks the saved credential as
  for every realtime provider and answers 409 without one. In subscription
  mode it asks the official client for the plan
  (`dodaios/ui/web/realtime_switch_access.py`) and returns the answer as
  `access_status`; the choice is saved whatever the answer is, and the card
  shows the reason. A subscription switch from another computer is refused
  with 403 `local_only`, and `gemini_access` with another provider with 400.
  The route writes `[google].live_access` (default `api_key`) together with
  `[brain.realtime].provider = "gemini-live"` through
  `dodaios/core/google_access.py::set_google_live_access`.
- **API key mode (`api_key`).** Calls run on `dodaios/plugins/realtime/gemini_live.py`
  using the saved Gemini API key, with model/voice selection and the provider
  test control shown directly on the card.
- **Personal Google AI subscription mode (`subscription`).**
  `RealtimeSessionRunner.run` hands the call to
  `dodaios/speech/google_subscription_call.py::run_subscription_call`, which
  drives the sandboxed official `agy` client through
  `dodaios/live/antigravity_handoff.py::run_voice_client`. The client owns the
  microphone and the speaker, and the wake stream is released before the
  hand-over. The model list above applies to API-key mode; here the client
  chooses the model and the call reports `Gemini Live`. Mute, hold and speaker
  volume are passed on to the client.
  - **No other provider takes the call.** While this mode is selected,
    `dodaios/realtime/factory.py` offers no realtime provider: there is no
    fallback to an API key, no browser-held call over `/ws/audio` and no phone
    call. `POST /api/voice/call` from another computer answers 403
    `google-voice-local-only`. A refusal (`missing_cli`, `update_cli`,
    `plan_required`, `quota_exhausted`, `audio_unavailable` and the like) is
    reported as the start error with its `google_voice.*` sentence.
  - **Tools.** Dodaios tools reach the client over a loopback MCP server
    (`dodaios/core/loopback_mcp.py`, `dodaios/speech/google_voice_tools.py`)
    for this call only. Here `toolPermission` is `request-review`: the
    read-only tools and `get_call_context` are allowed without a prompt, and
    the client's own `command(*)` and `write_file(*)` are denied. The
    computer-use vehicles are not offered. An action that needs approval asks
    in the Dodaios window (`interactive_approval_ref`), never by a spoken yes.
  - **Test.** The provider test checks the plan only
    (`_test_google_subscription` in `dodaios/brain/provider_test.py`). It
    opens no voice and makes no API-key probe.
- **Direct handoff route.** `WS /api/voice/antigravity/call`
  (`dodaios/ui/web/voice_call_routes.py` →
  `dodaios/ui/web/antigravity_voice.py::antigravity_voice_call`) still exists,
  without Dodaios tools and with the stricter settings below. No page opens it
  since the handoff card was removed;
  `tests/unit/ui_web/test_antigravity_voice_routes.py` covers it.
  - **Local and single-call only.** The WebSocket route requires valid UI
    credentials and closes with `4401` without them, refuses non-loopback
    requests (`local_only`), and allows one active handoff at a time via
    `app.state.antigravity_voice_lock` (`busy`).
  - **Sandboxed official client without API/Cloud billing.** The backend
    locates `agy` (`agy.exe` / `agy` on `PATH`, `%LOCALAPPDATA%\agy\bin`, or
    `~/.local/bin`) and spawns it in an isolated temporary workspace with
    `--sandbox`, an OS-only environment (`_client_env()`, stripping provider
    keys, Cloud project selectors, and alternate endpoints while keeping
    optional loopback `ANTIGRAVITY_MIC`), and a generated
    `session-settings.json` (`useG1Credits: false`, `modelProvider: ""`,
    `agentMode: "plan"`, `toolPermission: "strict"`,
    `allowNonWorkspaceAccess: false`).
  - **Entitlement gate and lifetime.** Voice (`/voice live`) starts only after
    the client's `statusLine` snapshot reports an eligible personal plan
    (`Plus`, `Pro`, or `Ultra`) with remaining `gemini-weekly` and `gemini-5h`
    quota; snapshot files are deleted before opening the microphone. Audio
    stays in the official client, and closing the tab or WebSocket tears down
    the PTY child process.

## WebRTC wire limits

SDP offers and answers retain their terminal CRLF through browser and server
validation. Trimming an otherwise valid offer was reproduced as HTTP 400 from
Live, while the unchanged offer was accepted.

The initial tool declarations have both a count and a 24 KB JSON budget. A count
limit alone allowed large imported schemas to overflow a 64 KiB RTC data-channel
message before `session.started`. Discovery returns pages with `next_offset`;
the full catalog remains reachable through discovery and `call_tool`.

## What a call knows at its start

A call continues the lead's one conversation. It starts with the conversation
summary and the newest messages, typed and spoken, however the call was started:
button, wake word, hotkey or bar. A chat the page has opened comes before the
lead's conversation, and a phone call starts from its own brief instead.

`live/recovery.py` quotes this history as one item. The provider accepts at most
128 messages and 8,192 tokens, so the budget stays below that. The newest
messages win, one long message takes at most a quarter, and the summary keeps
its own share. A transport passes the item on whole. The subscription route once
kept only its first 800 characters, which left a call with the oldest lines
only. That route also accepts `instructions` without following them, so the same
text goes out as the first start message with the `developer` role. The brief
and the history share the limit (`core/live_limits.py`). The reasoning model
that carries out actions receives more history. Older parts are found with `memory-search`. The log line "Live call starts with N
earlier messages" gives the amount, never the words.

Memory follows the call. A native session sends the standing memory (the
remember rule and the learned notes) when it opens and again after a
reconnect. When the person has spoken, it looks up the memories that match
what they said (`recall_memory` in `live/identity.py`) and updates the
session's instructions when the memory text changed. The subscription route
adds the same matching memories to the instructions of the model that carries
out an action; an event of the app itself looks nothing up. The lookup is
local and has 150 ms; past that the reply starts without it, and the log says
so.

Live sessions keep replies in the speaker's language (`dodaios/live/session.py`,
`dodaios/live/subscription.py`, `dodaios/live/native.py`): finalized user
captions carry the conversation language across progress cues, tool rounds, and
spoken reports, explicit language choices are preserved, and a mismatched
delegated answer is translated once without granting tools or repeating work.

## Start failures

A call that cannot start names its cause. The classifier is
`dodaios/live/start_failure.py`. It returns only fixed, authored sentences:
the plan does not offer voice, the login expired, the allowance is exhausted,
the API key was rejected or has no credit, the network was unreachable, or
Dodaios tools are still starting. A provider body, a credential or a URL never
reaches the surface. An unknown failure keeps the generic line.

The page names failures on the device the same way: no microphone, a busy
microphone, a refused permission, a blocked audio connection (firewall or VPN)
and a start timeout each have their own sentence.

Signing in proves a login, not voice access. A call start records what it
learned about the account in `live_subscription_voice.json` in the data
directory. The settings page then shows "verified", "unverified" or
"unavailable" with the reason, and does not show "Saved & active" for an
account the voice route refused. The record explains and never gates: every
call still asks the server, and a new login or a changed plan makes an old
record stop matching.

Voice calls run only on realtime providers; the former `[voice] mode` and
`[voice] profile` keys are retired. Boot removes them from an older config. A
config that held the old ChatGPT-plan voice profile (`codex-subscription-voice`)
moves to GPT-Live on the ChatGPT subscription (`openai-live-subscription`),
with the same login and no API key, unless a GPT-Live setup was already
saved; that setup stays as it is. Every other config keeps its realtime
provider, or gets the first ready one.

A call whose connection is lost and whose two replacement sessions failed ends
with an error. Before, it stayed "connecting" and held the microphone until a
manual hang-up.

The page asks translators to leave it alone (`translate="no"`), and
`lib/domMutationGuard.ts` keeps React alive when a translator or extension
rewrites nodes anyway. A translated page used to crash with
"Failed to execute 'insertBefore' on 'Node'".

## Qualification

Synthetic live API probes have exercised tool execution, response continuation
and spoken results on OpenAI and Gemini. Contract tests run on Windows and in a
headless Python 3.11 Linux container. A fresh base wheel installation on
`python:3.11-slim` boots a healthy API without PortAudio. An isolated OpenAI
synthetic probe using exactly one credential also passes there, including a
forced reconnect and exactly one tool execution. These checks do not establish
native audio parity or release readiness. Native-device audio, fresh desktop
installations, long-session recovery and comparative latency still require qualification.

Safe transport failures reconnect with jitter and a shared connection budget.
Recovery restores bounded conversation history and completed tool receipts;
it never replays buffered microphone audio. New actions wait for fresh user
input. Pending approvals, running actions or uncertain outcomes prevent automatic
reconnection. Missing final usage remains marked unconfirmed across reconnects.

Synthetic OpenAI and Gemini probes have recovered from forced connection loss,
spoken the previous verified result and kept the tool execution count at one.
These probes do not replace long-call or native-device qualification.

Run `python scripts/verify_gpt_live.py --run-live` for the opt-in OpenAI synthetic
probe. The test uses configured credentials and incurs normal API usage; it
captures neither microphone nor screen data. Gemini is selectable with
`--provider gemini --model gemini-4-live`.
Add `--reconnect` to verify recovery after a forced connection loss.

The architecture decision and remaining acceptance requirements are recorded in
[ADR-0036](adr/0036-continuous-voice-and-agent-selection.md).

The settings form has been inspected in light and dark themes. Its provider
test uses the continuous session contract and waits for `session.started`;
browser-owned media no longer waits for the legacy desktop offer broker.
The separate Live profile owns model and voice selection without duplicate
legacy pickers on the provider card.

A synthetic check through the running application's authenticated `/ws/audio`
route now establishes WebRTC, receives `session.started`, completes the real
read-only `describe-app-settings` tool through the gateway and receives spoken
confirmation as non-silent RTP audio. It captures no microphone or screen data.
The transport checks do not replace physical device and acoustic-echo tests.

References: [OpenAI architecture](https://developers.openai.com/api/docs/guides/live),
[delegation](https://developers.openai.com/api/docs/guides/live-delegation),
[migration](https://developers.openai.com/api/docs/guides/live-migration), and
[Gemini tools](https://ai.google.dev/gemini-api/docs/live-api/tools).
