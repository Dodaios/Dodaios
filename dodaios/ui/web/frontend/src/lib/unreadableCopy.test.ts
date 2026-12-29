import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { deleteSecret, postSecret } from "@/hooks/useProviders";
import { customApiRequest } from "@/lib/customApi";
import { removeAddedPlugin } from "@/lib/customConnector";
import { useEventStore } from "@/store/events";

const FILE = "/data/credentials.json.unreadable-1";
const calls: string[] = [];
type Answer = { status: number; body: Record<string, unknown> };
let deletion: Answer;
let refused: Answer | undefined;

beforeEach(() => {
  calls.length = 0;
  deletion = { status: 200, body: { ok: true, unreadable_copy: null } };
  refused = undefined;
  useEventStore.setState({ toasts: [] });
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${url}`);
    const { status, body } =
      init?.method === "DELETE" && !url.startsWith("/api/secrets/")
        ? deletion
        : ((url.startsWith("/api/secrets/") && refused) || {
            status: 200,
            body: { ok: true, unreadable_copy: FILE },
          });
    return new Response(JSON.stringify(body), { status });
  });
});
afterEach(() => vi.unstubAllGlobals());

const toasts = () => useEventStore.getState().toasts;
/** The words are loaded when they are needed, so a toast comes a moment later. */
const shown = (count: number) => vi.waitFor(() => expect(toasts()).toHaveLength(count));

describe("a file nobody can read that may still hold a deleted key", () => {
  it("is named, and deleted only on request", async () => {
    await deleteSecret("openai_api_key");
    await shown(1);
    expect(toasts()[0].message).toContain(FILE);
    expect(calls).toEqual(["DELETE /api/secrets/openai_api_key"]);

    await toasts()[0].action?.onAction();
    expect(calls[1]).toBe(
      `DELETE /api/settings/unreadable-credentials?file=${encodeURIComponent(FILE)}`,
    );
    expect(toasts()).toHaveLength(1);
  });

  it("is followed by the next one", async () => {
    await deleteSecret("openai_api_key");
    await shown(1);
    deletion.body.unreadable_copy = "/data/credentials.json";
    await toasts()[0].action?.onAction();
    await shown(2);
    expect(toasts()[1].message).toContain("/data/credentials.json.");
  });

  it("says why it could not be deleted", async () => {
    await deleteSecret("openai_api_key");
    await shown(1);
    deletion = { status: 500, body: { detail: "Permission denied" } };
    await toasts()[0].action?.onAction();
    expect(toasts()[1].kind).toBe("error");
    expect(toasts()[1].message).toContain("Permission denied");
  });

  it("is offered too when it refuses a save", async () => {
    refused = { status: 500, body: { detail: "Nothing was saved" } };
    await expect(postSecret("openai_api_key", "K")).rejects.toThrow("Nothing was saved");
    await shown(1);
    expect(toasts()[0].message).toContain(`Dodaios cannot read ${FILE}`);
    await toasts()[0].action?.onAction();
    expect(calls.at(-1)).toMatch(/^DELETE \/api\/settings\/unreadable-credentials/);
  });

  it("is offered too when it refuses a deletion", async () => {
    refused = { status: 500, body: { detail: "The key may still be there" } };
    await expect(deleteSecret("openai_api_key")).rejects.toThrow("may still be there");
    await shown(1);
    expect(toasts()[0].message).toContain(`Dodaios cannot read ${FILE}`);
  });

  it("is named when a custom API is removed", async () => {
    deletion.body = { deleted: true, unreadable_copy: FILE };
    await customApiRequest("/a", { method: "DELETE" });
    await shown(1);
    expect(toasts()[0].message).toContain(FILE);
  });

  it("does not hide a token that a removed plugin left in a store", async () => {
    deletion.body.token_kept = "still in the system's credential store";
    await removeAddedPlugin("todo-fox");
    expect(toasts().map((toast) => toast.message)).toEqual([deletion.body.token_kept]);
  });
});
