"""Synthetic PNGs and temporary directories only. No viewer or real Downloads."""

import asyncio
import os
import stat
import struct
import tempfile
import threading
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from station import photos
from station.photos import PhotoError, Photos


def chunk(kind, data):
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data))
    )


def png(width=1920, height=1080, channels=3, *, compressed=None, extra=b""):
    header = struct.pack(
        ">IIBBBBB", width, height, 8, 2 if channels == 3 else 6, 0, 0, 0
    )
    if compressed is None:
        compressed = zlib.compress(bytes((1 + width * channels) * height), 1)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"sRGB", b"\x00")
        + extra
        + chunk(b"IDAT", compressed[:41])
        + chunk(b"IDAT", compressed[41:])
        + chunk(b"IEND", b"")
    )


class PhotoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()
        self.destination = self.base / "Test output"
        self.destination.mkdir()
        self.broker = Photos(self.base, destination=self.destination)
        self.assertEqual(self.broker.folder, self.base / "Captures")
        self.resolve_downloads = photos._downloads
        self.enterContext(
            patch.object(photos, "_downloads", side_effect=AssertionError)
        )
        self.enterContext(patch.object(photos, "_POLL", 0.003))
        self.enterContext(patch.object(photos, "_COOLDOWN", 0))
        self.assertTrue(self.broker.prepare())
        self.image = png()

    def source(self, message):
        self.assertEqual(set(message), {"type", "value"})
        self.assertEqual(message["type"], "photo")
        self.assertRegex(message["value"], r"^[a-f0-9]{32}$")
        folder = self.broker.folder / message["value"]
        info = folder.lstat()
        self.assertTrue(stat.S_ISDIR(info.st_mode))
        self.assertFalse(photos._linked(info))
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o700)
        return folder / "frame.png"

    def send(self, message):
        self.source(message).write_bytes(self.image)

    async def rejected(self, code, send, width=1920, height=1080, broker=None):
        with self.assertRaises(PhotoError) as caught:
            await (broker or self.broker).capture(send, width, height)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(str(caught.exception), code)

    async def test_exact_bytes_and_dimensions_without_overwriting_or_sweeping(self):
        unrelated = self.broker.folder / ("a" * 32 + ".png")
        unrelated.write_bytes(b"untouched")
        original = self.destination / "Canopy-fixed.png"
        original.write_bytes(b"saved earlier")
        self.assertTrue(self.broker.prepare())
        for i, (w, h) in enumerate(((1920, 1080), (2560, 1440), (3840, 2160)), 2):
            self.image = png(w, h, 3 if i == 2 else 4)
            with patch.object(photos.time, "strftime", return_value="Canopy-fixed"):
                result = await self.broker.capture(self.send, w, h)
            name = f"Canopy-fixed ({i}).png"
            self.assertEqual(result, {"name": name, "width": w, "height": h})
            self.assertEqual((self.destination / name).read_bytes(), self.image)
            self.assertEqual(list(self.broker.folder.iterdir()), [unrelated])
        self.assertEqual(original.read_bytes(), b"saved earlier")
        self.assertEqual(unrelated.read_bytes(), b"untouched")

    async def test_downloads_are_resolved_only_for_an_explicit_capture(self):
        with patch.object(
            photos, "_downloads", return_value=self.destination
        ) as target:
            broker = Photos(self.base)
            self.assertTrue(broker.prepare())
            target.assert_not_called()
            result = await broker.capture(self.send, 1920, 1080)
            target.assert_called_once_with()
        self.assertEqual((self.destination / result["name"]).read_bytes(), self.image)

    async def test_untrusted_sizes_paths_and_existing_scratch_are_rejected_before_send(
        self,
    ):
        send = Mock()
        for w, h in (
            (1280, 720),
            (1920.0, 1080),
            (True, 1080),
            (1920, 1440),
            (None, []),
        ):
            await self.rejected("invalid", send, w, h)
        missing = self.base / "absent"
        await self.rejected(
            "unavailable", send, broker=Photos(self.base, destination=missing)
        )
        self.assertFalse(missing.exists())
        await self.rejected(
            "unavailable",
            send,
            broker=Photos(self.base, destination=self.broker.folder),
        )
        collision = self.broker.folder / ("b" * 32)
        collision.mkdir()
        with patch.object(photos.secrets, "token_hex", return_value="b" * 32):
            await self.rejected("unavailable", send)
            self.assertTrue(collision.is_dir())
            existing = collision / "frame.png"
            existing.write_bytes(b"existing")
            await self.rejected("unavailable", send)
            self.assertEqual(existing.read_bytes(), b"existing")
        occupied = self.broker.folder / ("c" * 32)
        occupied.write_bytes(b"occupied")
        with patch.object(photos.secrets, "token_hex", return_value="c" * 32):
            await self.rejected("unavailable", send)
        self.assertEqual(occupied.read_bytes(), b"occupied")
        send.assert_not_called()

    async def test_unexpected_frame_before_dispatch_is_not_claimed_or_deleted(self):
        create = Path.mkdir
        send = Mock()

        def preempt(folder, *args, **kwargs):
            create(folder, *args, **kwargs)
            (folder / "frame.png").write_bytes(self.image)

        with patch.object(Path, "mkdir", preempt):
            await self.rejected("unavailable", send)
        send.assert_not_called()
        (slot,) = self.broker.folder.iterdir()
        self.assertEqual((slot / "frame.png").read_bytes(), self.image)
        self.assertFalse(list(self.destination.iterdir()))

    async def test_bad_png_cannot_reach_the_destination(self):
        bad_crc = bytearray(self.image)
        bad_crc[30] ^= 1
        length = (1 + 1920 * 3) * 1080
        for image in (
            b"",
            b"not a PNG",
            self.image[:36],
            self.image[:-1],
            self.image + b"hidden",
            bytes(bad_crc),
            png(1280, 720),
            png(extra=chunk(b"acTL", bytes(8))),
            png(compressed=b"invalid zlib"),
            png(compressed=zlib.compress(b"tiny")),
            png(compressed=zlib.compress(b"\x05" + bytes(length - 1), 1)),
            png(compressed=zlib.compress(bytes(length + 1), 1)),
            png(compressed=zlib.compress(bytes(length), 1) + b"extra"),
        ):
            with self.subTest(length=len(image)):
                self.image = image
                await self.rejected("invalid", self.send)
                self.assertFalse(list(self.broker.folder.iterdir()))
        with patch.object(photos, "_MAX_BYTES", 100):
            await self.rejected("invalid", self.send)
        self.assertFalse(list(self.broker.folder.iterdir()))
        self.assertFalse(list(self.destination.iterdir()))

    async def test_incomplete_export_can_settle_and_a_replaced_file_is_never_deleted(
        self,
    ):
        def partial(message):
            target = self.source(message)
            target.write_bytes(self.image[:20])
            asyncio.get_running_loop().call_later(0.01, target.write_bytes, self.image)

        with patch.object(photos, "_POLL", 0.04):
            result = await self.broker.capture(partial, 1920, 1080)
        self.assertEqual((self.destination / result["name"]).read_bytes(), self.image)
        original = photos._Request.poll
        other = self.broker.folder / "elsewhere.png"

        def replace(request, width, height):
            result = original(request, width, height)
            if not other.exists():
                request.path.rename(other)
                request.path.write_bytes(b"unrelated")
            return result

        with patch.object(photos._Request, "poll", replace):
            await self.rejected("invalid", self.send)
        self.assertEqual(other.read_bytes(), self.image)
        (replacement,) = self.broker.folder.glob("*/frame.png")
        self.assertEqual(replacement.read_bytes(), b"unrelated")

    async def test_timeout_concurrency_cooldown_and_sanitized_transport_errors(self):
        dispatched = asyncio.Event()
        send = Mock(side_effect=lambda message: dispatched.set())
        with (
            patch.object(photos, "_TIMEOUT", 0.05),
            patch.object(photos, "_COOLDOWN", 1.0),
        ):
            active = asyncio.create_task(self.broker.capture(send, 1920, 1080))
            await asyncio.wait_for(dispatched.wait(), 2)
            await self.rejected("busy", send)
            with self.assertRaises(PhotoError) as caught:
                await active
            self.assertEqual(caught.exception.code, "timeout")
            await self.rejected("busy", send)
        send.assert_called_once()
        broken = Mock(side_effect=OSError(str(self.destination)))
        await self.rejected(
            "unavailable",
            broken,
            broker=Photos(self.base, destination=self.destination),
        )
        self.assertFalse(list(self.broker.folder.iterdir()))
        self.assertFalse(list(self.destination.iterdir()))

    async def test_timeout_revokes_the_destination_of_a_late_native_rename(self):
        staging = self.broker.folder / ".canopy-late.tmp"
        send = Mock()
        with patch.object(photos, "_TIMEOUT", 0.04):
            await self.rejected("timeout", send)
        send.assert_called_once()
        frame = self.broker.folder / send.call_args.args[0]["value"] / "frame.png"
        self.assertFalse(frame.parent.exists())
        staging.write_bytes(self.image)
        with self.assertRaises(FileNotFoundError):
            staging.rename(frame)
        self.assertEqual(staging.read_bytes(), self.image)
        self.assertFalse(list(self.destination.iterdir()))

    async def test_native_rename_winning_before_first_poll_is_cleaned(self):
        staging = self.broker.folder / ".canopy-ready.tmp"
        staging.write_bytes(self.image)
        remove = Path.rmdir
        attempted = []

        def intercept(folder):
            if not attempted:
                staging.rename(folder / "frame.png")
            attempted.append(folder)
            remove(folder)

        send = Mock(side_effect=OSError("transport closed after dispatch"))
        with patch.object(Path, "rmdir", intercept):
            await self.rejected("unavailable", send)
        slot = self.broker.folder / send.call_args.args[0]["value"]
        self.assertEqual(attempted, [slot, slot])
        self.assertFalse(list(self.broker.folder.iterdir()))
        self.assertFalse(list(self.destination.iterdir()))

    async def test_unobserved_frame_replaced_during_cleanup_is_left_alone(self):
        saved = self.broker.folder / "first.png"
        frame = None
        inspect = Path.lstat

        def send(message):
            nonlocal frame
            frame = self.source(message)
            frame.write_bytes(self.image)
            raise OSError("dispatch failed")

        def replace(path):
            info = inspect(path)
            if path == frame and not saved.exists():
                path.rename(saved)
                path.write_bytes(b"replacement")
            return info

        with patch.object(Path, "lstat", replace):
            await self.rejected("unavailable", send)
        self.assertEqual(saved.read_bytes(), self.image)
        self.assertEqual(frame.read_bytes(), b"replacement")
        self.assertFalse(list(self.destination.iterdir()))

    async def test_replaced_request_directory_cannot_supply_or_lose_a_frame(self):
        for empty in (True, False):
            previous = self.base / f"previous-{empty}"
            frame = None

            def replace(message):
                nonlocal frame
                frame = self.source(message)
                frame.parent.rename(previous)
                frame.parent.mkdir()
                if not empty:
                    frame.write_bytes(self.image)

            await self.rejected("unavailable", replace)
            self.assertTrue(previous.is_dir())
            self.assertTrue(frame.parent.is_dir())
            if not empty:
                self.assertEqual(frame.read_bytes(), self.image)
        self.assertFalse(list(self.destination.iterdir()))

    async def test_replaced_request_junction_is_never_followed_or_removed(self):
        other = self.base / "other"
        other.mkdir()
        known = other / "frame.png"
        known.write_bytes(self.image)

        def replace(message):
            folder = self.source(message).parent
            folder.rename(self.base / "previous")
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(other), str(folder))
            else:
                folder.symlink_to(other, target_is_directory=True)

        await self.rejected("unavailable", replace)
        (slot,) = self.broker.folder.iterdir()
        self.assertTrue(photos._linked(slot.lstat()))
        self.assertEqual(known.read_bytes(), self.image)
        self.assertFalse(list(self.destination.iterdir()))

    async def test_cleanup_never_sweeps_an_unrelated_file_in_the_request_slot(self):
        def publish(message):
            target = self.source(message)
            (target.parent / "other.txt").write_bytes(b"preserve")
            target.write_bytes(self.image)

        await self.broker.capture(publish, 1920, 1080)
        (slot,) = self.broker.folder.iterdir()
        (other,) = slot.iterdir()
        self.assertEqual(other.read_bytes(), b"preserve")

    async def test_hardlinked_file_and_directory_disguised_as_png_are_not_removed(self):
        known = self.base / "original.png"
        known.write_bytes(self.image)
        await self.rejected(
            "invalid", lambda message: os.link(known, self.source(message))
        )
        await self.rejected("invalid", lambda message: self.source(message).mkdir())
        self.assertEqual(known.read_bytes(), self.image)
        self.assertEqual(len(list(self.broker.folder.iterdir())), 2)
        self.assertFalse(list(self.destination.iterdir()))

    async def test_symlinked_ancestor_destination_and_frame_are_never_followed(self):
        linked = self.base / "alias"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(self.destination), str(linked))
        else:
            linked.symlink_to(self.destination, target_is_directory=True)
        self.assertFalse(Photos(linked, destination=self.destination).prepare())
        self.assertFalse((self.destination / "Captures").exists())
        send = Mock()
        await self.rejected(
            "unavailable", send, broker=Photos(self.base, destination=linked)
        )
        send.assert_not_called()
        known = self.base / "original.png"
        known.write_bytes(self.image)

        def link(message):
            if os.name == "nt":
                _winapi.CreateJunction(str(self.destination), str(self.source(message)))
            else:
                self.source(message).symlink_to(known)

        await self.rejected("invalid", link)
        (slot,) = self.broker.folder.iterdir()
        self.assertTrue(photos._linked((slot / "frame.png").lstat()))
        self.assertEqual(known.read_bytes(), self.image)
        self.assertFalse(list(self.destination.iterdir()))

    def test_network_spellings_and_reparse_points_fail_closed(self):
        remote = Photos(Path("//test.invalid/share"), destination=self.destination)
        with patch.object(
            Path, "lstat", side_effect=AssertionError("unexpected access")
        ):
            self.assertFalse(remote.prepare())
        rec = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
        with patch.object(Path, "lstat", return_value=rec):
            self.assertFalse(self.broker.prepare())

    async def test_destination_replaced_after_request_is_rejected(self):
        def change(message):
            self.send(message)
            self.destination.rename(self.base / "earlier")
            self.destination.mkdir()

        await self.rejected("unavailable", change)
        self.assertFalse(list(self.broker.folder.iterdir()))
        self.assertFalse(list(self.destination.iterdir()))
        self.assertFalse(list((self.base / "earlier").iterdir()))

    async def test_cancellation_releases_the_lock_and_discards_only_its_observed_frame(
        self,
    ):
        ready = asyncio.Event()
        loop = asyncio.get_running_loop()
        original = photos._Request.poll

        def observed(request, width, height):
            frame = original(request, width, height)
            loop.call_soon_threadsafe(ready.set)
            return frame

        with (
            patch.object(photos._Request, "poll", observed),
            patch.object(photos, "_POLL", 2),
        ):
            active = asyncio.create_task(self.broker.capture(self.send, 1920, 1080))
            await asyncio.wait_for(ready.wait(), 2)
            active.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await active
        self.assertFalse(list(self.destination.iterdir()))
        self.assertFalse(list(self.broker.folder.iterdir()))
        self.assertTrue(await self.broker.capture(self.send, 1920, 1080))

    async def test_cancellation_during_reservation_cannot_leave_a_live_directory(self):
        loop = asyncio.get_running_loop()
        reserve = photos._Request.reserve
        send = Mock()

        def delayed(request):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(2):
                raise AssertionError("Reservation was never released")
            reserve(request)
            if fail:
                raise OSError("reservation interrupted")

        with patch.object(photos._Request, "reserve", delayed):
            for fail in (False, True):
                started = asyncio.Event()
                release = threading.Event()
                active = asyncio.create_task(self.broker.capture(send, 1920, 1080))
                try:
                    await asyncio.wait_for(started.wait(), 2)
                    active.cancel()
                    await asyncio.sleep(0)
                    active.cancel()
                finally:
                    release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await active
        send.assert_not_called()
        self.assertFalse(list(self.broker.folder.iterdir()))
        self.assertTrue(await self.broker.capture(self.send, 1920, 1080))

    def test_xdg_download_location_is_data_and_never_a_shell_script(self):
        with patch.dict(
            os.environ, {"XDG_CONFIG_HOME": str(self.base), "XDG_DOWNLOAD_DIR": ""}
        ):
            self.assertEqual(photos._xdg_downloads(self.base), self.base / "Downloads")
            config = self.base / "user-dirs.dirs"
            config.write_text(
                'XDG_DOWNLOAD_DIR="$HOME/Test output"\n', encoding="utf-8"
            )
            self.assertEqual(photos._xdg_downloads(self.base), self.destination)
            config.write_text('XDG_DOWNLOAD_DIR="$HOME/"\n', encoding="utf-8")
            with self.assertRaises(PhotoError):
                photos._xdg_downloads(self.base)
            config.write_text("XDG_DOWNLOAD_DIR=$(ignored)\n", encoding="utf-8")
            with self.assertRaises(PhotoError):
                photos._xdg_downloads(self.base)

    @unittest.skipUnless(os.name == "nt", "Windows known folders only")
    def test_native_download_resolution_honors_redirection_and_rejects_mapped_drives(
        self,
    ):
        import ctypes

        folder = ctypes.create_unicode_buffer(str(self.destination))

        def lookup(guid, flags, token, result):
            self.assertEqual(flags, 0x4000)
            self.assertIsNone(token)
            ctypes.cast(result, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(
                folder
            )
            return 0

        with (
            patch.object(
                ctypes.windll.shell32, "SHGetKnownFolderPath", side_effect=lookup
            ),
            patch.object(ctypes.windll.ole32, "CoTaskMemFree") as release,
        ):
            self.assertEqual(self.resolve_downloads(), self.destination)
            release.assert_called_once()
        with (
            patch.object(ctypes.windll.kernel32, "GetDriveTypeW", return_value=4),
            patch.object(Path, "lstat", side_effect=AssertionError("network access")),
        ):
            self.assertFalse(self.broker.prepare())
