"""Command definitions: voice language.

Split mechanically out of ``dodaios.commands.registry._build_registry``; the order of
the assembled registry is pinned by tests/unit/commands/test_registry_snapshot.py.
"""
from __future__ import annotations

from dodaios.commands.registry import (
    AppCommand,
    _str_param,
)
from dodaios.i18n.locales import REPLY_LANGUAGE_CHOICES


def build() -> tuple[AppCommand, ...]:
    return (
        AppCommand(
            id="reply-language-set",
            title="Set reply language",
            description=(
                "Pin the language Dodaios answers in (auto follows the spoken "
                "language)."
            ),
            method="PUT",
            path="/api/settings/reply-language",
            params={
                "type": "object",
                "properties": {
                    "language": _str_param(
                        "Reply language.", enum=list(REPLY_LANGUAGE_CHOICES)
                    ),
                    "persist": {
                        "type": "boolean", "default": True,
                        "description": "Persist as boot default.",
                    },
                },
                "required": ["language"],
            },
            ui_section="languages",
            voice_aliases={
                "de": ("antworte ab jetzt auf englisch",),  # i18n-allow: input vocab
                "en": ("answer in german from now on",),
                "es": ("responde en inglés a partir de ahora",),  # i18n-allow: input vocab
                "pt": (  # i18n-allow: input vocab
                    "responde em inglês a partir de agora",  # i18n-allow: input vocab
                    "responde em português",  # i18n-allow: input vocab
                    "fala português",  # i18n-allow: input vocab
                    "fala comigo em português",  # i18n-allow: input vocab
                ),
                "it": ("rispondi in italiano d'ora in poi", "rispondi in tedesco"),  # i18n-allow: input vocab
                "fr": ("réponds en français à partir de maintenant", "réponds en allemand"),  # i18n-allow: input vocab
                "ru": ("отвечай по-русски с этого момента", "отвечай на немецком"),  # i18n-allow: input vocab
                "tr": ("bundan sonra türkçe cevap ver", "almanca cevap ver"),  # i18n-allow: input vocab
                "ja": ("これからは日本語で答えて", "ドイツ語で返事して"),  # i18n-allow: input vocab
            },
        ),
        AppCommand(
            id="wake-word-get",
            title="Show wake word",
            description="Show the current wake word and wake-engine settings.",
            method="GET",
            path="/api/settings/wake-word",
            worker_allowed=True,
            ui_section="settings",
            voice_aliases={
                "de": ("wie lautet mein wake word",),  # i18n-allow: input vocab
                "en": ("what is my wake word",),
                "es": ("cuál es mi palabra de activación",),  # i18n-allow: input vocab
                "pt": ("qual é a minha palavra de ativação",),  # i18n-allow: input vocab
                "it": ("qual è la mia wake word",),  # i18n-allow: input vocab
                "fr": ("quel est mon wake word",),  # i18n-allow: input vocab
                "ru": ("какое у меня wake-слово",),  # i18n-allow: input vocab
                "tr": ("uyanma kelimem ne",),  # i18n-allow: input vocab
                "ja": ("ウェイクワードは何？",),  # i18n-allow: input vocab
            },
        ),
        AppCommand(
            id="wake-word-set",
            title="Change wake word",
            description="Set the phrase that wakes Dodaios up.",
            method="PUT",
            path="/api/settings/wake-word",
            params={
                "type": "object",
                "properties": {
                    "phrase": _str_param(
                        "The new wake phrase.", min_length=1, max_length=64
                    ),
                },
                "required": ["phrase"],
            },
            ui_section="settings",
            voice_aliases={
                "de": ("ändere mein wake word zu nova",),  # i18n-allow: input vocab
                "en": ("change my wake word to nova",),
                "es": ("cambia mi palabra de activación a nova",),  # i18n-allow: input vocab
                "pt": ("muda a minha palavra de ativação para nova",),  # i18n-allow: input vocab
                "it": ("cambia la mia wake word in nova",),  # i18n-allow: input vocab
                "fr": ("change mon wake word en nova",),  # i18n-allow: input vocab
                "ru": ("смени моё wake-слово на nova",),  # i18n-allow: input vocab
                "tr": ("uyanma kelimemi nova yap",),  # i18n-allow: input vocab
                "ja": ("ウェイクワードを nova に変更して",),  # i18n-allow: input vocab
            },
        ),
        AppCommand(
            id="tts-volume-set",
            title="Set voice volume",
            description="Set the text-to-speech output volume (0.0 to 1.0).",
            method="PUT",
            path="/api/settings/tts-volume",
            params={
                "type": "object",
                "properties": {
                    "volume": {
                        "type": "number", "minimum": 0.0, "maximum": 1.0,
                        "description": "Output volume between 0.0 and 1.0.",
                    },
                    "persist": {
                        "type": "boolean", "default": True,
                        "description": "Persist as boot default.",
                    },
                },
                "required": ["volume"],
            },
            ui_section="settings",
            voice_aliases={
                "de": ("stell die lautstärke auf 50 prozent",),  # i18n-allow: input vocab
                "en": ("set the voice volume to 50 percent",),
                "es": ("pon el volumen de la voz al 50 por ciento",),  # i18n-allow: input vocab
                "pt": ("põe o volume da voz a 50 por cento",),  # i18n-allow: input vocab
                "it": ("imposta il volume della voce al 50 per cento",),  # i18n-allow: input vocab
                "fr": ("règle le volume de la voix à 50 pour cent",),  # i18n-allow: input vocab
                "ru": ("установи громкость голоса на 50 процентов",),  # i18n-allow: input vocab
                "tr": ("ses seviyesini yüzde 50 yap",),  # i18n-allow: input vocab
                "ja": ("音声の音量を50パーセントにして",),  # i18n-allow: input vocab
            },
        ),
    )
