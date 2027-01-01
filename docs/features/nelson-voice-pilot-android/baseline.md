# T01 baseline — brownfield integration points

reflects_commit: 35ea027934 (main, 2026-12-31). Read-only inspection of the local checkout; nothing was run against the person's app and no runtime code changed. Line numbers are anchors for the tasks that follow and drift with later commits.

## Dependencies and licenses

| Need | What the fork already has | Consequence |
|---|---|---|
| CPU ONNX inference for the speaker model (T04) | `onnxruntime` (CPU) and `numpy` are base dependencies (`pyproject.toml` around lines 118–150; Silero VAD already runs on them) | No new base dependency for the worker |
| Speaker embedding extractor | `sherpa-onnx>=1.13.3,<2` in the optional `local-voice` extra (`pyproject.toml` line 488); installed 1.13.8 exposes `SpeakerEmbeddingExtractor` and `SpeakerEmbeddingManager` | Candidate front end for WeSpeaker-style ONNX models without writing fbank code; stays optional, with the same "honest unavailable" state as the other sherpa providers |
| Pinned, explicit model download | `dodaios/speech/local_models.py`: `SherpaBundle` (line 544, has `sha256`), `LocalProvider` (line 581), `sherpa_model_dir`/`sherpa_model_present` (lines 404–409), `SHERPA_ONNX_PACKAGE` (line 630) | T04 registers the speaker model as one more pinned bundle instead of a new downloader |
| Model license | The reference names a WeSpeaker ResNet34 model as CC BY 4.0 ([survey](survey.md)) | **Unverified.** T04 must confirm the exact weights file, its license and attribution before any download is offered |

## Integration anchors

| Stream | Anchor | Use |
|---|---|---|
| Voice identity | `dodaios/control/wiring.py:56` `on_transcript(TranscriptFinal)` (voice kill switch) | Same deterministic hook pattern for the erase-my-voice command (T27); the stop path stays independent of identification |
| Voice identity | `dodaios/live/identity.py:18` `identity_parts()` returns identity with memory, identity without memory, and memory | Realtime live sessions build their standing text **once per call**. With identification on, a call starts from "identity without memory", and personal memory enters per turn (finding for T06 below) |
| Per-speaker memory | `dodaios/memory/vault/runtime.py:207` `in_mind_ids`, `:219` `recall_for`, `:274` `turn_block` | The single selection point ADR 0006 names |
| Per-speaker memory | `dodaios/memory/vault/store.py:227` `remember`, `:495` `search`, `:680` `profile_selection`; `SCOPES` in `dodaios/memory/vault/models.py:30` | Writers and readers that gain the subject filter; `scope` stays orthogonal |
| Per-speaker memory | `dodaios/memory/recall.py:130` `record_message`, `:164` `search_messages`; `dodaios/memory/message_recorder.py:42` `MessageRecorder` | `speaker_ref` on the messages log |
| Memory view | `dodaios/ui/web/personal_memory_routes.py:224` `GET /api/memory/vault/items` | Gains the optional `subject` filter (T07) |
| Desktop Pilot | `dodaios/cu/direct.py:97` `Step`, `:189` `parse_steps`, `:486` `_desktop_lock`, `:494` `DirectComputer`, `:863` `_act`, `:445` `_read_foreground` | Pilot lines map onto the existing typed `Step`; the one desktop lock is the input lease; no second driver |
| Desktop Pilot | `dodaios/cu/ledger.py:48` `action_key`, `:79` `ActionLedger` | Existing de-duplication under the operation receipt (T02, T10) |
| Approvals | `dodaios/core/events.py:383` `ActionApprovalRequired`, emitted by `dodaios/safety/tool_executor.py:961` | The approval card and digest binding hook (T11) |
| Android pairing | `dodaios/mobile/devices.py:76` `PairedDevice`, `:62` `PairingError`; `dodaios/ui/web/mobile_routes.py:67` `_client_is_private`, `:77` `transport_allowed` | A private-network check already exists for the LAN-only rule (T15); the native grant stays a separate registry from the restricted PWA devices |

## Findings for later tasks

- **T06, realtime calls:** `identity_parts()` is built once per live call, so a speaker change inside a realtime call cannot swap the standing text. Proposed handling, to confirm in T06: with identification on, start live calls from "identity without memory" and inject the matched speaker's `turn_block` per turn; if a transport cannot take per-turn context, that transport gets no personal memory.
- **T15:** reuse `_client_is_private` for the LAN-only rule instead of a new network check; the certificate pin is new.
- **T09/T10:** `parse_steps` already validates typed steps. The Pilot line parser should emit those `Step` values, not a parallel action type.

## Baseline commands (not yet run)

| Purpose | Command |
|---|---|
| Serving-process responsiveness | `python scripts/bench/responsiveness.py` |
| Resource profile | `python scripts/bench/resource_profile.py` |
| Perf regression suite | `python scripts/ci/run_tests_parallel.py --files-from <list of tests/unit/perf/*.py>` |
| Computer-use suite | `python scripts/ci/run_tests_parallel.py --files-from <list of tests/unit/cu/*.py>` |

Each command runs under `ai-test-run`, on an idle machine, before and after each stream, with hardware and commit recorded (NFR-01, NFR-04).
