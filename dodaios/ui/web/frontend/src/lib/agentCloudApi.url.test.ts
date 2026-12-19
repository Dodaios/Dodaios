import { describe, expect, it } from "vitest";
import { cloudSessionUrl, type CloudCapability } from "./agentCloudApi";

const cap = (over: Partial<CloudCapability>): CloudCapability => ({
  label: "Cloud", mode: "session", requires_env: false, supports_env: false, portal_url: "",
  supports_apply: false, supports_diff: false, ...over,
});

describe("the web page of one cloud session", () => {
  it("puts the session id after the cloud's own session prefix", () => {
    expect(cloudSessionUrl(cap({ portal_url: "https://app.devin.ai", session_url_prefix: "https://app.devin.ai/sessions/" }), "abc"))
      .toBe("https://app.devin.ai/sessions/abc");
  });

  it("keeps an address the vendor reported itself", () => {
    expect(cloudSessionUrl(cap({ session_url_prefix: "https://x/" }), "https://app.devin.ai/sessions/abc"))
      .toBe("https://app.devin.ai/sessions/abc");
  });

  it("falls back to the cloud's home page, and to nothing without a cloud", () => {
    expect(cloudSessionUrl(cap({ portal_url: "https://claude.ai/code" }), "")).toBe("https://claude.ai/code");
    expect(cloudSessionUrl(null, "abc")).toBe("");
  });

  it("builds the usual address from a catalog without the prefix", () => {
    expect(cloudSessionUrl(cap({ portal_url: "https://claude.ai/code/" }), "session_1")).toBe("https://claude.ai/code/session_1");
    expect(cloudSessionUrl(cap({ mode: "task", portal_url: "https://chatgpt.com/codex" }), "t1")).toBe("https://chatgpt.com/codex/tasks/t1");
  });
});
