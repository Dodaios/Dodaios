import { tr } from "@/components/agentchat/traceEntries";

/** Recognize common inspection commands without executing or exposing arbitrary arguments. */
export function commandPurpose(raw: string, t: (key: string) => string): string {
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
