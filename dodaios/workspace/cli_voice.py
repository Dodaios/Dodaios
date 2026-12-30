"""The voice mode a coding CLI ships itself, and how to press its button.

Dodaios adds no voice engine here. The CLI's own process opens the microphone,
transcribes or talks on the person's own subscription, and draws its own state
in its own terminal. All a CLI's registry entry has to say is what a person
would type to start and stop it.

The feature lives in the interactive terminal UI of every CLI that has one, and
in none of their headless modes. A grid pane is such a terminal already; a chat
thread opens one on its own conversation (``dodaios.agent_chat.cli_voice``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

#: ``conversation``: the CLI listens and answers aloud. ``dictation``: speech
#: becomes text in the CLI's own prompt and the answer stays on screen.
VoiceMode = Literal["conversation", "dictation"]


@dataclass(frozen=True, slots=True)
class CliVoice:
    """How one CLI's built-in voice mode is started from its terminal.

    A key starts it where the CLI has one that does nothing else. A command is
    for the others: it needs an empty prompt box, because behind an unsent
    draft it would go out with the draft as a message.
    """

    mode: VoiceMode
    #: Slash command that starts it, or that arms ``start_key``. It must be
    #: safe to repeat, never a toggle.
    start_command: str = ""
    #: The key that starts it, as the bytes a terminal sends.
    start_key: str = ""
    #: The key that ends it; empty = the CLI has none.
    stop_key: str = ""
    #: What mutes the microphone and turns it on again: a key, or a slash command.
    mute: str = ""
    #: Dictation only: the keys that send what was said, one after the other.
    send_keys: tuple[str, ...] = ()
    #: What the CLI's screen shows while voice is on (regular expression). The
    #: start keys are toggles, so this decides whether to press one at all, and
    #: whether pressing it worked. A group named ``state`` is the CLI's own word
    #: for what it does (listening, speaking, muted).
    on_screen: str = ""
    #: The CLI's own sentences for "voice cannot start" (regular expression).
    #: The person is shown the CLI's line.
    refusal: str = ""
    #: First CLI version that has it; empty = every supported one.
    min_version: str = ""
    #: The voice mode to use when the CLI answers this one with ``missing``: it
    #: is not switched on for the person's account, or the CLI is older.
    instead: CliVoice | None = None
    missing: str = ""

    def options(self) -> tuple[CliVoice, ...]:
        """This voice mode, then the one that stands in for it."""
        return (self, self.instead) if self.instead is not None else (self,)

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "can_stop": bool(self.stop_key), "min_version": self.min_version}


def for_agent(agent: str) -> CliVoice | None:
    """The built-in voice mode of a registry entry, or ``None`` when it has none."""
    from dodaios.workspace.agents import get_agent

    spec = get_agent(agent)
    return spec.cli_voice if spec is not None else None


def describe(agent: str) -> dict[str, Any] | None:
    """What a client needs to draw the button; ``None`` = draw none."""
    voice = for_agent(agent) if agent else None
    return voice.to_dict() if voice is not None else None
