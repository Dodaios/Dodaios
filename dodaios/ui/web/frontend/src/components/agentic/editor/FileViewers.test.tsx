/** The rendered view of a workspace file and of a report on a pull request: a still page. */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RenderedPreview } from "@/components/agentic/editor/FileViewers";
import { PullRequestArtifacts } from "@/components/agentic/sidePanel/pullRequest/PullRequestArtifacts";
import type { Detail } from "@/views/codeReview/api";

const AWAY = "https://outside.example/";
const HTML = `<p>kept</p><img src="${AWAY}i"><iframe src="${AWAY}f"></iframe><link rel="stylesheet" href="${AWAY}c">`
  + `<link rel="prerender" href="${AWAY}p"><meta http-equiv="refresh" content="0;url=${AWAY}r">`;

vi.mock("@/components/agentic/editor/editorModels", async (original) => ({
  ...(await original<object>()),
  modelOf: () => ({ getValue: () => HTML, onDidChangeContent: () => ({ dispose() {} }) }),
}));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

/** The policy stands before anything the author wrote and lets no remote address load. */
function expectNoRemoteAddress(frame: HTMLIFrameElement) {
  expect(frame.getAttribute("sandbox")).toBe("");
  const doc = new DOMParser().parseFromString(frame.srcdoc, "text/html");
  const policies = [...doc.querySelectorAll('meta[http-equiv="Content-Security-Policy" i]')];
  expect(policies.length).toBeGreaterThan(0);
  const policy = policies[0].getAttribute("content") ?? "";
  expect(policies[0].compareDocumentPosition(doc.querySelector("img, iframe, p")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(policy).toContain("default-src 'none'");
  expect(policy).not.toMatch(/https?:|\*/);
  // A policy does not stop these.
  expect(doc.querySelectorAll('link[rel~="prerender" i], link[rel~="preconnect" i], meta[http-equiv="refresh" i], base[href]')).toHaveLength(0);
  expect(doc.body.textContent).toContain("kept");
}

describe("HTML somebody else wrote", () => {
  it("loads no address in the rendered view of a workspace file", () => {
    render(<RenderedPreview kind="html" fileKey="k" workspaceId="w" path="a.html" />);
    expectNoRemoteAddress(screen.getByTestId<HTMLIFrameElement>("code-editor-rendered"));
  });

  it("loads no address in the preview of a pull request's report", async () => {
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ more: false, rows: [
      { number: 1, name: "report", type: "embedded_html", author: "x", updatedAt: null, markdown: null, html: HTML },
    ] }), { headers: { "Content-Type": "application/json" } }));
    render(<QueryClientProvider client={new QueryClient()}>
      <PullRequestArtifacts pr={{ repo: "o/r", number: 5, headRefOid: "abcdef1234" } as Detail} />
    </QueryClientProvider>);
    fireEvent.click(await screen.findByTestId("pr-artifact-mode-preview"));
    expectNoRemoteAddress(screen.getByTitle<HTMLIFrameElement>("report"));
  });
});
