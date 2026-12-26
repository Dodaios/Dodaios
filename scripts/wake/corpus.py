"""Generate synthetic speech in a separate, training-only eSpeak NG process."""

from __future__ import annotations

import argparse
import ctypes as c
from pathlib import Path

import espeakng_loader
import numpy as np
from scipy.signal import resample_poly

# Fixed prompts are speech-recognition vocabulary. Do not mix voice variants
# across splits, even across languages. No downloaded voices or recordings.
TRAIN = ("m1", "m2", "m4", "m5", "m7", "f1", "f2", "f4")
DEV = ("m3", "f3")
TEST = ("m6", "f5", "croak", "whisper")
TARGETS = ("Dodaios", "Do daios", "Do dai os")
CLOSE = (
    "adios",
    "dodos",
    "Dora",
    "Daten",
    "do this",
    "diodes",
    "dahlias",
    "Tobias",
    "Dodo",
    "Daedalus",
    "do the most",
    "today",
    "Darius",
    "da ist",
    "Tadeus",
    "daios",
    "Dodai",
    "Daos",
    "Doritos",
    "Dorais",
    "do the dishes",
    "Dodaium",
    "Dominos",
    "Audios",
    "Dieter",
    "to the house",
    "do that",
    "Tokios",
    "Dallas",
    "tomatoes",
    "de dos",
    "Buenos días",
    "Radios",
)
OTHER = (
    "come here",
    "listen to me",
    "good afternoon",
    "what time is it",
    "tomorrow morning",
    "hey computer",
    "hallo",
    "start",
    "thank you",
    "the door is open",
    "I am going home",
    "turn on the light",
    "no",
    "das ist alles",  # i18n-allow: negative speech-recognition vocabulary
    "da ist es",
    "schon wieder",
    "ab heute",
    "bitte",
    "por favor",
    "danke",
    "okay",
    "my headphones",
    "how do you do",
    "stop",
    "ein anderes Wort",
    "we can do it",
    "hello everyone",
    "hello world",
    "hey Jarvis",
    "assistant",
    "music",
    "the weather",
)
TEST_CLOSE = (
    "Dorian",
    "do they know",
    "do you know",
    "da draußen",  # i18n-allow: negative speech-recognition vocabulary
    "Tobajos",
    "Donaus",
    "Odysseus",
    "Dominios",
    "dodecahedron",
    "Dorado",
    "Dodeka",
    "Daios",
    "Adiós",
    "do the house",
    "da war es",
    "Matthäus",  # i18n-allow: negative speech-recognition vocabulary
    "Dodos",
    "Radios",
    "Thaddäus",  # i18n-allow: negative speech-recognition vocabulary
    "to die for",
)
TEST_OTHER = (
    "wie spät ist es",  # i18n-allow: negative speech-recognition vocabulary
    "bring me the newspaper",
    "where are my keys",
    "tell me a joke",
    "mach das Licht an",
    "hola buenos días",
    "danke schön",  # i18n-allow: negative speech-recognition vocabulary
    "es geht los",
    "where is my phone",
    "I would like some water",
)


def render(out: Path, split: str) -> None:
    synth = espeakng_loader.load_library()
    rate = synth.espeak_Initialize(2, 0, espeakng_loader.get_data_path().encode(), 0)
    if rate != 22050:
        raise RuntimeError(f"Unexpected synthesizer rate {rate}")
    synth.espeak_ng_SetRandSeed(20261212)
    chunks: list[bytes] = []

    @c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_int, c.c_void_p)
    def capture(ptr: int, length: int, _events: int) -> int:
        if length:
            chunks.append(c.string_at(ptr, 2 * length))
        return 0

    synth.espeak_SetSynthCallback(capture)
    variants = {"train": TRAIN, "dev": DEV, "test": TEST}[split]
    prompts = (TARGETS, TEST_CLOSE, TEST_OTHER) if split == "test" else (TARGETS, CLOSE, OTHER)
    rng = np.random.default_rng(132)
    clips = {}
    for variant in variants:
        for language in ("de", "en-us", "es", "it"):
            voice = f"{language}+{variant}"
            if synth.espeak_SetVoiceByName(voice.encode()):
                raise ValueError(voice)
            for label, words in zip(("target", "close", "other"), prompts, strict=True):
                for i, word in enumerate(words):
                    for j in range(8 if label == "target" else 1):
                        chunks.clear()
                        synth.espeak_SetParameter(1, int(rng.integers(126, 201)), 0)
                        synth.espeak_SetParameter(3, int(rng.integers(32, 70)), 0)
                        text = word.encode("utf-8")
                        if synth.espeak_Synth(text, len(text) + 1, 0, 1, 0, 1, None, None):
                            raise RuntimeError(f"Synthesis failed for {voice}")
                        audio = np.frombuffer(b"".join(chunks), "<i2").astype(np.float32)
                        audio = resample_poly(audio, 320, 441)
                        audio /= np.max(np.abs(audio))
                        active = np.flatnonzero(np.abs(audio) > 0.015)
                        clips[f"{label}_{voice}_{i}_{j}"] = audio[active[0] : active[-1] + 1]
    np.savez(out, **clips)
    print(split, len(clips), "clips", variants)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=["train", "dev", "test"])
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(args.output, args.split)
