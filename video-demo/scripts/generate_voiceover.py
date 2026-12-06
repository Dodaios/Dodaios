"""Generate and master Gemini TTS voiceover segments from video-demo/storyboard.md.

Parses every spoken scene verbatim from ``video-demo/storyboard.md``, synthesizes
consistent senior-developer narration via the official ``google-genai`` SDK,
masters each WAV to broadcast dialogue specs (48 kHz mono 16-bit PCM, 80 Hz HPF,
2.5:1 compression, clean head/tail padding, -17.0 dBFS active-speech RMS, -1.5 dBFS
peak ceiling), and writes measured durations/loudness to ``video-demo/audio-manifest.json``.

All audio binaries live strictly outside git under ``/tmp/dodaios-video-build/audio/``.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

DEFAULT_STORYBOARD = REPO_ROOT / "video-demo" / "storyboard.md"
DEFAULT_MANIFEST = REPO_ROOT / "video-demo" / "audio-manifest.json"
DEFAULT_AUDIO_DIR = Path(tempfile.gettempdir()) / "dodaios-video-build" / "audio"

DEFAULT_MODEL = "gemini-2.5-flash-preview-tts"
DEFAULT_VOICE = "Charon"
TARGET_SAMPLE_RATE = 48000
TARGET_ACTIVE_RMS_DBFS = -17.0
PEAK_CEILING_DBFS = -1.5
HEAD_TAIL_PAD_S = 0.06
SILENCE_THRESH_DBFS = -46.0
MAX_NORMAL_PAUSE_S = 0.48
TIGHTENED_PAUSE_S = 0.30
CODA_SCENE_ID = "scene_23"
CODA_TARGET_PAUSE_S = 0.60

PRONUNCIATION_HINTS: tuple[tuple[str, str], ...] = (
    ("dodaios", '"Dodaios" as "doh-DYE-ohs"'),
    ("sqlite", '"SQLite" as "S-Q-lite"'),
    ("ollama", '"Ollama" as "oh-LAH-mah"'),
    ("excalidraw", '"Excalidraw" as "ex-CAL-ih-draw"'),
    ("pipx", '"pipx" as "pip-ex"'),
    ("clis", '"CLIs" as "C-L-eyes"'),
    ("cli", '"CLI" as "C-L-eye"'),
    ("mcp", '"MCP" as "M-C-P"'),
    ("multi-model", '"multi-model" as two distinct words "multi model"'),
)
PRONUNCIATION_GUIDE = (
    'Pronounce "Dodaios" as "doh-DYE-ohs", "SQLite" as "S-Q-lite", '
    '"Ollama" as "oh-LAH-mah", "Excalidraw" as "ex-CAL-ih-draw", '
    '"pipx" as "pip-ex", "CLIs" as "C-L-eyes", and "MCP" as "M-C-P".'
)

CHAPTER_RE = re.compile(
    r"^###\s+(Chapter\s+\d+)\s*\(([^)]+)\)\s*$",
    re.MULTILINE,
)
SCENE_RE = re.compile(
    r"^####\s+`(scene_\d+)`\s+—\s+(.+?)\s*$",
    re.MULTILINE,
)
AUDIO_FILE_RE = re.compile(r"-\s+\*\*Audio File:\*\*\s+`([^`]+)`")
META_RE = re.compile(
    r"-\s+\*\*Timestamp:\*\*\s+`([^`]+)`\s+\|\s+\*\*Duration:\*\*\s+`(\d+)s`\s+\|"
    r"\s+\*\*Word Count:\*\*\s+`(\d+)\s+words`\s+\|\s+\*\*Target WPM:\*\*\s+`([^`]+)`"
)
VOICEOVER_MARKER = "- **Voiceover (Spoken Verbatim):**"
MEAN_VOL_RE = re.compile(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")
MAX_VOL_RE = re.compile(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")
RATE_RE = re.compile(r"rate=(\d+)")


@dataclass
class StoryboardScene:
    """Single scene parsed verbatim from video-demo/storyboard.md."""

    scene_id: str
    title: str
    chapter: str
    chapter_subtitle: str
    audio_file: str
    planned_timestamp: str
    planned_duration_s: float
    word_count: int
    target_wpm: float | None
    spoken_text: str

    @property
    def has_speech(self) -> bool:
        return bool(self.spoken_text.strip()) and self.word_count > 0


@dataclass
class AudioMetrics:
    """Measured acoustic and duration stats for a processed WAV clip."""

    duration_s: float
    sample_rate_hz: int
    channels: int
    size_bytes: int
    mean_volume_dbfs: float
    active_rms_dbfs: float
    max_volume_dbfs: float
    max_internal_silence_s: float
    coda_pause_s: float | None = None


def parse_storyboard(path: Path) -> list[StoryboardScene]:
    """Parse all 24 scenes and verbatim spoken blocks from storyboard.md."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    chapter_positions: list[tuple[int, str, str]] = []
    for idx, line in enumerate(lines):
        m = CHAPTER_RE.match(line.strip())
        if m:
            subtitle = ""
            if idx + 1 < len(lines) and lines[idx + 1].strip().startswith("*"):
                subtitle = lines[idx + 1].strip().strip("*").strip()
            chapter_positions.append((idx, m.group(1), subtitle))

    scene_indices: list[tuple[int, str, str]] = []
    for idx, line in enumerate(lines):
        m = SCENE_RE.match(line.strip())
        if m:
            scene_indices.append((idx, m.group(1), m.group(2)))

    scenes: list[StoryboardScene] = []
    for pos, (start_idx, scene_id, title) in enumerate(scene_indices):
        end_idx = scene_indices[pos + 1][0] if pos + 1 < len(scene_indices) else len(lines)
        block_lines = lines[start_idx:end_idx]
        block_text = "\n".join(block_lines)

        chapter_label, chapter_sub = _chapter_for_line(start_idx, chapter_positions)
        audio_match = AUDIO_FILE_RE.search(block_text)
        meta_match = META_RE.search(block_text)
        if not audio_match or not meta_match:
            raise ValueError(f"Failed to parse metadata for {scene_id} in {path}")

        audio_file = audio_match.group(1).strip()
        planned_ts = meta_match.group(1).strip()
        planned_dur = float(meta_match.group(2))
        declared_words = int(meta_match.group(3))
        raw_wpm = meta_match.group(4).replace("WPM", "").strip()
        target_wpm = float(raw_wpm) if re.match(r"^\d+(?:\.\d+)?$", raw_wpm) else None

        spoken = _extract_verbatim_voiceover(block_lines)
        actual_words = len(spoken.split()) if spoken else 0
        if actual_words != declared_words:
            raise ValueError(
                f"{scene_id}: spoken word count ({actual_words}) != declared ({declared_words})"
            )

        scenes.append(
            StoryboardScene(
                scene_id=scene_id,
                title=title,
                chapter=chapter_label,
                chapter_subtitle=chapter_sub,
                audio_file=audio_file,
                planned_timestamp=planned_ts,
                planned_duration_s=planned_dur,
                word_count=actual_words,
                target_wpm=target_wpm,
                spoken_text=spoken,
            )
        )
    return scenes


def _chapter_for_line(
    line_idx: int, chapters: list[tuple[int, str, str]]
) -> tuple[str, str]:
    label, subtitle = "Chapter 0", ""
    for ch_idx, ch_label, ch_sub in chapters:
        if ch_idx < line_idx:
            label, subtitle = ch_label, ch_sub
        else:
            break
    return label, subtitle


def _extract_verbatim_voiceover(block_lines: list[str]) -> str:
    """Extract blockquote lines immediately following the verbatim voiceover marker."""
    for idx, line in enumerate(block_lines):
        if line.strip().startswith(VOICEOVER_MARKER):
            quote_parts: list[str] = []
            for next_line in block_lines[idx + 1 :]:
                stripped = next_line.strip()
                if stripped.startswith(">"):
                    quote_parts.append(stripped.lstrip(">").strip())
                elif stripped.startswith("- **") or stripped.startswith("---"):
                    break
                elif stripped.startswith("*("):
                    return ""
                elif quote_parts and not stripped:
                    break
            return " ".join(quote_parts).strip()
    return ""


def _scene_pronunciation_clause(spoken_text: str) -> str:
    """Return a comma-prefixed pronunciation clause containing only terms in spoken_text."""
    matched: list[str] = []
    seen_cli = False
    for term, hint in PRONUNCIATION_HINTS:
        if term == "cli" and seen_cli:
            continue
        if re.search(rf"\b{re.escape(term)}\b", spoken_text, flags=re.IGNORECASE):
            matched.append(hint)
            if term == "clis":
                seen_cli = True
    if not matched:
        return ""
    return ", pronouncing " + ", ".join(matched)


def delivery_direction_for_scene(scene: StoryboardScene) -> str:
    """Build a single period-free senior-engineer TTS style clause per scene."""
    sid = scene.scene_id
    if sid == "scene_03":
        return (
            "fast, rapid-fire, high-energy senior-engineer montage voice (~200 WPM) "
            "with crisp articulation and quick minimal pauses after First through Fifth"
        )
    if sid in {"scene_01", "scene_02", "scene_04"}:
        return (
            "crisp, conversational, brisk senior-engineer voice (~195 WPM) with clean "
            "articulation on technical terms and tight pauses between short sentences"
        )
    if sid == "scene_05":
        return (
            "crisp, confident senior-engineer voice (~185 WPM) with decisive rhythm "
            "bridging into live product workflows"
        )
    if sid == "scene_16":
        return (
            "brisk, upbeat, forward-moving senior-engineer walkthrough voice (~185 WPM) "
            "with crisp articulation and short tight transitions between sentences"
        )
    if sid in {f"scene_{i:02d}" for i in range(6, 18)}:
        return (
            "grounded, articulate, brisk senior-engineer walkthrough voice (~175 WPM) "
            "with calm matter-of-fact technical authority, zero hype, and steady pacing"
        )
    if sid in {"scene_18", "scene_19", "scene_20"}:
        extra = (
            ", with slight dry understatement on the final sentence about Factory beta"
            if sid == "scene_20"
            else ""
        )
        return (
            "crisp, engaging senior-engineer quick-tour voice (~178 WPM) with steady "
            f"momentum{extra}"
        )
    if sid in {"scene_21", "scene_22"}:
        return (
            "confident, clear, forward-moving senior-engineer closing voice (~165 WPM) "
            "with direct practical delivery and zero sales hype"
        )
    if sid == CODA_SCENE_ID:
        return (
            "completely deadpan, understated, dry developer humor voice (~160 WPM) "
            'with a distinct half-second comedic pause right before the final three words '
            '"Always worth checking"'
        )
    return "crisp, natural senior-engineer narration (~175 WPM)"


def build_tts_prompt(scene: StoryboardScene) -> str:
    """Format the Gemini TTS prompt with a single colon-terminated directive."""
    direction = delivery_direction_for_scene(scene)
    pron_clause = _scene_pronunciation_clause(scene.spoken_text)
    return (
        f"Read the following transcript aloud verbatim in a {direction}{pron_clause}:\n\n"
        f"{scene.spoken_text}"
    )


def resolve_api_key(preferred_env: str | None = None) -> tuple[str, str]:
    """Load the Gemini API key without ever logging or printing its value."""
    try:
        from dotenv import load_dotenv

        load_dotenv(override=False)
    except ImportError:
        pass

    candidates: list[str] = []
    if preferred_env:
        candidates.append(preferred_env)
    for standard in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        if standard not in candidates:
            candidates.append(standard)

    for var_name in candidates:
        value = os.environ.get(var_name, "").strip()
        if value:
            return var_name, value

    checked = ", ".join(candidates)
    raise RuntimeError(
        f"No Gemini API key found in environment ({checked}). "
        "Export GEMINI_API_KEY or pass --api-key-env <ENV_VAR>."
    )


def is_valid_wav(path: Path) -> bool:
    """Return True if path exists, is non-trivial, and parses as a valid WAV."""
    if not path.is_file() or path.stat().st_size < 4096:
        return False
    try:
        with wave.open(str(path), "rb") as wf:
            return wf.getnframes() > 0 and wf.getframerate() >= 8000
    except (wave.Error, OSError, EOFError):
        return False


def write_pcm_as_wav(raw_bytes: bytes, mime_type: str, out_path: Path) -> int:
    """Persist Gemini TTS inline audio bytes as a well-formed WAV file."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".wav.tmp")

    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WAVE":
        tmp_path.write_bytes(raw_bytes)
        with wave.open(str(tmp_path), "rb") as wf:
            rate = wf.getframerate()
        tmp_path.replace(out_path)
        return rate

    rate_match = RATE_RE.search(mime_type or "")
    sample_rate = int(rate_match.group(1)) if rate_match else 24000
    # Ensure exact 16-bit frame alignment (2 bytes per sample).
    if len(raw_bytes) % 2 != 0:
        raw_bytes = raw_bytes[:-1]
    if len(raw_bytes) < 2048:
        raise RuntimeError(f"Gemini TTS returned suspiciously short PCM ({len(raw_bytes)} bytes)")

    with wave.open(str(tmp_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(raw_bytes)
    tmp_path.replace(out_path)
    return sample_rate


def synthesize_scene_raw(
    client: Any,
    model_name: str,
    voice_name: str,
    scene: StoryboardScene,
    raw_path: Path,
    max_attempts: int = 6,
) -> int:
    """Call Gemini TTS with exponential backoff and write raw WAV to raw_path."""
    from google.genai import types

    prompt = build_tts_prompt(scene)
    config = types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(
                    voice_name=voice_name,
                )
            )
        ),
    )

    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=config,
            )
            audio_bytes, mime_type = _extract_audio_part(response)
            sample_rate = write_pcm_as_wav(audio_bytes, mime_type, raw_path)
            return sample_rate
        except Exception as exc:  # noqa: BLE001 - retry transient network/API faults
            last_exc = exc
            code = getattr(exc, "code", None)
            if isinstance(code, int) and code in (400, 401, 403, 404):
                raise RuntimeError(
                    f"Non-retryable Gemini TTS API error ({code}) on {scene.scene_id}: {exc}"
                ) from exc
            if attempt >= max_attempts:
                break
            backoff = min(60.0, (2.2**attempt) + random.uniform(0.3, 1.5))  # noqa: S311
            print(
                f"  [retry {attempt}/{max_attempts - 1}] {scene.scene_id}: "
                f"{type(exc).__name__}: {exc} -> sleeping {backoff:.1f}s",
                flush=True,
            )
            time.sleep(backoff)

    raise RuntimeError(
        f"Gemini TTS failed for {scene.scene_id} after {max_attempts} attempts: {last_exc}"
    )


def _extract_audio_part(response: Any) -> tuple[bytes, str]:
    candidates = getattr(response, "candidates", None) or []
    for cand in candidates:
        content = getattr(cand, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            inline = getattr(part, "inline_data", None)
            if inline is None or inline.data is None:
                continue
            data = inline.data
            if isinstance(data, str):
                data = base64.b64decode(data)
            if isinstance(data, (bytes, bytearray)) and len(data) > 0:
                return bytes(data), str(getattr(inline, "mime_type", "") or "")
    raise RuntimeError("Gemini TTS response contained no inline audio data")


def _run_cmd(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr.strip()}"
        )
    return proc


def _load_wav_mono_f64(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        rate = wf.getframerate()
        channels = wf.getnchannels()
        width = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if width != 2:
        raise ValueError(f"Expected 16-bit PCM WAV at {path}, got {width * 8}-bit")
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float64) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples, rate


def _save_wav_mono_s16(samples: np.ndarray, sample_rate: int, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -0.999969, 0.999969)
    pcm = np.round(clipped * 32767.0).astype("<i2")
    tmp = path.with_suffix(".wav.tmp")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    tmp.replace(path)


def _frame_rms_dbfs(samples: np.ndarray, rate: int, win_s: float = 0.01) -> tuple[np.ndarray, int]:
    hop = max(1, int(round(rate * win_s)))
    n_frames = len(samples) // hop
    if n_frames <= 0:
        return np.array([-120.0]), hop
    trimmed = samples[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(trimmed * trimmed, axis=1) + 1e-18)
    db = 20.0 * np.log10(rms)
    return db, hop


def _find_silence_runs(
    db: np.ndarray, hop: int, rate: int, thresh_db: float
) -> list[tuple[int, int]]:
    """Return sample index (start, end) tuples of contiguous frames below thresh_db."""
    quiet = db < thresh_db
    runs: list[tuple[int, int]] = []
    in_run = False
    start_f = 0
    for i, is_q in enumerate(quiet):
        if is_q and not in_run:
            in_run = True
            start_f = i
        elif not is_q and in_run:
            in_run = False
            runs.append((start_f * hop, i * hop))
    if in_run:
        runs.append((start_f * hop, len(quiet) * hop))
    return runs


def _trim_and_shape_pauses(
    samples: np.ndarray,
    rate: int,
    scene_id: str,
) -> tuple[np.ndarray, float, float | None]:
    """Trim outer silence with clean head/tail pad and shape internal pauses."""
    db, hop = _frame_rms_dbfs(samples, rate, win_s=0.01)
    active = np.where(db >= SILENCE_THRESH_DBFS)[0]
    if len(active) == 0:
        raise RuntimeError(f"{scene_id}: audio clip appears completely silent")

    pad_n = int(round(HEAD_TAIL_PAD_S * rate))
    speech_start = int(active[0]) * hop
    speech_end = min(len(samples), (int(active[-1]) + 1) * hop)

    # Extract core speech with small safety margin on both ends.
    margin = int(round(0.015 * rate))
    core_start = max(0, speech_start - margin)
    core_end = min(len(samples), speech_end + margin)
    core = samples[core_start:core_end].copy()

    # Apply subtle 10 ms edge fades on core so padding joins seamlessly.
    fade_in = min(int(round(0.010 * rate)), len(core) // 4)
    fade_out = min(int(round(0.015 * rate)), len(core) // 4)
    if fade_in > 1:
        core[:fade_in] *= np.linspace(0.0, 1.0, fade_in)
    if fade_out > 1:
        core[-fade_out:] *= np.linspace(1.0, 0.0, fade_out)

    coda_pause_s: float | None = None
    if scene_id == CODA_SCENE_ID:
        core, coda_pause_s = _enforce_coda_pause(core, rate, CODA_TARGET_PAUSE_S)
    else:
        core = _tighten_excessive_pauses(core, rate)

    padded = np.concatenate(
        [np.zeros(pad_n, dtype=np.float64), core, np.zeros(pad_n, dtype=np.float64)]
    )

    # Measure longest internal silence run (excluding leading/trailing pads).
    core_db, core_hop = _frame_rms_dbfs(core, rate, win_s=0.01)
    internal_runs = _find_silence_runs(core_db, core_hop, rate, SILENCE_THRESH_DBFS)
    interior = [
        (s, e)
        for s, e in internal_runs
        if s > int(0.05 * rate) and e < len(core) - int(0.05 * rate)
    ]
    max_internal_s = max(((e - s) / rate for s, e in interior), default=0.0)
    return padded, max_internal_s, coda_pause_s


def _tighten_excessive_pauses(core: np.ndarray, rate: int) -> np.ndarray:
    """Shorten accidental pauses longer than MAX_NORMAL_PAUSE_S cleanly."""
    db, hop = _frame_rms_dbfs(core, rate, win_s=0.01)
    runs = _find_silence_runs(db, hop, rate, SILENCE_THRESH_DBFS)
    min_len = int(round(MAX_NORMAL_PAUSE_S * rate))
    target_len = int(round(TIGHTENED_PAUSE_S * rate))
    keep_edge = int(round(0.04 * rate))

    out_chunks: list[np.ndarray] = []
    cursor = 0
    for s, e in runs:
        if s <= int(0.05 * rate) or e >= len(core) - int(0.05 * rate):
            continue
        if (e - s) <= min_len:
            continue
        # Keep short natural decay/onset inside the pause, replace middle with clean silence.
        left_end = min(e, s + keep_edge)
        right_start = max(left_end, e - keep_edge)
        mid_silence = max(0, target_len - (left_end - s) - (e - right_start))
        left_seg = core[cursor:left_end].copy()
        fade = min(int(round(0.012 * rate)), len(left_seg))
        if fade > 1:
            left_seg[-fade:] *= np.linspace(1.0, 0.0, fade)
        out_chunks.append(left_seg)
        if mid_silence > 0:
            out_chunks.append(np.zeros(mid_silence, dtype=np.float64))
        cursor = right_start
        # Fade in right side cleanly at next append via in-place ramp.
        r_fade = min(int(round(0.012 * rate)), len(core) - cursor)
        if r_fade > 1:
            core[cursor : cursor + r_fade] *= np.linspace(0.0, 1.0, r_fade)

    out_chunks.append(core[cursor:])
    return np.concatenate(out_chunks)


def _enforce_coda_pause(
    core: np.ndarray, rate: int, target_pause_s: float
) -> tuple[np.ndarray, float]:
    """Ensure scene_23 has a crisp comedic pause before 'Always worth checking.'."""
    db, hop = _frame_rms_dbfs(core, rate, win_s=0.01)
    runs = _find_silence_runs(db, hop, rate, SILENCE_THRESH_DBFS)
    total_s = len(core) / rate

    # Candidate pauses are interior silences >= 0.14s situated 0.7s..2.8s before the end.
    candidates: list[tuple[int, int, float]] = []
    for s, e in runs:
        dur = (e - s) / rate
        tail_after = total_s - (e / rate)
        if dur >= 0.14 and 0.65 <= tail_after <= 2.90:
            candidates.append((s, e, dur))

    if not candidates:
        return core, 0.0

    # Pick the longest pause in the final clause window (between sentence 2 and 3).
    s, e, orig_dur = max(candidates, key=lambda item: item[2])
    if 0.52 <= orig_dur <= 0.68:
        return core, orig_dur

    target_n = int(round(target_pause_s * rate))
    keep_edge = min(int(round(0.035 * rate)), (e - s) // 2)
    left_end = s + keep_edge
    right_start = e - keep_edge
    mid_n = max(0, target_n - 2 * keep_edge)

    left = core[:left_end].copy()
    right = core[right_start:].copy()
    fade = min(int(round(0.012 * rate)), len(left), len(right))
    if fade > 1:
        left[-fade:] *= np.linspace(1.0, 0.0, fade)
        right[:fade] *= np.linspace(0.0, 1.0, fade)

    adjusted = np.concatenate([left, np.zeros(mid_n, dtype=np.float64), right])
    return adjusted, target_pause_s


def _normalize_active_rms(samples: np.ndarray, rate: int) -> np.ndarray:
    """Normalize speech-active RMS to TARGET_ACTIVE_RMS_DBFS safely."""
    db, hop = _frame_rms_dbfs(samples, rate, win_s=0.01)
    active_idx = np.where(db >= -42.0)[0]
    if len(active_idx) == 0:
        return samples
    mask = np.zeros(len(samples), dtype=bool)
    for idx in active_idx:
        mask[idx * hop : (idx + 1) * hop] = True
    active_samples = samples[mask]
    current_rms = float(np.sqrt(np.mean(active_samples * active_samples) + 1e-18))
    current_db = 20.0 * math.log10(current_rms)
    gain_db = TARGET_ACTIVE_RMS_DBFS - current_db
    gain_lin = 10.0 ** (gain_db / 20.0)
    return samples * gain_lin


def measure_wav(
    path: Path, max_internal_s: float = 0.0, coda_pause_s: float | None = None
) -> AudioMetrics:
    """Measure exact duration and loudness via ffprobe, ffmpeg volumedetect, and numpy."""
    probe = _run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration,size:stream=sample_rate,channels",
            "-of",
            "json",
            str(path),
        ]
    )
    info = json.loads(probe.stdout)
    duration_s = float(info["format"]["duration"])
    size_bytes = int(info["format"]["size"])
    stream = info["streams"][0]
    sample_rate = int(stream["sample_rate"])
    channels = int(stream["channels"])

    vol = _run_cmd(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ]
    )
    mean_m = MEAN_VOL_RE.search(vol.stderr)
    max_m = MAX_VOL_RE.search(vol.stderr)
    mean_db = float(mean_m.group(1)) if mean_m else -99.0
    max_db = float(max_m.group(1)) if max_m else -99.0

    samples, rate = _load_wav_mono_f64(path)
    db, hop = _frame_rms_dbfs(samples, rate, win_s=0.01)
    active_idx = np.where(db >= -42.0)[0]
    if len(active_idx) > 0:
        mask = np.zeros(len(samples), dtype=bool)
        for idx in active_idx:
            mask[idx * hop : (idx + 1) * hop] = True
        active_rms = float(np.sqrt(np.mean(samples[mask] ** 2) + 1e-18))
        active_rms_db = 20.0 * math.log10(active_rms)
    else:
        active_rms_db = mean_db

    return AudioMetrics(
        duration_s=round(duration_s, 3),
        sample_rate_hz=sample_rate,
        channels=channels,
        size_bytes=size_bytes,
        mean_volume_dbfs=round(mean_db, 2),
        active_rms_dbfs=round(active_rms_db, 2),
        max_volume_dbfs=round(max_db, 2),
        max_internal_silence_s=round(max_internal_s, 3),
        coda_pause_s=round(coda_pause_s, 3) if coda_pause_s is not None else None,
    )


def master_voiceover_wav(
    raw_path: Path, out_path: Path, mirror_path: Path, scene_id: str
) -> AudioMetrics:
    """Apply HPF, gentle compression, silence shaping, RMS norm, and -1.5 dBFS limiter."""
    stage1_path = out_path.with_suffix(".stage1.wav")
    stage2_path = out_path.with_suffix(".stage2.wav")

    try:
        # Pass 1: Resample to 48 kHz mono, 80 Hz high-pass, gentle 2.5:1 vocal compressor.
        _run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(raw_path),
                "-af",
                "highpass=f=80,acompressor=threshold=-20dB:ratio=2.5:attack=10:release=120",
                "-ar",
                str(TARGET_SAMPLE_RATE),
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(stage1_path),
            ]
        )

        # Pass 2: Trim head/tail cleanly (+0.06s pad), enforce pause bounds, normalize active RMS.
        samples, rate = _load_wav_mono_f64(stage1_path)
        shaped, max_internal_s, coda_pause_s = _trim_and_shape_pauses(samples, rate, scene_id)
        normalized = _normalize_active_rms(shaped, rate)
        _save_wav_mono_s16(normalized, rate, stage2_path)

        # Pass 3: Brickwall true-peak ceiling at -1.5 dBFS via FFmpeg alimiter.
        limit_lin = 10.0 ** (PEAK_CEILING_DBFS / 20.0)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        _run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(stage2_path),
                "-af",
                f"alimiter=limit={limit_lin:.6f}:level=false:attack=5:release=50",
                "-ar",
                str(TARGET_SAMPLE_RATE),
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(out_path),
            ]
        )

        mirror_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out_path, mirror_path)
        return measure_wav(out_path, max_internal_s=max_internal_s, coda_pause_s=coda_pause_s)
    finally:
        for tmp in (stage1_path, stage2_path):
            if tmp.exists():
                tmp.unlink()


def write_audio_manifest(
    manifest_path: Path,
    scenes: list[StoryboardScene],
    metrics_by_scene: dict[str, AudioMetrics],
    model_name: str,
    voice_name: str,
    audio_dir: Path,
) -> dict[str, Any]:
    """Write cumulative scene/chapter timings and loudness metrics to audio-manifest.json."""
    existing_music: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            prev = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(prev.get("music_and_sfx"), dict):
                existing_music = prev["music_and_sfx"]
        except (OSError, json.JSONDecodeError):
            existing_music = {}

    sting_path = audio_dir / "sting_outro.wav"
    sting_dur = 2.0
    if sting_path.is_file() and is_valid_wav(sting_path):
        sting_dur = measure_wav(sting_path).duration_s

    scene_entries: list[dict[str, Any]] = []
    chapter_map: dict[str, dict[str, Any]] = {}
    cursor_s = 0.0
    actual_wpms: list[float] = []
    spoken_total_s = 0.0

    for scene in scenes:
        m = metrics_by_scene.get(scene.scene_id)
        if scene.has_speech and m is not None:
            dur = m.duration_s
            actual_wpm = round((scene.word_count / dur) * 60.0, 1) if dur > 0 else 0.0
            actual_wpms.append(actual_wpm)
            spoken_total_s += dur
        elif not scene.has_speech:
            dur = sting_dur
            actual_wpm = None
        else:
            dur = scene.planned_duration_s
            actual_wpm = None

        start_s = round(cursor_s, 3)
        end_s = round(cursor_s + dur, 3)
        cursor_s = end_s

        entry: dict[str, Any] = {
            "scene_id": scene.scene_id,
            "chapter": scene.chapter,
            "title": scene.title,
            "audio_file": scene.audio_file,
            "has_speech": scene.has_speech,
            "planned_timestamp": scene.planned_timestamp,
            "planned_duration_s": scene.planned_duration_s,
            "duration_s": round(dur, 3),
            "delta_s": round(dur - scene.planned_duration_s, 3),
            "start_s": start_s,
            "end_s": end_s,
            "word_count": scene.word_count,
            "target_wpm": scene.target_wpm,
            "actual_wpm": actual_wpm,
            "measured": m is not None,
            "metrics": asdict(m) if m is not None else None,
            "spoken_text": scene.spoken_text,
        }
        scene_entries.append(entry)

        ch = chapter_map.setdefault(
            scene.chapter,
            {
                "chapter": scene.chapter,
                "subtitle": scene.chapter_subtitle,
                "scene_ids": [],
                "start_s": start_s,
                "end_s": end_s,
                "planned_duration_s": 0.0,
                "duration_s": 0.0,
                "word_count": 0,
            },
        )
        ch["scene_ids"].append(scene.scene_id)
        ch["end_s"] = end_s
        ch["planned_duration_s"] = round(ch["planned_duration_s"] + scene.planned_duration_s, 3)
        ch["duration_s"] = round(ch["end_s"] - ch["start_s"], 3)
        ch["word_count"] += scene.word_count

    chapters_list = list(chapter_map.values())
    for ch in chapters_list:
        ch_dur = ch["duration_s"]
        ch["actual_wpm"] = round((ch["word_count"] / ch_dur) * 60.0, 1) if ch_dur > 0 else 0.0

    total_words = sum(s.word_count for s in scenes)
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "source_storyboard": "video-demo/storyboard.md",
        "audio_root": str(audio_dir),
        "tts": {
            "provider": "google-genai",
            "model": model_name,
            "voice": voice_name,
            "sample_rate_hz": TARGET_SAMPLE_RATE,
            "channels": 1,
            "bit_depth": 16,
            "target_active_rms_dbfs": TARGET_ACTIVE_RMS_DBFS,
            "peak_ceiling_dbfs": PEAK_CEILING_DBFS,
        },
        "totals": {
            "total_scenes": len(scenes),
            "spoken_scenes": sum(1 for s in scenes if s.has_speech),
            "measured_spoken_scenes": len(metrics_by_scene),
            "total_words": total_words,
            "planned_total_duration_s": round(sum(s.planned_duration_s for s in scenes), 3),
            "actual_spoken_duration_s": round(spoken_total_s, 3),
            "sting_duration_s": round(sting_dur, 3),
            "actual_total_duration_s": round(cursor_s, 3),
            "overall_wpm": (
                round((total_words / cursor_s) * 60.0, 1) if cursor_s > 0 else 0.0
            ),
            "spoken_wpm": (
                round((total_words / spoken_total_s) * 60.0, 1) if spoken_total_s > 0 else 0.0
            ),
            "min_scene_wpm": min(actual_wpms) if actual_wpms else None,
            "max_scene_wpm": max(actual_wpms) if actual_wpms else None,
        },
        "chapters": chapters_list,
        "scenes": scene_entries,
        "music_and_sfx": existing_music,
    }

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate and master Dodaios demo voiceover WAVs via Gemini TTS."
    )
    parser.add_argument("--storyboard", type=Path, default=DEFAULT_STORYBOARD)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--audio-dir", type=Path, default=DEFAULT_AUDIO_DIR)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--voice", default=DEFAULT_VOICE)
    parser.add_argument(
        "--only",
        nargs="+",
        help="Optional list of scene IDs to generate (e.g. --only scene_01 scene_23).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Regenerate raw TTS audio even if a valid raw WAV already exists.",
    )
    parser.add_argument(
        "--reprocess-only",
        action="store_true",
        help="Skip TTS API calls and only re-master/re-measure existing raw WAVs.",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.2,
        help="Seconds to pause between Gemini TTS requests to stay within RPM quotas.",
    )
    parser.add_argument(
        "--api-key-env",
        default=None,
        help="Optional environment variable name holding the Google AI Studio API key.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse storyboard and print scene/word counts without calling APIs or ffmpeg.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    scenes = parse_storyboard(args.storyboard)
    spoken_scenes = [s for s in scenes if s.has_speech]
    print(
        f"Parsed {len(scenes)} scenes ({len(spoken_scenes)} spoken, "
        f"{sum(s.word_count for s in spoken_scenes)} words) from {args.storyboard.name}",
        flush=True,
    )

    if args.dry_run:
        for s in scenes:
            print(
                f"  {s.scene_id} [{s.chapter}] {s.planned_duration_s:4.0f}s "
                f"{s.word_count:3d}w -> {s.audio_file}"
            )
        return 0

    selected_ids = set(args.only) if args.only else {s.scene_id for s in spoken_scenes}
    unknown = selected_ids - {s.scene_id for s in spoken_scenes}
    if unknown:
        raise ValueError(f"Unknown or non-spoken scene IDs: {sorted(unknown)}")

    raw_dir = args.audio_dir / "raw"
    proc_dir = args.audio_dir / "processed"
    raw_dir.mkdir(parents=True, exist_ok=True)
    proc_dir.mkdir(parents=True, exist_ok=True)

    client: Any = None
    if not args.reprocess_only:
        needs_api = any(
            args.force or not is_valid_wav(raw_dir / s.audio_file)
            for s in spoken_scenes
            if s.scene_id in selected_ids
        )
        if needs_api:
            var_name, api_key = resolve_api_key(args.api_key_env)
            print(f"API credential ({var_name}): present", flush=True)
            from google import genai
            from google.genai import types

            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(api_version="v1beta"),
            )

    metrics_by_scene: dict[str, AudioMetrics] = {}
    api_calls = 0

    for scene in spoken_scenes:
        raw_path = raw_dir / scene.audio_file
        out_path = args.audio_dir / scene.audio_file
        mirror_path = proc_dir / scene.audio_file

        if scene.scene_id in selected_ids:
            if not args.reprocess_only and (args.force or not is_valid_wav(raw_path)):
                if api_calls > 0 and args.delay > 0:
                    time.sleep(args.delay)
                print(
                    f"[tts] {scene.scene_id} ({scene.word_count}w, target "
                    f"{scene.planned_duration_s:.0f}s) -> {args.model} / {args.voice}",
                    flush=True,
                )
                sr = synthesize_scene_raw(client, args.model, args.voice, scene, raw_path)
                api_calls += 1
                print(f"      raw saved ({sr} Hz PCM -> {raw_path.stat().st_size:,} B)", flush=True)
            elif not is_valid_wav(raw_path):
                raise FileNotFoundError(f"Missing raw WAV for {scene.scene_id}: {raw_path}")

            metrics = master_voiceover_wav(raw_path, out_path, mirror_path, scene.scene_id)
            metrics_by_scene[scene.scene_id] = metrics
            wpm = (scene.word_count / metrics.duration_s) * 60.0
            coda_note = (
                f", coda_pause={metrics.coda_pause_s:.2f}s"
                if metrics.coda_pause_s is not None
                else ""
            )
            print(
                f"[ok]  {scene.scene_id}: {metrics.duration_s:5.2f}s "
                f"(plan {scene.planned_duration_s:4.1f}s) | {wpm:5.1f} WPM | "
                f"active {metrics.active_rms_dbfs:5.1f} dBFS | "
                f"peak {metrics.max_volume_dbfs:5.1f} dBFS | "
                f"max_gap {metrics.max_internal_silence_s:.2f}s{coda_note}",
                flush=True,
            )
        elif is_valid_wav(out_path):
            metrics_by_scene[scene.scene_id] = measure_wav(out_path)

    manifest = write_audio_manifest(
        manifest_path=args.manifest,
        scenes=scenes,
        metrics_by_scene=metrics_by_scene,
        model_name=args.model,
        voice_name=args.voice,
        audio_dir=args.audio_dir,
    )
    totals = manifest["totals"]
    print(
        f"\nManifest updated: {args.manifest} "
        f"({totals['measured_spoken_scenes']}/{totals['spoken_scenes']} spoken measured, "
        f"total={totals['actual_total_duration_s']:.2f}s, "
        f"spoken_wpm={totals['spoken_wpm']:.1f})",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
