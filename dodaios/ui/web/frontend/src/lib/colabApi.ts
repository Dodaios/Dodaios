/** Client for `/api/colab` (dodaios/ui/web/colab_routes.py). */
import type { LoginFlowState } from "@/lib/agentAccountsApi";

export interface ColabMachine {
  /** "?" for a machine another computer or the website started. */
  name: string;
  endpoint: string;
  hardware: string;
}

export interface ColabStatus {
  state:
    | "unsupported"
    | "not_installed"
    | "installing"
    | "install_failed"
    | "signed_out"
    | "error"
    | "ready";
  balance: number | null;
  /** Units per hour everything running uses together. */
  hourly: number | null;
  /** Null when the list could not be read, which is not "none". */
  machines: ColabMachine[] | null;
}

async function request<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`/api${path}`, body === undefined ? { cache: "no-store" } : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = (await res.json().catch(() => null)) as (T & { detail?: unknown }) | null;
  if (!res.ok || data === null) {
    throw new Error(typeof data?.detail === "string" ? data.detail : `HTTP ${res.status}`);
  }
  return data;
}

export const colabApi = {
  status: () => request<ColabStatus>("/colab"),
  install: () => request<{ ok: boolean }>("/clis/colab/install", { method: "uv" }),
  /** Re-reads the login, so the assistant gets or loses the Colab tool at once. */
  recheck: () => request<unknown>("/clis/colab/check", {}),
  startLogin: () => request<{ flow: LoginFlowState }>("/colab/login-flow", {}).then((r) => r.flow),
  loginInTerminal: () =>
    request<{ ok: boolean; error: string | null }>("/clis/colab/spawn-external", { kind: "login" }),
  stop: (endpoint: string) => request<{ ok: boolean }>("/colab/stop", { endpoint }),
};
