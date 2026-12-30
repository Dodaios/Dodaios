"""Loopback is shared by every account: another account never gets a session token."""

import asyncio
import http.client
import multiprocessing
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from station import peer_owner, server


def _get_session(port, uid, out):
    if uid is not None:
        os.setgid(uid)
        os.setuid(uid)
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    link.request("GET", "/session")
    reply = link.getresponse()
    out.put((reply.status, b'"token"' in reply.read()))


@unittest.skipUnless(sys.platform.startswith("linux"), "uses Linux accounts")
class AccountTests(unittest.IsolatedAsyncioTestCase):
    async def session_for(self, uid):
        with tempfile.TemporaryDirectory() as folder:
            args = server.options(["--base", folder + "/Canopy", "--data", folder, "--no-open"])
            station = server.Station(args)
            runner = web.AppRunner(station.app())
            await runner.setup()
            try:
                site = web.TCPSite(runner, "127.0.0.1", 0)
                await site.start()
                port = runner.addresses[0][1]
                station.origins = {f"http://127.0.0.1:{port}"}
                fork = multiprocessing.get_context("fork")
                out = fork.Queue()
                child = fork.Process(target=_get_session, args=(port, uid, out))
                child.start()
                try:
                    return await asyncio.to_thread(out.get, True, 15)
                finally:
                    child.join(5)
            finally:
                await runner.cleanup()

    async def test_session_is_for_the_account_the_station_runs_as(self):
        self.assertEqual(await self.session_for(None), (200, True))
        if os.getuid() == 0:
            self.assertEqual(await self.session_for(65534), (403, False))
            return
        # Without root the station pretends to run as somebody else.
        other = os.getuid() + 1
        with patch.object(os, "geteuid", lambda: other), patch.object(os, "getuid", lambda: other):
            self.assertEqual(await self.session_for(None), (403, False))


class CopyTests(unittest.TestCase):
    def test_the_lookup_is_the_apps_own(self):
        app = Path(__file__).resolve().parents[2] / "dodaios" / "core" / "peer_owner.py"
        if not app.exists():
            self.skipTest("the station stands alone here")
        self.assertEqual(
            Path(peer_owner.__file__).read_text(encoding="utf-8"), app.read_text(encoding="utf-8")
        )


if __name__ == "__main__":
    unittest.main()
