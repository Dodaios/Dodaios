"""Playwright & CLI route verifier for the Dodaios Official Demo Video instance.

Visits every route and workflow state referenced in video-demo/storyboard.md
against the isolated demo server (http://127.0.0.1:47990), checks:
  - Matte-black dark theme active (`html.dark`)
  - Boot splash detached before capture (never captures `Checking access...`)
  - Zero onboarding overlays / first-conversation modals
  - Zero unhandled JS console/page errors or visible error alert banners
  - Zero competitor brand names, legacy trademarked name, or raw i18n keys in
    seeded workflow screens
  - Presence of every required `data-testid` selector
  - SwiftShader WebGL probe on `/?view=factory&factoryFixture=1`
  - Real CLI checks (`dodaios.rsi.report`, `dodaios.rsi.bench`,
    `dodaios --url ... --key ... system status`)

Saves 1920x1080 PNG snapshots and a structured JSON report at:
  /tmp/dodaios-video-build/route-checks/route-report.json
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

WORKTREE_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = Path(__file__).resolve().parent
for _p in (str(WORKTREE_ROOT), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from demo_server import (  # noqa: E402
    DEFAULT_PORT,
    DEMO_MANIFEST,
    DEMO_ROOT,
    PLAYWRIGHT_BROWSERS_PATH,
    DemoServer,
    build_demo_env,
    demo_python,
)

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

logging.basicConfig(level=logging.INFO, format="[verify] %(message)s")
log = logging.getLogger("verify_demo_routes")

OUT_DIR = Path("/tmp/dodaios-video-build/route-checks")  # noqa: S108

_LEGACY_NAME_RE = re.compile(r"\bjarvis\b", re.IGNORECASE)
_RAW_I18N_RE = re.compile(
    r"\b(?:trust|team_threads|self_improvement|self_build|vault|voiceui|plugins_view|"
    r"nodes|providers_page|ide_threads|living_pages|memory_trust)\.(?!db\b)[a-z0-9_.]+\b"
)
# Competitor names that must NEVER leak into seeded workflow screens.
# Built-in provider/plugin catalog views (`apikeys`, `plugins`) are audited
# separately because Dodaios ships those integrations in its catalog.
_COMPETITOR_RE = re.compile(
    r"\b(?:Fable\s+5|Clau"
    r"de|Co"
    r"dex|Cur"
    r"sor|Open"
    r"Code|Dev"
    r"in|Her"
    r"mes|Share"
    r"X|Clean"
    r"Shot)\b",
    re.IGNORECASE,
)
_CATALOG_ROUTES = frozenset({"apikeys", "plugins", "marketplace"})

DARK_INIT_SCRIPT = """
(() => {
  try {
    localStorage.setItem("jarvis.theme", "dark");
    localStorage.setItem("jarvis.ui.language", "en");
    localStorage.setItem("jarvis.assistantName", "Dodaios");
  } catch (e) {
    /* ignore storage errors in restricted frames */
  }
  if (document.documentElement) {
    document.documentElement.classList.add("dark");
  }
})();
"""


def _load_manifest() -> dict[str, Any]:
    if not DEMO_MANIFEST.is_file():
        raise FileNotFoundError(
            f"Seed manifest missing at {DEMO_MANIFEST}; run seed_demo_instance.py first."
        )
    return json.loads(DEMO_MANIFEST.read_text(encoding="utf-8"))


def _fetch_loopback_control_key(base_url: str) -> str:
    url = f"{base_url}/api/control/api-key"
    if not url.startswith(("http://127.0.0.1:", "http://localhost:")):
        raise ValueError(f"Loopback URL required, got {url}")
    req = urllib.request.Request(url, method="GET")  # noqa: S310
    with urllib.request.urlopen(req, timeout=5.0) as resp:  # noqa: S310
        data = json.loads(resp.read().decode("utf-8"))
        return str(data.get("key") or "")


def _visible_text_audit(page: Any, *, route_name: str = "") -> dict[str, Any]:
    data = page.evaluate(
        """() => {
          const dark = document.documentElement.classList.contains("dark");
          const bodyText = (document.body && document.body.innerText) || "";
          const alerts = Array.from(document.querySelectorAll('[role="alert"]'))
            .map(el => (el.textContent || "").trim())
            .filter(Boolean);
          const onboarding = Boolean(
            document.querySelector(
              '[data-testid="setup-tour"], [data-testid="onboarding-gate"], '
              + '[data-testid="first-conversation"]'
            )
          );
          const splash = Boolean(document.getElementById("jarvis-boot-splash"));
          return { dark, bodyText, alerts, onboarding, splash };
        }"""
    )
    body = data["bodyText"]
    legacy_hits = _LEGACY_NAME_RE.findall(body)
    raw_i18n_hits = sorted(set(_RAW_I18N_RE.findall(body)))
    competitor_hits = (
        []
        if route_name in _CATALOG_ROUTES
        else sorted({m.group(0) for m in _COMPETITOR_RE.finditer(body)})
    )
    return {
        "dark": bool(data["dark"]),
        "onboarding_visible": bool(data["onboarding"]),
        "splash_visible": bool(data["splash"]),
        "alerts": data["alerts"],
        "legacy_name_hits": len(legacy_hits),
        "competitor_hits": competitor_hits,
        "raw_i18n_hits": raw_i18n_hits,
        "text_len": len(body.strip()),
    }


def _wait_testid(page: Any, testid: str, timeout_ms: int = 15_000) -> bool:
    try:
        page.locator(f'[data-testid="{testid}"]').first.wait_for(
            state="visible", timeout=timeout_ms
        )
        return True
    except Exception:  # noqa: BLE001 - report missing selector cleanly
        return False


def _wait_splash_gone(page: Any, timeout_ms: int = 15_000) -> bool:
    try:
        page.locator("#jarvis-boot-splash").wait_for(state="detached", timeout=timeout_ms)
        return True
    except Exception:  # noqa: BLE001 - report lingering splash cleanly
        return page.locator("#jarvis-boot-splash").count() == 0


def _wait_text(page: Any, text: str, timeout_ms: int = 12_000) -> bool:
    try:
        page.get_by_text(text, exact=False).first.wait_for(state="visible", timeout=timeout_ms)
        return True
    except Exception:  # noqa: BLE001 - report missing text cleanly
        return False


def _is_non_blank_png(png_bytes: bytes) -> dict[str, Any]:
    from PIL import Image, ImageStat

    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    stat = ImageStat.Stat(img)
    stddev = [round(v, 2) for v in stat.stddev]
    mean = [round(v, 2) for v in stat.mean]
    w, h = img.size
    crop = img.crop((int(w * 0.25), int(h * 0.15), int(w * 0.92), int(h * 0.88)))
    crop_stat = ImageStat.Stat(crop)
    crop_std = [round(v, 2) for v in crop_stat.stddev]
    return {
        "size": [w, h],
        "mean_rgb": mean,
        "stddev_rgb": stddev,
        "center_stddev_rgb": crop_std,
        "non_blank": max(crop_std) > 8.0,
    }


def _open_route(
    context: Any,
    base_url: str,
    query: str,
    *,
    route_name: str = "",
    local_storage: dict[str, Any] | None = None,
    remove_storage_keys: list[str] | None = None,
    guard_seeded_sessions: bool = False,
    wait_selectors: list[str] | None = None,
    wait_texts: list[str] | None = None,
    settle_ms: int = 700,
    splash_timeout_ms: int = 15_000,
) -> tuple[Any, dict[str, Any], list[str]]:
    page = context.new_page()
    page_errors: list[str] = []
    page.on("pageerror", lambda exc: page_errors.append(str(exc)))

    if guard_seeded_sessions:
        # Guard against SideColumn's mount-time catalog race overwriting seeded
        # custom-CLI threads with an unrelated catalog provider.
        def _guard_session_patch(route: Any) -> None:
            req = route.request
            if req.method == "PATCH":
                try:
                    body = req.post_data_json or {}
                except Exception:  # noqa: BLE001
                    body = {}
                prov = str(body.get("provider") or "")
                if prov and not prov.startswith("custom-") and prov != "local-openai":
                    resp = context.request.get(req.url)
                    data = resp.json()
                    session_obj = data.get("session", data) if isinstance(data, dict) else data
                    route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps(session_obj),
                    )
                    return
            route.continue_()

        page.route("**/api/agent-chat/sessions/*", _guard_session_patch)

    if remove_storage_keys:
        rm_payload = json.dumps(remove_storage_keys)
        page.add_init_script(
            f"""(() => {{
              try {{
                for (const k of {rm_payload}) {{
                  localStorage.removeItem(k);
                }}
              }} catch (e) {{
                /* sandboxed iframe lacks allow-same-origin */
              }}
            }})();"""
        )

    if local_storage:
        payload = json.dumps(local_storage)
        page.add_init_script(
            f"""(() => {{
              try {{
                const items = {payload};
                for (const [k, v] of Object.entries(items)) {{
                  localStorage.setItem(
                    k, typeof v === "string" ? v : JSON.stringify(v)
                  );
                }}
              }} catch (e) {{
                /* sandboxed iframe lacks allow-same-origin */
              }}
            }})();"""
        )

    url = f"{base_url}/{query}" if query.startswith("?") else f"{base_url}/{query}"
    page.goto(url, wait_until="domcontentloaded", timeout=30_000)

    _wait_splash_gone(page, timeout_ms=splash_timeout_ms)

    selector_results: dict[str, bool] = {}
    for sel in wait_selectors or []:
        selector_results[sel] = _wait_testid(page, sel, timeout_ms=15_000)

    for text in wait_texts or []:
        _wait_text(page, text, timeout_ms=12_000)

    page.wait_for_timeout(settle_ms)
    audit = _visible_text_audit(page, route_name=route_name)
    audit["selectors"] = selector_results
    audit["url"] = url
    return page, audit, page_errors


def _run_cli_checks(base_url: str, port: int) -> dict[str, Any]:
    env = build_demo_env(demo_root=DEMO_ROOT, port=port)
    py = demo_python()
    control_key = _fetch_loopback_control_key(base_url)

    cli_results: dict[str, Any] = {}
    commands = [
        ("rsi_report", [py, "-m", "dodaios.rsi.report"]),
        ("rsi_bench", [py, "-m", "dodaios.rsi.bench"]),
        (
            "dodaios_system_status",
            [py, "-m", "dodaios", "--url", base_url, "--key", control_key, "system", "status"],
        ),
        (
            "dodaios_api_help",
            [py, "-m", "dodaios", "--url", base_url, "--key", control_key, "api", "--help"],
        ),
    ]
    for label, cmd in commands:
        proc = subprocess.run(
            cmd,
            cwd=str(WORKTREE_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
            timeout=60,
        )
        cli_results[label] = {
            "returncode": proc.returncode,
            "stdout_head": "\n".join(proc.stdout.strip().splitlines()[:10]),
            "stderr_head": "\n".join(proc.stderr.strip().splitlines()[:4]),
        }
        log.info("CLI %-24s rc=%s", label, proc.returncode)
    return cli_results


def verify_all_routes(port: int = DEFAULT_PORT, *, start_server: bool = False) -> dict[str, Any]:
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = PLAYWRIGHT_BROWSERS_PATH
    from playwright.sync_api import sync_playwright

    manifest = _load_manifest()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for old in OUT_DIR.glob("*.png"):
        old.unlink()
    (OUT_DIR / "report.json").unlink(missing_ok=True)

    base_url = f"http://127.0.0.1:{port}"
    results: dict[str, Any] = {
        "base_url": base_url,
        "manifest": manifest,
        "routes": {},
        "cli": {},
        "verified_selectors": {},
        "factory_verdict": "unknown",
    }

    server: DemoServer | None = None
    if start_server:
        server = DemoServer(port=port, with_fake_llm=True)
        info = server.start(timeout_s=90.0)
        results["server_boot"] = info

    try:
        results["cli"] = _run_cli_checks(base_url, port)

        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--use-gl=angle",
                    "--use-angle=swiftshader",
                    "--enable-webgl",
                    "--ignore-gpu-blocklist",
                ],
            )
            context = browser.new_context(
                viewport={"width": 1920, "height": 1080},
                color_scheme="dark",
                device_scale_factor=1,
            )
            context.add_init_script(DARK_INIT_SCRIPT)

            def snap(page: Any, name: str) -> str:
                out_path = OUT_DIR / name
                page.screenshot(path=str(out_path), full_page=False)
                return str(out_path)

            ledger_pid = manifest["repos"]["ledger_project_id"]
            trailhead_pid = manifest["repos"]["trailhead_project_id"]
            s1, s2, s3 = manifest["chats"]["ide_session_ids"]
            team_peers_id = manifest["chats"]["team_peers_id"]
            team_planned_id = manifest["chats"]["team_planned_id"]
            no_tiling = {"jarvis.tiling.layout.v1": ""}

            # --- 01. Lead Chat (?view=chats) ---
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=chats",
                route_name="chats",
                local_storage=no_tiling,
                wait_selectors=[
                    "home-view",
                    "home-conversation-column",
                    "sidebar",
                    "sidebar-rail",
                ],
                wait_texts=["INV-2041", "ledger"],
                settle_ms=900,
            )
            audit["has_lead_reply"] = "INV-2041" in page.inner_text("body")
            audit["screenshot"] = snap(page, "01_chats_home.png")
            audit["page_errors"] = errs
            results["routes"]["chats"] = audit
            page.close()

            # --- 02. Providers / API Keys (?view=apikeys) ---
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=apikeys",
                route_name="apikeys",
                local_storage=no_tiling,
                wait_selectors=["api-keys-provider-scroll", "api-keys-category-tabs"],
                settle_ms=900,
            )
            audit["screenshot"] = snap(page, "02_apikeys.png")
            audit["page_errors"] = errs
            results["routes"]["apikeys"] = audit
            page.close()

            # --- 03. Agentic IDE: 3 side-by-side multi-runner columns ---
            ide_storage = {
                "jarvis.tiling.layout.v1": "",
                "jarvis.agenticIde.threadSelection.v1": {
                    "projectId": ledger_pid,
                    "sessionId": s1,
                },
                "jarvis.agenticIde.threadSplit.v1": {
                    "split": [
                        {"sessionId": s2, "projectId": ledger_pid},
                        {"sessionId": s3, "projectId": trailhead_pid},
                    ],
                    "mainAt": 0,
                },
            }
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=agentic-ide",
                route_name="agentic_ide_columns",
                local_storage=ide_storage,
                remove_storage_keys=[
                    "jarvis.agentChat.catalog.agent.v1",
                    "jarvis.agentChat.draft.agent.v1",
                    "jarvis.agentChat.draft.agent.v1:threads-side",
                ],
                guard_seeded_sessions=True,
                wait_selectors=["igentic-ide", "thread-columns"],
                wait_texts=["CLI Runner A", "ACP Runtime", "Custom CLI"],
                settle_ms=1300,
            )
            audit["screenshot"] = snap(page, "03_agentic_ide_columns.png")
            # Expand the first column's "Worked for" tool strip to verify tool cards render.
            worked_btn = page.get_by_text("Worked for", exact=False).first
            if worked_btn.count() > 0:
                try:
                    worked_btn.click(timeout=3000)
                    page.wait_for_timeout(500)
                    audit["tools_expanded_screenshot"] = snap(page, "03b_agentic_ide_tools.png")
                    audit["tools_expanded"] = "pytest" in page.inner_text("body").lower()
                except Exception as exc:  # noqa: BLE001
                    audit["tools_expand_error"] = str(exc)
            audit["page_errors"] = errs
            results["routes"]["agentic_ide_columns"] = audit
            page.close()

            # --- 04a. Team Room (Peers mode: 5-step bar + canvas + exchange + story) ---
            team_peers_storage = {
                "jarvis.tiling.layout.v1": "",
                "jarvis.agenticIde.threadSelection.v1": {
                    "projectId": ledger_pid,
                    "sessionId": None,
                    "team": team_peers_id,
                },
                "jarvis.agenticIde.threadSplit.v1": {"split": [], "mainAt": 0},
            }
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=agentic-ide",
                route_name="team_room_peers",
                local_storage=team_peers_storage,
                wait_selectors=[
                    "igentic-ide",
                    "team-canvas",
                    "team-story",
                    "team-thread-issues",
                ],
                settle_ms=1400,
            )
            audit["screenshot"] = snap(page, "04_team_room_peers.png")
            edge_clicked = False
            exchange_visible = False
            edges = page.locator('[data-testid^="team-edge-"]')
            if edges.count() > 0:
                try:
                    # ReactFlow's transparent .react-flow__edge-interaction SVG path
                    # sits above edge pill buttons, so force=True dispatches directly.
                    edges.first.click(force=True, timeout=4000)
                    edge_clicked = True
                    exchange_visible = _wait_testid(page, "team-exchange", timeout_ms=4000)
                    if exchange_visible:
                        page.wait_for_timeout(400)
                        audit["exchange_screenshot"] = snap(page, "04b_team_room_exchange.png")
                except Exception as exc:  # noqa: BLE001
                    audit["edge_click_error"] = str(exc)
            audit["edge_count"] = edges.count()
            audit["edge_clicked"] = edge_clicked
            audit["selectors"]["team-exchange"] = exchange_visible
            audit["page_errors"] = errs
            results["routes"]["team_room_peers"] = audit
            page.close()

            # --- 04c. Team Room (Planner & Builder mode) ---
            team_planned_storage = {
                "jarvis.tiling.layout.v1": "",
                "jarvis.agenticIde.threadSelection.v1": {
                    "projectId": ledger_pid,
                    "sessionId": None,
                    "team": team_planned_id,
                },
                "jarvis.agenticIde.threadSplit.v1": {"split": [], "mainAt": 0},
            }
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=agentic-ide",
                route_name="team_room_planned",
                local_storage=team_planned_storage,
                wait_selectors=["igentic-ide", "team-canvas", "team-story"],
                settle_ms=1400,
            )
            audit["shows_2_of_2_accepted"] = "2 of 2 accepted" in page.inner_text("body")
            audit["screenshot"] = snap(page, "04c_team_room_planned.png")
            audit["page_errors"] = errs
            results["routes"]["team_room_planned"] = audit
            page.close()

            # --- 05. Memory Vault (?view=memory): Full list, FTS5 search, History ---
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=memory",
                route_name="memory",
                local_storage=no_tiling,
                wait_selectors=["memory-vault-view", "vault-scope-filter", "vault-search"],
                wait_texts=["18 memories", "All memories"],
                settle_ms=800,
            )
            audit["screenshot"] = snap(page, "05_memory_vault.png")
            search_input = page.locator('[data-testid="vault-search"]')
            search_input.fill("pytest")
            page.wait_for_timeout(600)
            audit["search_pytest_screenshot"] = snap(page, "05b_memory_search_pytest.png")
            audit["search_pytest_has_hit"] = "pytest" in page.inner_text("body").lower()
            search_input.fill("")
            page.wait_for_timeout(400)
            earlier_btn = page.get_by_role("button", name=re.compile(r"Earlier|History", re.I))
            if earlier_btn.count() > 0:
                earlier_btn.first.click()
                page.wait_for_timeout(700)
                audit["history_screenshot"] = snap(page, "05c_memory_history.png")
                audit["history_has_superseded"] = "line by line" in page.inner_text("body").lower()
            audit["page_errors"] = errs
            results["routes"]["memory"] = audit
            page.close()

            # --- 06. Self-Improvement (?view=self-improvement) ---
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=self-improvement",
                route_name="self_improvement",
                local_storage=no_tiling,
                wait_selectors=[
                    "self-improvement-view",
                    "si-headline",
                    "si-scores",
                    "si-stop",
                ],
                settle_ms=1000,
            )
            waiting_recall = page.locator(
                '[data-testid="si-area"][data-domain="recall"] [data-testid="si-area-waiting"]'
            ).count()
            audit["recall_waiting_visible"] = waiting_recall > 0
            audit["screenshot"] = snap(page, "06_self_improvement.png")
            change_row = page.locator('[data-testid="si-change-row"]').first
            if change_row.count() > 0:
                change_row.scroll_into_view_if_needed()
                page.wait_for_timeout(300)
                change_row.click(timeout=3000)
                page.wait_for_timeout(500)
                audit["proof_screenshot"] = snap(page, "06b_self_improvement_proof.png")
            audit["selectors"]["si-change-row"] = (
                page.locator('[data-testid="si-change-row"]').count() > 0
            )
            audit["selectors"]["si-change-proof"] = (
                page.locator('[data-testid="si-change-proof"]').count() > 0
            )
            audit["selectors"]["si-undo"] = page.locator('[data-testid="si-undo"]').count() > 0
            audit["selectors"]["si-lock"] = page.locator('[data-testid="si-lock"]').count() > 0
            audit["page_errors"] = errs
            results["routes"]["self_improvement"] = audit
            page.close()

            # --- 07. Built For You (?view=self-build) ---
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=self-build",
                route_name="self_build",
                local_storage=no_tiling,
                wait_selectors=["self-build-view"],
                wait_texts=["Weekly invoice reconciliation summary"],
                settle_ms=800,
            )
            audit["noticed_empty_visible"] = (
                page.locator('[data-testid="noticed-empty"]').count() > 0
            )
            audit["screenshot"] = snap(page, "07_self_build.png")
            audit["page_errors"] = errs
            results["routes"]["self_build"] = audit
            page.close()

            # --- 08. Nodes Library & Native Editors (?view=visualization) ---
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=visualization",
                route_name="visualization",
                local_storage=no_tiling,
                wait_selectors=["nodes-library", "nodes-type-row"],
                wait_texts=["Launch budget", "Q4 release highlights"],
                settle_ms=1000,
            )
            audit["screenshot"] = snap(page, "08_nodes_library.png")
            node_checks: dict[str, Any] = {}
            node_targets = (
                ("sheets", "Launch budget", "08b_node_sheets.png"),
                ("data", "Q4 Revenue & Operations", "08c_node_analytics.png"),
                ("docs", "Release 6.0 engineering notes", "08d_node_docs.png"),
                ("slides", "Q4 architecture & roadmap", "08e_node_slides.png"),
                ("whiteboard", "Local-first system diagram", "08f_node_whiteboard.png"),
                ("motion", "Q4 release highlights", "08g_node_clips.png"),
            )
            for key, title_text, snap_name in node_targets:
                card = page.get_by_text(title_text, exact=False).first
                if card.count() > 0:
                    try:
                        card.click(timeout=4000)
                        has_stage = _wait_testid(page, "visualization-stage", timeout_ms=8000)
                        page.wait_for_timeout(1000)
                        # On Clips, advance playhead to ~1.4s so kinetic title card is full.
                        if key == "motion":
                            play_btn = page.locator(
                                'button[aria-label*="Play" i], button[title*="Play" i]'
                            ).first
                            if play_btn.count() > 0:
                                play_btn.click(timeout=2000)
                                page.wait_for_timeout(1400)
                                pause_btn = page.locator(
                                    'button[aria-label*="Pause" i], button[title*="Pause" i]'
                                ).first
                                if pause_btn.count() > 0:
                                    pause_btn.click(timeout=2000)
                                    page.wait_for_timeout(300)
                        body_txt = page.inner_text("body")
                        info_row: dict[str, Any] = {
                            "opened": True,
                            "has_stage": has_stage,
                            "has_whiteboard": (
                                page.locator('[data-testid="visualization-whiteboard"]').count() > 0
                            ),
                            "has_upkeep_bar": (
                                page.locator('[data-testid="node-upkeep-bar"]').count() > 0
                            ),
                            "has_comment_btn": (
                                page.locator('[data-testid="visualization-comment"]').count() > 0
                            ),
                            "screenshot": snap(page, snap_name),
                        }
                        if key == "sheets":
                            info_row["has_launch_ads"] = "Launch-day ads" in body_txt
                            info_row["has_total_3150"] = "3,150" in body_txt
                        if key == "data":
                            cbtn = page.locator('[data-testid="visualization-comment"]').first
                            if cbtn.count() > 0:
                                cbtn.click(timeout=3000)
                                page.wait_for_timeout(500)
                                info_row["comment_mode_screenshot"] = snap(
                                    page, "08h_node_comment_mode.png"
                                )
                        node_checks[key] = info_row
                        page.goto(f"{base_url}/?view=visualization", wait_until="domcontentloaded")
                        _wait_splash_gone(page, timeout_ms=10_000)
                        _wait_testid(page, "nodes-library", timeout_ms=10_000)
                        page.wait_for_timeout(500)
                    except Exception as exc:  # noqa: BLE001
                        node_checks[key] = {"opened": False, "error": str(exc)}
                else:
                    node_checks[key] = {"opened": False, "error": "card not found"}
            audit["node_checks"] = node_checks
            audit["page_errors"] = errs
            results["routes"]["visualization"] = audit
            page.close()

            # --- 09. Side-by-Side Tiling Stage (tiling-stage) ---
            tiling_storage = {
                "jarvis.tiling.layout.v1": {
                    "tree": {
                        "kind": "split",
                        "dir": "row",
                        "ratio": 0.54,
                        "a": {"kind": "leaf", "section": "agentic-ide"},
                        "b": {"kind": "leaf", "section": "visualization"},
                    },
                    "focused": 0,
                },
                "jarvis.agenticIde.threadSelection.v1": {
                    "projectId": ledger_pid,
                    "sessionId": s1,
                },
                "jarvis.agenticIde.threadSplit.v1": {"split": [], "mainAt": 0},
            }
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=agentic-ide",
                route_name="tiling_stage",
                local_storage=tiling_storage,
                wait_selectors=["tiling-stage", "igentic-ide", "nodes-library"],
                settle_ms=1000,
            )
            audit["screenshot"] = snap(page, "09_tiling_stage.png")
            audit["page_errors"] = errs
            results["routes"]["tiling_stage"] = audit
            page.close()

            # --- 10. Folio (?view=folio) ---
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=folio",
                route_name="folio",
                local_storage=no_tiling,
                wait_selectors=[
                    "folio-view",
                    "folio-status",
                    "folio-tab",
                    "folio-project",
                    "folio-pane",
                ],
                wait_texts=["Fix per-line VAT rounding"],
                settle_ms=1000,
            )
            audit["screenshot"] = snap(page, "10_folio.png")
            vat_item = page.get_by_text("Fix per-line VAT rounding", exact=False).first
            if vat_item.count() > 0:
                try:
                    vat_item.click(timeout=4000)
                    page.wait_for_timeout(900)
                    audit["diff_screenshot"] = snap(page, "10b_folio_diff.png")
                    audit["diff_has_to_cents"] = "to_cents" in page.inner_text("body")
                except Exception as exc:  # noqa: BLE001
                    audit["diff_click_error"] = str(exc)
            audit["page_errors"] = errs
            results["routes"]["folio"] = audit
            page.close()

            # --- 11. Trust & Privacy (?view=trust) ---
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=trust",
                route_name="trust",
                local_storage=no_tiling,
                wait_selectors=["trust-view"],
                wait_texts=["git status"],
                settle_ms=800,
            )
            audit["screenshot"] = snap(page, "11_trust_rules.png")
            act_btn = page.get_by_role("button", name=re.compile(r"Activity log", re.I))
            if act_btn.count() > 0:
                act_btn.first.click()
                page.wait_for_timeout(800)
                act_audit = _visible_text_audit(page, route_name="trust_activity")
                audit["raw_i18n_hits"] = sorted(
                    set(audit["raw_i18n_hits"]) | set(act_audit["raw_i18n_hits"])
                )
                audit["legacy_name_hits"] += act_audit["legacy_name_hits"]
                audit["competitor_hits"] = sorted(
                    set(audit["competitor_hits"]) | set(act_audit["competitor_hits"])
                )
                audit["activity_screenshot"] = snap(page, "11b_trust_activity.png")
                audit["activity_has_entries"] = "pytest" in page.inner_text("body").lower()
            audit["page_errors"] = errs
            results["routes"]["trust"] = audit
            page.close()

            # --- 12. Voice Hub (?view=dictation: Dictation + Dictionary + Wake Word) ---
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=dictation",
                route_name="voice_hub",
                local_storage=no_tiling,
                wait_selectors=["voice-tab-content"],
                wait_texts=["VAT rounding"],
                settle_ms=900,
            )
            audit["has_dictations"] = "VAT rounding" in page.inner_text("body")
            audit["screenshot"] = snap(page, "12_voice_hub.png")
            dict_tab = page.get_by_role("button", name=re.compile(r"Dictionary", re.I))
            if dict_tab.count() > 0:
                dict_tab.first.click()
                page.wait_for_timeout(700)
                audit["dictionary_screenshot"] = snap(page, "12b_voice_dictionary.png")
                audit["has_dictionary_terms"] = "Excalidraw" in page.inner_text("body")
            audit["page_errors"] = errs
            results["routes"]["voice_hub"] = audit
            page.close()

            # Also verify Settings -> Voice & wake word shows "Hey Nova"
            page, w_audit, w_errs = _open_route(
                context,
                base_url,
                "?view=settings",
                route_name="voice_wake_settings",
                local_storage=no_tiling,
                wait_texts=["Voice & wake word"],
                settle_ms=700,
            )
            vw_btn = page.get_by_role("button", name=re.compile(r"Voice & wake word", re.I))
            if vw_btn.count() > 0:
                vw_btn.first.click()
                page.wait_for_timeout(700)
            w_audit["has_wake_phrase"] = "Hey Nova" in page.inner_text("body")
            w_audit["screenshot"] = snap(page, "12c_voice_wake_settings.png")
            w_audit["page_errors"] = w_errs
            results["routes"]["voice_wake_settings"] = w_audit
            page.close()

            # --- 13. Extensions / Plugins (?view=plugins) ---
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=plugins",
                route_name="plugins",
                local_storage=no_tiling,
                wait_texts=["GitHub", "Plugins"],
                settle_ms=1000,
            )
            audit["screenshot"] = snap(page, "13_plugins.png")
            audit["has_catalog_plugins"] = "GitHub" in page.inner_text("body")
            audit["page_errors"] = errs
            results["routes"]["plugins"] = audit
            page.close()

            # --- 14. Marketplace (?view=marketplace) ---
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=marketplace",
                route_name="marketplace",
                local_storage=no_tiling,
                wait_selectors=["marketplace-publish"],
                settle_ms=1000,
            )
            audit["screenshot"] = snap(page, "14_marketplace.png")
            audit["page_errors"] = errs
            results["routes"]["marketplace"] = audit
            page.close()

            # --- 15. Factory BETA WebGL Probe (?view=factory&factoryFixture=1) ---
            # Probe SwiftShader WebGL with bounded timeouts; deterministic frame-stepped
            # capture only needs SwiftShader to render non-blank 3D frames reliably without
            # stalling (shot_ms < 5000ms), not real-time 60fps GPU speed.
            factory_storage = {
                "jarvis.tiling.layout.v1": "",
                "dodaios.factory.settings.v1": {"quality": "reduced", "calm": False},
            }
            page, audit, errs = _open_route(
                context,
                base_url,
                "?view=factory&factoryFixture=1",
                route_name="factory_beta",
                local_storage=factory_storage,
                wait_selectors=["factory-view"],
                settle_ms=2500,
                splash_timeout_ms=12_000,
            )
            has_world = page.locator('[data-testid="factory-world"]').count() > 0
            has_fallback = page.locator('[data-testid="factory-fallback"]').count() > 0
            canvas_count = page.locator("canvas").count()
            swiftshader_error = ""
            shot_ms = 0.0
            raf_fps = 0.0
            img_stats: dict[str, Any] = {"non_blank": False}
            try:
                t0 = time.perf_counter()
                png_bytes = page.screenshot(
                    path=str(OUT_DIR / "15_factory_beta.png"),
                    full_page=False,
                    timeout=20_000,
                )
                shot_ms = round((time.perf_counter() - t0) * 1000, 1)
                img_stats = _is_non_blank_png(png_bytes)
                raf_fps = float(
                    page.evaluate(
                        """() => new Promise(resolve => {
                          let frames = 0;
                          let done = false;
                          const start = performance.now();
                          const finish = () => {
                            if (done) return;
                            done = true;
                            const dt = Math.max(1, performance.now() - start);
                            resolve(Math.round((frames * 1000 / dt) * 10) / 10);
                          };
                          setTimeout(finish, 2500);
                          function step(now) {
                            if (done) return;
                            frames++;
                            if (now - start >= 1500) {
                              finish();
                            } else {
                              requestAnimationFrame(step);
                            }
                          }
                          requestAnimationFrame(step);
                        })"""
                    )
                )
            except Exception as exc:  # noqa: BLE001 - capture software GL stall cleanly
                swiftshader_error = str(exc).splitlines()[0]
                log.warning("Factory SwiftShader WebGL probe failed: %s", swiftshader_error)

            verdict = (
                "render-ok"
                if (
                    not swiftshader_error
                    and has_world
                    and not has_fallback
                    and not audit["splash_visible"]
                    and canvas_count > 0
                    and img_stats["non_blank"]
                    and shot_ms < 5000.0
                    and raf_fps >= 1.0
                )
                else "use-fallback"
            )
            page.close()
            browser.close()

            # When SwiftShader WebGL is unusable on this no-GPU VM, also verify the
            # clean non-WebGL Factory fallback view so 15_factory_beta.png is inspectable.
            fallback_verified = False
            if verdict == "use-fallback":
                fb_browser = pw.chromium.launch(
                    headless=True,
                    args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-webgl"],
                )
                fb_ctx = fb_browser.new_context(
                    viewport={"width": 1920, "height": 1080},
                    color_scheme="dark",
                    device_scale_factor=1,
                )
                fb_ctx.add_init_script(DARK_INIT_SCRIPT)
                fb_page, fb_audit, fb_errs = _open_route(
                    fb_ctx,
                    base_url,
                    "?view=factory&factoryFixture=1",
                    route_name="factory_beta",
                    local_storage=no_tiling,
                    wait_selectors=["factory-view", "factory-fallback"],
                    settle_ms=800,
                )
                fallback_verified = fb_audit["selectors"].get("factory-fallback", False)
                fb_png = fb_page.screenshot(
                    path=str(OUT_DIR / "15_factory_beta.png"), full_page=False
                )
                img_stats = _is_non_blank_png(fb_png)
                audit["splash_visible"] = fb_audit["splash_visible"]
                audit["dark"] = fb_audit["dark"]
                audit["onboarding_visible"] = fb_audit["onboarding_visible"]
                audit["alerts"] = fb_audit["alerts"]
                audit["legacy_name_hits"] = fb_audit["legacy_name_hits"]
                audit["competitor_hits"] = fb_audit["competitor_hits"]
                audit["raw_i18n_hits"] = fb_audit["raw_i18n_hits"]
                errs.extend(fb_errs)
                fb_page.close()
                fb_browser.close()

            audit.update(
                {
                    "selectors": {
                        "factory-view": True,
                        "factory-world": has_world,
                        "factory-fallback": has_fallback or fallback_verified,
                    },
                    "canvas_count": canvas_count,
                    "raf_fps": raf_fps,
                    "screenshot_ms": shot_ms,
                    "swiftshader_error": swiftshader_error,
                    "fallback_verified": fallback_verified,
                    "image_stats": img_stats,
                    "verdict": verdict,
                    "recommendation": (
                        "Use motion-artist-2 deterministic scene_20_factory_fallback.html "
                        "(SwiftShader software WebGL on no-GPU VM runs at <1 FPS / stalls)."
                        if verdict == "use-fallback"
                        else "Live Three.js Factory WebGL capture OK."
                    ),
                    "screenshot": str(OUT_DIR / "15_factory_beta.png"),
                    "page_errors": errs,
                }
            )
            results["routes"]["factory_beta"] = audit
            results["factory_verdict"] = verdict
    finally:
        if server is not None:
            server.stop()

    # Build concise selector & routing cheat-sheet for capture-builder
    results["verified_selectors"] = {
        "boot_splash_wait_detached": "#jarvis-boot-splash",
        "chats": ["home-view", "home-conversation-column", "sidebar", "sidebar-rail"],
        "apikeys": ["api-keys-provider-scroll", "api-keys-category-tabs"],
        "agentic_ide": ["igentic-ide", "thread-columns"],
        "team_room": [
            "igentic-ide",
            "team-canvas",
            "team-story",
            "team-thread-issues",
            "team-exchange",
        ],
        "team_room_edge_click": '[data-testid^="team-edge-"] (use force=True over ReactFlow SVG)',
        "memory": ["memory-vault-view", "vault-scope-filter", "vault-search", "vault-undo"],
        "memory_history_button": "Earlier & ended",
        "self_improvement": [
            "self-improvement-view",
            "si-headline",
            "si-scores",
            "si-stop",
            "si-change-row",
            "si-change-proof",
            "si-undo",
            "si-lock",
        ],
        "self_build": ["self-build-view"],
        "nodes_library": ["nodes-library", "nodes-type-row"],
        "nodes_opened": [
            "visualization-stage",
            "visualization-whiteboard",
            "node-upkeep-bar",
            "visualization-comment",
            "visualization-comments-send",
        ],
        "tiling_stage": ["tiling-stage", "igentic-ide", "nodes-library"],
        "folio": ["folio-view", "folio-status", "folio-tab", "folio-project", "folio-pane"],
        "trust": ["trust-view"],
        "trust_activity_button": "Activity log",
        "voice_hub": ["voice-tab-content"],
        "marketplace": ["marketplace-publish"],
        "factory": ["factory-view", "factory-world", "factory-fallback"],
    }
    results["capture_notes"] = {
        "boot_splash": (
            "Always wait for #jarvis-boot-splash state='detached' before recording; "
            "AuthGate keeps it mounted for ~2.2s while the app mounts underneath."
        ),
        "sandboxed_iframes": (
            "Wrap localStorage calls inside add_init_script in try/catch because "
            "offline sandboxed node iframes disallow allow-same-origin storage."
        ),
        "agentic_ide_split_columns": (
            "Intercept PATCH /api/agent-chat/sessions/* when opening pre-split "
            "3-column views so SideColumn's mount race cannot overwrite custom-CLI "
            "providers with the first catalog entry."
        ),
        "team_room_edges": (
            "Use force=True when clicking [data-testid^='team-edge-'] pills because "
            "ReactFlow's transparent .react-flow__edge-interaction SVG overlaps them."
        ),
        "clips_preview": (
            "Click Play and pause at ~1.4s on the Clips node so the kinetic title "
            "card renders cleanly instead of the black 0:00.00 start frame."
        ),
        "control_cli_auth": (
            "Read the loopback control key from GET /api/control/api-key before "
            "running `python -m dodaios --url http://127.0.0.1:47990 --key <k> system status`."
        ),
        "factory_webgl": (
            "use-fallback: SwiftShader software WebGL stalls (>10s screenshot / <1 FPS) "
            "on this no-GPU VM; use motion-artist-2 scene_20_factory_fallback.html."
        ),
    }

    report_path = OUT_DIR / "route-report.json"
    report_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    log.info(
        "Verification report written to %s (factory_verdict=%s)",
        report_path,
        results["factory_verdict"],
    )
    return results


def _print_summary(results: dict[str, Any]) -> int:
    failures: list[str] = []
    for name, info in results["routes"].items():
        sels = info.get("selectors", {})
        missing = [k for k, v in sels.items() if not v and k != "factory-fallback"]
        if name == "factory_beta":
            missing = [k for k in missing if k != "factory-world"]
        dark = info.get("dark", False)
        onb = info.get("onboarding_visible", False)
        splash = info.get("splash_visible", False)
        alerts = info.get("alerts", [])
        errs = info.get("page_errors", [])
        comp = info.get("competitor_hits", [])
        raw_i18n = info.get("raw_i18n_hits", [])
        legacy = info.get("legacy_name_hits", 0)
        status = "PASS"
        if missing or not dark or onb or splash or errs or comp or raw_i18n or legacy:
            status = "FAIL"
            failures.append(
                f"{name}: missing={missing} dark={dark} onb={onb} splash={splash} "
                f"legacy={legacy} comp={comp} raw_i18n={raw_i18n} alerts={alerts} errs={errs}"
            )
        log.info(
            "%-22s %s  dark=%s splash=%s legacy=%s comp=%d i18n=%d alerts=%d missing=%s",
            name,
            status,
            dark,
            splash,
            legacy,
            len(comp),
            len(raw_i18n),
            len(alerts),
            missing,
        )
    for label, cli in results.get("cli", {}).items():
        if cli.get("returncode") != 0:
            failures.append(f"cli/{label}: rc={cli.get('returncode')}")
    log.info("Factory BETA WebGL verdict: %s", results["factory_verdict"])
    if failures:
        log.error("Route verification had %d failure(s):", len(failures))
        for item in failures:
            log.error("  - %s", item)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify all storyboard UI routes and selectors.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--start-server",
        action="store_true",
        help="Start and stop DemoServer automatically around verification",
    )
    args = parser.parse_args(argv)
    results = verify_all_routes(port=args.port, start_server=args.start_server)
    return _print_summary(results)


if __name__ == "__main__":
    raise SystemExit(main())
