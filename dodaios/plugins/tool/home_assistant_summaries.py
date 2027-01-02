"""Shrink Home Assistant payloads to what fits in one assistant turn.

Pure functions, no I/O: every list is capped and reports ``total``/``returned``,
long strings end in an ellipsis, and attribute keys that can carry a credential
are dropped. ``overview`` copies an explicit allowlist of config keys so a
coordinate or URL can never leak by Home Assistant adding a field.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

ELLIPSIS = "…"
#: Attribute keys never returned (camera/media states carry a live access token).
_SECRET_ATTR_KEYS = frozenset({"access_token", "entity_picture"})
_SECRET_ATTR_PARTS = ("token", "password", "secret", "api_key")
#: Config keys safe to report. Latitude, longitude, elevation, radius and the
#: internal/external URLs are deliberately absent.
_OVERVIEW_CONFIG_KEYS = (
    "version",
    "location_name",
    "time_zone",
    "unit_system",
    "language",
    "country",
    "currency",
    "state",
    "safe_mode",
    "recovery_mode",
)


def truncate(text: Any, limit: int) -> str:
    """``text`` as a string of at most ``limit`` characters."""
    out = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, default=str)
    return out if len(out) <= limit else out[: max(limit - 1, 0)] + ELLIPSIS


def capped(items: list[Any], limit: int, key: str = "items") -> dict[str, Any]:
    return {"total": len(items), "returned": min(len(items), limit), key: items[:limit]}


def _is_secret_key(key: str) -> bool:
    low = key.lower()
    return low in _SECRET_ATTR_KEYS or any(part in low for part in _SECRET_ATTR_PARTS)


def redact_attributes(attrs: dict[str, Any], value_limit: int = 300) -> dict[str, Any]:
    """Every attribute except credential-like ones, long values truncated."""
    out: dict[str, Any] = {}
    for key, value in attrs.items():
        if _is_secret_key(str(key)):
            continue
        if isinstance(value, str | int | float | bool) or value is None:
            out[key] = truncate(value, value_limit) if isinstance(value, str) else value
        else:
            text = json.dumps(value, ensure_ascii=False, default=str)
            out[key] = value if len(text) <= value_limit else truncate(text, value_limit)
    return out


# -- registries -------------------------------------------------------------


def area_names(areas: list[dict[str, Any]]) -> dict[str, str]:
    return {a["area_id"]: a.get("name") or a["area_id"] for a in areas if a.get("area_id")}


def match_area_ids(areas: list[dict[str, Any]], wanted: str) -> set[str]:
    """Area ids whose id, name or alias equals ``wanted`` (case-insensitive)."""
    needle = wanted.strip().casefold()
    found: set[str] = set()
    for area in areas:
        names = [area.get("area_id"), area.get("name"), *(area.get("aliases") or [])]
        if any(str(n).casefold() == needle for n in names if n):
            found.add(area["area_id"])
    return found


def entity_area_map(
    entities: list[dict[str, Any]], devices: list[dict[str, Any]]
) -> dict[str, str]:
    """entity_id → area_id; an entity without its own area inherits its device's."""
    device_area = {d["id"]: d.get("area_id") for d in devices if d.get("id")}
    out: dict[str, str] = {}
    for ent in entities:
        area = ent.get("area_id") or device_area.get(ent.get("device_id") or "")
        if area and ent.get("entity_id"):
            out[ent["entity_id"]] = area
    return out


def areas_summary(
    floors: list[dict[str, Any]], areas: list[dict[str, Any]], labels: list[dict[str, Any]]
) -> dict[str, Any]:
    floor_names = {f["floor_id"]: f.get("name") for f in floors if f.get("floor_id")}
    return {
        "floors": [
            {"floor_id": f.get("floor_id"), "name": f.get("name"), "level": f.get("level")}
            for f in floors
        ],
        "areas": [
            {
                "area_id": a.get("area_id"),
                "name": a.get("name"),
                "floor": floor_names.get(a.get("floor_id") or ""),
                "aliases": a.get("aliases") or [],
            }
            for a in areas
        ],
        "labels": [{"label_id": lb.get("label_id"), "name": lb.get("name")} for lb in labels],
    }


def devices_summary(
    devices: list[dict[str, Any]],
    areas: list[dict[str, Any]],
    entities: list[dict[str, Any]],
    *,
    area: str | None,
    query: str | None,
    limit: int = 80,
) -> dict[str, Any]:
    names = area_names(areas)
    per_device = Counter(e.get("device_id") for e in entities if e.get("device_id"))
    wanted_areas = match_area_ids(areas, area) if area else None
    needle = (query or "").strip().casefold()
    rows = []
    for dev in devices:
        if wanted_areas is not None and dev.get("area_id") not in wanted_areas:
            continue
        name = dev.get("name_by_user") or dev.get("name") or ""
        haystack = f"{name} {dev.get('manufacturer') or ''} {dev.get('model') or ''}".casefold()
        if needle and needle not in haystack:
            continue
        rows.append(
            {
                "device_id": dev.get("id"),
                "name": name,
                "manufacturer": dev.get("manufacturer"),
                "model": dev.get("model"),
                "area": names.get(dev.get("area_id") or ""),
                "disabled": bool(dev.get("disabled_by")),
                "entities": per_device.get(dev.get("id"), 0),
            }
        )
    return capped(rows, limit, "devices")


# -- services ----------------------------------------------------------------


def _field(name: str, spec: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"name": name}
    if spec.get("required"):
        out["required"] = True
    if "example" in spec:
        out["example"] = spec["example"]
    selector = spec.get("selector")
    if isinstance(selector, dict) and selector:
        out["type"] = next(iter(selector))
    if spec.get("description"):
        out["description"] = truncate(spec["description"], 120)
    return out


def _fields(spec: dict[str, Any]) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    for name, value in (spec.get("fields") or {}).items():
        if isinstance(value, dict) and "fields" in value and "selector" not in value:
            # A collapsible section groups further fields (e.g. "advanced_fields").
            fields.extend(_field(n, v) for n, v in value["fields"].items() if isinstance(v, dict))
        elif isinstance(value, dict):
            fields.append(_field(name, value))
    return fields


def services_summary(payload: list[dict[str, Any]], domain: str | None) -> dict[str, Any]:
    if not domain:
        catalog = {
            d.get("domain"): sorted((d.get("services") or {}).keys())
            for d in payload
            if d.get("domain")
        }
        return {"domains": len(catalog), "services": catalog}
    wanted = domain.strip().rstrip(".")
    for entry in payload:
        if entry.get("domain") != wanted:
            continue
        services = []
        for name, spec in (entry.get("services") or {}).items():
            spec = spec or {}
            row: dict[str, Any] = {"service": f"{wanted}.{name}", "fields": _fields(spec)}
            if spec.get("description"):
                row["description"] = truncate(spec["description"], 200)
            if spec.get("target") is not None:
                row["accepts_target"] = True
            if spec.get("response"):
                row["returns_response"] = (
                    "only" if not spec["response"].get("optional") else "optional"
                )
            services.append(row)
        return {"domain": wanted, "services": services}
    return {"error": f"Home Assistant has no service domain {wanted!r}"}


# -- history, logbook, calendars --------------------------------------------


def history_summary(payload: list[list[dict[str, Any]]], per_entity: int = 50) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for series in payload:
        if not series:
            continue
        entity_id = series[0].get("entity_id") or "unknown"
        changes = [
            {"state": s.get("state"), "at": s.get("last_changed") or s.get("last_updated")}
            for s in series
        ]
        out[entity_id] = {
            "changes_total": len(changes),
            "changes": changes[-per_entity:],
        }
    return {"entities": out}


def logbook_summary(entries: list[dict[str, Any]], limit: int = 50) -> dict[str, Any]:
    rows = [
        {
            k: (truncate(e[k], 200) if isinstance(e[k], str) else e[k])
            for k in ("when", "name", "entity_id", "state", "message", "context_event_type")
            if e.get(k) is not None
        }
        for e in entries
    ]
    latest = rows[-limit:]
    return {"total": len(rows), "returned": len(latest), "entries": latest}


def calendar_events_summary(events: list[dict[str, Any]], limit: int = 50) -> dict[str, Any]:
    def _when(value: Any) -> Any:
        if isinstance(value, dict):
            return value.get("dateTime") or value.get("date")
        return value

    rows = [
        {
            "summary": truncate(e.get("summary") or "", 150),
            "start": _when(e.get("start")),
            "end": _when(e.get("end")),
            **({"location": truncate(e["location"], 120)} if e.get("location") else {}),
        }
        for e in events
    ]
    return capped(rows, limit, "events")


# -- traces, repairs, logs ---------------------------------------------------


def traces_summary(traces: list[dict[str, Any]], limit: int = 10) -> dict[str, Any]:
    rows = []
    for t in sorted(
        traces, key=lambda x: str((x.get("timestamp") or {}).get("start")), reverse=True
    ):
        row = {
            "run_id": t.get("run_id"),
            "started": (t.get("timestamp") or {}).get("start"),
            "state": t.get("state"),
            "result": t.get("script_execution"),
            "trigger": truncate(t.get("trigger") or "", 150) if t.get("trigger") else None,
            "last_step": t.get("last_step"),
            "error": truncate(t["error"], 300) if t.get("error") else None,
        }
        rows.append({k: v for k, v in row.items() if v is not None})
    return capped(rows, limit, "runs")


def trace_detail(trace: dict[str, Any], max_steps: int = 40) -> dict[str, Any]:
    steps = []
    for path, entries in (trace.get("trace") or {}).items():
        last = entries[-1] if isinstance(entries, list) and entries else {}
        step: dict[str, Any] = {"path": path}
        if last.get("error"):
            step["error"] = truncate(last["error"], 300)
        if last.get("result") is not None:
            step["result"] = truncate(last["result"], 200)
        steps.append(step)
    detail = {
        "run_id": (trace.get("context") or {}).get("id") or trace.get("run_id"),
        "result": trace.get("script_execution"),
        "state": trace.get("state"),
        "trigger": trace.get("trigger"),
        "error": truncate(trace["error"], 300) if trace.get("error") else None,
        "steps_total": len(steps),
        "steps": steps[:max_steps],
    }
    return {k: v for k, v in detail.items() if v is not None}


def issues_summary(payload: dict[str, Any] | list[Any]) -> dict[str, Any]:
    issues = payload.get("issues", []) if isinstance(payload, dict) else payload
    active = [
        {
            k: i.get(k)
            for k in (
                "domain",
                "issue_id",
                "severity",
                "translation_key",
                "breaks_in_ha_version",
                "is_fixable",
                "learn_more_url",
            )
            if i.get(k) is not None
        }
        for i in issues
        if not i.get("ignored") and not i.get("dismissed_version")
    ]
    return capped(active, 50, "issues")


def logs_summary(entries: list[dict[str, Any]], limit: int = 20) -> dict[str, Any]:
    rows = []
    for e in entries:
        message = e.get("message")
        if isinstance(message, list):
            message = message[0] if message else ""
        rows.append(
            {
                "level": e.get("level"),
                "logger": e.get("name"),
                "message": truncate(message or "", 300),
                "count": e.get("count"),
                "last": e.get("timestamp"),
            }
        )
    return capped(rows, limit, "entries")


# -- dashboards, backups, overview -----------------------------------------


def _card_types(cards: list[Any], counter: Counter[str]) -> None:
    for card in cards or []:
        if not isinstance(card, dict):
            continue
        counter[str(card.get("type") or "unknown")] += 1
        _card_types(card.get("cards") or [], counter)
        if isinstance(card.get("card"), dict):
            _card_types([card["card"]], counter)


def dashboard_summary(config: dict[str, Any]) -> dict[str, Any]:
    if config.get("strategy"):
        return {"strategy": config["strategy"].get("type"), "views": []}
    views = []
    for view in config.get("views") or []:
        counter: Counter[str] = Counter()
        _card_types(view.get("cards") or [], counter)
        for section in view.get("sections") or []:
            _card_types(section.get("cards") or [], counter)
        views.append(
            {
                "title": view.get("title"),
                "path": view.get("path"),
                "type": view.get("type"),
                "cards": sum(counter.values()),
                "card_types": dict(counter.most_common()),
            }
        )
    return {"title": config.get("title"), "views": views}


def backups_summary(info: dict[str, Any], limit: int = 20) -> dict[str, Any]:
    backups = sorted(info.get("backups") or [], key=lambda b: str(b.get("date")), reverse=True)
    rows = [
        {
            "backup_id": b.get("backup_id"),
            "name": b.get("name"),
            "date": b.get("date"),
            "automatic": b.get("with_automatic_settings"),
            "failed_agents": sorted(b.get("failed_agent_ids") or []),
        }
        for b in backups
    ]
    out = capped(rows, limit, "backups")
    for key in (
        "last_attempted_automatic_backup",
        "last_completed_automatic_backup",
        "next_automatic_backup",
    ):
        if key in info:
            out[key] = info[key]
    return out


def overview(
    config: dict[str, Any],
    user: dict[str, Any],
    states: list[dict[str, Any]],
    area_count: int,
    device_count: int,
    issue_count: int | None,
) -> dict[str, Any]:
    domains = Counter(str(s.get("entity_id", "")).split(".", 1)[0] for s in states)
    integrations = sorted(
        {c for c in config.get("components") or [] if isinstance(c, str) and "." not in c}
    )
    out: dict[str, Any] = {k: config[k] for k in _OVERVIEW_CONFIG_KEYS if k in config}
    out.update(
        {
            "token_user_is_admin": bool(user.get("is_admin")),
            "entities": len(states),
            "entities_by_domain": dict(domains.most_common()),
            "areas": area_count,
            "devices": device_count,
            "integrations_loaded": len(integrations),
            "integrations": integrations[:200],
        }
    )
    if issue_count is not None:
        out["active_repairs"] = issue_count
    return out
