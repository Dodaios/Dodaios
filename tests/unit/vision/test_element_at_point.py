"""Tests for the per-OS element-at-point resolver (AI Pointer step 3).

The native point queries (UIA ElementFromPoint / AX CopyElementAtPosition /
AT-SPI getAccessibleAtPoint) are not CI-testable, so each resolver takes an
injectable ``query`` callable — the wrapper logic (error-swallowing, coord
pass-through, factory selection) is fake-tested here; the native path is
live-verified on Windows and labelled unverified-on-real-desktop for Mac/Linux.
"""

from __future__ import annotations

import sys

import pytest

from dodaios.vision import element_at_point as eap
from dodaios.vision.pointer_types import PointerElement
from tests.fakes.fake_capabilities import (
    fake_headless_capabilities,
    fake_linux_capabilities,
    fake_macos_capabilities,
    fake_windows_capabilities,
)


def _macos_accessibility(monkeypatch, *, granted: bool):
    """A darwin FakeTCC behind the REAL port; the process-wide service reads it.

    An unanswered dialog makes any unexpected prompt visible as a ``request`` in the
    call log. Nothing here ran on a real Mac; FakeTCC models the OS.
    """
    from tests.fakes.fake_tcc import DialogPolicy, FakeTCC, install_port

    tcc = FakeTCC(
        granted=("accessibility",) if granted else (),
        default_policy=DialogPolicy.NEVER_ANSWERED,
    )
    install_port(monkeypatch, tcc.port("darwin"))
    return tcc


_OS_RESOLVERS = (
    eap.WindowsPointerResolver,
    eap.AXPointerResolver,
    eap.AtspiPointerResolver,
)


def test_null_resolver_returns_none() -> None:
    assert eap.NullPointerResolver().at(10, 20) is None


def test_resolver_returns_injected_element() -> None:
    sentinel = PointerElement(name="Crab", role="Image", bounds=(1, 2, 3, 4))
    resolver = eap.WindowsPointerResolver(query=lambda x, y: sentinel)
    assert resolver.at(5, 6) is sentinel


@pytest.mark.parametrize("cls", _OS_RESOLVERS)
def test_resolver_swallows_query_errors(cls, monkeypatch) -> None:
    if cls is eap.AXPointerResolver:
        _macos_accessibility(monkeypatch, granted=True)

    def boom(x: int, y: int) -> PointerElement:
        raise RuntimeError("native query failed")

    assert cls(query=boom).at(1, 1) is None


@pytest.mark.parametrize("cls", _OS_RESOLVERS)
def test_resolver_passes_coords_to_query(cls, monkeypatch) -> None:
    if cls is eap.AXPointerResolver:
        _macos_accessibility(monkeypatch, granted=True)

    seen: dict[str, tuple[int, int]] = {}

    def q(x: int, y: int) -> None:
        seen["xy"] = (x, y)
        return None

    cls(query=q).at(42, 99)
    assert seen["xy"] == (42, 99)


def test_macos_resolver_fails_closed_without_the_grant_and_never_prompts(monkeypatch) -> None:
    calls: list[tuple[int, int]] = []
    tcc = _macos_accessibility(monkeypatch, granted=False)

    resolver = eap.AXPointerResolver(query=lambda x, y: calls.append((x, y)))

    assert resolver.at(42, 99) is None
    assert calls == []
    # An element-at-point read is background work: a silent check, never a request.
    assert tcc.requests() == []
    assert tcc.implicit_prompts() == []


def test_macos_resolver_fails_closed_after_a_live_revocation(monkeypatch) -> None:
    from dodaios.platform.permission_service import get_permission_service

    sentinel = PointerElement(name="Allowed", role="Button", bounds=(1, 2, 3, 4))
    tcc = _macos_accessibility(monkeypatch, granted=True)
    resolver = eap.AXPointerResolver(query=lambda x, y: sentinel)
    assert resolver.at(4, 5) is sentinel

    tcc.deny("accessibility")
    get_permission_service().invalidate()  # a grant is cached for about a second

    assert resolver.at(4, 5) is None
    assert tcc.requests() == []


def test_macos_resolver_queries_when_accessibility_is_granted(monkeypatch) -> None:
    sentinel = PointerElement(name="Allowed", role="Button", bounds=(1, 2, 3, 4))
    tcc = _macos_accessibility(monkeypatch, granted=True)

    assert eap.AXPointerResolver(query=lambda x, y: sentinel).at(4, 5) is sentinel
    assert tcc.requests() == []


def test_factory_windows(monkeypatch) -> None:
    monkeypatch.setattr(eap, "detect_platform", lambda: "win32")
    monkeypatch.setattr(eap, "detect_capabilities", fake_windows_capabilities)
    assert isinstance(eap.make_pointer_resolver(), eap.WindowsPointerResolver)


def test_factory_macos(monkeypatch) -> None:
    monkeypatch.setattr(eap, "detect_platform", lambda: "darwin")
    monkeypatch.setattr(eap, "detect_capabilities", fake_macos_capabilities)
    assert isinstance(eap.make_pointer_resolver(), eap.AXPointerResolver)


def test_factory_linux(monkeypatch) -> None:
    monkeypatch.setattr(eap, "detect_platform", lambda: "linux")
    monkeypatch.setattr(eap, "detect_capabilities", fake_linux_capabilities)
    assert isinstance(eap.make_pointer_resolver(), eap.AtspiPointerResolver)


def test_factory_null_when_no_ax_tree(monkeypatch) -> None:
    monkeypatch.setattr(eap, "detect_platform", lambda: "linux")
    monkeypatch.setattr(eap, "detect_capabilities", fake_headless_capabilities)
    assert isinstance(eap.make_pointer_resolver(), eap.NullPointerResolver)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows UIA point query (live)")
def test_windows_live_does_not_raise() -> None:
    resolver = eap.make_pointer_resolver()
    result = resolver.at(100, 100)
    assert result is None or isinstance(result, PointerElement)


# ---------------------------------------------------------------------------
# Password-field protection (Windows UIA & macOS AX)
# ---------------------------------------------------------------------------


def _install_fake_pywinauto(monkeypatch: pytest.MonkeyPatch, raw_element: object) -> None:
    """Stub pywinauto + ctypes.wintypes.POINT so _win_query_element_at_point runs on any OS."""
    import ctypes
    import types

    class _FakePoint:
        def __init__(self, x: int, y: int) -> None:
            self.x = x
            self.y = y

    fake_wintypes = types.ModuleType("ctypes.wintypes")
    fake_wintypes.POINT = _FakePoint  # type: ignore[attr-defined]
    monkeypatch.setattr(ctypes, "wintypes", fake_wintypes, raising=False)
    monkeypatch.setitem(sys.modules, "ctypes.wintypes", fake_wintypes)

    class _FakeIUIA:
        def __init__(self) -> None:
            self.iuia = types.SimpleNamespace(ElementFromPoint=lambda _pt: raw_element)

    class _FakeElementInfo:
        def __init__(self, raw: object) -> None:
            self.name = getattr(raw, "name", "Password")
            self.control_type = getattr(raw, "control_type", "Edit")
            self.rectangle = types.SimpleNamespace(left=10, top=20, right=210, bottom=50)
            self.parent = None
            self.top_level_parent = types.SimpleNamespace(name="Sign In")
            self.process_id = 0

    pywinauto_pkg = types.ModuleType("pywinauto")
    uia_defines = types.ModuleType("pywinauto.uia_defines")
    uia_defines.IUIA = _FakeIUIA  # type: ignore[attr-defined]
    uia_elem_info = types.ModuleType("pywinauto.uia_element_info")
    uia_elem_info.UIAElementInfo = _FakeElementInfo  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "pywinauto", pywinauto_pkg)
    monkeypatch.setitem(sys.modules, "pywinauto.uia_defines", uia_defines)
    monkeypatch.setitem(sys.modules, "pywinauto.uia_element_info", uia_elem_info)


def test_win_query_never_reads_password_field_via_current_is_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _PasswordRaw:
        CurrentIsPassword = True
        CurrentHasKeyboardFocus = True

        def GetCurrentPropertyValue(self, prop_id: int):  # noqa: N802
            if prop_id == 30045:
                raise AssertionError("Value.Value (30045) must never be read on a password field")
            return True

    _install_fake_pywinauto(monkeypatch, _PasswordRaw())
    elem = eap._win_query_element_at_point(50, 30)
    assert elem is not None
    assert elem.value == ""
    assert elem.focused is True


def test_win_query_never_reads_password_field_via_property_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _PropIdPasswordRaw:
        CurrentHasKeyboardFocus = False

        def GetCurrentPropertyValue(self, prop_id: int):  # noqa: N802
            if prop_id == 30019:
                return True
            if prop_id == 30045:
                raise AssertionError("Value.Value (30045) must never be read on a password field")
            return None

    _install_fake_pywinauto(monkeypatch, _PropIdPasswordRaw())
    elem = eap._win_query_element_at_point(50, 30)
    assert elem is not None
    assert elem.value == ""


def test_win_query_fails_closed_when_password_state_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _UnknownSecureStateRaw:
        CurrentHasKeyboardFocus = False

        @property
        def CurrentIsPassword(self):  # noqa: N802
            raise OSError("COM error")

        def GetCurrentPropertyValue(self, prop_id: int):  # noqa: N802
            if prop_id == 30019:
                raise OSError("COM error")
            if prop_id == 30045:
                raise AssertionError("Value.Value (30045) must never be read when state is unknown")
            return None

    _install_fake_pywinauto(monkeypatch, _UnknownSecureStateRaw())
    elem = eap._win_query_element_at_point(50, 30)
    assert elem is not None
    assert elem.value == ""
    assert eap._win_value(_UnknownSecureStateRaw()) == ""


def test_win_query_reads_plain_non_password_field(monkeypatch: pytest.MonkeyPatch) -> None:
    class _PlainEditRaw:
        name = "Search"
        control_type = "Edit"
        CurrentIsPassword = False
        CurrentHasKeyboardFocus = True

        def GetCurrentPropertyValue(self, prop_id: int):  # noqa: N802
            if prop_id == 30019:
                return False
            if prop_id == 30045:
                return "hello world"
            return None

    _install_fake_pywinauto(monkeypatch, _PlainEditRaw())
    elem = eap._win_query_element_at_point(50, 30)
    assert elem is not None
    assert elem.value == "hello world"
    assert elem.name == "Search"


def _install_fake_application_services(
    monkeypatch: pytest.MonkeyPatch,
    attrs: dict[str, object],
    *,
    raise_on: set[str] | None = None,
) -> list[str]:
    import types

    reads: list[str] = []
    sentinel_elem = object()
    raise_set = raise_on or set()

    def _copy_attr(elem: object, name: str, _unused: object) -> tuple[int, object]:
        if elem is sentinel_elem:
            reads.append(name)
            if name in raise_set:
                raise RuntimeError(f"AX error on {name}")
            if name in attrs:
                return 0, attrs[name]
            return -25212, None  # kAXErrorNoValue
        return -25212, None

    app_services = types.ModuleType("ApplicationServices")
    app_services.AXUIElementCreateSystemWide = lambda: object()  # type: ignore[attr-defined]
    app_services.AXUIElementCopyElementAtPosition = (  # type: ignore[attr-defined]
        lambda _sys, _x, _y, _u: (0, sentinel_elem)
    )
    app_services.AXUIElementCopyAttributeValue = _copy_attr  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "ApplicationServices", app_services)
    return reads


def test_ax_query_never_reads_value_of_ax_secure_text_field_subrole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads = _install_fake_application_services(
        monkeypatch,
        {
            "AXRole": "AXTextField",
            "AXSubrole": "AXSecureTextField",
            "AXTitle": "Password",
            "AXValue": "top-secret",
            "AXFocused": True,
        },
    )
    elem = eap._ax_query_element_at_point(10, 20)
    assert elem is not None
    assert elem.value == ""
    assert elem.name == "Password"
    assert elem.focused is True
    assert "AXValue" not in reads


def test_ax_query_never_reads_value_of_ax_secure_text_field_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads = _install_fake_application_services(
        monkeypatch,
        {
            "AXRole": "AXSecureTextField",
            "AXDescription": "PIN",
            "AXValue": "1234",
        },
    )
    elem = eap._ax_query_element_at_point(10, 20)
    assert elem is not None
    assert elem.value == ""
    assert "AXValue" not in reads


def test_ax_query_fails_closed_on_unknown_role_or_subrole_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads_unknown = _install_fake_application_services(
        monkeypatch,
        {"AXValue": "secret"},
    )
    elem_unknown = eap._ax_query_element_at_point(10, 20)
    assert elem_unknown is not None
    assert elem_unknown.value == ""
    assert "AXValue" not in reads_unknown

    reads_err = _install_fake_application_services(
        monkeypatch,
        {"AXRole": "AXTextField", "AXValue": "secret"},
        raise_on={"AXSubrole"},
    )
    elem_err = eap._ax_query_element_at_point(10, 20)
    assert elem_err is not None
    assert elem_err.value == ""
    assert "AXValue" not in reads_err


def test_ax_query_reads_plain_text_field_value(monkeypatch: pytest.MonkeyPatch) -> None:
    reads = _install_fake_application_services(
        monkeypatch,
        {
            "AXRole": "AXTextField",
            "AXTitle": "Search",
            "AXValue": "query text",
        },
    )
    elem = eap._ax_query_element_at_point(10, 20)
    assert elem is not None
    assert elem.value == "query text"
    assert "AXValue" in reads

