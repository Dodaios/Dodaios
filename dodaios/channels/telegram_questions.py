"""Unanswered question escalation to Telegram (30 s default) with mobile reply.

Listens on ``AgentChatService`` for ``question_required`` events across every
attended session (lead and coding agents, mid-turn and deferred ``jarvis-ask``
cards, excluding ``limit_resume``). A question opened by a Telegram-originated
turn goes out immediately (0 s); any other question arms a 30-second timer
(configurable via ``NotifySettings.telegram_question_delay_s``) that cancels if
resolved earlier and extends when the person touches the card on desktop.

Supports single-choice buttons, multi-select toggle + confirm, in-place
multi-question wizards, skip, and free-text/voice replies correlated via
``reply_to_message_id`` for any coding thread.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final

from dodaios.channels.telegram_approvals import _unattended, owner_chat_id
from dodaios.channels.telegram_callbacks import (
    ButtonGrid,
    CallbackOutcome,
    TelegramCallbackRouter,
    safe_callback_data,
)
from dodaios.notify.reminders import notification_language, phrase
from dodaios.notify.settings import NotifySettings, load_settings

log = logging.getLogger(__name__)

CALLBACK_PREFIX: Final[str] = "q:"
_MAX_MESSAGE: Final[int] = 3500
_MAX_BUTTON_LABEL: Final[int] = 56
_MAX_TITLE: Final[int] = 48
_LANGS: Final[tuple[str, ...]] = ("en", "de", "es", "pt")


@dataclass(slots=True)
class _SentQuestion:
    session_id: str
    question_id: str
    turn_id: str
    deferred: bool
    chat_id: int
    message_id: int | None
    token: str
    agent_label: str
    questions: list[dict[str, Any]]
    answers: list[Any]
    lang: str
    selected: set[int] = field(default_factory=set)

    def current_step(self) -> int | None:
        for i in range(len(self.questions)):
            if i >= len(self.answers) or self.answers[i] is None:
                return i
        return None


def _is_multi(spec: dict[str, Any]) -> bool:
    kind = str(spec.get("kind") or spec.get("type") or "").lower()
    return kind == "multi" or bool(
        spec.get("multi") or spec.get("multi_select") or spec.get("multiSelect")
    )


def _clip(text: str, limit: int) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


def _format_question_card(
    agent: str,
    questions: list[dict[str, Any]],
    step: int,
    token: str,
    lang: str,
    *,
    selected: set[int] | None = None,
) -> tuple[str, ButtonGrid]:
    """Render one step of a question card and its Telegram inline keyboard."""
    spec = questions[step]
    total = len(questions)
    header = (
        phrase("telegram_question_header_multi", lang, agent=agent, step=step + 1, total=total)
        if total > 1
        else phrase("telegram_question_header", lang, agent=agent)
    )
    q_text = str(spec.get("question") or "").strip()
    options = [o for o in (spec.get("options") or []) if isinstance(o, dict)]
    rec = spec.get("recommended", 0)
    rec_reason = str(spec.get("recommendation_reason") or "").strip()
    multi = _is_multi(spec)
    chosen = selected or set()

    lines = [header, "", q_text]
    buttons: ButtonGrid = []
    for idx, opt in enumerate(options):
        label = str(opt.get("label") or "").strip()
        if not label:
            continue
        desc = str(opt.get("description") or "").strip()
        is_rec = isinstance(rec, int) and rec == idx
        star = " ⭐" if is_rec else ""
        lines.append(f"{idx + 1}. {label}{star}" + (f" — {desc}" if desc else ""))
        prefix = ("☑ " if idx in chosen else "☐ ") if multi else ("⭐ " if is_rec else "")
        btn_label = _clip(f"{prefix}{label}", _MAX_BUTTON_LABEL)
        buttons.append([(btn_label, safe_callback_data(CALLBACK_PREFIX, token, f"o:{idx}"))])

    if rec_reason:
        lines += ["", phrase("telegram_question_why", lang, reason=rec_reason)]
    if multi:
        buttons.append(
            [
                (
                    phrase("telegram_question_confirm", lang),
                    safe_callback_data(CALLBACK_PREFIX, token, "c"),
                )
            ]
        )
    buttons.append(
        [
            (
                phrase("telegram_question_skip", lang),
                safe_callback_data(CALLBACK_PREFIX, token, "sk"),
            )
        ]
    )
    if spec.get("allow_custom", True):
        lines += ["", phrase("telegram_question_reply_hint", lang)]

    body = "\n".join(lines).strip()
    if len(body) > _MAX_MESSAGE:
        body = body[: _MAX_MESSAGE - 40].rstrip() + "\n" + phrase("telegram_cut", lang)
    return body, buttons


class TelegramQuestionBridge:
    """Escalates unanswered questions to Telegram and routes mobile answers back."""

    def __init__(
        self,
        service: Any,
        *,
        channel: Callable[[], Any | None],
        config: Callable[[], Any],
        router: TelegramCallbackRouter | None = None,
        settings: Callable[[], NotifySettings] = load_settings,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._service = service
        self._channel = channel
        self._config = config
        self._router = router or TelegramCallbackRouter()
        self._settings = settings
        self._clock = clock
        self._pending_timers: dict[str, asyncio.Task[None]] = {}
        self._touch_deadlines: dict[str, float] = {}
        self._sent: dict[str, _SentQuestion] = {}
        self._by_message: dict[int, str] = {}
        self._from_telegram: set[str] = set()
        self._telegram_turns: set[tuple[str, str]] = set()
        self._tasks: set[asyncio.Task[Any]] = set()

    def install(self) -> None:
        self._service.add_event_listener(self.listener)
        self._router.register(CALLBACK_PREFIX, self.on_callback)
        add_touch = getattr(self._service, "add_question_touch_listener", None)
        if callable(add_touch):
            add_touch(self.note_touched)

    def mark_telegram_turn(self, session_id: str, turn_id: str) -> None:
        """Record that ``turn_id`` originated from Telegram (0 s question delay)."""
        if session_id and turn_id:
            self._telegram_turns.add((session_id, turn_id))

    def is_active(self) -> bool:
        """True when Telegram questions are enabled and a live channel is reachable."""
        if not self._settings().telegram_questions:
            return False
        ch = self._channel()
        return ch is not None and owner_chat_id(self._config()) is not None

    def note_touched(self, session_id: str, question_id: str) -> None:
        """Extend the escalation deadline while the person interacts on desktop."""
        if question_id not in self._pending_timers:
            return
        delay = max(0, int(self._settings().telegram_question_delay_s))
        self._touch_deadlines[question_id] = self._clock() + float(delay)

    # ------------------------------------------------------------ listening

    def listener(self, session_id: str, event: dict[str, Any]) -> None:
        kind = str(event.get("kind") or "")
        payload = dict(event.get("payload") or {})
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("telegram questions: listener invoked without running event loop")
            return
        if kind == "question_required":
            self._on_required(loop, session_id, payload)
        elif kind == "question_progress":
            self._schedule(loop, self._on_progress(payload), "tg-q-progress")
        elif kind == "question_resolved":
            qid = str(payload.get("question_id") or "")
            self._cancel_timer(qid)
            self._schedule(loop, self._settle_from_app(qid), "tg-q-settle")
        elif kind == "turn_started":
            self._cancel_session_cards(loop, session_id, deferred_only=True)
        elif kind == "turn_finished":
            tid = str(payload.get("turn_id") or "")
            self._telegram_turns.discard((session_id, tid))
            self._cancel_session_cards(loop, session_id, deferred_only=False, turn_id=tid)

    def _schedule(self, loop: asyncio.AbstractEventLoop, coro: Any, name: str) -> None:
        task = loop.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_required(
        self, loop: asyncio.AbstractEventLoop, session_id: str, payload: dict[str, Any]
    ) -> None:
        if str(payload.get("template") or "") == "limit_resume":
            return  # handled by TelegramLimitBridge
        if _unattended(session_id):
            return
        qid = str(payload.get("question_id") or "")
        questions = payload.get("questions")
        if not qid or not isinstance(questions, list) or not questions:
            return
        if qid in self._sent or qid in self._pending_timers:
            return
        turn_id = str(payload.get("turn_id") or "")
        immediate = (session_id, turn_id) in self._telegram_turns
        delay_s = (
            0.0 if immediate else float(max(0, int(self._settings().telegram_question_delay_s)))
        )
        self._touch_deadlines[qid] = self._clock() + delay_s
        task = loop.create_task(
            self._wait_and_send(session_id, qid, payload),
            name=f"tg-question-wait:{qid[:8]}",
        )
        self._pending_timers[qid] = task
        task.add_done_callback(lambda _t: self._pending_timers.pop(qid, None))

    def _cancel_timer(self, question_id: str) -> None:
        self._touch_deadlines.pop(question_id, None)
        task = self._pending_timers.pop(question_id, None)
        if task is not None and not task.done():
            task.cancel()

    def _cancel_session_cards(
        self,
        loop: asyncio.AbstractEventLoop,
        session_id: str,
        *,
        deferred_only: bool,
        turn_id: str = "",
    ) -> None:
        for qid, card in list(self._sent.items()):
            if card.session_id != session_id:
                continue
            if deferred_only and not card.deferred:
                continue
            if not deferred_only and (card.deferred or (turn_id and card.turn_id != turn_id)):
                continue
            self._cancel_timer(qid)
            self._schedule(loop, self._settle_from_app(qid), "tg-q-close")

    # ------------------------------------------------------------ sending

    async def _wait_and_send(
        self, session_id: str, question_id: str, payload: dict[str, Any]
    ) -> None:
        try:
            while True:
                deadline = self._touch_deadlines.get(question_id, 0.0)
                remaining = deadline - self._clock()
                if remaining <= 0:
                    break
                await asyncio.sleep(remaining)
            self._touch_deadlines.pop(question_id, None)
            if not self._settings().telegram_questions:
                return
            if not self._is_still_open(session_id, question_id, bool(payload.get("deferred"))):
                return
            await self._send_card(session_id, question_id, payload)
        except asyncio.CancelledError:
            self._touch_deadlines.pop(question_id, None)
            raise
        except Exception:  # noqa: BLE001 — escalation failure never affects the chat turn
            log.warning("telegram questions: escalation failed for %s", question_id, exc_info=True)

    def _is_still_open(self, session_id: str, question_id: str, deferred: bool) -> bool:
        if not deferred:
            pending = getattr(self._service, "pending_questions", None)
            return callable(pending) and question_id in pending(session_id)
        try:
            from dodaios.agent_chat import turn_prompts

            events = self._service.store.list_events(session_id, tail=400)
            return turn_prompts.open_ask(events, question_id) is not None
        except Exception:  # noqa: BLE001 — unreadable store conservatively skips sending
            log.debug(
                "telegram questions: open_ask check failed for %s", question_id, exc_info=True
            )
            return False

    async def _send_card(self, session_id: str, question_id: str, payload: dict[str, Any]) -> None:
        channel = self._channel()
        chat_id = owner_chat_id(self._config())
        if channel is None or chat_id is None:
            return
        send_fn = getattr(channel, "send_interactive", None)
        if not callable(send_fn):
            return
        channel.on_callback_router = self._router.dispatch
        lang = self._owner_language(session_id, channel)
        agent = self._agent_label(payload, session_id, lang)
        questions = [dict(q) for q in (payload.get("questions") or []) if isinstance(q, dict)]
        if not questions:
            return
        token = self._router.tokens.issue({"session_id": session_id, "question_id": question_id})
        body, buttons = _format_question_card(agent, questions, 0, token, lang)
        message_id = await send_fn(chat_id, body, buttons, html_mode=True)
        card = _SentQuestion(
            session_id=session_id,
            question_id=question_id,
            turn_id=str(payload.get("turn_id") or ""),
            deferred=bool(payload.get("deferred")),
            chat_id=chat_id,
            message_id=message_id,
            token=token,
            agent_label=agent,
            questions=questions,
            answers=[None] * len(questions),
            lang=lang,
        )
        self._sent[question_id] = card
        if isinstance(message_id, int):
            self._by_message[message_id] = question_id

    # ------------------------------------------------------------ callbacks

    async def on_callback(self, data: str, from_user: int | None) -> CallbackOutcome:
        owner = owner_chat_id(self._config())
        if type(from_user) is not int or from_user != owner:
            return CallbackOutcome(handled=True, toast=phrase("telegram_expired", "en"))
        parts = data.split(":")
        if len(parts) < 3 or parts[0] != "q":
            return CallbackOutcome(handled=True, toast="")
        token, action = parts[1], parts[2]
        meta = self._router.tokens.get(token)
        card = self._sent.get(str(meta.get("question_id") or "")) if meta else None
        if card is None:
            return CallbackOutcome(
                handled=True, toast=phrase("telegram_expired", notification_language(""))
            )
        step = card.current_step()
        if step is None:
            return CallbackOutcome(handled=True, toast=phrase("telegram_expired", card.lang))
        if action == "o" and len(parts) == 4:
            return await self._handle_option(card, step, parts[3])
        if action == "c":
            return await self._handle_multi_confirm(card, step)
        if action == "sk":
            return await self._handle_skip(card, step)
        return CallbackOutcome(handled=True, toast="")

    async def _handle_option(self, card: _SentQuestion, step: int, raw_idx: str) -> CallbackOutcome:
        try:
            opt_idx = int(raw_idx)
        except ValueError:
            log.debug("telegram questions: invalid option index %r", raw_idx)
            return CallbackOutcome(handled=True, toast="")
        spec = card.questions[step]
        if _is_multi(spec):
            if opt_idx in card.selected:
                card.selected.discard(opt_idx)
            else:
                card.selected.add(opt_idx)
            body, buttons = _format_question_card(
                card.agent_label,
                card.questions,
                step,
                card.token,
                card.lang,
                selected=card.selected,
            )
            return CallbackOutcome(handled=True, edit_text=body, edit_buttons=buttons)
        return await self._submit_step(card, step, option_index=opt_idx)

    async def _handle_multi_confirm(self, card: _SentQuestion, step: int) -> CallbackOutcome:
        if not card.selected:
            return CallbackOutcome(
                handled=True, toast=phrase("telegram_question_pick_one", card.lang)
            )
        picked = sorted(card.selected)
        card.selected.clear()
        return await self._submit_step(card, step, option_indices=picked)

    async def _handle_skip(self, card: _SentQuestion, step: int) -> CallbackOutcome:
        card.selected.clear()
        ok = await self._apply_skip(card, step)
        if not ok:
            self._drop_card(card.question_id)
            return CallbackOutcome(handled=True, toast=phrase("telegram_expired", card.lang))
        return self._advance_or_settle(
            card, step, phrase("telegram_question_skipped_val", card.lang)
        )

    async def _submit_step(
        self,
        card: _SentQuestion,
        step: int,
        *,
        option_index: int | None = None,
        option_indices: list[int] | None = None,
        text: str | None = None,
    ) -> CallbackOutcome:
        ok = await self._apply_answer(
            card, step, option_index=option_index, option_indices=option_indices, text=text
        )
        if not ok:
            self._drop_card(card.question_id)
            return CallbackOutcome(handled=True, toast=phrase("telegram_expired", card.lang))
        label = self._chosen_label(card.questions[step], option_index, option_indices, text)
        return self._advance_or_settle(card, step, label)

    def _advance_or_settle(
        self, card: _SentQuestion, step: int, answer_text: str
    ) -> CallbackOutcome:
        card.answers[step] = answer_text
        card.selected.clear()
        nxt = card.current_step()
        if nxt is not None:
            body, buttons = _format_question_card(
                card.agent_label, card.questions, nxt, card.token, card.lang
            )
            return CallbackOutcome(
                handled=True,
                toast=phrase("telegram_question_saved", card.lang),
                edit_text=body,
                edit_buttons=buttons,
            )
        self._from_telegram.add(card.question_id)
        self._drop_card(card.question_id)
        summary = " · ".join(str(a) for a in card.answers if a)
        settled = phrase(
            "telegram_question_answered",
            card.lang,
            agent=card.agent_label,
            answer=_clip(summary, 240),
        )
        return CallbackOutcome(
            handled=True,
            toast=phrase("telegram_question_saved", card.lang),
            edit_text=settled,
            edit_buttons=None,
        )

    async def _apply_answer(
        self,
        card: _SentQuestion,
        step: int,
        *,
        option_index: int | None = None,
        option_indices: list[int] | None = None,
        text: str | None = None,
    ) -> bool:
        try:
            if card.deferred:
                return bool(
                    await self._service.answer_turn_question(
                        card.session_id,
                        card.question_id,
                        index=step,
                        option_index=option_index,
                        option_indices=option_indices,
                        text=text,
                    )
                )
            return bool(
                self._service.resolve_question(
                    card.session_id,
                    card.question_id,
                    index=step,
                    option_index=option_index,
                    option_indices=option_indices,
                    text=text,
                )
            )
        except ValueError as exc:
            log.debug("telegram questions: answer rejected for %s: %s", card.question_id, exc)
            return False

    async def _apply_skip(self, card: _SentQuestion, step: int) -> bool:
        try:
            if card.deferred:
                return bool(
                    await self._service.skip_turn_question(
                        card.session_id, card.question_id, index=step
                    )
                )
            return bool(self._service.skip_question(card.session_id, card.question_id, index=step))
        except ValueError as exc:
            log.debug("telegram questions: skip rejected for %s: %s", card.question_id, exc)
            return False

    # ------------------------------------------------------------ reply-to text / voice

    async def try_answer_reply(self, reply_to_message_id: int | None, text: str) -> bool:
        """Route a Telegram Reply-to message (text or transcribed voice) to its question."""
        if not isinstance(reply_to_message_id, int) or not (text or "").strip():
            return False
        qid = self._by_message.get(reply_to_message_id)
        if not qid:
            return False
        card = self._sent.get(qid)
        if card is None:
            self._by_message.pop(reply_to_message_id, None)
            return False
        step = card.current_step()
        if step is None:
            return False
        outcome = await self._submit_step(card, step, text=text.strip())
        if outcome.edit_text and card.message_id is not None:
            channel = self._channel()
            edit = getattr(channel, "edit_interactive", None)
            if callable(edit):
                await edit(card.chat_id, card.message_id, outcome.edit_text, outcome.edit_buttons)
        return True

    # ------------------------------------------------------------ app-side sync

    async def _on_progress(self, payload: dict[str, Any]) -> None:
        qid = str(payload.get("question_id") or "")
        card = self._sent.get(qid)
        if card is None or card.message_id is None:
            return
        raw_answers = payload.get("answers")
        if not isinstance(raw_answers, list):
            return
        for i, ans in enumerate(raw_answers[: len(card.answers)]):
            if ans is not None and card.answers[i] is None:
                card.answers[i] = ans.get("answer") if isinstance(ans, dict) else str(ans)
        nxt = card.current_step()
        if nxt is None:
            return
        body, buttons = _format_question_card(
            card.agent_label, card.questions, nxt, card.token, card.lang
        )
        channel = self._channel()
        edit = getattr(channel, "edit_interactive", None)
        if callable(edit):
            await edit(card.chat_id, card.message_id, body, buttons)

    async def _settle_from_app(self, question_id: str) -> None:
        card = self._drop_card(question_id)
        if card is None:
            return
        if question_id in self._from_telegram:
            self._from_telegram.discard(question_id)
            return
        if card.message_id is None:
            return
        channel = self._channel()
        edit = getattr(channel, "edit_message", None)
        if callable(edit):
            settled = phrase("telegram_question_settled_app", card.lang, agent=card.agent_label)
            try:
                await edit(card.chat_id, card.message_id, settled)
            except Exception:  # noqa: BLE001 — stale Telegram message is cosmetic
                log.debug("telegram questions: could not settle message", exc_info=True)

    def _drop_card(self, question_id: str) -> _SentQuestion | None:
        card = self._sent.pop(question_id, None)
        if card is not None:
            self._router.tokens.drop(card.token)
            if isinstance(card.message_id, int):
                self._by_message.pop(card.message_id, None)
        return card

    # ------------------------------------------------------------ helpers

    def _chosen_label(
        self,
        spec: dict[str, Any],
        option_index: int | None,
        option_indices: list[int] | None,
        text: str | None,
    ) -> str:
        options = [o for o in (spec.get("options") or []) if isinstance(o, dict)]
        if option_indices:
            labels = [
                str(options[i].get("label") or "") for i in option_indices if 0 <= i < len(options)
            ]
            return ", ".join(x for x in labels if x)
        if option_index is not None and 0 <= option_index < len(options):
            return str(options[option_index].get("label") or "")
        return str(text or "")

    def _agent_label(self, payload: dict[str, Any], session_id: str, lang: str) -> str:
        named = str(payload.get("asker") or "").strip()
        if named:
            return named
        store = getattr(self._service, "store", None)
        session = None
        if store is not None and session_id:
            try:
                session = store.get_session(session_id)
            except Exception:  # noqa: BLE001 — cosmetic session title lookup
                log.debug("telegram questions: session lookup failed", exc_info=True)
                session = None
        if session is not None and str(getattr(session, "surface", "")) == "agent":
            title = _clip(str(getattr(session, "title", "") or ""), _MAX_TITLE)
            if title:
                return phrase("telegram_coding_agent", lang, title=title)
            return phrase("an_agent", lang)
        name_attr = getattr(self._service, "assistant_name", None)
        try:
            value = name_attr() if callable(name_attr) else name_attr
        except Exception:  # noqa: BLE001 — cosmetic assistant name fallback
            log.debug("telegram questions: assistant_name lookup failed", exc_info=True)
            value = None
        return str(value or "").strip() or phrase("an_agent", lang)

    def _owner_language(self, session_id: str, channel: Any) -> str:
        try:
            from dodaios.core.config import load_config

            pin = str(getattr(load_config().brain, "reply_language", "") or "").strip().lower()
            pin_primary = pin.replace("_", "-").split("-", 1)[0]
            if pin_primary in _LANGS:
                return pin_primary
        except Exception:  # noqa: BLE001 — unreadable config falls back to Telegram language
            log.debug("telegram questions: reply_language lookup failed", exc_info=True)
        told = (
            str(getattr(channel, "owner_language", "") or "")
            .strip()
            .lower()
            .replace("_", "-")
            .split("-", 1)[0]
        )
        if told in _LANGS:
            return told
        code = notification_language("")
        return code if code in _LANGS else "en"

    def open_questions(self) -> list[str]:
        return list(self._sent)

    async def stop(self) -> None:
        for task in list(self._pending_timers.values()):
            task.cancel()
        self._pending_timers.clear()
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()


__all__ = ["CALLBACK_PREFIX", "TelegramQuestionBridge"]
