"""Folio: Dodaios looks after the person's coding projects on its own.

It reads the projects the person actively works on, proposes work (fixes,
missing tests, features, explorations with a hypothesis), starts a coding
agent in a worktree of the project, looks after that agent until the work is
done, checks the result and ends with a pull request or a merge. How far it
goes is the person's choice per project (docs/folio.md):

1. proposals wait for the person's approval (the default);
2. runs start by themselves and end at a pull request nobody merged;
3. runs end on the default branch.

It learns from its own work by counting (:mod:`.record`): a run the coding
agent declined is a result of its own, a source of proposals that keeps being
turned down rests, and so does a kind of work whose last six runs never merged
as built. Folio sets itself measurable goals (:mod:`.goals`), and what it starts
next by itself (:mod:`.choice`) is one start in five drawn by lot, else what an
open goal needs, else the kind of work it learns the most from.

Each project has a charter (:mod:`.charter`): who it is for, what it stands for
and its hard limits, drafted from the project's own files and in force only
once the person confirmed it.

Everything it knows lives in ``folio.db`` (:mod:`.store`).
"""

from __future__ import annotations

from .loop import Folio, current, install

__all__ = ["Folio", "current", "install"]
