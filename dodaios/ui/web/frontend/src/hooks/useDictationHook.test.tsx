import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { testEntry } from "@/views/voice/dictation/testEntry";

import { useDictation } from "./useDictationHook";

afterEach(() => vi.unstubAllGlobals());

const answer = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

it("says so and shows what is left when Delete all could not remove everything", async () => {
  let kept = [testEntry()];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "DELETE") {
      kept = []; // the rows went, one recording did not
      return answer({ detail: "A recording is still here." }, 500);
    }
    return url.startsWith("/api/dictation/history") ? answer({ entries: kept }) : answer({});
  }));
  const { result } = renderHook(() => useDictation());
  await waitFor(() => expect(result.current.entries).toHaveLength(1));
  await act(async () => {
    await expect(result.current.clearHistory()).rejects.toThrow("A recording is still here.");
  });
  expect(result.current.entries).toHaveLength(0);
});
