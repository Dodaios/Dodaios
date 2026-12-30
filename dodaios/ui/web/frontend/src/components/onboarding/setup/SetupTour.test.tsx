import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { _resetProvidersCacheForTests } from "@/hooks/useProviders";
import type { useOnboarding } from "@/hooks/useOnboarding";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { SetupTour } from "./SetupTour";

type Onb = ReturnType<typeof useOnboarding>;

const openai = {
  id: "openai",
  label: "OpenAI",
  tier: "brain",
  auth_mode: "api_key",
  secret_keys: ["openai_api_key"],
  secrets_set: {} as Record<string, boolean>,
  dashboard_url: null,
  login_cli: null,
  install_hint: null,
  credential_path_hint: null,
  configured: false,
  active: false,
};

let providers = [openai];
let wakeWord = { phrase: "", enabled: false, engine: "dodaios" };
let cliStatus: Record<string, object> = {};
let defaultCliStatus: object = { installed: true, connected: false, mode: "unknown" };
let detectedAgents: Array<Record<string, unknown>> = [];
let catalogProviders: Array<Record<string, unknown>> = [];
let ollamaQuickstart: Record<string, unknown> = { server_reachable: false, installed: false };
let loginReplies: Record<string, { status: number; body: unknown }> = {};
let firstSeat: () => Promise<unknown> = () => Promise.reject(new Error("not stubbed"));
let calls: Array<{ url: string; method: string; body?: string }> = [];

function stubFetch() {
  calls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      calls.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined });
      const reply = (body: unknown, status = 200) =>
        Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body) });
      if (url === "/api/permissions/status") return reply({ platform: "win32" });
      if (url === "/api/providers") return reply({ providers });
      if (url === "/api/setup/starter-plans") return reply({ plans: [], selected: null, custom_id: "custom" });
      if (url === "/api/agentic-ide/agents?quick=true") return reply({ agents: detectedAgents });
      if (url === "/api/agent-chat/catalog?surface=agent") return reply({ providers: catalogProviders });
      if (url === "/api/providers/ollama/local-models/quickstart") return reply(ollamaQuickstart);
      if (url === "/api/settings/wake-word/activation" && method === "POST") {
        const sent = JSON.parse(String(init?.body)) as { enabled: boolean };
        wakeWord = { ...wakeWord, enabled: sent.enabled };
        return reply({ ok: true, enabled: sent.enabled, applied_live: false, restart_required: true, persisted: true, message: "" });
      }
      if (url === "/api/settings/wake-word" && method === "PUT") {
        const sent = JSON.parse(String(init?.body)) as { phrase: string };
        wakeWord = { ...wakeWord, phrase: sent.phrase };
        return reply({ ok: true, phrase: sent.phrase, engine: "dodaios", resolved_engine: "dodaios", degraded: false });
      }
      if (url === "/api/settings/wake-word") return reply(wakeWord);
      if (url === "/api/settings/keybinds" && method === "PUT") {
        const sent = JSON.parse(String(init?.body)) as { hotkey: string };
        return reply({ ok: true, action: "call", hotkey: sent.hotkey, persisted: true, restart_required: false });
      }
      if (url === "/api/settings/keybinds") return reply({ keybinds: { call: "ctrl+alt+j", dictate: "f8" }, defaults: {}, suggestions: [] });
      if (url === "/api/settings/autostart" && method === "PUT") return reply({ ok: true, enabled: true, supported: true });
      if (url === "/api/settings/autostart") return reply({ enabled: false, supported: true });
      if (url === "/api/agent-chat/lead/first-seat") return firstSeat();
      if (url.endsWith("/status") && url in cliStatus) return reply(cliStatus[url]);
      if (url.endsWith("/status")) return reply(defaultCliStatus);
      if (url.endsWith("/login") && url in loginReplies) return reply(loginReplies[url].body, loginReplies[url].status);
      return reply({ ok: true });
    }),
  );
}

function fakeOnb(over: Partial<NonNullable<Onb["state"]>> = {}): Onb {
  return {
    state: {
      completed: false,
      current_step: null,
      skipped_steps: [],
      terms: { accepted: false, accepted_version: null, current_version: "1.0" },
      wake_word_acknowledged: false,
      tour_completed: false,
      legal_references: [],
      steps: [],
      ...over,
    },
    loading: false,
    error: null,
    refetch: vi.fn(async () => undefined),
    saveStep: vi.fn(async () => undefined),
    acceptTerms: vi.fn(async () => undefined),
    acknowledgeWakeWord: vi.fn(async () => undefined),
    complete: vi.fn(async () => undefined),
    completeTour: vi.fn(async () => undefined),
  };
}

const step = () => screen.getByTestId("setup-card").dataset.step;

beforeAll(async () => {
  await loadLocaleChunk("onboarding");
});

beforeEach(() => {
  providers = [{ ...openai, secrets_set: {} }];
  wakeWord = { phrase: "", enabled: false, engine: "dodaios" };
  cliStatus = {};
  defaultCliStatus = { installed: true, connected: false, mode: "unknown" };
  detectedAgents = [];
  catalogProviders = [];
  ollamaQuickstart = { server_reachable: false, installed: false };
  loginReplies = {};
  firstSeat = () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ changed: false }) });
  setUiLanguage("en");
  _resetProvidersCacheForTests();
  window.sessionStorage.clear();
  useEventStore.getState().setActiveSection("chats");
  stubFetch();
});

afterEach(() => {
  cleanup();
  setUiLanguage("en");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("opens straight on connect with top-right language switcher and optional voice/tour links", async () => {
  render(<SetupTour onb={fakeOnb()} preview={false} onFinished={vi.fn()} />);
  await screen.findByTestId("onboarding-primary");
  expect(step()).toBe("connect");
  expect(screen.queryByTestId("setup-name-input")).toBeNull();
  expect(screen.getByTestId("onboarding-lang-en")).toBeTruthy();
  expect(screen.getByTestId("setup-open-voice")).toBeTruthy();
  expect(screen.getByTestId("setup-take-tour")).toBeTruthy();
});

it("detects signed-in CLIs, shows top green banner, and finishes in 1 click with restartRequired=false", async () => {
  cliStatus["/api/claude/status"] = { installed: true, connected: true, mode: "subscription", user_email: "a@b.c" };
  const onb = fakeOnb();
  const onFinished = vi.fn();
  render(<SetupTour onb={onb} preview={false} onFinished={onFinished} />);

  const banner = await screen.findByTestId("setup-detected-banner");
  expect(banner.textContent).toContain("Claude Code");
  await waitFor(() => expect(screen.getByTestId("setup-sub-claude").dataset.state).toBe("ready"));
  expect(screen.getByTestId("setup-sub-claude").textContent).toContain("a@b.c");
  expect(screen.getByTestId("setup-installed-signin")).toBeTruthy();
  expect(screen.getByTestId("onboarding-primary").textContent).toContain("Start coding");

  await act(async () => {
    fireEvent.click(screen.getByTestId("onboarding-primary"));
  });
  expect(onFinished).toHaveBeenCalledWith({ restartRequired: false });
});

it("detects non-subscription built-in CLIs (Cursor, OpenCode, Kimi, GLM, DeepSeek Harness) and custom CLIs generically", async () => {
  defaultCliStatus = { installed: false, connected: false, mode: "missing" };
  detectedAgents = [
    { name: "claude", display_name: "Claude Code", installed: false, install_command: "npm i -g @anthropic-ai/claude-code", kind: "cli" },
    { name: "codex", display_name: "Codex", installed: false, install_command: "npm i -g @openai/codex", kind: "cli" },
    { name: "cursor", display_name: "Cursor CLI", installed: true, install_command: "curl -fsSL https://cursor.com/install | sh", kind: "cli" },
    { name: "opencode", display_name: "OpenCode", installed: true, install_command: "npm i -g opencode-ai", kind: "cli" },
    { name: "kimi", display_name: "Kimi Code", installed: false, install_command: "npm i -g @moonshot-ai/kimi-code", kind: "cli" },
    { name: "glm", display_name: "GLM Coding Plan", installed: false, install_command: "npm i -g @anthropic-ai/claude-code", kind: "cli" },
    { name: "grok-build", display_name: "Grok Build", installed: false, install_command: "curl -fsSL https://x.ai/cli/unified/install.sh | sh", kind: "cli" },
    { name: "antigravity", display_name: "Antigravity", installed: false, install_command: "curl -fsSL https://antigravity.google/cli/install.sh | sh", kind: "cli" },
    { name: "deepseek-harness", display_name: "DeepSeek Harness", installed: false, install_command: "npm i -g @deepseek-ai/dsh", kind: "cli" },
    { name: "devin", display_name: "Devin", installed: false, install_command: "curl -fsSL https://cli.devin.ai/install.sh | sh", kind: "cli" },
    { name: "my-local-cli", display_name: "My Custom CLI", installed: true, install_command: null, kind: "cli", custom: true },
    { name: "shell", display_name: "Plain Terminal", installed: true, install_command: null, kind: "shell" },
  ];
  const onFinished = vi.fn();
  render(<SetupTour onb={fakeOnb()} preview={false} onFinished={onFinished} />);

  // Installed, but nobody can tell whether they are signed in: offered, never "Ready".
  await screen.findByTestId("setup-installed-signin");
  for (const agent of ["cursor", "opencode", "my-local-cli"]) {
    const row = screen.getByTestId(`setup-cli-${agent}`);
    expect(row.dataset.state).toBe("unverified");
    expect(row.textContent).not.toContain("Ready");
  }
  expect(screen.queryByTestId("setup-detected-banner")).toBeNull();
  expect(screen.queryByTestId("setup-cli-shell")).toBeNull();

  // Collapsible "More providers & local model (Ollama)" exposes install_command upfront without a failed click.
  fireEvent.click(screen.getByTestId("setup-more-providers"));
  const kimiToggle = await screen.findByTestId("setup-cli-kimi-install-toggle");
  fireEvent.click(kimiToggle);
  expect(screen.getByTestId("setup-cli-kimi-install").textContent).toContain("npm i -g @moonshot-ai/kimi-code");

  // Choosing one lets the person start on it, and the window still promises nothing.
  expect(screen.getByTestId("onboarding-primary").textContent).toContain("Skip for now");
  fireEvent.click(screen.getByTestId("setup-cli-opencode-use"));
  expect(screen.getByTestId("onboarding-primary").textContent).toContain("Start coding");
  expect(screen.getByTestId("setup-step-title").textContent).toBe("Connect an AI to get started");
  fireEvent.click(screen.getByTestId("onboarding-primary"));
  await waitFor(() => expect(seatCalls()).toEqual([{ provider: "opencode" }]));
  await waitFor(() => expect(onFinished).toHaveBeenCalledWith({ restartRequired: false }));
});

it("never calls an installed but signed-out CLI ready, and says how to sign in", async () => {
  detectedAgents = [
    { name: "opencode", display_name: "OpenCode", installed: true, kind: "cli", login: "unverified", login_command: "opencode auth login" },
    { name: "glm", display_name: "GLM Coding Plan", installed: true, kind: "cli", login: "needs_login", key_slot: "zai_api_key" },
  ];
  render(<SetupTour onb={fakeOnb()} preview={false} onFinished={vi.fn()} />);

  await screen.findByTestId("setup-connect-nothing");
  expect(screen.getByTestId("setup-step-title").textContent).toBe("Connect an AI to get started");
  expect(screen.getByTestId("setup-card").textContent).not.toMatch(/Ready|1-click/);
  expect(screen.getByTestId("setup-sub-claude").dataset.state).toBe("needs_login");
  expect(screen.getByTestId("setup-sub-claude").textContent).toContain("sign-in opens in a terminal window");
  expect(screen.getByTestId("setup-sub-openai").textContent).toContain("sign-in opens in your browser");

  fireEvent.click(screen.getByTestId("setup-cli-opencode-login-toggle"));
  expect(screen.getByTestId("setup-cli-opencode-login").textContent).toContain("opencode auth login");

  // This plan runs on another CLI's binary: only its own key makes it ready.
  expect(screen.getByTestId("setup-cli-glm").dataset.state).toBe("needs_login");
  expect(screen.queryByTestId("setup-cli-glm-use")).toBeNull();
  fireEvent.click(screen.getByTestId("setup-cli-glm-key"));
  expect(screen.getByTestId("setup-cli-glm-key-panel")).toBeTruthy();
});

it("shows a plan with its own key as ready once that key is saved", async () => {
  defaultCliStatus = { installed: false, connected: false, mode: "missing" };
  detectedAgents = [
    { name: "glm", display_name: "GLM Coding Plan", installed: true, kind: "cli", login: "ready", key_slot: "zai_api_key" },
  ];
  render(<SetupTour onb={fakeOnb()} preview={false} onFinished={vi.fn()} />);
  expect((await screen.findByTestId("setup-detected-banner")).textContent).toContain("GLM Coding Plan");
  expect(screen.getByTestId("setup-cli-glm").dataset.state).toBe("ready");
  expect(screen.getByTestId("setup-step-title").textContent).toBe("Ready to code with Dodaios");
});

it("recognizes already-running local Ollama models as ready on open", async () => {
  defaultCliStatus = { installed: false, connected: false, mode: "missing" };
  ollamaQuickstart = { server_reachable: true, installed: true, label: "Qwen 3.5" };
  render(<SetupTour onb={fakeOnb()} preview={false} onFinished={vi.fn()} />);

  const banner = await screen.findByTestId("setup-detected-banner");
  expect(banner.textContent).toContain("Ollama (Qwen 3.5)");
  expect(screen.getByTestId("onboarding-primary").textContent).toContain("Start coding");
});

it("lets the user skip with nothing connected, recording connect as skipped", async () => {
  const onb = fakeOnb();
  const onFinished = vi.fn();
  render(<SetupTour onb={onb} preview={false} onFinished={onFinished} />);
  await screen.findByTestId("setup-connect-nothing");
  await act(async () => {
    fireEvent.click(screen.getByTestId("onboarding-primary"));
  });
  expect(onb.saveStep).toHaveBeenCalledWith("connect", ["connect"]);
  expect(onFinished).toHaveBeenCalledWith({ restartRequired: false });
});

it("exposes install_command upfront for uninstalled CLIs and also on 409 login reply", async () => {
  defaultCliStatus = { installed: false, connected: false, mode: "missing" };
  detectedAgents = [
    { name: "codex", display_name: "Codex", installed: false, install_command: "npm install -g @openai/codex", kind: "cli" },
  ];
  loginReplies["/api/codex/login"] = {
    status: 409,
    body: { detail: { message: "Codex CLI is not installed", install_command: "npm i -g @openai/codex" } },
  };
  render(<SetupTour onb={fakeOnb()} preview={false} onFinished={vi.fn()} />);

  // Upfront collapsible install helper without clicking Sign in first:
  const toggle = await screen.findByTestId("setup-sub-openai-install-toggle");
  fireEvent.click(toggle);
  expect(screen.getByTestId("setup-sub-openai-install").textContent).toContain("npm install -g @openai/codex");

  // Also shows install command from 409 response when clicking Sign in:
  const connect = await screen.findByTestId("setup-sub-openai-connect");
  await act(async () => {
    fireEvent.click(connect);
  });
  const install = await screen.findByTestId("setup-sub-openai-install");
  expect(install.textContent).toContain("npm i -g @openai/codex");
  expect(calls.some((c) => c.url === "/api/codex/login" && c.method === "POST")).toBe(true);
});

it("recognizes a newly available subscription before launching another login", async () => {
  cliStatus["/api/codex/status"] = { installed: true, connected: true, mode: "api_key" };
  render(<SetupTour onb={fakeOnb({ current_step: "connect" })} preview={false} onFinished={vi.fn()} />);
  const connect = await screen.findByTestId("setup-sub-openai-connect");
  cliStatus["/api/codex/status"] = { installed: true, connected: true, mode: "chatgpt" };
  fireEvent.click(connect);
  await waitFor(() => expect(screen.getByTestId("setup-sub-openai").dataset.state).toBe("ready"));
  expect(calls.some((call) => call.url === "/api/codex/login")).toBe(false);
});

it("takes an API key right in the provider's row", async () => {
  render(<SetupTour onb={fakeOnb({ current_step: "connect" })} preview={false} onFinished={vi.fn()} />);
  fireEvent.click(await screen.findByTestId("setup-sub-openai-key"));
  await screen.findByTestId("setup-key-panel-openai");
  expect(screen.queryByTestId("setup-sub-claude-key")).toBeNull();
});

it("opens optional voice settings, tracks wake-word change as restartRequired=true, and finishes without forced tour", async () => {
  wakeWord = { phrase: "Dodaios", enabled: false, engine: "dodaios" };
  const onb = fakeOnb();
  const onFinished = vi.fn();
  render(<SetupTour onb={onb} preview={false} onFinished={onFinished} />);

  fireEvent.click(await screen.findByTestId("setup-open-voice"));
  await waitFor(() => expect(step()).toBe("voice"));
  await waitFor(() => expect(screen.getByTestId("setup-voice-wake").textContent).toContain("Dodaios"));
  await screen.findByTestId("onboarding-autostart");
  expect(screen.getByTestId("setup-voice-keys").textContent).toBe("CtrlAltJ");

  await act(async () => {
    fireEvent.click(screen.getByTestId("setup-voice-wake-switch"));
  });
  await act(async () => {
    fireEvent.click(screen.getByTestId("onboarding-start"));
  });
  expect(onFinished).toHaveBeenCalledWith({ restartRequired: true });
});

it("marks restartRequired=true when UI language changes during setup", async () => {
  cliStatus["/api/claude/status"] = { installed: true, connected: true, mode: "subscription" };
  const onFinished = vi.fn();
  render(<SetupTour onb={fakeOnb()} preview={false} onFinished={onFinished} />);
  await screen.findByTestId("setup-detected-banner");

  await act(async () => {
    fireEvent.click(screen.getByTestId("onboarding-lang-de"));
  });
  await act(async () => {
    fireEvent.click(screen.getByTestId("onboarding-primary"));
  });
  expect(onFinished).toHaveBeenCalledWith({ restartRequired: true });
});

it("sets the Call shortcut by pressing it", async () => {
  render(<SetupTour onb={fakeOnb({ current_step: "voice" })} preview={false} onFinished={vi.fn()} />);
  await waitFor(() => expect(screen.getByTestId("setup-voice-keys").textContent).toBe("CtrlAltJ"));
  fireEvent.click(screen.getByTestId("setup-voice-call-field"));
  expect(screen.getByTestId("setup-voice-call-field").dataset.keybindRecording).toBe("true");
  await act(async () => {
    fireEvent.keyDown(window, { key: "Control", code: "ControlLeft", ctrlKey: true });
    fireEvent.keyDown(window, { key: "k", code: "KeyK", ctrlKey: true });
    fireEvent.keyUp(window, { key: "k", code: "KeyK", ctrlKey: true });
    fireEvent.keyUp(window, { key: "Control", code: "ControlLeft" });
  });
  await waitFor(() => expect(calls.some((c) => c.url === "/api/settings/keybinds" && c.method === "PUT")).toBe(true));
  const put = calls.find((c) => c.url === "/api/settings/keybinds" && c.method === "PUT");
  expect(JSON.parse(put!.body!)).toMatchObject({ action: "call", hotkey: "ctrl+k" });
});

it("refuses a Call shortcut another shortcut already owns", async () => {
  render(<SetupTour onb={fakeOnb({ current_step: "voice" })} preview={false} onFinished={vi.fn()} />);
  await screen.findByTestId("setup-voice-keys");
  fireEvent.click(screen.getByTestId("setup-voice-call-field"));
  await act(async () => {
    fireEvent.keyDown(window, { key: "F8", code: "F8" });
    fireEvent.keyUp(window, { key: "F8", code: "F8" });
  });
  await new Promise((r) => setTimeout(r, 20));
  expect(calls.some((c) => c.url === "/api/settings/keybinds" && c.method === "PUT")).toBe(false);
});

it("runs the optional 30s tour when clicked and finishes cleanly", async () => {
  const onb = fakeOnb();
  const onFinished = vi.fn();
  render(<SetupTour onb={onb} preview={false} onFinished={onFinished} />);
  await act(async () => {
    fireEvent.click(await screen.findByTestId("setup-take-tour"));
  });
  await waitFor(() => expect(step()).toBe("tour"));
  expect(onb.saveStep).toHaveBeenLastCalledWith("tour", []);
  const seen: string[] = [];
  for (let i = 0; i < 12 && !onFinished.mock.calls.length; i++) {
    seen.push(screen.getByTestId("setup-card").dataset.stop ?? "");
    await act(async () => {
      fireEvent.click(screen.getByTestId("walk-next"));
    });
  }
  expect(seen).toEqual(["chat", "voice", "ide", "plugins", "wake", "done"]);
  expect(onFinished).toHaveBeenCalledWith({ restartRequired: false });
  expect(useEventStore.getState().activeSection).toBe("chats");
});

it("lets the optional walk be skipped via button or Escape", async () => {
  const onFinished = vi.fn();
  render(<SetupTour onb={fakeOnb({ current_step: "tour" })} preview={false} onFinished={onFinished} />);
  await screen.findByTestId("walk-skip");
  fireEvent.keyDown(window, { key: "Escape" });
  await waitFor(() => expect(onFinished).toHaveBeenCalledWith({ restartRequired: false }));
});

it("returns to connect from optional voice via Back", async () => {
  render(<SetupTour onb={fakeOnb({ current_step: "voice" })} preview={false} onFinished={vi.fn()} />);
  fireEvent.click(await screen.findByTestId("setup-back"));
  await waitFor(() => expect(step()).toBe("connect"));
});

it("falls back cleanly to connect for legacy persisted step ids and never writes state in replay", async () => {
  wakeWord = { phrase: "Dodaios", enabled: true, engine: "dodaios" };
  const onb = fakeOnb({ completed: true, current_step: "name" });
  render(<SetupTour onb={onb} preview onFinished={vi.fn()} />);
  await screen.findByTestId("onboarding-primary");
  expect(step()).toBe("connect");
  await act(async () => {
    fireEvent.click(screen.getByTestId("setup-open-voice"));
  });
  await waitFor(() => expect(step()).toBe("voice"));
  expect(onb.saveStep).not.toHaveBeenCalled();
});

const seatCalls = () => calls.filter((c) => c.url === "/api/agent-chat/lead/first-seat" && c.method === "POST").map((c) => JSON.parse(c.body!));

it("moves the first chat to a provider that works here before the window closes", async () => {
  cliStatus["/api/codex/status"] = { installed: true, connected: true, mode: "chatgpt" };
  let answer: (value: unknown) => void = () => undefined;
  firstSeat = () => new Promise((resolve) => { answer = resolve; });
  const reopen = vi.spyOn(useAgentChatStore.getState(), "newChat").mockImplementation(() => undefined);
  const onFinished = vi.fn();
  render(<SetupTour onb={fakeOnb()} preview={false} onFinished={onFinished} />);
  await screen.findByTestId("setup-detected-banner");
  await act(async () => {
    fireEvent.click(screen.getByTestId("onboarding-primary"));
  });
  // Nothing was picked: the backend chooses. Typing waits until it has.
  expect(seatCalls()).toEqual([{}]);
  expect(onFinished).not.toHaveBeenCalled();
  expect((screen.getByTestId("onboarding-primary") as HTMLButtonElement).disabled).toBe(true);
  await act(async () => {
    answer({ ok: true, status: 200, json: () => Promise.resolve({ changed: true }) });
  });
  expect(reopen).toHaveBeenCalledTimes(1);
  expect(onFinished).toHaveBeenCalledTimes(1);
});

it("starts the first chat on the subscription the person just signed in to", async () => {
  cliStatus["/api/claude/status"] = { installed: true, connected: true, mode: "subscription" };
  cliStatus["/api/codex/status"] = { installed: true, connected: false, mode: "unknown" };
  render(<SetupTour onb={fakeOnb()} preview={false} onFinished={vi.fn()} />);
  const connect = await screen.findByTestId("setup-sub-openai-connect");
  cliStatus["/api/codex/status"] = { installed: true, connected: true, mode: "chatgpt" };
  fireEvent.click(connect);
  await waitFor(() => expect(screen.getByTestId("setup-sub-openai").dataset.state).toBe("ready"));
  await act(async () => {
    fireEvent.click(screen.getByTestId("onboarding-primary"));
  });
  expect(seatCalls()).toEqual([{ provider: "codex" }]);
});

it("starts the first chat on the provider whose key was just saved", async () => {
  render(<SetupTour onb={fakeOnb()} preview={false} onFinished={vi.fn()} />);
  await screen.findByTestId("setup-sub-openai");
  providers = [{ ...openai, configured: true, secrets_set: { openai_api_key: true } }];
  await act(async () => {
    window.dispatchEvent(new CustomEvent("jarvis:secret-configured", { detail: { key: "openai_api_key", action: "set" } }));
  });
  await waitFor(() => expect(screen.getByTestId("onboarding-primary").textContent).toContain("Start coding"));
  await act(async () => {
    fireEvent.click(screen.getByTestId("onboarding-primary"));
  });
  expect(seatCalls()).toEqual([{ provider: "openai" }]);
});

it("still finishes when the first chat cannot be moved, and a replay never moves it", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  firstSeat = () => Promise.reject(new Error("offline"));
  const onFinished = vi.fn();
  const view = render(<SetupTour onb={fakeOnb()} preview={false} onFinished={onFinished} />);
  await screen.findByTestId("setup-connect-nothing");
  await act(async () => {
    fireEvent.click(screen.getByTestId("onboarding-primary"));
  });
  expect(onFinished).toHaveBeenCalledTimes(1);
  view.unmount();

  calls = [];
  render(<SetupTour onb={fakeOnb({ completed: true })} preview onFinished={onFinished} />);
  await screen.findByTestId("setup-connect-nothing");
  await act(async () => {
    fireEvent.click(screen.getByTestId("onboarding-primary"));
  });
  expect(onFinished).toHaveBeenCalledTimes(2);
  expect(seatCalls()).toEqual([]);
});
