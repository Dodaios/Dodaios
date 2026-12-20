"""An address that leads back to the computer the app runs on is never a connected computer.

A real in-process SSH server plays this machine's own SSH server: its host key
is placed where this machine keeps its host keys.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.computers import identity, this_machine
from dodaios.computers.service import ComputerError, ComputerService
from tests.fakes.fake_ssh_server import TEST_PASSWORD, FakeSshServer


@pytest.fixture
async def ssh_server():  # noqa: ANN201
    server = FakeSshServer()
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


def _make_it_this_machine(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, server: FakeSshServer
) -> None:
    keys = tmp_path / "ssh"
    keys.mkdir()
    line = server.host_key.export_public_key("openssh").decode().strip()
    (keys / "ssh_host_ed25519_key.pub").write_text(f"{line} system@this-pc\n", encoding="utf-8")
    monkeypatch.setattr(this_machine, "host_key_dir", lambda: keys)


async def test_another_computer_is_not_taken_for_this_one(
    computer_service: ComputerService,
    ssh_server: FakeSshServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(this_machine, "host_key_dir", lambda: tmp_path / "no-ssh-server")
    ssh_server.state.authorized.add(identity.public_key_line())

    computer = await computer_service.add_server(name="box", host="127.0.0.1", port=ssh_server.port)

    assert computer.health.status == "online", computer.health.message


async def test_a_connected_computer_that_is_this_one_says_so_and_runs_nothing(
    computer_service: ComputerService,
    ssh_server: FakeSshServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ssh_server.state.authorized.add(identity.public_key_line())
    computer = await computer_service.add_server(name="box", host="127.0.0.1", port=ssh_server.port)
    assert computer.health.status == "online"
    # The same record, after its address turned out to lead back here.
    _make_it_this_machine(monkeypatch, tmp_path, ssh_server)

    checked = await computer_service.check(computer.id)

    assert checked.health.status == "error"
    assert checked.health.message == this_machine.MESSAGE
    with pytest.raises(ComputerError) as caught:
        await computer_service.run(computer.id, "hostname")
    assert caught.value.kind == "this_computer"
    assert "hostname" not in ssh_server.state.commands


async def test_pairing_this_computer_is_refused_before_any_key_is_planted(
    computer_service: ComputerService,
    ssh_server: FakeSshServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_it_this_machine(monkeypatch, tmp_path, ssh_server)

    with pytest.raises(ComputerError) as caught:
        await computer_service.add_server(
            name="box",
            host="127.0.0.1",
            port=ssh_server.port,
            auth="password",
            password=TEST_PASSWORD,
        )

    assert caught.value.kind == "this_computer"
    assert computer_service.all() == []
    assert not ssh_server.state.authorized


async def test_the_connection_test_names_this_computer(
    computer_service: ComputerService,
    ssh_server: FakeSshServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_it_this_machine(monkeypatch, tmp_path, ssh_server)

    result = await computer_service.test_connection(
        host="127.0.0.1", port=ssh_server.port, auth="password", password=TEST_PASSWORD
    )

    assert result["ok"] is False
    assert result["kind"] == "this_computer"
    assert result["message"] == this_machine.MESSAGE
