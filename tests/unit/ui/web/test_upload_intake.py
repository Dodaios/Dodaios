"""An oversized upload is refused while it arrives, not after it was spooled whole."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.skills.registry import SkillRegistry
from dodaios.ui.web.skills_routes import router

_MB = 1024 * 1024


@pytest.mark.asyncio
async def test_an_oversized_upload_is_refused_before_it_is_absorbed(tmp_path: Path) -> None:
    app = FastAPI()
    app.include_router(router)
    app.state.skill_registry = SkillRegistry(root=tmp_path)
    head = (
        b'--B\r\nContent-Disposition: form-data; name="files"; filename="big.bin"\r\n'
        b"Content-Type: application/octet-stream\r\n\r\n"
    )
    chunks = [head, *([b"\0" * _MB] * 80), b"\r\n--B--\r\n"]
    read = 0
    answers: list[tuple[int, int]] = []

    async def receive() -> dict[str, Any]:
        nonlocal read
        chunk = chunks[read]
        read += 1
        return {"type": "http.request", "body": chunk, "more_body": read < len(chunks)}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            answers.append((message["status"], read))

    path = "/api/skills/upload/inspect"
    await app(
        {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "POST", "scheme": "http", "path": path, "raw_path": path.encode(),
            "query_string": b"", "root_path": "",
            "server": ("127.0.0.1", 80), "client": ("127.0.0.1", 1),
            "headers": [
                (b"content-type", b"multipart/form-data; boundary=B"),
                (b"content-length", str(sum(map(len, chunks))).encode()),
            ],
        },
        receive,
        send,
    )
    status, read_at_answer = answers[0]
    assert status == 413
    assert read_at_answer < len(chunks), "the whole body was absorbed before the refusal"


def test_as_many_files_as_the_limit_names_are_taken(tmp_path: Path) -> None:
    app = FastAPI()
    app.include_router(router)
    app.state.skill_registry = SkillRegistry(root=tmp_path)
    files = [("files", (f"f{number}.txt", b"x")) for number in range(1500)]
    files.append(("files", ("SKILL.md", b"---\nname: many\ndescription: d\n---\n\nbody\n")))
    answer = TestClient(app).post("/api/skills/upload/inspect", files=files)
    assert answer.status_code == 200, answer.text
    assert answer.json()["skill"]["name"] == "many"
