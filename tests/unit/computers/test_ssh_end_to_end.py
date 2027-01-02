"""The whole SSH path against a real in-process server.

Password once -> Jarvis key planted -> key login proven -> identity pinned ->
vitals read; then a changed server identity is refused until confirmed.
"""

from __future__ import annotations

import sys

import asyncssh
import asyncssh.agent
import pytest
from asyncssh import agent_win32
from asyncssh.packet import Byte, SSHPacket, String, UInt32

from dodaios.computers import identity, service
from dodaios.computers.service import ComputerError, ComputerService
from dodaios.core import config
from tests.fakes.fake_ssh_server import TEST_PASSWORD, FakeSshServer
from tests.unit.core.test_secret_locked_keyring import locked_os_keyring  # noqa: F401


@pytest.fixture
async def ssh_server():  # noqa: ANN201
    server = FakeSshServer()
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


async def test_password_once_plants_the_key_and_forgets_the_password(
    computer_service: ComputerService, ssh_server: FakeSshServer, secret_box
) -> None:  # noqa: ANN001
    computer = await computer_service.add_server(
        name="Hostinger VPS",
        host="127.0.0.1",
        port=ssh_server.port,
        username="root",
        auth="password",
        password=TEST_PASSWORD,
    )

    assert computer.auth == "key"
    assert computer.health.status == "online", computer.health.message
    assert computer.host_key and computer.host_fingerprint.startswith("SHA256:")
    assert computer.facts is not None
    assert computer.facts.os_name == "Ubuntu 24.04.1 LTS"
    assert computer.facts.cpu_count == 4
    assert computer.health.disk_used_pct == 25.0
    # The public key reached authorized_keys; no password was kept anywhere.
    assert any(identity.public_key_line().split()[1] in k for k in ssh_server.state.authorized)
    assert not any(k.startswith("computer_password_") for k in secret_box.values)


async def test_run_returns_output_and_exit_status(
    computer_service: ComputerService, ssh_server: FakeSshServer
) -> None:
    ssh_server.state.authorized.add(identity.public_key_line())
    computer = await computer_service.add_server(name="box", host="127.0.0.1", port=ssh_server.port)

    ok = await computer_service.run(computer.id, "uptime")
    failed = await computer_service.run(computer.id, "fail")

    assert ok.stdout == "ran: uptime\n" and ok.exit_status == 0
    assert failed.exit_status == 3 and failed.stderr == "boom\n"


async def test_key_not_installed_reports_auth_failed(
    computer_service: ComputerService, ssh_server: FakeSshServer
) -> None:
    computer = await computer_service.add_server(name="box", host="127.0.0.1", port=ssh_server.port)

    assert computer.health.status == "auth_failed"

    fixed = await computer_service.install_key(computer.id, TEST_PASSWORD)
    assert fixed.health.status == "online"


async def test_wrong_password_is_refused_before_anything_is_saved(
    computer_service: ComputerService, ssh_server: FakeSshServer
) -> None:
    with pytest.raises(ComputerError) as caught:
        await computer_service.add_server(
            name="box",
            host="127.0.0.1",
            port=ssh_server.port,
            auth="password",
            password=TEST_PASSWORD[::-1],
        )

    assert caught.value.kind == "auth"
    assert computer_service.all() == []


async def test_changed_server_identity_is_refused_until_trusted(
    computer_service: ComputerService, ssh_server: FakeSshServer
) -> None:
    ssh_server.state.authorized.add(identity.public_key_line())
    computer = await computer_service.add_server(name="box", host="127.0.0.1", port=ssh_server.port)
    pinned = computer.host_fingerprint

    # The "server was reinstalled": same address, new identity.
    port = ssh_server.port
    await ssh_server.stop()
    impostor = FakeSshServer(ssh_server.state)
    await impostor.start(port)
    try:
        refused = await computer_service.check(computer.id)
        assert refused.health.status == "host_key_changed"
        assert refused.host_fingerprint == pinned
        commands_before = len(impostor.state.commands)
        with pytest.raises(ComputerError):
            await computer_service.run(computer.id, "whoami")
        assert len(impostor.state.commands) == commands_before

        trusted = await computer_service.trust_new_host_key(computer.id)
        assert trusted.health.status == "online"
        assert trusted.host_fingerprint != pinned
    finally:
        await impostor.stop()


@pytest.mark.parametrize("algorithm", ["ecdsa-sha2-nistp256", "ssh-rsa"])
async def test_an_identity_of_another_key_type_is_a_changed_identity(
    computer_service: ComputerService, ssh_server: FakeSshServer, algorithm: str
) -> None:
    ssh_server.state.authorized.add(identity.public_key_line())
    computer = await computer_service.add_server(name="box", host="127.0.0.1", port=ssh_server.port)
    port = ssh_server.port
    await ssh_server.stop()
    other = FakeSshServer(ssh_server.state)
    other.host_key = asyncssh.generate_private_key(algorithm)
    await other.start(port)
    try:
        checked = await computer_service.check(computer.id)
    finally:
        await other.stop()

    assert checked.health.status == "host_key_changed", checked.health.message


async def test_a_stored_computer_offers_only_the_credential_of_the_app(
    computer_service: ComputerService, ssh_server: FakeSshServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No key of the SSH agent, no Kerberos ticket: asyncssh reaches for both by itself.

    asyncssh's own Windows agent module runs here on every OS; only the pipe is fake.
    """
    agent_key = asyncssh.generate_private_key("ssh-ed25519")
    opened: list[str] = []

    class AgentPipe:
        """The OpenSSH agent pipe, holding one key of the person."""

        def __init__(self, path: str) -> None:
            opened.append(path)
            self._out = b""

        def write(self, data: bytes) -> None:
            message = data[4:]
            if message[0] == 11:  # SSH_AGENTC_REQUEST_IDENTITIES
                body = Byte(12) + UInt32(1) + String(agent_key.public_data) + String("person@pc")
            else:  # SSH_AGENTC_SIGN_REQUEST
                packet = SSHPacket(message[1:])
                packet.get_string()
                body = Byte(14) + String(agent_key.sign(packet.get_string(), b"ssh-ed25519"))
            self._out += String(body)

        async def readexactly(self, size: int) -> bytes:
            data, self._out = self._out[:size], self._out[size:]
            return data

        def close(self) -> None: ...

        async def wait_closed(self) -> None: ...

    def ticket(host: str, *_args: object) -> object:
        opened.append(f"kerberos:{host}")
        raise asyncssh.gss.GSSError(0, 0)

    monkeypatch.setattr(agent_win32, "_W10OpenSSHTransport", AgentPipe)
    monkeypatch.setattr(asyncssh.agent, "open_agent", agent_win32.open_agent)
    monkeypatch.setattr(asyncssh.connection, "GSSClient", ticket)
    ssh_server.state.authorized = {agent_key.export_public_key().decode()}  # not the app's key

    computer = await computer_service.add_server(
        name="box", host="127.0.0.1", port=ssh_server.port, auth="key"
    )

    assert opened == []
    assert computer.health.status == "auth_failed"


async def test_a_password_that_cannot_be_forgotten_is_not_reported_as_forgotten(
    computer_service: ComputerService,
    ssh_server: FakeSshServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    computer = await computer_service.add_server(
        name="box", host="127.0.0.1", port=ssh_server.port, auth="password",
        password=TEST_PASSWORD, keep_password=True,
    )  # fmt: skip
    monkeypatch.setattr(service, "delete_secret", lambda _key: False)

    with pytest.raises(ComputerError, match="could not be removed"):
        await computer_service.install_key(computer.id, TEST_PASSWORD)

    switched = computer_service.get(computer.id)
    assert (switched.auth, switched.health.status) == ("key", "online"), "the new login works"


@pytest.mark.usefixtures("locked_os_keyring")
@pytest.mark.parametrize("login", ["one-time", "kept", "own key", "app key"])
async def test_a_locked_keyring_does_not_stand_in_the_way_of_a_new_login(
    login: str,
    computer_service: ComputerService,
    ssh_server: FakeSshServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The delete is refused then for every entry, also for one that never existed."""
    monkeypatch.setattr(sys, "platform", "linux")  # never the login keychain of a Mac
    for module in (identity, service):
        for name in ("get_secret", "set_secret", "delete_secret"):
            monkeypatch.setattr(module, name, getattr(config, name), raising=False)
    computer = await computer_service.add_server(
        name="box", host="127.0.0.1", port=ssh_server.port, auth="password", password=TEST_PASSWORD
    )
    own_key = asyncssh.generate_private_key("ssh-ed25519")
    ssh_server.state.authorized.add(own_key.export_public_key().decode())
    fields: dict = {
        "one-time": {"auth": "password", "password": TEST_PASSWORD},
        "kept": {"auth": "password", "password": TEST_PASSWORD, "keep_password": True},
        "own key": {"auth": "private_key", "private_key": own_key.export_private_key().decode()},
        "app key": {"auth": "key"},
    }[login]

    switched = await computer_service.set_credentials(computer.id, **fields)

    assert switched.health.status == "online"


async def test_unreachable_host_is_offline(computer_service: ComputerService) -> None:
    computer = await computer_service.add_server(name="gone", host="127.0.0.1", port=1)

    assert computer.health.status == "offline"
    assert computer.health.message


async def test_two_step_tofu_probes_fingerprint_without_sending_password(
    computer_service: ComputerService, ssh_server: FakeSshServer
) -> None:
    # Step 1: test_connection with require_host_key=True probes the host key via KEX
    # without authenticating or sending the password.
    step1 = await computer_service.test_connection(
        host="127.0.0.1",
        port=ssh_server.port,
        username="root",
        auth="password",
        password=TEST_PASSWORD,
        require_host_key=True,
    )
    assert step1["ok"] is False
    assert step1["kind"] == "host_key_unverified"
    assert step1["host_key"] and step1["host_fingerprint"].startswith("SHA256:")
    assert ssh_server.state.commands == []

    # add_server with require_host_key=True also refuses to proceed without a pinned key.
    with pytest.raises(ComputerError) as refused:
        await computer_service.add_server(
            name="unpinned",
            host="127.0.0.1",
            port=ssh_server.port,
            auth="password",
            password=TEST_PASSWORD,
            require_host_key=True,
        )
    assert refused.value.kind == "host_key_unverified"

    # Step 2: once the user confirms the probed host key, login succeeds and pins it.
    step2 = await computer_service.test_connection(
        host="127.0.0.1",
        port=ssh_server.port,
        username="root",
        auth="password",
        password=TEST_PASSWORD,
        host_key=step1["host_key"],
        require_host_key=True,
    )
    assert step2["ok"] is True
    assert step2["host_key"] == step1["host_key"]

    computer = await computer_service.add_server(
        name="verified-box",
        host="127.0.0.1",
        port=ssh_server.port,
        auth="password",
        password=TEST_PASSWORD,
        host_key=step1["host_key"],
        require_host_key=True,
    )
    assert computer.host_key == step1["host_key"]
    assert computer.host_fingerprint == step1["host_fingerprint"]


async def test_trust_new_host_key_verifies_explicit_probed_key(
    computer_service: ComputerService, ssh_server: FakeSshServer
) -> None:
    ssh_server.state.authorized.add(identity.public_key_line())
    computer = await computer_service.add_server(name="box", host="127.0.0.1", port=ssh_server.port)
    old_fp = computer.host_fingerprint

    port = ssh_server.port
    await ssh_server.stop()
    rebuilt = FakeSshServer(ssh_server.state)
    await rebuilt.start(port)
    try:
        probed = await computer_service.probe_computer_host_key(computer.id)
        assert probed["matches_pinned"] is False
        assert probed["pinned_fingerprint"] == old_fp
        assert probed["host_fingerprint"].startswith("SHA256:")

        trusted = await computer_service.trust_new_host_key(
            computer.id, host_key=probed["host_key"]
        )
        assert trusted.health.status == "online"
        assert trusted.host_key == probed["host_key"]
        assert trusted.host_fingerprint == probed["host_fingerprint"]
    finally:
        await rebuilt.stop()
