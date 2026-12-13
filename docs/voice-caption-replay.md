# Measuring live captions

## Follow the right microphone

A desktop Google subscription call leaves the generic realtime runner in
`RealtimeSessionRunner`. The app's capture source filters mute and echo.
`CallAudio` holds input during dictation, protects the listening cue and forwards
mono 16 kHz PCM through `ClientAudio` on loopback. The subscription client owns
recognition and endpointing. If it takes its own devices, the app releases its
microphone. Changing dictation models cannot tune this recognizer.

The terminal reader updates a screen mirror. The loop-side output callback
wakes `_follow` on a repaint. The timeout still handles quiet periods.
`GoogleCallHangup` receives the original transcript. `CallCaptions` joins
sliding windows, applies the local vocabulary to user captions and publishes
`VoiceTranscriptUpdated`. The home store accepts increasing revisions by
segment ID. The client's post-call record supersedes provisional text. The
archive applies the same spelling rules once, including on the fallback path.
A late onset change can keep a previously recognized dictionary spelling
when two distinct hypotheses agreed on the same alias and adjacent words.
The guard respects dictionary overrides, recognized words and turn boundaries.
A corrected caption cannot change what the remote model already heard.

The API path has a different boundary. The Gemini adapter projects interim
snapshots and explicitly unfinished chunks as previews. Older events without
a completion flag keep their previous behavior. Browser, native and other
subscription sessions format bus captions separately from raw control events.
Dictation and local STT use the existing dictionary wrapper. Local Whisper
can reuse the language detector's encoding only for an equal feature matrix
during the same locked inference. The detector uses the decoder's endpoint
convention. This can affect language choice on ambiguous audio.

## Run the offline comparison

Use an isolated checkout with the normal development environment, the local
speech dependencies, a cached CTranslate2 model directory, Playwright with
Chromium, and the frontend dependencies. No microphone or remote credentials
are required. Use only a trusted, locally built probe bundle.

Provide a UTF-8 JSONL manifest. Each row has a unique `id`, a path in `audio`,
an independent `reference`, and optionally `tags` and the WAV's `sha256`.
Use an empty reference for silence and background-only controls. Audio must
be 16-bit mono PCM WAV at 16 kHz. Trim each file at the annotated speech end.
Use a constant leading pad and pass its length with `--lead-ms`. Include
separate warm-up audio. Keep recordings, references and reports outside Git.

Run the same two scripts from each checkout root, with the same model,
hardware, browser and held-out manifest. Use an absolute path to the
measurement scripts if the older checkout predates them.

```sh
node scripts/bench/voice_caption_browser.cjs /tmp/voice-bundle.js
python scripts/bench/voice_caption_replay.py \
  --manifest /tmp/voice/locked.jsonl --warmup /tmp/voice/dev.jsonl \
  --model-dir /path/to/local/model --device cuda --compute-type int8_float16 \
  --lead-ms 200 --bundle /tmp/voice-bundle.js --output /tmp/voice/report.json
```

The runner uses the repository's fake microphone and a real loopback socket.
It sends 10 ms frames at wall-clock speed and aborts on any byte mismatch.
One local partial is requested after two seconds, earlier for short clips.
The final decode starts when all PCM arrives. The test paints simulated client
rows through the production terminal mirror, caption controller, event bus,
home store and React transcript component in headless Chromium. A local
Playwright bridge replaces desktop WebSocket delivery. The observer checks
the text and its layout after two animation frames. This approximates a
visible line and includes observer overhead.

The default comparison pins beam 5 to match the original benchmark. Pass
`--provider-defaults` to exercise automatic short-utterance decoding on
the new revision. For one to twenty seconds of voice audio, that path uses
three hypotheses and a single text window with 320 ms of leading context.
Explicit beam settings keep timestamp prediction and use 250 ms of leading
context. Both paths add the context in memory after silence filtering and
subtract its duration from returned timestamps. The automatic path reports
coarse window timing. Full segmentation remains available for longer
recordings, VAD-filtered input, temperature-pinned probes and timed dictation.

Use `--load-workers 4` for identical CPU contention in both runs. The runner
hashes fixed-size buffers on four background threads until the test finishes.
Record other GPU activity separately. Compare the same audio hashes, use
alternating execution order when load changes, and report unsuccessful runs.
The `subsets` field reports each tag independently. Overlapping tags must
not be added together.

## Interpret the results

- Word error rate is the total number of substitutions, deletions and
  insertions divided by the total reference word count. Tokenization ignores
  case and punctuation except apostrophes. A missing final loses every word.
  A nonempty caption on a control counts separately, even if later revised.
- All p95 values use nearest rank. `partial_ms` runs from the annotated onset
  to a visible pre-end partial with a correct adjacent word pair. Report its
  coverage. `final_ms` starts with the last input frame and ends at the
  observed final line. Always report missing finals alongside timed rows.
- `decode_ms` covers the local final decode. `relay_ms` and `paint_ms` start
  when the simulated client supplies its line. They end at bus delivery and
  visible rendering respectively. Percentiles of separate stages do not add.
- An end-to-end subscription claim requires the actual provider on both
  revisions, independently transcribed speech, physical or timestamped
  injection, client final timing and observation in the running desktop.
  A subscription smoke test or an offline replay alone cannot establish it.
  Do not use personal call history as ground truth or add a paid fallback.
