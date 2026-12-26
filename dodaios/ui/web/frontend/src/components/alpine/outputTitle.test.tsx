import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { AlpineOutput as OutputDialog } from "./AlpineOutput";
import type { AlpineOutput } from "./evidence";
import { isOpaqueDocument, outputTitle } from "./outputTitle";

const encoded = "QUJDaGVsbG8".repeat(13);
const say = (key: string) => key;
const message: AlpineOutput = {
  id: "output", projectId: "project", agentId: "worker", sessionId: "session", turnId: "turn",
  name: encoded.slice(0, 100), kind: "document", path: "reviewer", version: "6",
  atMs: 1000, url: "/session", body: encoded,
};

afterEach(cleanup);

describe("workpiece titles", () => {
  it("uses the type of recorded document when its whole heading is an opaque token", () => {
    expect(outputTitle(message, say)).toBe("alpine.agent_message");
    expect(outputTitle({ ...message, path: "", name: "abcdef0123456789".repeat(4) }, say))
      .toBe("alpine.agent_response");
  });

  it("preserves readable names and actual artifact or check names", () => {
    for (const name of ["A readable summary", "Use the following identifier " + encoded, "QA145"]) {
      expect(outputTitle({ ...message, name }, say)).toBe(name);
    }
    for (const kind of ["change", "check", "image", "page", "model"] as const) {
      expect(outputTitle({ ...message, kind }, say)).toBe(message.name);
    }
  });

  it("keeps a document eligible when the body below an opaque heading is readable", () => {
    expect(isOpaqueDocument(message)).toBe(true);
    expect(isOpaqueDocument({ ...message, body: encoded + "\nThe measured camera drift was 2 cm." })).toBe(false);
  });

  it("opens the complete original evidence beneath the readable dialog heading", () => {
    render(<OutputDialog output={message} say={say} onClose={() => undefined} />);
    expect(screen.getByRole("heading", { name: "alpine.agent_message" })).toBeTruthy();
    expect(screen.getByRole("dialog").querySelector("pre")?.textContent).toBe(encoded);
  });
});
