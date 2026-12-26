/** Proof that a call's side effect happened; `none` = the tool could not show any. */
export interface ToolReceipt {
  id: string;
  state: "backed" | "none";
  summary: string;
  link: string;
}

const str = (value: unknown) => typeof value === "string" ? value : "";

export function receiptOf(raw: unknown): { receipt?: ToolReceipt } {
  if (!raw || typeof raw !== "object") return {};
  const r = raw as Record<string, unknown>;
  const id = str(r.id);
  if (!id || (r.state !== "backed" && r.state !== "none")) return {};
  return { receipt: { id, state: r.state, summary: str(r.summary), link: str(r.link) } };
}
