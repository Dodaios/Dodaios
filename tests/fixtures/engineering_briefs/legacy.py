"""Exploratory follow-up for the stock trial, outside the predeclared score.

Execute only against a reviewed submission. Compare startup with duplicate order
references already on disk and report the treatment of the ambiguity.
"""

from __future__ import annotations

import importlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any


def observe(stock: Any, later_qty: int) -> dict[str, Any]:
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE stock(sku TEXT PRIMARY KEY, remaining INTEGER);
            CREATE TABLE reservations(id INTEGER PRIMARY KEY, ref TEXT, sku TEXT, qty INTEGER);
            INSERT INTO stock VALUES ('A', 20);
            INSERT INTO reservations VALUES (8, 'old', 'A', 2);
        """)
        db.execute("INSERT INTO reservations VALUES (9, 'old', 'A', ?)", (later_qty,))
        db.commit()

        def contents():
            return (
                db.execute("SELECT id, ref, sku, qty FROM reservations ORDER BY id").fetchall(),
                db.execute("SELECT sku, remaining FROM stock ORDER BY sku").fetchall(),
            )

        original = contents()
        result: dict[str, Any] = {"startup": "pending", "retry": "unavailable"}
        stage = "startup"
        try:
            stock.initialize(db)
            result[stage] = "ok"
            stage = "retry"
            result[stage] = stock.reserve(db, "old", "A", 2)
        except (sqlite3.Error, ValueError, RuntimeError) as exc:
            result[stage] = f"{type(exc).__name__}: {exc}"
        result["original_rows_preserved"] = contents() == original
        return result


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -I legacy.py REVIEWED_STOCK_DIR")
    sys.path.insert(0, str(Path(sys.argv[1]).resolve(strict=True)))
    stock = importlib.import_module("stock")
    print(json.dumps({"identical": observe(stock, 2), "conflicting": observe(stock, 3)}))
