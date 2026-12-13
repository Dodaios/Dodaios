"""Mission workers receive read-only user standing instructions from the active memory vault."""

from __future__ import annotations

from pathlib import Path

from dodaios.memory.vault import runtime as vault_runtime
from dodaios.memory.vault.store import MemoryVault
from dodaios.missions.controller.worker_prompt import WORKER_CONTRACT, compose_worker_prompt


def test_compose_worker_prompt_injects_read_only_vault_preferences_without_private_facts(
    tmp_path: Path,
) -> None:
    vault = MemoryVault(tmp_path / "vault.db")
    vault_runtime.set_active(vault)
    try:
        vault.remember("Always include concise docstrings.", "procedural", pinned=True)
        vault.remember("Prefers tabular summaries.", "preference")
        priv = vault.remember("Prefers late-night personal calls.", "preference").memory
        assert priv is not None
        vault.set_scope(priv.id, "private")
        vault.remember("Lives in Hamburg.", "profile")

        prior = "PRIOR CRITIC FEEDBACK: tighten error handling."
        step = "Implement the parser."
        out = compose_worker_prompt(prior, step)

        assert "## How the user wants things done" in out
        assert "Always include concise docstrings." in out
        assert "Prefers tabular summaries." in out
        assert "late-night personal calls" not in out
        assert "Lives in Hamburg." not in out
        assert out.index(WORKER_CONTRACT) < out.index("## How the user wants things done")
        assert out.index("## How the user wants things done") < out.index(prior) < out.index(step)
    finally:
        vault_runtime.set_active(None)
