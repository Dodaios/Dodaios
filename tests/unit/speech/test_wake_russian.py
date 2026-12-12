"""Russian and Unicode wake-word normalization, matching, Vosk fetch and plan resolution."""
from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

from dodaios.core.wake_constants import (
    normalize_phrase,
    normalize_phrase_for_match,
    phrase_core,
    phrase_core_for_match,
    resolve_vosk_model_path,
)
from dodaios.plugins.wake.vosk_kws_provider import sound_confirm
from dodaios.speech import wake_model_fetch as wmf
from dodaios.speech.wake_phrase import compile_wake_matcher, resolve_wake_plan


def _fake_ru_model_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("vosk-model-small-ru-0.22/am/final.mdl", b"x")
        zf.writestr("vosk-model-small-ru-0.22/conf/model.conf", b"y")
    return buf.getvalue()


def test_cyrillic_normalization_preserves_letters_and_folds_yo() -> None:
    assert normalize_phrase("Привет, Джарвис!") == ["привет", "джарвис"]
    assert normalize_phrase_for_match("Привет, Артём!") == ["привет", "артем"]
    # Distinct Cyrillic й stays й instead of collapsing onto и via NFKD.
    assert normalize_phrase_for_match("Эй, Окей!") == ["эй", "окей"]
    # Latin diacritics and sharp-s keep their existing folding.
    assert normalize_phrase_for_match("Grüß Café!") == ["gruss", "cafe"]  # i18n-allow


def test_russian_wake_prefixes_strip_from_core() -> None:
    for prefix in ("Привет", "Эй", "Окей", "Ок", "Алло", "Слушай"):
        assert phrase_core(f"{prefix}, Джарвис") == ["джарвис"]
        assert phrase_core_for_match(f"{prefix}, Артём") == ["артем"]


def test_russian_wake_matcher_requires_prefix_and_tolerates_yo() -> None:
    matcher = compile_wake_matcher("Привет, Артём")
    assert matcher.search("Привет, Артем!") is not None
    assert matcher.search("Эй, Артём, включи свет") is not None
    assert matcher.search("Слушай, Артём") is not None
    # Bare core word inside ordinary speech must stay silent.
    assert matcher.search("Я вчера видел Артём в офисе") is None


def test_russian_vosk_sound_confirm() -> None:
    assert sound_confirm("привет джарвис", "Привет Джарвис") is True
    assert sound_confirm("эй джарвис", "Привет Джарвис") is True
    assert sound_confirm("привет джарвисс", "Привет Джарвис") is True
    assert sound_confirm("сказал джарвис", "Привет Джарвис") is False


def test_russian_vosk_model_is_pinned_and_fetches(tmp_path: Path, monkeypatch) -> None:
    spec = wmf.VOSK_MODELS["ru"]
    assert spec.zip_name == "vosk-model-small-ru-0.22.zip"
    assert len(spec.sha256) == 64

    monkeypatch.setenv("JARVIS__MEMORY__DATA_DIR", str(tmp_path))
    data = _fake_ru_model_zip()
    monkeypatch.setitem(
        wmf.VOSK_MODELS,
        "ru",
        wmf.VoskModelSpec(
            zip_name="vosk-model-small-ru-0.22.zip",
            sha256=hashlib.sha256(data).hexdigest(),
        ),
    )

    def fake_get(url: str) -> bytes:
        assert url.endswith("vosk-model-small-ru-0.22.zip")
        return data

    out = wmf.ensure_vosk_model("ru-RU", data_dir=str(tmp_path), http_get=fake_get)
    assert out is not None
    assert wmf.vosk_model_present("ru", data_dir=str(tmp_path))
    resolved = resolve_vosk_model_path("ru")
    assert resolved is not None
    assert Path(resolved).name == "vosk-model-small-ru-0.22"


def test_resolve_wake_language_and_plan_for_russian(tmp_path: Path, monkeypatch) -> None:
    cfg = SimpleNamespace(
        trigger=SimpleNamespace(wake_word=SimpleNamespace(language="ru-RU")),
        stt=SimpleNamespace(language="en"),
        ui=SimpleNamespace(language="en"),
    )
    assert wmf.resolve_wake_language(cfg) == "ru"

    monkeypatch.setenv("JARVIS__MEMORY__DATA_DIR", str(tmp_path))
    model_dir = tmp_path / "wake_models" / "vosk" / "ru" / "vosk-model-small-ru-0.22"
    (model_dir / "am").mkdir(parents=True)
    ww_cfg = SimpleNamespace(
        phrase="Привет Джарвис",
        engine="auto",
        custom_model_path="",
        fuzzy_match_ratio=0.8,
    )
    plan = resolve_wake_plan(
        ww_cfg, local_whisper_available=True, language="ru", vosk_available=True
    )
    assert plan.engine == "vosk_kws"
    assert plan.wake_available is True
    assert plan.vosk_model_path == str(model_dir)
    assert plan.matcher.search("Привет, Джарвис!") is not None
