"""No accessibility reader queries the value of a password field or of one it cannot classify.

Reads are recorded and asserted, never raised: the readers swallow exceptions.
Only the OS modules are faked; the native query functions run.
"""

from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace

import pytest

from dodaios.pointer.context import PointerContext
from dodaios.vision import element_at_point as eap
from dodaios.vision.ax_tree import _ax_flatten
from dodaios.vision.pruning import RawNode

_CANARY = "canary-made-up-pw"
_UIA_VALUE = 30045
_AX_CANNOT_COMPLETE = -25204
_AX_UNSUPPORTED = -25205


def _windows(monkeypatch, is_password: bool | None) -> list[int]:
    reads: list[int] = []

    class _Raw:
        CurrentHasKeyboardFocus = 1

        @property
        def CurrentIsPassword(self):  # noqa: N802 - COM property name
            if is_password is None:
                raise OSError("COM gone")
            return int(is_password)

        def GetCurrentPropertyValue(self, pid):  # noqa: N802 - COM method name
            if pid == 30019:  # UIA_IsPasswordPropertyId, the other way to ask
                return self.CurrentIsPassword
            reads.append(pid)
            return _CANARY

    package = ModuleType("pywinauto")
    defines = ModuleType("pywinauto.uia_defines")
    info = ModuleType("pywinauto.uia_element_info")
    defines.IUIA = lambda: SimpleNamespace(
        iuia=SimpleNamespace(ElementFromPoint=lambda _point: _Raw())
    )
    info.UIAElementInfo = lambda _raw: SimpleNamespace(
        name="Field", control_type="Edit", rectangle=None, process_id=0, top_level_parent=None
    )
    for module in (package, defines, info):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    return reads


def _macos(monkeypatch, *, subrole: str | None, errors: dict[str, int]) -> list[str]:
    reads: list[str] = []
    attributes = {"AXRole": "AXTextField", "AXTitle": "Field", "AXValue": _CANARY}
    if subrole is not None:
        attributes["AXSubrole"] = subrole

    def _copy(_element, name, _out):
        reads.append(name)
        if name in errors:
            return errors[name], None
        return (0, attributes[name]) if name in attributes else (_AX_UNSUPPORTED, None)

    for module_name in ("ApplicationServices", "HIServices"):
        module = ModuleType(module_name)
        module.AXUIElementCopyAttributeValue = _copy
        module.AXUIElementCreateSystemWide = object
        module.AXUIElementCopyElementAtPosition = lambda *_args: (0, object())
        monkeypatch.setitem(sys.modules, module_name, module)
    return reads


@pytest.mark.parametrize("is_password", [True, None], ids=["password", "unknown"])
def test_windows_pointer_never_queries_a_secure_value(monkeypatch, is_password) -> None:
    reads = _windows(monkeypatch, is_password)

    element = eap._win_query_element_at_point(5, 5)

    assert element is not None
    assert _UIA_VALUE not in reads
    assert _CANARY not in PointerContext(available=True, element=element).render()


def test_windows_pointer_still_reads_a_plain_value(monkeypatch) -> None:
    _windows(monkeypatch, False)
    assert eap._win_query_element_at_point(5, 5).value == _CANARY


_MACOS_SECURE = pytest.mark.parametrize(
    ("subrole", "errors"),
    [
        ("AXSecureTextField", {}),
        ("AXSecureTextField", {"AXSubrole": _AX_CANNOT_COMPLETE}),
    ],
    ids=["password", "unknown"],
)


@_MACOS_SECURE
def test_macos_pointer_never_queries_a_secure_value(monkeypatch, subrole, errors) -> None:
    reads = _macos(monkeypatch, subrole=subrole, errors=errors)

    element = eap._ax_query_element_at_point(5, 5)

    assert element is not None
    assert "AXValue" not in reads
    assert _CANARY not in PointerContext(available=True, element=element).render()


@_MACOS_SECURE
def test_macos_tree_never_queries_a_secure_value(monkeypatch, subrole, errors) -> None:
    reads = _macos(monkeypatch, subrole=subrole, errors=errors)
    nodes: list[RawNode] = []

    _ax_flatten(object(), depth=0, max_depth=0, parent_index=-1, out=nodes)

    assert "AXValue" not in reads
    assert nodes[0].value == ""


def test_macos_readers_still_read_a_field_without_a_subrole(monkeypatch) -> None:
    _macos(monkeypatch, subrole=None, errors={})
    nodes: list[RawNode] = []

    _ax_flatten(object(), depth=0, max_depth=0, parent_index=-1, out=nodes)

    assert nodes[0].value == _CANARY
    assert eap._ax_query_element_at_point(5, 5).value == _CANARY
