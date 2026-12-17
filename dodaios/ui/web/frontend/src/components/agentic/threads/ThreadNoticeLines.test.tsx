import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { NoticeItem } from "@/components/agentchat/reduce";
import { CONTEXT_HANDOVER_KIND } from "@/components/agentchat/contextHandover";
import {
  MODEL_FALLBACK_EXHAUSTED_KIND,
  MODEL_FALLBACK_KIND,
  PAID_FALLBACK_BLOCKED_KIND,
} from "@/components/agentchat/modelFallback";
import {
  ClearedLine,
  ContextHandoverLine,
  DevinNoticeLine,
  isDevinNotice,
  ModelFallbackLine,
  quietNoticeLine,
  THREAD_MOVED_KIND,
} from "./ThreadNoticeLines";

function notice(kind: string, data: Record<string, unknown> = {}, text = "Backend sentence."): NoticeItem {
  return {
    type: "notice", id: "n1", kind, text, agentName: "", agentId: "",
    status: "", tsMs: 0, data, resolved: "",
  } as NoticeItem;
}

afterEach(() => cleanup());

describe("ModelFallbackLine", () => {
  it("reads a switch to another model as a quiet note", () => {
    render(<ModelFallbackLine item={notice(MODEL_FALLBACK_KIND, { limit_label: "Fable", to_label: "Opus 5.5" })} />);
    const line = screen.getByTestId("model-fallback-notice");
    expect(line.getAttribute("role")).toBe("note");
    expect(line.className).toContain("text-muted-foreground");
    expect(line.textContent).toBe("Fable limit reached – continued on Opus 5.5");
  });

  it("raises an alert when every model is limited and the turn stopped", () => {
    render(<ModelFallbackLine item={notice(MODEL_FALLBACK_EXHAUSTED_KIND, { models: [{ label: "Fable" }, { model: "opus" }] })} />);
    const line = screen.getByTestId("model-fallback-notice");
    expect(line.getAttribute("role")).toBe("alert");
    expect(line.className).toContain("text-destructive");
    expect(line.textContent).toBe("Every model this thread can switch to is at its limit (Fable; opus). Stopped.");
  });

  it("keeps a blocked paid fallback a note, not an alert", () => {
    render(<ModelFallbackLine item={notice(PAID_FALLBACK_BLOCKED_KIND, { origin_runner: "seat", target_provider: "api" })} />);
    expect(screen.getByTestId("model-fallback-notice").getAttribute("role")).toBe("note");
  });

  it("falls back to the backend sentence when the fields are missing", () => {
    render(<ModelFallbackLine item={notice(MODEL_FALLBACK_KIND, {}, "Switched model.")} />);
    expect(screen.getByTestId("model-fallback-notice").textContent).toBe("Switched model.");
  });
});

describe("isDevinNotice", () => {
  it("knows every Devin notice kind", () => {
    for (const kind of [
      "devin_cloud_session", "devin_cloud_still_working", "devin_cloud_stop_warning",
      "devin_cloud_end_confirmed", "devin_cloud_account_approvals", "devin_cloud_approval_waiting",
      "devin_mode_fallback", "devin_model_fallback", "devin_conversation_lost",
      "devin_session_restarted", "devin_account_limit",
    ]) expect(isDevinNotice(kind)).toBe(true);
  });

  it("rejects other kinds, including names inherited from Object.prototype", () => {
    expect(isDevinNotice(MODEL_FALLBACK_KIND)).toBe(false);
    expect(isDevinNotice("devin_unknown")).toBe(false);
    expect(isDevinNotice("")).toBe(false);
    expect(isDevinNotice("constructor")).toBe(false);
    expect(isDevinNotice("toString")).toBe(false);
    expect(isDevinNotice("__proto__")).toBe(false);
  });
});

describe("DevinNoticeLine", () => {
  const cloudLink = () => screen.queryByRole("link", { name: "Open Devin Cloud" });

  it("shows the localized sentence and a link to a valid session page", () => {
    render(<DevinNoticeLine item={notice("devin_cloud_session", { cloud_url: "https://app.devin.ai/sessions/abc123" })} />);
    const line = screen.getByTestId("devin-cloud-notice");
    expect(line.getAttribute("role")).toBe("note");
    expect(line.textContent).toContain("This task runs in a Devin Cloud session.");
    const link = cloudLink() as HTMLAnchorElement;
    expect(link.href).toBe("https://app.devin.ai/sessions/abc123");
    expect(link.target).toBe("_blank");
    expect(link.rel).toBe("noopener noreferrer");
  });

  it("accepts an enterprise session host", () => {
    render(<DevinNoticeLine item={notice("devin_cloud_session", { cloud_url: "https://acme.devinenterprise.com/sessions/s-1" })} />);
    expect((cloudLink() as HTMLAnchorElement).href).toBe("https://acme.devinenterprise.com/sessions/s-1");
  });

  it.each([
    ["missing", undefined],
    ["not a string", 42],
    ["malformed", "not a url"],
    ["plain http", "http://app.devin.ai/sessions/abc"],
    ["another host", "https://evil.example/sessions/abc"],
    ["a look-alike host", "https://app.devin.ai.evil.example/sessions/abc"],
    ["the bare enterprise domain", "https://devinenterprise.com/sessions/abc"],
    ["an explicit port", "https://app.devin.ai:8443/sessions/abc"],
    ["credentials", "https://user:pw@app.devin.ai/sessions/abc"],
    ["a query", "https://app.devin.ai/sessions/abc?next=https://evil.example"],
    ["a fragment", "https://app.devin.ai/sessions/abc#x"],
    ["a path outside sessions", "https://app.devin.ai/settings"],
    ["no session id", "https://app.devin.ai/sessions/"],
    ["a script url", "javascript:alert(1)"],
  ])("drops the link when the URL has %s, keeping the notice", (_label, cloudUrl) => {
    render(<DevinNoticeLine item={notice("devin_cloud_session", { cloud_url: cloudUrl })} />);
    expect(screen.getByTestId("devin-cloud-notice").textContent).toBe("This task runs in a Devin Cloud session.");
    expect(cloudLink()).toBeNull();
  });

  it("marks a stop warning as an alert", () => {
    render(<DevinNoticeLine item={notice("devin_cloud_stop_warning")} />);
    const line = screen.getByTestId("devin-cloud-notice");
    expect(line.getAttribute("role")).toBe("alert");
    expect(line.className).toContain("border-warning/40");
  });

  it("adds the backend detail only to an account limit, as an alert", () => {
    render(<DevinNoticeLine item={notice("devin_account_limit", {}, "ACU quota reached.")} />);
    const line = screen.getByTestId("devin-cloud-notice");
    expect(line.getAttribute("role")).toBe("alert");
    expect(line.textContent).toBe("Devin account limit: ACU quota reached.");
  });

  it("leaves an account limit without detail to its label", () => {
    render(<DevinNoticeLine item={notice("devin_account_limit", {}, "")} />);
    expect(screen.getByTestId("devin-cloud-notice").textContent).toBe("Devin account limit:");
  });

  it("never shows the backend text on other Devin notices", () => {
    render(<DevinNoticeLine item={notice("devin_conversation_lost", {}, "English backend text.")} />);
    const line = screen.getByTestId("devin-cloud-notice");
    expect(line.getAttribute("role")).toBe("note");
    expect(line.textContent).toBe("Devin could not continue its earlier conversation. A new one has started.");
  });
});

describe("ContextHandoverLine", () => {
  it("reads the handover between two models", () => {
    render(<ContextHandoverLine item={notice(CONTEXT_HANDOVER_KIND, { from_label: "Fable", to_label: "Opus" })} />);
    const line = screen.getByTestId("context-handover-notice");
    expect(line.getAttribute("role")).toBe("note");
    expect(line.textContent).toContain("Context handed over · Fable → Opus");
  });

  it("falls back to the backend sentence without a target", () => {
    render(<ContextHandoverLine item={notice(CONTEXT_HANDOVER_KIND, {}, "Handed over.")} />);
    expect(screen.getByTestId("context-handover-notice").textContent).toBe("Handed over.");
  });
});

describe("ClearedLine", () => {
  it("says the conversation was cleared", () => {
    render(<ClearedLine />);
    const line = screen.getByTestId("thread-cleared");
    expect(line.getAttribute("role")).toBe("note");
    expect(line.textContent).toBe("Conversation cleared");
  });
});

describe("quietNoticeLine", () => {
  it.each([
    [MODEL_FALLBACK_KIND, "model-fallback-notice"],
    [MODEL_FALLBACK_EXHAUSTED_KIND, "model-fallback-notice"],
    [PAID_FALLBACK_BLOCKED_KIND, "model-fallback-notice"],
    [CONTEXT_HANDOVER_KIND, "context-handover-notice"],
    [THREAD_MOVED_KIND, "thread-moved-notice"],
  ])("renders a %s notice as its one line", (kind, testId) => {
    const line = quietNoticeLine(notice(kind));
    expect(line).not.toBeNull();
    render(<>{line}</>);
    expect(screen.getByTestId(testId)).toBeTruthy();
  });

  it("returns null for any other notice, Devin ones included", () => {
    expect(quietNoticeLine(notice("society_result"))).toBeNull();
    expect(quietNoticeLine(notice("devin_cloud_session"))).toBeNull();
    expect(quietNoticeLine(notice(""))).toBeNull();
  });
});
