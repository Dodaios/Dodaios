import { afterEach, expect, it, vi } from "vitest";
import { recentReads } from "./previewReads";

afterEach(() => { vi.restoreAllMocks(); });

it("shows fresh entries on a return visit while still revalidating and scopes them to a folder", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(["a"]).mockResolvedValueOnce(["b"]);
  const recent = recentReads<string[]>(fetch, () => true);
  const a = recent.load("w", "/a");
  expect(recent.load("w", "/a")).toBe(a);
  await a;
  const next = recent.load("w", "/a");
  expect(recent.peek("w", "/a")).toEqual(["a"]);
  expect(recent.peek("w", "/b")).toBeUndefined();
  expect(recent.peek("w2", "/a")).toBeUndefined();
  await next;
  expect(recent.peek("w", "/a")).toEqual(["b"]);
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("does not restore a superseded response after an edit or a refresh failure", async () => {
  let deliver!: (value: string) => void;
  const delayed = new Promise<string>((resolve) => { deliver = resolve; });
  const fetch = vi.fn().mockReturnValueOnce(delayed).mockResolvedValueOnce("new").mockRejectedValueOnce(new Error("gone"));
  const recent = recentReads<string>(fetch, () => true);
  const read = recent.load("w", "/a");
  await recent.load("w", "/a", true);
  deliver("old");
  await read;
  expect(recent.peek("w", "/a")).toBe("new");
  await expect(recent.load("w", "/a")).rejects.toThrow("gone");
  expect(recent.peek("w", "/a")).toBeUndefined();
});

it("bounds snapshots by size, age and the number of workspaces", async () => {
  const now = vi.spyOn(performance, "now").mockReturnValue(0);
  const recent = recentReads(async (id) => id, (id) => id !== "too big");
  await recent.load("too big", "/");
  expect(recent.peek("too big", "/")).toBeUndefined();
  for (let i = 0; i < 10; i++) await recent.load(String(i), "/");
  expect(recent.peek("0", "/")).toBeUndefined();
  expect(recent.peek("9", "/")).toBe("9");
  // Back after a look elsewhere: the last listing is painted while the new one is read.
  now.mockReturnValue(5 * 60_000);
  expect(recent.peek("9", "/")).toBe("9");
  // A listing from long ago is not passed off as the folder's content.
  now.mockReturnValue(10 * 60_000 + 1);
  expect(recent.peek("9", "/")).toBeUndefined();
});
