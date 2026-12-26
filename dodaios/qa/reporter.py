"""Structured QA report writer (JSON, Markdown, and self-contained HTML)."""

from __future__ import annotations

import html
import json
from pathlib import Path

from dodaios.qa.models import QARunReport, ScenarioReport, TurnReport


def write_report(report: QARunReport, out_dir: Path) -> dict[str, Path]:
    """Write report.json, report.md, and report.html into ``out_dir``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "report.json"
    md_path = out_dir / "report.md"
    html_path = out_dir / "report.html"

    json_path.write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    md_path.write_text(render_markdown(report), encoding="utf-8")
    html_path.write_text(render_html(report), encoding="utf-8")
    return {"json": json_path, "markdown": md_path, "html": html_path}


def render_markdown(report: QARunReport) -> str:
    """Render a concise Markdown QA report with latency, tool-diff, and failures."""
    s = report.summary()
    lines = [
        f"# Dodaios QA Report — `{report.run_id}`",
        "",
        f"- **Mode:** `{report.mode}` | **Providers:** `{', '.join(report.providers)}`",
        f"- **Started:** `{report.started_at}` | **Ended:** `{report.ended_at}`",
        f"- **Summary:** **{s['passed']} PASS**, **{s['failed']} FAIL**, {s['skipped']} SKIP "
        f"(total {s['total']}) | Latency p50={s['p50_ms']} ms, p95={s['p95_ms']} ms",
        "",
        "| Scenario | Surface | Provider | Status | Duration | Notes |",
        "|---|---|---|---|---|---|",
    ]
    for res in report.results:
        status = "SKIP" if res.skipped else ("PASS" if res.passed else "FAIL")
        note = res.skip_reason or res.error or _first_failure(res)
        lines.append(
            f"| `{res.scenario_id}` | {res.surface} | {res.provider} | **{status}** "
            f"| {res.duration_ms:.0f} ms | {note} |"
        )

    failed = [r for r in report.results if not r.skipped and not r.passed]
    if failed:
        lines.extend(["", "## Failure Details", ""])
        for res in failed:
            lines.extend(_render_failure_md(res))
    return "\n".join(lines) + "\n"


def _first_failure(res: ScenarioReport) -> str:
    for turn in res.turns:
        if turn.failures:
            return turn.failures[0]
    return "ok"


def _render_failure_md(res: ScenarioReport) -> list[str]:
    out = [f"### `{res.scenario_id}` ({res.surface} / {res.provider})"]
    if res.error:
        out.append(f"- **Runtime error:** `{res.error}`")
    for turn in res.turns:
        if turn.passed:
            continue
        out.append(f"- **Turn {turn.turn_index}:** user=`{turn.user}`")
        out.append(f"  - reply: `{turn.reply[:300]}`")
        out.append(
            f"  - latency: total={turn.total_ms:.0f} ms, ttfa={turn.ttfa_ms or 0:.0f} ms"
        )
        out.append(
            f"  - tools: called={turn.tools_called}, expected={turn.expected_tools}, "
            f"missing={turn.missing_tools}, forbidden={turn.forbidden_tools_hit}"
        )
        if turn.screenshot_path:
            out.append(f"  - screenshot: `{turn.screenshot_path}`")
        for reason in turn.failures:
            out.append(f"  - **FAIL:** {reason}")
    out.append("")
    return out


def render_html(report: QARunReport) -> str:
    """Render a self-contained HTML dashboard for quick visual inspection."""
    s = report.summary()
    rows = "\n".join(_html_row(r) for r in report.results)
    details = "\n".join(
        _html_failure_card(r) for r in report.results if not r.skipped and not r.passed
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Dodaios QA Report — {html.escape(report.run_id)}</title>
<style>
  body {{
    font-family: system-ui, -apple-system, sans-serif;
    margin: 24px; color: #e6edf3; background: #0d1117;
  }}
  h1, h2, h3 {{ margin: 0 0 12px; }}
  .meta {{ color: #8b949e; margin-bottom: 16px; }}
  .kpi {{ display: flex; gap: 12px; margin-bottom: 20px; flex-wrap: wrap; }}
  .card {{
    background: #161b22; border: 1px solid #30363d;
    border-radius: 8px; padding: 12px 16px;
  }}
  .pass {{ color: #3fb950; font-weight: 700; }}
  .fail {{ color: #f85149; font-weight: 700; }}
  .skip {{ color: #d29922; font-weight: 700; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 24px; }}
  th, td {{
    border-bottom: 1px solid #30363d; padding: 8px 10px;
    text-align: left; font-size: 14px;
  }}
  th {{ color: #8b949e; }}
  pre {{
    background: #0d1117; border: 1px solid #30363d;
    padding: 10px; border-radius: 6px; overflow-x: auto;
  }}
</style>
</head>
<body>
  <h1>Dodaios QA Report — {html.escape(report.run_id)}</h1>
  <div class="meta">
    Mode: {html.escape(report.mode)} |
    Providers: {html.escape(", ".join(report.providers))} |
    {html.escape(report.started_at)}
  </div>
  <div class="kpi">
    <div class="card"><span class="pass">{s["passed"]} PASS</span></div>
    <div class="card"><span class="fail">{s["failed"]} FAIL</span></div>
    <div class="card"><span class="skip">{s["skipped"]} SKIP</span></div>
    <div class="card">p50: {s["p50_ms"]} ms</div>
    <div class="card">p95: {s["p95_ms"]} ms</div>
  </div>
  <table>
    <thead><tr><th>Scenario</th><th>Surface</th><th>Provider</th><th>Status</th><th>Duration</th><th>Note</th></tr></thead>
    <tbody>{rows}</tbody>
  </table>
  {f"<h2>Failure Details</h2>{details}" if details else ""}
</body>
</html>
"""


def _html_row(res: ScenarioReport) -> str:
    cls = "skip" if res.skipped else ("pass" if res.passed else "fail")
    label = "SKIP" if res.skipped else ("PASS" if res.passed else "FAIL")
    note = res.skip_reason or res.error or _first_failure(res)
    return (
        f"<tr><td><code>{html.escape(res.scenario_id)}</code></td>"
        f"<td>{html.escape(res.surface)}</td>"
        f"<td>{html.escape(res.provider)}</td>"
        f"<td class='{cls}'>{label}</td>"
        f"<td>{res.duration_ms:.0f} ms</td>"
        f"<td>{html.escape(note)}</td></tr>"
    )


def _html_failure_card(res: ScenarioReport) -> str:
    blocks = []
    if res.error:
        blocks.append(f"<p class='fail'>Runtime error: {html.escape(res.error)}</p>")
    for turn in res.turns:
        if not turn.passed:
            blocks.append(_html_turn_block(turn))
    title = (
        f"{html.escape(res.scenario_id)} "
        f"({html.escape(res.surface)} / {html.escape(res.provider)})"
    )
    return (
        f"<div class='card' style='margin-bottom:16px'>"
        f"<h3>{title}</h3>"
        f"{''.join(blocks)}</div>"
    )


def _html_turn_block(turn: TurnReport) -> str:
    reasons = "".join(f"<li class='fail'>{html.escape(f)}</li>" for f in turn.failures)
    shot = (
        f"<p>Screenshot: <code>{html.escape(turn.screenshot_path)}</code></p>"
        if turn.screenshot_path
        else ""
    )
    return (
        f"<div><strong>Turn {turn.turn_index}:</strong> {html.escape(turn.user)}"
        f"<pre>{html.escape(turn.reply[:600])}</pre>"
        f"<p>Tools called: <code>{html.escape(str(turn.tools_called))}</code> | "
        f"Missing: <code>{html.escape(str(turn.missing_tools))}</code> | "
        f"Latency: {turn.total_ms:.0f} ms</p>"
        f"{shot}<ul>{reasons}</ul></div>"
    )
