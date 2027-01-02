"""Two-step LLM / model picker in Telegram when a conversation hits a usage limit.

Listens on ``AgentChatService`` for ``question_required(template="limit_resume")``
and renders the ``limit_resume.picker`` payload directly inside the owner's
private Telegram chat:

1. **Step 1 (Company / Provider):** shows the spent provider + reset clock,
   Wait (recommended), Devin auto-retry (when applicable), an alternate account
   of the spent provider (when usable), every runnable provider with honest
   short/weekly remaining allowance + freshness + metered billing labels, and
   Stop.
2. **Step 2 (Model):** tapping a provider calls
   ``limit_resume.preview_decision(..., refresh=True)`` and edits the SAME
   message in-place with live allowance and available models (suggested peer
   tier marked with a star) plus a Back button.
3. **Continuation delivery:** when the failed turn originated from Telegram,
   Step 1 is sent immediately (0 s) and once ``limit_resume_fired`` launches
   the continuation turn, its final reply is delivered back to Telegram via
   ``output_contract.enforce``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from dodaios.channels.output_contract import enforce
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

CALLBACK_PREFIX: Final[str] = "lim:"
_TEMPLATE: Final[str] = "limit_resume"
_NOTICE_KIND: Final[str] = "limit_resume_fired"
_STATUS_WAITING: Final[str] = "waiting"
_DECISION_WAIT: Final[str] = "wait"
_DECISION_NEVER: Final[str] = "never"
_MAX_MESSAGE: Final[int] = 3500
_MAX_BUTTON_LABEL: Final[int] = 56
_MAX_TITLE: Final[int] = 48
_LANGS: Final[tuple[str, ...]] = ("en", "de", "es", "pt")


@dataclass(slots=True)
class _ResumeOrigin:
    chat_id: int
    language: str


@dataclass(slots=True)
class _LimitCard:
    session_id: str
    pending_id: str
    question_id: str
    chat_id: int
    message_id: int | None
    token: str
    agent_label: str
    lang: str
    meta: dict[str, Any]
    providers: list[dict[str, Any]]
    other_account: dict[str, Any] | None
    devin_retry: bool
    #: Step-2 state populated after preview_decision.
    step2_provider: str = ""
    step2_provider_label: str = ""
    step2_account_id: str = ""
    step2_models: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class _ReplyWatch:
    chat_id: int
    language: str
    parts: list[str] = field(default_factory=list)


def _clip(text: str, limit: int) -> str:
    clean = " ".join((text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 1].rstrip() + "…"


def _fmt_iso_clock(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone()
    except ValueError:
        log.debug("telegram limit: unparseable reset timestamp %r", iso)
        return ""
    if dt.date() == datetime.now().date():
        return dt.strftime("%H:%M")
    return dt.strftime("%d/%m %H:%M")


def _window_summary(row: dict[str, Any], lang: str) -> str:
    """Compact honest allowance summary for one provider row."""
    if row.get("billing") == "metered":
        rate = row.get("rate")
        if isinstance(rate, dict) and rate.get("input") is not None:
            return phrase(
                "telegram_limit_metered_rate",
                lang,
                inp=rate["input"],
                out=rate.get("output", ""),
            )
        return phrase("telegram_limit_metered", lang)
    parts: list[str] = []
    short = row.get("short")
    weekly = row.get("weekly")
    if isinstance(short, dict) and short.get("left_pct") is not None:
        when = _fmt_iso_clock(short.get("resets_at"))
        tag = f"{short['left_pct']}% (5h" + (f" · {when}" if when else "") + ")"
        parts.append(tag)
    if isinstance(weekly, dict) and weekly.get("left_pct") is not None:
        when = _fmt_iso_clock(weekly.get("resets_at"))
        tag = (
            f"{weekly['left_pct']}% ({phrase('telegram_limit_wk', lang)}"
            + (f" · {when}" if when else "")
            + ")"
        )
        parts.append(tag)
    if not parts:
        reading = str(row.get("reading") or "")
        if reading == "not_reported":
            return phrase("telegram_limit_not_reported", lang)
        return phrase("telegram_limit_unknown", lang)
    line = " · ".join(parts)
    if row.get("reading") == "cached":
        line += f" ({phrase('telegram_limit_cached', lang)})"
    return line


def _render_step1(card: _LimitCard) -> tuple[str, ButtonGrid]:
    lang = card.lang
    prov = str(card.meta.get("provider_label") or card.meta.get("provider") or "")
    model = str(card.meta.get("model_label") or card.meta.get("model") or "")
    when = _fmt_iso_clock(card.meta.get("resets_at"))
    header = phrase(
        "telegram_limit_header",
        lang,
        agent=card.agent_label,
        provider=prov,
        model=model,
        when=when or phrase("telegram_limit_soon", lang),
    )
    lines = [header, ""]
    buttons: ButtonGrid = []

    if card.devin_retry:
        buttons.append(
            [
                (
                    phrase("telegram_limit_retry", lang),
                    safe_callback_data(CALLBACK_PREFIX, card.token, "r"),
                )
            ]
        )
    wait_label = (
        phrase("telegram_limit_wait_when", lang, when=when)
        if when
        else phrase("telegram_limit_wait", lang)
    )
    buttons.append([(wait_label, safe_callback_data(CALLBACK_PREFIX, card.token, "w"))])

    if card.other_account and card.other_account.get("account_id"):
        acct_label = str(card.other_account.get("account_label") or prov)
        short = card.other_account.get("short") or {}
        pct = f" · {short['left_pct']}%" if isinstance(short, dict) and "left_pct" in short else ""
        btn = _clip(
            phrase("telegram_limit_other_account", lang, label=acct_label, pct=pct),
            _MAX_BUTTON_LABEL,
        )
        buttons.append([(btn, safe_callback_data(CALLBACK_PREFIX, card.token, "oa"))])

    for idx, row in enumerate(card.providers):
        if row.get("current"):
            continue
        label = str(row.get("label") or row.get("provider") or "")
        summary = _window_summary(row, lang)
        extra = int(row.get("extra_accounts") or 0)
        extra_note = f" (+{extra})" if extra > 0 else ""
        icon = "⛔" if row.get("spent") else ("💳" if row.get("billing") == "metered" else "🟢")
        lines.append(f"{icon} {label}{extra_note}: {summary}")
        if row.get("pickable", True) and not row.get("spent"):
            short = row.get("short")
            short_hint = (
                f" · {short['left_pct']}%"
                if isinstance(short, dict) and short.get("left_pct") is not None
                else ""
            )
            btn_text = _clip(f"{icon} {label}{short_hint}", _MAX_BUTTON_LABEL)
            buttons.append(
                [(btn_text, safe_callback_data(CALLBACK_PREFIX, card.token, f"p:{idx}"))]
            )

    buttons.append(
        [
            (
                phrase("telegram_limit_stop", lang),
                safe_callback_data(CALLBACK_PREFIX, card.token, "n"),
            )
        ]
    )
    body = "\n".join(lines).strip()
    if len(body) > _MAX_MESSAGE:
        body = body[: _MAX_MESSAGE - 40].rstrip() + "\n" + phrase("telegram_cut", lang)
    return body, buttons


def _render_step2(card: _LimitCard, preview: dict[str, Any]) -> tuple[str, ButtonGrid]:
    lang = card.lang
    prov_label = str(preview.get("provider_label") or card.step2_provider)
    acct_label = str(preview.get("account_label") or "")
    header = phrase(
        "telegram_limit_step2_header",
        lang,
        provider=prov_label,
        account=f" ({acct_label})" if acct_label else "",
    )
    summary = _window_summary(preview, lang)
    lines = [header, summary, "", phrase("telegram_limit_pick_model", lang)]
    buttons: ButtonGrid = []
    for idx, model in enumerate(card.step2_models):
        if model.get("limited"):
            continue
        label = str(model.get("label") or model.get("id") or "")
        star = "⭐ " if model.get("suggested") else ""
        metered = " 💳" if model.get("billing") == "metered" else ""
        buttons.append(
            [
                (
                    _clip(f"{star}{label}{metered}", _MAX_BUTTON_LABEL),
                    safe_callback_data(CALLBACK_PREFIX, card.token, f"m:{idx}"),
                )
            ]
        )
    buttons.append(
        [
            (
                phrase("telegram_limit_back", lang),
                safe_callback_data(CALLBACK_PREFIX, card.token, "b"),
            )
        ]
    )
    return "\n".join(lines).strip(), buttons


class TelegramLimitBridge:
    """Relays limit_resume cards to Telegram and returns resumed replies to Telegram."""

    def __init__(
        self,
        service: Any,
        *,
        channel: Callable[[], Any | None],
        config: Callable[[], Any],
        router: TelegramCallbackRouter | None = None,
        settings: Callable[[], NotifySettings] = load_settings,
    ) -> None:
        self._service = service
        self._channel = channel
        self._config = config
        self._router = router or TelegramCallbackRouter()
        self._settings = settings
        self._cards: dict[str, _LimitCard] = {}  # question_id -> _LimitCard
        self._timers: dict[str, asyncio.Task[None]] = {}
        self._from_telegram: set[str] = set()
        #: (session_id, turn_id) -> origin for Telegram-initiated turns.
        self._turn_origins: dict[tuple[str, str], _ResumeOrigin] = {}
        #: session_id -> origin waiting for limit_resume_fired continuation.
        self._resume_origins: dict[str, _ResumeOrigin] = {}
        #: (session_id, turn_id) -> active reply collector for a resumed turn.
        self._reply_watches: dict[tuple[str, str], _ReplyWatch] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    def install(self) -> None:
        self._service.add_event_listener(self.listener)
        self._router.register(CALLBACK_PREFIX, self.on_callback)

    def is_active(self) -> bool:
        if not self._settings().telegram_limit_picker:
            return False
        ch = self._channel()
        return ch is not None and owner_chat_id(self._config()) is not None

    def mark_telegram_turn(
        self, session_id: str, turn_id: str, *, chat_id: int, language: str
    ) -> None:
        """Record a Telegram-originated turn so quota hits open Step 1 immediately."""
        if session_id and turn_id:
            self._turn_origins[(session_id, turn_id)] = _ResumeOrigin(chat_id, language)

    # ------------------------------------------------------------ listening

    def listener(self, session_id: str, event: dict[str, Any]) -> None:
        kind = str(event.get("kind") or "")
        payload = dict(event.get("payload") or {})
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("telegram limit: listener invoked without running event loop")
            return
        if kind == "question_required" and str(payload.get("template") or "") == _TEMPLATE:
            self._on_limit_card(loop, session_id, payload)
        elif kind == "question_resolved":
            qid = str(payload.get("question_id") or "")
            self._cancel_timer(qid)
            self._schedule(loop, self._settle_from_app(qid), "tg-lim-settle")
        elif kind == "notice" and str(payload.get("kind") or "") == _NOTICE_KIND:
            self._on_resume_fired(session_id, payload)
        elif kind == "assistant_text":
            watch = self._reply_watches.get((session_id, str(payload.get("turn_id") or "")))
            if watch is not None:
                watch.parts.append(str(payload.get("text") or ""))
        elif kind == "turn_finished":
            tid = str(payload.get("turn_id") or "")
            watch = self._reply_watches.pop((session_id, tid), None)
            if watch is not None:
                self._schedule(loop, self._deliver_resumed_reply(watch, payload), "tg-lim-reply")

    def _schedule(self, loop: asyncio.AbstractEventLoop, coro: Any, name: str) -> None:
        task = loop.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_limit_card(
        self, loop: asyncio.AbstractEventLoop, session_id: str, payload: dict[str, Any]
    ) -> None:
        if _unattended(session_id):
            return
        qid = str(payload.get("question_id") or "")
        if not qid or qid in self._cards or qid in self._timers:
            return
        turn_id = str(payload.get("turn_id") or "")
        origin = self._turn_origins.pop((session_id, turn_id), None)
        if origin is not None:
            self._resume_origins[session_id] = origin
            delay_s = 0.0
        else:
            delay_s = float(max(0, int(self._settings().telegram_question_delay_s)))
        task = loop.create_task(
            self._wait_and_send(session_id, qid, payload, delay_s, origin),
            name=f"tg-limit-wait:{qid[:8]}",
        )
        self._timers[qid] = task
        task.add_done_callback(lambda _t: self._timers.pop(qid, None))

    def _cancel_timer(self, question_id: str) -> None:
        task = self._timers.pop(question_id, None)
        if task is not None and not task.done():
            task.cancel()

    def _on_resume_fired(self, session_id: str, payload: dict[str, Any]) -> None:
        origin = self._resume_origins.pop(session_id, None)
        new_turn_id = str(payload.get("turn_id") or "")
        if origin is not None and new_turn_id:
            self._reply_watches[(session_id, new_turn_id)] = _ReplyWatch(
                chat_id=origin.chat_id, language=origin.language
            )

    async def _deliver_resumed_reply(self, watch: _ReplyWatch, payload: dict[str, Any]) -> None:
        channel = self._channel()
        if channel is None:
            return
        full = "\n".join(p for p in watch.parts if p).strip()
        if not full:
            return
        shortened = enforce(full, language=watch.language).text
        send_fn = getattr(channel, "send_interactive", None)
        if callable(send_fn):
            await send_fn(watch.chat_id, shortened, [], html_mode=False)

    # ------------------------------------------------------------ sending

    async def _wait_and_send(
        self,
        session_id: str,
        question_id: str,
        payload: dict[str, Any],
        delay_s: float,
        origin: _ResumeOrigin | None,
    ) -> None:
        try:
            if delay_s > 0:
                await asyncio.sleep(delay_s)
            if not self._settings().telegram_limit_picker:
                return
            meta = dict(payload.get("limit_resume") or {})
            pending_id = str(meta.get("pending_id") or "")
            if not pending_id:
                return
            pending = await asyncio.to_thread(self._service.store.pending_resume, pending_id)
            if pending is None or pending.get("status") != _STATUS_WAITING:
                return
            await self._send_step1(session_id, question_id, meta, origin)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — never crash the chat loop
            log.warning("telegram limit: could not send picker for %s", question_id, exc_info=True)

    async def _send_step1(
        self,
        session_id: str,
        question_id: str,
        meta: dict[str, Any],
        origin: _ResumeOrigin | None,
    ) -> None:
        channel = self._channel()
        chat_id = origin.chat_id if origin is not None else owner_chat_id(self._config())
        if channel is None or chat_id is None:
            return
        send_fn = getattr(channel, "send_interactive", None)
        if not callable(send_fn):
            return
        channel.on_callback_router = self._router.dispatch
        lang = (
            origin.language
            if origin and origin.language in _LANGS
            else self._owner_language(channel)
        )
        raw_picker = meta.get("picker")
        picker_dict: dict[str, Any] = raw_picker if isinstance(raw_picker, dict) else {}
        providers = [dict(r) for r in (picker_dict.get("providers") or []) if isinstance(r, dict)]
        raw_other = picker_dict.get("other_account")
        other = raw_other if isinstance(raw_other, dict) else None
        token = self._router.tokens.issue(
            {"question_id": question_id, "pending_id": meta["pending_id"]}
        )
        card = _LimitCard(
            session_id=session_id,
            pending_id=str(meta["pending_id"]),
            question_id=question_id,
            chat_id=chat_id,
            message_id=None,
            token=token,
            agent_label=self._agent_label(session_id, lang),
            lang=lang,
            meta=meta,
            providers=providers,
            other_account=other,
            devin_retry=bool(meta.get("retry")),
        )
        body, buttons = _render_step1(card)
        card.message_id = await send_fn(chat_id, body, buttons, html_mode=True)
        self._cards[question_id] = card

    # ------------------------------------------------------------ callbacks

    async def on_callback(self, data: str, from_user: int | None) -> CallbackOutcome:
        owner = owner_chat_id(self._config())
        if type(from_user) is not int or from_user != owner:
            return CallbackOutcome(handled=True, toast=phrase("telegram_expired", "en"))
        parts = data.split(":")
        if len(parts) < 3 or parts[0] != "lim":
            return CallbackOutcome(handled=True, toast="")
        token, action = parts[1], parts[2]
        info = self._router.tokens.get(token)
        card = self._cards.get(str(info.get("question_id") or "")) if info else None
        if card is None:
            return CallbackOutcome(
                handled=True, toast=phrase("telegram_expired", notification_language(""))
            )
        if action in ("w", "n", "r"):
            return await self._handle_terminal(card, action)
        if action == "b":
            body, buttons = _render_step1(card)
            return CallbackOutcome(handled=True, edit_text=body, edit_buttons=buttons)
        if action == "oa":
            return await self._open_step2_other_account(card)
        if action == "p" and len(parts) == 4:
            return await self._open_step2_provider(card, parts[3])
        if action == "m" and len(parts) == 4:
            return await self._confirm_model(card, parts[3])
        return CallbackOutcome(handled=True, toast="")

    async def _handle_terminal(self, card: _LimitCard, action: str) -> CallbackOutcome:
        from dodaios.agent_chat import limit_resume

        decision_map = {
            "w": _DECISION_WAIT,
            "n": _DECISION_NEVER,
            "r": "retry",
        }
        kind = decision_map[action]
        res = await limit_resume.answer_decision(
            self._service, card.session_id, card.pending_id, {"kind": kind}
        )
        if not res.get("ok"):
            self._drop_card(card.question_id)
            return CallbackOutcome(handled=True, toast=phrase("telegram_expired", card.lang))
        if kind == _DECISION_NEVER:
            self._resume_origins.pop(card.session_id, None)
        self._from_telegram.add(card.question_id)
        self._drop_card(card.question_id)
        key = {
            "w": "telegram_limit_settled_wait",
            "n": "telegram_limit_settled_stop",
            "r": "telegram_limit_settled_retry",
        }[action]
        text = phrase(key, card.lang, agent=card.agent_label)
        return CallbackOutcome(handled=True, toast=text, edit_text=text, edit_buttons=None)

    async def _open_step2_other_account(self, card: _LimitCard) -> CallbackOutcome:
        other = card.other_account or {}
        provider = str(card.meta.get("provider") or "")
        account_id = str(other.get("account_id") or "")
        return await self._preview_step2(card, provider=provider, account_id=account_id)

    async def _open_step2_provider(self, card: _LimitCard, raw_idx: str) -> CallbackOutcome:
        try:
            idx = int(raw_idx)
        except ValueError:
            log.debug("telegram limit: invalid provider callback index %r", raw_idx)
            return CallbackOutcome(handled=True, toast="")
        if not 0 <= idx < len(card.providers):
            return CallbackOutcome(handled=True, toast=phrase("telegram_expired", card.lang))
        row = card.providers[idx]
        return await self._preview_step2(
            card,
            provider=str(row.get("provider") or ""),
            account_id=str(row.get("account_id") or ""),
        )

    async def _preview_step2(
        self, card: _LimitCard, *, provider: str, account_id: str
    ) -> CallbackOutcome:
        from dodaios.agent_chat import limit_resume

        preview = await limit_resume.preview_decision(
            self._service,
            card.session_id,
            card.pending_id,
            provider=provider,
            account_id=account_id,
        )
        if not preview.get("ok"):
            reason = str(preview.get("reason") or "unavailable")
            return CallbackOutcome(
                handled=True,
                toast=phrase("telegram_limit_preview_failed", card.lang, reason=reason),
            )
        card.step2_provider = str(preview.get("provider") or provider)
        card.step2_provider_label = str(preview.get("provider_label") or provider)
        card.step2_account_id = str(preview.get("account_id") or account_id)
        card.step2_models = [dict(m) for m in (preview.get("models") or []) if isinstance(m, dict)]
        body, buttons = _render_step2(card, preview)
        return CallbackOutcome(handled=True, edit_text=body, edit_buttons=buttons)

    async def _confirm_model(self, card: _LimitCard, raw_idx: str) -> CallbackOutcome:
        from dodaios.agent_chat import limit_resume

        try:
            idx = int(raw_idx)
        except ValueError:
            log.debug("telegram limit: invalid model callback index %r", raw_idx)
            return CallbackOutcome(handled=True, toast="")
        if not 0 <= idx < len(card.step2_models):
            return CallbackOutcome(handled=True, toast=phrase("telegram_expired", card.lang))
        chosen = card.step2_models[idx]
        model_id = str(chosen.get("id") or "")
        model_label = str(chosen.get("label") or model_id)
        res = await limit_resume.answer_decision(
            self._service,
            card.session_id,
            card.pending_id,
            {
                "kind": "switch",
                "provider": card.step2_provider,
                "model": model_id,
                "account_id": card.step2_account_id,
            },
        )
        if not res.get("ok"):
            reason = str(res.get("reason") or "unavailable")
            return CallbackOutcome(
                handled=True,
                toast=phrase("telegram_limit_preview_failed", card.lang, reason=reason),
            )
        self._from_telegram.add(card.question_id)
        self._drop_card(card.question_id)
        text = phrase(
            "telegram_limit_settled_switch",
            card.lang,
            provider=card.step2_provider_label,
            model=model_label,
        )
        return CallbackOutcome(handled=True, toast=text, edit_text=text, edit_buttons=None)

    # ------------------------------------------------------------ settle & helpers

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
            try:
                await edit(card.chat_id, card.message_id, phrase("telegram_settled", card.lang))
            except Exception:  # noqa: BLE001 — stale Telegram message is cosmetic
                log.debug("telegram limit: could not settle message", exc_info=True)

    def _drop_card(self, question_id: str) -> _LimitCard | None:
        card = self._cards.pop(question_id, None)
        if card is not None:
            self._router.tokens.drop(card.token)
        return card

    def _agent_label(self, session_id: str, lang: str) -> str:
        store = getattr(self._service, "store", None)
        session = None
        if store is not None and session_id:
            try:
                session = store.get_session(session_id)
            except Exception:  # noqa: BLE001 — cosmetic session title lookup
                log.debug("telegram limit: session lookup failed", exc_info=True)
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
            log.debug("telegram limit: assistant_name lookup failed", exc_info=True)
            value = None
        return str(value or "").strip() or phrase("an_agent", lang)

    def _owner_language(self, channel: Any) -> str:
        try:
            from dodaios.core.config import load_config

            pin = str(getattr(load_config().brain, "reply_language", "") or "").strip().lower()
            pin_primary = pin.replace("_", "-").split("-", 1)[0]
            if pin_primary in _LANGS:
                return pin_primary
        except Exception:  # noqa: BLE001 — unreadable config falls back to Telegram language
            log.debug("telegram limit: reply_language lookup failed", exc_info=True)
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

    async def stop(self) -> None:
        for task in list(self._timers.values()):
            task.cancel()
        self._timers.clear()
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()


__all__ = ["CALLBACK_PREFIX", "TelegramLimitBridge"]
