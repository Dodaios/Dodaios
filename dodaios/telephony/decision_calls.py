"""Questions the app asks on a phone line itself, and the short answers to them.

The assistant never calls uncalled. The one exception is the owner's own
opt-in "call me for urgent decisions" (``dodaios.notify.urgent_call``): it
places an outbound call that carries exactly one decision, registered here.
A call the owner makes asks the same way when a tool needs their approval.

The app says the question itself, in the call's voice and word for word, and
reads the answer: yes, no or later. Nothing of the model is heard meanwhile and
it orders no brain turn; on a decision call the session has no tool to run
either, whoever picked up. The answer settles the same card the app shows.
Hanging up is the owner's kill switch and never needs more than the hang-up
itself.
"""

from __future__ import annotations

import asyncio
import re
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

YES, NO, LATER = "yes", "no", "later"

_LATER = (
    "later", "not now", "wait", "remind me", "snooze", "not yet",
    "später", "spaeter", "nicht jetzt", "nachher", "warte", "noch nicht", "gleich",  # i18n-allow: spoken German
    "más tarde", "mas tarde", "luego", "ahora no", "espera", "todavía no",
    "mais tarde", "depois", "agora não", "agora nao", "ainda não", "ainda nao",  # i18n-allow
)
_NO = (
    "no", "nope", "deny", "denied", "decline", "reject", "stop", "don't", "do not", "cancel",
    "nein", "ablehnen", "lehn", "nicht", "abbrechen", "auf keinen fall",  # i18n-allow: spoken German
    "nee", "nö",  # i18n-allow: spoken German
    "rechazar", "denegar", "cancelar", "de ninguna manera",
    "não", "nao", "rejeitar", "recusar", "de forma alguma", "de jeito nenhum",  # i18n-allow
)
_YES = (
    "yes", "yeah", "yep", "sure", "ok", "okay", "allow", "approve", "go ahead", "do it",
    "confirm", "ja", "jawohl", "klar", "alles klar", "geht klar", "mach", "mach's",
    "ist ok", "ist okay", "genehmigt", "erlaubt", "erlauben", "passt",  # i18n-allow
    "erlaube", "genehmige", "bestätige",  # i18n-allow: spoken German
    "einverstanden", "freigeben", "na klar",  # i18n-allow: spoken German
    "sí", "si", "claro", "vale", "adelante", "aprobar", "aprobado", "permitir", "confirmar",
    "claro que sí", "claro que si", "apruebo", "permito", "confirmo", "permítelo",
    "sim", "claro que sim", "força", "aprovar", "aprovado", "autorizar", "aprovo",  # i18n-allow
)
#: What a yes may be wrapped in; alone it means nothing. No greeting: whoever says
#: "Ja, hallo" after the question has only just put the phone to their ear.
_AROUND_YES = (
    "of course", "absolutely", "that's fine", "it's fine", "that's ok", "that's okay",
    "it's ok", "it's okay", "sounds good", "thanks", "thank you", "definitely",
    "that's right", "that's correct", "um", "uh", "bye", "goodbye",
    "äh", "ähm", "gut", "ist gut", "mal", "tu", "tschüss", "ciao",  # i18n-allow: spoken German
    "natürlich", "natuerlich", "auf jeden fall", "danke",  # i18n-allow: spoken German
    "ist in ordnung", "geht in ordnung", "in ordnung", "passt schon",  # i18n-allow
    "por supuesto", "está bien", "esta bien", "de acuerdo", "por favor", "gracias", "adiós",
    "está bem", "esta bem", "com certeza", "obrigado", "obrigada", "adeus",  # i18n-allow
)
#: A goodbye with a word of a yes in it. It answers nothing.
_GOODBYES = ("mach's gut", "machs gut", "mach es gut")  # i18n-allow: spoken German
#: "I allow it" is a yes; "das mach ich" (I do it myself) is not, so an "I"
#: counts only right before one of these verbs.
_I_AGREE = re.compile(
    r"(?<!\w)(?:i|ich|lo|yo lo|eu)\s+"
    r"(?=(?:approve|allow|confirm|erlaube|genehmige|bestätige|"  # i18n-allow
    r"apruebo|permito|confirmo|aprovo)(?!\w))"
)
#: Says when, not what: a refusal may hold it, a yes with it is another order.
_WHEN = ("tomorrow", "morgen", "mañana", "amanhã")  # i18n-allow: spoken answers
#: How long the words may take once the person was heard to speak on.
_WORDS_FOLLOW_S = 6.0
#: How long to wait for more after a yes that came before the question was over:
#: the person thinks it counted.
_AFTER_EARLY_YES_S = 2.0
#: How long to wait for a first word, twice: after the question and a reminder.
_NO_ANSWER_S = 30.0


def _has(text: str, words: tuple[str, ...]) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text) for w in words)


def _without(text: str, phrases: tuple[str, ...]) -> str:
    words = "|".join(re.escape(p) for p in sorted(phrases, key=len, reverse=True) if p)
    return re.sub(rf"(?<!\w)(?:{words})(?!\w)", " ", text)


def classify_answer(text: str, name: str = "") -> str | None:
    """``yes``, ``no`` or ``later`` when that is the whole answer, else ``None``.

    An answer is made of these words, courtesies and the assistant's ``name``
    alone: "yes, but only the first one", "I cannot hear you" and "Ja?" say or
    ask something else. A "later" wins over a "no" ("not now"), and any "no"
    wins over a "yes" ("no, do it tomorrow"). When in doubt nothing runs.
    """
    from dodaios.brain.assistant_name import DEFAULT_ASSISTANT_NAME
    from dodaios.speech.hangup import user_asked_to_hang_up
    from dodaios.voice.echo_confirmation import only_go_ahead, spoken

    if user_asked_to_hang_up(text):
        return LATER
    said = _without(spoken(text), _GOODBYES)
    names = (spoken(DEFAULT_ASSISTANT_NAME), spoken(name))
    rest = _without(_I_AGREE.sub("", said), (*_LATER, *_NO, *_YES, *_AROUND_YES, *names))
    refuses = _has(said, _LATER) or _has(said, _NO)
    if refuses:
        rest = _without(rest, _WHEN)
    if "?" in said or (re.search(r"\w", rest) and not only_go_ahead(rest)):
        return None
    if refuses:
        return LATER if _has(said, _LATER) else NO
    return YES if _has(said, _YES) else None


@dataclass(slots=True)
class DecisionCall:
    """What one registered call does with the owner's answer."""

    #: Settle the card; returns the sentence to say before the call ends.
    resolve: Callable[[str], Awaitable[str]]
    #: Said when the answer was unclear (once; a second unclear answer means later).
    reprompt: str = ""
    #: Said when the call ends without a decision.
    later_reply: str = ""
    #: Whether a "yes" can be taken (a question with no clear recommendation cannot).
    accepts_yes: bool = True
    #: What the call is about, without a question: for a line on which the app
    #: has no voice of its own to ask with.
    notice: str = ""
    #: The language of all of these.
    language: str = ""


class Asking:
    """One question on the line, from the app's own words to the person's whole answer.

    A yes counts only when the question was played to its end before the person
    began, when it is all they said since, and when they then stayed silent for
    ``silence_s``: one sentence may come in pieces ("Okay," ... "but not now").
    Anything else asks once more and then leaves it open. Nobody has to know
    what a refusal sounds like.
    """

    def __init__(
        self,
        line: str,
        *,
        again: str,
        accepts_yes: bool = True,
        name: str = "",
        silence_s: float,
        say: Callable[[str], Awaitable[bool]],
        answered: Callable[[str | None, str], None],
        spawn: Callable[..., asyncio.Task[Any]],
    ) -> None:
        self._line = line
        self._again = again
        self._accepts_yes = accepts_yes
        self._name = name
        self._silence_s = silence_s
        self._say = say
        self._answered = answered
        self._spawn = spawn
        self._asked_again = False
        self._reminded = False
        self._played = False
        # What the person began before the question was over does not answer it.
        self._began_early = False
        self._early_yes = False
        # All they said since the question was asked last, and on the whole.
        self._said = ""
        self._words: list[str] = []
        self._telling: asyncio.Task[Any] | None = None
        self._reading: asyncio.Task[Any] | None = None
        self._quiet: asyncio.TimerHandle | None = None

    def start(self) -> None:
        self._tell(self._line)

    def stop(self) -> None:
        """Say and hear nothing more; the step that calls this runs on."""
        current = asyncio.current_task()
        for task in (self._telling, self._reading):
            if task is not None and task is not current:
                task.cancel()
        if self._quiet is not None:
            self._quiet.cancel()

    def heard_speech(self) -> None:
        """The person starts to speak: what they answered so far is not all of it."""
        self._began_early = not self._played
        self._wait_for_words()

    def heard_words(self, text: str, *, final: bool) -> None:
        if not final:
            self._began_early = self._began_early or not self._played
            self._wait_for_words()
            return
        self._words.append(text)
        early, self._began_early = self._began_early or not self._played, False
        if early and not self._said:
            answer = classify_answer(text, self._name)
            if answer == YES:
                self._early_yes = True
                if self._played:
                    self._remind_after(_AFTER_EARLY_YES_S)
            if answer in (YES, None):
                return  # nobody can agree to what was not asked yet
        # Some voices repeat what they had, others go on where they stopped.
        self._said = text if text.startswith(self._said) else f"{self._said} {text}"
        self._read_after(self._silence_s)

    async def last_words(self, *, hung_up: bool) -> tuple[str | None, str]:
        """The call ends: their answer, once all they said before has arrived.

        Many say yes and put the phone down at once (``hung_up``), even before
        the word was recognized.
        """
        answered: list[tuple[str | None, str]] = []
        self._again, self._answered = "", lambda *a: answered.append(a)
        if self._telling is not None:
            self._telling.cancel()
        if hung_up and (self._reading is None or self._reading.done()):
            self._read_after(self._silence_s)
        while self._reading is not None and not self._reading.done():
            await asyncio.wait({self._reading})
        self.stop()
        return answered[0] if answered else (LATER, "")

    def _wait_for_words(self) -> None:
        if self._said:
            self._read_after(_WORDS_FOLLOW_S, complete=False)
        elif self._played:
            self._remind_after(_NO_ANSWER_S)

    def _tell(self, line: str) -> None:
        self._played = self._early_yes = self._reminded = False
        self._said = ""
        self._telling = self._run(self._tell_line(line))

    async def _tell_line(self, line: str) -> None:
        if not await self._say(line):
            self._finish(None)
            return
        self._played = True
        if not self._said:
            self._remind_after(_AFTER_EARLY_YES_S if self._early_yes else _NO_ANSWER_S)

    def _remind_after(self, delay: float) -> None:
        if self._quiet is not None:
            self._quiet.cancel()
        self._quiet = asyncio.get_running_loop().call_later(delay, self._remind)

    def _remind(self) -> None:
        """Nothing was said to the question, which was played and is still open."""
        if self._reminded or not self._again:
            self._finish(LATER)
            return
        self._reminded = True
        # A yes that came too soon needs no apology.
        self._telling = self._run(self._say(self._again.rsplit(". ", 1)[-1]))
        self._remind_after(_NO_ANSWER_S)

    def _read_after(self, delay: float, *, complete: bool = True) -> None:
        if self._quiet is not None:
            self._quiet.cancel()
        if self._reading is not None:
            self._reading.cancel()
        self._reading = self._run(self._read(delay, complete))

    async def _read(self, delay: float, complete: bool) -> None:
        await asyncio.sleep(delay)
        answer = classify_answer(self._said, self._name) if complete else None
        if answer is None and not self._played:
            self._said = ""  # said into the question, which goes on
        elif answer is None and self._again and not self._asked_again:
            self._asked_again = True
            # Who asks back gets the whole question again.
            self._tell(self._line if "?" in self._said else self._again)
        elif answer is None or (answer == YES and not self._accepts_yes):
            self._finish(LATER)
        else:
            self._finish(answer)

    def _finish(self, answer: str | None) -> None:
        """Hand over ``answer``; ``None`` when the question could not be asked."""
        self.stop()
        self._answered(answer, " ".join(self._words))

    def _run(self, step: Awaitable[Any]) -> asyncio.Task[Any]:
        return self._spawn(step, name="phone-question")


_lock = threading.Lock()
_calls: dict[str, DecisionCall] = {}


def register(call_sid: str, call: DecisionCall) -> None:
    if call_sid:
        with _lock:
            _calls[call_sid] = call


def get(call_sid: str) -> DecisionCall | None:
    with _lock:
        return _calls.get(call_sid)


def discard(call_sid: str) -> None:
    with _lock:
        _calls.pop(call_sid, None)


def clear() -> None:
    """Tests only."""
    with _lock:
        _calls.clear()


__all__ = [
    "LATER", "NO", "YES", "Asking", "DecisionCall", "classify_answer", "clear", "discard", "get",
    "register",
]
