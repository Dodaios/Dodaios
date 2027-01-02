"""Who a brain turn comes from: the owner, or somebody in a chat channel."""

from __future__ import annotations

from collections import deque

from dodaios.core.chat_turn import current_chat_turn
from dodaios.core.protocols import BrainMessage

#: Source layers in which the owner speaks or types. An appshot parked for "the
#: next message" belongs to their next message, never to a scheduled task, a
#: background worker or somebody who writes in a chat channel.
_OWNER_LAYER_PREFIXES = ("speech", "ui.web", "ui.desktop")

#: Turns about a finished task or a dropped file: most of the text is its own.
RELAYED_LAYERS: frozenset[str] = frozenset({"ui.web.ws.mission_inject", "ui.drop"})

#: Channel conversations whose history is kept; the oldest goes first.
_MAX_CHANNEL_CHATS = 100


def takes_pending_appshot(source_layer: str | None) -> bool:
    turn = current_chat_turn.get()
    if turn is not None:  # a chat of the app: team agents and routines answer there, too
        return turn.persons_message
    layer = (source_layer or "").strip().lower()
    return layer.startswith(_OWNER_LAYER_PREFIXES) and layer not in RELAYED_LAYERS


def is_owners_words(text: str, source_layer: str | None) -> bool:
    """Whether ``text`` is what the owner just said or typed, and nothing else.

    Only then may a fixed phrase in it act without the model. It is not in a chat
    channel (a group, a friend), and in a chat of the app not when the text is or
    holds a result, a routine's prompt, a teammate's message, a file or a quote.
    """
    turn = current_chat_turn.get()
    if turn is not None:
        return turn.persons_message and turn.user_text.strip() == text.strip()
    return not from_channel(source_layer) and source_layer not in RELAYED_LAYERS


def from_channel(source_layer: str | None) -> bool:
    """Whether the turn came from a chat channel on the classic path.

    The owner's own chat goes to the lead conversation (``channels/chat_bridge.py``),
    so this is a group, a server channel, a friend or a second allowed user.
    """
    return (source_layer or "").startswith("channel.")


class ChannelChats:
    """What was said in each channel conversation since the start (its last 40 messages).

    Whoever is there reads the answers: neither the owner's words nor another
    chat's may be in the prompt, nor theirs in the owner's.
    """

    def __init__(self) -> None:
        self._chats: dict[str, deque[BrainMessage]] = {}

    def of(self, conversation: str) -> deque[BrainMessage]:
        chat = self._chats.pop(conversation, None)
        if chat is None:
            chat = deque(maxlen=40)
        self._chats[conversation] = chat  # newest last
        while len(self._chats) > _MAX_CHANNEL_CHATS:
            del self._chats[next(iter(self._chats))]
        return chat


def add_exchange(chat: deque[BrainMessage] | None, asked: str, reply: str) -> None:
    if chat is not None and reply:
        chat.append(BrainMessage(role="user", content=asked))
        chat.append(BrainMessage(role="assistant", content=reply))
