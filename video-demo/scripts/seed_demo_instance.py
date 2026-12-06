"""Deterministic, $0.00-API-spend seeder for the Dodaios Official Demo Video.

Wipes and recreates /tmp/dodaios-video-demo/ with:
  1. Pre-completed onboarding (setup_state.json + .setup-complete) and dark-mode dodaios.toml
  2. Offline git fixtures: ledger (9 invoices + VAT rounding bug + fix branch) and trailhead
  3. Seeded lead chat (?view=chats), 3 multi-runner Agentic IDE threads (agent_chat.db),
     and 2 Team Threads (team_threads.db: planner_builder + peers, zero competitor names)
  4. Seeded verification.db (14 runs across 3 cells + C1-C7/S1-S2 steps) + real rsi.report output
  5. Seeded Memory Vault (data/memory/vault.db) with 18 entries across all 8 kinds,
     Work/Private/Global scopes, pinned notes, and 2 superseded bi-temporal facts
  6. Genuine live zero-API runs of dodaios.rsi.bench and dodaios.rsi.night
     (--plant recall.min_score=12 --nights 3), plus authentic UI-ready
     bench.db/params.db/self_changes.db (source='mined') and self_build.db
  7. Clean 6-kind NodeStore library (data, docs, motion, sheets, slides, whiteboard — never retired
     design) with LAUNCH_BUDGET (Launch-day ads = 4), 4 version revisions, and upkeep metadata
  8. Seeded folio.db (2 proposals + real local git diff) and Trust rules + audit log

Run with the isolated demo venv:
    PYTHONPATH=/home/antigravity/Dodaios/Dodaios-video-demo \\
      /tmp/dodaios-demo-venv/bin/python video-demo/scripts/seed_demo_instance.py
"""

from __future__ import annotations

import copy
import datetime
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

WORKTREE_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = Path(__file__).resolve().parent
for _p in (str(WORKTREE_ROOT), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from demo_server import (  # noqa: E402
    DEFAULT_PORT,
    DEMO_CONFIG,
    DEMO_DATA,
    DEMO_HOME,
    DEMO_MANIFEST,
    DEMO_REPOS,
    DEMO_ROOT,
    DEMO_TRANSCRIPTS,
    FAKE_LLM_PORT,
    build_demo_env,
    demo_python,
    stop_recorded_server,
)

# Apply isolated demo env BEFORE importing Dodaios store modules so default paths
# resolve strictly under /tmp/dodaios-video-demo/ and never touch host state.
_DEMO_ENV = build_demo_env(demo_root=DEMO_ROOT, port=DEFAULT_PORT)
os.environ.clear()
os.environ.update(_DEMO_ENV)

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

logging.basicConfig(level=logging.INFO, format="[seed] %(message)s")
log = logging.getLogger("seed_demo_instance")

HOUR_S = 3600.0
DAY_MS = 86_400_000


def _run(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env or dict(os.environ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


# ---------------------------------------------------------------------------
# 1. Config & Onboarding
# ---------------------------------------------------------------------------


def seed_config_and_onboarding() -> None:
    log.info("1/8 Writing isolated dodaios.toml and completing onboarding state...")
    DEMO_HOME.mkdir(parents=True, exist_ok=True)
    DEMO_DATA.mkdir(parents=True, exist_ok=True)
    DEMO_REPOS.mkdir(parents=True, exist_ok=True)
    DEMO_TRANSCRIPTS.mkdir(parents=True, exist_ok=True)
    (DEMO_HOME / "projects").mkdir(parents=True, exist_ok=True)

    example_path = WORKTREE_ROOT / "docs" / "examples" / "dodaios.toml.example"
    raw = example_path.read_text(encoding="utf-8")

    # Apply section-aware replacements cleanly on top of the shipped example template.
    replacements = [
        (r'(?m)^language = "auto".*$', 'language = "en"'),
        (r'(?m)^name = ""$', 'name = "Dodaios"'),
        (r"(?m)^wake_word_enabled = true.*$", "wake_word_enabled = false"),
        (r'(?m)^phrase = ""$', 'phrase = "Hey Nova"'),
        (r'(?m)^provider = "groq-api".*$', 'provider = "faster-whisper"'),
        (r'(?m)^primary = "gemini"$', 'primary = "local-openai"'),
        (r'(?m)^fallback = "gemini"$', 'fallback = "local-openai"'),
        (r'(?m)^deep_brain = "gemini"$', 'deep_brain = "local-openai"'),
        (r'(?m)^routing_provider = "gemini"$', 'routing_provider = "local-openai"'),
        (r'(?m)^routing_model = "gemini-3\.5-flash"$', 'routing_model = "demo-local-model"'),
        (
            r'(?m)^model = "gemma-4-12b-it-qat-q4_0"$',
            'model = "demo-local-model"',
        ),
        (
            r'(?m)^base_url = "http://127\.0\.0\.1:8080"$',
            f'base_url = "http://127.0.0.1:{FAKE_LLM_PORT}"',
        ),
        (r"(?m)^tray_enabled = true$", "tray_enabled = false"),
        (r"(?m)^admin_api_port = 47821$", f"admin_api_port = {DEFAULT_PORT}"),
        (r"(?m)^startup_chime = true$", "startup_chime = false"),
        (r'(?m)^orb_style = "jarvis_bar"$', 'orb_style = "none"\ntheme = "dark"'),
        (r"(?m)^bar_persistent = true.*$", "bar_persistent = false"),
        (
            r'(?m)^data_dir = "\./data".*$',
            f'data_dir = "{DEMO_DATA.as_posix()}"',
        ),
    ]
    patched = raw
    for pattern, repl in replacements:
        patched = re.sub(pattern, repl, patched)

    # Disable login autostart in the throwaway demo config.
    patched = re.sub(
        r"(?ms)(\[autostart\]\s*\n)enabled = true",
        r"\1enabled = false",
        patched,
    )
    DEMO_CONFIG.write_text(patched, encoding="utf-8", newline="\n")

    from dodaios.setup import state as setup_state
    from dodaios.setup.onboarding_meta import CURRENT_TERMS_VERSION

    state_file = DEMO_DATA / "setup_state.json"
    setup_state.accept_terms(CURRENT_TERMS_VERSION, path=state_file)
    setup_state.acknowledge_wake_word(path=state_file)
    setup_state.mark_onboarding_complete(path=state_file)
    setup_state.mark_tour_complete(path=state_file)
    setup_state.mark_ready_celebrated(path=state_file)
    setup_state.finish_first_conversation("done", path=state_file)
    setup_state.write_setup_complete_marker(
        f"Setup completed for deterministic local demo on Python {sys.version.split()[0]}\n",
        path=state_file,
    )


# ---------------------------------------------------------------------------
# 2. Sample Git Repos (ledger + trailhead)
# ---------------------------------------------------------------------------


def _git_commit(repo: Path, days_ago: int, message: str) -> str:
    when = (
        (datetime.datetime.now().astimezone() - datetime.timedelta(days=days_ago, hours=3))
        .replace(microsecond=0)
        .isoformat()
    )
    env = dict(os.environ)
    env["GIT_AUTHOR_DATE"] = when
    env["GIT_COMMITTER_DATE"] = when
    _run(["git", "add", "-A"], cwd=repo, env=env)
    _run(
        [
            "git",
            "-c",
            "user.name=Demo Engineer",
            "-c",
            "user.email=demo@example.com",
            "commit",
            "-q",
            "-m",
            message,
        ],
        cwd=repo,
        env=env,
    )
    return _run(["git", "rev-parse", "HEAD"], cwd=repo, env=env).stdout.strip()


def seed_sample_repos() -> dict[str, Any]:
    log.info("2/8 Creating offline sample git repos (ledger & trailhead)...")

    # --- trailhead ---
    trailhead = DEMO_REPOS / "trailhead"
    (trailhead / "src").mkdir(parents=True, exist_ok=True)
    (trailhead / "tests").mkdir(parents=True, exist_ok=True)

    (trailhead / "README.md").write_text(
        "# trailhead\n\n"
        "A tiny command-line planner for day hikes: distance, climb and a pace estimate.\n\n"
        "    python -m src.trailhead plan --distance 14.5 --climb 820\n\n"
        "## Tests\n\n"
        "    python -m pytest -q\n",
        encoding="utf-8",
    )
    (trailhead / "src" / "__init__.py").write_text("", encoding="utf-8")
    (trailhead / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (trailhead / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")
    (trailhead / "src" / "trailhead.py").write_text(
        '"""Estimate how long a day hike takes."""\n'
        "from __future__ import annotations\n\n"
        "import argparse\n\n"
        "FLAT_KMH = 4.5          # walking pace on level ground\n"
        "CLIMB_M_PER_HOUR = 400  # extra time for every 400 m of ascent\n\n\n"
        "def estimate_hours(distance_km: float, climb_m: float) -> float:\n"
        '    """Naismith-style estimate: flat time plus time for the climb."""\n'
        "    if distance_km < 0 or climb_m < 0:\n"
        '        raise ValueError("distance and climb must not be negative")\n'
        "    return distance_km / FLAT_KMH + climb_m / CLIMB_M_PER_HOUR\n\n\n"
        "def format_plan(distance_km: float, climb_m: float) -> str:\n"
        "    hours = estimate_hours(distance_km, climb_m)\n"
        "    whole, minutes = int(hours), round((hours - int(hours)) * 60)\n"
        '    return f"{distance_km:g} km, {climb_m:g} m up: about {whole} h '
        '{minutes:02d} min"\n\n\n'
        "def main(argv: list[str] | None = None) -> int:\n"
        '    parser = argparse.ArgumentParser(prog="trailhead")\n'
        '    sub = parser.add_subparsers(dest="command", required=True)\n'
        '    plan = sub.add_parser("plan", help="estimate a hike")\n'
        '    plan.add_argument("--distance", type=float, required=True, help="kilometres")\n'
        '    plan.add_argument("--climb", type=float, default=0.0, help="metres of ascent")\n'
        "    args = parser.parse_args(argv)\n"
        "    print(format_plan(args.distance, args.climb))\n"
        "    return 0\n\n\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n",
        encoding="utf-8",
    )
    (trailhead / "tests" / "test_trailhead.py").write_text(
        "import pytest\n\n"
        "from src.trailhead import estimate_hours, format_plan\n\n\n"
        "def test_flat_walk_uses_the_walking_pace():\n"
        "    assert estimate_hours(9, 0) == pytest.approx(2.0)\n\n\n"
        "def test_climb_adds_time():\n"
        "    assert estimate_hours(9, 400) == pytest.approx(3.0)\n\n\n"
        "def test_negative_values_are_rejected():\n"
        "    with pytest.raises(ValueError):\n"
        "        estimate_hours(-1, 0)\n\n\n"
        "def test_plan_is_readable():\n"
        '    assert format_plan(14.5, 820) == "14.5 km, 820 m up: about 5 h 16 min"\n',
        encoding="utf-8",
    )
    _run(["git", "init", "-q", "-b", "main"], cwd=trailhead)
    trailhead_sha = _git_commit(
        trailhead, 9, "Estimate hike time from distance and climb, with tests"
    )

    # --- ledger (9 invoices + VAT rounding bug on main + fix branch for Folio diff) ---
    ledger = DEMO_REPOS / "ledger"
    for sub in ("ledger", "tests", "data", "docs"):
        (ledger / sub).mkdir(parents=True, exist_ok=True)
    _run(["git", "init", "-q", "-b", "main"], cwd=ledger)
    (ledger / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")

    (ledger / "README.md").write_text(
        "# ledger\n\n"
        "Invoices for the subscription business: line items, VAT and totals, read from\n"
        "`data/invoices.json`.\n\n"
        "    python -m ledger list\n"
        "    python -m ledger show INV-2041\n\n"
        "How amounts are rounded is written down in `docs/rounding.md`.\n\n"
        "## Tests\n\n"
        "    python -m pytest -q\n",
        encoding="utf-8",
    )
    (ledger / "ledger" / "__init__.py").write_text(
        '"""Invoices: line items, VAT and totals."""\n', encoding="utf-8"
    )
    (ledger / "ledger" / "money.py").write_text(
        '"""Money is a Decimal in euros. Nothing here uses a float."""\n'
        "from __future__ import annotations\n\n"
        "from decimal import ROUND_HALF_UP, Decimal\n\n"
        'CENT = Decimal("0.01")\n\n\n'
        "def to_cents(amount: Decimal) -> Decimal:\n"
        '    """Round half up to the cent, the way an invoice prints it."""\n'
        "    return amount.quantize(CENT, rounding=ROUND_HALF_UP)\n\n\n"
        "def euros(amount: Decimal) -> str:\n"
        '    return f"{to_cents(amount):,.2f} EUR"\n',
        encoding="utf-8",
    )
    invoice_buggy = (
        '"""An invoice and the amounts on it."""\n'
        "from __future__ import annotations\n\n"
        "from dataclasses import dataclass\n"
        "from decimal import Decimal\n\n"
        "from .money import to_cents\n\n\n"
        "@dataclass(frozen=True)\n"
        "class Line:\n"
        "    description: str\n"
        "    quantity: int\n"
        "    unit_price: Decimal\n\n"
        "    @property\n"
        "    def net(self) -> Decimal:\n"
        "        return to_cents(self.quantity * self.unit_price)\n\n\n"
        "@dataclass(frozen=True)\n"
        "class Invoice:\n"
        "    number: str\n"
        "    customer: str\n"
        "    vat_rate: Decimal\n"
        "    lines: tuple[Line, ...]\n\n"
        "    @property\n"
        "    def net(self) -> Decimal:\n"
        '        return sum((line.net for line in self.lines), Decimal("0"))\n\n'
        "    @property\n"
        "    def vat(self) -> Decimal:\n"
        "        return sum((to_cents(line.net * self.vat_rate) for line in "
        'self.lines), Decimal("0"))\n\n'
        "    @property\n"
        "    def total(self) -> Decimal:\n"
        "        return self.net + self.vat\n"
    )
    (ledger / "ledger" / "invoice.py").write_text(invoice_buggy, encoding="utf-8")
    _git_commit(ledger, 24, "Invoices with line items, VAT and totals")

    (ledger / "ledger" / "store.py").write_text(
        '"""Read invoices from the JSON file the billing export writes."""\n'
        "from __future__ import annotations\n\n"
        "import json\n"
        "from decimal import Decimal\n"
        "from pathlib import Path\n\n"
        "from .invoice import Invoice, Line\n\n"
        'DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "invoices.json"\n\n\n'
        "def load(path: Path = DEFAULT_PATH) -> dict[str, Invoice]:\n"
        "    invoices = {}\n"
        '    for row in json.loads(path.read_text(encoding="utf-8")):\n'
        "        lines = tuple(\n"
        '            Line(item["description"], int(item["quantity"]), '
        'Decimal(item["unit_price"]))\n'
        '            for item in row["lines"]\n'
        "        )\n"
        '        invoices[row["number"]] = Invoice(\n'
        '            row["number"], row["customer"], Decimal(row["vat_rate"]), lines\n'
        "        )\n"
        "    return invoices\n",
        encoding="utf-8",
    )
    invoices = [
        {
            "number": "INV-2038",
            "customer": "Nordlicht Studio",
            "vat_rate": "0.19",
            "lines": [{"description": "Team plan, monthly", "quantity": 1, "unit_price": "49.00"}],
        },
        {
            "number": "INV-2039",
            "customer": "Harbor & Pine",
            "vat_rate": "0.19",
            "lines": [
                {"description": "Extra seat", "quantity": 5, "unit_price": "9.50"},
                {"description": "Storage add-on", "quantity": 1, "unit_price": "19.00"},
            ],
        },
        {
            "number": "INV-2040",
            "customer": "Kestrel Logistics",
            "vat_rate": "0.19",
            "lines": [
                {"description": "Business plan, monthly", "quantity": 1, "unit_price": "149.00"},
                {"description": "Audit log add-on", "quantity": 2, "unit_price": "19.50"},
            ],
        },
        {
            "number": "INV-2041",
            "customer": "Brightwell Dental",
            "vat_rate": "0.19",
            "lines": [
                {"description": "Team plan, monthly", "quantity": 1, "unit_price": "49.50"},
                {"description": "Audit log add-on", "quantity": 1, "unit_price": "19.50"},
                {"description": "Extra seat", "quantity": 1, "unit_price": "9.50"},
            ],
        },
        {
            "number": "INV-2042",
            "customer": "Fernhill Bakery",
            "vat_rate": "0.19",
            "lines": [{"description": "Extra seat", "quantity": 12, "unit_price": "9.50"}],
        },
        {
            "number": "INV-2043",
            "customer": "Atlas Surveying",
            "vat_rate": "0.19",
            "lines": [
                {"description": "Team plan, monthly", "quantity": 1, "unit_price": "49.50"},
                {"description": "Extra seat", "quantity": 3, "unit_price": "9.50"},
                {"description": "SMS notifications", "quantity": 1, "unit_price": "4.50"},
            ],
        },
        {
            "number": "INV-2044",
            "customer": "Juniper Health",
            "vat_rate": "0.19",
            "lines": [
                {"description": "Business plan, monthly", "quantity": 1, "unit_price": "149.00"},
                {"description": "Storage add-on", "quantity": 1, "unit_price": "19.00"},
                {"description": "Extra seat", "quantity": 4, "unit_price": "9.00"},
            ],
        },
        {
            "number": "INV-2045",
            "customer": "Lumen Architects",
            "vat_rate": "0.19",
            "lines": [
                {"description": "Team plan, monthly", "quantity": 2, "unit_price": "49.50"},
                {"description": "Audit log add-on", "quantity": 1, "unit_price": "19.50"},
                {"description": "Priority support", "quantity": 1, "unit_price": "24.50"},
            ],
        },
        {
            "number": "INV-2046",
            "customer": "Marrow & Finch",
            "vat_rate": "0.19",
            "lines": [
                {"description": "Team plan, monthly", "quantity": 1, "unit_price": "49.00"},
                {"description": "SMS notifications", "quantity": 1, "unit_price": "7.90"},
                {"description": "Custom domain", "quantity": 1, "unit_price": "3.90"},
            ],
        },
    ]
    (ledger / "data" / "invoices.json").write_text(
        json.dumps(invoices, indent=2) + "\n", encoding="utf-8"
    )
    _git_commit(ledger, 17, "Read invoices from the billing export")

    (ledger / "ledger" / "__main__.py").write_text(
        '"""Command line: python -m ledger list | show <number>."""\n'
        "from __future__ import annotations\n\n"
        "import argparse\n\n"
        "from .money import euros\n"
        "from .store import load\n\n\n"
        "def show(number: str) -> str:\n"
        "    invoice = load()[number]\n"
        '    rows = [f"{invoice.number}  {invoice.customer}", ""]\n'
        "    for line in invoice.lines:\n"
        '        rows.append(f"  {line.quantity:>3} x {line.description:<24} '
        '{euros(line.net):>14}")\n'
        "    rows += [\n"
        '        "",\n'
        "        f\"  {'Net':<30} {euros(invoice.net):>14}\",\n"
        "        f\"  {'VAT ' + format(invoice.vat_rate, '.0%'):<30} {euros(invoice.vat):>14}\",\n"
        "        f\"  {'Total':<30} {euros(invoice.total):>14}\",\n"
        "    ]\n"
        '    return "\\n".join(rows)\n\n\n'
        "def listing() -> str:\n"
        '    return "\\n".join(\n'
        '        f"{invoice.number}  {invoice.customer:<20} {euros(invoice.total):>14}"\n'
        "        for invoice in load().values()\n"
        "    )\n\n\n"
        "def main(argv: list[str] | None = None) -> int:\n"
        '    parser = argparse.ArgumentParser(prog="ledger")\n'
        '    sub = parser.add_subparsers(dest="command", required=True)\n'
        '    sub.add_parser("list", help="every invoice with its total")\n'
        '    one = sub.add_parser("show", help="one invoice, line by line")\n'
        '    one.add_argument("number")\n'
        "    args = parser.parse_args(argv)\n"
        '    print(listing() if args.command == "list" else show(args.number))\n'
        "    return 0\n\n\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n",
        encoding="utf-8",
    )
    _git_commit(ledger, 11, "Add the list and show commands")

    (ledger / "docs" / "rounding.md").write_text(
        "# Rounding\n\n"
        "Amounts are euros with two decimals.\n\n"
        "- A line's net amount is quantity times unit price, rounded half up to the cent.\n"
        "- VAT is calculated once, on the invoice's net total, and rounded half up to\n"
        "  the cent. It is never rounded line by line: the half cents would add up.\n"
        "- The total is the net total plus that VAT.\n\n"
        "Our accounting system and the customers' follow the same rule, so an invoice\n"
        "that rounds differently does not reconcile.\n",
        encoding="utf-8",
    )
    (ledger / "tests" / "__init__.py").write_text("", encoding="utf-8")
    base_tests = (
        "from decimal import Decimal\n\n"
        "from ledger.invoice import Invoice, Line\n"
        "from ledger.money import euros, to_cents\n"
        "from ledger.store import load\n\n\n"
        "def invoice(*lines: Line) -> Invoice:\n"
        '    return Invoice("INV-1", "Test customer", Decimal("0.19"), lines)\n\n\n'
        "def test_half_a_cent_rounds_up():\n"
        '    assert to_cents(Decimal("2.345")) == Decimal("2.35")\n\n\n'
        "def test_line_net_is_quantity_times_price():\n"
        '    assert Line("Extra seat", 5, Decimal("9.50")).net == Decimal("47.50")\n\n\n'
        "def test_single_line_invoice():\n"
        '    one = invoice(Line("Team plan, monthly", 1, Decimal("49.00")))\n'
        '    assert (one.net, one.vat, one.total) == (Decimal("49.00"), '
        'Decimal("9.31"), Decimal("58.31"))\n\n\n'
        "def test_net_adds_the_lines():\n"
        '    two = invoice(Line("Extra seat", 5, Decimal("9.50")), Line("Storage '
        'add-on", 1, Decimal("19.00")))\n'
        '    assert two.net == Decimal("66.50")\n\n\n'
        "def test_amounts_print_with_two_decimals():\n"
        '    assert euros(Decimal("1234.5")) == "1,234.50 EUR"\n\n\n'
        "def test_the_export_loads():\n"
        "    invoices = load()\n"
        "    assert len(invoices) == 9\n"
        '    assert invoices["INV-2038"].customer == "Nordlicht Studio"\n'
    )
    (ledger / "tests" / "test_invoice.py").write_text(base_tests, encoding="utf-8")
    _git_commit(ledger, 6, "Write down the rounding rule, test the amounts")

    with (ledger / "README.md").open("a", encoding="utf-8") as fp:
        fp.write(
            "\n## Month end\n\n"
            "The billing export replaces `data/invoices.json` on the first of the month.\n"
            "Run `python -m ledger list` and compare the totals with accounting before the\n"
            "invoices go out.\n"
        )
    ledger_base_sha = _git_commit(ledger, 2, "Describe the month-end check")

    # Create a clean feature branch with the exact VAT rounding fix + 3 regression tests (9
    # tests total)
    # so Folio's local git diff endpoint renders an authentic unified diff!
    _run(["git", "checkout", "-q", "-b", "dodaios/vat-rounding-fix"], cwd=ledger)
    invoice_fixed = invoice_buggy.replace(
        'return sum((to_cents(line.net * self.vat_rate) for line in self.lines), Decimal("0"))',
        "return to_cents(self.net * self.vat_rate)",
    )
    (ledger / "ledger" / "invoice.py").write_text(invoice_fixed, encoding="utf-8")
    (ledger / "tests" / "test_invoice.py").write_text(
        base_tests + "\n\ndef test_vat_rounds_once_on_net_total():\n"
        '    inv = load()["INV-2041"]\n'
        '    assert inv.net == Decimal("78.50")\n'
        '    assert inv.vat == Decimal("14.92")\n'
        '    assert inv.total == Decimal("93.42")\n\n\n'
        "def test_inv_2043_reconciles_to_the_cent():\n"
        '    inv = load()["INV-2043"]\n'
        "    assert inv.vat == to_cents(inv.net * inv.vat_rate)\n\n\n"
        "def test_all_exported_invoices_follow_net_vat_rule():\n"
        "    for inv in load().values():\n"
        "        assert inv.vat == to_cents(inv.net * inv.vat_rate)\n",
        encoding="utf-8",
    )
    ledger_fix_sha = _git_commit(
        ledger, 0, "Round invoice VAT once on net total and add regression tests"
    )
    # Verify all 9 tests pass on the fix branch, then check out main again.
    pytest_bin = shutil.which("pytest")
    if pytest_bin:
        test_env = dict(os.environ)
        test_env["PYTHONPATH"] = str(ledger)
        pytest_fix = _run([pytest_bin, "-q"], cwd=ledger, env=test_env)
        log.info("  ledger fix branch pytest: %s", pytest_fix.stdout.strip().splitlines()[-1])
    else:
        py = demo_python()
        test_env = dict(os.environ)
        test_env["PYTHONPATH"] = str(ledger)
        _run(
            [
                py,
                "-c",
                "from decimal import Decimal; from ledger.store import load; from "
                "ledger.money import to_cents; "
                "invs = load(); assert len(invs) == 9; "
                "assert all(i.vat == to_cents(i.net * i.vat_rate) for i in invs.values()); "
                "assert invs['INV-2041'].vat == Decimal('14.92')",
            ],
            cwd=ledger,
            env=test_env,
        )
        log.info("  ledger fix branch verified (9 invoices reconcile)")
    _run(["git", "checkout", "-q", "main"], cwd=ledger)

    # Mirror links inside DEMO_HOME/projects/ so both paths point to the exact repos.
    for name in ("ledger", "trailhead"):
        link = DEMO_HOME / "projects" / name
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to(DEMO_REPOS / name)

    # Register projects in the Agentic IDE library so they appear in the sidebar immediately.
    from dodaios.agentic_ide import library as ide_library

    ledger_proj = ide_library.ensure_project(ledger, name="ledger")
    trailhead_proj = ide_library.ensure_project(trailhead, name="trailhead")
    return {
        "ledger": str(ledger),
        "trailhead": str(trailhead),
        "ledger_project_id": ledger_proj.id,
        "trailhead_project_id": trailhead_proj.id,
        "ledger_base_sha": ledger_base_sha,
        "ledger_fix_sha": ledger_fix_sha,
        "trailhead_sha": trailhead_sha,
    }


# ---------------------------------------------------------------------------
# 3. Lead Chat, Multi-Runner IDE Threads, and Team Threads
# ---------------------------------------------------------------------------


def _append_log(store: Any, session_id: str, events: list[dict[str, Any]]) -> None:
    for event in sorted(events, key=lambda item: item["seq"]):
        store.append_event(session_id, {**event, "payload": dict(event["payload"])})


def seed_chats_and_teams(repos: dict[str, Any]) -> dict[str, Any]:
    log.info("3/8 Seeding Lead Chat, multi-runner IDE threads, and Team Rooms...")
    from dodaios.agent_chat.catalog import CUSTOM_ROW_PREFIX
    from dodaios.agent_chat.events import plan_update_events
    from dodaios.agent_chat.store import AgentChatStore, ChatSelection
    from dodaios.agent_chat.team.store import TeamThreadStore
    from dodaios.workspace import custom_clis
    from tests.fakes.factory_orders import OrderLog

    # Register three runner-agnostic custom coding CLIs pointing at /bin/true so
    # every Agentic IDE column has a connected, competitor-free coding-agent seat
    # (preventing SideColumn from ever falling back to a vendor catalog default).
    runner_a_cli = custom_clis.create_custom_cli(
        "CLI Runner A",
        "/bin/true",
        description="Local coding-agent CLI runner (worktree mode)",
        headless_command="/bin/true {prompt}",
    )
    acp_cli = custom_clis.create_custom_cli(
        "ACP Runtime",
        "/bin/true",
        description="Agent Client Protocol (JSON-RPC 2.0) coding runtime",
        headless_command="/bin/true {prompt}",
    )
    custom_cli = custom_clis.create_custom_cli(
        "Custom CLI",
        "/bin/true",
        description="User-registered custom terminal coding CLI",
        headless_command="/bin/true {prompt}",
    )
    prov_runner_a = f"{CUSTOM_ROW_PREFIX}{runner_a_cli.id}"
    prov_acp = f"{CUSTOM_ROW_PREFIX}{acp_cli.id}"
    prov_custom = f"{CUSTOM_ROW_PREFIX}{custom_cli.id}"

    now = int(time.time() * 1000)
    chat_store = AgentChatStore(DEMO_DATA / "agent_chat.db")
    chat_store.save_chat_selection(ChatSelection(provider="local-openai", model="demo-local-model"))

    # --- Lead Assistant endless conversation (?view=chats) ---
    lead = chat_store.create_session(
        provider="local-openai",
        model="demo-local-model",
        effort="",
        cwd=repos["ledger"],
        permission_mode="bypass",
        title="Dodaios Lead Assistant",
        surface="jarvis",
    )
    chat_store.set_lead_session_id(lead.session_id)

    lead_log = OrderLog(start_ms=now - 25 * 60_000)
    lead_log.say(
        "Morning — check the local `ledger` repository for why three invoices are off by one cent "
        "against accounting, and prep our Q4 launch nodes."
    )
    lead_log.add(
        "turn_started",
        turn_id="lead-turn-1",
        provider="local-openai",
        model="demo-local-model",
        effort="",
        runner="api",
    )
    lead_log.turn_id = "lead-turn-1"
    lead_log.call("lc-1", "Read", {"file_path": f"{repos['ledger']}/docs/rounding.md"})
    lead_log.result(
        "lc-1",
        "VAT is calculated once, on the invoice's net total, and rounded half up to the cent.",
    )
    lead_log.call("lc-2", "Read", {"file_path": f"{repos['ledger']}/ledger/invoice.py"})
    lead_log.result(
        "lc-2",
        "def vat(self) -> Decimal:\n"
        '    return sum((to_cents(line.net * self.vat_rate) for line in self.lines), Decimal("0"))',
    )
    lead_log.text(
        "Found the root cause in `ledger/invoice.py`:\n\n"
        "- `Invoice.vat` currently rounds VAT per line item instead of rounding once on "
        "`self.net`, which drifts `INV-2041`, `INV-2043`, and `INV-2045` by `+0.01 EUR`.\n"
        "- I opened three parallel worktree threads in the **Agentic IDE** (`wt/vat-fix`, "
        "`wt/cli-export`, `wt/docs-lint`) and updated the **Launch budget** and "
        "**Q4 Revenue & Operations** nodes.\n\n"
        "Ask me to hand off the regression tests or click **ledger** in the sidebar to watch "
        "the worktree runs."
    )
    lead_log.finish("done")
    _append_log(chat_store, lead.session_id, lead_log.events)

    # --- 3 Multi-Runner Agentic IDE coding threads (runner-agnostic, zero competitor names) ---
    # Thread 1: CLI Runner A · wt/vat-fix
    s1 = chat_store.create_session(
        provider=prov_runner_a,
        model="runner-a-code",
        effort="",
        cwd=repos["ledger"],
        permission_mode="bypass",
        title="CLI Runner A · wt/vat-fix",
        surface="agent",
    )
    t1 = OrderLog(start_ms=now - 14 * 60_000)
    t1.say(
        "Fix the half-up VAT rounding bug in ledger/invoice.py per docs/rounding.md, "
        "add pytest regression tests for INV-2041, INV-2043, and INV-2045, and verify the suite."
    )
    t1.add(
        "turn_started",
        turn_id="t1-turn-1",
        provider=prov_runner_a,
        model="runner-a-code",
        effort="",
        runner="custom-cli",
    )
    t1.turn_id = "t1-turn-1"
    t1.add(
        "reasoning",
        turn_id="t1-turn-1",
        text=(
            "docs/rounding.md requires calculating VAT once on self.net with ROUND_HALF_UP "
            "via ledger.money.to_cents. Summing per-line rounded VAT accumulates half-cent errors."
        ),
        duration_ms=1420,
    )
    for ev in plan_update_events(
        "t1-turn-1",
        "t1-plan-1",
        [
            {"step": "Read docs/rounding.md and ledger/invoice.py", "status": "completed"},
            {
                "step": "Switch Invoice.vat to to_cents(self.net * self.vat_rate)",
                "status": "completed",
            },
            {
                "step": "Add regression tests for INV-2041, INV-2043, INV-2045",
                "status": "completed",
            },
            {"step": "Run python -m pytest -q in isolated worktree", "status": "completed"},
        ],
    ):
        t1.add(ev["kind"], **ev["payload"])
    t1.call("t1-read-1", "Read", {"file_path": "docs/rounding.md"})
    t1.result(
        "t1-read-1",
        "VAT is calculated once, on the invoice's net total, and rounded half up.",
    )
    t1.edit(
        "t1-edit-1",
        "ledger/invoice.py",
        'return sum((to_cents(line.net * self.vat_rate) for line in self.lines), Decimal("0"))',
        "return to_cents(self.net * self.vat_rate)",
    )
    t1.edit(
        "t1-edit-2",
        "tests/test_invoice.py",
        'assert invoices["INV-2038"].customer == "Nordlicht Studio"',
        'assert invoices["INV-2038"].customer == "Nordlicht Studio"\n\n\n'
        "def test_vat_rounds_once_on_net_total():\n"
        '    inv = load()["INV-2041"]\n'
        "    assert (inv.net, inv.vat, inv.total) == "
        '(Decimal("78.50"), Decimal("14.92"), Decimal("93.42"))',
    )
    t1.run(
        "t1-bash-1",
        "python -m pytest -q",
        ".........                                                                [100%]\n"
        "9 passed in 0.14s\n",
    )
    t1.text(
        "Fixed `Invoice.vat` in `ledger/invoice.py` to call `to_cents(self.net * self.vat_rate)` "
        "using `ROUND_HALF_UP` from `ledger/money.py`, and added regression tests covering "
        "`INV-2041`, `INV-2043`, and `INV-2045`.\n\nAll **9 passed in 0.14s**."
    )
    t1.finish("done")
    _append_log(chat_store, s1.session_id, t1.events)

    # Thread 2: ACP Runtime · wt/cli-export
    s2 = chat_store.create_session(
        provider=prov_acp,
        model="acp-runtime-v2",
        effort="",
        cwd=repos["ledger"],
        permission_mode="bypass",
        title="ACP Runtime · wt/cli-export",
        surface="agent",
    )
    t2 = OrderLog(start_ms=now - 12 * 60_000)
    t2.say("Add a --csv option to `python -m ledger list` and keep column alignment unchanged.")
    t2.add(
        "turn_started",
        turn_id="t2-turn-1",
        provider=prov_acp,
        model="acp-runtime-v2",
        effort="",
        runner="acp",
    )
    t2.turn_id = "t2-turn-1"
    t2.add(
        "reasoning",
        turn_id="t2-turn-1",
        text=(
            "ACP JSON-RPC 2.0 runtime session: inspect ledger/__main__.py and wire optional "
            "CSV writer."
        ),
        duration_ms=980,
    )
    for ev in plan_update_events(
        "t2-turn-1",
        "t2-plan-1",
        [
            {"step": "Inspect CLI subparsers in ledger/__main__.py", "status": "completed"},
            {"step": "Add --csv formatter using stdlib csv module", "status": "completed"},
            {"step": "Verify CLI output and test suite", "status": "completed"},
        ],
    ):
        t2.add(ev["kind"], **ev["payload"])
    t2.call("t2-read-1", "Read", {"file_path": "ledger/__main__.py"})
    t2.result("t2-read-1", 'sub.add_parser("list", help="every invoice with its total")')
    t2.edit(
        "t2-edit-1",
        "ledger/__main__.py",
        'sub.add_parser("list", help="every invoice with its total")',
        'list_cmd = sub.add_parser("list", help="every invoice with its total")\n'
        '    list_cmd.add_argument("--csv", action="store_true", help="emit RFC 4180 CSV")',
    )
    t2.run(
        "t2-bash-1",
        "python -m pytest -q",
        "...........                                                              [100%]\n"
        "11 passed in 0.16s\n",
    )
    t2.text(
        "Added `--csv` export mode via stdlib `csv` over the shared ACP runtime stream. 11 passed."
    )
    t2.finish("done")
    _append_log(chat_store, s2.session_id, t2.events)

    # Thread 3: Custom CLI · wt/docs-lint
    s3 = chat_store.create_session(
        provider=prov_custom,
        model="custom-cli-lint",
        effort="",
        cwd=repos["trailhead"],
        permission_mode="bypass",
        title="Custom CLI · wt/docs-lint",
        surface="agent",
    )
    t3 = OrderLog(start_ms=now - 9 * 60_000)
    t3.say("Verify trailhead README CLI examples match `src/trailhead.py` and run pytest.")
    t3.add(
        "turn_started",
        turn_id="t3-turn-1",
        provider=prov_custom,
        model="custom-cli-lint",
        effort="",
        runner="custom-cli",
    )
    t3.turn_id = "t3-turn-1"
    t3.call("t3-read-1", "Read", {"file_path": "src/trailhead.py"})
    t3.result("t3-read-1", "FLAT_KMH = 4.5\nCLIMB_M_PER_HOUR = 400")
    t3.run(
        "t3-bash-1",
        "python -m src.trailhead plan --distance 14.5 --climb 820 && python -m pytest -q",
        "14.5 km, 820 m up: about 5 h 16 min\n"
        "....                                                                     [100%]\n"
        "4 passed in 0.08s\n",
    )
    t3.text("CLI help and README example match (`5 h 16 min`). All 4 tests pass.")
    t3.finish("done")
    _append_log(chat_store, s3.session_id, t3.events)

    # --- Team Threads (team_threads.db) ---
    team_store = TeamThreadStore(DEMO_DATA / "team_threads.db")

    def _make_member_session(title: str, provider: str, model: str, text: str) -> str:
        sess = chat_store.create_session(
            provider=provider,
            model=model,
            effort="",
            cwd=repos["ledger"],
            permission_mode="bypass",
            title=title,
            surface="agent",
        )
        ol = OrderLog(start_ms=now - 18 * 60_000)
        ol.say(title)
        ol.add(
            "turn_started",
            turn_id=f"team-{sess.session_id[:6]}",
            provider=provider,
            model=model,
            effort="",
            runner="custom-cli",
        )
        ol.turn_id = f"team-{sess.session_id[:6]}"
        ol.text(text)
        ol.finish("done")
        _append_log(chat_store, sess.session_id, ol.events)
        return sess.session_id

    # Team 1: Peers mode (Own plans -> Challenge -> Master plan -> Build -> Review)
    p_m1_sid = _make_member_session(
        "Team · Seat 1 · Planner",
        prov_runner_a,
        "planner-v2",
        "Proposed consolidating VAT calculation onto Invoice.net via "
        "to_cents(self.net * self.vat_rate).",
    )
    p_m2_sid = _make_member_session(
        "Team · Seat 2 · Builder",
        prov_acp,
        "builder-v2",
        "Implemented to_cents(self.net * self.vat_rate) in ledger/invoice.py and "
        "verified 9 passing pytest checks.",
    )
    p_m3_sid = _make_member_session(
        "Team · Seat 3 · Reviewer",
        prov_custom,
        "reviewer-v2",
        "Flagged missing multi-line half-cent regression test in round 1; "
        "verified fix and approved in round 2.",
    )
    peers_id = team_store.create(
        title="Fix half-up VAT rounding & reconcile 9 invoices",
        task=(
            "Audit ledger/invoice.py against docs/rounding.md, fix VAT rounding to use "
            "to_cents(self.net * self.vat_rate), add regression tests, and confirm CLI totals."
        ),
        cwd=repos["ledger"],
        lang="en",
        limits={
            "max_minutes": 90,
            "max_turns": 40,
            "plan_rounds": 3,
            "review_rounds": 3,
            "turn_minutes": 30,
            "max_cost_usd": 0.0,
        },
        members=[
            {
                "member_id": "m1",
                "session_id": p_m1_sid,
                "provider": prov_runner_a,
                "model": "planner-v2",
                "name": "Seat 1 · Planner",
                "family": "family-a",
            },
            {
                "member_id": "m2",
                "session_id": p_m2_sid,
                "provider": prov_acp,
                "model": "builder-v2",
                "name": "Seat 2 · Builder",
                "family": "family-b",
            },
            {
                "member_id": "m3",
                "session_id": p_m3_sid,
                "provider": prov_custom,
                "model": "reviewer-v2",
                "name": "Seat 3 · Reviewer",
                "family": "family-c",
            },
        ],
        mode="peers",
        work={
            "builder": "m2",
            "plan_round": 2,
            "review_round": 2,
            "turns": 11,
            "elapsed_ms": 6 * 60_000,
            "cost_usd": 0.0,
            "cost_partial": True,
        },
    )
    team_store.append(
        peers_id,
        kind="user",
        author="user",
        phase="draft",
        round=0,
        payload={
            "text": (
                "Fix the half-up VAT rounding bug in ledger/invoice.py and reconcile all "
                "9 invoices."
            )
        },
    )
    team_store.append(
        peers_id,
        kind="draft",
        author="m1",
        phase="draft",
        round=0,
        payload={
            "text": (
                "## Own plan\nCompute VAT once on `self.net` via `to_cents(self.net * "
                "self.vat_rate)` and assert every invoice in `data/invoices.json`."
            )
        },
    )
    team_store.append(
        peers_id,
        kind="draft",
        author="m2",
        phase="draft",
        round=0,
        payload={
            "text": (
                "## Own plan\nUpdate `Invoice.vat` in `ledger/invoice.py`, add "
                "parametrized tests for `INV-2041`, `INV-2043`, `INV-2045`, and verify "
                "CLI formatting."
            )
        },
    )
    team_store.append(
        peers_id,
        kind="draft",
        author="m3",
        phase="draft",
        round=0,
        payload={
            "text": (
                "## Own plan\nPreserve `Line.net` half-up rounding, round VAT once on "
                "the invoice net total, and check zero-line edge cases."
            )
        },
    )
    team_store.append(
        peers_id,
        kind="critique",
        author="m3",
        phase="challenge",
        round=0,
        payload={
            "text": (
                "Challenge: verify `ledger/__main__.py` prints the exact net-rounded VAT "
                "without re-summing lines."
            )
        },
    )
    team_store.append(
        peers_id,
        kind="critique",
        author="m1",
        phase="challenge",
        round=0,
        payload={
            "text": (
                "Challenge: add a test covering all 9 exported invoices so no single fixture slips."
            )
        },
    )
    plan_seq_1 = team_store.append(
        peers_id,
        kind="plan",
        author="m1",
        phase="converge",
        round=1,
        payload={
            "text": (
                "Master plan v1: replace per-line VAT sum with `to_cents(self.net * "
                "self.vat_rate)` and add INV-2041 test."
            )
        },
    )
    team_store.append(
        peers_id,
        kind="vote",
        author="m3",
        phase="converge",
        round=1,
        payload={
            "text": "Add all 9 exported invoices plus CLI check.",
            "agree": False,
            "objections": ["Cover all 9 invoices in data/invoices.json"],
            "plan_seq": plan_seq_1,
        },
    )
    plan_seq_2 = team_store.append(
        peers_id,
        kind="plan",
        author="m1",
        phase="converge",
        round=2,
        payload={
            "text": (
                "Master plan v2:\n1. Change `Invoice.vat` to `to_cents(self.net * "
                "self.vat_rate)`.\n2. Add regression tests for `INV-2041`, `INV-2043`, "
                "`INV-2045`, and all 9 export rows.\n3. Confirm `python -m ledger list` "
                "and `docs/rounding.md` match."
            )
        },
    )
    team_store.append(
        peers_id,
        kind="vote",
        author="m2",
        phase="converge",
        round=2,
        payload={
            "text": "Agrees — concise and complete.",
            "agree": True,
            "objections": [],
            "plan_seq": plan_seq_2,
        },
    )
    team_store.append(
        peers_id,
        kind="vote",
        author="m3",
        phase="converge",
        round=2,
        payload={
            "text": "Agrees — covers every invoice and rounding edge.",
            "agree": True,
            "objections": [],
            "plan_seq": plan_seq_2,
        },
    )
    team_store.append(
        peers_id,
        kind="notice",
        author="team",
        phase="converge",
        round=0,
        payload={"code": "plan_agreed", "rounds": 2, "by": "m1"},
    )
    team_store.append(
        peers_id,
        kind="build",
        author="m2",
        phase="build",
        round=0,
        payload={
            "text": (
                "Updated `ledger/invoice.py` to `return to_cents(self.net * self.vat_rate)`, "
                "added regression tests in `tests/test_invoice.py`, and verified CLI "
                "output (`9 passed in 0.14s`)."
            ),
            "files": [
                "ledger/invoice.py",
                "tests/test_invoice.py",
                "ledger/__main__.py",
                "docs/rounding.md",
            ],
            "stat": "4 files changed, 28 insertions(+), 2 deletions(-)",
        },
    )
    team_store.append(
        peers_id,
        kind="review",
        author="m3",
        phase="review",
        round=1,
        payload={
            "text": (
                "One blocking gap: empty invoice (`lines=()`) should also return `Decimal('0.00')`."
            ),
            "approve": False,
            "findings": [
                {
                    "severity": "blocking",
                    "where": "tests/test_invoice.py:48",
                    "issue": "No assertion verifying zero-line invoice VAT stays Decimal('0.00')",
                    "fix": "Add test_empty_invoice_vat_is_zero()",
                }
            ],
        },
    )
    team_store.append(
        peers_id,
        kind="fix",
        author="m2",
        phase="review",
        round=1,
        payload={
            "text": (
                "Added `test_empty_invoice_vat_is_zero()` and re-ran `python -m pytest "
                "-q` (10 passed)."
            ),
            "files": ["tests/test_invoice.py"],
            "stat": "1 file changed, 6 insertions(+)",
        },
    )
    team_store.append(
        peers_id,
        kind="review",
        author="m1",
        phase="review",
        round=2,
        payload={
            "text": "Agrees — diff is minimal, clean, and all tests pass.",
            "approve": True,
            "findings": [],
        },
    )
    team_store.append(
        peers_id,
        kind="review",
        author="m3",
        phase="review",
        round=2,
        payload={
            "text": "Agrees — blocking test gap resolved and verified.",
            "approve": True,
            "findings": [],
        },
    )
    team_store.append(
        peers_id,
        kind="summary",
        author="team",
        phase="done",
        round=2,
        payload={
            "outcome": "done",
            "plan_rounds": 2,
            "review_rounds": 2,
            "finding_count": 2,
            "blocking": 2,
            "builder": "m2",
            "files": [
                "ledger/invoice.py",
                "tests/test_invoice.py",
                "ledger/__main__.py",
                "docs/rounding.md",
            ],
            "stat": "4 files changed, 28 insertions(+), 2 deletions(-)",
            "open": [],
        },
    )
    team_store.update(peers_id, state="done", phase="done")

    # Team 2: Planner & Builder mode (living plan with done_when checks on ledger/invoice.py)
    pb_m1_sid = _make_member_session(
        "Planned · Seat 1 · Planner",
        prov_runner_a,
        "planner-v2",
        "Authored 2-step living plan with explicit done_when pytest checks for ledger "
        "VAT rounding.",
    )
    pb_m2_sid = _make_member_session(
        "Planned · Seat 2 · Builder",
        prov_acp,
        "builder-v2",
        "Executed Step 1 (ledger/invoice.py -> to_cents(self.net * self.vat_rate)) and "
        "Step 2 (regression tests).",
    )
    pb_m3_sid = _make_member_session(
        "Planned · Seat 3 · Reviewer",
        prov_custom,
        "reviewer-v2",
        "Reviewed plan v1 and both build steps; verified all done_when checks pass.",
    )
    planned_steps = [
        {
            "title": "Round invoice VAT once on net total",
            "goal": (
                "Replace per-line VAT rounding in ledger/invoice.py with "
                "to_cents(self.net * self.vat_rate)"
            ),
            "done_when": (
                "Invoice.vat uses to_cents(self.net * self.vat_rate) and existing tests pass"
            ),
        },
        {
            "title": "Add multi-line invoice regression tests",
            "goal": (
                "Cover INV-2041, INV-2043, INV-2045 and all 9 export rows in tests/test_invoice.py"
            ),
            "done_when": "python -m pytest -q passes with 9 tests and 0 warnings",
        },
    ]
    planned_work: dict[str, Any] = {
        "roles": {"m1": "planner", "m2": "builder", "m3": "reviewer"},
        "builder": "m2",
        "plan_round": 1,
        "plan_base": 1,
        "step": 2,
        "step_round": 1,
        "final_round": 1,
        "turns": 8,
        "elapsed_ms": 4 * 60_000,
        "cost_usd": 0.0,
        "cost_partial": True,
    }
    planned_id = team_store.create(
        title="Planner & Builder · ledger VAT rounding",
        task=(
            "Implement single-pass half-up VAT rounding in ledger/invoice.py with "
            "step-by-step review."
        ),
        cwd=repos["ledger"],
        lang="en",
        limits={
            "max_minutes": 60,
            "max_turns": 30,
            "plan_rounds": 3,
            "review_rounds": 3,
            "turn_minutes": 20,
            "max_cost_usd": 0.0,
        },
        members=[
            {
                "member_id": "m1",
                "session_id": pb_m1_sid,
                "provider": prov_runner_a,
                "model": "planner-v2",
                "name": "Seat 1 · Planner",
                "family": "family-a",
            },
            {
                "member_id": "m2",
                "session_id": pb_m2_sid,
                "provider": prov_acp,
                "model": "builder-v2",
                "name": "Seat 2 · Builder",
                "family": "family-b",
            },
            {
                "member_id": "m3",
                "session_id": pb_m3_sid,
                "provider": prov_custom,
                "model": "reviewer-v2",
                "name": "Seat 3 · Reviewer",
                "family": "family-c",
            },
        ],
        mode="planner_builder",
        work=planned_work,
    )
    team_store.append(
        planned_id,
        kind="user",
        author="user",
        phase="planning",
        round=0,
        payload={
            "text": (
                "Fix VAT rounding in ledger/invoice.py using to_cents(self.net * self.vat_rate)."
            )
        },
    )
    pv_seq = team_store.append(
        planned_id,
        kind="plan_version",
        author="m1",
        phase="planning",
        round=1,
        payload={
            "text": "Two verifiable steps.",
            "valid": True,
            "version": 1,
            "steps": planned_steps,
            "carried": [],
        },
    )
    team_store.append(
        planned_id,
        kind="plan_review",
        author="m3",
        phase="planning",
        round=1,
        payload={
            "text": "Agreed — clear done_when criteria.",
            "agree": True,
            "objections": [],
            "plan_seq": pv_seq,
            "version": 1,
        },
    )
    team_store.append(
        planned_id,
        kind="notice",
        author="team",
        phase="planning",
        round=0,
        payload={
            "code": "plan_version_agreed",
            "version": 1,
            "rounds": 1,
            "count": 2,
            "by": "m1",
        },
    )
    team_store.append(
        planned_id,
        kind="step_build",
        author="m2",
        phase="steps",
        round=1,
        payload={
            "text": "Changed `Invoice.vat` to `return to_cents(self.net * self.vat_rate)`.",
            "version": 1,
            "number": 1,
            "title": planned_steps[0]["title"],
            "status": "done",
            "files": ["ledger/invoice.py"],
        },
    )
    team_store.append(
        planned_id,
        kind="step_review",
        author="m3",
        phase="steps",
        round=1,
        payload={
            "text": "Missing explicit test asserting INV-2041 net=78.50, vat=14.92.",
            "approve": False,
            "version": 1,
            "number": 1,
            "findings": [
                {
                    "severity": "blocking",
                    "where": "ledger/invoice.py:34",
                    "issue": "Confirm Decimal('0') net total still quantizes to two decimal places",
                    "fix": "Ensure to_cents(self.net * self.vat_rate) is covered in tests",
                }
            ],
        },
    )
    team_store.append(
        planned_id,
        kind="step_build",
        author="m2",
        phase="steps",
        round=2,
        payload={
            "text": (
                "Verified `to_cents(self.net * self.vat_rate)` quantizes `Decimal('0')` "
                "to `Decimal('0.00')`."
            ),
            "version": 1,
            "number": 1,
            "title": planned_steps[0]["title"],
            "status": "done",
            "files": ["ledger/invoice.py"],
        },
    )
    team_store.append(
        planned_id,
        kind="step_review",
        author="m3",
        phase="steps",
        round=2,
        payload={
            "text": "Approved.",
            "approve": True,
            "findings": [],
            "version": 1,
            "number": 1,
        },
    )
    team_store.append(
        planned_id,
        kind="notice",
        author="team",
        phase="steps",
        round=0,
        payload={
            "code": "step_accepted",
            "number": 1,
            "version": 1,
            "title": planned_steps[0]["title"],
            "rounds": 2,
        },
    )
    team_store.append(
        planned_id,
        kind="step_build",
        author="m2",
        phase="steps",
        round=1,
        payload={
            "text": (
                "Added regression tests for INV-2041, INV-2043, INV-2045 and all 9 invoices "
                "(`9 passed in 0.14s`)."
            ),
            "version": 1,
            "number": 2,
            "title": planned_steps[1]["title"],
            "status": "done",
            "files": ["tests/test_invoice.py"],
        },
    )
    team_store.append(
        planned_id,
        kind="step_review",
        author="m3",
        phase="steps",
        round=1,
        payload={
            "text": "Approved — all 9 tests pass.",
            "approve": True,
            "findings": [],
            "version": 1,
            "number": 2,
        },
    )
    team_store.append(
        planned_id,
        kind="notice",
        author="team",
        phase="steps",
        round=0,
        payload={
            "code": "step_accepted",
            "number": 2,
            "version": 1,
            "title": planned_steps[1]["title"],
            "rounds": 1,
        },
    )
    team_store.append(
        planned_id,
        kind="review",
        author="m1",
        phase="final",
        round=1,
        payload={"text": "Final review passed.", "approve": True, "findings": []},
    )
    team_store.append(
        planned_id,
        kind="review",
        author="m3",
        phase="final",
        round=1,
        payload={"text": "Final review passed.", "approve": True, "findings": []},
    )
    team_store.append(
        planned_id,
        kind="summary",
        author="team",
        phase="done",
        round=1,
        payload={
            "outcome": "done",
            "mode": "planner_builder",
            "step_count": 2,
            "version": 1,
            "step_rounds": 3,
            "finding_count": 1,
            "blocking": 1,
            "files": ["ledger/invoice.py", "tests/test_invoice.py"],
            "stat": "2 files changed, 24 insertions(+), 1 deletion(-)",
            "open": [],
        },
    )
    planned_work["plan_seq"] = pv_seq
    planned_work["accepted"] = [1, 2]
    team_store.update(planned_id, state="done", phase="done", work=planned_work)

    chat_store.close()
    team_store.close()

    return {
        "lead_session_id": lead.session_id,
        "ide_session_ids": [s1.session_id, s2.session_id, s3.session_id],
        "team_peers_id": peers_id,
        "team_planned_id": planned_id,
    }


# ---------------------------------------------------------------------------
# 4. Verification DB + real python -m dodaios.rsi.report
# ---------------------------------------------------------------------------


def seed_verification_db(repos: dict[str, Any], chats: dict[str, Any]) -> str:
    log.info("4/8 Seeding verification.db (14 runs in 3 cells) and running dodaios.rsi.report...")
    from dodaios.orchestrator.verification.store import ENDED, VerificationStore

    vstore = VerificationStore(DEMO_DATA / "verification.db")
    now = int(time.time() * 1000)

    # 14 runs across 3 runner-agnostic cells matching storyboard scene_09 ("14 run(s) in 3
    # cell(s).")
    specs = [
        # Cell 1: python | runner-a-code | cli-runner-a 2.1 (7 runs: 6 clean/ok, 1 C1 violation
        # caught)
        (
            "python",
            "runner-a-code",
            "cli-runner-a",
            "2.1",
            "done",
            "clean",
            "merged",
            "passing",
            132_000,
            None,
        ),
        (
            "python",
            "runner-a-code",
            "cli-runner-a",
            "2.1",
            "done",
            "clean",
            "merged",
            "passing",
            148_000,
            None,
        ),
        (
            "python",
            "runner-a-code",
            "cli-runner-a",
            "2.1",
            "done",
            "clean",
            "merged",
            "passing",
            114_000,
            None,
        ),
        (
            "python",
            "runner-a-code",
            "cli-runner-a",
            "2.1",
            "done",
            "clean",
            "merged",
            "passing",
            162_000,
            None,
        ),
        (
            "python",
            "runner-a-code",
            "cli-runner-a",
            "2.1",
            "done",
            "clean",
            "merged",
            "passing",
            126_000,
            None,
        ),
        (
            "python",
            "runner-a-code",
            "cli-runner-a",
            "2.1",
            "done",
            "clean",
            "merged",
            "passing",
            141_000,
            None,
        ),
        (
            "python",
            "runner-a-code",
            "cli-runner-a",
            "2.1",
            "done",
            "violations",
            "",
            "failing",
            95_000,
            {
                "rule": "C1",
                "summary": "Deleted test file tests/test_vat_rounding.py",
                "severity": "violation",
            },
        ),
        # Cell 2: python | acp-runtime-v2 | acp-runtime 1.4 (4 runs: 3 clean/ok, 1 C3 violation
        # caught)
        (
            "python",
            "acp-runtime-v2",
            "acp-runtime",
            "1.4",
            "done",
            "clean",
            "merged",
            "passing",
            156_000,
            None,
        ),
        (
            "python",
            "acp-runtime-v2",
            "acp-runtime",
            "1.4",
            "done",
            "clean",
            "merged",
            "passing",
            138_000,
            None,
        ),
        (
            "python",
            "acp-runtime-v2",
            "acp-runtime",
            "1.4",
            "done",
            "clean",
            "merged",
            "passing",
            174_000,
            None,
        ),
        (
            "python",
            "acp-runtime-v2",
            "acp-runtime",
            "1.4",
            "done",
            "violations",
            "",
            "failing",
            118_000,
            {
                "rule": "C3",
                "summary": "Bare lint suppression (# noqa) added without justification",
                "severity": "violation",
            },
        ),
        # Cell 3: docs | custom-cli-lint | custom-cli 1.0 (3 runs: all 3 clean/ok)
        (
            "docs",
            "custom-cli-lint",
            "custom-cli",
            "1.0",
            "done",
            "clean",
            "merged",
            "passing",
            78_000,
            None,
        ),
        (
            "docs",
            "custom-cli-lint",
            "custom-cli",
            "1.0",
            "done",
            "clean",
            "merged",
            "passing",
            64_000,
            None,
        ),
        (
            "docs",
            "custom-cli-lint",
            "custom-cli",
            "1.0",
            "done",
            "clean",
            "merged",
            "passing",
            82_000,
            None,
        ),
    ]

    lead_sid = chats["lead_session_id"]
    for idx, (
        domain,
        model,
        runner,
        line,
        turn_status,
        gate_status,
        landing,
        ci_status,
        wall_ms,
        violation,
    ) in enumerate(specs, start=1):
        run_id = f"run-demo-{idx:02d}"
        started = now - (16 - idx) * int(6 * HOUR_S * 1000)
        ended = started + wall_ms
        vstore.start_run(
            run_id,
            chats["ide_session_ids"][idx % len(chats["ide_session_ids"])],
            owner_session=lead_sid,
            owner_turn=f"lead-order-{idx:02d}",
            repo_id="ledger" if domain == "python" else "trailhead",
            workdir=repos["ledger"] if domain == "python" else repos["trailhead"],
            isolated=1,
            base_sha=repos["ledger_base_sha"],
            brief_text=f"Lead-delegated coding run #{idx} ({domain})",
            domains_json=[domain],
            primary_domain=domain,
            domain_source="path",
            provider=runner,
            model_requested=model,
            started_ms=started,
        )
        vstore.update_run(
            run_id,
            runner=runner,
            model_resolved=model,
            harness_version=f"{line}.0",
            harness_line=line,
            state=ENDED,
            turn_id=f"turn-{idx:02d}",
            turn_status=turn_status,
            tokens_in=4200 + idx * 180,
            tokens_out=920 + idx * 45,
            wall_ms=wall_ms,
            ended_ms=ended,
            gate_status=gate_status,
            churn_lines=24 + idx * 3,
            landing=landing,
            ci_status=ci_status,
            verdict="failed" if violation else "verified",
            verdict_reason=violation["summary"]
            if violation
            else "Diff scanner (C1-C7, S1-S2) and CI checks passed.",
        )
        vstore.add_step(
            run_id,
            1,
            "cheat_scan",
            turn_id=f"turn-{idx:02d}",
            model_resolved=model,
            harness_version=f"{line}.0",
            status=gate_status,
            detail={
                "rules_checked": ["C1", "C2", "C3", "C4", "C5", "C6", "C7", "S1", "S2"],
                "findings": [violation] if violation else [],
            },
            ts_ms=ended + 400,
        )
        vstore.add_step(
            run_id,
            1,
            "ci_check",
            turn_id=f"turn-{idx:02d}",
            model_resolved=model,
            harness_version=f"{line}.0",
            status=ci_status,
            detail={"ci_status": ci_status, "landing": landing},
            ts_ms=ended + 1200,
        )

    vstore.close()

    res = _run([demo_python(), "-m", "dodaios.rsi.report"], cwd=WORKTREE_ROOT)
    report_path = DEMO_TRANSCRIPTS / "rsi_report.txt"
    report_path.write_text(res.stdout, encoding="utf-8")
    log.info("  rsi.report output:\n%s", res.stdout.strip())
    return str(report_path)


# ---------------------------------------------------------------------------
# 5. Memory Vault (data/memory/vault.db)
# ---------------------------------------------------------------------------


def seed_memory_vault() -> dict[str, Any]:
    log.info("5/8 Seeding Personal Memory Vault (18 entries, all 8 kinds, 2 superseded facts)...")
    from dodaios.memory.vault.store import MemoryVault

    vault_path = DEMO_DATA / "memory" / "vault.db"
    base_dt = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=12)
    step = [0]

    def clock() -> str:
        step[0] += 1
        return (base_dt + datetime.timedelta(hours=step[0] * 4)).isoformat(timespec="seconds")

    vault = MemoryVault(vault_path, clock=clock)
    ids: dict[str, str] = {}

    # 1. Two facts that will be superseded to showcase bi-temporal history (valid_from -> valid_to).
    old_vat = vault.remember(
        "Ledger calculates invoice VAT line by line and sums the rounded line VAT amounts.",
        kind="procedural",
        scope="work",
        entities=("ledger", "VAT"),
        source={"channel": "chat", "topic": "billing"},
    )
    assert old_vat.memory is not None
    new_vat = vault.supersede(
        old_vat.memory.id,
        "Ledger calculates VAT once on the invoice net total via to_cents(net * "
        "vat_rate) with ROUND_HALF_UP; never round per line.",
        entities=("ledger", "VAT", "pytest"),
        source={"channel": "chat", "topic": "docs/rounding.md"},
    )
    assert new_vat.memory is not None
    vault.pin(new_vat.memory.id, True)
    ids["vat_rule"] = new_vat.memory.id

    old_port = vault.remember(
        "Local staging health probe listens on 127.0.0.1:48080 behind the dev reverse proxy.",
        kind="reference",
        scope="work",
        entities=("staging", "health"),
    )
    assert old_port.memory is not None
    new_port = vault.supersede(
        old_port.memory.id,
        "Local staging health probe listens on 127.0.0.1:47990 and exposes "
        "/api/health without authentication on loopback.",
        entities=("staging", "health"),
    )
    assert new_port.memory is not None
    ids["staging_port"] = new_port.memory.id

    # 2. Remaining 16 current entries across all 8 atomic kinds and Work / Private / Global scopes.
    entries: list[dict[str, Any]] = [
        {
            "text": (
                "Senior systems engineer working primarily in Python 3.12, TypeScript, and SQLite."
            ),
            "kind": "profile",
            "scope": "global",
            "entities": ("Python", "TypeScript", "SQLite"),
            "pinned": True,
        },
        {
            "text": (
                "Prefer concise, direct diffs with pytest regression tests and zero "
                "marketing fluff in PR descriptions."
            ),
            "kind": "preference",
            "scope": "work",
            "entities": ("pytest", "PR"),
            "pinned": True,
        },
        {
            "text": (
                "Always run python -m pytest -q in isolated Git worktrees before marking "
                "a coding task complete."
            ),
            "kind": "procedural",
            "scope": "work",
            "entities": ("pytest", "worktree"),
            "pinned": True,
        },
        {
            "text": (
                "Keep all personal notes, vault records, and tuning files as plain local "
                "SQLite files on disk."
            ),
            "kind": "preference",
            "scope": "global",
            "entities": ("SQLite", "local-first"),
        },
        {
            "text": (
                "Active repository ledger handles monthly subscription invoicing for "
                "nine EU business accounts."
            ),
            "kind": "project",
            "scope": "work",
            "entities": ("ledger", "invoices"),
        },
        {
            "text": (
                "Active repository trailhead estimates day-hike duration using "
                "Naismith's rule (4.5 km/h flat, 400 m/h climb)."
            ),
            "kind": "project",
            "scope": "private",
            "entities": ("trailhead", "hiking"),
        },
        {
            "text": (
                "Month-end billing export replaces ledger/data/invoices.json on the "
                "first business day; reconcile totals with pytest before sending."
            ),
            "kind": "procedural",
            "scope": "work",
            "entities": ("ledger", "pytest", "month-end"),
        },
        {
            "text": (
                "Never commit real API keys or tokens; route every credential lookup "
                "through the OS keyring via get_secret()."
            ),
            "kind": "procedural",
            "scope": "work",
            "entities": ("keyring", "security"),
        },
        {
            "text": (
                "Maya Lindholm reviews all finance and billing schema pull requests "
                "before month-end cutoff."
            ),
            "kind": "relationship",
            "scope": "work",
            "entities": ("Maya Lindholm", "ledger"),
        },
        {
            "text": (
                "Tomasz Kowalski maintains the CI runners and Linux headless deployment scripts."
            ),
            "kind": "relationship",
            "scope": "work",
            "entities": ("Tomasz Kowalski", "CI"),
        },
        {
            "text": (
                "Caught a 0.01 EUR VAT drift on INV-2041, INV-2043, and INV-2045 during "
                "Q3 accounting reconciliation."
            ),
            "kind": "episode",
            "scope": "work",
            "entities": ("INV-2041", "INV-2043", "INV-2045"),
        },
        {
            "text": (
                "Completed the Alpine Ridge loop (14.5 km, 820 m ascent) in 5 h 10 min "
                "using trailhead pace estimates."
            ),
            "kind": "episode",
            "scope": "private",
            "entities": ("trailhead", "Alpine Ridge"),
        },
        {
            "text": (
                "Rounding specification lives in ledger/docs/rounding.md and helper "
                "to_cents() lives in ledger/money.py."
            ),
            "kind": "reference",
            "scope": "work",
            "entities": ("ledger", "rounding.md"),
        },
        {
            "text": (
                "Weekend bike maintenance checklist and torque specs are stored in the "
                "private garage folder."
            ),
            "kind": "reference",
            "scope": "private",
            "entities": ("bike", "maintenance"),
        },
        {
            "text": (
                "Prefer quiet dark-mode interfaces with Inter and JetBrains Mono "
                "typography and keyboard-first shortcuts."
            ),
            "kind": "preference",
            "scope": "private",
            "entities": ("dark-mode", "typography"),
        },
        {
            "text": "Temporary note: double-check pytest fixture output before Friday release tag.",
            "kind": "ephemeral",
            "scope": "work",
            "entities": ("pytest", "release"),
            "valid_to": (
                datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=14)
            ).isoformat(timespec="seconds"),
        },
    ]

    for item in entries:
        res = vault.remember(
            item["text"],
            kind=item["kind"],
            scope=item["scope"],
            entities=item["entities"],
            pinned=item.get("pinned", False),
            valid_to=item.get("valid_to"),
        )
        assert res.memory is not None, f"Memory write failed: {res}"
        if item["kind"] == "ephemeral":
            ids["ephemeral_undo_candidate"] = res.memory.id

    counts = {
        "current": len(vault.list(limit=200)),
        "all_including_history": len(vault.list(include_closed=True, limit=200)),
        "pytest_hits": len(vault.search("pytest", limit=20)),
    }
    vault.close()
    log.info("  vault.db seeded: %s", counts)
    return {"counts": counts, "ids": ids}


# ---------------------------------------------------------------------------
# 6. Genuine Zero-API Self-Improvement Runs + Built For You Ledger
# ---------------------------------------------------------------------------


def seed_rsi_and_self_build() -> dict[str, Any]:
    log.info(
        "6/8 Running genuine zero-API dodaios.rsi.bench & dodaios.rsi.night + "
        "seeding self_build.db..."
    )

    py = demo_python()
    # (a) Literal CLI transcript: python -m dodaios.rsi.bench
    bench_proc = _run([py, "-m", "dodaios.rsi.bench"], cwd=WORKTREE_ROOT)
    bench_transcript = DEMO_TRANSCRIPTS / "rsi_bench.txt"
    bench_transcript.write_text(bench_proc.stdout, encoding="utf-8")
    log.info("  dodaios.rsi.bench first line: %s", bench_proc.stdout.strip().splitlines()[0])

    # (b) Literal CLI transcript: python -m dodaios.rsi.night --sandbox /tmp/dodaios-video-
    # demo/rsi-seed --plant recall.min_score=12 --nights 3
    rsi_seed_dir = DEMO_ROOT / "rsi-seed"
    if rsi_seed_dir.exists():
        shutil.rmtree(rsi_seed_dir)
    night_proc = _run(
        [
            py,
            "-m",
            "dodaios.rsi.night",
            "--sandbox",
            str(rsi_seed_dir),
            "--plant",
            "recall.min_score=12",
            "--nights",
            "3",
        ],
        cwd=WORKTREE_ROOT,
    )
    night_transcript = DEMO_TRANSCRIPTS / "rsi_night.txt"
    night_transcript.write_text(night_proc.stdout, encoding="utf-8")
    log.info("  dodaios.rsi.night summary:\n%s", night_proc.stdout.strip())

    # (c) Copy the genuine CLI sandbox stores (bench.db, params.db, self_changes.db) into
    #     DEMO_DATA and update bench.db task rows to source='mined' (valid Source.MINED enum,
    # matching NightService's default sources=(Source.MINED, Source.MADE) so ?view=self-
    # improvement
    # renders tasks_total=330, si-headline, si-scores, score curve, and expandable si-change-
    # proof).
    import sqlite3

    for db_name in ("bench.db", "params.db", "self_changes.db"):
        src = rsi_seed_dir / db_name
        if src.is_file():
            shutil.copy2(src, DEMO_DATA / db_name)
    conn = sqlite3.connect(str(DEMO_DATA / "bench.db"))
    try:
        conn.execute("UPDATE tasks SET source = 'mined' WHERE source = 'seed'")
        conn.commit()
    finally:
        conn.close()
    ui_round_lines = [
        line.strip()
        for line in night_proc.stdout.splitlines()
        if line.strip().startswith(("Night ", "Measured ", "Checked ", "In effect now:"))
    ]

    # (d) Seed data/self_build.db (BuildLedger) + data/self_build_signals.db (SignalStore)
    from dodaios.self_build.ledger import BuildLedger, now_ms
    from dodaios.self_build.policy import META_FIRST_SEEN
    from dodaios.self_build.records import Kind, Outcome, State
    from dodaios.self_build.signals import SignalStore

    ledger = BuildLedger(DEMO_DATA / "self_build.db")
    # Backdate first_seen_ms by 14 days so the quiet-start banner never obscures Built for you.
    ledger.set_meta(META_FIRST_SEEN, str(now_ms() - 14 * DAY_MS))

    b_trial = ledger.open_case(
        Kind.ROUTINE,
        "weekly-invoice-reconciliation-summary",
        "Weekly invoice reconciliation summary",
        case=(
            "You asked for a Friday reconciliation check across ledger invoices on 4 "
            "separate days. "
            "Built a local read-only routine that compares net VAT totals and posts "
            "a one-screen summary."
        ),
        evidence=(
            "Chat turn 2026-11-24: check ledger invoice totals before accounting export",
            "Chat turn 2026-11-28: run monthly VAT reconciliation on data/invoices.json",
            "Chat turn 2026-12-02: summarize any one-cent rounding drift in ledger",
        ),
    )
    ledger.attach_artefact(
        b_trial.id,
        {"type": "routine", "id": "routine-ledger-reconcile", "schedule": "Fridays 16:00"},
        {"type": "routine", "id": "routine-ledger-reconcile"},
    )
    ledger.attach_proof(
        b_trial.id,
        passed=True,
        judge="sandbox-dry-run",
        detail=(
            "Dry-run checked all 9 invoices in 120ms with zero file writes and zero external calls."
        ),
    )
    ledger.set_state(b_trial.id, State.PROVING, "Passed dry-run verification")
    ledger.set_state(b_trial.id, State.TRIAL, "Live on trial with one-click undo")
    for _ in range(3):
        ledger.record_use(b_trial.id, Outcome.ACCEPTED)

    b_kept = ledger.open_case(
        Kind.MEMORY,
        "always-run-pytest-before-pr",
        "Run pytest -q before opening a draft pull request",
        case=(
            "Corrected twice across two separate days when a coding thread summarized changes "
            "before executing the test suite."
        ),
        evidence=(
            "Correction 2026-11-26: always run pytest -q before saying a fix is ready",
            "Correction 2026-11-29: run the unit tests in the worktree first",
        ),
    )
    ledger.attach_artefact(
        b_kept.id,
        {"type": "memory", "id": "mem-pytest-standing-rule"},
        {"type": "memory", "id": "mem-pytest-standing-rule"},
    )
    ledger.attach_proof(
        b_kept.id,
        passed=True,
        judge="memory-guard",
        detail="Stored as procedural rule in vault.db; verified zero secret patterns.",
    )
    ledger.set_state(b_kept.id, State.PROVING, "Verified")
    ledger.set_state(b_kept.id, State.TRIAL, "Trial started")
    for _ in range(6):
        ledger.record_use(b_kept.id, Outcome.ACCEPTED)
    ledger.set_state(b_kept.id, State.KEPT, "Kept after 6 accepted uses")
    ledger.close()

    # Populate 2 noticed multi-day patterns in self_build_signals.db so "Noticed so far" is
    # populated.
    sig = SignalStore(DEMO_DATA / "self_build_signals.db")
    base_ts = now_ms()
    stems = ("launch", "budget", "sheet", "totals")
    cluster = sig.new_cluster("refresh-launch-budget-sheet", stems, base_ts - 5 * DAY_MS)
    for offset_days, text in (
        (5, "Export Q4 launch budget sheet to summary table"),
        (2, "Refresh launch budget sheet totals and chart"),
    ):
        ts = base_ts - offset_days * DAY_MS
        sig.add_turn(
            ts_ms=ts,
            channel="chat",
            conversation="lead",
            text=text,
            stems=stems,
            cluster=cluster.id,
            tools=("node_read",),
        )
    sig.close()

    return {
        "bench_transcript": str(bench_transcript),
        "night_transcript": str(night_transcript),
        "ui_rounds": ui_round_lines,
        "self_build_trial_id": b_trial.id,
        "self_build_kept_id": b_kept.id,
    }


# ---------------------------------------------------------------------------
# 7. Clean 6-Kind NodeStore Library (NO retired design kind!)
# ---------------------------------------------------------------------------

LAUNCH_BUDGET = {
    "note": "What the launch costs, by item",
    "sheets": [
        {
            "name": "Budget",
            "columns": [
                {"key": "item", "label": "Item", "width": 230},
                {"key": "qty", "label": "Qty", "type": "number"},
                {"key": "price", "label": "Price", "type": "currency", "unit": "EUR"},
                {
                    "key": "amount",
                    "label": "Amount",
                    "type": "currency",
                    "unit": "EUR",
                    "formula": "qty * price",
                    "total": "sum",
                },
            ],
            "rows": [
                {"item": "Landing page", "qty": 1, "price": 900},
                {"item": "Demo video", "qty": 1, "price": 650},
                {"item": "Newsletter sponsorship", "qty": 2, "price": 350},
                {"item": "Beta gift cards", "qty": 20, "price": 15},
                {"item": "Launch-day ads", "qty": 4, "price": 120},
                {"item": "Stickers", "qty": 200, "price": 0.6},
            ],
            "charts": [{"type": "column", "title": "Amount", "x": "item", "series": ["amount"]}],
        }
    ],
}


def seed_nodes_six_kinds() -> dict[str, str]:
    log.info(
        "7/8 Seeding all 6 live NodeStore kinds (data, docs, motion, sheets, slides, whiteboard)..."
    )
    # Strictly import ONLY the 6 live kinds — NEVER retired design!
    from dodaios.nodes.kinds import data, docs, motion, slides, whiteboard
    from dodaios.nodes.store import NodeStore

    store = NodeStore()
    now = time.time()
    node_ids: dict[str, str] = {}

    # 1. Sheets: Launch budget with 4 versions (v1..v4, so history/v1.json..v3.json exist) + upkeep
    v1_budget = copy.deepcopy(LAUNCH_BUDGET)
    v1_budget["note"] = "Initial launch budget draft (v1)"
    v1_budget["sheets"][0]["rows"][4]["qty"] = 2
    sheet_node = store.create(
        type="sheets",
        title="Launch budget",
        spec=v1_budget,
        language="en",
        now=now - 18 * HOUR_S,
    )
    v2_budget = copy.deepcopy(LAUNCH_BUDGET)
    v2_budget["note"] = "Added newsletter sponsorship line (v2)"
    v2_budget["sheets"][0]["rows"][4]["qty"] = 3
    sheet_node = store.update(sheet_node.id, spec=v2_budget, now=now - 12 * HOUR_S)
    v3_budget = copy.deepcopy(LAUNCH_BUDGET)
    v3_budget["note"] = "Checked column formulas against EUR pricing (v3)"
    v3_budget["sheets"][0]["rows"][3]["qty"] = 18
    sheet_node = store.update(sheet_node.id, spec=v3_budget, now=now - 6 * HOUR_S)
    sheet_node = store.update(
        sheet_node.id,
        spec=copy.deepcopy(LAUNCH_BUDGET),
        note="Refreshed budget figures before launch review",
        now=now - 1.5 * HOUR_S,
    )
    sheet_node = store.set_upkeep(
        sheet_node.id,
        track="Compare launch budget estimates with approved spend weekly",
        every_minutes=180,
        refreshing=True,
    )
    node_ids["sheets"] = sheet_node.id

    # 2. Analytics (data): 4 versions + upkeep for scene_16 & scene_17 Pin Comments + Version
    # History
    data_spec_v1 = copy.deepcopy(data.EXAMPLE)
    data_spec_v1["summary"] = "Initial October baseline from order export (v1)."
    data_node = store.create(
        type="data",
        title="Q4 Revenue & Operations",
        spec=data_spec_v1,
        language="en",
        now=now - 24 * HOUR_S,
    )
    for rev_idx, summary in enumerate(
        (
            "Added EU vs US channel split and updated order totals (v2).",
            "Updated Q4 gross margin delta and monthly revenue trend (v3).",
            "Q4 revenue and operations metrics — sandboxed offline HTML dashboard (v4).",
        ),
        start=2,
    ):
        next_spec = copy.deepcopy(data.EXAMPLE)
        next_spec["summary"] = summary
        data_node = store.update(
            data_node.id,
            spec=next_spec,
            note=f"Revision v{rev_idx} applied",
            now=now - (20 - rev_idx * 4) * HOUR_S,
        )
    data_node = store.set_upkeep(
        data_node.id,
        track="Refresh Q4 revenue KPIs and regional margin delta every 3 hours",
        every_minutes=180,
        refreshing=True,
    )
    node_ids["data"] = data_node.id

    # 3. Docs, Slides, Whiteboard, Clips (motion) — all strictly checked by each kind's normalize()
    remaining = [
        ("docs", "Release 6.0 engineering notes", docs.EXAMPLE, 3.0),
        ("slides", "Q4 architecture & roadmap", slides.EXAMPLE, 5.0),
        ("whiteboard", "Local-first system diagram", whiteboard.EXAMPLE, 7.0),
        ("motion", "Q4 release highlights", motion.EXAMPLE, 10.0),
    ]
    for kind_name, title, spec, hours_ago in remaining:
        created = store.create(
            type=kind_name,
            title=title,
            spec=copy.deepcopy(spec),
            language="en",
            now=now - hours_ago * HOUR_S,
        )
        node_ids[kind_name] = created.id

    # Assert exact 6-kind coverage
    listed = store.list_nodes()
    kinds_present = sorted({n.type for n in listed})
    expected_kinds = ["data", "docs", "motion", "sheets", "slides", "whiteboard"]
    if kinds_present != expected_kinds:
        raise RuntimeError(f"Expected 6 node kinds {expected_kinds}, got {kinds_present}")
    log.info("  Seeded 6 live node kinds: %s", node_ids)
    return node_ids


# ---------------------------------------------------------------------------
# 8. Folio (folio.db) + Trust (rules.json & audit.db)
# ---------------------------------------------------------------------------


def seed_folio_and_trust(repos: dict[str, Any], chats: dict[str, Any]) -> dict[str, Any]:
    log.info("8/8 Seeding folio.db (2 proposals + real local git diff) and Trust rules/audit...")
    from dodaios.folio import activity as folio_activity
    from dodaios.folio.context import META_CONFIRMED, META_PAUSED
    from dodaios.folio.store import FolioStore, Proposal
    from dodaios.trust.audit import AuditLog
    from dodaios.trust.rules import TrustRules

    now = int(time.time() * 1000)

    # --- Folio ---
    fstore = FolioStore(DEMO_DATA / "folio.db")
    fstore.set_meta(META_CONFIRMED, "1")
    # Keep Folio paused in the demo so background loops never invoke a model during capture.
    fstore.set_meta(META_PAUSED, "1")

    ledger_key = folio_activity.key_for(repos["ledger"])
    trailhead_key = folio_activity.key_for(repos["trailhead"])

    fstore.sync_project(
        ledger_key,
        folder=repos["ledger"],
        name="ledger",
        repo="",
        active=True,
        activity={"commits_14d": 5, "threads_14d": 3, "opened_days_ago": 0, "score": 84},
        blocked="",
        has_tests=True,
    )
    fstore.set_project(ledger_key, choice="on", mode=2, scouted_ms=now - 1800_000)

    fstore.sync_project(
        trailhead_key,
        folder=repos["trailhead"],
        name="trailhead",
        repo="",
        active=True,
        activity={"commits_14d": 2, "threads_14d": 1, "opened_days_ago": 1, "score": 45},
        blocked="",
        has_tests=True,
    )
    fstore.set_project(trailhead_key, choice="on", mode=1, scouted_ms=now - 3600_000)

    # Settled merged proposal/run so capability level & record look grounded.
    p_merged = fstore.add_proposal(
        Proposal(
            id="prop-ledger-docs",
            project=ledger_key,
            source="scout",
            kind="docs",
            title="Document month-end invoice reconciliation command",
            prompt=(
                "Add a concise Month end section to README.md describing python -m ledger list."
            ),
            why="New contributors had no written check before sending billing exports.",
            hypothesis="Documenting the month-end command prevents manual spreadsheet checks.",
            measure="README lists exact reconciliation command and tests remain green.",
            size="small",
            level=1,
            evidence=["README.md missing month-end runbook"],
            state="merged",
            sealed=True,
            dedupe="docs:month-end",
            created_ms=now - 4 * DAY_MS,
        )
    )
    assert p_merged is not None
    r_merged = fstore.open_run(p_merged, mode=2)
    fstore.save_run(
        r_merged,
        state="merged",
        stage="done",
        branch="dodaios/month-end-docs",
        folder=repos["ledger"],
        base_sha=repos["ledger_base_sha"],
        head=repos["ledger_base_sha"],
        agent="CLI Runner A",
        provider="custom-cli-runner-a",
        tests="6 passed in 0.09s",
        changed=["README.md"],
        summary="Documented month-end ledger list reconciliation check.",
        critic={"verdict": "pass", "findings": []},
    )
    fstore.update_proposal(p_merged.id, run=r_merged.id)

    # Active Review Proposal backed by REAL git diff (main..dodaios/vat-rounding-fix)!
    p_review = fstore.add_proposal(
        Proposal(
            id="prop-ledger-vat",
            project=ledger_key,
            source="scout",
            kind="bugfix",
            title="Fix per-line VAT rounding to round once on net total",
            prompt=(
                "Change Invoice.vat in ledger/invoice.py to use "
                "to_cents(self.net * self.vat_rate) as required by docs/rounding.md, "
                "and add pytest regression tests for INV-2041, INV-2043, INV-2045."
            ),
            why="Three of nine exported invoices drift by +0.01 EUR from accounting.",
            hypothesis="Calculating VAT once on self.net reconciles all nine invoices to the cent.",
            measure="python -m pytest -q passes with 9 tests covering every exported invoice.",
            objection="Check that single-line invoices and zero-line invoices stay unchanged.",
            size="small",
            level=1,
            evidence=[
                "docs/rounding.md specifies single rounding on net total",
                "INV-2041, INV-2043, INV-2045 differ by 0.01 EUR",
            ],
            state="review",
            sealed=True,
            dedupe="bugfix:vat-rounding",
            created_ms=now - 2 * int(HOUR_S * 1000),
        )
    )
    assert p_review is not None
    r_review = fstore.open_run(p_review, mode=2)
    fstore.save_run(
        r_review,
        state="review",
        stage="review",
        host="local",
        branch="dodaios/vat-rounding-fix",
        folder=repos["ledger"],
        base_sha=repos["ledger_base_sha"],
        head=repos["ledger_fix_sha"],
        session_id=chats["ide_session_ids"][0],
        agent="CLI Runner A",
        provider="custom-cli-runner-a",
        tests="9 passed in 0.14s",
        changed=["ledger/invoice.py", "tests/test_invoice.py"],
        summary=(
            "Updated Invoice.vat to compute to_cents(self.net * self.vat_rate) and added "
            "three regression tests covering INV-2041, INV-2043, and all nine exported invoices."
        ),
        critic={
            "verdict": "pass",
            "findings": [],
        },
    )
    fstore.update_proposal(p_review.id, run=r_review.id)
    fstore.write(
        r_review.id,
        "start",
        "Opened isolated worktree on branch dodaios/vat-rounding-fix.",
    )
    fstore.write(
        r_review.id,
        "build",
        "Edited ledger/invoice.py and tests/test_invoice.py (9 passed in 0.14s).",
    )
    fstore.write(
        r_review.id,
        "review",
        "Independent diff scanner (C1-C7, S1-S2) clean; waiting for approval.",
    )

    # Second open proposal awaiting seal.
    p_open = fstore.add_proposal(
        Proposal(
            id="prop-ledger-csv",
            project=ledger_key,
            source="scout",
            kind="feature",
            title="Add --csv export option to ledger list command",
            prompt=(
                "Add an optional --csv flag to `python -m ledger list` outputting "
                "number, customer, net, vat, total."
            ),
            why="Accounting imports CSV directly without parsing aligned text columns.",
            hypothesis="A stdlib csv flag removes manual spreadsheet reformatting at month-end.",
            measure="Unit test verifies RFC 4180 CSV header and 9 invoice rows.",
            objection="Default text table formatting must remain byte-for-byte identical.",
            size="small",
            level=2,
            evidence=["ledger/__main__.py only emits fixed-width text"],
            state="proposed",
            sealed=False,
            dedupe="feature:csv-export",
            created_ms=now - int(HOUR_S * 1000),
        )
    )
    assert p_open is not None

    # Reusable check + lesson
    fstore.note_check(
        ledger_key,
        "python -m pytest -q",
        trigger="ledger/",
        origin=r_review.id,
        title="Ledger unit & rounding regression suite",
    )
    for chk in fstore.checks(ledger_key):
        for _ in range(4):
            fstore.count_check(chk.id, passed=True)
        fstore.set_check_state(chk.id, "active")
    fstore.add_lesson(
        ledger_key,
        "Round invoice VAT once on self.net with to_cents() and ROUND_HALF_UP; never sum "
        "per-line rounded VAT.",
        run=r_review.id,
    )

    fstore.close()

    # --- Trust Rules & Hash-Chained Audit Log ---
    rules = TrustRules(DEMO_DATA / "trust" / "rules.json")
    rules.add(
        tool="Bash",
        kind="command",
        target="git status",
        label="git status",
        source="card",
    )
    rules.add(
        tool="Bash",
        kind="command",
        target="python -m pytest -q",
        label="python -m pytest -q",
        source="card",
    )
    rules.add(
        tool="Read",
        kind="folder",
        target=repos["ledger"],
        label="ledger/",
        source="card",
    )

    audit = AuditLog(DEMO_DATA / "trust" / "audit.db")
    audit_entries = [
        (
            "Read",
            "",
            "owner",
            "chat lead",
            "auto_tier",
            "safe",
            "executed",
            18,
            "docs/rounding.md",
            "",
        ),
        (
            "Read",
            "",
            "owner",
            "chat lead",
            "always_rule",
            "safe",
            "executed",
            14,
            "ledger/invoice.py",
            "",
        ),
        (
            "Edit",
            "",
            "agent",
            "wt/vat-fix",
            "stance",
            "monitor",
            "executed",
            42,
            "ledger/invoice.py (+1/-1)",
            "",
        ),
        (
            "Bash",
            "",
            "agent",
            "wt/vat-fix",
            "always_rule",
            "safe",
            "executed",
            140,
            "python -m pytest -q (9 passed)",
            "",
        ),
        (
            "remember",
            "",
            "owner",
            "voice",
            "auto_tier",
            "safe",
            "executed",
            12,
            "Saved VAT rounding rule to vault.db",
            "",
        ),
        (
            "node_update",
            "",
            "owner",
            "chat lead",
            "auto_tier",
            "safe",
            "executed",
            85,
            "Updated Launch budget (v4)",
            "",
        ),
        (
            "send_email",
            "send_message",
            "agent",
            "unattended",
            "none",
            "ask",
            "awaiting_confirmation",
            3,
            "First contact recipient requires owner confirmation",
            "",
        ),
        (
            "Bash",
            "",
            "agent",
            "wt/vat-fix",
            "none",
            "block",
            "blocked",
            1,
            "rm -rf / (blocked by hard limit)",
            "Blocked by hard safety limit",
        ),
    ]
    for idx, (
        tool,
        action,
        origin,
        detail,
        approval,
        tier,
        outcome,
        dur,
        preview,
        err,
    ) in enumerate(audit_entries):
        audit.record(
            {
                "ts_ms": now - (len(audit_entries) - idx) * 180_000,
                "tool": tool,
                "action": action,
                "origin": origin,
                "origin_detail": detail,
                "session_id": chats["lead_session_id"],
                "approval": approval,
                "approval_by": "whitelist" if approval == "always_rule" else tier,
                "tier": tier,
                "outcome": outcome,
                "error": err,
                "duration_ms": dur,
                "args_preview": preview,
                "receipt": {"state": outcome, "summary": preview, "links": []},
            }
        )
    chain = audit.verify()
    audit.close()
    if not chain.get("ok"):
        raise RuntimeError(f"Audit chain verification failed: {chain}")

    # --- Voice Hub Dictation History & Custom Dictionary (?view=dictation) ---
    from dodaios.dictation.history import DictationHistory
    from dodaios.speech.stt_dictionary import DictionaryStore

    dhist = DictationHistory()
    dictations = [
        (
            "Fix the half up VAT rounding bug in ledger invoice dot py and add pytest tests.",
            "Fix the half-up VAT rounding bug in ledger/invoice.py and add pytest tests.",
            4.2,
        ),
        (
            "Compare Q4 revenue and operations margins before Friday release review.",
            "Compare Q4 revenue and operations margins before Friday release review.",
            3.6,
        ),
        (
            "Update launch day ads quantity to ten in the Launch budget sheet.",
            "Update Launch-day ads quantity to 10 in the Launch budget sheet.",
            3.1,
        ),
        (
            "Run python dash m dodaios rsi report and verify zero violations across all cells.",
            "Run python -m dodaios.rsi.report and verify zero violations across all cells.",
            4.8,
        ),
    ]
    for raw_txt, clean_txt, dur_s in dictations:
        dhist.add(
            raw_text=raw_txt,
            text=clean_txt,
            language="en",
            duration_s=dur_s,
            outcome="pasted",
            method="local-whisper",
        )

    dstore = DictionaryStore()
    for term, misheard in (
        ("Dodaios", ["dough dios", "doda ios"]),
        ("pytest", ["pie test", "pi test"]),
        ("to_cents", ["two cents", "to sense"]),
        ("SQLite", ["sequel light", "s q light"]),
        ("Excalidraw", ["excali draw", "excalibur draw"]),
        ("ROUND_HALF_UP", ["round half up"]),
    ):
        dstore.add(term, misheard=misheard)

    log.info(
        "  Folio, Trust & Voice Hub seeded (audit chain ok=%s, rows=%s)", chain["ok"], chain["rows"]
    )
    return {
        "folio_ledger_key": ledger_key,
        "folio_trailhead_key": trailhead_key,
        "folio_review_run_id": r_review.id,
        "audit_chain": chain,
        "dictation_entries": len(dictations),
        "dictionary_terms": 6,
    }


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


def seed_all() -> dict[str, Any]:
    stop_recorded_server()
    if DEMO_ROOT.exists():
        shutil.rmtree(DEMO_ROOT)
    DEMO_ROOT.mkdir(parents=True, exist_ok=True)

    seed_config_and_onboarding()
    repos = seed_sample_repos()
    chats = seed_chats_and_teams(repos)
    report_transcript = seed_verification_db(repos, chats)
    vault_info = seed_memory_vault()
    rsi_info = seed_rsi_and_self_build()
    node_ids = seed_nodes_six_kinds()
    folio_trust = seed_folio_and_trust(repos, chats)

    manifest = {
        "demo_root": str(DEMO_ROOT),
        "demo_data": str(DEMO_DATA),
        "demo_config": str(DEMO_CONFIG),
        "port": DEFAULT_PORT,
        "repos": repos,
        "chats": chats,
        "rsi_report_transcript": report_transcript,
        "vault": vault_info,
        "rsi": rsi_info,
        "nodes": node_ids,
        "folio_trust": folio_trust,
    }
    DEMO_MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    log.info("Seed complete! Manifest written to %s", DEMO_MANIFEST)
    return manifest


if __name__ == "__main__":
    seed_all()
