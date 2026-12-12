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

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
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
  device: { id: string; name: string; push: boolean };
  assistant_name: string;
  push_key: string;
  push_subscribed: boolean;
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
      try {
        const body = (await response.json()) as { detail?: unknown };
        if (typeof body.detail === "string") detail = body.detail;
      } catch {
        /* a plain-text error keeps the status code */
      }
      throw new ApiError(response.status, detail);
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

  decide(approvalId: string, decision: "allow" | "deny"): Promise<{ ok: boolean }> {
    return this.send(`/api/mobile/app/lead/approvals/${encodeURIComponent(approvalId)}`, {
      method: "POST",
      body: JSON.stringify({ decision }),
    });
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
