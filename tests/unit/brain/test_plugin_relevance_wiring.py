"""BrainManager._apply_plugin_relevance drops plugin tools irrelevant to the
turn while leaving native tools (and card-less plugins) untouched."""
from dodaios.brain.manager import BrainManager


class _T:
    def __init__(self, name):
        self.name = name


def test_apply_plugin_relevance_drops_irrelevant():
    # Only the Linear card matches the sprint keyword. Native tools remain available.
    mgr = BrainManager.__new__(BrainManager)
    tools = {
        "run-shell": _T("run-shell"),
        "linear/list_issues": _T("linear/list_issues"),
    }
    for i in range(20):
        tools[f"github/tool_{i}"] = _T(f"github/tool_{i}")
    out = mgr._apply_plugin_relevance("show the Linear backlog", tools)
    assert "run-shell" in out
    assert "linear/list_issues" in out
    assert not any(n.startswith("github/") for n in out)


def test_apply_plugin_relevance_keeps_all_when_no_plugins():
    mgr = BrainManager.__new__(BrainManager)
    tools = {"run-shell": _T("run-shell"), "screen-snapshot": _T("screen-snapshot")}
    out = mgr._apply_plugin_relevance("anything", tools)
    assert out == tools
