"""Keep a slow bar host's stdin off audio, UI and backend threads."""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from typing import IO, Any

log = logging.getLogger(__name__)


class BarWriter:
    """One writer per child. Control messages take precedence over meter samples."""

    def __init__(self, stream: IO[str]) -> None:
        self._stream = stream
        self._condition = threading.Condition()
        self._controls: deque[dict[str, Any]] = deque()
        self._level: dict[str, Any] | None = None
        self._closed = False
        self._ready = False
        self._thread = threading.Thread(target=self._run, name="bar-input", daemon=True)
        self._thread.start()

    def ready(self) -> None:
        """Release queued state only once the child has a real window."""
        with self._condition:
            self._ready = True
            self._condition.notify()

    def send(self, message: dict[str, Any]) -> None:
        with self._condition:
            if self._closed:
                return
            op = message["op"]
            if op == "set_level":
                self._level = message
            elif op == "stop":
                self._closed = True
                self._level = None
                self._controls.clear()
                self._controls.append(message)
            elif op != "show" or not self._controls or self._controls[-1] != message:
                self._controls.append(message)
            self._condition.notify()

    def _next(self) -> dict[str, Any]:
        with self._condition:
            while not self._controls and self._level is None:
                self._condition.wait()
            if self._controls:
                return self._controls.popleft()
            sample, self._level = self._level, None
            assert sample is not None
            return sample

    def _run(self) -> None:
        try:
            while True:
                message = self._next()
                if message["op"] == "set_level":
                    from dodaios.audio import level_tap

                    message = {**message, "playing": level_tap.playback_active()}
                self._stream.write(json.dumps(message, ensure_ascii=False) + "\n")
                self._stream.flush()
                if message["op"] == "init":
                    with self._condition:
                        # Keep shutdown possible during startup. The child has
                        # its own 30-second readiness deadline.
                        if not self._condition.wait_for(lambda: self._ready or self._closed, 35):
                            log.warning("Bar host did not report readiness")
                            return
                if message["op"] == "stop":
                    return
        except (OSError, ValueError):
            # Closing the input lets the host exit. Its event pump owns respawn.
            log.debug("Bar host input closed", exc_info=True)
        finally:
            with self._condition:
                self._closed = True
            try:
                self._stream.close()
            except (OSError, ValueError):
                log.debug("Bar input already closed", exc_info=True)
