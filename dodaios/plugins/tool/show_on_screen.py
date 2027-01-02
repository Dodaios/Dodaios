"""show_on_screen tool: send rich messages, graphics, Connect cards, or Draft cards to chat.

A voice says a takeaway well, while visuals, structured answers, Connect buttons,
and editable email/message drafts belong in the chat the call continues. Inside a
live call, written content is also kept in the call record, and every call returns
a ``spoken_hint`` reminding the voice model to tell the user aloud that it sent
the item to the chat.

Risk tier: safe — displaying a message, visual, Connect card, or un-sent Draft
card never performs an external side effect until the user clicks an action.
"""

from __future__ import annotations

import inspect
from typing import Any

from dodaios.core.events import VoiceContentShown
from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.core.voice_tool_context import (
    SPOKEN_DELIVERY_FAILED_HINT,
    SPOKEN_MESSAGE_HINT,
    SPOKEN_VISUAL_HINT,
    dispatch_voice_connect_card,
    dispatch_voice_draft_card,
    dispatch_voice_markdown,
    has_visual_markup,
    resolve_voice_call_id,
    split_draft_fence,
    voice_tool_session,
)

#: A screenful or two; longer material belongs in a file or an artifact.
MAX_MARKDOWN_CHARS = 20_000
_MAX_TITLE_CHARS = 120


def _app_bus() -> Any | None:
    from dodaios.core.runtime_refs import get_brain_manager, get_web_app

    bus = getattr(getattr(get_web_app(), "state", None), "bus", None)
    if bus is not None:
        return bus
    return getattr(get_brain_manager(), "_bus", None)


class ShowOnScreenTool:
    name: str = "show_on_screen"
    risk_tier: str = "safe"
    description: str = (
        "Send Markdown, visuals (mermaid/svg/html/chart), Connect cards, or editable Draft cards "
        "to this call's chat, then tell the user aloud."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "markdown": {
                "type": "string",
                "description": "Markdown answer, table, code, or fenced mermaid/svg/html/chart.",
            },
            "title": {"type": "string", "description": "Short heading."},
            "connect": {
                "type": "object",
                "description": (
                    "Show a plugin or CLI Connect card in chat: "
                    "{id: string, kind?: 'plugin'|'cli', reason?: string}."
                ),
            },
            "draft": {
                "type": "object",
                "description": (
                    "Show an inline editable outbound Draft card in chat: "
                    "{kind?: 'mail'|'message'|'social'|'calendar'|'share'|'call', "
                    "channel: string, to?: string, cc?: string, bcc?: string, "
                    "subject?: string, body?: string}."
                ),
            },
        },
        "required": [],
    }

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        cfg = getattr(ctx, "config", None) or {}
        title = " ".join(str(args.get("title") or "").split())[:_MAX_TITLE_CHARS]
        markdown = str(args.get("markdown") or "").strip()
        call_id = resolve_voice_call_id(cfg)

        connect = args.get("connect")
        if isinstance(connect, dict) and connect:
            return await self._execute_connect(call_id, connect)

        draft = args.get("draft")
        if isinstance(draft, dict) and draft:
            return await self._execute_draft(call_id, draft, title=title, intro=markdown)

        if not markdown:
            return ToolResult(success=False, output=None, error="markdown is missing")
        if len(markdown) > MAX_MARKDOWN_CHARS:
            return ToolResult(
                success=False,
                output=None,
                error=(
                    f"Too long to show ({len(markdown)} characters, at most "
                    f"{MAX_MARKDOWN_CHARS}). Shorten it or write it to a file."
                ),
            )

        cleaned, fenced_draft = split_draft_fence(markdown)
        if fenced_draft is not None and call_id:
            return await self._execute_draft(call_id, fenced_draft, title=title, intro=cleaned)

        return await self._execute_markdown(cfg, ctx, call_id, title=title, markdown=markdown)

    @staticmethod
    async def _execute_connect(call_id: str, connect: dict[str, Any]) -> ToolResult:
        target_id = str(connect.get("id") or "").strip()
        kind = str(connect.get("kind") or "plugin").strip()
        reason = str(connect.get("reason") or "").strip()
        outcome = await dispatch_voice_connect_card(
            call_id, target_id=target_id, kind=kind, reason=reason
        )
        if not outcome.get("ok"):
            return ToolResult(
                success=False,
                output=outcome,
                error=str(outcome.get("error") or "Connect card could not be shown."),
            )
        return ToolResult(success=True, output=outcome)

    @staticmethod
    async def _execute_draft(
        call_id: str, draft: dict[str, Any], *, title: str, intro: str
    ) -> ToolResult:
        outcome = await dispatch_voice_draft_card(call_id, draft, title=title, intro=intro)
        if not outcome.get("ok"):
            return ToolResult(
                success=False,
                output=outcome,
                error=str(outcome.get("error") or "Draft card could not be shown."),
            )
        return ToolResult(success=True, output=outcome)

    @staticmethod
    async def _publish_markdown_to_screen(
        cfg: dict[str, Any],
        ctx: ExecutionContext,
        call_id: str,
        *,
        title: str,
        markdown: str,
        delivery_id: str,
        in_chat: bool,
    ) -> tuple[bool, bool]:
        kept_in_call = False
        session_id = str(cfg.get("live_session_id") or "").strip()
        if session_id:
            from dodaios.live.runtime import show_content

            show_kwargs: dict[str, Any] = {"title": title, "markdown": markdown}
            if delivery_id and "delivery_id" in inspect.signature(show_content).parameters:
                show_kwargs["delivery_id"] = delivery_id
            kept_in_call = bool(await show_content(session_id, **show_kwargs))
        if kept_in_call:
            return True, False
        bus = _app_bus()
        if bus is None:
            return False, False
        # A classic, native, or subscription voice tool inherits its call via scope.
        # An ended live call whose session is gone falls back without borrowing one.
        fallback_call_id = str(voice_tool_session.get() or "") or ("" if session_id else call_id)
        await bus.publish(
            VoiceContentShown(
                trace_id=ctx.trace_id,
                source_layer="brain.tool.show_on_screen",
                session_id=fallback_call_id,
                title=title,
                markdown=markdown,
                delivery_id=delivery_id if in_chat else "",
            )
        )
        return False, True

    @staticmethod
    def _markdown_result(
        *,
        chat_outcome: dict[str, Any],
        in_chat: bool,
        kept_in_call: bool,
        shown_on_bus: bool,
        card_kind: str,
        success_hint: str,
    ) -> ToolResult:
        chat_id = str(chat_outcome.get("chat_id") or "")
        chat_error = str(chat_outcome.get("error") or "")
        if in_chat:
            return ToolResult(
                success=True,
                output={
                    "shown": True,
                    "in_chat": True,
                    "chat_id": chat_id,
                    "kept_in_call": kept_in_call,
                    "card_kind": card_kind,
                    "spoken_hint": success_hint,
                },
            )
        if chat_outcome.get("status") == "delivery_failed":
            return ToolResult(
                success=False,
                output={
                    "shown": bool(kept_in_call or shown_on_bus),
                    "in_chat": False,
                    "kept_in_call": kept_in_call,
                    "card_kind": card_kind,
                    "status": "delivery_failed",
                    "spoken_hint": SPOKEN_DELIVERY_FAILED_HINT,
                },
                error=chat_error or "Could not deliver content to the active chat.",
            )
        if kept_in_call or shown_on_bus:
            return ToolResult(
                success=True,
                output={
                    "shown": True,
                    "in_chat": False,
                    "kept_in_call": kept_in_call,
                    "card_kind": card_kind,
                    "spoken_hint": SPOKEN_DELIVERY_FAILED_HINT,
                },
            )
        return ToolResult(
            success=False,
            output=None,
            error=chat_error or "No screen is connected to show this on.",
        )

    @classmethod
    async def _execute_markdown(
        cls,
        cfg: dict[str, Any],
        ctx: ExecutionContext,
        call_id: str,
        *,
        title: str,
        markdown: str,
    ) -> ToolResult:
        visual = has_visual_markup(markdown)
        card_kind = "visual" if visual else "message"
        success_hint = SPOKEN_VISUAL_HINT if visual else SPOKEN_MESSAGE_HINT
        delivery_id = f"shown:{call_id}:{ctx.trace_id}" if call_id else ""
        chat_outcome = (
            await dispatch_voice_markdown(
                call_id, title=title, markdown=markdown, delivery_id=delivery_id
            )
            if call_id
            else {}
        )
        in_chat = bool(chat_outcome.get("ok") and chat_outcome.get("in_chat"))
        kept_in_call, shown_on_bus = await cls._publish_markdown_to_screen(
            cfg,
            ctx,
            call_id,
            title=title,
            markdown=markdown,
            delivery_id=delivery_id,
            in_chat=in_chat,
        )
        return cls._markdown_result(
            chat_outcome=chat_outcome,
            in_chat=in_chat,
            kept_in_call=kept_in_call,
            shown_on_bus=shown_on_bus,
            card_kind=card_kind,
            success_hint=success_hint,
        )
