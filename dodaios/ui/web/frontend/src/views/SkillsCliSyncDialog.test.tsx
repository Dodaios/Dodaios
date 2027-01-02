import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { setUiLanguage } from "@/i18n";
import { SkillsCliSyncDialog, type SkillsCliMode } from "@/views/SkillsCliSyncDialog";

interface Call {
  url: string;
  method: string;
  body?: unknown;
}

function installFetchMock(): Call[] {
  const calls: Call[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const respond = (payload: unknown) =>
      ({
        ok: true,
        status: 200,
        json: async () => payload,
        text: async () => JSON.stringify(payload),
      }) as Response;

    if (method === "GET" && url === "/api/skills/cli-sources") {
      return respond({
        sources: [
          {
            id: "claude",
            label: "Claude Code",
            path: "/home/me/.claude/skills",
            found: true,
            skill_count: 3,
            new_count: 2,
            managed_count: 0,
          },
          {
            id: "codex",
            label: "Codex",
            path: "/home/me/.codex/skills",
            found: false,
            skill_count: 0,
            new_count: 0,
            managed_count: 0,
          },
        ],
      });
    }
    if (method === "POST" && url === "/api/skills/import-from-clis") {
      return respond({
        ok: true,
        count: 2,
        added: ["a", "b"],
        skipped: 1,
        drafted: [],
        sources_used: ["Claude Code"],
        note: "2 new skills imported from Claude Code, 1 skipped (already exist).",
        note_code: "imported_with_skipped",
        note_params: { added: "2", sources: "Claude Code", skipped: "1" },
      });
    }
    if (method === "GET" && url === "/api/skills/sync-targets") {
      return respond({
        targets: [
          {
            id: "agents",
            label: "Shared Agents (~/.agents/skills)",
            path: "/home/me/.agents/skills",
            installed: true,
            exists: true,
            managed_count: 1,
            is_shared_standard: true,
          },
          {
            id: "claude",
            label: "Claude Code",
            path: "/home/me/.claude/skills",
            installed: true,
            exists: true,
            managed_count: 0,
            is_shared_standard: false,
          },
        ],
      });
    }
    if (method === "POST" && url === "/api/skills/sync-to-clis") {
      return respond({
        ok: true,
        synced: 2,
        removed: 0,
        skipped_manual: 0,
        targets_used: ["Shared Agents (~/.agents/skills)"],
        note: "Synced 2 skill copies to Shared Agents (~/.agents/skills).",
        note_code: "synced",
        note_params: { synced: "2", targets: "Shared Agents (~/.agents/skills)" },
      });
    }
    throw new Error(`unexpected fetch ${method} ${url}`);
  });
  (globalThis as unknown as { fetch: typeof fetch }).fetch =
    fetchMock as unknown as typeof fetch;
  return calls;
}

function renderDialog(initialMode: SkillsCliMode, onClose = vi.fn()) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return {
    onClose,
    ...render(
      <QueryClientProvider client={qc}>
        <SkillsCliSyncDialog initialMode={initialMode} onClose={onClose} />
      </QueryClientProvider>,
    ),
  };
}

beforeEach(() => setUiLanguage("en"));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("SkillsCliSyncDialog", () => {
  it("lists detected CLI skill folders and imports selected sources", async () => {
    const calls = installFetchMock();
    const { onClose } = renderDialog("import");

    expect(await screen.findByText("Claude Code")).toBeTruthy();
    expect(screen.getByText("2 new · 3 total")).toBeTruthy();
    expect(screen.queryByText("Codex")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Import selected" }));
    await waitFor(() => {
      expect(calls).toContainEqual({
        url: "/api/skills/import-from-clis",
        method: "POST",
        body: { sources: ["claude"] },
      });
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("syncs active skills to selected CLI folders", async () => {
    const calls = installFetchMock();
    const { onClose } = renderDialog("sync");

    expect(await screen.findByText("Shared Agents (~/.agents/skills)")).toBeTruthy();
    expect(screen.getByText("1 synced")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Sync selected" }));
    await waitFor(() => {
      expect(calls).toContainEqual({
        url: "/api/skills/sync-to-clis",
        method: "POST",
        body: { targets: ["agents"], include_builtin: false },
      });
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
