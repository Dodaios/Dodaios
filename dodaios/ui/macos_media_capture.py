"""One microphone question on macOS: the system's, never WebKit's on top of it.

A voice call in the desktop window opens the microphone through the page's
``getUserMedia``. Two layers then decide, in this order (WebKit source,
``UserMediaPermissionRequestManagerProxy``):

1. **macOS** (TCC). WebKit reads the app's microphone permission first. A
   refusal ends the request there; "not asked yet" raises the system dialog.
   That answer is stored by macOS and survives a relaunch.
2. **WebKit's own question** ("Allow 127.0.0.1 to use your microphone?"), shown
   by the web view when its ``WKUIDelegate`` does not answer
   ``webView:requestMediaCapturePermissionForOrigin:initiatedByFrame:type:decisionHandler:``.
   WebKit keeps that answer only in the web view's memory: it is gone after a
   relaunch and it is dropped again some minutes after a capture ended (10 on
   macOS 15), so the person was asked again on nearly every call although macOS
   had long said yes.

pywebview's delegate does not implement that method. This module adds it, so
the app's own page gets the answer macOS already holds and the second question
never appears. Nothing is stored here: every request WebKit brings to the
delegate reads the live macOS state again, so a refusal, a revocation in System
Settings and any grant macOS itself limits keep their effect, and nothing here
asks for, grants or resets a permission. WebKit does not bring every request:
while it still remembers its own answer for the page (minutes, see above) and
when macOS itself refused, it decides without the delegate, as it did before.

Everything that is not the app's own page keeps WebKit's question: another
origin, a frame inside the page (a previewed site), and any request that
includes the camera.

macOS only (the delegate method exists since macOS 12; older systems never call
it). On every other platform installing does nothing; when the pywebview/PyObjC
internals are not what this expects it logs that and WebKit asks as before.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from dodaios.platform.permissions import PermissionId, PermissionState

log = logging.getLogger(__name__)

__all__ = [
    "DECISION_DENY",
    "DECISION_GRANT",
    "DECISION_PROMPT",
    "answer_media_capture_request",
    "decide_media_capture",
    "install_macos_media_capture",
    "origin_of_url",
]

#: ``WKPermissionDecision``: let WebKit ask, grant without asking, refuse.
DECISION_PROMPT = 0
DECISION_GRANT = 1
DECISION_DENY = 2

#: ``WKMediaCaptureType``. Only a microphone-only request is answered here.
CAPTURE_CAMERA = 0
CAPTURE_MICROPHONE = 1
CAPTURE_CAMERA_AND_MICROPHONE = 2

_SELECTOR = b"webView:requestMediaCapturePermissionForOrigin:initiatedByFrame:type:decisionHandler:"
#: ``void``, self, _cmd, web view, origin, frame, ``NSInteger`` type, block.
_SIGNATURE = b"v@:@@@q@?"
_DEFAULT_PORTS = {"http": 80, "https": 443}

#: (scheme, host, port) with the scheme's default port filled in.
Origin = tuple[str, str, int]

_app_url: Callable[[], str] | None = None
_microphone_state: Callable[[], PermissionState] | None = None


def origin_of_url(url: str) -> Origin | None:
    """The origin of an http(s) address, or None when it has none."""
    try:
        parts = urlsplit(url)
        scheme = (parts.scheme or "").lower()
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:  # a malformed address has no origin to compare
        return None
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    return (scheme, host, port or _DEFAULT_PORTS[scheme])


def decide_media_capture(
    *,
    capture_type: int,
    top_origin: Origin | None,
    frame_origin: Origin | None,
    main_frame: bool,
    app_origin: Origin | None,
    microphone: PermissionState,
) -> int:
    """What to tell WebKit about one capture request. Pure, stores nothing.

    Only the app's own page asking for the microphone alone is answered; then
    the live macOS state decides. Everything else, and a state that could not be
    read, stays WebKit's own question.
    """
    own_page = (
        capture_type == CAPTURE_MICROPHONE
        and main_frame
        and app_origin is not None
        and top_origin == app_origin
        and frame_origin == app_origin
    )
    if not own_page:
        return DECISION_PROMPT
    if microphone in (PermissionState.DENIED, PermissionState.RESTRICTED):
        return DECISION_DENY
    if microphone in (PermissionState.GRANTED, PermissionState.NOT_DETERMINED):
        # NOT_DETERMINED: macOS shows its own dialog (WebKit asks it before this
        # delegate, and the capture itself would otherwise); that is the one question.
        return DECISION_GRANT
    return DECISION_PROMPT


def _security_origin(origin: Any) -> Origin | None:
    """A ``WKSecurityOrigin`` as a comparable origin, or None."""
    if origin is None:
        return None
    scheme = str(origin.protocol() or "").lower()
    host = str(origin.host() or "").lower()
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    return (scheme, host, int(origin.port() or 0) or _DEFAULT_PORTS[scheme])


def _live_microphone_state() -> PermissionState:
    """The uncached macOS microphone state. Silent: it never asks."""
    from dodaios.platform.permission_service import get_permission_service  # noqa: PLC0415

    return get_permission_service().check_deep(PermissionId.MICROPHONE)


def answer_media_capture_request(
    origin: Any, frame: Any, capture_type: Any, decision_handler: Callable[[int], Any]
) -> int:
    """Answer one WebKit capture request; always calls ``decision_handler`` once.

    Runs on AppKit's main thread, so it never raises: anything unexpected falls
    back to WebKit's own question.
    """
    decision = DECISION_PROMPT
    state: PermissionState | None = None
    failure: BaseException | None = None
    try:
        app_origin = origin_of_url(_app_url()) if _app_url is not None else None
        kind = int(capture_type)
        top_origin = _security_origin(origin)
        frame_origin = _security_origin(frame.securityOrigin()) if frame is not None else None
        main_frame = bool(frame.isMainFrame()) if frame is not None else False
        # Read the state only for a request this module may answer: a foreign
        # page must not cost a permission read.
        own_candidate = decide_media_capture(
            capture_type=kind,
            top_origin=top_origin,
            frame_origin=frame_origin,
            main_frame=main_frame,
            app_origin=app_origin,
            microphone=PermissionState.GRANTED,
        )
        if own_candidate == DECISION_GRANT:
            state = (_microphone_state or _live_microphone_state)()
            decision = decide_media_capture(
                capture_type=kind,
                top_origin=top_origin,
                frame_origin=frame_origin,
                main_frame=main_frame,
                app_origin=app_origin,
                microphone=state,
            )
    except Exception as exc:  # broad-except: AppKit's thread; WebKit's own question is the fallback
        decision = DECISION_PROMPT
        failure = exc
    # The answer goes out before the log lines: WebKit raises when a decision
    # handler is dropped without having been called.
    try:
        decision_handler(decision)
    except Exception:  # broad-except: AppKit's thread; logged, and nothing else could answer
        log.exception("macos_media_capture: WebKit's decision handler could not be called")
    if failure is not None:
        log.error("macos_media_capture: could not decide; WebKit asks itself", exc_info=failure)
    elif state is not None:
        log.info(
            "macos_media_capture: the app page asked for the microphone, macOS says %s: %s",
            state.value,
            {DECISION_GRANT: "no second question", DECISION_DENY: "refused"}.get(
                decision, "WebKit asks"
            ),
        )
    return decision


def _delegate_class() -> Any:
    """pywebview's ``WKUIDelegate`` class, shared by every window it opens."""
    import webview.platforms.cocoa as cocoa  # noqa: PLC0415

    return cocoa.BrowserView.BrowserDelegate


def install_macos_media_capture(
    app_url: Callable[[], str],
    *,
    microphone_state: Callable[[], PermissionState] | None = None,
) -> bool:
    """Teach pywebview's WebKit delegate to answer capture requests; True when active.

    ``app_url`` names the address the app's own window shows. Call it before
    ``webview.start()``, so the method is there before the first window exists.
    ``microphone_state`` replaces the live read in tests.
    """
    global _app_url, _microphone_state
    if sys.platform != "darwin":
        return False
    try:
        import objc  # noqa: PLC0415

        delegate_class = _delegate_class()
    except Exception as exc:  # broad-except: optional desktop internals absent; logged
        log.warning("macos_media_capture: WKWebView delegate unavailable (%s)", exc)
        return False

    _app_url = app_url
    _microphone_state = microphone_state
    try:
        if getattr(delegate_class, "_dodaios_media_capture_installed", False):
            return True

        def _request_media_capture(
            _self: Any,
            _webview: Any,
            origin: Any,
            frame: Any,
            capture_type: Any,
            decision_handler: Any,
        ) -> None:
            answer_media_capture_request(origin, frame, capture_type, decision_handler)

        # The block's shape (void, NSInteger): PyObjC cannot call a block whose
        # signature it does not know, and older framework bindings lack this method.
        objc.registerMetaDataForSelector(
            b"NSObject",
            _SELECTOR,
            {
                "arguments": {
                    6: {
                        "callable": {
                            "retval": {"type": b"v"},
                            "arguments": {0: {"type": b"^v"}, 1: {"type": b"q"}},
                        }
                    }
                }
            },
        )
        method = objc.selector(_request_media_capture, selector=_SELECTOR, signature=_SIGNATURE)
        objc.classAddMethods(delegate_class, [method])
        if not delegate_class.instancesRespondToSelector_(_SELECTOR):
            log.warning("macos_media_capture: the delegate did not take the method")
            return False
        delegate_class._dodaios_media_capture_installed = True
    except Exception as exc:  # broad-except: pywebview internals changed; logged
        log.warning("macos_media_capture: WebKit keeps its own microphone question (%s)", exc)
        return False
    log.info("macos_media_capture: the app page's microphone follows the macOS permission")
    return True
