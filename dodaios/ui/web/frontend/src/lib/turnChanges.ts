/** The server derives every path and replacement from the recorded turn. */
export type Edit = {
  key: string;
  old: number;
  new: number;
  removed: string;
  added: string;
  context: string;
};

export type ChangeFile = {
  path: string;
  created: boolean;
  deleted: boolean;
  blocked: boolean;
  edits: Edit[];
};

export type Changes = {
  files: ChangeFile[];
  actions: { id: string; redo: boolean; time: number }[];
  redo: boolean;
  /** Files the turn may have edited, but whose text no snapshot holds. */
  left_out?: string[];
};

export type Conflict = {
  path: string;
  key: string;
  start: number;
  current: string | null;
  restore: string | null;
  manual: boolean;
};

export type Review = {
  state: string;
  token: string;
  conflicts: Conflict[];
  files: { path: string; created: boolean; deleted: boolean; patch: string }[];
};

export type Selection = {
  source: string;
  selected: string[];
  decisions: Record<string, string>;
  state?: string;
};

async function read<T>(path: string, body?: Selection & { token?: string }): Promise<T> {
  const response = await fetch(path, body ? {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  } : { cache: "no-store" });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === "string" ? error.detail : "failed");
  }
  return response.json();
}

export function changeApi(session: string, turn: string) {
  const base = `/api/agent-chat/sessions/${encodeURIComponent(session)}/checkpoints/${encodeURIComponent(turn)}/changes`;
  return {
    load: (source: string) => read<Changes>(`${base}?source=${encodeURIComponent(source)}`),
    preview: (body: Selection) => read<Review>(`${base}/preview`, body),
    apply: (body: Selection, token: string) => read<{ action: string }>(`${base}/apply`, { ...body, token }),
  };
}
