export interface TaskConnectionContext {
  toolName?: string;
  inputs?: Record<string, unknown>;
  accountEmail?: string;
  progress?: string;
  alternativeHint?: string;
}

function asStr(value: unknown): string {
  return typeof value === "string" ? value : "";
}

export function parseTaskConnectionContext(p: Record<string, unknown>): {
  accountEmail?: string;
  taskContext?: TaskConnectionContext;
} {
  const rawCtx =
    p.task_context && typeof p.task_context === "object" && !Array.isArray(p.task_context)
      ? (p.task_context as Record<string, unknown>)
      : null;
  const accountEmail =
    asStr(p.account_email) || (rawCtx ? asStr(rawCtx.account_email) : "") || undefined;
  const taskContext: TaskConnectionContext | undefined = rawCtx
    ? {
        toolName: asStr(rawCtx.tool_name) || undefined,
        inputs:
          rawCtx.inputs && typeof rawCtx.inputs === "object" && !Array.isArray(rawCtx.inputs)
            ? (rawCtx.inputs as Record<string, unknown>)
            : undefined,
        accountEmail: asStr(rawCtx.account_email) || undefined,
        progress: asStr(rawCtx.progress) || undefined,
        alternativeHint: asStr(rawCtx.alternative_hint) || undefined,
      }
    : undefined;
  return { accountEmail, taskContext };
}

export function buildCredentialFromPayload(
  p: Record<string, unknown>,
  requestId: string,
  env: string,
) {
  const rawKind = p.kind;
  const kind: "token" | "login" | "plugin" | "cli" =
    rawKind === "login" || rawKind === "plugin" || rawKind === "cli" ? rawKind : "token";
  const { accountEmail, taskContext } = parseTaskConnectionContext(p);
  return {
    requestId,
    asker: asStr(p.asker),
    kind,
    url: asStr(p.url),
    env,
    label: asStr(p.label) || env,
    description: asStr(p.description),
    placeholder: asStr(p.placeholder),
    replace: Boolean(p.replace),
    secretKind: asStr(p.secret_kind),
    expiresMs: typeof p.expires_ms === "number" ? p.expires_ms : null,
    status: null,
    accountEmail,
    taskContext,
  };
}
