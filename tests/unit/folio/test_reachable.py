"""The collectors of reachable surfaces, one at a time, on small real git repositories."""

from __future__ import annotations

import json
import re
import time
import tracemalloc
from fnmatch import fnmatchcase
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
            # a translation repeats the commands of the README it is made from
            "docs/README.fr.md": "```sh\ntool init\ntool traduire\n```\n",
            "docs/README.md": "```sh\ntool init\n```\n",
        },
    )
    found = reachable.readme_commands(tree)
    assert [(s.path, s.text) for s in found] == [
        ("README.md", "tool init"),
        ("README.md", "tool sync --all"),
        ("README.md", "tool status"),
        # of one folder, the README a translation is made from first
        ("docs/README.md", "tool init"),
        ("docs/README.fr.md", "tool init"),
        ("docs/README.fr.md", "tool traduire"),
    ]
    # Every README declares what it shows; a model is shown each command once, from the
    # first README that shows it, and it counts once toward the limit of its kind.
    offered = reachable.shortlist(found)
    assert [(s.path, s.text) for s in offered] == [
        ("README.md", "tool init"),
        ("README.md", "tool sync --all"),
        ("README.md", "tool status"),
        ("docs/README.fr.md", "tool traduire"),
    ]
    many = [Surface("command", f"part{n:03d}/README.md", "tool init") for n in range(200)]
    assert len(reachable.shortlist([*many, Surface("command", "Makefile", "make x")])) == 2


@pytest.mark.parametrize(
    ("files", "first"),
    [
        # the shallowest README first, a translation at the root before a README below it
        (["README.de.md", "ui/README.md"], "README.de.md"),
        # by depth, never by the case of a folder's name: "Docs/" sorts before "README.md"
        (["README.md", "Docs/README.md"], "README.md"),
        (["README.de.md", "Docs/README.md"], "README.de.md"),
        # of one folder the README a translation is made from, whatever case either is in
        (["README.DE.md", "readme.md"], "readme.md"),
        (["docs/README.fr.md", "docs/README.md"], "docs/README.md"),
    ],
)
def test_a_command_several_readmes_show_is_offered_from_the_shallowest_source(
    tmp_path: Path, files: list[str], first: str
) -> None:
    tree = tree_of(tmp_path, {path: "```sh\ntool x\n```\n" for path in files})
    offered = reachable.shortlist(reachable.readme_commands(tree))
    assert [(s.path, s.text) for s in offered] == [(first, "tool x")]


def test_only_readmes_share_a_command_and_only_a_command_is_shared(tmp_path: Path) -> None:
    """A script that two manifests declare, or that a README shows too, is each file's
    own and is offered from each; so is a heading a translation repeats."""
    readme = "# Notes\n\n## Sync\n\n```sh\nnpm run dev\n```\n"
    scripts = '{"scripts": {"dev": "vite"}}'
    tree = tree_of(
        tmp_path,
        {
            "README.md": readme,
            "README.de.md": readme,
            "package.json": scripts,
            "api/package.json": scripts,
            "web/package.json": scripts,
        },
    )
    offered = reachable.shortlist(reachable.collect(tree))
    assert [(s.kind, s.path, s.text) for s in offered] == [
        ("command", "README.md", "npm run dev"),
        ("command", "api/package.json", "npm run dev"),
        ("command", "package.json", "npm run dev"),
        ("command", "web/package.json", "npm run dev"),
        ("doc", "README.de.md", "Notes"),
        ("doc", "README.md", "Notes"),
        ("doc", "README.de.md", "Sync"),
        ("doc", "README.md", "Sync"),
    ]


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


#: One declaration per route pattern: ``(path, line, what it declares)``.
ROUTE_LINES = [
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
]
#: One declaration per sub-command pattern.
COMMAND_LINES = [
    ("cli.py", '@app.command("export")\ndef export(): ...', "export"),
    ("cli.py", 'sub.add_parser("import", help="x")', "import"),
    ("cmd/root.go", 'var c = &cobra.Command{\n\tUse:   "serve [flags]",\n}', "serve"),
    ("cli.rs", '#[command(name = "sync", about = "x")]', "sync"),
    # the name need not come first: an attribute often opens with what the command does
    ("main.rs", '#[command(about = "Send the boards on", name = "send")]', "send"),
    ("cli.js", "program.command('publish <dir>')", "publish"),
    ("cli.rb", '  desc "deploy STAGE", "Deploy"', "deploy"),
    ("Send.php", "protected $signature = 'mail:send {user}';", "mail:send"),
    ("Tool.java", '@Command(name = "verify", description = "x")', "verify"),
    ("Clean.kt", '@Command(description = ["Clean the cache"], name = "clean")', "clean"),
]


@pytest.mark.parametrize(("path", "line", "expected"), ROUTE_LINES)
def test_routes_are_found_by_one_simple_pattern_per_language(
    tmp_path: Path, path: str, line: str, expected: str
) -> None:
    tree = tree_of(tmp_path, {path: line + "\n", "notes.txt": "cache.get('/not-a-route')\n"})
    assert reachable.routes(tree) == [Surface("route", path, expected)]


@pytest.mark.parametrize(("path", "line", "expected"), COMMAND_LINES)
def test_declared_commands_per_language(
    tmp_path: Path, path: str, line: str, expected: str
) -> None:
    tree = tree_of(tmp_path, {path: line + "\n"})
    assert reachable.declared_commands(tree) == [Surface("command", path, expected)]


def test_a_ruby_command_is_a_desc_that_opens_its_line(tmp_path: Path) -> None:
    """A command-line program in Ruby names a command with ``desc`` at the start of a
    line. ``long_desc`` and a ``desc`` in a comment hold the same words and name none."""
    lines = [
        '  desc "export FILE", "Export the notes"',
        '  long_desc "Writes every note to FILE"',
        '  # desc "hidden", "An old command"',
    ]
    tree = tree_of(tmp_path, {"cli.rb": "\n".join(lines) + "\n"})
    assert reachable.declared_commands(tree) == [Surface("command", "cli.rb", "export")]


def test_a_ruby_route_is_a_verb_that_opens_its_line(tmp_path: Path) -> None:
    """A Rails route names its verb at the start of a line. A client call or a cache
    read in any Ruby file holds the same words after something else and is no route,
    nor is a route in a comment."""
    tree = tree_of(
        tmp_path,
        {
            "config/routes.rb": '  get "/boards", to: "boards#index"\n  # post "/old"\n',
            "lib/api_client.rb": '    response = client.get "/api/boards"\n'
            "    cache.get :boards\n"
            '    http.post "/api/share", body\n',
        },
    )
    assert reachable.routes(tree) == [Surface("route", "config/routes.rb", "GET /boards")]


def test_settings_are_the_top_level_names_of_settings_files(tmp_path: Path) -> None:
    tree = tree_of(
        tmp_path,
        {
            # prose starts with a letter too: only a name followed by "=" is a variable
            ".env.example": "# keys\nAPI_URL=http://x\nCopy this file to .env\nDEBUG=0\n",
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
    tree = tree_of(
        tmp_path,
        {
            "main.go": 'mux.HandleFunc("GET /boards", b)\n',
            "a.md": "# A\n",
            "README.md": "# A\n\n```sh\na serve\n```\n",
        },
    )
    monkeypatch.setattr(gitcmd, "git", _failing("grep", code))
    with pytest.raises(Unreadable, match="git grep"):
        reachable.collect(tree)
    with pytest.raises(Unreadable):
        reachable.declared_in(tree, ["main.go"])
    monkeypatch.setattr(gitcmd, "git", _failing("ls-tree", code))
    with pytest.raises(Unreadable, match="ls-tree"):
        Tree(tree.folder, tree.rev).has("main.go")
    # git sizes the README (cat-file --batch-check), then cannot read it (cat-file blob):
    # read as no commands, every claim on the README would go stale.
    monkeypatch.undo()
    monkeypatch.setattr(gitcmd, "git", _failing("blob", code))
    with pytest.raises(Unreadable, match="git cat-file README.md"):
        reachable.readme_commands(Tree(tree.folder, tree.rev))
    monkeypatch.undo()
    assert texts(reachable.readme_commands(Tree(tree.folder, tree.rev))) == ["a serve"]
    # No match at all is an answer, and an empty one.
    assert reachable.routes(Tree(tree.folder, tree.rev).within(["a.md"])) == []


#: A README and a guide (read whole and by git grep), a route, and a file no collector reads.
PARTIAL = {
    "README.md": "# Tool\n\n```sh\ntool export --all\n```\n",
    "docs/guide.md": "# Guide\n",
    "main.go": 'mux.HandleFunc("GET /boards", b)\n',
    "assets/logo.svg": "<svg/>\n",
}


def drop_object(tree: Tree, path: str) -> None:
    """Delete the blob of ``path`` from the store, as a partial clone lacks it until it
    is fetched, or a damaged store lost it."""
    oid = tree.oid(path)
    loose = Path(tree.folder) / ".git" / "objects" / oid[:2] / oid[2:]
    loose.chmod(0o644)  # git writes its objects read-only
    loose.unlink()


#: What git may print on standard error before an error, and go on: a warning.
GIT_WARNING = "warning: unable to access 'info/attributes': Permission denied\n"


def _warned_first(warning: str) -> Any:
    """``gitcmd.git`` whose ``git grep`` prints ``warning`` on standard error before
    anything else it prints there."""
    real = gitcmd.git

    def git_call(args: list[str], cwd: Any, **kwargs: Any) -> gitcmd.Result:
        result = real(args, cwd, **kwargs)
        if "grep" not in args:
            return result
        return gitcmd.Result(result.code, result.out, warning + result.err)

    return git_call


@pytest.mark.parametrize("warning", ["", GIT_WARNING])
def test_a_file_git_cannot_read_is_unreadable_only_when_a_collector_needs_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, warning: str
) -> None:
    """Read as "too large" or "no line matched", a README or a guide git could not read
    declared nothing, and every claim on it went stale. A blob no collector reads costs
    nothing. A warning is no failure, and an error after one is still an error."""
    monkeypatch.setattr(gitcmd, "git", _warned_first(warning))
    tree = tree_of(tmp_path, PARTIAL)
    everything = reachable.collect(tree)
    assert texts(everything) == ["tool export --all", "GET /boards", "Tool", "Guide"]
    drop_object(tree, "assets/logo.svg")
    assert reachable.collect(Tree(tree.folder, tree.rev)) == everything

    drop_object(tree, "docs/guide.md")  # git grep reads it, and goes on with the others
    lacking = Tree(tree.folder, tree.rev)
    with pytest.raises(Unreadable, match="git grep"):
        reachable.doc_headings(lacking)
    with pytest.raises(Unreadable, match="git grep"):
        reachable.declared_in(lacking, ["docs/guide.md"])
    assert texts(reachable.routes(lacking)) == ["GET /boards"]

    drop_object(tree, "README.md")  # read whole
    with pytest.raises(Unreadable, match="README.md"):
        reachable.readme_commands(Tree(tree.folder, tree.rev))


def damage_object(tree: Tree, path: str) -> None:
    """Flip the last two bytes of the loose blob of ``path``, its checksum: git still
    reads its header, and its size, and then fails to read its bytes."""
    oid = tree.oid(path)
    loose = Path(tree.folder) / ".git" / "objects" / oid[:2] / oid[2:]
    loose.chmod(0o644)  # git writes its objects read-only
    data = bytearray(loose.read_bytes())
    data[-2] ^= 0xFF
    data[-1] ^= 0xFF
    loose.write_bytes(bytes(data))


def test_a_damaged_readme_is_unreadable_never_a_readme_without_commands(
    tmp_path: Path,
) -> None:
    """Read whole after git sized it, a README git could not read showed no commands,
    and every claim on it went stale."""
    tree = tree_of(tmp_path, PARTIAL)
    assert texts(reachable.readme_commands(tree)) == ["tool export --all"]
    damage_object(tree, "README.md")
    with pytest.raises(Unreadable, match="README.md"):
        reachable.readme_commands(Tree(tree.folder, tree.rev))


def test_only_the_files_a_collector_reads_are_asked_for_their_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """git reads a blob to tell its size, and fetches one a partial clone lacks: the
    listing of the tree asks for no size, and a file no collector reads is never sized."""
    tree = tree_of(tmp_path, PARTIAL)
    asked: list[tuple[list[str], str]] = []
    real = gitcmd.git

    def watched(args: list[str], cwd: Any, **kwargs: Any) -> gitcmd.Result:
        asked.append((list(args), str(kwargs.get("stdin") or "")))
        return real(args, cwd, **kwargs)

    monkeypatch.setattr(gitcmd, "git", watched)
    assert texts(reachable.collect(Tree(tree.folder, tree.rev))) == [
        "tool export --all",
        "GET /boards",
        "Tool",
        "Guide",
    ]
    listings = [args for args, _ in asked if "ls-tree" in args]
    assert len(listings) == 1 and not {"-l", "--long"} & set(listings[0])
    sized = {oid for args, stdin in asked if "--batch-check" in args for oid in stdin.split()}
    assert sized == {tree.oid(path) for path in ("README.md", "docs/guide.md", "main.go")}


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


# ------------------------------------------------------------ what a hostile tree costs


#: Seconds a pattern may take on one line of 100 KB: a pattern reading each character
#: once takes milliseconds, one reading it again from every opening takes seconds.
_LINE_SECONDS = 0.25


def _slow_piece(pattern: re.Pattern[str], sample: str, *, anchored: bool) -> str | None:
    """The first piece of ``sample`` (a start of it) that, repeated into a line of 100 KB,
    took ``pattern`` longer than :data:`_LINE_SECONDS`; ``None`` when none did."""
    for cut in range(1, len(sample) + 1):
        piece = sample[:cut]
        for tail in ("", "x", '"'):
            line = piece * (100_000 // cut) + tail
            start = time.perf_counter()
            pattern.match(line) if anchored else pattern.search(line)
            if time.perf_counter() - start > _LINE_SECONDS:
                return piece + tail
    return None


def test_every_pattern_reads_a_long_line_in_time_that_grows_with_its_length() -> None:
    """A committed line can be as long as a file, and Python's patterns hold the
    interpreter while they run. Every pattern run on a line is tried on lines made of a
    piece of a real declaration repeated: the shape that makes a pattern reading a
    character twice take time growing with the square of the line (``#[command(``
    repeated took seconds at 100 KB, and minutes at 500 KB)."""
    for rule in reachable.RULES:
        lines = [
            first
            for path, line, _ in [*ROUTE_LINES, *COMMAND_LINES]
            if any(fnmatchcase(path, spec) for spec in rule.specs)
            for first in line.splitlines()
            if rule.exact.search(first)
        ]
        assert lines, f"no declaration to try {rule.exact.pattern} on"
        for line in lines:
            assert _slow_piece(rule.exact, line, anchored=False) is None, (rule.specs, line)
    for pattern, line in (
        (reachable._SETTING, "retention_days: 30"),
        (reachable._TARGET, "deploy-all: build"),
        (reachable._FENCE, "  ```sh"),
        (reachable._PROMPT, "$ tool init"),
    ):
        assert _slow_piece(pattern, line, anchored=True) is None, pattern.pattern


def test_git_finds_every_coarse_pattern_in_time_that_grows_with_the_line(
    tmp_path: Path,
) -> None:
    """git's own matcher took time growing with the square of a line on coarse patterns
    such as ``#\\[command\\(.*name`` or ``^[[:space:]]*`` before a fence (two seconds for one
    line of 100 KB, past git's minute at half a megabyte, and the map rested for good).
    Each coarse pattern is given lines made of the start of a declaration repeated: one
    or two characters, or up to an opening bracket."""
    cases = [
        (rule.coarse, first)
        for rule in reachable.RULES
        for path, line, _ in [*ROUTE_LINES, *COMMAND_LINES]
        if any(fnmatchcase(path, spec) for spec in rule.specs)
        for first in line.splitlines()
        if rule.exact.search(first)
    ]
    cases += [
        (reachable.DOC_COARSE, "## Share a board"),
        (reachable.DOC_COARSE, "   ```sh"),
        (reachable.MAKE_COARSE, "deploy-all: build"),
        (reachable.ENV_COARSE, "API_URL=http://x"),
        (reachable.SETTING_COARSE, "retention_days: 30"),
        (reachable.SETTING_COARSE, '  "Logging": {'),
        (reachable.SETTING_COARSE, "[backup]"),
    ]
    size = 250_000
    files: dict[str, str] = {}
    for n, (_, sample) in enumerate(cases):
        cuts = {1, 2, *(i + 1 for i, char in enumerate(sample) if char in "([")}
        for cut in sorted(cuts):
            files[f"c{n:02d}/p{cut:02d}.txt"] = sample[:cut] * (size // cut) + "\n"
    tree = tree_of(tmp_path, files)
    for name in files:
        coarse = cases[int(name[1:3])][0]
        start = time.perf_counter()
        tree._git_grep("-c", coarse, [name], True)
        # linear: some 20 ms; the patterns this replaced took 3 to 30 s on such a line
        assert time.perf_counter() - start < 1.0, (coarse, name)


#: A POSIX bracket expression: ``[[:space:]]``, ``[^ #]``, ``["'`]``.
_BRACKET = re.compile(r"\[\^?\]?(?:\[:[a-z]+:\]|[^\]])*\]")
#: What repeats the piece before it without bound.
_UNBOUNDED = re.compile(r"[*+]|\{\d*,\}")
_BOUNDED = re.compile(r"\?|\{\d+(?:,\d+)?\}")


def _skip(pattern: str, at: int) -> int:
    """Where the piece of ``pattern`` that starts at ``at`` ends."""
    if pattern[at] == "\\":
        return at + 2
    if pattern[at] == "[":
        found = _BRACKET.match(pattern, at)
        assert found, pattern
        return found.end()
    if pattern[at] == "(":
        end = at + 1
        while end < len(pattern) and pattern[end] != ")":
            end = _skip(pattern, end)
        assert end < len(pattern), pattern
        return end + 1
    return at + 1


def _alternatives(pattern: str) -> list[str]:
    parts: list[str] = []
    start = at = 0
    while at < len(pattern):
        if pattern[at] == "|":
            parts.append(pattern[start:at])
            start = at + 1
            at += 1
        else:
            at = _skip(pattern, at)
    return [*parts, pattern[start:]]


def _repeats_before_a_literal(pattern: str) -> bool:
    """Whether an alternative of ``pattern`` repeats something without bound before
    its first literal character, as ``^[[:space:]]*``` `` does."""
    for alternative in _alternatives(pattern):
        text, at = alternative.removeprefix("^"), 0
        while at < len(text):
            end = _skip(text, at)
            if _UNBOUNDED.match(text, end):
                return True
            if text[at] == "(":
                if _repeats_before_a_literal(text[at + 1 : end - 1]):
                    return True
                break  # every alternative of the group starts with a literal
            if text[at] != "[":
                break  # a literal
            bounded = _BOUNDED.match(text, end)
            at = bounded.end() if bounded else end
    return False


def test_what_git_looks_for_repeats_nothing_before_its_first_literal() -> None:
    """Whether a coarse pattern costs git time growing with the square of a line depends
    on the git build: git 2.43 took seconds on ``^[[:space:]]*``` `` before a fence, a
    later one reads it in linear time. The rule holds whatever git runs: every coarse
    pattern starts with a literal, or with one character class repeated a bounded
    number of times at most."""
    coarse = [rule.coarse for rule in reachable.RULES]
    coarse += [
        reachable.DOC_COARSE,
        reachable.MAKE_COARSE,
        reachable.ENV_COARSE,
        reachable.SETTING_COARSE,
    ]
    assert [pattern for pattern in coarse if _repeats_before_a_literal(pattern)] == []
    for shape in ("^(#{1,3} +[^ #]|[[:space:]]*```)", "[[:space:]]+desc", "(x|[a-z]*y)", ".*b"):
        assert _repeats_before_a_literal(shape), shape
    for shape in (r"(\(|y)[[:space:]]*z", "[[:space:]]{0,4}x", "@[a-z]+x", "#{1,3} +y"):
        assert not _repeats_before_a_literal(shape), shape


def test_a_line_of_many_openings_holds_up_nothing(tmp_path: Path) -> None:
    tree = tree_of(
        tmp_path,
        {
            "src/cli.rs": "#[command(" * 10_000 + "name=x\n" + '#[command(name = "sync")]\n',
            "src/Tool.java": "@Command(" * 11_000 + "\n" + '@Command(name = "verify")\n',
        },
    )
    start = time.perf_counter()
    found = reachable.declared_commands(tree)
    assert time.perf_counter() - start < 3.0  # it took 12 s, in git and in Python
    assert texts(found) == ["sync", "verify"]


def test_a_file_too_large_to_read_declares_nothing_and_costs_nothing(tmp_path: Path) -> None:
    """A file larger than :data:`reachable.FILE_BYTES` is not read: a megabyte of
    headings once took a hundred times its size in memory, at every start. It is still
    a file of the tree."""
    tree = tree_of(
        tmp_path,
        {
            "notes.md": "# a\n" * (reachable.FILE_BYTES // 4 + 1_000),
            # one heading git counts, in a file too large to read
            "big.md": "# Big\n" + "plain text line\n" * (reachable.FILE_BYTES // 16 + 1),
            "guide.md": "# Guide\n",
            "package.json": json.dumps(
                {"scripts": {"big": "x"}, "pad": "x" * reachable.FILE_BYTES}
            ),
            "web/package.json": '{"scripts": {"dev": "vite"}}',
            "web/README.md": "```sh\ntool run\n```\n\0",  # binary: read by nobody
        },
    )
    tracemalloc.start()
    try:
        found = reachable.collect(tree)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert texts(found) == ["npm run dev", "Guide"]
    assert peak < 4 * 1024 * 1024, peak
    assert tree.has("notes.md") and not tree.readable("notes.md") and tree.readable("guide.md")
    assert not tree.readable("big.md")
    assert reachable.declared_in(tree, ["notes.md", "package.json"]) == frozenset()


def test_a_readme_is_binary_as_git_grep_tells_one(tmp_path: Path) -> None:
    """``git grep -I`` calls a file binary by a NUL in its first 8,000 bytes, and reads
    its headings otherwise. A README read whole for its commands is told so too: with a
    NUL past that, the commands and the heading of one file are both there."""
    shown = "# Tool\n\n```sh\n$ tool sync\n```\n"
    pad = "x" * reachable._BINARY_PROBE
    tree = tree_of(
        tmp_path,
        {
            "README.md": shown + pad + "\0\n",
            "docs/README.md": shown.replace("Tool", "Docs") + "\0" + pad + "\n",
        },
    )
    assert [(s.kind, s.path, s.text) for s in reachable.collect(tree)] == [
        ("command", "README.md", "tool sync"),
        ("doc", "README.md", "Tool"),
    ]


def test_a_file_in_which_too_many_lines_match_declares_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reachable, "FILE_LINES", 5)
    tree = tree_of(
        tmp_path,
        {
            "index.md": "".join(f"## Part {n}\n" for n in range(6)),
            "guide.md": "".join(f"## Step {n}\n" for n in range(5)),
        },
    )
    steps = [f"Step {n}" for n in range(5)]
    assert texts(reachable.doc_headings(tree)) == steps
    # read on its own, as a revision is checked, the file declares nothing either
    assert reachable.declared_in(tree, ["index.md", "guide.md"]) == {
        f"doc|guide.md|{step}" for step in steps
    }


def test_the_whole_tree_keeps_its_shallowest_lines_and_a_view_is_never_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reachable, "TREE_LINES", 4)
    files = {"a/b/deep.md": "# Deep\n# Deeper\n", "top.md": "# Top\n# Two\n", "a/mid.md": "# Mid\n"}
    tree = tree_of(tmp_path, files)
    assert {s.path for s in reachable.doc_headings(tree)} == {"top.md", "a/mid.md"}
    view = reachable.doc_headings(tree.within(files))
    assert sorted(texts(view)) == ["Deep", "Deeper", "Mid", "Top", "Two"]
    with pytest.raises(ValueError, match="at most"):
        tree.within(f"f{n}.md" for n in range(reachable.FILES_READ + 1))


def test_the_whole_tree_keeps_its_shallowest_bytes_and_holds_no_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line can be as long as a file that is read: lines alone bound nothing. A
    thousand one-line files of half a megabyte each, packed into a few kilobytes of
    git, held one and a half gigabytes for one survey."""
    cap = 1024 * 1024
    monkeypatch.setattr(reachable, "TREE_BYTES", cap)
    files = {f"{'d/' * n}page{n}.md": f"# Page {n} " + "a" * 300 * 1024 + "\n" for n in range(8)}
    tree = tree_of(tmp_path, files)
    tracemalloc.start()
    try:
        found = reachable.doc_headings(tree)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert {s.path for s in found} == {"page0.md", "d/page1.md", "d/d/page2.md"}
    assert peak < 4 * cap, peak  # the eight files are 2.4 MB
    # A view is never cut: what it reads is bounded by its FILES_READ files.
    assert len(reachable.doc_headings(tree.within(files))) == len(files)
    # Each line costs what git prints before it as well: three files fit, not their lines.
    three = sum(len(files[s.path].encode()) for s in found)
    monkeypatch.setattr(reachable, "TREE_BYTES", three + 100)
    assert {s.path for s in reachable.doc_headings(Tree(tree.folder, tree.rev))} == {
        "page0.md",
        "d/page1.md",
    }


def _bytes_tree(tmp_path: Path, files: dict[str, str]) -> Tree:
    """A tree of ``files`` written byte for byte, so a size is the same on every system."""
    folder = tmp_path / "repo"
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text.encode())
    return Tree(folder, commit(folder, {}))


def _padded(text: str, size: int) -> str:
    """``text`` and a line of padding, ``size`` bytes in all."""
    return text + "x" * (size - len(text) - 1) + "\n"


def test_a_file_of_512_kib_is_read_and_one_of_a_byte_more_is_not(tmp_path: Path) -> None:
    """The cap on a file holds at its number: 524,288 bytes are read, for the commands a
    README shows and for its headings, and 524,289 are not."""
    tree = _bytes_tree(
        tmp_path,
        {
            "README.md": _padded("# Tool\n\n```sh\ntool sync\n```\n", 524_288),
            "docs/README.md": _padded("# Docs\n\n```sh\ntool push\n```\n", 524_289),
        },
    )
    assert tree.readable("README.md") and not tree.readable("docs/README.md")
    assert texts(reachable.readme_commands(tree)) == ["tool sync"]
    assert texts(reachable.doc_headings(tree)) == ["Tool"]


def test_the_whole_tree_keeps_20000_lines_and_not_one_more(tmp_path: Path) -> None:
    """The caps on lines hold at their numbers: five files of 4,000 headings each, the
    most a file may hold, are read whole; a file of 4,001 is not read, and one more
    heading in a deeper file is past the 20,000 of the whole tree."""
    files = {f"{name}.md": "".join(f"# {name} {n}\n" for n in range(4_000)) for name in "abcde"}
    files["0.md"] = "".join(f"# zero {n}\n" for n in range(4_001))  # the shallowest, first
    tree = _bytes_tree(tmp_path, {**files, "z/deep.md": "# Deep\n"})
    found = reachable.doc_headings(tree)
    assert len(found) == 20_000 and {s.path for s in found} == set(files) - {"0.md"}


def test_the_whole_tree_keeps_16_mib_and_not_a_byte_more(tmp_path: Path) -> None:
    """The cap on the bytes of the whole tree holds at its number: 32 files of one
    heading each, 524,226 bytes and a row of 62 that git prints before the heading (40 of
    the revision, 6 of the path, 16 more), are 16,777,216 bytes and read whole. One byte
    more and the last of them is not read."""
    for name, last in (("exact", 524_226), ("over", 524_227)):
        files = {f"p{n:02}.md": _padded(f"# P{n:02}\n", 524_226) for n in range(31)}
        files["p31.md"] = _padded("# P31\n", last)
        tree = _bytes_tree(tmp_path / name, files)
        assert len(tree.rev) == 40
        read = {s.path for s in reachable.doc_headings(tree)}
        assert read == (set(files) if name == "exact" else set(files) - {"p31.md"}), name


def test_a_readme_with_a_nul_in_its_first_8000_bytes_is_binary(tmp_path: Path) -> None:
    """As ``git grep -I`` tells a binary file, to the byte: a NUL at byte 8,000 (the
    first counted as byte 1) makes a README binary, one at byte 8,001 does not."""
    shown = "# Tool\n\n```sh\ntool sync\n```\n"
    tree = _bytes_tree(
        tmp_path,
        {
            "README.md": _padded(shown, 7_999) + "\0\n",
            "docs/README.md": _padded(shown.replace("Tool", "Docs"), 8_000) + "\0\n",
        },
    )
    assert [(s.kind, s.path, s.text) for s in reachable.collect(tree)] == [
        ("command", "docs/README.md", "tool sync"),
        ("doc", "docs/README.md", "Docs"),
    ]


def test_many_files_are_read_in_several_calls_and_come_back_in_path_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = tree_of(
        tmp_path,
        {f"d{n}/sub/routes.go": f'mux.HandleFunc("GET /r{n}", h)\n' for n in (3, 1, 4, 0, 2)},
    )
    whole = reachable.routes(tree)
    assert texts(whole) == [f"GET /r{n}" for n in range(5)]
    calls: list[list[str]] = []
    real = gitcmd.git

    def counted(args: list[str], cwd: Any, **kwargs: Any) -> gitcmd.Result:
        calls.append(list(args))
        return real(args, cwd, **kwargs)

    monkeypatch.setattr(reachable, "_ARGS_CHARS", 10)  # one path per call
    monkeypatch.setattr(gitcmd, "git", counted)
    assert reachable.routes(Tree(tree.folder, tree.rev)) == whole
    assert sum("-n" in args for args in calls) == 5


def test_a_collector_reads_the_shallowest_files_of_a_name_and_no_more(tmp_path: Path) -> None:
    count = reachable.FILES_READ + 5
    files = {f"services/s{n:02d}/config.yaml": f"key_{n:02d}: 1\n" for n in range(count)}
    files["config.yaml"] = "top: 1\n"
    found = reachable.settings(tree_of(tmp_path, files))
    assert len({s.path for s in found}) == reachable.FILES_READ
    assert texts(found) == ["top", *(f"key_{n:02d}" for n in range(reachable.FILES_READ - 1))]
