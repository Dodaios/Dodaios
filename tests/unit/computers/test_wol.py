"""Tests for Wake-on-LAN magic packets, service validation, and HTTP routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.computers import wol
from dodaios.computers.models import Computer
from dodaios.computers.service import ComputerError, ComputerService
from dodaios.computers.store import ComputerStore
from dodaios.ui.web import computers_routes


def test_normalize_mac_accepts_common_formats_and_rejects_bad_input() -> None:
    assert wol.normalize_mac("aa:bb:cc:dd:ee:ff") == "AA:BB:CC:DD:EE:FF"
    assert wol.normalize_mac("01-23-45-67-89-ab") == "01:23:45:67:89:AB"
    assert wol.normalize_mac("0123456789ab") == "01:23:45:67:89:AB"
    for bad in ("", "not-a-mac", "AA:BB:CC:DD:EE", "GG:BB:CC:DD:EE:FF"):
        with pytest.raises(ValueError, match="MAC"):
            wol.normalize_mac(bad)


def test_normalize_broadcast_validates_ipv4_only() -> None:
    assert wol.normalize_broadcast(None) == "255.255.255.255"
    assert wol.normalize_broadcast("  ") == "255.255.255.255"
    assert wol.normalize_broadcast("192.168.1.255") == "192.168.1.255"
    for bad in ("example.com", "fe80::1", "999.1.1.1"):
        with pytest.raises(ValueError, match="IPv4"):
            wol.normalize_broadcast(bad)


def test_build_magic_packet_is_standard_102_bytes() -> None:
    packet = wol.build_magic_packet("00:11:22:33:44:55")
    assert len(packet) == 102
    assert packet[:6] == b"\xff" * 6
    assert packet[6:] == bytes.fromhex("001122334455") * 16


def test_send_magic_packet_broadcasts_over_udp(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[bytes, tuple[str, int], list[tuple[int, int, int]]]] = []

    class _FakeSocket:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            self.opts: list[tuple[int, int, int]] = []

        def __enter__(self) -> _FakeSocket:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def setsockopt(self, level: int, opt: int, val: int) -> None:
            self.opts.append((level, opt, val))

        def sendto(self, data: bytes, addr: tuple[str, int]) -> int:
            sent.append((data, addr, list(self.opts)))
            return len(data)

    monkeypatch.setattr(wol.socket, "socket", _FakeSocket)
    mac, bcast = wol.send_magic_packet("aa-bb-cc-dd-ee-ff", "192.168.10.255")
    assert mac == "AA:BB:CC:DD:EE:FF"
    assert bcast == "192.168.10.255"
    assert len(sent) == 1
    assert sent[0][0] == wol.build_magic_packet("AA:BB:CC:DD:EE:FF")
    assert sent[0][1] == ("192.168.10.255", 9)


@pytest.mark.asyncio
async def test_service_set_wol_and_wake_enforces_invariants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    store.add(
        Computer(
            id="c_lan",
            name="Studio PC",
            host="192.168.1.50",
            created_at=1.0,
        )
    )
    service = ComputerService(store)

    with pytest.raises(ComputerError) as unconfigured:
        await service.wake("c_lan")
    assert unconfigured.value.status == 400
    assert unconfigured.value.kind == "wol_unconfigured"

    updated = service.set_wol(
        "c_lan", mac_address="aa-bb-cc-11-22-33", wol_broadcast="192.168.1.255"
    )
    assert updated.mac_address == "AA:BB:CC:11:22:33"
    assert updated.wol_broadcast == "192.168.1.255"

    calls: list[tuple[str, str | None]] = []

    def _fake_send(mac: str, broadcast: str | None = None) -> tuple[str, str]:
        calls.append((mac, broadcast))
        return mac, broadcast or wol.DEFAULT_BROADCAST

    monkeypatch.setattr(wol, "send_magic_packet", _fake_send)
    result = await service.wake("c_lan")
    assert result == {
        "ok": True,
        "mac_address": "AA:BB:CC:11:22:33",
        "broadcast": "192.168.1.255",
        "port": 9,
    }
    assert calls == [("AA:BB:CC:11:22:33", "192.168.1.255")]

    # Clearing MAC disables WoL again.
    cleared = service.set_wol("c_lan", mac_address="")
    assert cleared.mac_address is None
    assert cleared.wol_broadcast is None


def test_wol_routes_save_and_wake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    store.add(
        Computer(
            id="c_box",
            name="Home Server",
            host="192.168.1.80",
            created_at=1.0,
        )
    )
    service = ComputerService(store)
    monkeypatch.setattr(computers_routes, "get_service", lambda: service)
    monkeypatch.setattr(
        wol, "send_magic_packet", lambda mac, bcast=None: (mac, bcast or "255.255.255.255")
    )

    app = FastAPI()
    app.include_router(computers_routes.router)
    with TestClient(app) as client:
        bad = client.put("/api/computers/c_box/wol", json={"mac_address": "invalid"})
        assert bad.status_code == 400

        saved = client.put(
            "/api/computers/c_box/wol",
            json={"mac_address": "de:ad:be:ef:00:01", "wol_broadcast": "192.168.1.255"},
        )
        assert saved.status_code == 200
        assert saved.json()["mac_address"] == "DE:AD:BE:EF:00:01"

        woke = client.post("/api/computers/c_box/wake")
        assert woke.status_code == 200
        assert woke.json()["ok"] is True
        assert woke.json()["mac_address"] == "DE:AD:BE:EF:00:01"
