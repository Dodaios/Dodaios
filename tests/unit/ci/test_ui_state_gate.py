"""The UI-state ratchet finds window-only state wherever it is kept, and says how to fix it."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "ci"))
import _ratchet  # noqa: E402
import check_ui_state as gate  # noqa: E402

_CONTRACT = """export interface UiOpenContract {
  page?: "chats" | "memory" | null;
}

export interface UiLayoutContract {
  sidebar?: "hidden" | "shown" | null;
  side_panel?: "changes" | "closed" | null;
}
"""


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A small frontend in which everything is reachable or explained."""
    src = tmp_path / gate.FRONTEND
    files = {
        "schema/generated.ts": _CONTRACT,
        "components/agentic/ideHotkeys.ts": (
            'export type IdeHotkeyAction =\n  | { kind: "close-pane" };\n\n'
            'const other = { kind: "not-an-action" };\n'
        ),
        "components/command/GlobalCommandPalette.tsx": 'const a = { id: "action:open-memory" };\n',
        "store/ideSidePanel.ts": (
            'export const SIDE_PANEL_TAB_IDS: readonly string[] = ["changes"];\n'
        ),
        "store/navSidebar.ts": 'export const KEY = "jarvis.sidebar.collapsed.v1";\n',
    }
    for name, text in files.items():
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text(text, encoding="utf-8")
    ci = tmp_path / "ci"
    ci.mkdir()
    (ci / gate.MAPPING).write_text(
        json.dumps(
            {
                "_comment": "x",
                "storage": {"jarvis.sidebar.collapsed.v1": "command: sidebar"},
                "ide-key": {"close-pane": "route: DELETE /api/panes/{id}"},
                "palette": {"open-memory": "command: page"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(_ratchet, "REPO", tmp_path)
    monkeypatch.setattr(_ratchet, "CI_DIR", ci)
    assert gate.scan() == {}
    return src


def _write(src: Path, name: str, text: str) -> None:
    (src / name).parent.mkdir(parents=True, exist_ok=True)
    (src / name).write_text(text, encoding="utf-8")


def test_new_state_kept_in_the_window_is_named_with_its_file(tree: Path) -> None:
    _write(tree, "store/new.ts", 'const KEY = "jarvis.new.thing.v1";\n')
    # Without the prefix, a key is found where it is stored.
    _write(
        tree,
        "store/plain.ts",
        'const PLACE = "plain.place";\nlocalStorage.setItem(PLACE, "1");\n'
        "window.localStorage.setItem(`by.id:${id}`, x);\n"
        'const PREFIX = "by-name:";\nlocalStorage.setItem(`${PREFIX}${name}`, x);\n'
        'export const order = storedValue<string[]>("rail.order", parse);\n',
    )
    assert sorted(key.removeprefix(f"{gate.FRONTEND}/") for key in gate.scan()) == [
        "store/new.ts::storage:jarvis.new.thing.v1",
        "store/plain.ts::storage:by-name:",
        "store/plain.ts::storage:by.id:",
        "store/plain.ts::storage:plain.place",
        "store/plain.ts::storage:rail.order",
    ]


def test_a_comment_a_parameter_and_a_test_are_not_state(tree: Path) -> None:
    _write(
        tree,
        "lib/stored.ts",
        "// next to `jarvis.old.key` in localStorage\n"
        "function write(key: string) { localStorage.setItem(key, value); }\n"
        'const label = t("dialog.title");\n',
    )
    _write(tree, "lib/stored.test.ts", 'localStorage.setItem("jarvis.only.a.test", "1");\n')
    assert gate.scan() == {}


def test_a_new_key_action_palette_entry_and_tab_are_found(tree: Path) -> None:
    _write(
        tree,
        "components/agentic/ideHotkeys.ts",
        'export type IdeHotkeyAction =\n  | { kind: "close-pane" }\n  | { kind: "zoom-pane" };\n\n',
    )
    _write(
        tree,
        "components/command/GlobalCommandPalette.tsx",
        'const a = [{ id: "action:open-memory" }, { id: "action:tidy-up" }];\n',
    )
    _write(
        tree,
        "store/ideSidePanel.ts",
        'export const SIDE_PANEL_TAB_IDS: readonly string[] = ["changes", "notes"];\n',
    )
    assert {key.split("::")[1] for key in gate.scan()} == {
        "ide-key:zoom-pane",
        "palette:tidy-up",
        "side-panel-tab:notes",
    }


@pytest.mark.parametrize("how", ["command: sidebra", "cosmetic", "local: ", "somewhere: x"])
def test_an_entry_that_names_no_real_way_stops_the_gate(tree: Path, how: str) -> None:
    path = _ratchet.CI_DIR / gate.MAPPING
    entries = json.loads(path.read_text(encoding="utf-8"))
    entries["storage"]["jarvis.sidebar.collapsed.v1"] = how
    path.write_text(json.dumps(entries), encoding="utf-8")
    assert gate.main([]) == 2


def test_a_moved_list_stops_the_gate_instead_of_passing_it(tree: Path) -> None:
    _write(tree, "components/agentic/ideHotkeys.ts", "export {};\n")
    assert gate.main([]) == 2


def test_the_failure_says_what_to_do(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tree, "store/old.ts", 'const KEY = "jarvis.old.thing";\n')
    assert gate.main(["--update"]) == 0
    assert gate.main([]) == 0
    _write(tree, "store/new.ts", 'const KEY = "jarvis.new.thing.v1";\n')
    assert gate.main([]) == 1
    out = capsys.readouterr().out
    assert "store/new.ts::storage:jarvis.new.thing.v1" in out
    assert "ui_command_routes.py" in out and gate.MAPPING in out
