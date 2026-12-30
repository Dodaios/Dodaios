"""An official install script runs from the one command line a terminal is given."""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from dodaios.clis.installer import _build_script_download_command, command_line
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.workspace.agents import shell_run_argv


class _Script(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        # ``echo`` means the same to a POSIX shell and to PowerShell.
        self.wfile.write(b"echo script-ran\n")

    def log_message(self, format: str, *args: object) -> None:
        """Keep the test output quiet."""


@pytest.fixture
def script_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    server = HTTPServer(("127.0.0.1", 0), _Script)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/install"
    server.shutdown()
    thread.join()
    server.server_close()


@pytest.mark.skipif(
    sys.platform != "win32" and not (shutil.which("curl") or shutil.which("wget")),
    reason="needs curl or wget",
)
def test_the_install_line_of_a_script_runs_in_the_default_shell(script_url: str) -> None:
    argv = shell_run_argv(command_line(_build_script_download_command(script_url)))
    assert argv is not None
    ran = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    assert ran.stdout.strip() == "script-ran", ran.stderr


def test_a_plain_command_stays_as_it_is() -> None:
    argv = ["npm", "install", "-g", "@acme/agent", "--loglevel=http", "--no-fund"]
    assert command_line(argv) == " ".join(argv)
