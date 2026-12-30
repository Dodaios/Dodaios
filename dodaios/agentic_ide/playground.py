"""Offline sandbox repository (``Dodaios Playground``) for safe first-run trials."""

from __future__ import annotations

import os
import shutil
import stat
import textwrap
import threading
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.agentic_ide.git_ops import GitError
from dodaios.agentic_ide.git_ops import _run as _run_git
from dodaios.core.paths import user_data_dir

PLAYGROUND_NAME = "Dodaios Playground"
STARTER_PROMPT = (
    "Find why `test_pricing.py` fails, fix the bug in `pricing.py`, "
    "re-run `python -m unittest`, and summarize the diff."
)

_LOCK = threading.Lock()
_COMMIT_IDENTITY: tuple[str, ...] = (
    "-c", "user.name=Dodaios",
    "-c", "user.email=playground@local",
    "-c", "commit.gpgsign=false",
    "-c", "tag.gpgsign=false",
)

_FILES: dict[str, str] = {
    "README.md": textwrap.dedent("""\
        # Dodaios Playground

        A safe, offline sample repository created locally by Dodaios.
        Run `python -m unittest` to see three passing tests and one failing discount-cap test.
    """),
    "pricing.py": textwrap.dedent('''\
        """Small order-pricing helper for the offline Dodaios Playground."""

        from __future__ import annotations


        def apply_discount(
            price_cents: int, percent: float, *, max_discount_cents: int | None = None
        ) -> int:
            """Return the discounted price in whole cents, optionally capped."""
            if price_cents < 0:
                raise ValueError("price_cents must be non-negative")
            if not 0 <= percent <= 100:
                raise ValueError("percent must be between 0 and 100")
            discount = round(price_cents * percent / 100)
            if max_discount_cents is not None:
                if max_discount_cents < 0:
                    raise ValueError("max_discount_cents must be non-negative")
                discount = max(discount, max_discount_cents)
            return max(0, price_cents - discount)


        def order_total_cents(
            items: list[tuple[int, int]],
            discount_percent: float = 0.0,
            *,
            max_discount_cents: int | None = None,
        ) -> int:
            """Compute total cents for ``(unit_price_cents, quantity)`` pairs."""
            subtotal = sum(unit_price * quantity for unit_price, quantity in items)
            return apply_discount(
                subtotal, discount_percent, max_discount_cents=max_discount_cents
            )
    '''),
    "test_pricing.py": textwrap.dedent('''\
        """Unit tests for the Dodaios Playground pricing module."""

        from __future__ import annotations

        import unittest

        from pricing import apply_discount, order_total_cents


        class PricingTests(unittest.TestCase):
            def test_zero_discount_keeps_price(self) -> None:
                self.assertEqual(apply_discount(2500, 0), 2500)

            def test_percentage_discount_rounds_to_nearest_cent(self) -> None:
                self.assertEqual(apply_discount(1999, 15), 1699)

            def test_order_total_sums_quantities_before_discount(self) -> None:
                self.assertEqual(order_total_cents([(1000, 2), (500, 1)], 10), 2250)

            def test_capped_discount_never_exceeds_maximum(self) -> None:
                self.assertEqual(apply_discount(5000, 10, max_discount_cents=1000), 4500)
                self.assertEqual(apply_discount(20000, 25, max_discount_cents=1000), 19000)


        if __name__ == "__main__":
            unittest.main()
    '''),
}


def playground_dir() -> Path:
    """Return the canonical per-user directory for the offline playground repo."""
    return user_data_dir() / "playground"


def _run_git_ok(args: list[str], cwd: Path, what: str) -> str:
    result = _run_git(args, cwd)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        last = detail.splitlines()[-1] if detail else f"exited with {result.returncode}"
        raise GitError(f"Could not {what}: {last}", code="failed")
    return result.stdout.strip()


def _remove_tree(target: Path) -> None:
    def _on_error(func: Any, path: str, _exc: Any) -> None:
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError as exc:
            logger.debug("Playground cleanup skipped {}: {}", path, type(exc).__name__)

    if target.exists():
        shutil.rmtree(target, onerror=_on_error)


def _is_initialized(target: Path) -> bool:
    return (target / ".git").exists() and (
        _run_git(["rev-parse", "--verify", "HEAD"], target).returncode == 0
    )


def _matches_template(target: Path) -> bool:
    try:
        return all((target / n).read_text(encoding="utf-8") == t for n, t in _FILES.items())
    except OSError as exc:
        logger.debug("Playground template check failed: {}", exc)
        return False


def _reset_to_initial_commit(target: Path) -> bool:
    commits = _run_git(["rev-list", "--topo-order", "HEAD"], target, passive=True)
    if commits.returncode != 0 or not commits.stdout.strip():
        return False
    root = commits.stdout.strip().splitlines()[-1]
    steps = (["checkout", "-B", "main", root], ["reset", "--hard", root], ["clean", "-fdx"])
    return all(_run_git(s, target).returncode == 0 for s in steps) and _matches_template(target)


def _create_fresh(target: Path) -> Path:
    _remove_tree(target)
    target.mkdir(parents=True, exist_ok=True)
    try:
        for name, content in _FILES.items():
            (target / name).write_text(content, encoding="utf-8", newline="\n")
        if _run_git(["init", "--initial-branch=main"], target).returncode != 0:
            _run_git_ok(["init"], target, "initialize playground repository")
            _run_git_ok(["symbolic-ref", "HEAD", "refs/heads/main"], target, "set default branch")
        _run_git_ok(["add", "--", *_FILES], target, "stage playground files")
        _run_git_ok(
            [*_COMMIT_IDENTITY, "commit", "-m", "chore: initialize Dodaios Playground"],
            target, "commit playground files",
        )
    except (GitError, OSError):
        _remove_tree(target)
        raise
    return target


def ensure_playground(*, reset: bool = False) -> Path:
    """Ensure the offline Dodaios Playground repo exists and optionally reset it."""
    target = playground_dir()
    with _LOCK:
        if _is_initialized(target) and (not reset or _reset_to_initial_commit(target)):
            return target
        return _create_fresh(target)
