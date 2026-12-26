"""Minimal same-machine WebRTC signalling. No remote servers or media relay."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from dataclasses import dataclass
from typing import Any, AsyncIterator

from aiohttp import WSMsgType, web

log = logging.getLogger(__name__)
SIGNALS = {"offer", "answer", "iceCandidate", "icecandidate", "candidate"}
CONFIG = {
    "type": "config",
    "protocolVersion": "1.3.0",
    "peerConnectionOptions": {"iceServers": []},
}


async def emit(ws, value: dict) -> bool:
    if ws and not ws.closed:
        try:
            async with asyncio.timeout(2.5):
                await ws.send_json(value, dumps=compact)
            return True
        except (ConnectionError, RuntimeError, TimeoutError):
            log.debug("A local peer disconnected during a write")
    return False


def compact(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


async def packets(ws) -> AsyncIterator[dict[str, Any]]:
    async for msg in ws:
        if msg.type != WSMsgType.TEXT:
            continue
        try:
            payload = json.loads(msg.data)
        except (ValueError, RecursionError):
            continue
        if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
            continue
        kind = payload["type"]
        if kind == "ping":
            await emit(ws, {**payload, "type": "pong"})
        elif kind != "pong":
            yield payload


@dataclass
class Receiver:
    wire: web.WebSocketResponse
    joined: bool = False


class Signalling:
    def __init__(self):
        self.engine = None
        self.registered = False
        self.viewers: dict[str, Receiver] = {}
        self.sequence = 101

    async def join(self):
        if self.registered and self.engine:
            for uid, guest in list(self.viewers.items()):
                if guest.joined:
                    continue
                guest.joined = True
                sent = await emit(
                    self.engine,
                    {
                        "type": "playerConnected",
                        "playerId": uid,
                        "dataChannel": True,
                        "sfu": False,
                        "sendOffer": True,
                    },
                )
                if not sent:
                    guest.joined = False
                else:
                    log.info("Receiver %s joined", uid)

    async def connect_engine(self, request):
        if self.engine and not self.engine.closed:
            raise web.HTTPConflict()
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=192 * 1024)
        await ws.prepare(request)
        self.engine = ws
        self.registered = False
        log.info("Local streamer connected")
        try:
            await emit(ws, {"type": "identify"})
            await emit(ws, CONFIG)
            async for event in packets(ws):
                kind = event["type"]
                if kind in ("endpointId", "streamerId"):
                    await emit(
                        ws, {"type": "endpointIdConfirm", "committedId": "Canopy"}
                    )
                    self.registered = True
                    log.info("Local streamer registered")
                    await self.join()
                elif kind in SIGNALS:
                    guest = self.viewers.get(str(event.pop("playerId", "")))
                    if guest:
                        if kind == "offer":
                            log.info("Forwarding local WebRTC offer")
                        await emit(guest.wire, event)
                elif kind == "disconnectPlayer":
                    guest = self.viewers.get(str(event.get("playerId")))
                    if guest:
                        await guest.wire.close(code=1011)
                else:
                    log.debug("Streamer event %.40s", kind)
        finally:
            if self.engine is ws:
                self.engine = None
                self.registered = False
                for guest in self.viewers.values():
                    guest.joined = False
                log.info("Local streamer disconnected")
        return ws

    async def connect_viewer(self, request):
        if len(self.viewers) >= 3:
            raise web.HTTPTooManyRequests()
        uid = str(self.sequence)
        self.sequence += 1
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=192 * 1024)
        await ws.prepare(request)
        self.viewers[uid] = Receiver(ws)
        try:
            await emit(ws, CONFIG)
            await self.join()
            async for event in packets(ws):
                if event["type"] not in SIGNALS or event["type"] == "offer":
                    continue
                event["playerId"] = uid
                if event["type"] == "answer":
                    log.info("Receiver %s answered", uid)
                await emit(self.engine, event)
        finally:
            self.viewers.pop(uid, None)
            await emit(self.engine, {"type": "playerDisconnected", "playerId": uid})
            log.info("Receiver %s left", uid)
        return ws

    async def close(self):
        sockets = [v.wire for v in self.viewers.values()]
        if self.engine is not None:
            sockets.append(self.engine)
        for ws in sockets:
            with contextlib.suppress(ConnectionError):
                await ws.close(code=1001)
