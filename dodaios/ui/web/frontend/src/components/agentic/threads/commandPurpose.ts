import { capitalize, tr, type Call } from "@/components/agentchat/traceEntries";

/** Recognize common inspection commands without executing or exposing arbitrary arguments. */
function commandPurpose(raw: string, t: (key: string) => string): string {
  const wrapper = /^(?:"[^"]*[\\/](?:powershell|pwsh)\.exe"|(?:powershell|pwsh)(?:\.exe)?|(?:[\w./-]*\/)?(?:ba)?sh)\s+(?:-\w+\s+)*?(?:-command|-lc|-c)\s+(["'])([\s\S]*)\1$/i.exec(raw.trim());
  // A shell wrapper may change its working directory on a separate first line.
  const cmd = (wrapper?.[2] ?? raw).trim().replace(/^(?:Set-Location|cd)\s+[^\r\n;&|]+\r?\n/i, "").trim();
  if (/^(?:rg|grep)\s/.test(cmd)) return tr(t, "act.search_one");
  if (/[;&|<>`$\r\n]/.test(cmd)) return "";

  const test = /^(?:(?:python(?:3)?\s+-m\s+)?pytest|npm(?:\.cmd)?\s+(?:run\s+)?test|(?:npx\s+)?vitest(?:\s+run)?)(?:\s|$)/i.exec(cmd);
  if (test) {
    const args = cmd.slice(test[0].length).trim();
    const target = /^(?:-[qvx]+\s+)*(["']?)([\w./\\:-]+)\1(?:\s+-[qvx]+)*$/.exec(args);
    return target && !target[2].startsWith("-") ? tr(t, "call.tests_at", { target: target[2] }) : tr(t, "call.tests");
  }
  if (/^(?:npm(?:\.cmd)?\s+run\s+build|(?:npx\s+)?vite\s+build)(?:\s|$)/i.test(cmd)) return tr(t, "call.build");
  const check = /^(?:python(?:3)?\s+-m\s+)?(ruff\s+(?:check|format\s+--check)|mypy|tsc\s+--noEmit)(?:\s|$)/i.exec(cmd);
  if (check) return tr(t, "call.check_with", { target: check[1] });
  const read = /^(?:cat|Get-Content)\s+(?:-LiteralPath\s+|-Path\s+)?(["']?)([\w./\\: -]+)\1$/i.exec(cmd);
  if (read && (read[1] || !read[2].includes(" ")) && !read[2].startsWith("-")) return tr(t, "call.read", { target: read[2] });
  const inspect = /^(git\s+(?:status|diff|log|show)|gh\s+(?:run|pr)\s+(?:view|list|checks))\b/i.exec(cmd);
  return inspect ? tr(t, "call.check_with", { target: inspect[1] }) : "";
}

/**
 * What the agent itself said a call is for ("Show the lines with relative
 * links"): the short description some runtimes send along with a command.
 */
export function callPurpose(call: Call): string {
  const input = call.block.input;
  if (!input || typeof input !== "object" || Array.isArray(input)) return "";
  const args = input as Record<string, unknown>;
  // Code execution tools carry a user-facing activity title alongside their source.
  const activity = typeof args.code === "string" && /(?:^|__)js$/i.test(call.block.name) ? args.title : null;
  const said = typeof args.description === "string" && args.description.trim() ? args.description : activity;
  const text = typeof said === "string" ? said.replace(/\s+/g, " ").trim() : "";
  return text.length > 160 ? `${text.slice(0, 159).trimEnd()}…` : text;
}

/**
 * A lone call as its line says it: the agent's own words for it, else what it
 * did and to what ("Read src/app.ts"). A bare command line or search pattern
 * is no sentence, so it reads "Ran a command" and shows itself one click away.
 */
export function callWords(call: Call, t: (key: string) => string): string {
  if (call.kind === "skill") return call.text;
  const purpose = callPurpose(call);
  if (purpose) return purpose;
  if (call.kind === "command") {
    const input = call.block.input;
    const command = input && typeof input === "object" && "command" in input ? input.command : input;
    return commandPurpose(typeof command === "string" ? command : call.text, t) || capitalize(tr(t, "act.command_one"));
  }
  return call.text;
}

/** Keep each action visible when a runtime describes individual calls but not their group. */
export function groupPurpose(calls: readonly Call[], t: (key: string) => string): string {
  if (calls.length < 2 || !calls.some(callPurpose)) return "";
  return [...new Set(calls.map((call) => callWords(call, t)))].join(" · ");
}
