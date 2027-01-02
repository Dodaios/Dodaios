import { clock, leadArtifact, pieceKind, revisionDiff, verdictOf, type FactoryOrder } from "../data/orders";
import type { Carrier } from "./choreo";
import type { ConsoleFace, Say } from "./plateArt";

/**
 * What each machine's console says about the piece in front of it. Pure.
 *
 * A console never describes the animation. It states what is recorded for
 * the order (and when), or says plainly that nothing is. That is how a
 * person standing at a machine tells a staged stroke from a known fact.
 */

export type Station = "caster" | "press" | "inspection" | "gripper" | "bench";

/** Recorded more than this long ago, a fact is shown as a recorded run and not as live. */
const LIVE_WINDOW_MS = 25_000;

function when(atMs: number, now: number, say: Say): string {
  return now - atMs <= LIVE_WINDOW_MS ? say("console.live", { time: clock(atMs) }) : say("console.recorded", { time: clock(atMs) });
}

function base(station: Station, order: FactoryOrder | null, hue: number | null, say: Say): ConsoleFace {
  return { title: say(`machine.${station}`), headline: say("console.no_order"), lines: [say("console.idle_line")], tone: "idle", hue: order ? hue : null, code: order?.code ?? "" };
}

export function consoleFace(station: Station, order: FactoryOrder | null, carrier: Carrier | null, hue: number, now: number, say: Say): ConsoleFace {
  const face = base(station, order, hue, say);
  if (!order || !order.order || !carrier) return face;
  // The second machine is named after the tool it carries for this kind of output.
  if (station === "press") face.title = say(`machine.press_${pieceKind(order)}`);
  const asking = order.state === "question";
  const halted = order.state === "failed" || order.state === "stopped";
  switch (station) {
    case "caster": {
      face.headline = say("console.caster.ordered", { n: order.order.number });
      face.tone = carrier.operation === "cast" ? "work" : "good";
      face.lines = [when(order.order.started_ms, now, say), order.order.text || order.title, say("console.staged")];
      break;
    }
    case "press": {
      const lead = leadArtifact(order);
      if (lead) {
        face.headline = say("console.press.produced");
        face.tone = "good";
        face.lines = [
          lead.name, when(lead.modified_ms, now, say), say("console.press.file_exists", { kb: Math.max(1, Math.round(lead.size / 1024)) }),
          say(lead.kind === "model" ? "console.press.model_note" : "console.press.image_note"),
        ];
      } else if (order.revision) {
        const diff = revisionDiff(order.revision);
        face.headline = say("console.press.stamped", { n: order.revision.number });
        face.tone = carrier.operation === "press" ? "work" : "good";
        face.lines = [
          diff.name || order.revision.path, `+${diff.added} −${diff.removed} · ${order.revision.tool}`, when(order.revision.at_ms, now, say),
          say(order.revision.source === "disk" ? "console.press.from_command" : "console.press.files", { n: order.files }),
        ];
      } else {
        face.headline = say("console.press.waiting");
        face.lines = [say("console.press.no_change")];
      }
      break;
    }
    case "inspection": {
      const check = order.check;
      if (!check) {
        face.headline = say("console.inspection.none");
        face.lines = [say("console.inspection.none_line")];
      } else if (!(check.current ?? check.revision >= order.revisions)) {
        face.headline = say("console.inspection.stale");
        face.tone = "ask";
        face.lines = [check.command, say("console.inspection.stale_line", { n: check.revision, now: order.revisions }), when(check.at_ms, now, say)];
      } else {
        const verdict = verdictOf(check);
        face.headline = say(`console.inspection.${verdict}`);
        face.tone = verdict === "passed" ? "good" : verdict === "failed" ? "bad" : "idle";
        face.lines = [check.command, check.summary || say(verdict === "unread" ? "console.inspection.unread_line" : `console.check_kind.${check.kind}`), when(check.at_ms, now, say)];
      }
      break;
    }
    case "gripper": {
      if (order.state === "delivered" && order.finished) {
        face.headline = say("console.gripper.released");
        face.tone = "good";
        face.lines = [say("console.gripper.turn_done"), when(order.finished.at_ms, now, say)];
      } else {
        face.headline = say("console.gripper.holding");
        face.lines = [say(`bench.state.${order.state}`), say("console.gripper.until_done")];
      }
      break;
    }
    default: {
      const docked = carrier.node === "bench";
      face.headline = docked ? say("console.bench.ready") : say("console.bench.waiting");
      face.tone = docked ? "good" : "idle";
      face.lines = docked ? [say("bench.open_hint"), order.title] : [say(`bench.state.${order.state}`)];
    }
  }
  if (asking) {
    face.tone = "ask";
    face.lines = [say("console.question"), ...face.lines].slice(0, 5);
  } else if (halted && station !== "caster") {
    face.tone = "bad";
    face.lines = [order.finished?.error || say(`bench.state.${order.state}`), ...face.lines].slice(0, 5);
  }
  return face;
}

/** A short text that changes whenever a console's face would. */
export function faceKey(face: ConsoleFace): string {
  return `${face.title}|${face.headline}|${face.lines.join("|")}|${face.tone}|${face.hue}|${face.code}`;
}
