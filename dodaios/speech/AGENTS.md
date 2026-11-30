# Speech rules

- **`SpeechPipeline` is split into mixins in `pipeline_parts/`, and the parts read the
  pipeline module's names as `_pl.<name>` at call time** (#2008). Tests patch
  `dodaios.speech.pipeline.<name>` (`MicrophoneCapture`, `meter_stt`, `time.monotonic`),
  so `from dodaios.speech.pipeline import name` in a part binds the original and the patch
  misses. Read it as `_pl.name`.
- **`pipeline.py` re-exports names only its parts use** (`F401` is off for it in
  `pyproject.toml`). Before deleting an "unused" import there, grep the parts for
  `_pl.<name>`: the break shows at call time, not at import.
- Other packages split differently (`agent_chat/service_parts` reads `_s.`; `agent_chat/runner_cli`
  reads only some names through `_rc.`). Copy the pattern of the package you are in.
