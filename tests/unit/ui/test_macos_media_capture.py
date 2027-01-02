"""The app's own page gets the microphone answer macOS holds; WebKit never asks twice.

A voice call opens the microphone through the page's ``getUserMedia``. WebKit then
asks its ``WKUIDelegate`` what to do, and without an answer it shows a question of
its own that it forgets after a relaunch and some minutes after a capture ended.
These tests run the delegate's answer on the real permission service over
``FakeTCC``, so a persistent grant, a refusal, a revocation and a grant macOS took
back are the fake's states, and its call log proves that nothing here ever asks
for, grants or resets a permission.
"""

from __future__ import annotations

import itertools
import sys
from typing import Any

import pytest

from dodaios.platform import permission_service as service_module
from dodaios.platform.permissions import PermissionState
from dodaios.ui import macos_media_capture as capture
from dodaios.ui.macos_media_capture import (
    CAPTURE_CAMERA,
    CAPTURE_CAMERA_AND_MICROPHONE,
    CAPTURE_MICROPHONE,
    DECISION_DENY,
    DECISION_GRANT,
    DECISION_PROMPT,
    answer_media_capture_request,
    decide_media_capture,
    install_macos_media_capture,
    origin_of_url,
)
from tests.fakes.fake_tcc import FakeTCC, TccService, install_port

_APP_URL = "http://127.0.0.1:47821"
_MIC = TccService.MICROPHONE


class _Origin:
    """What the delegate reads of a ``WKSecurityOrigin``."""

    def __init__(self, scheme: str, host: str, port: int) -> None:
        self._parts = (scheme, host, port)

    def protocol(self) -> str:
        return self._parts[0]

    def host(self) -> str:
        return self._parts[1]

    def port(self) -> int:
        return self._parts[2]


class _Frame:
    """What the delegate reads of a ``WKFrameInfo``."""

    def __init__(self, origin: _Origin, *, main: bool = True) -> None:
        self._origin = origin
        self._main = main

    def isMainFrame(self) -> bool:  # noqa: N802 - the WebKit selector's name
        return self._main

    def securityOrigin(self) -> _Origin:  # noqa: N802 - the WebKit selector's name
        return self._origin


_APP_ORIGIN = _Origin("http", "127.0.0.1", 47821)


def _call(
    *,
    origin: Any = _APP_ORIGIN,
    frame: Any = None,
    capture_type: int = CAPTURE_MICROPHONE,
) -> int:
    """One capture request as WebKit sends it; the answer the block received."""
    answers: list[int] = []
    returned = answer_media_capture_request(
        origin, frame if frame is not None else _Frame(_APP_ORIGIN), capture_type, answers.append
    )
    assert answers == [returned], "the decision handler is called exactly once"
    return returned


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch) -> FakeTCC:
    """A Mac whose microphone permission nobody decided yet, and the app's own page."""
    tcc = FakeTCC()
    install_port(monkeypatch, tcc.port("darwin"))
    monkeypatch.setattr(capture, "_app_url", lambda: _APP_URL)
    monkeypatch.setattr(capture, "_microphone_state", None)
    return tcc


def _relaunch(tcc: FakeTCC) -> None:
    """Quit and reopen the app: a new process has a new permission service."""
    tcc.relaunch()
    service_module._reset_for_tests()


def _assert_privacy_untouched(tcc: FakeTCC) -> None:
    tcc.assert_no_prompts()
    assert tcc.tccutil_calls == []
    assert tcc.workspace_opened_urls == []


# --- the person's case: granted once, then never asked again ---------------------


def test_a_persistent_grant_answers_the_second_call_and_the_call_after_a_relaunch(
    mac: FakeTCC,
) -> None:
    mac.grant(_MIC)

    assert _call() == DECISION_GRANT  # first call
    assert _call() == DECISION_GRANT  # second call
    _relaunch(mac)
    assert _call() == DECISION_GRANT  # first call of the new process

    _assert_privacy_untouched(mac)


def test_first_use_leaves_the_one_question_to_macos(mac: FakeTCC) -> None:
    # WebKit raises the system dialog itself before it asks the delegate; the
    # delegate adds no question of WebKit's and makes no request of its own.
    assert mac.state(_MIC) == "not_determined"

    assert _call() == DECISION_GRANT

    _assert_privacy_untouched(mac)
    assert mac.state(_MIC) == "not_determined"


# --- refusal, revocation and a grant macOS took back -----------------------------


def test_a_refusal_is_refused_without_a_question(mac: FakeTCC) -> None:
    mac.deny(_MIC)

    assert _call() == DECISION_DENY
    assert _call() == DECISION_DENY

    _assert_privacy_untouched(mac)
    assert mac.state(_MIC) == "denied"


def test_a_restricted_microphone_is_refused(mac: FakeTCC) -> None:
    mac.restrict(_MIC)

    assert _call() == DECISION_DENY
    _assert_privacy_untouched(mac)


def test_a_revocation_holds_at_the_very_next_call(mac: FakeTCC) -> None:
    mac.grant(_MIC)
    assert _call() == DECISION_GRANT

    mac.deny(_MIC)  # switched off in System Settings while the app runs

    assert _call() == DECISION_DENY
    _relaunch(mac)
    assert _call() == DECISION_DENY
    _assert_privacy_untouched(mac)


def test_a_grant_macos_took_back_is_not_remembered(mac: FakeTCC) -> None:
    # A grant that does not last (macOS limits it, or the row is reset): the
    # earlier yes is stored nowhere here, so what macOS says next decides.
    mac.grant(_MIC)
    assert _call() == DECISION_GRANT

    mac.reset(_MIC)
    assert mac.state(_MIC) == "not_determined"
    assert _call() == DECISION_GRANT  # macOS asks again by itself, WebKit does not

    mac.deny(_MIC)  # the person says no this time
    assert _call() == DECISION_DENY
    _assert_privacy_untouched(mac)


def test_every_request_reads_the_live_state(mac: FakeTCC) -> None:
    mac.grant(_MIC)
    before = len(mac.probes(_MIC))

    _call()
    _call()

    assert len(mac.probes(_MIC)) >= before + 2


# --- everything that is not the app's own page keeps WebKit's question -----------


@pytest.mark.parametrize(
    ("origin", "frame", "capture_type"),
    [
        pytest.param(
            _Origin("https", "example.com", 443),
            _Frame(_Origin("https", "example.com", 443)),
            CAPTURE_MICROPHONE,
            id="another site in the window",
        ),
        pytest.param(
            _Origin("http", "127.0.0.1", 3000),
            _Frame(_Origin("http", "127.0.0.1", 3000)),
            CAPTURE_MICROPHONE,
            id="another local server",
        ),
        pytest.param(
            _APP_ORIGIN,
            _Frame(_Origin("https", "example.com", 443), main=False),
            CAPTURE_MICROPHONE,
            id="a previewed site inside the app page",
        ),
        pytest.param(
            _APP_ORIGIN,
            _Frame(_APP_ORIGIN, main=False),
            CAPTURE_MICROPHONE,
            id="a frame of the app's own origin",
        ),
        pytest.param(_APP_ORIGIN, _Frame(_APP_ORIGIN), CAPTURE_CAMERA, id="the camera"),
        pytest.param(
            _APP_ORIGIN,
            _Frame(_APP_ORIGIN),
            CAPTURE_CAMERA_AND_MICROPHONE,
            id="camera and microphone",
        ),
    ],
)
def test_webkit_keeps_its_own_question_for_everything_else(
    mac: FakeTCC, origin: _Origin, frame: _Frame, capture_type: int
) -> None:
    mac.grant(_MIC)

    assert _call(origin=origin, frame=frame, capture_type=capture_type) == DECISION_PROMPT

    assert mac.probes(_MIC) == [], "a foreign request does not even read the permission"


def test_an_unreadable_state_falls_back_to_webkits_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tcc = FakeTCC(missing_frameworks=["AVFoundation"])
    install_port(monkeypatch, tcc.port("darwin"))
    monkeypatch.setattr(capture, "_app_url", lambda: _APP_URL)
    monkeypatch.setattr(capture, "_microphone_state", None)

    assert _call() == DECISION_PROMPT


def test_a_failure_while_deciding_never_reaches_appkit(mac: FakeTCC) -> None:
    class _BrokenFrame:
        def isMainFrame(self) -> bool:  # noqa: N802 - the WebKit selector's name
            raise RuntimeError("frame went away")

        def securityOrigin(self) -> _Origin:  # noqa: N802 - the WebKit selector's name
            return _APP_ORIGIN

    mac.grant(_MIC)

    assert _call(frame=_BrokenFrame()) == DECISION_PROMPT


def test_without_a_known_app_address_nothing_is_granted(
    mac: FakeTCC, monkeypatch: pytest.MonkeyPatch
) -> None:
    mac.grant(_MIC)
    monkeypatch.setattr(capture, "_app_url", None)

    assert _call() == DECISION_PROMPT


# --- the decision table and the origin reading ------------------------------------


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (PermissionState.GRANTED, DECISION_GRANT),
        (PermissionState.NOT_DETERMINED, DECISION_GRANT),
        (PermissionState.DENIED, DECISION_DENY),
        (PermissionState.RESTRICTED, DECISION_DENY),
        (PermissionState.UNAVAILABLE, DECISION_PROMPT),
        (PermissionState.NOT_GRANTED, DECISION_PROMPT),
        (PermissionState.NOT_REQUIRED, DECISION_PROMPT),
    ],
)
def test_the_macos_state_decides_for_the_app_page(state: PermissionState, expected: int) -> None:
    app = origin_of_url(_APP_URL)
    assert (
        decide_media_capture(
            capture_type=CAPTURE_MICROPHONE,
            top_origin=app,
            frame_origin=app,
            main_frame=True,
            app_origin=app,
            microphone=state,
        )
        == expected
    )


def test_origins_compare_with_their_default_ports() -> None:
    assert origin_of_url("http://127.0.0.1:47821/?view=chat") == ("http", "127.0.0.1", 47821)
    assert origin_of_url("HTTP://LocalHost/") == ("http", "localhost", 80)
    assert origin_of_url("https://example.com") == ("https", "example.com", 443)
    assert origin_of_url("file:///tmp/page.html") is None
    assert origin_of_url("http://127.0.0.1:notaport") is None
    assert origin_of_url("") is None


# --- installing --------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "darwin", reason="the no-op path is for other platforms")
def test_installing_is_a_no_op_off_macos() -> None:
    assert install_macos_media_capture(lambda: _APP_URL) is False


def test_missing_pywebview_internals_degrade_quietly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture.sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "objc", None)  # import fails like on a base install
    assert install_macos_media_capture(lambda: _APP_URL) is False


_stand_in_names = (f"DodaiosMediaCaptureStandIn{n}" for n in itertools.count(1))


@pytest.mark.skipif(sys.platform != "darwin", reason="needs the Objective-C runtime")
def test_webkit_reaches_the_method_and_its_block_through_the_objective_c_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    objc = pytest.importorskip("objc")
    foundation = pytest.importorskip("Foundation")
    ns_object = objc.lookUpClass("NSObject")
    # A fresh stand-in for pywebview's delegate class: the real one stays untouched.
    delegate_class = type(ns_object)(next(_stand_in_names), (ns_object,), {})
    selector = capture._SELECTOR
    assert not delegate_class.instancesRespondToSelector_(selector)
    monkeypatch.setattr(capture, "_delegate_class", lambda: delegate_class)
    monkeypatch.setattr(capture, "_app_url", None)
    monkeypatch.setattr(capture, "_microphone_state", None)
    states = [PermissionState.GRANTED, PermissionState.DENIED]

    assert install_macos_media_capture(lambda: _APP_URL, microphone_state=lambda: states.pop(0))
    assert install_macos_media_capture(lambda: _APP_URL, microphone_state=lambda: states.pop(0))

    # WebKit looks for exactly this selector on the delegate.
    assert delegate_class.instancesRespondToSelector_(selector)
    delegate = delegate_class.alloc().init()

    # A call from Python would skip the bridge, so the request goes the way WebKit
    # sends it: an Objective-C message whose last argument is a real block. The
    # block only counts its calls; the decision it was handed is read from the answer.
    block_calls: list[str] = []
    operation = foundation.NSBlockOperation.blockOperationWithBlock_(
        lambda: block_calls.append("called")
    )
    block = operation.executionBlocks()[0]
    decisions: list[int] = []
    answer = capture.answer_media_capture_request

    def recording_answer(origin: Any, frame: Any, kind: Any, handler: Any) -> int:
        decisions.append(answer(origin, frame, kind, handler))
        return decisions[-1]

    monkeypatch.setattr(capture, "answer_media_capture_request", recording_answer)
    for _ in range(2):
        invocation = foundation.NSInvocation.invocationWithMethodSignature_(
            delegate.methodSignatureForSelector_(selector)
        )
        invocation.setSelector_(selector)
        invocation.setArgument_atIndex_(None, 2)
        invocation.setArgument_atIndex_(_APP_ORIGIN, 3)
        invocation.setArgument_atIndex_(_Frame(_APP_ORIGIN), 4)
        invocation.setArgument_atIndex_(CAPTURE_MICROPHONE, 5)
        invocation.setArgument_atIndex_(block, 6)
        invocation.retainArguments()
        invocation.invokeWithTarget_(delegate)

    assert decisions == [DECISION_GRANT, DECISION_DENY]
    assert block_calls == ["called", "called"], "the block WebKit passed ran once per request"


@pytest.mark.skipif(sys.platform != "darwin", reason="pywebview's WebKit backend is macOS only")
def test_pywebviews_own_delegate_class_is_where_this_expects_it() -> None:
    pytest.importorskip("objc")
    pytest.importorskip("webview.platforms.cocoa")

    delegate_class = capture._delegate_class()

    # The class pywebview hands to ``setUIDelegate_``; a rename there must fail here,
    # not turn the fix into a silent no-op.
    assert delegate_class.__name__ == "BrowserDelegate"
    assert callable(delegate_class.instancesRespondToSelector_)


# --- where the windows install it --------------------------------------------------


def test_the_desktop_window_installs_every_macos_fix_with_its_own_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui import macos_editor_keys, macos_webview_fixes

    seen: list[str] = []
    monkeypatch.setattr(
        macos_editor_keys, "install_macos_editor_keys", lambda: seen.append("keys") or True
    )
    monkeypatch.setattr(
        capture, "install_macos_media_capture", lambda app_url: seen.append(app_url()) or True
    )

    active = macos_webview_fixes.install_macos_webview_fixes(lambda: _APP_URL)

    assert seen == ["keys", _APP_URL]
    assert active == {"editor_keys": True, "media_capture": True}


def test_one_failing_fix_does_not_cost_the_other(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.ui import macos_editor_keys, macos_webview_fixes

    def broken() -> bool:
        raise RuntimeError("pywebview changed")

    monkeypatch.setattr(macos_editor_keys, "install_macos_editor_keys", broken)
    monkeypatch.setattr(capture, "install_macos_media_capture", lambda app_url: True)

    active = macos_webview_fixes.install_macos_webview_fixes(lambda: _APP_URL)

    assert active == {"editor_keys": False, "media_capture": True}


class _FakeWebview:
    """The two pywebview calls the client window makes; nothing opens."""

    def __init__(self) -> None:
        self.started = False

    def create_window(self, *_args: Any, **_kwargs: Any) -> object:
        return object()

    def start(self, **_kwargs: Any) -> None:
        self.started = True


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        pytest.param(None, ["http://127.0.0.1:47999"], id="a server on this computer"),
        pytest.param("https://dodaios.example.com", [], id="another computer keeps the question"),
    ],
)
def test_the_client_window_answers_only_for_a_server_on_this_computer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, url: str | None, expected: list[str]
) -> None:
    from dodaios.core import paths
    from dodaios.ui import server_client

    fake = _FakeWebview()
    monkeypatch.setitem(sys.modules, "webview", fake)
    monkeypatch.setattr(paths, "user_data_dir", lambda: tmp_path)
    seen: list[str] = []
    monkeypatch.setattr(
        capture, "install_macos_media_capture", lambda app_url: seen.append(app_url()) or True
    )

    assert server_client.run(url, port=47999) == 0

    assert fake.started
    assert seen == expected
