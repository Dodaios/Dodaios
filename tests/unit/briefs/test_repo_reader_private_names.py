"""The brief writer's tools treat a plainly private file name as private."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dodaios.agentic_ide import file_index, prompt_composer
from dodaios.briefs.repo_reader import RepoReader
from dodaios.core.protocols import BrainDelta

PRIVATE = (
    "settings.local.json", "private_key.json", "privatekey.txt", "vault.yml", "wallet.json",
    "dbpassword.txt", "clientsecret.json", "authtoken.json", "serviceaccount.json",
    "keystore.json", "kubeconfig.yaml", "htpasswd.txt", "passwd.txt", "env.txt",
    "recovery_codes.txt",
)


@pytest.mark.parametrize("name", PRIVATE)
def test_private_name_is_neither_read_searched_nor_listed(tmp_path, name):
    (tmp_path / name).write_text("value CANARYVALUE\n", encoding="utf-8")
    (tmp_path / "client.py").write_text("def upload(): pass  # canaryvalue\n", encoding="utf-8")
    reader = RepoReader(tmp_path)
    assert "unavailable" in reader.execute("read_file", {"path": name})
    assert name not in reader.execute("search_code", {"query": "canaryvalue"})
    assert name not in reader.execute("find_files", {"pattern": "*"})
    # Ordinary source stays readable.
    assert "def upload" in reader.execute("read_file", {"path": "client.py"})


async def test_prompt_writer_gets_no_excerpt_of_a_private_file(tmp_path, monkeypatch):
    """The default pane path uses the same filter, without the research opt-in."""
    # A busy machine must not end the attempt before the writer is asked.
    monkeypatch.setattr(prompt_composer, "FAST_BUDGET_S", prompt_composer.COMPOSE_TIMEOUT_S)
    (tmp_path / "vault.yml").write_text("vault pass phrase CANARYVALUE\n", encoding="utf-8")
    (tmp_path / "client.py").write_text("def upload(): pass\n", encoding="utf-8")
    file_index.build_index_now(str(tmp_path))
    seen = []

    class Writer:
        async def complete(self, request):
            seen.append(request)
            yield BrainDelta(content="Fix the reader.")

    order = "Fix the vault file so that the database password is read correctly"
    session = SimpleNamespace(folder=str(tmp_path), profile=None, terminals=[], id="s")
    await prompt_composer.compose(
        order, session=session, terminal_name="Nova", instruction=order, brain=Writer(),
        on_progress=lambda _notice: None,
    )
    assert seen
    assert all("CANARYVALUE" not in str(request.messages) for request in seen)
