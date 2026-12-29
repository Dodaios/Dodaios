"""Loopback-only Canopy player, event bridge and on-demand installer."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import logging
import math
import os
import re
import secrets
import socket
import sys
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

import aiohttp
from aiohttp import web

from station import PAGES
from station.control import Seats, Tunnel, parse_command, valid_helm
from station.delivery import Shelf, catalogue_busy
from station.history import History
from station.impressions import MAX_IMAGE, SUFFIXES, PrintError
from station.installer import APP, InstallError, host_target, release_is_bound
from station.ledger import Checkpoints, checkpoint
from station.linked import linked_workspaces
from station.observation import StudioFeed
from station.outputs import Deliveries
from station.peer_owner import SOCKET_SCOPE_KEY, peer_is_local_user
from station.photos import PhotoError, Photos
from station.process import DIMENSIONS, PROFILES, Game, ample_memory
from station.production import MEDIA, SOLIDS, Production
from station.setup_copy import offered_setup, verified_setup
from station.stream import Signalling, emit, packets

ROOT = Path(__file__).absolute().parent.parent
LOG = logging.getLogger("canopy")
APPS = frozenset(
    f"http://{host}:{port}"
    for host in ("127.0.0.1", "localhost", "[::1]")
    for port in (47821, 47822, 47921, 5173, 5174)
)
MAX_MODEL = 64 * 1024 * 1024
DESK_VIEWS = frozenset(("seat", "trio", "tools", "files", "face", "code", "hands"))
NEAR_DESKS = 6
# Without a viewer the scene stops drawing, then waits for the next visit. It
# leaves earlier when another program needs the memory.
PARK_AFTER = 5.0
PARK_LIMIT = 1800.0
# The hash of the running game must not compete with its first pictures.
VERIFY_AFTER = 25.0
CAMERAS = DESK_VIEWS | {"view", "pick", "team", "map"}


def allowed_roots(base):
    marker = base / "workspaces.json"
    try:
        if not marker.is_file() or marker.is_symlink() or marker.stat().st_size > 8192:
            return []
        parts = json.loads(marker.read_text(encoding="utf-8-sig"))
        if not isinstance(parts, list):
            return []
        return [
            Path(p)
            for p in parts[:8]
            if isinstance(p, str)
            and Path(p).is_absolute()
            and not p.startswith(("//", "\\\\"))
            and ".." not in Path(p).parts
        ]
    except (ValueError, OSError):
        LOG.warning("No local workspaces selected")
        return []


class Station:
    def __init__(self, args):
        self.args = args
        # Windows setup keeps checked resources beside the per-user launcher.
        # Frozen Unix launchers carry the portal inside their application tree.
        resources = ROOT
        if getattr(sys, "frozen", False):
            resources = args.base / "Station" if sys.platform == "win32" else Path(sys._MEIPASS)
        self.resources = resources / "Portal"
        self.origins = {f"http://{h}:{args.port}" for h in ("localhost", "127.0.0.1")}
        self.token = secrets.token_urlsafe(34)
        self.bus = Tunnel(self.on_stats)
        self.gate = Signalling()
        self.game = Game(args, self.bus)
        # A development renderer always writes to the isolated test profile.
        self.photos = Photos(
            args.base, destination=(args.base / "Proofs") if self.game.staging else None
        )
        self.args.captures = None
        self.closed = asyncio.Event()
        self.controllers = set()
        self.pilot = None
        self.surfaces = {}
        self.feed = None
        self.roots = allowed_roots(args.base)
        self.refresh_roots = 0.0
        self.seats = Seats()
        self.history = History(args.base)
        self.bundle = None if release_is_bound() else args.base / "Canopy-Setup.exe"
        self.downloads = {}
        self.stats = {}
        self.camera_serial = 0
        self.camera_pending = None
        self.camera_sent_at = 0.0
        self.camera_supported = False
        # Occupied desks around the camera, nearest first. Reported by the game.
        self.near: tuple[int, ...] = ()
        self.selected_uid = ""
        self._displayed = None
        self._holding = False
        self._displayed_at = 0.0
        self.stats_at = 0.0
        self.frame = {}
        self.words = {}
        word_file = self.resources / "words.json"
        if word_file.is_file():
            self.words = json.loads(word_file.read_text(encoding="utf-8"))
        self.language = "de"
        self.expose = True
        self.eco = False
        self.recheck = asyncio.Event()
        self.action = None
        self.operation = ""
        self.load = None
        self.proof = None
        # The desktop starts this station because a person opened the campus.
        self.expected = os.environ.get("CANOPY_ARRIVAL") == "1"
        self.background = []
        self.unused_since = None
        self.asset_lock = asyncio.Lock()
        self.feed_lock = asyncio.Lock()
        self.shelf = Shelf(args.base)
        self.production = Production()
        self.journal = Checkpoints(args.base)
        self.checkpoint_lock = asyncio.Lock()
        self.outputs = Deliveries(args.data, self.roots, incoming=self.shelf.tray)
        self.output_epoch = 0
        self.model = None
        self.site = None
        self.page_rev = 0
        self.generation = 0

    @web.middleware
    async def guard(self, request, handler):
        if request.remote != "127.0.0.1" or request.transport is None:
            raise web.HTTPForbidden()
        # Every account on the computer can connect here, with any header it likes.
        ends = {
            SOCKET_SCOPE_KEY: True,
            "client": request.transport.get_extra_info("peername"),
            "server": request.transport.get_extra_info("sockname"),
        }
        if not await asyncio.to_thread(peer_is_local_user, ends):
            raise web.HTTPForbidden()
        own = "http://" + request.headers.get("Host", "").lower()
        if own not in self.origins:
            raise web.HTTPForbidden()
        origin = request.headers.get("Origin")
        if request.path == "/join-ready":
            # A detached preview can only identify a player. Its temporary port
            # has no access to the frame, session, downloads or control socket.
            preview = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{3,4})", origin or "")
            if not preview or origin in APPS or not 1024 <= int(preview.group(1)) <= 65535:
                raise web.HTTPForbidden()
        elif request.path == "/ready":
            if origin and origin not in APPS and origin not in self.origins:
                raise web.HTTPForbidden()
        elif request.path.startswith("/engine/"):
            if not self.game.alive or not secrets.compare_digest(
                request.match_info.get("ticket", "").encode(), self.bus.nonce.encode()
            ):
                raise web.HTTPForbidden()
        elif request.path == "/download":
            ticket = request.query.get("ref", "")
            if self.downloads.pop(ticket, 0) < time.monotonic() or (origin and origin != own):
                raise web.HTTPForbidden()
        elif request.path == "/" or request.path[1:] in PAGES:
            if origin and origin not in APPS and origin not in self.origins:
                raise web.HTTPForbidden()
        else:
            if origin and origin != own:
                raise web.HTTPForbidden()
            if request.headers.get("Sec-Fetch-Site") not in (
                None,
                "same-origin",
                "none",
            ):
                raise web.HTTPForbidden()
            if request.path != "/session":
                token = request.headers.get("X-Canopy-Session") or request.query.get("token", "")
                if not secrets.compare_digest(token.encode(), self.token.encode()):
                    raise web.HTTPForbidden()
        response = await handler(request)
        if request.path in ("/ready", "/join-ready") and origin:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
        response.headers.update(
            {
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Permissions-Policy": "geolocation=(), microphone=(), camera=(), payment=()",
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "font-src 'self'; media-src 'self' blob:; img-src 'self' data:; "
                    "connect-src 'self' ws://" + own[7:] + "; base-uri 'none'; form-action 'none'; "
                    "frame-ancestors 'self' " + " ".join(sorted(APPS))
                ),
            }
        )
        return response

    def app(self):
        app = web.Application(client_max_size=MAX_MODEL + 1, middlewares=[self.guard])
        app.add_routes(
            [
                web.get("/ready", self.ready),
                web.get("/join-ready", self.ready),
                web.get("/session", self.session),
                web.get("/screen", self.screen),
                web.get("/control", self.control),
                web.get("/engine/{ticket}", self.gate.connect_engine),
                web.post("/manage/{action}", self.manage),
                web.get("/download", self.download),
                web.post("/model/{suffix}", self.upload),
                web.post("/image/{suffix}", self.image),
                web.post("/edition/{uid}", self.edition),
                web.post("/exhibit/{uid}", self.exhibit),
                web.post("/from-desk", self.from_desk),
                web.post("/photo", self.photo),
                web.post("/site/{op}", self.web_draft),
                web.get("/", self.file),
                web.get("/{resource}", self.file),
            ]
        )
        app.on_startup.append(self.open)
        app.on_shutdown.append(self.shutdown)
        return app

    async def ready(self, request):
        status = self.game.status()
        return web.json_response(
            {"app": APP, "version": status["version"], "installed": status["installed"]}
        )

    def status(self):
        return {
            "type": "status",
            "app": APP,
            "phase_game": self.game.state,
            **self.game.status(),
            "quality": self.game.resolution,
            "graphics": self.game.graphics,
            "profiles": PROFILES,
            "extra": self.expose,
            "eco": self.eco,
            "model": self.model,
            "workshop": self.production.public(),
            "shelf": self.shelf.records,
            "incoming": not self.shelf.error,
            "page": bool(self.site),
            "revision": self.page_rev,
            "download": bool(
                self.bundle and self.bundle.is_file() and not self.bundle.is_symlink()
            ),
            "live": bool(self.frame.get("online")),
            "staging": self.game.staging,
            "nativePhoto": self.args.captures is not None,
        }

    async def session(self, request):
        return web.json_response({**self.status(), "token": self.token})

    async def file(self, request):
        # All paths originate in the application manifest. A request can only
        # select a predeclared resource and never contributes a path segment.
        assets = {name: self.resources / name for name in PAGES}
        path = assets.get(request.match_info.get("resource", "index.html"))
        if path is None:
            raise web.HTTPNotFound()
        if not path.is_file() or path.is_symlink():
            raise web.HTTPNotFound()
        response = web.FileResponse(path)
        # Windows file associations can change the system MIME table.
        response.content_type = {
            ".js": "text/javascript",
            ".css": "text/css",
            ".json": "application/json",
            ".html": "text/html",
            ".jpg": "image/jpeg",
        }[path.suffix]
        return response

    async def download(self, request):
        selected = await asyncio.to_thread(verified_setup, self.args.base)
        if not selected or selected != self.bundle:
            if getattr(sys, "frozen", False):
                self.bundle = None
            raise web.HTTPNotFound()
        return web.FileResponse(
            selected,
            headers={
                "Content-Disposition": 'attachment; filename="Canopy-Setup.exe"',
                "Content-Type": "application/octet-stream",
            },
        )

    async def settle_renderer(self):
        # A second launch may arrive before the first subprocess finishes
        # closing. Preserve the request and do not attach it to the old peer.
        pending = self.action
        if pending and not pending.done() and self.operation in ("stop", "restart", "quality"):
            await asyncio.shield(pending)
        if self.game.stopping:
            async with self.game.lock:
                pass  # The shutdown lock deliberately covers the full process wait.

    async def manage(self, request):
        op = request.match_info["action"]
        if op == "download":
            t = time.monotonic()
            self.downloads = {k: v for k, v in self.downloads.items() if v > t}
            if len(self.downloads) > 4:
                raise web.HTTPTooManyRequests()
            uid = secrets.token_urlsafe(24)
            self.downloads[uid] = t + 40
            return web.json_response({"url": "/download?ref=" + uid})
        if op not in {"install", "uninstall", "stop", "restart", "quality", "exit"}:
            raise web.HTTPNotFound()
        if op in ("quality", "restart"):
            await self.settle_renderer()
        if self.action and not self.action.done():
            raise web.HTTPConflict()
        if op == "exit":
            self.closed.set()
            return web.json_response({"ok": True})
        if op in ("install", "uninstall") and self.game.staging:
            raise web.HTTPBadRequest()
        if op == "quality":
            quality = request.query.get("mode", "")
            preset = request.query.get("preset")
            if quality not in DIMENSIONS or (
                preset is not None and (preset not in PROFILES or PROFILES[preset][0] != quality)
            ):
                raise web.HTTPBadRequest()
            if preset is not None:
                self.game.graphics = preset
                self.eco = PROFILES[preset][1] == 30
            self.game.resolution = quality
            if not self.game.alive:
                await self.publish(self.status())
                return web.json_response(self.status())
        self.operation = op
        self.action = asyncio.create_task(self.perform(op))
        return web.json_response({"ok": True}, status=202)

    async def perform(self, op):
        try:
            if self.load and not self.load.done():
                await self.load
            if op != "install" or self.game.alive:
                self.revoke_selection()
                await self.game.stop()
            if op in ("install", "uninstall"):
                operation = getattr(self.game.installer, op)
                await asyncio.to_thread(operation)
            elif op in ("quality", "restart"):
                await self.launch_renderer()
        except InstallError as err:
            LOG.warning("Package action failed: %s", err.code)
        except OSError as err:
            LOG.warning("Local operation failed: %s", type(err).__name__)
        finally:
            await self.publish(self.status())

    def production_frame(self):
        state = self.production.wire()
        state["desk_products"] = self.production.desk_products() if self.expose else []
        if not self.expose:
            state["focus"] = None
        self.bus.send(state)
        self.production.changed = False

    def exhibit_object(self, entry, source="manual", **identity):
        self.model = entry
        self.production.model(entry, source, **identity)
        self.bus.send({"type": "object", "value": entry["id"]})
        self.production_frame()

    async def image(self, request):
        fmt = SUFFIXES.get(request.match_info["suffix"])
        if not fmt or not request.content_length or request.content_length > MAX_IMAGE:
            raise web.HTTPBadRequest()
        if self.asset_lock.locked():
            raise web.HTTPConflict()
        async with self.asset_lock:
            if len(self.production.images) >= 18:
                raise web.HTTPTooManyRequests()
            try:
                job = await asyncio.to_thread(self.shelf.prints.receive, await request.read(), fmt)
            except PrintError:
                return web.json_response({"error": "invalid_image"}, status=422)
            except OSError:
                raise web.HTTPServiceUnavailable() from None
            self.production.image(job)
            self.production_frame()
            await self.publish(self.status())
            return web.json_response(job)

    async def edition(self, request):
        uid = request.match_info["uid"]
        if self.asset_lock.locked():
            raise web.HTTPConflict()
        async with self.asset_lock:
            present = next((x for x in self.production.gallery if x.uid == uid), None)
            if not present or not await asyncio.to_thread(self.shelf.prints.verified, uid):
                raise web.HTTPNotFound()
            if not self.production.image(present.wire()):
                raise web.HTTPTooManyRequests()
            self.production_frame()
            await self.publish(self.status())
            return web.json_response({"ok": True})

    async def upload(self, request):
        from station.objects import ModelError

        suffix = request.match_info["suffix"]
        if (
            suffix not in SOLIDS
            or request.content_length is None
            or request.content_length > MAX_MODEL
        ):
            raise web.HTTPBadRequest()
        if self.asset_lock.locked():
            raise web.HTTPConflict()
        async with self.asset_lock:
            if len(self.production.models) >= 18:
                raise web.HTTPTooManyRequests()
            block = await request.read()
            try:
                entry = await asyncio.to_thread(self.shelf.receive, block, suffix)
            except ModelError:
                return web.json_response({"error": "invalid_model"}, status=422)
            except OSError:
                raise web.HTTPServiceUnavailable() from None
            self.exhibit_object(entry)
            await self.publish(self.status())
            return web.json_response(self.model)

    async def exhibit(self, request):
        if self.asset_lock.locked():
            raise web.HTTPConflict()
        async with self.asset_lock:
            try:
                info = await asyncio.to_thread(self.shelf.choose, request.match_info["uid"])
            except OSError:
                raise web.HTTPServiceUnavailable() from None
            if not info:
                raise web.HTTPNotFound()
            self.model = info
            self.production.select(info["id"])
            self.bus.send({"type": "object", "value": info["id"]})
            self.production_frame()
            await self.publish(self.status())
            return web.json_response(info)

    async def photo(self, request):
        if request.can_read_body or request.query_string:
            raise web.HTTPBadRequest()
        if not self.args.captures:
            raise web.HTTPServiceUnavailable()
        if not self.render_attached() or not self.controllers or not self.stats.get("ready"):
            raise web.HTTPConflict()
        width, height = DIMENSIONS[self.game.resolution]
        if (self.stats.get("width"), self.stats.get("height")) != (width, height):
            raise web.HTTPConflict()
        try:
            result = await self.photos.capture(self.bus.send, width, height)
        except PhotoError as err:
            return web.json_response({"error": err.code}, status=429 if err.code == "busy" else 503)
        return web.json_response(result)

    async def from_desk(self, request):
        """Recheck a selected edit on demand. No file names cross this boundary."""
        from station.objects import ModelError
        from station.sites import SiteError, analyze_site

        if not request.content_length or request.content_length > 384:
            raise web.HTTPBadRequest()
        try:
            event = json.loads(await request.read())
        except (ValueError, RecursionError):
            raise web.HTTPBadRequest() from None
        if not isinstance(event, dict) or set(event) != {
            "agent",
            "receipt",
            "at_ms",
            "kind",
        }:
            raise web.HTTPBadRequest()
        agent, receipt, when, kind = (event[k] for k in ("agent", "receipt", "at_ms", "kind"))
        if (
            not all(
                isinstance(s, str) and len(s) == 20 and all(c in "0123456789abcdef" for c in s)
                for s in (agent, receipt)
            )
            or type(when) is not int
            or not 0 < when < 2**53
            or kind not in ("html", "obj")
        ):
            raise web.HTTPBadRequest()

        selected = self.stats.get("selected", -1)
        generation = self.generation

        def current():
            if (
                not self.controllers
                or not self.render_attached()
                or self.camera_pending is not None
                or self._holding
                or not self.expose
                or generation != self.generation
                or selected not in range(38)
                or self.stats.get("selected") != selected
                or not self.stats.get("ready")
                or not self.frame.get("online")
            ):
                return False
            rows = self.frame.get("agents", [])
            row = (rows[selected] or {}) if selected < len(rows) else {}
            detail = row.get("excerpt") or {}
            return (
                row.get("id") == agent
                and row.get("receipt") == receipt
                and detail.get("agent_id") == agent
                and detail.get("at_ms") == when
                and detail.get("artifact") == kind
            )

        if self.asset_lock.locked() or not current():
            raise web.HTTPConflict()
        async with self.asset_lock:
            # Keep the offer fingerprint and the read-only roster on the
            # same instance, with no concurrent use of the feed's cache.
            async with self.feed_lock:
                if self.feed is None or not current():
                    raise web.HTTPConflict()
                item = await asyncio.to_thread(self.feed.artifact, agent, receipt, when)
            if not item or item[0] != kind or not current():
                raise web.HTTPConflict()
            try:
                if kind == "html":
                    page = await asyncio.to_thread(analyze_site, item[1])
                    if not current():
                        raise web.HTTPConflict()
                    self.site = page
                    self.page_rev += 1
                    self.generation += 1
                    self.recheck.set()
                else:
                    # Preserve the initial destination across the whole
                    # handoff, including a re-stage after a sharing failure.
                    if len(self.production.models) >= 18:
                        raise web.HTTPTooManyRequests()
                    expected_catalogue = await asyncio.to_thread(self.shelf.catalogue_stamp)
                    for delay in (0.035, 0.125, None):
                        if not current():
                            raise web.HTTPConflict()
                        async with self.shelf.stage(item[1], kind) as pending:
                            # A sharing violation can outlive a turn. Retry only
                            # after rechecking the bytes and current selection.
                            async with self.feed_lock:
                                if self.feed is None or not current():
                                    raise web.HTTPConflict()
                                confirmed = await asyncio.to_thread(
                                    self.feed.artifact, agent, receipt, when
                                )
                                if confirmed != item or not current():
                                    raise web.HTTPConflict()
                                # No await between authorization, install and display.
                                try:
                                    self.model = self.shelf.commit(
                                        pending, expected_catalogue=expected_catalogue
                                    )
                                except OSError as err:
                                    if delay is None or not catalogue_busy(err):
                                        raise
                                else:
                                    fingerprint = hashlib.sha256(
                                        (receipt + str(when) + self.model["id"]).encode()
                                    ).hexdigest()[:20]
                                    self.exhibit_object(
                                        self.model,
                                        "agent",
                                        owner=agent,
                                        receipt=receipt,
                                        key=fingerprint,
                                    )
                                    break
                        await asyncio.sleep(delay)
            except (ModelError, SiteError):
                raise web.HTTPUnprocessableEntity() from None
            except OSError:
                raise web.HTTPServiceUnavailable() from None
            await self.publish(self.status())
            return web.json_response({"ok": True, "kind": kind})

    async def web_draft(self, request):
        from station.sites import MAX_BYTES, SiteError, analyze_site

        op = request.match_info["op"]
        if op not in ("upload", "clear"):
            raise web.HTTPNotFound()
        if self.asset_lock.locked():
            raise web.HTTPConflict()
        async with self.asset_lock:
            if op == "clear":
                self.site = None
            else:
                if request.content_length is None or request.content_length > MAX_BYTES:
                    raise web.HTTPBadRequest()
                try:
                    self.site = await asyncio.to_thread(analyze_site, await request.read())
                except SiteError:
                    return web.json_response({"error": "invalid_site"}, status=422)
            self.page_rev += 1
            self.generation += 1
            self.recheck.set()
            await self.publish(self.status())
            return web.json_response({"ok": True, "active": bool(self.site)})

    async def collect_agents(self):
        """Only completed local output events are admitted to a visible studio."""
        from station.objects import ModelError

        while True:
            await asyncio.sleep(0.40)
            work = self.production
            if (
                not (work.automatic and self.gate.viewers and self.game.alive)
                or self.asset_lock.locked()
            ):
                continue
            if max(len(work.models), len(work.images)) >= 18:
                continue
            epoch = self.output_epoch
            event = await asyncio.to_thread(self.outputs.poll)
            if not event or event.key in work.recorded:
                continue
            identity = dict(owner=event.owner, receipt=event.receipt, key=event.key)
            async with self.asset_lock:
                if not work.automatic or epoch != self.output_epoch or not self.gate.viewers:
                    continue
                try:
                    if event.format in MEDIA:
                        picture = await asyncio.to_thread(
                            self.shelf.prints.receive, event.body, event.format
                        )
                        if work.automatic and epoch == self.output_epoch and self.gate.viewers:
                            work.image(picture, "agent", **identity)
                    else:
                        previous = await asyncio.to_thread(self.shelf.catalogue_stamp)
                        async with self.shelf.stage(event.body, event.format) as pending:
                            if (
                                not work.automatic
                                or epoch != self.output_epoch
                                or not self.gate.viewers
                            ):
                                continue
                            model = self.shelf.commit(pending, expected_catalogue=previous)
                            self.exhibit_object(model, "agent", **identity)
                except (PrintError, ModelError, OSError) as exc:
                    LOG.warning(
                        "Unable to publish a completed work item (%s)",
                        type(exc).__name__,
                    )
                    await self.publish(
                        {"type": "image_error" if event.format in MEDIA else "model_error"}
                    )
                    continue
                self.production_frame()
                await self.publish(self.status())

    async def collect_models(self):
        # This consumer lives only while the optional station is open.
        while True:
            if (
                self.gate.viewers
                and self.game.alive
                and not self.asset_lock.locked()
                and max(len(self.production.models), len(self.production.images)) < 18
            ):
                async with self.asset_lock:
                    new = await asyncio.to_thread(self.shelf.collect)
                    if new and new.get("error"):
                        await self.publish(
                            {
                                "type": "site_error"
                                if new["error"] == "invalid_site"
                                else "image_error"
                                if new["error"] == "invalid_image"
                                else "model_error"
                            }
                        )
                    elif new and new.get("print"):
                        self.production.image(new["print"], "inbox")
                        self.production_frame()
                        await self.publish(self.status())
                    elif new and new.get("site"):
                        self.site = new["site"]
                        self.page_rev += 1
                        self.generation += 1
                        self.recheck.set()
                        await self.publish(self.status())
                    elif new:
                        self.exhibit_object(new, "inbox")
                        await self.publish(self.status())
            await asyncio.sleep(0.60)

    async def launch_renderer(self):
        # Camera receipts belong to one renderer and its private datagram
        # endpoint. Waiting for an old receipt blocks the first desk frame,
        # which the new renderer needs before it can report readiness.
        self.stats = {}
        self.stats_at = 0.0
        self.camera_supported = False
        self.camera_pending = None
        self.camera_serial = 0
        self.selected_uid = ""
        self._displayed = None
        await self.game.launch()

    async def screen(self, request):
        if not web.WebSocketResponse().can_prepare(request).ok:
            raise web.HTTPBadRequest()
        await self.settle_renderer()
        if not self.game.status()["installed"]:
            raise web.HTTPConflict()
        if self._holding:
            self.redact()
        compat = request.query.get("profile") == "compat"
        if self.expected:
            self.expected = False
            if compat and self.load:
                # The early start could not know that this browser needs the software profile.
                await self.load
                await self.game.stop()
        if (
            not self.game.alive
            and not self.game.stopping
            and not (self.load and not self.load.done())
        ):
            self.game.software_profile = compat
            zone = request.query.get("map")
            if zone in ("0", "1", "2", "3"):
                self.game.zone = int(zone)
            self.load = asyncio.create_task(self.launch_renderer())
        self.unused_since = None
        if self.game.alive:
            # A parked scene draws again before its first viewer arrives.
            self.bus.send({"type": "budget", "value": 30 if self.eco else 60})
        try:
            return await self.gate.connect_viewer(request)
        finally:
            if not self.gate.viewers:
                # The last viewer owns the user selection. A menu left open in
                # a separate tab must not keep receiving the previous code.
                if self.stats.get("selected", -1) != -1 and self.game.alive:
                    self.bus.send({"type": "view", "value": "home", "cut": True})
                self.revoke_selection()

    def render_attached(self):
        return bool(
            self.gate.viewers
            and self.game.alive
            and not self.game.stopping
            and self.stats
            and time.monotonic() - self.stats_at < (6.0 if self.stats.get("ready") else 45.0)
        )

    def forget_windows(self):
        clear = getattr(self.feed, "forget_windows", None)
        if clear:
            clear()

    def revoke_selection(self):
        if self.pilot is not None:
            self.bus.send({"type": "flight", "value": "cancel"})
        self.pilot = None
        self.forget_windows()
        self.stats = {}
        self.stats_at = 0.0
        self.near = ()
        self.camera_pending = None
        self.selected_uid = ""
        self.redact()
        self.recheck.set()

    def _desk_key(self):
        """Check the last visible roster against the current seat allocation."""
        seat = self.stats.get("selected", -1)
        zone = self.stats.get("map")
        rows = self.frame.get("agents", [])
        if (
            not self.camera_supported
            or not self.controllers
            or not self.expose
            or not self.render_attached()
            or not self.stats.get("ready")
            or self.stats.get("view") not in DESK_VIEWS
            or zone not in range(4)
            or seat not in range(min(38, len(rows)))
            or not self.frame.get("online")
            or not self.selected_uid
        ):
            return None
        row = rows[seat] or {}
        receipt = row.get("receipt")
        if row.get("excerpt") and row["excerpt"].get("agent_id") != self.selected_uid:
            return None
        if not self._same_actor(row, self.selected_uid, receipt):
            return None
        if not self._same_actor(self.seats.positions[seat], self.selected_uid, receipt):
            return None
        if sum(bool(r and r.get("id") == self.selected_uid) for r in rows) != 1:
            return None
        return seat, zone, self.selected_uid, receipt

    @staticmethod
    def _same_actor(row, uid, receipt):
        return bool(
            row
            and row.get("active") is True
            and row.get("state") in ("running", "waiting")
            and row.get("id") == uid
            and row.get("receipt") == receipt
            and all(
                isinstance(s, str) and len(s) == 20 and all(c in "0123456789abcdef" for c in s)
                for s in (uid, receipt)
            )
        )

    @staticmethod
    def _target(command):
        if command["type"] == "view":
            return command["value"], command.get("seat", -1)
        return command["type"], command.get("value", -1)

    def request_camera(self, command, *, expire=False):
        # Snapshot the identity, not just the furniture. Roster assignment is
        # suspended until the renderer has applied this particular command.
        if not expire:
            view, seat = self._target(command)
            hold = bool(
                self._displayed
                and self.camera_pending is None
                and not self._holding
                and time.monotonic() - self._displayed_at < 1.1
                and view in DESK_VIEWS
                and seat == self._displayed[0]
                and self._desk_key() == self._displayed
            )
            # Always revoke public excerpts and in-flight document offers.
            # Only the existing native surface can survive this lens change.
            self.redact(hold=hold)
        if self.camera_supported:
            self.camera_serial += 1
            command = {**command, "cameraSerial": self.camera_serial}
        if self.camera_supported or expire:
            self.camera_pending = command
            self.camera_sent_at = time.monotonic()
        self.bus.send(command)

    def expire_desk(self, seat):
        # Suppress the old host link and content before any replacement is
        # shown. Only a fresh selection can reveal the next desk occupant.
        self.forget_windows()
        self.selected_uid = ""
        if self.frame:
            agents = list(self.frame.get("agents", []))
            if seat in range(len(agents)):
                agents[seat] = None
            self.frame = {**self.frame, "agents": agents}
        self.redact()
        self.request_camera({"type": "view", "value": "home", "cut": True}, expire=True)

    async def control(self, request):
        if len(self.controllers) >= 7:
            raise web.HTTPTooManyRequests()
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=8192)
        await ws.prepare(request)
        self.controllers.add(ws)
        if self._holding:
            self.redact()
        self.recheck.set()
        try:
            await emit(ws, self.status())
            if self.stats and not self.render_attached():
                self.revoke_selection()
            if self.stats:
                await emit(ws, self.stats)
            if self.frame:
                await emit(ws, self.frame)
            async for event in packets(ws):
                cmd = parse_command(event)
                if not cmd:
                    continue
                op = cmd["type"]
                if op == "flight":
                    if (
                        not self.game.alive
                        or self.game.stopping
                        or self.camera_pending
                        or self.stats.get("view") != "kestrel"
                    ):
                        continue
                    if self.pilot is None and cmd["value"] == "board":
                        self.pilot = ws
                    if self.pilot is not ws:
                        continue
                    self.bus.send(cmd)
                    if cmd["value"] == "cancel":
                        self.pilot = None
                    continue
                if (
                    self.pilot is not None
                    and self.pilot is not ws
                    and op in ("pause", "rate", "pan", "orbit", "zoom", "rise")
                ):
                    continue
                if op in CAMERAS and self.pilot is not None:
                    if self.pilot is not ws:
                        continue
                    self.bus.send({"type": "flight", "value": "cancel"})
                    self.pilot = None
                if op == "detail" or (
                    self._holding and op in ("pan", "zoom", "rise", "orbit", "drift")
                ):
                    self.redact()
                if op == "lang":
                    self.language = cmd["value"]
                elif op == "detail":
                    if self.expose != cmd["value"]:
                        self.expose = cmd["value"]
                        if not self.expose:
                            self.forget_windows()
                        # The native renderer ignores equal revisions. This
                        # also versions a queued model entering/leaving focus.
                        self.production._changed()
                    self.production_frame()
                elif op == "automatic":
                    if self.production.automatic != cmd["value"]:
                        self.output_epoch += 1
                        self.outputs = Deliveries(
                            self.args.data, self.roots, incoming=self.shelf.tray
                        )
                        self.refresh_roots = 0
                        self.production.automatic = cmd["value"]
                        self.production._changed()
                    await self.publish(self.status())
                elif op in ("eco", "display"):
                    if op == "display":
                        self.surfaces[ws] = cmd["value"]
                    else:
                        self.eco = cmd["value"]
                    if self.game.alive and not self.game.stopping:
                        self.bus.send({"type": "budget", "value": self.frame_budget()})
                else:
                    if op == "reprint":
                        if self.model:
                            queued = self.production.model(self.model)
                        else:
                            queued = self.production.example()
                        if not queued:
                            await emit(ws, {"type": "production_full"})
                        elif not self.model:
                            self.bus.send(cmd)
                        self.production_frame()
                        await self.publish(self.status())
                        continue
                    if op == "original":
                        async with self.asset_lock:
                            try:
                                await asyncio.to_thread(self.shelf.choose, "")
                            except OSError:
                                LOG.warning("Could not save the selected exhibit")
                                await emit(ws, {"type": "model_error", "action": "original"})
                                continue
                            self.model = None
                            self.production.select("")
                            self.production_frame()
                            self.bus.send(cmd)
                            await self.publish(self.status())
                            continue
                    if op in CAMERAS:
                        self.request_camera(cmd)
                        if op == "map":
                            # A later controller may supersede this request
                            # before a single ready frame for it exists.
                            await self.publish({"type": "travel", "map": cmd["value"]})
                        if self.camera_pending and self.frame and not self._holding:
                            await self.publish(self.frame)
                    else:
                        self.bus.send(cmd)
                if op in CAMERAS or op in ("lang", "detail"):
                    self.recheck.set()
        finally:
            if self.pilot is ws:
                self.pilot = None
                self.bus.send({"type": "flight", "value": "cancel"})
            self.controllers.discard(ws)
            self.surfaces.pop(ws, None)
            if not self.controllers:
                self.generation += 1
                self._holding = False
                self._displayed = None
                self.forget_windows()
                self.frame = {}
                self.bus.send({"type": "frame", "agents": []})
        return ws

    async def publish(self, message):
        if self.controllers:
            await asyncio.gather(*(emit(ws, message) for ws in tuple(self.controllers)))

    def redact(self, *, hold=False):
        # Remove stale edit data synchronously, including while a worker is
        # awaiting a read transaction. No new socket can see the previous desk.
        self.generation += 1
        self._holding = hold
        if not hold:
            self._displayed = None
        if not self.frame:
            return
        rows = [
            {k: v for k, v in row.items() if k != "excerpt"} if row else None
            for row in self.frame.get("agents", [])
        ]
        self.frame = {**self.frame, "agents": rows}
        if hold:
            return
        self.bus.send(
            {
                **self.frame,
                "words": {
                    **self.words.get(self.language, {}),
                    "language": self.language,
                },
                **({"site": self.site} if self.site else {}),
            }
        )

    def on_stats(self, event):
        if not self.game.alive or self.game.stopping:
            return
        if not isinstance(event, dict) or event.get("type") != "stats":
            return
        if event.get("materialError") is True and event.get("ready") is False:
            if self.game.state != "materials":
                self.revoke_selection()
                self.game.state = "materials"
                LOG.error("Unreal could not load the campus materials for this renderer")
            return
        ticket = event.get("cameraSerial")
        if ticket is not None and (type(ticket) is not int or not 0 <= ticket <= 2**31 - 1):
            return
        seat = event.get("selected", -1)
        zone = event.get("map", 0)
        if (
            type(seat) is not int
            or seat not in range(-1, 38)
            or type(zone) is not int
            or zone not in range(4)
        ):
            return
        for key in (
            "time",
            "scene",
            "fps",
            "ms",
            "game_ms",
            "render_ms",
            "gpu_ms",
            "target",
            "load",
            "triangles",
            "width",
            "height",
            "frame",
            "speed",
            "progress",
            "volumes",
        ):
            x = event.get(key, 0)
            if type(x) not in (int, float) or not 0 <= x < 1e14 or not math.isfinite(x):
                return
        for key in ("ready", "paused", "cycle", "drift"):
            if key in event and type(event[key]) is not bool:
                return
        if "view" in event and not isinstance(event["view"], str):
            return
        if "members" in event or event.get("view") == "team":
            members = event.get("members")
            if (
                event.get("view") != "team"
                or seat != -1
                or not isinstance(members, list)
                or not 2 <= len(members) <= 38
                or any(type(i) is not int or i not in range(38) for i in members)
                or len(set(members)) != len(members)
            ):
                return
        near = event.get("near", [])
        if (
            not isinstance(near, list)
            or len(near) > NEAR_DESKS
            or any(type(i) is not int or i not in range(38) for i in near)
            or len(set(near)) != len(near)
        ):
            return
        marks = event.get("pins", [])
        if (
            not isinstance(marks, list)
            or len(marks) > 38
            or any(
                not isinstance(mark, list)
                or len(mark) != 3
                or any(type(v) is not int or not 0 <= v <= 10000 for v in mark)
                or mark[0] >= 38
                for mark in marks
            )
        ):
            return
        if ("ferryView" in event or "helm" in event) and not valid_helm(event):
            return
        work_sample = event.get("workshop")
        # A detached renderer runs at a reduced frame rate until idle
        # shutdown. Accept only ticketed machine checkpoints in that window.
        # No camera, selected identity or private desk survives a detach.
        if not self.gate.viewers:
            if event.get("ready") and self.production.report(work_sample):
                self.production_frame()
            return
        flight_data = event.get("flight")
        event = {
            key: value
            for key, value in event.items()
            if key
            in {
                "type",
                "map",
                "ready",
                "selected",
                "view",
                "ferryView",
                "helm",
                "time",
                "scene",
                "speed",
                "frame",
                "fps",
                "ms",
                "game_ms",
                "render_ms",
                "gpu_ms",
                "load",
                "width",
                "height",
                "cycle",
                "drift",
                "paused",
                "triangles",
                "pins",
                "members",
                "object",
                "progress",
                "volumes",
                "target",
            }
        }
        if "object" in event and not isinstance(event["object"], str):
            return
        if ticket is not None:
            self.camera_supported = True
        if self.camera_supported and ticket != self.camera_serial:
            if (
                not self.stats
                and self.camera_pending is None
                and ticket is not None
                and ticket < self.camera_serial
            ):
                # The last viewer can leave between a camera request and its
                # acknowledgement. Reconcile the still-running renderer first.
                self.request_camera({"type": "view", "value": "home", "cut": True}, expire=True)
            return
        if self.camera_supported and not self.stats and seat >= 0 and not self.camera_pending:
            # A reconnect must never inherit an abandoned selection, even if
            # the previous return-to-home datagram failed to reach the game.
            self.expire_desk(seat)
            return
        confirmed = self.camera_pending is not None
        if self._holding and (
            self._desk_key() != self._displayed
            or not event.get("ready")
            or event.get("map") != self._displayed[1]
            or event.get("selected") != self._displayed[0]
            or event.get("view") not in DESK_VIEWS
            or (confirmed and self._target(self.camera_pending) != (event.get("view"), seat))
        ):
            self.expire_desk(self._displayed[0])
            return
        if confirmed:
            # A pre-acknowledgement renderer can only settle a forced return
            # to the overview. A delayed packet must never reclaim a desk.
            if self.camera_pending.get("value") == "home" and seat != -1:
                return
            if not event.get("ready"):
                return
            self.camera_pending = None
        if (
            confirmed
            or event.get("selected") != self.stats.get("selected")
            or event.get("ready") != self.stats.get("ready")
        ):
            self.selected_uid = self.seats.identity(seat) if event.get("ready") else ""
            self.recheck.set()
            self.redact(hold=self._holding)
            if event.get("ready") and self.model:
                self.bus.send({"type": "object", "value": self.model["id"]})
        if work_sample is not None:
            if self.production.report(work_sample):
                self.production_frame()
            event["workshop"] = self.production.public()
        flight = flight_data
        if flight is not None and self.game.alive and event.get("view") == "kestrel":
            if not isinstance(flight, dict):
                return
            flight = {"limit": 510, **flight}
            allowed = {
                "stage",
                "lens",
                "rpm",
                "power",
                "tilt",
                "fuel",
                "heat",
                "height",
                "speed",
                "climb",
                "roll",
                "pitch",
                "heading",
                "home",
                "limit",
                "bearing",
                "impact",
                "air",
                "stall",
                "hot",
                "boost",
            }
            if set(flight) != allowed or not all(
                type(v) is bool
                if k in {"air", "stall", "hot", "boost"}
                else type(v) in (float, int) and math.isfinite(v) and abs(v) < 100000
                for k, v in flight.items()
            ):
                return
            event["flight"] = flight
            if flight["stage"] == 0 and self.stats.get("flight", {}).get("stage"):
                self.pilot = None
        if tuple(near) != self.near:
            self.near = tuple(near)
            self.recheck.set()
        self.stats = event
        self.stats_at = time.monotonic()
        if self.game.alive and not self.game.stopping:
            self.game.state = "playing" if event.get("ready") else "loading"
            self.game.zone = event.get("map", 0)

    def refresh_feed(self):
        # The local application root must be listed explicitly. A session from a
        # different project does not inherit these linked worktrees.
        app = self.args.data.parent
        linked = {app: linked_workspaces(app)} if app in self.roots else {}
        self.outputs.linked = Deliveries(self.args.data, self.roots, linked=linked).linked
        candidate = StudioFeed(
            self.args.data,
            workspaces=[r for r in self.roots if r != app],
            linked=linked,
        )
        # A routine refresh must not send a selected file back to line
        # one. Losing even a single grant invalidates the old fingerprints.
        return self.feed if candidate.same_scope(self.feed) else candidate

    async def observe(self):
        while True:
            self.recheck.clear()
            delay = 1.1
            if self.controllers and (self.camera_pending is None or self._holding):
                async with self.feed_lock:
                    if self.feed is None or time.monotonic() > self.refresh_roots:
                        self.feed = await asyncio.to_thread(self.refresh_feed)
                        self.refresh_roots = time.monotonic() + 120.0
                    generation = self.generation
                    seat = (
                        self.stats.get("selected", -1)
                        if self.render_attached() and self.stats.get("ready")
                        else -1
                    )
                    uid = self.selected_uid if seat >= 0 and self.expose else ""
                    # A walk past the desks shows the same excerpts as a visit.
                    # The person's source switch governs both.
                    around = {
                        i: self.seats.identity(i)
                        for i in self.near
                        if self.expose and i != seat and self.render_attached()
                    }
                    watched = [i for i in (uid, *around.values()) if i]
                    snapshot = await asyncio.to_thread(self.feed.frame, watched)
                if self._holding:
                    # A read that was already running when the camera moved
                    # may revoke continuity. It can never grant a new seat.
                    prior_seat, _, prior_id, receipt = self._displayed
                    candidates = [
                        actor for actor in snapshot["agents"] if actor.get("id") == prior_id
                    ]
                    if (
                        not snapshot["online"]
                        or len(candidates) != 1
                        or not self._same_actor(candidates[0], prior_id, receipt)
                        or self._desk_key() != self._displayed
                    ):
                        self.expire_desk(prior_seat)
                        await self.publish(self.frame)
                        continue
                    if self.camera_pending is not None:
                        # The newest observation can disprove a lease while
                        # awaiting the serial. Do not spin or assign seats.
                        with contextlib.suppress(TimeoutError):
                            await asyncio.wait_for(self.recheck.wait(), 0.24)
                        continue
                if (
                    generation != self.generation
                    or not self.controllers
                    or self.camera_pending is not None
                ):
                    continue
                rows = self.seats.assign(snapshot)
                if seat >= 0 and (
                    not snapshot["online"] or self.seats.identity(seat) != self.selected_uid
                ):
                    self.expire_desk(seat)
                    if self.frame:
                        await self.publish(self.frame)
                    continue
                visible = list(rows)
                preview = snapshot["excerpts"].get(uid)
                if uid:
                    delay = 0.24
                elif around:
                    delay = 0.35
                elif any(r and r.get("active") for r in rows):
                    delay = 0.55
                if uid and preview and visible[seat]:
                    visible[seat] = {**visible[seat], "excerpt": preview}
                totals = await asyncio.to_thread(self.history.sample, snapshot)
                if generation != self.generation or not self.controllers:
                    continue
                # The last viewer can leave or the process can start shutting
                # down while history is sampled, before the next watch tick.
                if uid and (
                    not self.render_attached()
                    or not self.stats.get("ready")
                    or self.stats.get("selected") != seat
                    or self.selected_uid != uid
                    or not self.expose
                    or self.camera_pending is not None
                ):
                    self.revoke_selection()
                    continue
                self.frame = {
                    "type": "frame",
                    "online": snapshot["online"],
                    "agents": visible,
                    "history": totals,
                }
                projecting = bool(uid and self.expose and snapshot["online"])
                self._displayed = self._desk_key() if projecting else None
                self._displayed_at = time.monotonic()
                self._holding = False
                # Commands and neighbouring desks exist only in the picture. The
                # receiver keeps the edit of the one desk a person selected.
                scene = list(visible)
                for i, actor in {seat: uid, **around}.items():
                    if actor and scene[i] and scene[i]["id"] == actor:
                        preview = snapshot["excerpts"].get(actor)
                        scene[i] = {
                            **scene[i],
                            **({"excerpt": preview} if preview else {}),
                            "work": snapshot["work"].get(actor, []),
                        }
                self.bus.send(
                    {
                        **self.frame,
                        "agents": scene,
                        "words": {
                            **self.words.get(self.language, {}),
                            "language": self.language,
                        },
                        "projecting": projecting,
                        **({"site": self.site} if self.site else {}),
                    }
                )
                # The host must receive a deselection before the roster can
                # expose a newly occupied seat under a previous selection.
                if self.stats and self.render_attached():
                    await self.publish(self.stats)
                if generation == self.generation:
                    await self.publish(self.frame)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.recheck.wait(), delay)

    def frame_budget(self):
        viewers = len(self.gate.viewers)
        if viewers == 0:
            left = self.unused_since is not None and time.monotonic() - self.unused_since
            return 0 if left and left > PARK_AFTER else 12
        if sum(place == "hidden" for place in self.surfaces.values()) >= viewers and all(
            self.surfaces.get(c) in ("gate", "hidden") for c in self.controllers
        ):
            return 12
        return 30 if self.eco else 60

    async def watch(self):
        previous = sent = None
        last = 0.0
        while True:
            now = time.monotonic()
            if now - last >= 1:
                last = now
                self.game.tick()
                if self.game.unverified and now - self.game.launched > VERIFY_AFTER:
                    self.game.unverified = False
                    self.proof = asyncio.create_task(self.game.verify_running())
                if self.game.alive and not self.game.stopping:
                    if self.gate.viewers or self.production.paper or any(self.production.bays):
                        self.production_frame()
                    self.bus.send(
                        {
                            "type": "budget",
                            "value": self.frame_budget(),
                        }
                    )
                if self.gate.viewers or self.game.stopping:
                    self.unused_since = None
                elif self.game.alive:
                    if self.unused_since is None:
                        self.unused_since = now
                    spent = now - self.unused_since
                    if spent > PARK_LIMIT or (spent > self.args.idle and not ample_memory()):
                        self.unused_since = None
                        self.revoke_selection()
                        await self.game.stop()
            if self.stats and not self.render_attached():
                self.revoke_selection()
            if self._holding and now - self.camera_sent_at >= 0.45:
                # The first missed acknowledgement or a stalled read ends
                # the loan, even if the player is still connected.
                self.redact()
                self.recheck.set()
            if (
                self.camera_pending
                and self.gate.viewers
                and self.game.alive
                and not self.game.stopping
                and now - self.camera_sent_at >= 0.45
            ):
                self.bus.send(self.camera_pending)
                self.camera_sent_at = now
            if self.controllers:
                # UI liveness follows genuine renderer messages. Replaying a
                # cached status indefinitely could hide a disconnected link.
                if self.stats and self.stats is not sent:
                    sent = self.stats
                    await self.publish(sent)
                status = self.status()
                compare = {**status, "workshop": self.production.revision}
                if compare != previous:
                    await self.publish(status)
                    previous = compare
            await asyncio.sleep(0.115)

    async def store_workshop(self):
        async with self.checkpoint_lock:
            worker = asyncio.create_task(
                asyncio.to_thread(self.journal.write, checkpoint(self.production))
            )
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                await asyncio.gather(worker, return_exceptions=True)
                raise

    async def remember_workshop(self):
        last = -1
        deadline = 0.0
        while True:
            await asyncio.sleep(0.8)
            if self.production.revision != last or time.monotonic() >= deadline:
                last = self.production.revision
                await self.store_workshop()
                deadline = time.monotonic() + 8.0

    def arrive(self):
        """Load the scene while the window that asked for it is still on its way."""
        if self.expected and self.game.status()["installed"]:
            self.load = asyncio.create_task(self.launch_renderer())

    async def open(self, app):
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            self.bundle = await asyncio.to_thread(offered_setup, self.args.base)
        if self.game.staging:
            (self.args.base / "Proofs").mkdir(exist_ok=True)
        if await asyncio.to_thread(self.photos.prepare):
            self.args.captures = self.photos.folder
        await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: self.bus, local_addr=("127.0.0.1", 0), family=socket.AF_INET
        )
        if self.shelf.latest:
            try:
                self.model = await asyncio.to_thread(
                    self.shelf.choose, self.shelf.latest, save=False
                )
            except OSError:
                LOG.warning("Previous exhibit unavailable")
        self.production = await asyncio.to_thread(self.journal.load, self.shelf)
        self.arrive()
        self.background = [
            asyncio.create_task(self.watch()),
            asyncio.create_task(self.remember_workshop()),
            asyncio.create_task(self.observe()),
            asyncio.create_task(self.collect_models()),
            asyncio.create_task(self.collect_agents()),
        ]

    async def shutdown(self, app):
        for task in self.background:
            task.cancel()
        await asyncio.gather(*self.background, return_exceptions=True)
        await self.store_workshop()
        for ctrl in tuple(self.controllers):
            await ctrl.close(code=1001)
        if self.action:
            await self.action
        if self.load:
            await self.load
        if self.proof:
            await self.proof
        await self.game.stop()
        await self.gate.close()
        if self.bus.transport:
            self.bus.transport.close()


async def another_station(port):
    """Reuse the running launcher when the person opens their shortcut again."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.1)) as client:
            async with client.get(
                f"http://127.0.0.1:{port}/ready", allow_redirects=False
            ) as response:
                if (
                    response.status != 200
                    or response.content_length is None
                    or response.content_length > 1000
                ):
                    return False
                reply = await response.json()
                return (
                    isinstance(reply, dict)
                    and reply.get("app") == APP
                    and type(reply.get("installed")) is bool
                )
    except (OSError, aiohttp.ClientError, TimeoutError, ValueError):
        return False  # The expected case on the first launch.


@contextlib.contextmanager
def receiver_disconnects(loop):
    """Treat a late Windows socket reset during the final close as a disconnect."""
    previous = loop.get_exception_handler()

    def handle(current, context):
        error = context.get("exception")
        if (
            isinstance(error, ConnectionResetError)
            and getattr(error, "winerror", None) == 10054
            and context.get("message", "").startswith(
                "Exception in callback _ProactorBasePipeTransport._call_connection_lost("
            )
        ):
            LOG.info("Local socket closed by peer during transport shutdown")
            return
        if previous is not None:
            previous(current, context)
        else:
            current.default_exception_handler(context)

    loop.set_exception_handler(handle)
    try:
        yield
    finally:
        loop.set_exception_handler(previous)


async def serve(args):
    with receiver_disconnects(asyncio.get_running_loop()):
        await run_station(args)


async def run_station(args):
    if await another_station(args.port):
        if not args.no_open:
            webbrowser.open(f"http://127.0.0.1:{args.port}/")
        return
    station = Station(args)
    runner = web.AppRunner(station.app(), access_log=None, shutdown_timeout=2)
    await runner.setup()
    try:
        try:
            await web.TCPSite(runner, "127.0.0.1", args.port).start()
        except OSError:
            LOG.error("Local port %d is in use", args.port)
            raise
        LOG.info("Listening on loopback %d", args.port)
        if not args.no_open:
            webbrowser.open(f"http://127.0.0.1:{args.port}/")
        await station.closed.wait()
    finally:
        await runner.cleanup()


def options(argv=None):
    parser = argparse.ArgumentParser()
    default = (
        Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share"))
        / "Dodaios"
        / "Canopy"
    )
    parser.add_argument("--base", type=Path, default=default)
    parser.add_argument("--data", type=Path, default=Path.home() / ".dodaios" / "data")
    parser.add_argument("--port", type=int, default=7820)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--quality", choices=list(DIMENSIONS), default="4k")
    parser.add_argument("--idle", type=int, default=98)
    if not getattr(sys, "frozen", False) and not release_is_bound():
        engine = parser.add_mutually_exclusive_group()
        engine.add_argument("--editor", type=Path)
        engine.add_argument("--game", type=Path)
        parser.add_argument("--project", type=Path, default=ROOT / "Canopy.uproject")
        parser.add_argument("--scene", type=Path, default=ROOT / "Saved" / "Scene")
    else:
        parser.set_defaults(editor=None, game=None, project=None, scene=None)
    result = parser.parse_args(argv)
    if not 1024 <= result.port < 65536 or not 1 <= result.idle <= 900:
        parser.error("Invalid local port or idle timeout")
    if sys.platform == "linux" and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    ):
        result.no_open = True
    for binary in (result.game, result.editor):
        if binary and host_target() != "Windows" and binary.suffix.casefold() == ".exe":
            parser.error("Select a native executable for this host")
    result.base = result.base.absolute()
    return result


def main():
    args = options()
    logs = args.base / "Logs"
    logs.mkdir(parents=True, exist_ok=True)
    handlers = [
        RotatingFileHandler(logs / "Station.log", maxBytes=2000000, backupCount=2, encoding="utf8")
    ]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=handlers,
    )
    try:
        asyncio.run(serve(args))
    except KeyboardInterrupt:
        LOG.info("Station stopped")


if __name__ == "__main__":
    main()
