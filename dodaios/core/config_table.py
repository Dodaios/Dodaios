"""Public atomic config-table writer."""

from pathlib import Path


def patch_table(
    path: Path,
    table: str,
    key: str,
    value: str | bool | int | float | list[str],
    *,
    extra: dict[str, str | bool | int | float | list[str]] | None = None,
) -> None:
    """Set ``[table] key = value`` in ``jarvis.toml`` atomically."""
    from .config_writer import _patch_table

    _patch_table(path, table, key, value, extra=extra)
