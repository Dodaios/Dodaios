"""Controlled studio acceptance run. The profile and every artifact are local QA data.

The actual model files and print artwork come from the separate Blender
commission. Camera frames and tool positions come back from the shipped C++
renderer. No desktop, microphone, credential, or provider call is involved.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import secrets
import sys
import time

import aiohttp

ROOT = Path(__file__).absolute().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools import capture, rehearsal, soak  # noqa: E402
from Tools.movie_check import extract_stills  # noqa: E402
from station.control import parse_command  # noqa: E402
from station.photos import _COOLDOWN  # noqa: E402

PARTS = ("Solstice", "Fernhouse", "Skimmer")
FOLIO = ("Redwood", "Fernhouse", "Skimmer")
CREATE = """#include <cmath>

struct Helix {
    double radius;
    double pitch;
    double rise(double turn) const {
        return pitch * turn;
    }
};
"""
PATCH = """--- a/studio/helix.cpp
+++ b/studio/helix.cpp
@@ -5,4 +5,7 @@
     double pitch;
-    double rise(double turn) const {
-        return pitch * turn;
+    double rise(double angle) const {
+        return pitch * angle / (2 * M_PI);
+    }
+    double x(double angle) const {
+        return radius * std::cos(angle);
     }
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def motion_source(changed):
    """Use the production slicer's real source, in a disposable local copy."""
    source = (ROOT / "Source/Canopy/PrintPath.cpp").read_text(encoding="utf-8")
    line = "    Steps.push_back({To, Steps.back().Time + Weight, Layer, Print});"
    if source.splitlines()[119] != line or source.count(line) != 1:
        raise ValueError("Update the rehearsal after the deposition path changes")
    if not changed:
        source = source.replace(
            line, "    Steps.push_back({To, Steps.back().Time + Span, Layer, Print});"
        )
    return source.encode("utf-8")


def check(condition, label):
    if not condition:
        raise ValueError(label)


def deliver(base, path):
    raw = path.read_bytes()
    target = base / "Incoming" / (secrets.token_hex(16) + ".glb")
    stage = target.with_suffix(".partial")
    with stage.open("xb") as file:
        file.write(raw)
    stage.rename(target)
    return f"CANOPY_EXPORT {target.name} {digest(raw)}", digest(b"glb\0" + raw)[:24]


def print_event(profile, path, number):
    body = path.read_bytes()
    mark = digest(body)[:20]
    name = (
        time.strftime("%Y%m%dT%H%M%S", time.gmtime())
        + "__generated-image__"
        + mark[:16]
    )
    file = (
        profile
        / "jarvis-agent-outputs"
        / name
        / "tasks/chat/artifacts/files/generated-image.png"
    )
    file.parent.mkdir(parents=True)
    with file.open("xb") as stream:
        stream.write(body)
    url = f"/api/outputs/{name}/files/tasks/chat/artifacts/files/generated-image.png/download"
    return dict(
        message_id="generated-image-" + mark,
        text=f"![generated-image.png]({url}?disposition=inline)\n\n[generated-image.png]({url})",
    )


async def perform(args):
    origin = f"http://127.0.0.1:{args.port}"
    soak.check_live()
    args.base = soak.temporary(args.base)
    args.profile = soak.temporary(args.profile)
    project = (args.profile / "Atelier" / "Apex").resolve(strict=True)
    check(
        project.is_relative_to(args.profile)
        and project == args.profile / "Atelier" / "Apex"
        and json.loads((args.base / "workspaces.json").read_text(encoding="utf-8"))
        == [str(project)],
        "Initialize with rehearsal.py --init --workspace-in and the new station base",
    )
    paths = [args.assets / (name + ".glb") for name in PARTS] + [
        args.assets / (name + ".png") for name in FOLIO
    ]
    check(all(p.is_file() and not p.is_symlink() for p in paths), "Missing commission")
    args.out.mkdir(exist_ok=False, parents=True)
    db, sid = rehearsal.open_test_profile(args.profile)
    marker = sid[:-1]
    ids = [marker + str(i) for i in range(4)]
    expected = {
        digest(("canopy/thread/" + marker + str(i)).encode()) for i in range(24)
    }
    pos = [4] * 4

    def push(i, kind, **payload):
        pos[i] += 1
        rehearsal.event(db, ids[i], pos[i], kind, **payload)
        db.commit()

    report = {
        "actions": [],
        "photos": [],
        "stills": [],
        "machines": [],
        "images": [],
        "checks": [],
    }

    def note(message):
        report["checks"].append(message)
        print(message, flush=True)

    opts = capture.parse(
        [
            "--url",
            origin,
            "--out",
            str(args.out),
            "--duration",
            "460",
            "--timeout",
            "170",
            "--stall-timeout",
            "40",
            "--decoder",
            "cuda",
            *(["--record", "production.mkv", "--copy-stream"] if args.record else []),
        ]
    )
    opts.reel_seek_points = args.record
    client = aiohttp.ClientSession(
        trust_env=False,
        cookie_jar=aiohttp.DummyCookieJar(),
        timeout=aiohttp.ClientTimeout(total=23),
    )
    ws = None
    listener = None
    latest = {}

    async def observe():
        async for message in capture.messages(ws):
            kind = message.get("type")
            latest[kind] = message
            if kind == "stats":
                data = message.get("workshop", {})
                if not data:
                    continue
                for index, item in enumerate(data.get("bays", [])):
                    if item and item.get("tip"):
                        report["machines"].append(
                            [
                                index,
                                round(message.get("scene", 0), 3),
                                item["fraction"],
                                item["tip"],
                                item.get("layer"),
                                item.get("depositing"),
                                item.get("layers"),
                                item.get("moves"),
                            ]
                        )
                paper = data.get("paper")
                if paper and "feeding" in paper:
                    report["images"].append(
                        [
                            round(message.get("scene", 0), 3),
                            paper["fraction"],
                            paper["feeding"],
                        ]
                    )

    def workshop():
        return latest.get("stats", {}).get("workshop") or latest.get("status", {}).get(
            "workshop", {}
        )

    async def wait(label, predicate, timeout=22):
        stop = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > stop:
                frame = latest.get("frame") or {}
                stats = latest.get("stats") or {}
                lead = (frame.get("agents") or [None])[0] or {}
                edit = lead.get("excerpt") or {}
                # Never log file contents, project identifiers or session tokens.
                diag = {
                    "online": frame.get("online"),
                    "selected": stats.get("selected"),
                    "lead_present": bool(lead),
                    "has_excerpt": bool(edit),
                    "snapshot": bool(edit.get("snapshot")),
                    "revision_change": bool(edit.get("observed_change")),
                }
                raise ValueError("Timed out at " + label + " " + json.dumps(diag))
            if listener is not None and listener.done():
                raise ValueError("Controller closed")
            await asyncio.sleep(0.035)
        return True

    async def director(control, commands, stats, first):
        start = await asyncio.shield(first)

        def elapsed():
            return time.perf_counter() - start

        async def send(kind, value, cut=True):
            cmd = dict(type=kind, value=value, cut=cut)
            check(parse_command(cmd), "Camera command rejected")
            await control.send_json(cmd)
            stats["commands_sent_s"].append(round(elapsed(), 3))
            report["actions"].append([round(elapsed(), 3), kind, value])

        next_exposure = 0.0

        async def picture(label):
            nonlocal next_exposure
            if not args.photos:
                if args.record:
                    prior = stats["decoded_frames"]
                    await wait(
                        "next decoded picture",
                        lambda: stats["decoded_frames"] > prior,
                        5,
                    )
                    target = stats["media_elapsed_s"]
                    # The recording container rounds access units to milliseconds.
                    # Seek from half a tick below the selected frame's true PTS.
                    report["stills"].append(
                        [max(0.0, round(target - 0.0005, 6)), label]
                    )
                else:
                    report["stills"].append([round(elapsed(), 3), label])
                return
            # The next camera can settle while the preceding exposure is
            # still cooling down. Only a rejected, busy request is retryable.
            for attempt in range(2):
                await asyncio.sleep(max(0.0, next_exposure - time.perf_counter()))
                before = time.perf_counter()
                next_exposure = before + _COOLDOWN + 0.15
                stamp = round(elapsed(), 3)
                async with client.post(
                    origin + "/photo", headers=headers, allow_redirects=False
                ) as response:
                    if response.status == 429 and attempt == 0:
                        next_exposure = time.perf_counter() + _COOLDOWN + 0.15
                        continue
                    if response.status != 200:
                        raise ValueError(
                            f"Native photo unavailable at {label} ({response.status})"
                        )
                    result = await response.json()
                    break
            report["stills"].append([stamp, label])
            check(
                (result["width"], result["height"]) == (3840, 2160), "Wrong resolution"
            )
            report["photos"].append(
                dict(
                    subject=label,
                    name=result["name"],
                    latency=round(time.perf_counter() - before, 3),
                )
            )

        async def shot(view, seconds, seat=None, cut=True, photo=True, title=None):
            soak.check_live()
            before = elapsed()
            await send(
                "view" if seat is None else view, view if seat is None else seat, cut
            )
            await wait(
                view,
                lambda: (
                    latest.get("stats", {}).get("view") == view
                    and (seat is None or latest["stats"].get("selected") == seat)
                    and latest["stats"].get("ready")
                ),
            )
            if not cut:
                await asyncio.sleep(1.7)
            await asyncio.sleep(0.71 if seat is not None else 0.49)
            if photo:
                await picture(title or view)
            await asyncio.sleep(max(0, seconds - elapsed() + before))

        try:
            await send("time", 16.26)
            await shot("home", 3.3)
            await shot("map", 3.5, cut=False)
            await shot("grove", 3.2)
            await shot("tram", 6.4)
            await shot("ferry", 5.2)
            await shot("atrium", 3.0)
            await shot("seat", 2.0, 0)
            await shot("trio", 2.4, 0)
            push(
                0,
                "tool_result",
                call_id="check",
                is_error=False,
                output={"exit_code": 0},
            )
            push(
                0,
                "tool_call",
                call_id="create",
                name="create_file",
                input={"path": "studio/helix.cpp", "content": CREATE},
            )
            await wait(
                "pending write",
                lambda: latest["frame"]["agents"][0]["activity"] == "writing",
            )
            await shot("hands", 2.2, 0)
            push(
                0, "tool_result", call_id="create", is_error=False, output={"ok": True}
            )
            await wait(
                "created document",
                lambda: (
                    latest["frame"]["agents"][0].get("excerpt", {}).get("name")
                    == "helix.cpp"
                ),
            )
            await shot("code", 3.0, 0, title="source")
            push(
                0,
                "tool_call",
                call_id="change",
                name="Edit",
                input={"path": "studio/helix.cpp", "diff": PATCH},
            )
            await asyncio.sleep(0.7)
            push(
                0, "tool_result", call_id="change", is_error=False, output={"ok": True}
            )
            await wait(
                "confirmed patch",
                lambda: (
                    latest["frame"]["agents"][0].get("excerpt", {}).get("offset") == 5
                ),
            )
            patch = latest["frame"]["agents"][0]["excerpt"]
            check(
                patch.get("positions") == [6, 7, 6, 7, 8, 9, 10]
                and "eol" not in patch
                and "encoding" not in patch,
                "The two sides of the patch need verified physical coordinates",
            )
            note("Patch rows follow the unchanged context on both sides")
            # Allow the original and modified editors to finish comparing
            # after their final replay frame, including the debounce.
            await asyncio.sleep(2.55)
            await picture("diff")
            await asyncio.sleep(1.3)
            doc = project / "PrintPath.cpp"
            for changed in (False, True):
                op = "update" if changed else "add"
                call = "save-" + op
                push(
                    0,
                    "tool_call",
                    call_id=call,
                    name="Edit",
                    input={"changes": [{"kind": op, "path": str(doc)}]},
                )
                await asyncio.sleep(0.65)
                if changed:
                    check(
                        not doc.is_symlink()
                        and doc.stat().st_nlink == 1
                        and doc.read_bytes() == motion_source(False),
                        "Changed test fixture",
                    )
                    draft = project / "revision.cpp"
                    with draft.open("xb") as file:
                        file.write(motion_source(True))
                    draft.replace(doc)
                else:
                    with doc.open("xb") as file:
                        file.write(motion_source(False))
                push(
                    0,
                    "tool_result",
                    call_id=call,
                    is_error=False,
                    output=f"{op}: {doc}",
                )

                def confirmed():
                    edit = latest["frame"]["agents"][0].get("excerpt") or {}
                    return (
                        edit.get("name") == "PrintPath.cpp"
                        and edit.get("snapshot")
                        and bool(edit.get("observed_change")) == changed
                    )

                await wait("saved " + op, confirmed)
                edit = latest["frame"]["agents"][0]["excerpt"]
                check(
                    edit.get("truncated")
                    and edit.get("eol") == "lf"
                    and edit.get("encoding") == "utf8"
                    and "positions" not in edit,
                    "The saved excerpt must retain its observed file format",
                )
                if changed:
                    check(
                        edit["offset"] + edit["change_start"] == 120
                        and edit["change_end"] == edit["change_start"] + 1
                        and "Time + Weight" in edit["lines"][edit["change_start"]],
                        "Expected the actual newly saved line",
                    )
                    await asyncio.sleep(0.73)
                    await picture("writing_120")
                    await asyncio.sleep(1.36)
                else:
                    # The receipt is visible on the control socket before
                    # React, Monaco, Slate and the video encoder present it.
                    # The pixel check still rejects a stale comparison.
                    await asyncio.sleep(1.35)
                await picture("line_120" if changed else "saved_file")
                await asyncio.sleep(1.65)
            note("The path-only save selected the changed source at line 120")
            await shot("files", 2.0, 0)
            push(
                0,
                "tool_call",
                call_id="compile",
                name="RunCommand",
                input={"command": "cmake --build build"},
            )
            await shot("tools", 2.8, 0, title="build")
            push(
                0,
                "tool_result",
                call_id="compile",
                is_error=False,
                output={"exit_code": 0},
            )
            for index in (1, 2, 3):
                push(
                    index,
                    "tool_result",
                    call_id="check",
                    is_error=False,
                    output={"exit_code": 0},
                )
            note("Live creation, editing, command status and desk cameras verified")
            expected_models = []
            for i, path in enumerate(paths[:3]):
                push(
                    i,
                    "tool_call",
                    call_id="publish",
                    name="RunCommand",
                    input={"command": "blender --background"},
                )
                line, model = await asyncio.to_thread(deliver, args.base, path)
                expected_models.append(model)
                push(
                    i,
                    "tool_result",
                    call_id="publish",
                    is_error=False,
                    output=line + "\n[exit 0]",
                )
                await wait(
                    "model " + str(i),
                    lambda: any(
                        b and b["id"] == model and b["source"] == "agent"
                        for b in workshop().get("bays", [])
                    ),
                    timeout=45,
                )
            await wait(
                "all three bays",
                lambda: all(x and x.get("moves") for x in workshop()["bays"]),
            )
            active = workshop()["bays"]
            check(
                [job["id"] for job in active] == expected_models,
                "Wrong print assignment",
            )
            check(
                [job["owner"] for job in active]
                == [latest["frame"]["agents"][i]["id"] for i in range(3)],
                "Owner mismatch",
            )
            report["jobs"] = [
                {k: b.get(k) for k in ("duration", "layers", "moves", "format")}
                for b in active
            ]
            note(
                "Three different Blender meshes acknowledged under distinct desk receipts"
            )
            await shot("trio", 2.4, 0, title="three_displays")
            await shot("tools", 2.2, 0, title="cad_lamp")
            await shot("tools", 1.9, 1, title="cad_pavilion")
            await shot("tools", 1.9, 2, title="cad_plane")
            await shot("bay0", 2.25)
            await send("pause", True)
            await wait("pause", lambda: latest["stats"].get("paused"))
            frozen = [b and b["fraction"] for b in workshop()["bays"]]
            await asyncio.sleep(1.0)
            check(
                frozen == [b and b["fraction"] for b in workshop()["bays"]],
                "Paused printer moved",
            )
            await send("pause", False)
            await wait("resume", lambda: not latest["stats"].get("paused"))
            await shot("bay1", 2.55)
            await shot("bay2", 2.6)
            await shot("model", 2.5)
            note("Independent CAD previews, working print heads and pause verified")
            await shot("plotter", 1.2, photo=False)
            for i, path in enumerate(paths[3:]):
                raw = await asyncio.to_thread(print_event, args.profile, path, i)
                push(3, "assistant_text", **raw)
            await wait(
                "image queue",
                lambda: (
                    workshop().get("paperQueued") == 2
                    and (workshop().get("paper") or {}).get("feeding")
                ),
                timeout=45,
            )
            for phase in (0.08, 0.41, 0.76):
                await wait(
                    "sheet",
                    lambda: (workshop().get("paper") or {}).get("fraction", 0) >= phase,
                    timeout=30,
                )
                await picture("sheet_" + str(round(phase * 100)))
                if phase == 0.08:
                    await shot("tools", 2.6, 3, title="print_preview")
                    await shot("plotter", 0.88, photo=False)
            await wait("first proof", lambda: workshop()["printed"] >= 1)
            await shot("edition", 2.7)
            await shot("proofing", 3.5)
            await shot("print", 3.3)
            await send("rate", 2.4)
            await shot("bay1", 4.1, title="canopy_layers")
            await shot("output", 3.4, title="first_arrivals")
            await shot("proofing", 3.6, title="next_edition")
            await shot("bay1", 3.8, title="upper_ribs")
            await shot("print", 3.2, title="last_sheet")
            await shot("bay1", 4.8, title="final_pass")
            await wait(
                "all output",
                lambda: workshop()["completed"] == 3 and workshop()["printed"] == 3,
                timeout=90,
            )
            await send("rate", 1.0)
            check(
                set(x["id"] for x in workshop()["finished"]) == set(expected_models),
                "Gallery did not retain all models",
            )
            check(
                len(set(x["id"] for x in workshop()["gallery"])) == 3, "Missing artwork"
            )
            check(workshop()["errors"] == 0, "A machine rejected the job")
            for i in range(3):
                poses = [r for r in report["machines"] if r[0] == i]
                check(
                    any(p[5] for p in poses) and len(poses) > 20, "Missing deposition"
                )
                check(
                    all(
                        max(r[3][axis] for r in poses) - min(r[3][axis] for r in poses)
                        > 2
                        for axis in (0, 1, 2)
                    ),
                    "No motion on a physical axis",
                )
            note(
                "Three-axis travel, three exhibition stands and three independent image editions verified"
            )
            await shot("output", 5.1)
            await shot("print", 4.2, title="finished_prints")
            await send("map", 2)
            await wait(
                "publication after travel",
                lambda: (
                    latest["stats"].get("map") == 2 and latest["stats"].get("ready")
                ),
                timeout=35,
            )
            await shot("output", 3.5, title="quay_display")
            await send("map", 0)
            await wait(
                "return",
                lambda: (
                    latest["stats"].get("map") == 0 and latest["stats"].get("ready")
                ),
                timeout=35,
            )
            await send("time", 19.75)
            await shot("ferry", 4.3, title="sunset")
            await shot("map", 3.7, title="night_map")
            await shot("home", 4.3, cut=False, title="night_studio")
            note("Cross-district display, evening and arrival verified")
            opts.duration = stats["elapsed_s"] + 1.1
            stats["duration_s"] = opts.duration
        except Exception as exc:
            print(
                "Director stopped",
                type(exc).__name__,
                str(exc) if isinstance(exc, ValueError) else "",
                flush=True,
            )
            raise

    try:
        async with client.get(origin + "/session", allow_redirects=False) as response:
            state = await response.json()
        check(
            state.get("app") == "dodaios-canopy"
            and state.get("installed")
            and state.get("phase_game") == "idle"
            and state.get("quality") == "4k",
            "Expected an idle 4K station",
        )
        if args.photos:
            check(
                state.get("staging") and state.get("nativePhoto"),
                "Use a temporary photo destination",
            )
        check(
            not state["shelf"]
            and not any(state["workshop"]["bays"])
            and not state["workshop"]["gallery"],
            "A clean production profile is required",
        )
        headers = {"X-Canopy-Session": state["token"], "Origin": origin}
        ws = await client.ws_connect(
            origin + "/control", origin=origin, params={"token": state["token"]}
        )
        listener = asyncio.create_task(observe())
        await wait("bound test roster", lambda: "frame" in latest)
        check(
            {r["thread"] for r in latest["frame"]["agents"] if r} == expected,
            "Wrong fixture",
        )
        await ws.send_json(dict(type="lang", value="de"))
        opts.director = director
        result = await capture.run(opts)
        result["synthetic"] = True
        with (args.out / "report.json").open("x", encoding="utf-8") as file:
            json.dump(result, file, indent=2)
        check(not result.get("error"), "Receiver failed")
        if args.record:
            check(
                not result["inbound_rtp"]["lost"]
                and result["recorded_frames"] == result["decoded_frames"],
                "Incomplete footage",
            )
            extract_stills(
                args.out / "production.mkv", [t for t, _ in report["stills"]]
            )
        print(
            "Verified",
            result["decoded_frames"],
            "frames at",
            result["decoded_fps"],
            "fps",
            flush=True,
        )
    finally:
        if listener:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
        if ws:
            await ws.close()
        await client.close()
        db.close()
        with (args.out / "production.json").open("x", encoding="utf-8") as file:
            json.dump(report, file, indent=2)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("profile", "base", "out", "assets"):
        p.add_argument("--" + key, type=Path, required=True)
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--record", action="store_true")
    p.add_argument("--photos", action="store_true")
    cfg = p.parse_args()
    if not 1024 <= cfg.port <= 65535 or cfg.port == 7820:
        p.error("Use a private rehearsal port")
    try:
        asyncio.run(perform(cfg))
    except Exception as exc:
        print(
            "Rehearsal stopped",
            type(exc).__name__,
            str(exc) if isinstance(exc, ValueError) else "",
            flush=True,
        )
        raise SystemExit(1) from None
