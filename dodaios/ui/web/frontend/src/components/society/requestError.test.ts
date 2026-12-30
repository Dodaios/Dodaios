import { describe, expect, it } from "vitest";
import { requestError } from "./data";

describe("requestError", () => {
  it("keeps the backend's detail and falls back to the status", () => {
    expect(requestError({ detail: "plain" }, "HTTP 422").message).toBe("plain");
    expect(requestError({ detail: { reason: "other", detail: "typed" } }, "HTTP 409").message).toBe("typed");
    expect(requestError({ detail: { reason: "other" } }, "HTTP 409").message).toBe("HTTP 409");
    expect(requestError(null, "create 500").message).toBe("create 500");
  });
});
