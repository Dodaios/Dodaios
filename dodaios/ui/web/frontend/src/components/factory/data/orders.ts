import { toolDiff, type DiffLine } from "@/components/agentchat/toolDiff";
import { json } from "@/lib/agentChatApi";

import type { Evidence } from "../line/choreo";

/**
 * A coding thread's current order as the backend reports it
 * (`GET /api/agent-chat/factory/orders`): only what the thread's event log
 * proves. The Factory draws nothing about an order that is not in here.
 */

export type OrderState = "question" | "working" | "delivered" | "failed" | "stopped" | "idle";

/** One recorded change to a file: the tool call that made it, as the agent sent it. */
export interface OrderRevision {
  id: string;
  number: number;
  call_id: string;
  tool: string;
  input: Record<string, unknown>;
  path: string;
  at_ms: number;
  by_subagent: boolean;
  /**
   * `disk`: the file was written by a command, not by an editing tool. The
   * order's command names it, it changed since the order began, and Git
   * reports the change; `lines` are then Git's diff of the file.
   */
  source?: "call" | "disk";
  /** The call named only the file (Antigravity's `edit_file`, Codex's change list): no lines of its own. */
  named_only?: boolean;
  /** `git`: such a call's `lines` were read from Git's diff of the file as it is now. */
  lines_from?: "git";
  lines?: DiffLine[];
  added?: number;
  removed?: number;
  created?: boolean;
}

export interface OrderQuestionPrompt {
  text: string;
  options: { label: string; description: string }[];
  multi: boolean;
  recommended: number | null;
}

export interface OrderQuestion {
  id: string;
  kind: "question" | "approval" | "plan";
  deferred?: boolean;
  asked_ms: number;
  prompts: OrderQuestionPrompt[];
  tool: string;
  summary: string;
}

export interface OrderCheck {
  id: string;
  command: string;
  kind: "test" | "types" | "lint" | "build" | "gate";
  /** True or false when the run's result line says so; null when it ran and the outcome could not be read. */
  passed: boolean | null;
  summary: string;
  at_ms: number;
  /** How many changes the order had when the check ran. */
  revision: number;
  /** No change is newer than the check. Absent on an older backend. */
  current?: boolean;
}

export type ArtifactKind = "image" | "model" | "page";

export interface OrderArtifact {
  id: string;
  kind: ArtifactKind;
  name: string;
  path: string;
  size: number;
  modified_ms: number;
  url: string;
}

export interface FactoryOrder {
  session_id: string;
  code: string;
  title: string;
  provider: string;
  agent: string;
  agent_label: string;
  model: string;
  folder: string;
  started_by: string;
  running: boolean;
  updated_ms: number;
  order: { turn_id: string; number: number; text: string; started_ms: number } | null;
  state: OrderState;
  waiting_on: string[];
  question: OrderQuestion | null;
  revisions: number;
  files: number;
  revision: OrderRevision | null;
  lineage: { number: number; id: string; path: string; at_ms: number }[];
  changed: OrderRevision[];
  check: OrderCheck | null;
  checks: number;
  artifacts: OrderArtifact[];
  finished: { status: "done" | "cancelled" | "error"; at_ms: number; error: string } | null;
  seq: number;
}

export async function fetchFactoryOrders(limit: number, signal?: AbortSignal): Promise<FactoryOrder[]> {
  const response = await fetch(`/api/agent-chat/factory/orders?limit=${limit}`, signal ? { signal } : undefined);
  const body = await json<{ orders: FactoryOrder[] }>(response, "factory-orders-failed");
  return body.orders ?? [];
}

/** The text of a changed file as it is on disk now. */
export interface OrderFile {
  path: string;
  exists: boolean;
  text: string;
  truncated: boolean;
  modified_ms: number;
}

export async function fetchOrderFile(sessionId: string, path: string): Promise<OrderFile> {
  const url = `/api/agent-chat/factory/orders/${encodeURIComponent(sessionId)}/file?path=${encodeURIComponent(path)}`;
  return json<OrderFile>(await fetch(url), "factory-file-failed");
}

/** What kind of thing the order's piece is: its line and its machines follow from it. */
export type PieceKind = "code" | "image" | "model";

/** The produced file that stands for the order when it made a picture or a model. */
export function leadArtifact(order: FactoryOrder): OrderArtifact | null {
  return order.artifacts.find((artifact) => artifact.kind === "model")
    ?? order.artifacts.find((artifact) => artifact.kind === "image")
    ?? null;
}

export function pieceKind(order: FactoryOrder): PieceKind {
  const lead = leadArtifact(order);
  return lead ? (lead.kind === "model" ? "model" : "image") : "code";
}

/** A page the order wrote that the bench can run: a self-contained HTML file. */
export function runnablePage(order: FactoryOrder): OrderArtifact | null {
  return order.artifacts.find((artifact) => artifact.kind === "page") ?? null;
}

/** What the line may show of an order: see `choreo` for how it is used. */
export function evidenceOf(order: FactoryOrder): Evidence | null {
  if (!order.order) return null;
  const lead = leadArtifact(order);
  const stampId = lead ? `a-${lead.id}-${lead.modified_ms}` : order.revision?.id ?? null;
  return {
    orderId: `${order.session_id}:${order.order.turn_id}`,
    stampId,
    check: order.check
      ? { id: order.check.id, passed: order.check.passed === true, current: order.check.current ?? order.check.revision >= order.revisions }
      : null,
    delivered: order.state === "delivered",
  };
}

export interface RevisionDiff {
  path: string;
  /** The file's name and the folder it is in, for a short label. */
  name: string;
  folder: string;
  lines: DiffLine[];
  added: number;
  removed: number;
  created: boolean;
}

function splitPath(path: string): { name: string; folder: string } {
  const clean = path.replace(/\\/g, "/");
  const cut = clean.lastIndexOf("/");
  if (cut < 0) return { name: clean, folder: "" };
  const folder = clean.slice(0, cut).split("/").slice(-3).join("/");
  return { name: clean.slice(cut + 1), folder };
}

const diffs = new Map<string, RevisionDiff>();

/** The changed lines a revision recorded, read from the agent's own tool call. */
export function revisionDiff(revision: OrderRevision): RevisionDiff {
  const known = diffs.get(revision.id);
  if (known) return known;
  if (revision.source === "disk" || revision.lines_from === "git") {
    const disk: RevisionDiff = {
      path: revision.path, ...splitPath(revision.path), lines: revision.lines ?? [],
      added: revision.added ?? 0, removed: revision.removed ?? 0, created: revision.created ?? false,
    };
    diffs.set(revision.id, disk);
    return disk;
  }
  const files = toolDiff(revision.tool, revision.input) ?? [];
  const file = files.find((entry) => entry.path === revision.path) ?? files[0] ?? null;
  const path = file?.path || revision.path;
  const diff: RevisionDiff = {
    path,
    ...splitPath(path),
    lines: file?.lines ?? [],
    added: file?.added ?? 0,
    removed: file?.removed ?? 0,
    created: file?.created ?? false,
  };
  if (diffs.size > 400) diffs.clear();
  diffs.set(revision.id, diff);
  return diff;
}

/** A check's outcome in one word: its result line says passed or failed, or it could not be read. */
export type CheckVerdict = "passed" | "failed" | "unread";

export function verdictOf(check: OrderCheck): CheckVerdict {
  return check.passed === true ? "passed" : check.passed === false ? "failed" : "unread";
}

/** A clock time for a recorded moment. */
export function clock(ms: number): string {
  if (!ms) return "";
  return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
