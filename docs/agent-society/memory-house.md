# Notebooks: the memory files of the assistant and its agents

Code: `dodaios/society/memory_books.py` (the files), `dodaios/society/memory.py` (the
service over them), `dodaios/society/notebook.py` (one entry). The name of this page comes
from a building on the 3D island, which left the product with the named agents.

The assistant's main memory is the vault ([ADR-0044](../adr/0044-personal-memory-vault.md)).
The notebooks are written only while no vault runs, and what they hold is still added to
the prompt; [Dodaios' self-learning loop](../dodaios-learning.md) says when. An agent
created over the [Agent MCP server](../agent-mcp.md) keeps its memory in notebooks alone.

## Files

Everything lies under `society/<agent-id>/` in the configured vault folder. The assistant's
id is `jarvis`.

| File | Holds | Prompt budget | Hard limit |
| --- | --- | --- | --- |
| `USER.md` | facts and preferences about the person | 4,000 characters | 8,000 |
| `MEMORY.md` | project knowledge, environment facts, working methods | 8,000 characters | 16,000 |
| `YYYY-MM-DD-<slug>.md` | a dated work note | on request only | none |

Past the hard limit an agent or its review has to replace or remove an entry before it adds
one. A request the person made in their own words is never refused.

An old `memory.md` is split into the two files once, after a backup. Writes are locked
across processes and journaled, so an interrupted write is completed at the next start. An
agent id that would leave its folder, and a linked folder, are refused.

## Rules

- An agent reads and writes its own folder only. `society_memory_recall` searches the
  agent's own notes, `society_wiki_note` writes them.
- `society/shared/` is written by the promote action alone, which the person confirms.
  Agents do not read it by themselves.
- Text that looks like a credential is refused.
- Every write leaves a `DIGEST` entry with `kind: memory` on the board, which the chat
  shows as a line.

Tests: `tests/unit/society/test_memory.py`, `tests/unit/society/test_memory_books_reads.py`.
