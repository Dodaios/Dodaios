"""Per-runner model-window catalogs and on-disk session context/usage readers.

Every coding CLI stores its own session history and model metadata in its own
format. Keeping the per-runner readers in one dedicated module lets
``context_window.py``, ``usage_watch.py`` and ``cli_usage_index.py`` share one
verified parser per CLI without bloating ``context_window.py`` or duplicating
protobuf / rollout / SQLite decoding.

All readers are strictly read-only, never spawn a subprocess, and degrade to
``None`` on missing or unreadable files.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

from dodaios.agent_chat.usage_telemetry import (
    is_plausible_context,
    normalize_usage,
    usage_context_tokens,
)
from dodaios.costs.agy_protobuf import parse_agy_gen_metadata

log = logging.getLogger(__name__)

_TAIL_BYTES: Final[int] = 2 * 1024 * 1024
_DB_TIMEOUT_S: Final[float] = 1.0

_OPENCODE_CACHE_LOCK = threading.Lock()
_OPENCODE_MODELS_CACHE: dict[str, tuple[int, int, dict[str, int]]] = {}

_KIMI_MAX_CONTEXT_RE = re.compile(r"^\s*max_context_size\s*=\s*(\d+)", re.MULTILINE)
_KIMI_MODEL_SECTION_RE = re.compile(r'^\s*\[models\."([^"]+)"\]', re.MULTILINE)


def _sqlite_uri(path: Path) -> str:
    return f"file:{quote(path.as_posix(), safe='/:')}?mode=ro"


def _safe_id(vendor_session: str) -> str:
    sid = str(vendor_session or "").strip()
    if not sid or any(ch in sid for ch in ("/", "\\", "*", "?", "[", "]")):
        return ""
    return sid


def _tail_jsonl(path: Path, max_bytes: int = _TAIL_BYTES) -> list[dict[str, Any]]:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes))
            data = handle.read()
    except OSError:  # missing or rotating transcript degrades to no reading
        return []
    lines = data.splitlines()[1 if len(data) >= max_bytes else 0 :]
    rows: list[dict[str, Any]] = []
    for raw in lines:
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeDecodeError):  # skip partial tail line mid-write
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


# ----------------------------------------------------------- model window caches


def codex_model_window(model: str, env: Mapping[str, str] | None = None) -> int | None:
    """Effective context window from Codex's ``models_cache.json``."""
    if not model:
        return None
    homes = _codex_homes("", env)
    wanted = model.strip().lower()
    for home in homes:
        path = home / "models_cache.json"
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):  # cache may be mid-rewrite; try next home
            continue
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list):
            continue
        for entry in models:
            if not isinstance(entry, dict):
                continue
            slug = str(entry.get("slug") or entry.get("id") or "").strip().lower()
            if slug != wanted:
                continue
            ctx = entry.get("context_window")
            if isinstance(ctx, int | float) and ctx > 0:
                pct = entry.get("effective_context_window_percent")
                if isinstance(pct, int | float) and 0 < pct <= 100:
                    return int(round(int(ctx) * (float(pct) / 100.0)))
                return int(ctx)
    return None


def _grok_cache_match(wanted: str, entries: list[Any]) -> int | None:
    stripped = wanted[:-6] if wanted.endswith("-build") else ""
    fallback: int | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        raw_info = entry.get("info")
        info = raw_info if isinstance(raw_info, dict) else entry
        ctx = info.get("context_window")
        if not (isinstance(ctx, int | float) and ctx > 0):
            continue
        ids = {
            str(info.get("id") or "").strip().lower(),
            str(info.get("model") or "").strip().lower(),
        }
        if wanted in ids:
            return int(ctx)
        if stripped and stripped in ids and fallback is None:
            fallback = int(ctx)
    return fallback


def grok_model_window(model: str, env: Mapping[str, str] | None = None) -> int | None:
    """Context window from Grok Build's ``models_cache.json``."""
    if not model:
        return None
    wanted = model.strip().lower()
    for home in _grok_homes("", env):
        path = home / "models_cache.json"
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):  # cache may be mid-rewrite; try next home
            continue
        models = data.get("models") if isinstance(data, dict) else None
        entries = (
            list(models.values())
            if isinstance(models, dict)
            else (models if isinstance(models, list) else [])
        )
        hit = _grok_cache_match(wanted, entries)
        if hit is not None:
            return hit
    return None


def _load_opencode_windows(path: Path) -> dict[str, int]:
    try:
        st = path.stat()
    except OSError:  # cache file absent or vanished between checks
        return {}
    key = os.path.normcase(str(path))
    with _OPENCODE_CACHE_LOCK:
        cached = _OPENCODE_MODELS_CACHE.get(key)
        if cached and cached[0] == st.st_size and cached[1] == st.st_mtime_ns:
            return cached[2]
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):  # unreadable or half-written cache returns empty table
        return {}
    table: dict[str, int] = {}
    if isinstance(raw, dict):
        for pid, prov in raw.items():
            if not isinstance(prov, dict):
                continue
            models = prov.get("models")
            if not isinstance(models, dict):
                continue
            for mid, spec in models.items():
                if not isinstance(spec, dict):
                    continue
                limit = spec.get("limit")
                ctx = limit.get("context") if isinstance(limit, dict) else None
                if isinstance(ctx, int | float) and ctx > 0:
                    table[f"{pid}/{mid}".lower()] = int(ctx)
                    table.setdefault(str(mid).lower(), int(ctx))
    with _OPENCODE_CACHE_LOCK:
        _OPENCODE_MODELS_CACHE[key] = (st.st_size, st.st_mtime_ns, table)
    return table


def opencode_model_window(model: str, env: Mapping[str, str] | None = None) -> int | None:
    """Context window from OpenCode's cached ``models.json``."""
    if not model:
        return None
    xdg_cache = (env or os.environ).get("XDG_CACHE_HOME", "").strip()
    roots = [Path(xdg_cache).expanduser() / "opencode"] if xdg_cache else []
    roots.append(Path.home() / ".cache" / "opencode")
    wanted = model.strip().lower()
    bare = wanted.split("/", 1)[1] if "/" in wanted else wanted
    for root in roots:
        path = root / "models.json"
        if not path.is_file():
            continue
        table = _load_opencode_windows(path)
        hit = table.get(wanted) or table.get(bare)
        if hit:
            return hit
    return None


def kimi_model_window(model: str = "", env: Mapping[str, str] | None = None) -> int | None:
    """Context window from Kimi's ``config.toml`` (``max_context_size``)."""
    del env
    wanted = model.strip().lower()
    fallback: int | None = None
    for root in (Path.home() / ".kimi", Path.home() / ".kimi-code"):
        cfg = root / "config.toml"
        if not cfg.is_file():
            continue
        try:
            text = cfg.read_text(encoding="utf-8", errors="replace")
        except OSError:  # unreadable config; try next candidate root
            continue
        sections = list(_KIMI_MODEL_SECTION_RE.finditer(text))
        for i, match in enumerate(sections):
            start = match.end()
            end = sections[i + 1].start() if i + 1 < len(sections) else len(text)
            body = text[start:end]
            size_m = _KIMI_MAX_CONTEXT_RE.search(body)
            if not size_m:
                continue
            size = int(size_m.group(1))
            if size <= 0:
                continue
            if fallback is None:
                fallback = size
            sec_name = match.group(1).strip().lower()
            if wanted and (wanted == sec_name or wanted in sec_name):
                return size
        if fallback is None:
            size_m = _KIMI_MAX_CONTEXT_RE.search(text)
            if size_m and int(size_m.group(1)) > 0:
                fallback = int(size_m.group(1))
    return fallback


def window_for_model(
    runner: str,
    model: str,
    *,
    env: Mapping[str, str] | None = None,
) -> int | None:
    """Best known real context-window size for ``(runner, model)`` from local caches."""
    if not model and runner != "kimi-cli":
        return None
    if runner == "codex-cli":
        return codex_model_window(model, env)
    if runner == "grok-cli":
        return grok_model_window(model, env)
    if runner == "opencode-cli":
        return opencode_model_window(model, env)
    if runner == "kimi-cli":
        return kimi_model_window(model, env)
    return None


# ------------------------------------------------------- Antigravity protobuf


def _append_unique(roots: list[Path], path: Path) -> None:
    if path not in roots:
        roots.append(path)


def _agy_gemini_roots(
    env: Mapping[str, str] | None = None, account_id: str = ""
) -> list[Path]:
    roots: list[Path] = []
    source = env or os.environ
    override = source.get("GEMINI_HOME", "").strip()
    if override:
        _append_unique(roots, Path(override).expanduser())
    if env is not None:
        for key in ("USERPROFILE", "HOME"):
            val = env.get(key, "").strip()
            if val:
                _append_unique(roots, Path(val).expanduser() / ".gemini")
    try:
        from dodaios import agent_accounts

        accounts = agent_accounts.list_accounts("antigravity")
        own = [a for a in accounts if a.id == account_id]
        for acc in (*own, *[a for a in accounts if a.id != account_id]):
            base = Path(acc.config_dir)
            _append_unique(roots, base / ".gemini")
            _append_unique(roots, base)
    except Exception as exc:  # broad-except: optional seat lookup falls back to default home
        log.debug("antigravity seats unavailable (%s)", type(exc).__name__)
    _append_unique(roots, Path.home() / ".gemini")
    try:
        from dodaios.core.config import DATA_DIR

        _append_unique(roots, Path(DATA_DIR) / "agy_cli_home" / ".gemini")
    except Exception as exc:  # broad-except: isolated home lookup is optional
        log.debug("antigravity isolated home unavailable (%s)", type(exc).__name__)
    return roots


def agy_conversation_db(
    vendor_session: str,
    env: Mapping[str, str] | None = None,
    *,
    account_id: str = "",
) -> Path | None:
    sid = _safe_id(vendor_session)
    if not sid:
        return None
    for root in _agy_gemini_roots(env, account_id):
        path = root / "antigravity-cli" / "conversations" / f"{sid}.db"
        if path.is_file():
            return path
    return None


def read_agy_recorded(
    vendor_session: str,
    *,
    account_id: str = "",
    env: Mapping[str, str] | None = None,
    model: str = "",
) -> dict[str, Any] | None:
    db = agy_conversation_db(vendor_session, env, account_id=account_id)
    if db is None:
        return None
    try:
        con = sqlite3.connect(_sqlite_uri(db), uri=True, timeout=_DB_TIMEOUT_S)
    except sqlite3.Error:  # locked or not yet initialized; caller retries later
        return None
    try:
        rows = con.execute("SELECT data FROM gen_metadata ORDER BY idx DESC LIMIT 4").fetchall()
    except sqlite3.Error:  # table missing on fresh conversation DB
        return None
    finally:
        con.close()
    for (blob,) in rows:
        if not blob:
            continue
        _usage, ctx, found_model = parse_agy_gen_metadata(bytes(blob))
        if ctx is not None and ctx[0] > 0:
            return {"used": ctx[0], "window": ctx[1], "model": found_model or model}
    return None


# ----------------------------------------------------------- Codex rollout


def _codex_homes(account_id: str, env: Mapping[str, str] | None = None) -> list[Path]:
    homes: list[Path] = []
    if env and env.get("CODEX_HOME"):
        homes.append(Path(env["CODEX_HOME"]).expanduser())
    try:
        from dodaios.agent_chat.subagent_transcripts import codex_homes

        for home in codex_homes(account_id):
            if home not in homes:
                homes.append(home)
    except Exception as exc:  # broad-except: optional seat lookup falls back to default home
        log.debug("codex homes unavailable (%s)", type(exc).__name__)
        default = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
        if default not in homes:
            homes.append(default)
    return homes


def find_codex_rollout(
    vendor_session: str,
    *,
    account_id: str = "",
    env: Mapping[str, str] | None = None,
    sweep: bool = True,
) -> Path | None:
    sid = _safe_id(vendor_session)
    if not sid:
        return None
    from dodaios.agent_chat.thread_model import _rollout

    return _rollout(_codex_homes(account_id, env), sid, sweep=sweep)


def read_codex_recorded(
    vendor_session: str,
    *,
    account_id: str = "",
    env: Mapping[str, str] | None = None,
    model: str = "",
) -> dict[str, Any] | None:
    path = find_codex_rollout(vendor_session, account_id=account_id, env=env, sweep=True)
    if path is None:
        return None
    rows = _tail_jsonl(path)
    found_model = model
    for row in reversed(rows):
        if row.get("type") == "turn_context":
            payload = row.get("payload")
            m = payload.get("model") if isinstance(payload, dict) else None
            if isinstance(m, str) and m:
                found_model = m
                break
    for row in reversed(rows):
        if row.get("type") != "event_msg":
            continue
        payload = row.get("payload")
        if not isinstance(payload, dict) or payload.get("type") != "token_count":
            continue
        info = payload.get("info")
        if not isinstance(info, dict):
            continue
        last = info.get("last_token_usage")
        if not isinstance(last, dict):
            continue
        norm = normalize_usage(last, input_includes_cache=True)
        used = usage_context_tokens(norm, explicit_total=last.get("total_tokens"))
        raw_win = info.get("model_context_window")
        window = int(raw_win) if isinstance(raw_win, int | float) and raw_win > 0 else None
        if window is None and found_model:
            window = codex_model_window(found_model, env)
        if used > 0:
            return {"used": used, "window": window, "model": found_model}
    return None


# ----------------------------------------------------------- OpenCode DB


def _opencode_db(env: Mapping[str, str] | None = None) -> Path | None:
    xdg = (env or os.environ).get("XDG_DATA_HOME", "").strip()
    candidates = [Path(xdg).expanduser() / "opencode" / "opencode.db"] if xdg else []
    candidates.append(Path.home() / ".local" / "share" / "opencode" / "opencode.db")
    return next((p for p in candidates if p.is_file()), None)


def read_opencode_recorded(
    vendor_session: str, *, env: Mapping[str, str] | None = None, model: str = ""
) -> dict[str, Any] | None:
    sid = str(vendor_session or "").strip()
    db = _opencode_db(env) if sid else None
    if db is None:
        return None
    try:
        con = sqlite3.connect(_sqlite_uri(db), uri=True, timeout=_DB_TIMEOUT_S)
    except sqlite3.Error:  # locked or unreadable OpenCode DB
        return None
    try:
        rows = con.execute(
            "SELECT data FROM message WHERE session_id = ? ORDER BY time_created DESC LIMIT 12",
            (sid,),
        ).fetchall()
    except sqlite3.Error:  # schema mismatch or busy DB degrades to no reading
        return None
    finally:
        con.close()
    for (raw,) in rows:
        try:
            msg = json.loads(raw)
        except (TypeError, ValueError):  # ignore malformed message row
            continue
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        tokens = msg.get("tokens")
        if not isinstance(tokens, dict):
            continue
        norm = normalize_usage(tokens, input_includes_cache=False)
        used = usage_context_tokens(norm, explicit_total=tokens.get("total"))
        if used <= 0:
            continue
        pid = str(msg.get("providerID") or "").strip()
        mid = str(msg.get("modelID") or "").strip()
        full_model = f"{pid}/{mid}" if pid and mid else (mid or model)
        window = opencode_model_window(full_model, env)
        return {"used": used, "window": window, "model": full_model}
    return None


# ----------------------------------------------------------- Grok Build


def _grok_homes(account_id: str, env: Mapping[str, str] | None = None) -> list[Path]:
    homes: list[Path] = []
    if env and env.get("GROK_HOME"):
        homes.append(Path(env["GROK_HOME"]).expanduser())
    try:
        from dodaios import agent_accounts

        accounts = agent_accounts.list_accounts("grok-build")
        own = [a for a in accounts if a.id == account_id]
        for account in (*own, *[a for a in accounts if a.id != account_id]):
            path = Path(account.config_dir)
            if path not in homes:
                homes.append(path)
    except Exception as exc:  # broad-except: optional seat lookup falls back to default home
        log.debug("grok seats unavailable (%s)", type(exc).__name__)
    default = Path(os.environ.get("GROK_HOME") or Path.home() / ".grok").expanduser()
    if default not in homes:
        homes.append(default)
    return homes


def _find_grok_updates(
    sid: str, account_id: str, env: Mapping[str, str] | None
) -> Path | None:
    for home in _grok_homes(account_id, env):
        root = home / "sessions"
        if not root.is_dir():
            continue
        folder = next((p for p in root.glob(f"*/{sid}") if p.is_dir()), None)
        if folder is not None and (folder / "updates.jsonl").is_file():
            return folder / "updates.jsonl"
    return None


def _grok_summary_model(updates: Path, fallback: str) -> str:
    summary_path = updates.parent / "summary.json"
    if not summary_path.is_file():
        return fallback
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):  # summary.json is optional metadata
        return fallback
    if isinstance(summary, dict) and summary.get("current_model_id"):
        return str(summary["current_model_id"])
    return fallback


def _grok_turn_usage_reading(
    row: dict[str, Any], found_model: str, env: Mapping[str, str] | None
) -> dict[str, Any] | None:
    params = row.get("params")
    update = params.get("update") if isinstance(params, dict) else None
    if not isinstance(update, dict) or update.get("sessionUpdate") != "turn_completed":
        return None
    usage = update.get("usage")
    if not isinstance(usage, dict):
        return None
    per_model = usage.get("modelUsage")
    if isinstance(per_model, dict) and per_model and not found_model:
        found_model = str(next(iter(per_model.keys())))
    norm = normalize_usage(usage, input_includes_cache=True)
    # Grok's turn_completed sums multiple calls when modelCalls > 1; average per call.
    calls = usage.get("modelCalls")
    used = (
        usage_context_tokens(norm) // calls
        if isinstance(calls, int) and calls > 1
        else usage_context_tokens(norm)
    )
    window = grok_model_window(found_model, env)
    if not is_plausible_context(used, window):
        return None
    return {"used": used, "window": window, "model": found_model}


def read_grok_recorded(
    vendor_session: str,
    *,
    account_id: str = "",
    env: Mapping[str, str] | None = None,
    model: str = "",
) -> dict[str, Any] | None:
    sid = _safe_id(vendor_session)
    updates = _find_grok_updates(sid, account_id, env) if sid else None
    if updates is None:
        return None
    found_model = _grok_summary_model(updates, model)
    for row in reversed(_tail_jsonl(updates)):
        reading = _grok_turn_usage_reading(row, found_model, env)
        if reading is not None:
            return reading
    return None


# ----------------------------------------------------------- Kimi wire.jsonl


def find_kimi_wire(vendor_session: str) -> Path | None:
    sid = _safe_id(vendor_session)
    if not sid:
        return None
    for root in (Path.home() / ".kimi-code", Path.home() / ".kimi"):
        sessions = root / "sessions"
        if not sessions.is_dir():
            continue
        folder = next((p for p in sessions.glob(f"*/{sid}") if p.is_dir()), None)
        if folder is None:
            continue
        for candidate in (folder / "agents" / "main" / "wire.jsonl", folder / "wire.jsonl"):
            if candidate.is_file():
                return candidate
    return None


def parse_kimi_wire_usage(
    row: Mapping[str, Any],
) -> tuple[dict[str, int] | None, float | None]:
    """Extract ``(normalized_usage, context_ratio)`` from a Kimi wire record."""
    msg = row.get("message")
    if isinstance(msg, Mapping) and msg.get("type") == "StatusUpdate":
        payload = msg.get("payload")
        if isinstance(payload, Mapping):
            tok = payload.get("token_usage")
            ratio = payload.get("context_usage")
            norm = (
                normalize_usage(tok, input_includes_cache=False)
                if isinstance(tok, Mapping)
                else {}
            )
            rval = float(ratio) if isinstance(ratio, int | float) and 0 < ratio <= 2.0 else None
            return (norm or None), rval
    if row.get("type") in ("usage.record", "status.update", "step.end"):
        tok = row.get("token_usage") or row.get("usage")
        ratio = row.get("context_usage")
        norm = (
            normalize_usage(tok, input_includes_cache=False)
            if isinstance(tok, Mapping)
            else {}
        )
        rval = float(ratio) if isinstance(ratio, int | float) and 0 < ratio <= 2.0 else None
        return (norm or None), rval
    return None, None


def read_kimi_recorded(
    vendor_session: str, *, env: Mapping[str, str] | None = None, model: str = ""
) -> dict[str, Any] | None:
    path = find_kimi_wire(vendor_session)
    if path is None:
        return None
    window = kimi_model_window(model, env)
    for row in reversed(_tail_jsonl(path)):
        norm, ratio = parse_kimi_wire_usage(row)
        if not norm:
            continue
        used = usage_context_tokens(norm)
        if used <= 0:
            continue
        derived_window = window
        if derived_window is None and ratio and ratio > 0:
            prompt_only = used - norm.get("output_tokens", 0)
            if prompt_only > 0:
                derived_window = int(round(prompt_only / ratio))
        return {"used": used, "window": derived_window, "model": model}
    return None
