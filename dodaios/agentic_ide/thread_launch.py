"""Reserve a batch of delegated folders before sending any of its orders."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

from dodaios.orchestrator import jobs
from dodaios.orchestrator.verification import scope_guard, workdir

from .chat_threads import ChatThreads, session_of


class ThreadBatch:
    def __init__(self, threads: ChatThreads, prompt: str) -> None:
        self.threads = threads
        self.prompt = prompt
        self.reserved: list[str] = []
        self.orders: dict[str, tuple[str, workdir.WorkDir | None]] = {}

    async def create(
        self, folder: str, label: str, *, row: Any, title: str, **picks: str,
    ) -> dict[str, Any]:
        run_id = ""
        if self.prompt:
            run_id = jobs.new_job_id()
            self.reserved.append(run_id)
            made = await scope_guard.reserve(run_id, folder, self.prompt, label)
        else:
            made = await asyncio.to_thread(workdir.for_new_thread, folder, label)
        thread = await asyncio.to_thread(
            self.threads.create, row=row, name=label, title=title,
            folder=made.folder if made else folder, **picks,
        )
        sid = session_of(thread["terminal_id"])
        self.orders[sid] = run_id, made
        if made:
            await asyncio.to_thread(workdir.bind, made, sid)
            thread = {**thread, "folder": made.folder, "branch": made.branch}
        return thread

    async def send(
        self, thread: dict[str, Any], brief: Any, origin: dict[str, str] | None, images: Any,
    ) -> dict[str, Any]:
        sid = session_of(thread["terminal_id"])
        run_id, made = self.orders[sid]
        prompt = self.prompt
        if made:
            prompt = workdir.localize(prompt, made)
            if brief is not None:
                brief = replace(brief, text=workdir.localize(brief.text, made))
        return await self.threads.send(
            sid, prompt, name=thread["name"], origin=origin, images=images,
            brief=brief, scope_id=run_id,
        )

    def cancel_unused(self) -> None:
        # Active claims now belong to the run, including through any automatic retries.
        for run_id in self.reserved:
            scope_guard.cancel(run_id)
