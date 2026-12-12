import { afterEach, describe, expect, it } from "vitest";

import {
  ASSISTANT_NAME_CACHE_KEY,
  readCachedAssistantName,
} from "@/lib/assistantNameCache";

describe("assistant name at boot", () => {
  afterEach(() => localStorage.clear());

  it.each(["", "  ", "Nico", "Assistant", "Dodaios"])("ignores a legacy label %j", (name) => {
    localStorage.setItem(ASSISTANT_NAME_CACHE_KEY, name);
    expect(readCachedAssistantName()).toBe("Dodaios");
    expect(readCachedAssistantName("")).toBe("Dodaios");
  });
});
