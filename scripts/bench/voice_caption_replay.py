"""Time local PCM through the subscription bridge and desktop caption component.

Run from the checkout being measured. No microphone, provider credentials or
remote recognizer. The test substitutes a local decoder and simulated terminal
for the subscription client. The annotated end is the end of the WAV, so this
does not measure provider endpointing. See docs/voice-caption-replay.md.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import re
import sys
import tempfile
import textwrap
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))

from dodaios.core.bus import EventBus
from dodaios.core.events import VoiceTranscriptUpdated
from dodaios.live.antigravity_handoff import _follow, _Screen
from dodaios.plugins.stt.fwhisper import FasterWhisperProvider
from dodaios.speech import stt_dictionary
from dodaios.speech.google_call_audio import CallAudio
from dodaios.speech.google_call_captions import CallCaptions
from dodaios.speech.google_call_hangup import GoogleCallHangup
from tests.fakes.fake_call_audio import FakeCallClient, FakeCallPipe


class Sample(NamedTuple):
    id: str
    audio_path: Path
    reference: str
    tags: tuple[str, ...]


def load_corpus(manifest: Path) -> list[Sample]:
    samples = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        path = manifest.parent / row["audio"]
        if row.get("sha256") and hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError(f"{path.name}: audio checksum mismatch")
        tags = tuple(row.get("tags", ()))
        samples.append(Sample(row["id"], path, row["reference"].strip(), tags))
    if not samples or len({s.id for s in samples}) != len(samples):
        raise ValueError("Supply a nonempty manifest with unique IDs.")
    return samples


def read_pcm16(item: Sample) -> tuple[bytes, float]:
    with wave.open(str(item.audio_path), "rb") as wav:
        if (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) != (16000, 2, 1):
            raise ValueError(f"{item.id}: expected mono 16 kHz PCM16")
        pcm = wav.readframes(wav.getnframes())
    return pcm, len(pcm) / 32000


def word_errors(reference: str, hypothesis: str) -> dict[str, int]:
    """Word-level Levenshtein alignment. Prefer substitutions on equal cost."""
    expected, actual = (re.findall(r"[\w']+", s.lower()) for s in (reference, hypothesis))
    previous = [(0, 0, col) for col in range(len(actual) + 1)]
    for i, word in enumerate(expected, 1):
        current = [(0, i, 0)]
        for j, heard in enumerate(actual, 1):
            diag, above, left = previous[j - 1], previous[j], current[-1]
            current.append(diag if word == heard else min(
                (diag[0] + 1, diag[1], diag[2]),
                (above[0], above[1] + 1, above[2]),
                (left[0], left[1], left[2] + 1),
                key=sum,
            ))
        previous = current
    sub, deleted, inserted = previous[-1]
    return dict(words=len(expected), substitutions=sub, deletions=deleted, insertions=inserted)


def now() -> float:
    return time.perf_counter() * 1000


def useful(reference: str, text: str) -> bool:
    """A partial needs at least two consecutive correct words."""
    words = re.findall(r"\w+", reference.casefold())
    pairs = set(zip(words, words[1:], strict=False))
    heard = re.findall(r"\w+", text.casefold())
    return any(pair in pairs for pair in zip(heard, heard[1:], strict=False))


def summary(rows: list[dict]) -> dict:
    speech = [row for row in rows if row["words"]]
    words = sum(row["words"] for row in speech)
    totals = {k: sum(r[k] for r in speech) for k in ("substitutions", "deletions", "insertions")}

    def p95(key: str) -> float | None:
        values = sorted(r[key] for r in speech if r[key] is not None)
        return round(values[math.ceil(0.95 * len(values)) - 1], 1) if values else None

    return {
        "speech": len(speech), "words": words, **totals,
        "wer": sum(totals.values()) / words if words else None,
        "missing_final": sum(r["final_ms"] is None for r in speech),
        "useful_partials": sum(r["partial_ms"] is not None for r in speech),
        "controls": len(rows) - len(speech),
        "false_positives": sum(r["false_positive"] for r in rows),
        "p95": {k: p95(k) for k in ("partial_ms", "decode_ms", "relay_ms", "paint_ms", "final_ms")},
    }


class Display:
    """Replay the two terminal states and observe the actual rendered user row."""

    def __init__(self, page) -> None:
        self.page = page
        self.screen = _Screen()
        self.events: list[tuple[float, str]] = []
        self.paints: list[tuple[float, str]] = []
        bus = EventBus()
        bus.subscribe(VoiceTranscriptUpdated, self.publish)
        pipe = SimpleNamespace(_brain=SimpleNamespace(reply_language="auto"))
        self.control = GoogleCallHangup(pipe, CallCaptions(bus.publish, "offline"), "auto")

    async def publish(self, event: VoiceTranscriptUpdated) -> None:
        if event.role != "user":
            return
        self.events.append((now(), event.text))
        fields = ("session_id", "segment_id", "role", "text", "start_ms", "end_ms", "revision")
        await self.page.evaluate(
            "data => window.reportProbe(data)", {k: getattr(event, k) for k in fields},
        )

    async def observe(self, heard: str, line: str, answer: str) -> None:
        await self.control.observe_words(heard, line, answer, desk=None)

    async def draw(self, state: str, line: str = "") -> None:
        parts = ["Started voice chat"]
        if line.strip():
            first, *rest = textwrap.wrap(
                line, width=108, break_long_words=False, break_on_hyphens=False,
            )
            parts.append("> " + first)
            parts.extend("\x1b[1;34m  " + s + "\x1b[0m" for s in rest)
        parts.append(f"● Live 00:01 · {state} · f6 mute · esc hang up")
        chunk = "\x1b[2J\x1b[H" + "\r\n".join(parts)
        self.screen.reply(chunk)
        await self.screen.output("", chunk)

    async def finish(self, final: str) -> tuple[float, str]:
        ready = now()
        await self.draw("thinking", final)
        while now() - ready < 1250:
            if self.events and self.paints:
                emitted, expected = self.events[-1]
                painted, actual = self.paints[-1]
                if painted >= emitted >= ready and expected == actual:
                    return ready, actual
                if now() - ready > 260 and final and expected == actual == final:
                    return ready, actual
            if not final and now() - ready > 260:
                break
            await asyncio.sleep(0.01)
        return ready, ""


async def feed(pipe: FakeCallPipe, pcm: bytes, start: float) -> float:
    for offset in range(0, len(pcm), 320):
        due = start + min(offset + 320, len(pcm)) / 32
        await asyncio.sleep(max(0.0, due - now()) / 1000)
        pipe.microphone.say(pcm[offset:offset + 320])
    return now()


async def measure(item: Sample, display: Display, engine, lead_ms: int) -> dict:
    pcm, duration = read_pcm16(item)
    if duration < 0.4:
        raise ValueError(f"{item.id}: supply at least 400 ms of audio")
    cut = min(len(pcm) - 6400, 64000)
    await display.page.evaluate("window.resetProbe()")
    await display.draw("listening")
    pipe = FakeCallPipe()
    desk = CallAudio(pipe, interruptions=False)
    client = FakeCallClient(await desk.start())
    follow = asyncio.create_task(_follow(display.screen, None, words=display.observe))
    sender = None
    try:
        await client.open_microphone()
        await asyncio.wait_for(desk.server.taken.wait(), 2)
        desk.open = True
        start = now()
        sender = asyncio.create_task(feed(pipe, pcm, start))
        prefix = await client.heard(cut, 4)
        partial = await engine.transcribe_pcm(prefix)
        if partial.text:
            await display.draw("You: " + partial.text[-62:])
        delivered = prefix + await client.heard(len(pcm) - cut, duration + 2)
        end = await sender
        if delivered != pcm:
            index = next(i for i, b in enumerate(pcm) if delivered[i] != b)
            offset = index // 320 * 320
            gap = delivered[offset:offset + 3200] == bytes(3200)
            raise RuntimeError(
                f"{item.id}: PCM mismatch at {index / 32:.1f} ms, silence block={gap}"
            )
        decoding = now()
        final = await engine.transcribe_pcm(delivered)
        decoded = now()
        partials = [t for t, s in display.paints if t < end and useful(item.reference, s)]
        ready, text = await display.finish(final.text)
        errors = word_errors(item.reference, text)
        return {
            "id": item.id, "sha256": hashlib.sha256(item.audio_path.read_bytes()).hexdigest(),
            "tags": item.tags, **errors,
            "false_positive": bool(not item.reference and display.events),
            "partial_ms": partials[0] - start - lead_ms if partials else None,
            "decode_ms": decoded - decoding,
            "relay_ms": max(0, display.events[-1][0] - ready) if text else None,
            "paint_ms": max(0, display.paints[-1][0] - ready) if text else None,
            "final_ms": max(0, display.paints[-1][0] - end) if text else None,
        }
    finally:
        if sender is not None and not sender.done():
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
        await client.close()
        await desk.stop()
        await desk.server.close()
        await display.screen.closed("", 0)
        await follow


async def run(args: argparse.Namespace) -> None:
    from playwright.async_api import async_playwright

    corpus = load_corpus(args.manifest)
    engine = FasterWhisperProvider(
        model=str(args.model_dir.resolve(strict=True)), device=args.device,
        compute_type=args.compute_type, language=args.language, beam_size=args.beam, cpu_threads=2,
    )
    await engine.transcribe_pcm(read_pcm16(load_corpus(args.warmup)[0])[0])
    rows = []
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.route("**/*", lambda route: route.fulfill(
            body="<html><body><main></main></body></html>", content_type="text/html",
        ))
        await page.goto("http://127.0.0.1/")
        await page.add_script_tag(path=str(args.bundle))
        display = Display(page)

        def acknowledge(value: list) -> None:
            display.paints.append((now(), value[1]))

        await page.expose_function("acknowledge", acknowledge)
        for item in corpus:
            display = Display(page)
            rows.append(await measure(item, display, engine, args.lead_ms))
            print(item.id, rows[-1]["final_ms"], flush=True)
        await browser.close()
    tags = sorted({tag for row in rows for tag in row["tags"]})
    report = {
        "manifest_sha256": hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
        "device": args.device, "compute_type": args.compute_type, "language": args.language,
        "beam": args.beam, "lead_ms": args.lead_ms, "summary": summary(rows), "items": rows,
        "load_workers": args.load_workers,
        "subsets": {tag: summary([r for r in rows if tag in r["tags"]]) for tag in tags},
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))


def _cpu_load(stop: threading.Event) -> None:
    """Fixed-size hashing releases the GIL so load is outside the serving loop."""
    data = bytes(256 * 1024)
    while not stop.is_set():
        hashlib.sha256(data).digest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "warmup", "model-dir", "bundle", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--compute-type", default="int8")
    parser.add_argument("--language", default="auto")
    search = parser.add_mutually_exclusive_group()
    search.add_argument("--beam", type=int, default=5)
    search.add_argument("--provider-defaults", action="store_true",
                        help="Measure the provider's automatic voice policy instead of beam 5.")
    parser.add_argument("--load-workers", type=int, choices=range(9), default=0,
                        help="Background CPU workers for a reproducible contention test.")
    parser.add_argument("--lead-ms", type=int, default=0)
    args = parser.parse_args()
    if args.provider_defaults:
        args.beam = None
    stop = threading.Event()
    workers = [threading.Thread(target=_cpu_load, args=(stop,), daemon=True)
               for _ in range(args.load_workers)]
    with tempfile.TemporaryDirectory() as root, patch.object(
        stt_dictionary, "stt_dictionary_path", return_value=Path(root) / "empty.json",
    ):
        try:
            for worker in workers:
                worker.start()
            asyncio.run(run(args))
        finally:
            stop.set()
            for worker in workers:
                if worker.is_alive():
                    worker.join()


if __name__ == "__main__":
    main()
