/**
 * Recognize when a coding agent loads or invokes a skill, across every
 * runner: dedicated skill tools, direct reads of a `SKILL.md` file, or
 * read-only shell commands viewing `SKILL.md`.
 */

import type { ToolBlock } from "./reduce";

export interface SkillLoad {
  /** The skill's own name ("humanizer", "drive-dodaios-cli"), or "" if unnamed. */
  name: string;
  /** The `SKILL.md` path when loaded from disk, or "" when invoked by name. */
  path: string;
}

const SKILL_FILE_RE = /(?:^|[\\/])SKILL\.md$/i;

/** Bare tool names (lower, no "-"/"_"/" ") that invoke or load a skill. */
const SKILL_TOOLS: ReadonlySet<string> = new Set([
  "skill",
  "useskill",
  "loadskill",
  "readskill",
  "invokeskill",
  "activateskill",
  "runskill",
  "getskill",
  "societyrunskill",
  "societyskill",
]);

const SKILL_ARG_KEYS = ["skill", "skill_name", "skillName", "name", "id", "slug", "path", "file_path"];
const READ_PATH_KEYS = ["file_path", "path", "notebook_path", "filename", "filePath", "TargetFile", "Path", "target_file"];
const COMMAND_KEYS = ["command", "cmd", "CommandLine", "commandLine", "script"];

function firstString(record: Record<string, unknown>, keys: readonly string[]): string {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

/** Whether a path points to a skill's `SKILL.md` definition file. */
export function isSkillFilePath(path: string): boolean {
  const clean = path.trim().replace(/^["']|["']$/g, "");
  return SKILL_FILE_RE.test(clean);
}

/** Extract the skill folder name from `.../skills/<name>/SKILL.md`, or "". */
export function skillNameFromPath(path: string): string {
  const clean = path.trim().replace(/^["']|["']$/g, "").replace(/\\/g, "/");
  const parts = clean.split("/").filter(Boolean);
  if (parts.length < 2 || !/^SKILL\.md$/i.test(parts[parts.length - 1])) return "";
  const parent = parts[parts.length - 2];
  if (!parent || parent.startsWith(".") || /^(?:skills?|agents?)$/i.test(parent)) return "";
  return parent;
}

/** Extract `name:` from YAML frontmatter of a read `SKILL.md` output, if present. */
export function skillNameFromFrontmatter(output: string | null | undefined): string {
  if (!output) return "";
  const lines = output.split(/\r?\n/, 35);
  let i = 0;
  while (i < lines.length && !lines[i].trim()) i += 1;
  // Some file readers prefix lines with line numbers ("1: ---" or "1→---").
  const stripNum = (line: string) => line.replace(/^\s*\d+\s*[:→|\t]\s*/, "");
  if (i >= lines.length || stripNum(lines[i]).trim() !== "---") return "";
  for (i += 1; i < lines.length; i++) {
    const line = stripNum(lines[i]);
    if (line.trim() === "---") break;
    const match = /^\s*name\s*:\s*["']?([^"'\r\n#]+?)["']?\s*$/i.exec(line);
    if (match && match[1].trim()) return match[1].trim();
  }
  return "";
}

/** Whether a bare tool name (already stripped of server/transport prefixes) is a skill loader. */
export function isSkillToolBareName(bareName: string): boolean {
  const key = bareName.trim().toLowerCase().replace(/[-_\s]/g, "");
  return SKILL_TOOLS.has(key);
}

/**
 * Unwrap shell invocations and leading directory changes so we inspect the
 * actual command being executed.
 */
function unwrapShellCommand(raw: string): string {
  let cmd = raw.trim();
  const wrapper = /^(?:"[^"]*[\\/](?:powershell|pwsh|cmd)\.exe"|(?:powershell|pwsh|cmd)(?:\.exe)?|(?:[\w./-]*\/)?(?:ba|z)?sh)\s+(?:-\w+\s+)*?(?:-command|-lc|-c|\/c)\s+(["'])([\s\S]*)\1$/i.exec(cmd);
  if (wrapper?.[2]) cmd = wrapper[2].trim();
  for (let i = 0; i < 3; i++) {
    const next = cmd.replace(/^(?:cd|Set-Location|pushd)\s+(?:"[^"]*"|'[^']*'|\S+)\s*(?:&&|;|\|\||\r?\n)\s*/i, "");
    if (next === cmd) break;
    cmd = next;
  }
  return cmd.trim();
}

/**
 * Extract the `SKILL.md` path from a read-only shell command (`cat`,
 * `Get-Content`, `head`, `tail`, `sed -n`, `type`, `bat`, `more`, `less`),
 * or "" for any other command.
 */
export function skillPathFromCommand(raw: string): string {
  const cmd = unwrapShellCommand(raw);
  if (!cmd || /[\r\n]/.test(cmd)) return "";
  // Reject output redirection or chained commands that might mutate files.
  if (/[<>]|&&|;/.test(cmd)) return "";
  // Allow only read-only pipes (e.g. `Get-Content ... | Select-Object -First 80`).
  const firstSegment = cmd.split("|")[0].trim();
  const viewer = /^(?:cat|Get-Content|gc|head|tail|sed|type|bat|more|less)\b/i.exec(firstSegment);
  if (!viewer) return "";
  if (/^sed$/i.test(viewer[0]) && !/\s-n\b/.test(firstSegment)) return "";
  const rest = firstSegment.slice(viewer[0].length);
  const quoted = /["']([^"'\r\n]*?(?:^|[\\/])SKILL\.md)["']/i.exec(rest);
  if (quoted?.[1]) return quoted[1].trim();
  const unquoted = /(?:^|\s)([^\s"'|;&<>]*?(?:^|[\\/])SKILL\.md)(?=$|\s)/i.exec(rest);
  if (unquoted?.[1]) return unquoted[1].trim();
  return "";
}

/**
 * Detect whether a tool call loads or invokes a skill.
 *
 * Returns `{ name, path }` when recognized, or `null` for ordinary calls.
 */
export function detectSkillLoad(
  block: ToolBlock,
  bareName: string,
  action: string | null,
  record: Record<string, unknown>,
  detail: string,
): SkillLoad | null {
  if (isSkillToolBareName(bareName)) {
    const raw = firstString(record, SKILL_ARG_KEYS);
    if (raw && isSkillFilePath(raw)) {
      return { name: skillNameFromPath(raw) || skillNameFromFrontmatter(block.output), path: raw };
    }
    const filePath = firstString(record, ["file_path", "path"]);
    const path = filePath && isSkillFilePath(filePath) ? filePath : "";
    const name = raw.replace(/^\/+/, "") || (path ? skillNameFromPath(path) : "") || skillNameFromFrontmatter(block.output);
    return { name, path };
  }

  if (action === "read") {
    const path = firstString(record, READ_PATH_KEYS) || detail;
    if (path && isSkillFilePath(path)) {
      return { name: skillNameFromPath(path) || skillNameFromFrontmatter(block.output), path };
    }
  }

  if (action === "command") {
    const raw = firstString(record, COMMAND_KEYS) || (typeof block.input === "string" ? block.input : "") || detail;
    const path = skillPathFromCommand(raw);
    if (path) {
      return { name: skillNameFromPath(path) || skillNameFromFrontmatter(block.output), path };
    }
  }

  return null;
}
