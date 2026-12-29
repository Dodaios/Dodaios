/**
 * Compact, privacy-redacted Markdown run summaries for single and team threads.
 *
 * Pure module (no React or DOM dependencies): builds a shareable summary with
 * the task, participating agents/models, changed files with diff line counts,
 * concise result, and a subtle one-line Dodaios footer, and strips credentials,
 * local home paths, and email addresses before anything is copied or saved.
 */
import { maskText } from "@/components/agentchat/actionCard/redact";
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import type { FolderFileStat } from "@/components/agentic/sidePanel/explorer/explorerApi";
import type { AgentChatEvent, AgentChatSession } from "@/lib/agentChatApi";
import { conversationMessages, withClosedFence } from "@/lib/conversationMarkdown";
import type { GitRepoInfo } from "@/lib/gitApi";
import type { TeamEntry, TeamThread } from "@/lib/teamThreadsApi";
import { withoutRecalled } from "./recalledMessages";
import { editedFiles } from "./threadOverviewModel";

export const REDACT_SECRET_MASK = "••••••";
export const REDACT_EMAIL_MASK = "[redacted-email]";
export const SHARE_FOOTER_TEXT = "Run with Dodaios";

const MAX_TASK_CHARS = 600;
const MAX_RESULT_CHARS = 1200;
const MAX_DISPLAY_FILES = 20;
const MAX_OPEN_FINDINGS = 5;

const PEM_PRIVATE_BLOCK =
  /-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----[\s\S]*?-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----/g;
const URL_CREDENTIALS = /(\bhttps?:\/\/)[^/\s:@]+:[^/\s@]+@/gi;
const AUTH_BEARER_HEADER = /(\bAuthorization\s*:\s*Bearer\s+)[^\s"'`]+/gi;
const EXTRA_SECRET_SHAPES: readonly RegExp[] = [
  /\bgithub_pat_[A-Za-z0-9_]{20,}\b/g,
  /\bgh[pousr]_[A-Za-z0-9]{10,}\b/g,
  /\bsk-(?:proj-|ant-|or-|live-|test-)?[A-Za-z0-9_-]{12,}\b/g,
  /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/g,
  /\b[Bb]earer\s+(?=[A-Za-z0-9._~+/=-]*[0-9._~+/=-])[A-Za-z0-9._~+/=-]{8,}/g,
];

const WIN_DOUBLE_HOME =
  /\b[A-Za-z]:\\\\Users\\\\(?!(?:Public|Default|All Users)(?:\\\\|$))[A-Za-z0-9._-]*[A-Za-z0-9_-](?=\\\\|$|[\s"'`),;:!?\]}>.])/gi;
const WIN_HOME =
  /\b[A-Za-z]:[\\/]Users[\\/](?!(?:Public|Default|All Users)(?:[\\/]|$))[A-Za-z0-9._-]*[A-Za-z0-9_-](?=[\\/]|$|[\s"'`),;:!?\]}>.])/gi;
const POSIX_HOME =
  /(^|[\s"'`(<[{=:,;]|file:\/\/)\/(?:Users|home)\/(?!Shared(?:\/|$))[A-Za-z0-9._-]*[A-Za-z0-9_-](?=\/|$|[\s"'`),;:!?\]}>.])/g;

const EMAIL_RE =
  /(^|[^A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24})(?![A-Za-z0-9_-]|\.[A-Za-z0-9])/g;

export interface RedactionCounts {
  secrets: number;
  paths: number;
  emails: number;
  total: number;
}

export interface RedactionResult {
  text: string;
  counts: RedactionCounts;
}

export interface ShareFileChange {
  path: string;
  added: number | null;
  removed: number | null;
}

export interface ShareAgentEntry {
  name: string;
  model?: string;
  role?: string;
}

export interface ShareSummaryLabels {
  agents: string;
  status: string;
  task: string;
  changedFiles: string;
  result: string;
  openFindings: string;
  noResult: string;
  moreFiles: (count: number) => string;
  footer: string;
}

export const DEFAULT_SUMMARY_LABELS: ShareSummaryLabels = {
  agents: "Agents",
  status: "Status",
  task: "Task",
  changedFiles: "Changed files",
  result: "Result",
  openFindings: "Open findings",
  noResult: "No completed response yet.",
  moreFiles: (count) => `... and ${count} more`,
  footer: SHARE_FOOTER_TEXT,
};

export interface RunSummaryInput {
  title: string;
  task: string;
  agents: readonly ShareAgentEntry[];
  files: readonly ShareFileChange[];
  diffStat?: string;
  status?: string;
  result: string;
  openFindings?: readonly string[];
  folder?: string;
}

export interface BuiltRunSummary {
  markdown: string;
  rawMarkdown: string;
  redaction: RedactionCounts;
  detectedSensitive: RedactionCounts;
}

function countOccurrences(haystack: string, needle: string): number {
  if (!haystack || !needle) return 0;
  let count = 0;
  let index = 0;
  while ((index = haystack.indexOf(needle, index)) !== -1) {
    count += 1;
    index += needle.length;
  }
  return count;
}

/** Anonymize Windows, macOS, and Linux home directory paths to `~`. */
export function anonymizeHomePaths(text: string): { text: string; count: number } {
  if (!text) return { text, count: 0 };
  let count = 0;
  let out = text.replace(WIN_DOUBLE_HOME, () => {
    count += 1;
    return "~";
  });
  out = out.replace(WIN_HOME, () => {
    count += 1;
    return "~";
  });
  out = out.replace(POSIX_HOME, (_match, prefix: string) => {
    count += 1;
    return `${prefix}~`;
  });
  return { text: out, count };
}

/** Redact email addresses while leaving package scopes (`@org/pkg`) and version tags (`pkg@1.2.3`) untouched. */
export function redactEmails(text: string): { text: string; count: number } {
  if (!text) return { text, count: 0 };
  let count = 0;
  const out = text.replace(EMAIL_RE, (_match, prefix: string) => {
    count += 1;
    return `${prefix}${REDACT_EMAIL_MASK}`;
  });
  return { text: out, count };
}

/** Redact API keys, tokens, bearer headers, private key blocks, and URL credentials. */
export function redactSecrets(text: string): { text: string; count: number } {
  if (!text) return { text, count: 0 };
  let count = 0;
  let out = text.replace(PEM_PRIVATE_BLOCK, () => {
    count += 1;
    return REDACT_SECRET_MASK;
  });
  out = out.replace(URL_CREDENTIALS, (_match, scheme: string) => {
    count += 1;
    return `${scheme}${REDACT_SECRET_MASK}@`;
  });
  out = out.replace(AUTH_BEARER_HEADER, (_match, prefix: string) => {
    count += 1;
    return `${prefix}${REDACT_SECRET_MASK}`;
  });
  const masksBefore = countOccurrences(out, REDACT_SECRET_MASK);
  out = maskText(out);
  const masksAfter = countOccurrences(out, REDACT_SECRET_MASK);
  count += Math.max(0, masksAfter - masksBefore);

  for (const pattern of EXTRA_SECRET_SHAPES) {
    out = out.replace(pattern, () => {
      count += 1;
      return REDACT_SECRET_MASK;
    });
  }
  return { text: out, count };
}

/** Apply all privacy redactions (secrets, home paths, emails) and return the counts. */
export function redactShareText(text: string): RedactionResult {
  if (!text) {
    return { text, counts: { secrets: 0, paths: 0, emails: 0, total: 0 } };
  }
  const secretPass = redactSecrets(text);
  const pathPass = anonymizeHomePaths(secretPass.text);
  const emailPass = redactEmails(pathPass.text);
  const counts: RedactionCounts = {
    secrets: secretPass.count,
    paths: pathPass.count,
    emails: emailPass.count,
    total: secretPass.count + pathPass.count + emailPass.count,
  };
  return { text: emailPass.text, counts };
}

/** Convenience helper returning only the redacted string. */
export function redactText(text: string): string {
  return redactShareText(text).text;
}

function normPath(path: string): string {
  return path.trim().replace(/\\/g, "/").replace(/^\.\//, "").replace(/\/+$/, "");
}

function sameCaseKey(path: string): string {
  const clean = normPath(path);
  return /^[a-z]:\//i.test(clean) ? clean.toLowerCase() : clean;
}

function relativeDisplayPath(path: string, folder?: string): string {
  const clean = normPath(path);
  if (!clean) return "";
  if (!folder) return clean;
  const root = normPath(folder);
  if (!root) return clean;
  const fold = /^[a-z]:\//i.test(clean) || /^[a-z]:\//i.test(root);
  const left = fold ? clean.toLowerCase() : clean;
  const base = fold ? root.toLowerCase() : root;
  if (left.startsWith(`${base}/`)) return clean.slice(root.length + 1);
  return clean;
}

function oneLine(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

function compactMarkdownBlock(text: string, maxChars: number): string {
  const trimmed = text.replace(/^(?:[ \t]*\r?\n)+/, "").replace(/\s+$/, "");
  if (!trimmed) return "";
  if (trimmed.length <= maxChars) return withClosedFence(trimmed);
  const slice = trimmed.slice(0, maxChars);
  const breakAt = Math.max(slice.lastIndexOf("\n\n"), slice.lastIndexOf("\n"), slice.lastIndexOf(" "));
  const cut = (breakAt > maxChars * 0.55 ? slice.slice(0, breakAt) : slice).replace(/\s+$/, "");
  return `${withClosedFence(cut)}\n\n…`;
}

function formatAgent(entry: ShareAgentEntry): string {
  const details = [entry.model ? `\`${oneLine(entry.model)}\`` : "", entry.role ? oneLine(entry.role) : ""].filter(Boolean);
  const name = oneLine(entry.name);
  return details.length > 0 ? `${name} (${details.join(", ")})` : name;
}

function formatDiffTotals(files: readonly ShareFileChange[], fallbackStat?: string): string {
  let added = 0;
  let removed = 0;
  let hasStats = false;
  for (const file of files) {
    if (typeof file.added === "number" || typeof file.removed === "number") {
      hasStats = true;
      added += file.added ?? 0;
      removed += file.removed ?? 0;
    }
  }
  if (hasStats) return `+${added} / -${removed}`;
  return fallbackStat?.trim() ?? "";
}

/** Build a compact, shareable Markdown run summary with optional privacy redaction (default ON). */
export function buildRunSummaryMarkdown(
  input: RunSummaryInput,
  options: { redact?: boolean; labels?: Partial<ShareSummaryLabels> } = {},
): BuiltRunSummary {
  const redact = options.redact ?? true;
  const labels: ShareSummaryLabels = { ...DEFAULT_SUMMARY_LABELS, ...options.labels };
  const title = oneLine(input.title || input.task || "Run summary");
  const sections: string[] = [`# ${title}`];

  const metaLines: string[] = [];
  const agents = input.agents.filter((entry) => oneLine(entry.name).length > 0);
  if (agents.length > 0) {
    metaLines.push(`- **${labels.agents}:** ${agents.map(formatAgent).join(", ")}`);
  }
  if (input.status && oneLine(input.status)) {
    metaLines.push(`- **${labels.status}:** ${oneLine(input.status)}`);
  }
  if (metaLines.length > 0) {
    sections.push(metaLines.join("\n"));
  }

  const task = compactMarkdownBlock(input.task, MAX_TASK_CHARS);
  if (task) {
    sections.push(`## ${labels.task}\n\n${task}`);
  }

  const files = input.files
    .map((file) => ({ ...file, path: relativeDisplayPath(file.path, input.folder) }))
    .filter((file) => file.path.length > 0);
  const diffTotal = formatDiffTotals(files, input.diffStat);
  if (files.length > 0 || diffTotal) {
    const statHasFileCount = /\bfiles?\b/i.test(diffTotal);
    const fileHeaderParts = [
      files.length > 0 && !statHasFileCount ? `${files.length} ${files.length === 1 ? "file" : "files"}` : "",
      diffTotal,
    ].filter(Boolean);
    const heading = fileHeaderParts.length > 0
      ? `## ${labels.changedFiles} (${fileHeaderParts.join(", ")})`
      : `## ${labels.changedFiles}`;
    const shown = files.slice(0, MAX_DISPLAY_FILES);
    const lines = shown.map((file) => {
      if (typeof file.added === "number" || typeof file.removed === "number") {
        return `- \`${file.path}\` (+${file.added ?? 0} / -${file.removed ?? 0})`;
      }
      return `- \`${file.path}\``;
    });
    if (files.length > shown.length) {
      lines.push(`- ${labels.moreFiles(files.length - shown.length)}`);
    }
    sections.push(lines.length > 0 ? `${heading}\n\n${lines.join("\n")}` : heading);
  }

  const result = compactMarkdownBlock(input.result, MAX_RESULT_CHARS);
  sections.push(`## ${labels.result}\n\n${result || labels.noResult}`);

  const findings = (input.openFindings ?? []).map(oneLine).filter(Boolean).slice(0, MAX_OPEN_FINDINGS);
  if (findings.length > 0) {
    sections.push(`## ${labels.openFindings}\n\n${findings.map((item) => `- ${item}`).join("\n")}`);
  }

  sections.push(`---\n\n*${oneLine(labels.footer)}*`);
  const rawMarkdown = `${sections.join("\n\n")}\n`;
  const redacted = redactShareText(rawMarkdown);
  return {
    markdown: redact ? redacted.text : rawMarkdown,
    rawMarkdown,
    redaction: redact ? redacted.counts : { secrets: 0, paths: 0, emails: 0, total: 0 },
    detectedSensitive: redacted.counts,
  };
}

function matchGitStat(path: string, folder: string | undefined, stats: readonly FolderFileStat[]): FolderFileStat | null {
  if (!stats.length) return null;
  const rel = sameCaseKey(relativeDisplayPath(path, folder));
  const full = sameCaseKey(path);
  for (const stat of stats) {
    const statKey = sameCaseKey(stat.path);
    if (statKey === rel || statKey === full || full.endsWith(`/${statKey}`)) {
      return stat;
    }
  }
  return null;
}

function mergeFileChanges(
  recorded: readonly ShareFileChange[],
  folder: string | undefined,
  gitFileStats?: readonly FolderFileStat[] | null,
  gitRepoInfo?: Pick<GitRepoInfo, "changes" | "insertions" | "deletions" | "is_repo"> | null,
): { files: ShareFileChange[]; diffStat: string } {
  const stats = gitFileStats ?? [];
  const byKey = new Map<string, ShareFileChange>();

  for (const file of recorded) {
    const display = relativeDisplayPath(file.path, folder);
    if (!display) continue;
    const key = sameCaseKey(display);
    const hasInlineCounts = (file.added ?? 0) > 0 || (file.removed ?? 0) > 0;
    const gitMatch = !hasInlineCounts ? matchGitStat(file.path, folder, stats) : null;
    const added = hasInlineCounts ? file.added : gitMatch ? gitMatch.added : file.added;
    const removed = hasInlineCounts ? file.removed : gitMatch ? gitMatch.removed : file.removed;
    const existing = byKey.get(key);
    if (!existing) {
      byKey.set(key, { path: display, added, removed });
    } else if (typeof added === "number" || typeof removed === "number") {
      byKey.set(key, {
        path: existing.path,
        added: (existing.added ?? 0) + (added ?? 0),
        removed: (existing.removed ?? 0) + (removed ?? 0),
      });
    }
  }

  if (byKey.size === 0 && stats.length > 0) {
    for (const stat of stats) {
      const display = relativeDisplayPath(stat.path, folder);
      if (!display) continue;
      const key = sameCaseKey(display);
      if (!byKey.has(key)) {
        byKey.set(key, { path: display, added: stat.added, removed: stat.removed });
      }
    }
  }

  if (byKey.size === 0 && gitRepoInfo?.is_repo && gitRepoInfo.changes.length > 0) {
    for (const change of gitRepoInfo.changes) {
      const display = relativeDisplayPath(change.path, folder);
      if (!display) continue;
      const key = sameCaseKey(display);
      if (!byKey.has(key)) {
        byKey.set(key, { path: display, added: null, removed: null });
      }
    }
  }

  const files = [...byKey.values()];
  const hasPerFileCounts = files.some((file) => typeof file.added === "number" || typeof file.removed === "number");
  const diffStat = !hasPerFileCounts && gitRepoInfo?.is_repo && (gitRepoInfo.insertions > 0 || gitRepoInfo.deletions > 0)
    ? `+${gitRepoInfo.insertions} / -${gitRepoInfo.deletions}`
    : "";
  return { files, diffStat };
}

function singleThreadStatus(session: Pick<AgentChatSession, "running" | "outcome">): string {
  if (session.running) return "Working";
  if (session.outcome === "done") return "Done";
  if (session.outcome === "error") return "Failed";
  if (session.outcome === "cancelled") return "Stopped";
  return "";
}

export interface SingleThreadSummaryParams {
  session: Pick<AgentChatSession, "session_id" | "title" | "cli_title" | "provider" | "model" | "cwd" | "outcome" | "running">;
  events: readonly AgentChatEvent[];
  title: string;
  folder?: string;
  agentLabel?: string;
  providerLabels?: Readonly<Record<string, string>>;
  recalledIds?: readonly string[];
  gitFileStats?: readonly FolderFileStat[] | null;
  gitRepoInfo?: Pick<GitRepoInfo, "changes" | "insertions" | "deletions" | "is_repo"> | null;
  redact?: boolean;
  labels?: Partial<ShareSummaryLabels>;
}

/** Extract a compact run summary from a single coding thread's stored events and optional Git stats. */
export function buildSingleThreadRunSummary(params: SingleThreadSummaryParams): BuiltRunSummary {
  const timeline = reduceEvents(EMPTY_TIMELINE, [...params.events]);
  const items = withoutRecalled(timeline.items, params.recalledIds);
  const messages = conversationMessages(items);
  const folder = params.folder || params.session.cwd;

  const firstPrompt = messages.find((msg) => msg.speaker.kind === "person" && msg.text.trim())?.text ?? params.title;
  const lastAnswer = [...messages].reverse().find((msg) => msg.speaker.kind === "agent" && msg.text.trim())?.text ?? "";

  const agentSeen = new Set<string>();
  const agents: ShareAgentEntry[] = [];
  const addAgent = (providerId: string, model: string) => {
    const label = params.providerLabels?.[providerId] || (providerId === params.session.provider ? params.agentLabel : "") || providerId || params.agentLabel || "Agent";
    const key = `${label}::${model}`;
    if (agentSeen.has(key)) return;
    agentSeen.add(key);
    agents.push({ name: label, model: model || undefined });
  };

  for (const item of items) {
    if (item.type !== "turn") continue;
    addAgent(item.provider || params.session.provider, item.model || params.session.model || "");
  }
  if (agents.length === 0) {
    addAgent(params.session.provider, params.session.model || "");
  }

  const rawEdited = editedFiles(items).map((file): ShareFileChange => ({
    path: file.path,
    added: file.added > 0 || file.removed > 0 || Boolean(file.recorded?.length) ? file.added : null,
    removed: file.added > 0 || file.removed > 0 || Boolean(file.recorded?.length) ? file.removed : null,
  }));
  const { files, diffStat } = mergeFileChanges(rawEdited, folder, params.gitFileStats, params.gitRepoInfo);

  return buildRunSummaryMarkdown(
    {
      title: params.title || params.session.cli_title || params.session.title,
      task: firstPrompt,
      agents,
      files,
      diffStat,
      status: singleThreadStatus(params.session),
      result: lastAnswer,
      folder,
    },
    { redact: params.redact, labels: params.labels },
  );
}

const TEAM_STATE_LABELS: Readonly<Record<TeamThread["state"], string>> = {
  running: "Working",
  paused: "Paused",
  needs_input: "Waiting for input",
  done: "Done",
  stopped: "Stopped",
  failed: "Failed",
};

function teamResultText(thread: TeamThread): string {
  const entries = thread.entries;
  const summaryEntry = [...entries].reverse().find((entry) => entry.kind === "summary");
  const buildEntry = [...entries].reverse().find(
    (entry) => (entry.kind === "fix" || entry.kind === "build" || entry.kind === "step_build") && entry.payload.text?.trim(),
  );
  const reviewEntry = [...entries].reverse().find(
    (entry) => (entry.kind === "review" || entry.kind === "step_review") && entry.payload.text?.trim(),
  );
  const fallbackEntry = [...entries].reverse().find((entry) => entry.author !== "user" && entry.payload.text?.trim());

  const parts: string[] = [];
  if (buildEntry?.payload.text?.trim()) {
    parts.push(buildEntry.payload.text.trim());
  } else if (reviewEntry?.payload.text?.trim()) {
    parts.push(reviewEntry.payload.text.trim());
  } else if (fallbackEntry?.payload.text?.trim()) {
    parts.push(fallbackEntry.payload.text.trim());
  }
  if (thread.note?.trim() && !parts.some((part) => part.includes(thread.note.trim()))) {
    parts.push(thread.note.trim());
  }
  if (parts.length === 0 && summaryEntry?.payload.outcome) {
    parts.push(summaryEntry.payload.outcome.replace(/_/g, " "));
  }
  return parts.join("\n\n");
}

function teamOpenFindings(thread: TeamThread): string[] {
  const openIssues = thread.issues
    .filter((issue) => !issue.resolved)
    .map((issue) => [issue.where, issue.issue].filter(Boolean).join(": "));
  if (openIssues.length > 0) return openIssues;

  const summary = [...thread.entries].reverse().find((entry): entry is TeamEntry => entry.kind === "summary");
  const points = summary?.payload.open ?? [];
  return points.flatMap((point) => point.items.map((item) => (point.name ? `${point.name}: ${item}` : item)));
}

export interface TeamThreadSummaryParams {
  thread: TeamThread;
  folder?: string;
  seatLabels?: Readonly<Record<string, string>>;
  gitFileStats?: readonly FolderFileStat[] | null;
  gitRepoInfo?: Pick<GitRepoInfo, "changes" | "insertions" | "deletions" | "is_repo"> | null;
  redact?: boolean;
  labels?: Partial<ShareSummaryLabels>;
}

/** Extract a compact run summary from a team thread's members, entries, and optional Git stats. */
export function buildTeamThreadRunSummary(params: TeamThreadSummaryParams): BuiltRunSummary {
  const { thread } = params;
  const folder = params.folder || thread.cwd;

  const agents: ShareAgentEntry[] = thread.members.map((member) => ({
    name: member.name || params.seatLabels?.[member.provider] || member.provider,
    model: member.model || undefined,
    role: member.role || undefined,
  }));

  const recordedFiles: ShareFileChange[] = [];
  let entryStat = "";
  for (const entry of thread.entries) {
    if (entry.payload.stat?.trim()) entryStat = entry.payload.stat.trim();
    for (const file of entry.payload.files ?? []) {
      if (file.trim()) recordedFiles.push({ path: file.trim(), added: null, removed: null });
    }
  }
  const merged = mergeFileChanges(recordedFiles, folder, params.gitFileStats, params.gitRepoInfo);
  const diffStat = merged.diffStat || entryStat;

  const firstUserEntry = thread.entries.find((entry) => entry.kind === "user" && entry.payload.text?.trim())?.payload.text;
  const task = thread.task.trim() || firstUserEntry?.trim() || thread.title;

  return buildRunSummaryMarkdown(
    {
      title: thread.title || task,
      task,
      agents,
      files: merged.files,
      diffStat,
      status: TEAM_STATE_LABELS[thread.state],
      result: teamResultText(thread),
      openFindings: teamOpenFindings(thread),
      folder,
    },
    { redact: params.redact, labels: params.labels },
  );
}
