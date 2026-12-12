"""Dodaios end-to-end QA harness (Live Call, Chat, and Dev WebView UI)."""

from dodaios.qa.evaluator import evaluate_turn
from dodaios.qa.models import QARunReport, Scenario, ScenarioReport, ScenarioTurn, TurnReport
from dodaios.qa.reporter import render_html, render_markdown, write_report
from dodaios.qa.runner import run_suite, run_suite_sync
from dodaios.qa.scenarios import load_scenarios

__all__ = [
    "QARunReport",
    "Scenario",
    "ScenarioReport",
    "ScenarioTurn",
    "TurnReport",
    "evaluate_turn",
    "load_scenarios",
    "render_html",
    "render_markdown",
    "run_suite",
    "run_suite_sync",
    "write_report",
]
