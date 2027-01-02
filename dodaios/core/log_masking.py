"""The mask in front of a process's logs and crash reports (``dodaios.core.redact``).

One point per way out, installed by ``dodaios/__init__.py``, so that it covers every
process of the app and every sink those have or add later: the desktop log, a headless
server's stderr, the helper processes' own files.

* loguru: the logger's ``patcher`` sees each record once, before any sink.
* stdlib ``logging``: the record itself answers with masked text, whatever handler
  formats it. The report ``logging`` prints when a handler fails is masked as well.
* An exception nobody caught, in the main thread (``sys.excepthook``) or in another one
  (``threading.excepthook``).

The first two cover the traceback, whose exception texts repeat what a provider answered.
Not covered: a handler that reads other parts of a record than its message and arguments
(``exc_info``, ``extra=``, a thread's name), what a caller adds with ``logger.patch``, and
what is written to stderr without ``logging`` (``traceback.print_exc``, which a
``multiprocessing`` child reports its crash with, ``warnings.warn``, ``sys.exit("text")``,
an error in ``__del__``).
A hook someone else installed stays. No library is imported here; its hook runs when the
process first does.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

from dodaios.core.shared_tls import run_after_import

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable
    from logging import LogRecord
    from types import ModuleType


def mask_loguru_record(record: Any) -> None:
    """Mask message, extra values and traceback of one loguru record, in place."""
    from dodaios.core.redact import redact_data, redact_secrets

    record["message"] = redact_secrets(record["message"])
    record["extra"] = redact_data(record["extra"])
    error = record["exception"]
    if error is None or error.type is None:
        return
    import traceback

    trace = "".join(traceback.format_exception(error.type, error.value, error.traceback))
    masked = redact_secrets(trace)
    if masked != trace:
        # A sink formats the exception object itself; the masked text replaces it.
        record["message"] += "\n" + masked.rstrip("\n")
        record["exception"] = None


def _mask_loguru(module: ModuleType) -> None:
    module.logger.configure(patcher=mask_loguru_record)


def _record_factory(plain: type[LogRecord]) -> Callable[..., LogRecord]:
    masked: type[LogRecord] | None = None

    def make(*args: Any, **kwargs: Any) -> LogRecord:
        nonlocal masked
        if masked is None:
            # Imported with the first record: ``core.redact`` may be what loads logging.
            try:
                from dodaios.core.redact import MaskedLogRecord
            except ImportError:  # shutting down, too late to load the mask: no unmasked text
                name, level, path, line = args[:4]
                return plain(name, level, path, line, "(a last message, not shown)", (), None)
            masked = MaskedLogRecord
        return masked(*args, **kwargs)

    return make


def _write_masked(text: str) -> None:
    """``text`` on stderr as Python's own reports are, masked; nothing without a stderr."""
    from dodaios.core.redact import redact_secrets

    if sys.stderr is None:
        return
    encoding = getattr(sys.stderr, "encoding", None) or "utf-8"
    printable = redact_secrets(text).encode(encoding, "backslashreplace").decode(encoding)
    try:
        sys.stderr.write(printable)
        sys.stderr.flush()
    except (OSError, ValueError):  # stderr itself is gone or closed
        return  # raised out of a hook, it makes Python print the text without the mask


def _report_failed_handler(_handler: Any, record: LogRecord) -> None:
    """``logging.Handler.handleError``: the same facts, masked."""
    import logging
    import traceback

    if not logging.raiseExceptions:
        return
    try:
        logged = f"Message: {record.msg!r}\nArguments: {record.args!r}\n"
    except Exception as exc:  # noqa: BLE001  # broad-except: a repr can raise anything
        logged = f"Message and arguments cannot be shown: {type(exc).__name__}\n"
    _write_masked(
        f"--- Logging error ---\n{traceback.format_exc()}"
        f"Logged from {record.pathname}, line {record.lineno}\n{logged}"
    )


def _mask_stdlib(module: ModuleType) -> None:
    if module.getLogRecordFactory() is module.LogRecord:  # a foreign factory stays
        module.setLogRecordFactory(_record_factory(module.LogRecord))
    module.Handler.handleError = _report_failed_handler


def _report_crash(exc_type: Any, exc: Any, trace: Any) -> None:
    import traceback

    _write_masked("".join(traceback.format_exception(exc_type, exc, trace)))


def _report_thread_crash(args: Any) -> None:
    if args.exc_type is SystemExit:  # an exit, not a crash
        return
    import traceback

    name = getattr(args.thread, "name", None) or "?"
    report = traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
    _write_masked(f"Exception in thread {name}:\n" + "".join(report))


def _mask_threads(module: Any) -> None:
    if module.excepthook is module.__excepthook__:
        module.excepthook = _report_thread_crash


def install() -> None:
    """Mask every way out, a library's now or the moment the process first imports it."""
    if sys.excepthook is sys.__excepthook__:
        sys.excepthook = _report_crash
    run_after_import("threading", _mask_threads)
    run_after_import("logging", _mask_stdlib)
    run_after_import("loguru", _mask_loguru)


__all__ = ["install", "mask_loguru_record"]
