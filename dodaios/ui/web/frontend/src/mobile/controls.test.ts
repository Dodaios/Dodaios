import { beforeEach, describe, expect, it } from "vitest";

import { renderBrainBody, renderTransfersBody } from "./controls";
import { setLanguage } from "./strings";

describe("mobile opt-in controls renderers", () => {
  beforeEach(() => {
    setLanguage("en");
  });

  it("escapes filenames and shows download only for completed transfers", () => {
    const html = renderTransfersBody(
      [
        {
          id: "t1",
          filename: "<script>alert(1)</script>.txt",
          mime_type: "text/plain",
          total_bytes: 2048,
          received_bytes: 2048,
          chunk_size: 1024,
          sha256: "a".repeat(64),
          state: "complete",
          created_at: 1,
          updated_at: 1,
          completed_at: 1,
        },
        {
          id: "t2",
          filename: "partial.bin",
          mime_type: "application/octet-stream",
          total_bytes: 1000,
          received_bytes: 500,
          chunk_size: 500,
          sha256: "b".repeat(64),
          state: "uploading",
          created_at: 2,
          updated_at: 2,
          completed_at: null,
        },
      ],
      false,
    );
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;alert(1)&lt;/script&gt;.txt");
    expect(html).toContain("/api/mobile/app/transfers/t1/download");
    expect(html).not.toContain("/api/mobile/app/transfers/t2/download");
    expect(html).toContain("50%");
  });

  it("renders brain selector with unconfigured providers disabled", () => {
    const html = renderBrainBody(
      {
        available: true,
        active_provider: "openai",
        active_model: "gpt-5",
        providers: [
          { id: "openai", label: "OpenAI", configured: true, active: true, model: "gpt-5", models: ["gpt-5"] },
          { id: "gemini", label: "Gemini", configured: false, active: false, model: "", models: [] },
        ],
      },
      false,
    );
    expect(html).toContain("openai · gpt-5");
    expect(html).toContain('value="openai" selected');
    expect(html).toContain('value="gemini"  disabled');
  });
});
