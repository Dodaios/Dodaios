"""Real loopback SSH and SFTP, with a scripted server shell and no coding provider."""

from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import handoff_computer as pc
from dodaios.agent_chat.handoff_workspace import Workspace
from dodaios.computers import identity
from dodaios.computers.service import ComputerService
from tests.fakes.fake_ssh_server import FakeSshServer


async def test_reader_reconnects_without_launching_another_worker(
    computer_service: ComputerService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    key = "a" * 32
    remote = home / pc.directory(key)
    server = FakeSshServer(sftp_root=home)
    server.state.authorized.add(identity.public_key_line())
    starts = []

    async def handler(command: str, process: Any) -> bool:
        if pc.directory(key) not in command:
            return False
        if "started" in command:
            starts.append(command)
            process.stdout.write("999\n")
        elif "exit.code" in command:
            process.stdout.write("exit 0\nTest result\n")
        process.exit(0)
        return True

    server.state.handler = handler
    await server.start()
    try:
        box = await computer_service.add_server(name="Fixture", host="127.0.0.1", port=server.port)
        assert box.host_key
        monkeypatch.setattr(pc, "get_service", lambda: computer_service)
        workspace = Workspace("base", {"file.txt": (b"reviewed text", False)}, [])
        await pc.launch(box.id, key, workspace, ["sh"], "Fixture request")
        assert (remote / "work.b64").stat().st_size > 0
        assert (remote / "stdin.init").read_text() == "Fixture request"
        assert set(p.name for p in remote.iterdir()) == {"work.b64", "stdin.init", "worker.sh"}
        for _ in range(2):
            answer = await pc.inspect(box.id, key)
            assert answer["phase"] == "done"
            assert answer["answer"].strip() == "Test result"
        assert len(starts) == 1
    finally:
        await server.stop()
