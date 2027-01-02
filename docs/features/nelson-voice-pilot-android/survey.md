# Brownfield survey

reflected_commit: c0e60a502afcdd164b1df377075f9d6bb9150f58
reference_commit: b17508f0b3a995313b14b2f9684f09e6c69dfcac

Selective source/document inspection, not an executable audit. Validate current symbols and open PRs again before coding.

| Existing fork anchor | Implication |
|---|---|
| [AGENTS.md](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/AGENTS.md) | English, isolated branch/worktree, no boot work, config writer, secrets abstraction, gates, platform parity |
| [local voice ADR](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/docs/adr/0037-dodaios-owned-local-voice-engine.md), [barge-in](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/dodaios/speech/barge_in.py), [local provider](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/dodaios/plugins/realtime/local_voice.py) | Reuse capture/turn boundaries and optional worker; do not replace STT/TTS |
| [POAV](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/docs/computer-use.md), [engine](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/dodaios/cu/engine.py), [direct](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/dodaios/cu/direct.py), [ledger](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/dodaios/cu/ledger.py), [UIA](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/dodaios/vision/uia_tree.py) | Existing perception, verification, native input, deduplication and OS guard |
| [voice command gate](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/dodaios/brain/voice_command_gate.py), [permissions](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/docs/product/privacy-safety-and-support/permissions.md) | Deterministic routing and approval stay authoritative |
| [companion](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/docs/mobile-companion.md), [device registry](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/dodaios/mobile/devices.py), [routes](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/dodaios/ui/web/mobile_routes.py) | Existing PWA has narrow grants; add separate scope, do not widen it |
| [memory guard](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/dodaios/memory/secret_guard.py), [redaction](https://github.com/GVRO2/Dodaios/blob/c0e60a502afcdd164b1df377075f9d6bb9150f58/dodaios/screen_context/redaction.py) | Reuse isolation/redaction where appropriate; never put biometrics in normal memory |

## External reference (pinned)

| Source | Learn / reject |
|---|---|
| [voice_id.py](https://github.com/codeWithNitish01/OpenUltron/blob/b17508f0b3a995313b14b2f9684f09e6c69dfcac/src/ultron/voice_id.py) | WeSpeaker ResNet34 ONNX, 16 kHz, 80 log-Mel bins, 256-dimensional vector, normalized enrollment average and cosine score; reject global fixed threshold as security proof, plaintext owner.npy and fail-open for short/error clips |
| [voice tests](https://github.com/codeWithNitish01/OpenUltron/blob/b17508f0b3a995313b14b2f9684f09e6c69dfcac/tests/test_voice_id.py) | Learn fixture structure; require own calibration, privacy and negative cases |
| [pilot_mode.py](https://github.com/codeWithNitish01/OpenUltron/blob/b17508f0b3a995313b14b2f9684f09e6c69dfcac/src/ultron/server/pilot_mode.py), [desktop_control.py](https://github.com/codeWithNitish01/OpenUltron/blob/b17508f0b3a995313b14b2f9684f09e6c69dfcac/src/ultron/server/desktop_control.py) | Incremental line protocol, accessibility targets, human mouse takeover; retain fork's stronger verification and risk policy |
| [Android source](https://github.com/codeWithNitish01/OpenUltron/blob/b17508f0b3a995313b14b2f9684f09e6c69dfcac/android/src-tauri/gen/android/app/src/main/java/com/ultron/phone) | Study PilotService, PilotRules, CommandPlugin, VoicePlugin, BrainPlugin; implement minimal Kotlin/Compose adapter rather than import full runtime |
| [phone_link.py](https://github.com/codeWithNitish01/OpenUltron/blob/b17508f0b3a995313b14b2f9684f09e6c69dfcac/src/ultron/phone_link.py) | Private connectivity UX, not shared phone key or broader prefix grants |

Reference root license Apache-2.0; source identifies the model as CC BY 4.0. Exact model weights, training provenance, transitive dependencies and file-specific notices must be independently verified before redistribution. No external code/weights copied in this SDD. Existing desktop and Android capabilities are not assumed to be production-proven.
