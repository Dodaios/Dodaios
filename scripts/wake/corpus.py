"""Generate synthetic speech in a separate, training-only eSpeak NG process."""

from __future__ import annotations

import argparse
import ctypes as c
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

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
    # Original v1 near-miss vocabulary (keep index 0 = "adios" for CI fixture).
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
    # Expanded v2 near-miss words & short phrases (disjoint from TEST_CLOSE).
    "BIOS",
    "iOS",
    "chaos",
    "videos",
    "studios",
    "patios",
    "scenarios",
    "portfolios",
    "tattoos",
    "tornadoes",
    "mosquitoes",
    "echoes",
    "heroes",
    "zeroes",
    "photos",
    "autos",
    "modems",
    "models",
    "modus",
    "doodles",
    "noodles",
    "diagnose",
    "dialogue",
    "diagram",
    "diamond",
    "dinosaur",
    "diocese",
    "diorama",
    "odyssey",
    "do those",
    "do I owe",
    "those days",
    "two days ago",
    "both sides",
    "no bias",
    "so tired",
    "double dose",
    "overdose",
    "outdoors",
    "sideways",
    "nowadays",
    "total loss",
    "go buy those",
    "do it now",
    "daraus",  # i18n-allow: negative speech-recognition vocabulary
    "dazu",  # i18n-allow: negative speech-recognition vocabulary
    "danach",  # i18n-allow: negative speech-recognition vocabulary
    "damals",  # i18n-allow: negative speech-recognition vocabulary
    "davon",  # i18n-allow: negative speech-recognition vocabulary
    "dabei",  # i18n-allow: negative speech-recognition vocabulary
    "dagegen",  # i18n-allow: negative speech-recognition vocabulary
    "darüber",  # i18n-allow: negative speech-recognition vocabulary
    "dadurch",  # i18n-allow: negative speech-recognition vocabulary
    "doch aus",  # i18n-allow: negative speech-recognition vocabulary
    "du weißt",  # i18n-allow: negative speech-recognition vocabulary
    "du hast",  # i18n-allow: negative speech-recognition vocabulary
    "das Haus",  # i18n-allow: negative speech-recognition vocabulary
    "die Datei",  # i18n-allow: negative speech-recognition vocabulary
    "Dateien",  # i18n-allow: negative speech-recognition vocabulary
    "Dose",
    "Dosen",
    "Donau",
    "Dortmund",
    "Kommode",
    "Methode",
    "Episode",
    "Periode",
    "Tastatur",  # i18n-allow: negative speech-recognition vocabulary
    "Ladegerät",  # i18n-allow: negative speech-recognition vocabulary
    "todos",
    "modos",
    "nodos",
    "apodos",
    "codos",
    "dios",
    "doce",
    "donde",
    "cuando",
    "dado",
    "dedo",
    "duda",
    "addio",
    "dopo",
    "dove",
    "allora",
    "ancora",
    "spazio",
    "palazzo",
)
OTHER = (
    # Original v1 unrelated phrases (keep index 0 = "come here" for CI fixture).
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
    "schon wieder",  # i18n-allow: negative speech-recognition vocabulary
    "ab heute",  # i18n-allow: negative speech-recognition vocabulary
    "bitte",  # i18n-allow: negative speech-recognition vocabulary
    "por favor",
    "danke",  # i18n-allow: negative speech-recognition vocabulary
    "okay",
    "my headphones",
    "how do you do",
    "stop",
    "ein anderes Wort",  # i18n-allow: negative speech-recognition vocabulary
    "we can do it",
    "hello everyone",
    "hello world",
    "hey Jarvis",
    "assistant",
    "music",
    "the weather",
    # Expanded v2 conversational phrases across EN/DE/ES/IT for continuous & babble negatives.
    "open the settings menu",
    "close this window right now",
    "save the current file",
    "check the calendar for Tuesday",
    "send a short reply later",
    "we should test the latest build",
    "everything looks fine to me",
    "that sounds like a solid plan",
    "could you repeat the last part",
    "the meeting starts at three",
    "let me check my notes first",
    "I will call back after lunch",
    "please lower the speaker volume",
    "switch to the other monitor",
    "copy that line into the terminal",
    "where did the archive go",
    "the download finished already",
    "restart the local service now",
    "it took about twenty seconds",
    "nothing changed since yesterday",
    "there is plenty of disk space",
    "the network cable came loose",
    "try refreshing the browser tab",
    "we found a small typo here",
    "move the folder to the desktop",
    "print the summary on two pages",
    "the signal is much clearer now",
    "keep the microphone slightly closer",
    "write down the confirmation code",
    "zero one two three four",
    "five six seven eight nine",
    "ten twenty thirty forty fifty",
    "January February March April",
    "May June July August",
    "September October November December",
    "first second third fourth fifth",
    "north south east and west",
    "red blue green yellow orange",
    "coffee water juice milk bread",
    "table chair lamp desk shelf",
    "kannst du das kurz prüfen",  # i18n-allow: negative speech-recognition vocabulary
    "wir treffen uns um vier",  # i18n-allow: negative speech-recognition vocabulary
    "das klingt nach einem guten Plan",  # i18n-allow: negative speech-recognition vocabulary
    "schreib mir einfach später nochmal",  # i18n-allow: negative speech-recognition vocabulary
    "ich schaue gleich in den Kalender",  # i18n-allow: negative speech-recognition vocabulary
    "alles läuft stabil und schnell",  # i18n-allow: negative speech-recognition vocabulary
    "bitte öffne das nächste Kapitel",  # i18n-allow: negative speech-recognition vocabulary
    "die Datei liegt im selben Ordner",  # i18n-allow: negative speech-recognition vocabulary
    "wir müssen das noch testen",  # i18n-allow: negative speech-recognition vocabulary
    "der Ton war eben etwas leise",  # i18n-allow: negative speech-recognition vocabulary
    "wo sind die neuen Unterlagen",  # i18n-allow: negative speech-recognition vocabulary
    "heute Nachmittag habe ich Zeit",  # i18n-allow: negative speech-recognition vocabulary
    "das Fenster war noch offen",  # i18n-allow: negative speech-recognition vocabulary
    "vielen Dank für die schnelle Antwort",  # i18n-allow: negative speech-recognition vocabulary
    "sag mir Bescheid wenn es klappt",  # i18n-allow: negative speech-recognition vocabulary
    "die Verbindung ist wieder stabil",  # i18n-allow: negative speech-recognition vocabulary
    "speichere bitte alle offenen Tabs",  # i18n-allow: negative speech-recognition vocabulary
    "wir starten direkt nach der Pause",  # i18n-allow: negative speech-recognition vocabulary
    "das Problem trat gestern Abend auf",  # i18n-allow: negative speech-recognition vocabulary
    "null eins zwei drei vier",  # i18n-allow: negative speech-recognition vocabulary
    "fünf sechs sieben acht neun",  # i18n-allow: negative speech-recognition vocabulary
    "Montag Dienstag Mittwoch Donnerstag",  # i18n-allow: negative speech-recognition vocabulary
    "Freitag Samstag Sonntag Wochenende",  # i18n-allow: negative speech-recognition vocabulary
    "buenas tardes como estas hoy",
    "necesito revisar el informe ahora",
    "vamos a empezar en cinco minutos",
    "puedes enviar el mensaje luego",
    "todo funciona muy bien aqui",
    "cierra la ventana por favor",
    "el proyecto esta casi listo",
    "nos vemos manana por la tarde",
    "abre el documento principal",
    "uno dos tres cuatro cinco",
    "seis siete ocho nueve diez",
    "buongiorno come va oggi",
    "dobbiamo controllare questo file",
    "iniziamo subito la riunione",
    "puoi ripetere quella frase",
    "funziona tutto molto bene",
    "chiudi la finestra per favore",
    "il progetto e quasi pronto",
    "ci vediamo domani mattina",
    "apri il documento principale",
    "uno due tre quattro cinque",
    "sei sette otto nove dieci",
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
    "mach das Licht an",  # i18n-allow: negative speech-recognition vocabulary
    "hola buenos días",
    "danke schön",  # i18n-allow: negative speech-recognition vocabulary
    "es geht los",
    "where is my phone",
    "I would like some water",
)


_MAX_ESPEAK_DATA_PATH_BYTES = 100
_SYNTH_CALLBACK = c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_int, c.c_void_p)
_NULL_SYNTH_CALLBACK = _SYNTH_CALLBACK()


@contextmanager
def _espeak_data_dir(raw_path: str) -> Iterator[str]:
    """Keep the path passed to espeak_Initialize under eSpeak NG's 160-byte buffer."""
    raw_len = len(raw_path.encode("utf-8"))
    if raw_len < _MAX_ESPEAK_DATA_PATH_BYTES:
        yield raw_path
        return
    if os.name != "posix":
        raise RuntimeError(
            f"eSpeak NG data path exceeds {_MAX_ESPEAK_DATA_PATH_BYTES} UTF-8 bytes "
            f"({raw_len} B) and symlink shortening requires POSIX"
        )
    with tempfile.TemporaryDirectory(prefix="esp_") as default_tmp:
        link = Path(default_tmp) / "espeak-ng-data"
        if len(str(link).encode("utf-8")) < _MAX_ESPEAK_DATA_PATH_BYTES:
            os.symlink(raw_path, link)
            yield str(link)
            return
    with tempfile.TemporaryDirectory(prefix="esp_", dir="/tmp") as short_tmp:  # noqa: S108
        link = Path(short_tmp) / "espeak-ng-data"
        short_len = len(str(link).encode("utf-8"))
        if short_len >= _MAX_ESPEAK_DATA_PATH_BYTES:
            raise RuntimeError(
                f"Shortened eSpeak NG data path still exceeds {_MAX_ESPEAK_DATA_PATH_BYTES} "
                f"UTF-8 bytes ({short_len} B)"
            )
        os.symlink(raw_path, link)
        yield str(link)


def _configure_espeak_api(synth: Any) -> None:
    """Declare explicit ctypes signatures for every eSpeak NG symbol used here."""
    synth.espeak_Initialize.argtypes = [c.c_int, c.c_int, c.c_char_p, c.c_int]
    synth.espeak_Initialize.restype = c.c_int
    synth.espeak_ng_SetRandSeed.argtypes = [c.c_long]
    synth.espeak_ng_SetRandSeed.restype = None
    synth.espeak_SetSynthCallback.argtypes = [_SYNTH_CALLBACK]
    synth.espeak_SetSynthCallback.restype = None
    synth.espeak_SetVoiceByName.argtypes = [c.c_char_p]
    synth.espeak_SetVoiceByName.restype = c.c_int
    synth.espeak_SetParameter.argtypes = [c.c_int, c.c_int, c.c_int]
    synth.espeak_SetParameter.restype = c.c_int
    synth.espeak_Synth.argtypes = [
        c.c_char_p,
        c.c_size_t,
        c.c_uint,
        c.c_int,
        c.c_uint,
        c.c_uint,
        c.c_void_p,
        c.c_void_p,
    ]
    synth.espeak_Synth.restype = c.c_int
    synth.espeak_Terminate.argtypes = []
    synth.espeak_Terminate.restype = c.c_int


def render(out: Path, split: str) -> None:
    synth = espeakng_loader.load_library()
    _configure_espeak_api(synth)
    with _espeak_data_dir(espeakng_loader.get_data_path()) as data_path:
        rate = synth.espeak_Initialize(2, 0, data_path.encode("utf-8"), 0)
        if rate != 22050:
            raise RuntimeError(f"Unexpected synthesizer rate {rate}")
        try:
            synth.espeak_ng_SetRandSeed(20261212)
            chunks: list[bytes] = []

            @_SYNTH_CALLBACK
            def capture(ptr: int | None, length: int, _events: int | None) -> int:
                if ptr and length > 0:
                    chunks.append(c.string_at(ptr, 2 * length))
                return 0

            synth.espeak_SetSynthCallback(capture)
            variants = {"train": TRAIN, "dev": DEV, "test": TEST}[split]
            prompts = (
                (TARGETS, TEST_CLOSE, TEST_OTHER) if split == "test" else (TARGETS, CLOSE, OTHER)
            )
            target_repeats = 12 if split == "train" else 8
            rng = np.random.default_rng(132)
            clips = {}
            for variant in variants:
                for language in ("de", "en-us", "es", "it"):
                    voice = f"{language}+{variant}"
                    if synth.espeak_SetVoiceByName(voice.encode()):
                        raise ValueError(voice)
                    for label, words in zip(("target", "close", "other"), prompts, strict=True):
                        repeats = target_repeats if label == "target" else 1
                        for i, word in enumerate(words):
                            for j in range(repeats):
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
                                clips[f"{label}_{voice}_{i}_{j}"] = audio[
                                    active[0] : active[-1] + 1
                                ]
        finally:
            synth.espeak_SetSynthCallback(_NULL_SYNTH_CALLBACK)
            synth.espeak_Terminate()
    np.savez(out, **clips)
    print(split, len(clips), "clips", variants)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=["train", "dev", "test"])
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(args.output, args.split)
