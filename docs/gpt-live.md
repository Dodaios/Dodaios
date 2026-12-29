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
messages. While the call runs, the call window above the composer
(`components/home/CallWindow.tsx`) shows the conversation of that call and
nothing from before it: what was said by whom and, between the sentences, the
assistant's thinking and its tool calls. The window keeps its size; older
lines leave through its top edge and scrolling brings them back. Its rim says
what the call is doing (`components/home/CallRim.tsx`): while the call
listens, a line that grows from the middle of the top edge down both sides
with the loudness of the person's voice; a light running round the window
while the assistant works; a glow that follows the assistant's voice while it
answers; a red line while it is the person's turn and the microphone is off;
a grey running light while the call connects. When the call ends,
`dodaios/agent_chat/voice_mirror.py` posts one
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
  `dodaios/live/antigravity_handoff.py::run_voice_client`. The app records and
  plays the call on its own devices and serves both to the client
  (`dodaios/speech/google_call_audio.py`, see "How a subscription call runs");
  the wake stream is released before the hand-over. The model list above
  applies to API-key mode; here the client chooses the model and the call
  reports `Gemini Live`. Mute, hold and speaker volume work on the app's own
  devices, as in every other call.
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
    keys, Cloud project selectors, and alternate endpoints; `ANTIGRAVITY_MIC`
    is passed on only as a loopback address), and a generated
    `session-settings.json` (`useG1Credits: false`, `modelProvider: ""`,
    `agentMode: "plan"`, `toolPermission: "strict"`,
    `allowNonWorkspaceAccess: false`). A regular call sets `agentMode: ""`
    and `toolPermission: "request-review"` instead, through
    `GoogleVoiceTools.configure` (see below).
  - **Entitlement gate and lifetime.** Voice (`/voice live`) starts only after
    the client's `statusLine` snapshot reports an eligible personal plan
    (`Plus`, `Pro`, or `Ultra`) with remaining `gemini-weekly` and `gemini-5h`
    quota; snapshot files are deleted before opening the microphone. On this
    route the audio stays in the official client, and closing the tab or
    WebSocket tears down the PTY child process.

### How a subscription call runs

The client has two models. Its **voice** (the live model, chosen by Google)
answers small talk within a second or two. Anything that needs a tool goes to
its **thinking model**, which reads the workspace's `AGENTS.md` and reaches
Dodaios through the client's own tool `call_mcp_tool`. A tool request takes
about 8 to 15 seconds end to end, most of it inside the client; the voice says
a short filler sentence first. A call is built around these facts, all
measured against the real client:

- **The call opens when the client listens, not when it says so.** The client
  prints `Started voice chat` about four seconds before it hears anything. The
  call stays on "connecting" until the client's status row
  (`● Live 00:07 · listening · f6 mute · esc hang up`) leaves `starting` and
  the client is not speaking. Only then does Dodaios report `LISTENING` and
  play the listening cue. A call reported open earlier lost the person's first
  words.
  What the client speaks at that point is the answer to the opening message
  (the greeting, see below). Two rules in `_line_opens` follow from it. Where
  the person may talk over the voice and the app carries it, nobody hears the
  greeting and the person can speak over it, so the call opens as soon as its
  pieces arrive (`_VOICE_FLOWS`) and shows `listening` while the rest is read
  (`_Screen.unheard`): 9 seconds to connect instead of 12.4, measured in the
  Dev app with the same settings. And a call that sent an opening waits
  `_GREETING_START` for a greeting that has not started yet: the voice begins
  about one second after the voice chat is up, and a call opened at once got
  the greeting into the open line.
- **A client is ready before anybody calls** (`speech/google_call_standby.py`).
  Starting the client, signing in and answering the opening took nine to ten
  seconds of every call. One client is started ahead (`VoiceClient.prepare`):
  20 seconds after the voice pipeline runs, after every call, and again when
  what it was told no longer holds (another language, other call options; a
  look every five minutes) or after six hours. The next call takes it over and
  only starts its voice: the call shows itself open about a quarter of a
  second after it was asked for (`early`), and what the person says until the
  client hears (three to four seconds later) is kept and handed on four times
  faster than it was said (`CallAudio.keep_words`); the real client understood
  it whole and answered in full. A call that comes while the next client is
  being made takes it over once its opening is sent and starts its voice like
  a fresh client. A client that does not start its voice within
  `_READY_START` gives way to a fresh one (`stale`). The client's tools are
  held open in a task of their own (the tool server's task group must be left
  in the task that entered it). Its folder is noted in
  `data/google-call-ready.json`; the next start removes what an app ended hard
  left behind (`forget_left_behind`). Costs: one answer of the thinking model
  per client made ready, the same one every call needs anyway, plus one per
  app start that is not followed by a call.
- **A fresh client is connected with the ringback.** Without a client held
  ready the call still takes about ten seconds; the outgoing ringback plays
  meanwhile, and stops (awaited, or the listening cue right after it was
  skipped) when the call opens.
- **What is played says when the call speaks.** With the app's own speaker the
  first played piece of an answer sets `JARVIS_SPEAKING` and the end of its
  playback sets `LISTENING` (`CallAudio.turn`); the client's row only says
  when the thinking model works. The row says speaking and listening half a
  second early or late, and the Dodaios Bar flickered between its looks. The
  person's level on the Bar comes only from what reaches the client
  (`mic_level.feed_as` under the call's own claim): the call's own voice in the
  microphone moved the person's bars.
- **Captions come from the client's screen** (`speech/google_call_captions.py`).
  The client gives its record only when its voice chat stops, but it draws the
  person's words in its status row (`You: …`), their understood line
  (`> …`), and the answer as it is generated, ahead of the voice
  (`_Screen.exchange`). These are published as `VoiceTranscriptUpdated`, one
  segment per side and turn. When the call is over the client's record
  replaces them (`CallCaptions.settle`), and the reopened chat leaves out
  filed turns whose words the captions already show.
- **The state is read from the drawn screen.** The client repaints only the
  cells that changed, so a single chunk rarely holds the status row. `_Screen`
  feeds a terminal emulator and reads the row from it; the middle part of the
  row is the state (`listening`, `thinking`, `speaking`) or `You: ...` while
  the person talks. A moving spinner counts as thinking.
  The row is not always true. In one call it stayed on `speaking` for 100
  seconds after the last answer, and the person waited for an assistant that
  had long finished. When the app carries the voice it knows better: a row
  that says `speaking` three seconds after the last piece of voice arrived
  (`ClientAudio.voice_quiet_for`, `_SILENT_SPEAKING`) is reported as
  `listening`, with a log line.
- **The app records and plays, the client only talks to Google.** Left
  alone, the client records from the computer's default input and plays on
  its default output. On one Mac with a headset in the jack, Google then saw
  speech start and end in every call and never returned one sentence, while
  the same microphone worked for dictation and for every other call. Nothing
  in the client chooses another input. So `CallAudio`
  (`dodaios/speech/google_call_audio.py`) opens the microphone the person
  chose in this app and plays on the app's own speaker, and `ClientAudio`
  (`dodaios/live/client_audio.py`) serves both to the client over its
  microphone-server protocol, the one its own `mic-serve` command speaks:
  - The address goes to the client as `ANTIGRAVITY_MIC=127.0.0.1:<port>`. It
    dials twice. The connection that says nothing reads the microphone: 16 kHz,
    16 bit, mono, no framing. The other one says
    `JETSKI-AUDIO/1 speaker rate=24000`, waits for `JETSKI-AUDIO/1 OK` and
    sends its voice in frames of one kind byte, a little-endian length and the
    payload. `A` is audio; `C` means "drop what has not been played", sent
    when the person talks over the answer.
  - The client sends its voice about half a second ahead of the clock and
    nothing at the end of an answer, so a pause of 0.6 s in the frames ends
    the answer.
  - The address is on this computer only, and a connection is accepted only
    from the client's own process tree (`_holds_connection`), because whoever
    connects gets the microphone.
  - The call takes a capture of its own (`_session_input_source(None)`). The
    stream the wake word listened on is released for a subscription call and
    never filled; a call that read it would hear nothing.
  - With interruptions off, the microphone is held back while the answer
    plays and for a moment after it (`_hears_itself`): the client reopens its
    ear before the speaker has finished, so the end of each answer would
    come back as the person's next words. With interruptions on, everything
    is passed on.
  - Mute, dictation hold, speaker mute and volume work on the app's own
    devices; nothing is typed into the client for them. The client plays at
    full scale (`voice.volume` 100 as a session-only setting) and the app's
    speaker applies the volume.
  - One log line per call tells a deaf microphone from words Google did not
    understand: `Google call: 27 s of microphone handed to the client (loudest
    sample 3286 of 32767), 5 s of its voice played, 2 s of greeting not
    played`.
  - A side the client closes is named in the log (`Call audio: the client
    closed its microphone connection`): at the end of a call that is the
    hang-up, in the middle of one it is why the call went quiet.
  - A client that does not dial the address keeps its own devices
    (`CallAudio.release`, logged as `audio through the client's own devices`);
    the next fact then applies. A microphone that ends during the call ends
    the call with `audio_unavailable`.
- **The voice only knows the conversation.** `GoogleVoiceTools.opening()` is
  pasted as the first message: the assistant's name, the language and the
  person's own rules. Without it the voice introduced itself under the
  client's name, in English. The language is decided before anybody has
  spoken (`_opening_language`): a reply language the person chose is a fixed
  rule; otherwise their conversation so far decides, first the one running in
  this app, then their own sentences in the chat the call continues
  (`VoiceMixin.voice_chat_language`), and the voice is told to change when
  the person clearly speaks another language. When nothing is known, the
  voice greets in the default language and is told to follow the person. A
  German speaker whose app had just restarted was greeted in English before
  this, and the voice was told that English is their language.
  Two more sentences go in with it. One tells the voice to answer small talk,
  everyday questions and whatever it knows by itself at once, and to pass a
  request on only when it needs the person's own data, accounts, devices or a
  tool: with only its name and language it handed "what is two plus two" to
  the thinking model, announced a look-up and took six seconds and more, and
  after such a hand-over it sometimes said its sentence twice. The other names
  the person's time zone (`_clock`): the voice knows the time in UTC only and
  said "ten o'clock and one minute UTC" at 11:01 in Berlin. Only the zone is
  named. Told what the person's clock showed when the call began, the voice
  repeated that time minutes later and rounded it ("exactly twenty to one" at
  12:45); from the zone it works the time out to the minute.
  The opening is the only way in. A custom agent of the client (`--agent`)
  does not reach the voice (it introduced itself under the client's name), and
  a first message whose answer is cancelled is not part of what the voice
  knows. So the call waits for the thinking model's answer to the opening,
  usually 2 to 7 seconds and 16 in one measured call; that wait is most of the
  time a call needs to connect (9 to 14 seconds, seldom more).
- **What the voice says before the line is open is never played.** The voice
  reads the answer to the opening aloud when it arrives after voice is up, and
  says nothing when it arrives before: a spoken greeting in some calls and
  none in others. `CallAudio._play` drops those words, and their rest when the
  line opens in the middle of them, so every call starts with the listening
  cue. A client on its own devices can still be heard greeting.
- **The rule file fits what the client reads of it.** The client reads the
  first 24,000 bytes of a rule file and drops the rest without telling the
  model; only its own log says so (`AGENTS.md truncated by 19307 bytes`). With
  every tool of a real install the file was 43 KB: the thinking model never
  saw who it is, nor two fifths of the tools, needed 23 seconds for its first
  tool call and 38 to 40 for an answer. `_write_rules` therefore writes who
  the assistant is and the person's own rules first and gives the list of
  tools the room that is left: `tool_catalog` cuts every description to the
  longest length at which all tools still fit (54 characters for 122 tools),
  at a word, and counts tools that do not fit even by name. The same call
  then took 8 seconds to the tool and 12 to the answer. A log line names a
  shortened list, and a warning names rules that are longer than the limit by
  themselves.
- **Tools must not wait for an answer nobody can give.** The client asks about
  a tool in its own window, which is invisible in a call. Every declared
  Dodaios tool is therefore allowed at client level (shell commands and file
  writes stay denied), and the approval card of this app remains the gate for
  a tool that changes something (`RealtimeToolBridge._execute_tool`). The
  thinking model runs in the client's normal mode: plan mode drafted a plan
  instead of calling a tool.
- **The person's words reach the tool checks.** A `PreToolUse` hook in the
  call's workspace writes the client's note about each `call_mcp_tool` call to
  `tool-request.json`. `spoken_request()` takes the person's last words out of
  the voice's briefing in it, so the intent checks never read the briefing's
  own wording.
- **A client on its own devices starts at the app's volume.** This is the
  path of a client that did not take the app's audio. The client saves a
  typed `/voice volume` for every later conversation, so a call after one with
  the speaker off stayed silent. The start volume goes in as a session-only
  setting (`voice.volume`), which wins over the saved one. A change during the
  call still has to be typed, because the client does not read the session
  file again. Once the call has ended, `_restore_volume` types the value the
  person's own client had before (read from its
  `~/.gemini/antigravity-cli/settings.json`), so the client sounds the same
  when the person uses it on its own.

#### The end of a subscription call

Hanging up sends the client's own hang-up key (F7): the audio stops at once
and the client writes its record of the call. Three things follow from how the
client does that.

- **The call's text comes from the client's own record.** During a call the
  client shows the conversation only in its terminal (wrapped, repainted cell
  by cell, some lines twice). About two seconds after F7 it confirms the stop
  and writes both sides' lines, with their times, to
  `voice_chats/<conversation id>.json` in its own folder.
  `dodaios/live/client_record.py` reads that file and turns it into turns:
  each starts with the person's words, an announcement and the answer after
  it are one reply, a sentence the hang-up cut off is kept as far as it was
  spoken, and what the voice said before the person spoke belongs to no turn.
  `_file_turns` publishes them as `VoiceTurnStarted` and `VoiceTurnCompleted`
  at the client's times, with the tools the call ran in each turn
  (`GoogleVoiceTools.used`). The archive, the chat's history and the recap
  card then work as for every other live call. The captions shown during the
  call come from the client's screen (see "Captions come from the client's
  screen" above) and are replaced by this record.
- **The call is over for the person when they hang up.** The turns have to be
  published before `VoiceSessionEnded`: the recorder files nothing after it.
  So the call returns only when it has the record, at most 2.5 seconds later
  (`_RECORD_WAIT_S`; a call without a record ends without its text). The
  person does not wait for that: the call's surface goes and the disconnect
  earcon plays with the hang-up (`_sound_disconnect`), and the session's own
  earcon at its end is skipped once (`_disconnect_earcon_due`).
- **Nothing of a call stays in the person's client.** The call's folder is
  trusted through `trustedWorkspaces` in the session-only settings: answering
  the client's trust question made it save one dead folder per call in the
  person's own settings. The client is left with its own `/exit`, typed only
  once it had reached its prompt (anywhere else Enter would answer the
  question it shows), and after an Esc (`_to_prompt`): a question the client
  shows at that moment, such as a tool it wants to run, is dismissed and not
  answered with yes. A client whose terminal is simply closed leaves the
  marker of a running process behind. Then the call's conversation is removed
  with the client's own `conversations clean`, and what that command leaves
  (the working folder with clips of the person's voice, and the record) is
  deleted. The conversation is found through the client's map from folder to
  conversation (`cache/last_conversations.json`); the client writes the entry
  with the first typed message, or when it leaves, so the call looks again
  after `/exit`. Only an id found for the call's own folder is ever removed.

### Options for subscription calls

`GeminiSubscriptionOptions.tsx` shows them on the Gemini Live card when
**Subscription** is selected. They are saved in `[google]` through
`dodaios/core/google_access.py::set_call_options` and applied to the next call
only, as session settings of the client; the person's own settings in the
client stay untouched.

| Setting | Key | Effect |
|---|---|---|
| Voice | `live_voice` | One of the client's voices; empty keeps Google's default |
| Interruptions | `live_interruptions` | The person may talk over the answer (the client's full duplex); needs headphones |
| Speaking speed | `live_speed` | Playback speed, 0.5 to 3.0 |
| Thinking model | `live_thinking_model` | The model that thinks and uses tools; empty starts the quickest one (`FAST_THINKING_MODEL`) |
| Custom instructions | `live_instructions` | The person's rules, added to the first message and to `AGENTS.md` |

The live model itself cannot be chosen on a subscription: the client picks it.
The model picker with `gemini-4-live` belongs to API key mode.

- `GET /api/voice/gemini/options` returns the saved choices, the voices, the
  speed range and the default thinking model. `PUT` saves them and answers 400
  (`unknown-voice-or-model`) for a voice the client does not have or a model id
  that could not go on its command line.
- `GET /api/voice/gemini/models` lists the thinking models of the signed-in
  account. The list comes from the client's own `models` command
  (`dodaios/live/google_access.py::client_models`) and is kept for ten minutes.

To try a call without a microphone, start the app with `ANTIGRAVITY_MIC`
pointing at a loopback bridge that speaks the protocol above: the client then
takes its audio from there, and the app keeps its own devices out of the call
(`environment_bridge`). `tests/fakes/fake_call_audio.py` holds the client's
side of the protocol for tests.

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
