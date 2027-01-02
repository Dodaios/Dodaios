"""The collectors of reachable surfaces, one at a time, on small real git repositories."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from dodaios.folio import reachable
from dodaios.folio.reachable import Surface, Tree, Unreadable
from dodaios.self_build.code import gitcmd
from tests.unit.self_build.code_sandbox import git


def commit(folder: Path, files: dict[str, str], message: str = "work") -> str:
    """Write ``files`` into a git repository at ``folder`` and commit; the revision."""
    if not (folder / ".git").exists():
        folder.mkdir(parents=True, exist_ok=True)
        git(folder, "init", "--initial-branch=main")
        git(folder, "config", "user.name", "Test Person")
        git(folder, "config", "user.email", "person@example.com")
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(folder, "add", "-A")
    git(folder, "commit", "-m", message)
    return git(folder, "rev-parse", "HEAD")


def tree_of(tmp_path: Path, files: dict[str, str]) -> Tree:
    return Tree(tmp_path / "repo", commit(tmp_path / "repo", files))


def texts(surfaces: list[Surface]) -> list[str]:
    return [surface.text for surface in surfaces]


def test_doc_headings_skip_code_blocks_and_files_that_are_not_about_use(tmp_path: Path) -> None:
    tree = tree_of(
        tmp_path,
        {
            "docs/guide.md": "## Share a board\n\n```sh\n# not a heading\n```\n\n# Guide\n",
            "docs/deep.md": "#### Too deep\n### Export as PDF ##\n",
            "CHANGELOG.md": "# 1.0\n",
            "docs/adr/0001-queue.md": "# Use a queue\n",
        },
    )
    found = reachable.doc_headings(tree)
    assert texts(found) == ["Guide", "Share a board", "Export as PDF"]
    assert {s.kind for s in found} == {"doc"} and found[0].path == "docs/guide.md"


def test_readme_commands_come_from_shell_blocks_and_prompts(tmp_path: Path) -> None:
    readme = (
        "# Tool\n\n```bash\n# install it\n$ tool init\ntool sync --all\n```\n\n"
        "```python\nprint('no command')\n```\n\n```\n$ tool status\nsome output\n```\n"
        "tool outside a block\n"
    )
    tree = tree_of(
        tmp_path,
        {
            "README.md": readme,
            "docs/other.md": "```sh\nhidden\n```\n",
            # a translation repeats the commands; each is listed once, at the first README
            "docs/README.fr.md": "```sh\ntool init\ntool traduire\n```\n",
        },
    )
    found = reachable.readme_commands(tree)
    assert [(s.path, s.text) for s in found][-1] == ("docs/README.fr.md", "tool traduire")
    assert texts(found)[:-1] == ["tool init", "tool sync --all", "tool status"]


def test_manifests_declare_commands_and_a_broken_one_declares_none(tmp_path: Path) -> None:
    tree = tree_of(
        tmp_path,
        {
            "package.json": '{"scripts": {"dev": "vite", "export": "node export.js"}}',
            "web/package.json": "{ not json",
            "pyproject.toml": '[project]\nname = "x"\n[project.scripts]\nxtool = "x.cli:main"\n',
            "Makefile": "OUT := dist\n.PHONY: release\nrelease: build\n\ttar c $(OUT)\nbuild:\n",
            "justfile": "deploy env:\n    echo {{env}}\n",
        },
    )
    assert texts(reachable.package_scripts(tree)) == ["npm run dev", "npm run export"]
    assert texts(reachable.python_scripts(tree)) == ["xtool"]
    assert sorted(texts(reachable.make_targets(tree))) == [
        "just deploy",
        "make build",
        "make release",
    ]


def test_a_long_make_line_is_read_in_time_that_grows_with_its_length() -> None:
    target = reachable._TARGET.match("deploy-all: build")
    assert target is not None and target[1] == "deploy-all"
    long_assignment = "a" * 50_000 + " := x"
    start = time.perf_counter()
    assert not reachable._TARGET.match(long_assignment)
    assert time.perf_counter() - start < 1.0


@pytest.mark.parametrize(
    ("path", "line", "expected"),
    [
        ("api.py", '@router.get("/boards")\ndef boards(): ...', "GET /boards"),
        ("app/urls.py", 'urlpatterns = [path("reports/", views.reports)]', "reports/"),
        ("server.ts", "app.post('/boards/:id/share', share)", "POST /boards/:id/share"),
        ("main.go", 'mux.HandleFunc("GET /boards", listBoards)', "GET /boards"),
        ("routes.rb", "  resources :boards", "boards"),
        ("Api.java", '@GetMapping("/boards")', "GET /boards"),
        ("Api.kt", '@RequestMapping(path = ["/boards"])', "/boards"),
        ("web.php", "Route::get('/boards', [BoardController::class, 'index']);", "GET /boards"),
        ("main.rs", '.route("/boards", get(list_boards))', "/boards"),
        ("handlers.rs", '#[post("/boards")]', "POST /boards"),
        ("Boards.cs", '[HttpDelete("boards/{id}")]', "DELETE boards/{id}"),
        ("Program.cs", 'app.MapGet("/boards", () => boards);', "GET /boards"),
    ],
)
def test_routes_are_found_by_one_simple_pattern_per_language(
    tmp_path: Path, path: str, line: str, expected: str
) -> None:
    tree = tree_of(tmp_path, {path: line + "\n", "notes.txt": "cache.get('/not-a-route')\n"})
    assert reachable.routes(tree) == [Surface("route", path, expected)]


@pytest.mark.parametrize(
    ("path", "line", "expected"),
    [
        ("cli.py", '@app.command("export")\ndef export(): ...', "export"),
        ("cli.py", 'sub.add_parser("import", help="x")', "import"),
        ("cmd/root.go", 'var c = &cobra.Command{\n\tUse:   "serve [flags]",\n}', "serve"),
        ("cli.rs", '#[command(name = "sync", about = "x")]', "sync"),
        ("cli.js", "program.command('publish <dir>')", "publish"),
        ("cli.rb", '  desc "deploy STAGE", "Deploy"', "deploy"),
        ("Send.php", "protected $signature = 'mail:send {user}';", "mail:send"),
        ("Tool.java", '@Command(name = "verify", description = "x")', "verify"),
    ],
)
def test_declared_commands_per_language(
    tmp_path: Path, path: str, line: str, expected: str
) -> None:
    tree = tree_of(tmp_path, {path: line + "\n"})
    assert reachable.declared_commands(tree) == [Surface("command", path, expected)]


def test_settings_are_the_top_level_names_of_settings_files(tmp_path: Path) -> None:
    tree = tree_of(
        tmp_path,
        {
            ".env.example": "# keys\nAPI_URL=http://x\nDEBUG=0\n",
            "config.yaml": "theme: dark\nsync:\n  every: 5\n",
            "settings.toml": 'title = "x"\n[backup]\nkeep = 3\n',
            "appsettings.json": '{\n  "Logging": {\n        "Level": "info"\n  }\n}\n',
            "src/data.yaml": "not_a_setting: 1\n",
        },
    )
    found = reachable.settings(tree)
    assert {(s.path, s.text) for s in found} == {
        (".env.example", "API_URL"),
        (".env.example", "DEBUG"),
        ("config.yaml", "theme"),
        ("config.yaml", "sync"),
        ("settings.toml", "title"),
        ("settings.toml", "backup"),
        ("settings.toml", "keep"),
        ("appsettings.json", "Logging"),
    }


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("config.yaml", True),
        ("appsettings.Development.json", True),
        ("config.local-dev.yaml", True),
        ("settings_prod.toml", True),
        ("Defaults.YML", True),
        ("application-dev.yaml", True),
        ("config--x.yaml", True),
        ("app.example.ini", True),
        ("config-.yaml", False),
        ("config..yaml", False),
        ("configs.yaml", False),
        ("my-config.yaml", False),
        ("config.yaml.bak", False),
        ("data.yaml", False),
    ],
)
def test_a_settings_file_is_known_by_its_name(name: str, expected: bool) -> None:
    assert bool(reachable._SETTINGS_FILE.search(name)) is expected


#: Forty characters that are each both a separator and a letter: the earlier pattern
#: took some ten to fifteen seconds on such a name and doubled with each further one.
#: The last name is long, to show the time grows with the length and no faster.
_HOSTILE_NAMES = (
    "config-" + "-" * 40 + "!",
    "appsettings" + "_-" * 20 + "!",
    "settings" + "-a." * 20_000 + "yaml!",
)


#: Short ids: pytest writes a test's id into ``PYTEST_CURRENT_TEST``, and Windows
#: refuses an environment variable longer than 32767 characters.
@pytest.mark.parametrize(
    "name", _HOSTILE_NAMES, ids=["dashes", "underscores-and-dashes", "sixty-thousand-characters"]
)
def test_a_hostile_file_name_is_read_at_once(name: str) -> None:
    start = time.perf_counter()
    assert not reachable._SETTINGS_FILE.search(name)
    assert time.perf_counter() - start < 1.0


def test_a_hostile_file_name_in_the_tree_does_not_hold_up_the_settings(
    tmp_path: Path,
) -> None:
    tree = tree_of(
        tmp_path,
        {_HOSTILE_NAMES[0]: "theme: dark\n", "config.local-dev.yaml": "theme: dark\n"},
    )
    start = time.perf_counter()
    found = reachable.settings(tree)
    assert time.perf_counter() - start < 5.0
    assert found == [Surface("setting", "config.local-dev.yaml", "theme")]


def test_pages_are_markup_files_under_a_pages_folder(tmp_path: Path) -> None:
    tree = tree_of(
        tmp_path,
        {
            "src/pages/boards/Detail.tsx": "export default 1\n",
            "src/pages/_app.tsx": "export default 1\n",
            "src/components/Button.tsx": "export default 1\n",
            "app/views/reports/index.html.erb": "<h1>x</h1>\n",
            "src/pages/helpers.ts": "export const x = 1\n",
        },
    )
    assert reachable.pages(tree) == [
        Surface("page", "app/views/reports/index.html.erb", "reports/index.html"),
        Surface("page", "src/pages/boards/Detail.tsx", "boards/Detail"),
    ]


def test_tests_and_dependencies_are_not_the_product(tmp_path: Path) -> None:
    tree = tree_of(
        tmp_path,
        {
            "tests/api.py": '@router.get("/fake")\n',
            "node_modules/x/README.md": "# Dependency\n",
            "src/api_test.go": 'mux.HandleFunc("/fake", f)\n',
            "src/api.go": 'mux.HandleFunc("/real", f)\n',
        },
    )
    assert reachable.collect(tree) == [Surface("route", "src/api.go", "/real")]
    assert tree.has("tests/api.py") and not tree.has("tests/gone.py")


def test_an_unknown_language_yields_a_shorter_list_never_an_error(tmp_path: Path) -> None:
    tree = tree_of(
        tmp_path,
        {
            "src/main.zig": 'pub fn main() void { serve("/boards"); }\n',
            "lib/board.ex": 'get "/boards", BoardController, :index\n',
            "README.md": "# Boards\n\n## Share a board\n",
        },
    )
    assert reachable.collect(tree) == [
        Surface("doc", "README.md", "Boards"),
        Surface("doc", "README.md", "Share a board"),
    ]
    only_code = Tree(tmp_path / "repo", commit(tmp_path / "repo", {"README.md": "\n"}))
    assert reachable.collect(only_code) == []


def test_a_revision_that_is_not_one_reads_as_an_empty_tree(tmp_path: Path) -> None:
    commit(tmp_path / "repo", {"README.md": "# Boards\n"})
    for rev in ("HEAD", ""):
        tree = Tree(tmp_path / "repo", rev)
        assert reachable.collect(tree) == [] and not tree.has("README.md")
    # A revision id git does not know is a tree it could not read, not an empty one.
    with pytest.raises(Unreadable, match="ls-tree"):
        Tree(tmp_path / "repo", "0" * 40).has("README.md")


def _failing(command: str, code: int) -> Any:
    real = gitcmd.git

    def git_call(args: list[str], cwd: Any, **kwargs: Any) -> gitcmd.Result:
        if command in args:
            return gitcmd.Result(code, "", f"git {command} did not finish within 60 s")
        return real(args, cwd, **kwargs)

    return git_call


@pytest.mark.parametrize("code", [124, 128, 127])
def test_a_git_failure_is_never_read_as_nothing_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    tree = tree_of(tmp_path, {"main.go": 'mux.HandleFunc("GET /boards", b)\n', "a.md": "# A\n"})
    monkeypatch.setattr(gitcmd, "git", _failing("grep", code))
    with pytest.raises(Unreadable, match="git grep"):
        reachable.collect(tree)
    with pytest.raises(Unreadable):
        reachable.declared_in(tree, ["main.go"])
    monkeypatch.setattr(gitcmd, "git", _failing("ls-tree", code))
    with pytest.raises(Unreadable, match="ls-tree"):
        Tree(tree.folder, tree.rev).has("main.go")
    monkeypatch.undo()
    # No match at all is an answer, and an empty one.
    assert reachable.routes(Tree(tree.folder, tree.rev).within(["a.md"])) == []


def test_a_manifest_nested_too_deep_declares_nothing_and_stops_nothing(tmp_path: Path) -> None:
    deep = 200_000
    tree = tree_of(
        tmp_path,
        {
            "package.json": "[" * deep + "]" * deep,
            "pyproject.toml": "x = " + "[" * deep + "]" * deep + "\n",
            "web/package.json": '{"scripts": {"dev": "vite"}}',
            "README.md": "# Boards\n",
        },
    )
    assert reachable.package_scripts(tree) == [
        Surface("command", "web/package.json", "npm run dev")
    ]
    assert reachable.python_scripts(tree) == []
    assert [s.text for s in reachable.collect(tree)] == ["npm run dev", "Boards"]


def test_the_shortlist_caps_each_kind_on_its_own() -> None:
    many = [Surface("doc", "a.md", str(n)) for n in range(reachable.KIND_LIMIT + 30)]
    kept = reachable.shortlist([*many, Surface("route", "a.py", "GET /x")])
    assert len(kept) == reachable.KIND_LIMIT + 1 and kept[-1].kind == "route"


def test_the_same_declaration_twice_is_one_surface(tmp_path: Path) -> None:
    route = 'mux.HandleFunc("GET /boards", listBoards)\n'
    tree = tree_of(tmp_path, {"main.go": route + "// again\n" + route})
    assert reachable.collect(tree) == [Surface("route", "main.go", "GET /boards")]


def test_a_view_reads_its_files_only_and_every_one_of_them(tmp_path: Path) -> None:
    """The whole tree reads :data:`reachable.FILES_READ` manifests at most, the
    shallowest first; a view on some files reads each of them, however deep."""
    count = reachable.FILES_READ + 5
    files = {
        f"packages/p{n:02d}/package.json": json.dumps({"scripts": {f"build-p{n:02d}": "x"}})
        for n in range(count)
    }
    files["packages/p00/main.go"] = 'mux.HandleFunc("GET /p00", h)\n'
    files["packages/p00/README.md"] = "# P00\n"
    tree = tree_of(tmp_path, files)
    last = f"packages/p{count - 1:02d}/package.json"
    whole = {s.key for s in reachable.collect(tree)}
    assert f"command|{last}|npm run build-p{count - 1:02d}" not in whole
    assert "route|packages/p00/main.go|GET /p00" in whole

    view = tree.within([last, "packages/p00/main.go"])
    assert view.paths == ["packages/p00/main.go", last]
    assert {s.key for s in reachable.collect(view)} == {
        f"command|{last}|npm run build-p{count - 1:02d}",
        "route|packages/p00/main.go|GET /p00",
    }
    every = reachable.declared_in(tree, [f"packages/p{n:02d}/package.json" for n in range(count)])
    assert len(every) == count
    assert reachable.declared_in(tree, ["packages/none/package.json"]) == frozenset()
