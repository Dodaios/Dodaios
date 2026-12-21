"""One private benchmark worker. Import Dodaios from exactly one source tree.

The parent runs this file in a temporary directory, with a scratch profile,
synthetic projects and no inherited application settings. Neither arm resolves
a real writer or runs a coding agent.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import AsyncIterator
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from dodaios.briefs import (
    WRITER_SYNTHESIZER,
    Order,
    Recipient,
    assemble,
    profiles,
    settings,
    synthesizer,
)
from dodaios.core.protocols import BrainDelta, BrainRequest


class RecordedWriter:
    """Replay one recorded tool call or plain text answer per round."""

    def __init__(self, rounds: list[Any]):
        self.rounds = rounds
        self.requests: list[BrainRequest] = []

    async def complete(self, request: BrainRequest) -> AsyncIterator[BrainDelta]:
        index = len(self.requests)
        self.requests.append(request)
        if index < len(self.rounds):
            reply = self.rounds[index]
            if isinstance(reply, str):
                yield BrainDelta(content=reply)
            else:
                yield BrainDelta(tool_call={"id": f"call_{index}", **reply})


def reads(files: dict[str, str]) -> list[dict[str, Any]]:
    """Give both writers the same read of a project source file before answering."""
    source = next((name for name in files if name.endswith((".py", ".vue", ".ts", ".gd"))), "")
    if "README.md" in files:  # The untrusted fixture tests reference injection.
        source = "README.md"
    return [{"name": "read_file", "input": {"path": source}}] if source else []


async def synthesize(
    spec: synthesizer.SynthesisInput, writer: RecordedWriter | None
) -> dict[str, Any]:
    result = await synthesizer.synthesize(spec, brain=writer)
    text = ""
    if result.draft:
        order = Order(
            writer=WRITER_SYNTHESIZER,
            draft=result.draft,
            recipient=spec.recipient,
            person_words=spec.request,
        )
        text = assemble.assemble(order, profiles.NEUTRAL)
    return {
        "status": result.status,
        "note": result.note,
        "text": text,
        "questions": [q.as_dict() for q in result.questions],
        "files_read": list(result.files_read),
    }


async def run(
    case: dict[str, Any], rounds: list[Any] | None, options: dict[str, Any]
) -> dict[str, Any]:
    folder = case.get("project", "")
    context: dict[str, Any] = {}
    if decision := case.get("answer"):
        if options["arm"] == "C":
            context["decisions"] = (decision,)
        else:
            context["conversation"] = (("user", decision),)
    spec = synthesizer.SynthesisInput(
        request=case["request"],
        folder=folder,
        recipient=Recipient(folder=folder),
        **context,
    )
    route = options["route"]
    if route == "pane":
        from dodaios.agentic_ide import prompt_composer

        session = SimpleNamespace(folder=folder)
    elif route == "chat" and options["arm"] == "C":
        from dodaios.briefs import engineering

    durations = []
    for _ in range(options["repeats"]):
        writer = RecordedWriter(rounds) if rounds is not None else None
        start = time.perf_counter_ns()
        if route == "pane":
            composed = await prompt_composer.compose(
                spec.request,
                session=session,
                terminal_name=case["id"],
                use_llm=False,
            )
            result = {"status": composed.composed_by, "text": composed.text}
        elif route == "chat":
            extra = ""
            if options["arm"] == "C":
                extra = await engineering.translate(
                    spec.request,
                    spec.recipient,
                    brain=writer,
                    local_only=writer is None,
                )
            result = {
                "status": "augmented" if extra else "unchanged",
                "text": spec.request + ("\n\n" + extra if extra else ""),
            }
        else:
            result = await synthesize(spec, writer)
        durations.append(round((time.perf_counter_ns() - start) / 1e6, 4))
    responses = writer.rounds[: len(writer.requests)] if writer else []
    if options["mode"] == "capture" and route == "chat":
        responses = []
    return {
        **result,
        "ms": durations,
        "requests": [asdict(r) for r in writer.requests] if writer else [],
        "responses": responses,
    }


def rounds_for(case: dict[str, Any], options: dict[str, Any]) -> list[Any] | None:
    if options["mode"] == "offline":
        return None
    reply = options["answers"].get(case["id"], [])
    if options["route"] == "chat":
        if options["arm"] == "B":
            return None  # The baseline forwarded direct chat without a writer.
        if options["mode"] == "capture":
            # Signal completion, but do not count a synthetic answer in the report.
            return ['{"engineering":[]}']
        if len(reply) > 1:
            raise ValueError("The direct path accepts only one writer response")
        return [
            r if isinstance(r, str) else json.dumps(r, ensure_ascii=False, separators=(",", ":"))
            for r in reply
        ]
    return [*reads(options["projects"].get(case.get("project"), {})), *reply]


async def evaluate(options: dict[str, Any]) -> dict[str, Any]:
    if options["route"] == "pane":
        from dodaios.agentic_ide import file_index

        # A pane normally has this index by the time a user starts speaking.
        for folder in options["projects"]:
            file_index.build_index_now(folder)
    results = {}
    for case in options["cases"]:
        results[case["id"]] = await run(case, rounds_for(case, options), options)
    return results


def main() -> None:
    options = json.load(sys.stdin)
    if Path(synthesizer.__file__).resolve().parents[2] != Path(options["source"]):
        raise RuntimeError("The benchmark imported an unexpected source tree")
    for folder, files in options["projects"].items():
        for name, body in files.items():
            path = Path(folder, name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"Invalid synthetic project path: {path}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
    settings.configure(SimpleNamespace(briefs=SimpleNamespace(record=False)))
    with patch.object(synthesizer, "_resolve_default_writer", return_value=(None, "")):
        json.dump(asyncio.run(evaluate(options)), sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
