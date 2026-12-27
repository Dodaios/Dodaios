/**
 * The phone's client for `/api/mobile/app/*`.
 *
 * Redeeming a pairing code sets an HttpOnly, SameSite=Strict cookie scoped to
 * `/api/mobile/app`; JavaScript never sees or persists the device credential.
 * Any legacy token left in localStorage from an older build is sent once on
 * `/api/mobile/app/me` so the server upgrades it to the HttpOnly cookie, then
 * removed from storage immediately.
 */

export const TOKEN_KEY = "dodaios.mobile.token";

export class Unpaired extends Error {
  constructor() {
    super("unpaired");
    this.name = "Unpaired";
  }
}

export interface FieldError {
  index: number;
  code: string;
  message: string;
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
    public readonly fieldErrors: FieldError[] = [],
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface ProactiveInsightOption {
  id: string;
  label: string;
  action: string;
  prompt?: string;
  primary?: boolean;
}

export interface InsightFeedbackBody {
  outcome: "acted" | "snoozed" | "not_useful" | "less_like_this" | "dismissed";
  option_id?: string;
  option_label?: string;
  category?: string;
  topic?: string;
  snooze_minutes?: number;
}

export interface TimelineRow {
  id: string;
  kind: "user" | "assistant" | "approval" | "question" | "notice" | "error";
  text: string;
  ts_ms: number;
  approval_id?: string;
  name?: string;
  decision?: string | null;
  answered?: boolean;
  notice_kind?: string;
  status?: string;
  insight_id?: string;
  category?: string;
  urgency?: string;
  sources?: string[];
  options?: ProactiveInsightOption[];
  resolved?: string;
  chosen_option_label?: string;
}

export interface Timeline {
  rows: TimelineRow[];
  pending_approvals: string[];
  waiting: boolean;
  running: boolean;
  last_seq: number;
  session_id: string;
  title: string;
}

export interface Me {
  device: {
    id: string;
    name: string;
    push: boolean;
    policy?: string;
    capabilities?: string[];
  };
  assistant_name: string;
  push_key: string;
  push_subscribed: boolean;
}

// ------------------------------------------------------------- decisions

export interface DecisionOption {
  index: number;
  label: string;
}

export interface DecisionQuestion {
  index: number;
  prompt: string;
  options: DecisionOption[];
  multi: boolean;
  allow_text: boolean;
  required: boolean;
  answered: boolean;
  accepted_answer: { answer?: string; option_index?: number | null; option_indices?: number[] } | null;
}

export interface DecisionAction {
  name: string;
  target: string;
  consequences: string;
  safe_parameters: string;
  preview_complete: boolean;
}

export interface Decision {
  id: string;
  session_id: string;
  session_title: string;
  revision: string;
  kind: "question" | "approval";
  state: "pending" | "desktop_required" | string;
  expires_at: string | null;
  capabilities: { answer: boolean; allow_once: boolean; deny_once: boolean };
  reason_code: string | null;
  questions?: DecisionQuestion[];
  action?: DecisionAction;
}

export interface DecisionPage {
  items: Decision[];
  next_cursor: string | null;
  as_of: string;
}

export interface Receipt {
  receipt_id: string;
  operation_id: string;
  decision_id: string;
  revision: string;
  outcome: "accepted" | "resolved" | "expired" | "uncertain" | string;
  dispatch_state: "ready" | "dispatching" | "acknowledged" | "uncertain" | "expired" | string;
  accepted_at: string;
}

export interface FieldError {
  index: number;
  code: string;
  message: string;
}

export interface Storage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

function memoryStorage(): Storage {
  const map = new Map<string, string>();
  return {
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => void map.set(k, v),
    removeItem: (k) => void map.delete(k),
  };
}

export function safeStorage(): Storage {
  try {
    const probe = "dodaios.mobile.probe";
    window.localStorage.setItem(probe, "1");
    window.localStorage.removeItem(probe);
    return window.localStorage;
  } catch {
    return memoryStorage();
  }
}

export interface Glance {
  reminders: { id: string; text: string; due_at: string | null; overdue: boolean }[];
  spend: { since: string; cost_usd: number; subscription_usd: number; tokens_total: number; eur_per_usd: number };
}

export class MobileApi {
  constructor(
    private readonly storage: Storage,
    private readonly fetchImpl: typeof fetch = (input, init) => fetch(input, init),
  ) {}

  get token(): string | null {
    return this.storage.getItem(TOKEN_KEY);
  }

  forget(): void {
    this.storage.removeItem(TOKEN_KEY);
  }

  private async send<T>(path: string, init: RequestInit = {}, raw = false): Promise<T> {
    const legacyToken = this.token;
    const headers = new Headers(init.headers ?? {});
    if (legacyToken && !raw) headers.set("Authorization", `Bearer ${legacyToken}`);
    if (init.body && !(init.body instanceof ArrayBuffer) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const response = await this.fetchImpl(path, {
      ...init,
      headers,
      credentials: "same-origin",
    });
    if (response.status === 401) {
      if (!raw) this.forget();
      let detail = "";
      try {
        detail = String(((await response.json()) as { detail?: unknown }).detail ?? "");
      } catch {
        detail = "";
      }
      if (raw) throw new ApiError(401, detail);
      throw new Unpaired();
    }
    if (!response.ok) {
      let detail = `${response.status}`;
      let fieldErrors: FieldError[] = [];
      try {
        const body = (await response.json()) as {
          detail?: unknown;
          message?: unknown;
          field_errors?: unknown;
        };
        if (typeof body.detail === "string") detail = body.detail;
        else if (typeof body.message === "string") detail = body.message;
        if (Array.isArray(body.field_errors)) {
          fieldErrors = body.field_errors.filter(
            (e): e is FieldError =>
              typeof e === "object" &&
              e !== null &&
              typeof (e as FieldError).index === "number" &&
              typeof (e as FieldError).code === "string" &&
              typeof (e as FieldError).message === "string",
          );
        }
      } catch {
        /* a plain-text error keeps the status code */
      }
      throw new ApiError(response.status, detail, fieldErrors);
    }
    return (await response.json()) as T;
  }

  /** Spend a pairing code; the server sets the HttpOnly device cookie directly. */
  async pair(code: string, name: string): Promise<{ assistant_name: string }> {
    const body = await this.send<{ assistant_name: string }>(
      "/api/mobile/pair/redeem",
      { method: "POST", body: JSON.stringify({ code, name }) },
      true,
    );
    this.forget();
    return { assistant_name: body.assistant_name };
  }

  glance(): Promise<Glance> {
    return this.send<Glance>("/api/mobile/app/glance");
  }

  async me(): Promise<Me> {
    const hadLegacy = Boolean(this.token);
    const result = await this.send<Me>("/api/mobile/app/me");
    if (hadLegacy) this.forget();
    return result;
  }

  lead(tail = 160): Promise<Timeline> {
    return this.send<Timeline>(`/api/mobile/app/lead?tail=${tail}`);
  }

  sendMessage(text: string): Promise<{ turn_id: string; queued: boolean }> {
    return this.send("/api/mobile/app/lead/messages", {
      method: "POST",
      body: JSON.stringify({ text }),
    });
  }

  decide(
    approvalId: string,
    decision: "allow" | "deny" | "allow_always",
    ttlS = 0,
  ): Promise<{ ok: boolean; timed_s?: number | null }> {
    return this.send(`/api/mobile/app/lead/approvals/${encodeURIComponent(approvalId)}`, {
      method: "POST",
      body: JSON.stringify({ decision, ttl_s: ttlS }),
    });
  }

  /** Synthesized speech for `text` as a WAV blob (the desktop's own voice). */
  async speak(text: string, language = ""): Promise<Blob> {
    const headers = new Headers({ "Content-Type": "application/json" });
    const legacyToken = this.token;
    if (legacyToken) headers.set("Authorization", `Bearer ${legacyToken}`);
    const response = await this.fetchImpl("/api/mobile/app/speak", {
      method: "POST",
      headers,
      credentials: "same-origin",
      body: JSON.stringify({ text, language }),
    });
    if (!response.ok) {
      throw new ApiError(response.status, `speak ${response.status}`);
    }
    return response.blob();
  }

  insightFeedback(insightId: string, body: InsightFeedbackBody): Promise<{ ok: boolean }> {
    return this.send(`/api/mobile/app/lead/insights/${encodeURIComponent(insightId)}/feedback`, {
      method: "POST",
      body: JSON.stringify(body),
    });
  }

  voiceNote(pcm: ArrayBuffer, language: string): Promise<{ text: string }> {
    const query = language ? `&language=${encodeURIComponent(language)}` : "";
    return this.send(`/api/mobile/app/lead/voice-note?sample_rate=16000${query}`, {
      method: "POST",
      body: pcm,
      headers: { "Content-Type": "application/octet-stream" },
    });
  }

  subscribePush(subscription: PushSubscriptionJSON): Promise<{ subscribed: boolean }> {
    return this.send("/api/mobile/app/push/subscription", {
      method: "PUT",
      body: JSON.stringify({ endpoint: subscription.endpoint, keys: subscription.keys ?? {} }),
    });
  }

  unsubscribePush(): Promise<{ subscribed: boolean }> {
    return this.send("/api/mobile/app/push/subscription", { method: "DELETE" });
  }

  // ---------------------------------------------------------- decisions (V1)

  decisions(cursor = ""): Promise<DecisionPage> {
    const q = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
    return this.send<DecisionPage>(`/api/mobile/app/decisions?limit=50${q}`);
  }

  decision(id: string): Promise<Decision> {
    return this.send<Decision>(`/api/mobile/app/decisions/${encodeURIComponent(id)}`);
  }

  submitAnswers(
    id: string,
    operationId: string,
    revision: string,
    answers: { index: number; option_indices?: number[]; text?: string }[],
  ): Promise<Receipt> {
    return this.send<Receipt>(`/api/mobile/app/decisions/${encodeURIComponent(id)}/answers`, {
      method: "POST",
      body: JSON.stringify({ operation_id: operationId, revision, answers }),
    });
  }

  submitApproval(
    id: string,
    operationId: string,
    revision: string,
    decision: "allow_once" | "deny_once",
  ): Promise<Receipt> {
    return this.send<Receipt>(`/api/mobile/app/decisions/${encodeURIComponent(id)}/approval`, {
      method: "POST",
      body: JSON.stringify({ operation_id: operationId, revision, decision }),
    });
  }

  operation(operationId: string): Promise<Receipt> {
    return this.send<Receipt>(`/api/mobile/app/operations/${encodeURIComponent(operationId)}`);
  }

  receipt(receiptId: string): Promise<Receipt> {
    return this.send<Receipt>(`/api/mobile/app/receipts/${encodeURIComponent(receiptId)}`);
  }

  async unpair(): Promise<void> {
    try {
      await this.send("/api/mobile/app/unpair", { method: "POST" });
    } finally {
      this.forget();
    }
  }
}

/** The pairing code carried in `#pair=CODE`, or "". */
export function pairingCodeFromHash(hash: string): string {
  const match = /(?:^#|&)pair=([A-Za-z0-9]+)/.exec(hash || "");
  return match ? match[1].toUpperCase() : "";
}
