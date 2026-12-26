import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { TurnBlock, TurnItem } from "@/components/agentchat/reduce";
import { workspaceFileUrl } from "@/lib/agenticIdeApi";
import { folderViewId } from "@/store/panelWorkspace";
import { ThreadImageFolder } from "./threadPictures";
import { callPictures, ThreadTimeline } from "./ThreadTimeline";

const viewed: TurnBlock = {
  kind: "tool", callId: "c1", name: "Read", input: { file_path: "/repo/shot.png" }, output: "[image]", isError: false,
  durationMs: 100, approval: null, startedMs: 1,
};
const picture: TurnBlock = { kind: "text", id: "media-abc", text: "![image](</api/outputs/s/files/shot.png/download?disposition=inline>)" };
const answer: TurnBlock = { kind: "text", id: "m1", text: "The menu shows three entries." };

function turn(blocks: TurnBlock[]): TurnItem {
  return {
    type: "turn", id: "t1", provider: "claude-api", model: "", effort: "", runner: "", status: "done", blocks,
    startedMs: 1, durationMs: 5000, usage: null, liveUsage: null, costUsd: null, error: null,
  };
}

afterEach(cleanup);

describe("workspace image inspections", () => {
  const read = { ...viewed, image: { mode: "inspect" as const, urls: [] } };
  const thread = (folder: string, blocks: TurnBlock[]) =>
    <ThreadImageFolder.Provider value={folder}>
      <ThreadTimeline items={[{ ...turn(blocks), status: "running" }]} sessionId="s1" bottomInset={0} />
    </ThreadImageFolder.Provider>;

  it.each([
    ["/repo", "/repo/plots/draft #1.png"],
    ["C:\\Repo", "c:\\repo\\plots\\draft #1.png"],
  ])("waits for success and deduplicates absolute and relative reads in %s", (folder, path) => {
    const first = { ...read, input: { path } };
    const again = { ...read, callId: "c2", input: { arguments: { file_path: "./plots/draft #1.png" } } };
    const view = render(thread(folder, [{ ...first, output: null }]));
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.getByTestId("image-activity").textContent).toContain("Inspecting image");
    const src = workspaceFileUrl(folderViewId(folder), "plots/draft #1.png");
    for (const blocks of [[first, { ...again, output: null }], [{ ...first, output: null }, again], [first, again]]) {
      view.rerender(thread(folder, blocks));
      expect(screen.getByRole("img").getAttribute("src")).toBe(src);
      expect(screen.getByTestId("image-activity").querySelector("[role=status]")).toBeNull();
    }
  });

  it("keeps local files out of unscoped threads, failed reads, ordinary text and unrelated calls", () => {
    const view = render(thread("", [read]));
    expect(screen.queryByRole("img")).toBeNull();
    view.rerender(thread("/repo", [
      viewed,
      { ...read, callId: "failed", isError: true },
      { ...read, callId: "invalid", input: { image_paths: [
        "../outside.png", "/repo/../outside.png", "/other/one.png", "https://example.test/a.png",
        "file:///repo/shot.png", "//host/share/a.png", "C:\\other\\shot.png", "report.md", "page.svg",
      ] }, output: "See /repo/shot.png" },
    ]));
    expect(screen.queryByRole("img")).toBeNull();
  });
});

describe("pictures a tool brought back", () => {
  it("belong to the call that brought them, not to the answer", () => {
    const { byCall, moved } = callPictures([viewed, picture, answer]);
    expect(byCall.get("c1")).toEqual([picture.kind === "text" ? picture.text : ""]);
    expect([...moved]).toEqual(["media-abc"]);
  });

  it("leave a picture after the agent's own words where it is", () => {
    expect(callPictures([viewed, answer, { ...picture, id: "media-def" }]).moved.size).toBe(0);
  });

  it("show large under the call's line once the work is in view, never in the answer", () => {
    render(<ThreadTimeline items={[turn([viewed, picture, answer])]} sessionId="s1" bottomInset={0} />);
    expect(screen.getByText("The menu shows three entries.")).toBeTruthy();
    expect(document.querySelector("img")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    // Folded open: the picture stands large under its line, not in the answer.
    expect(screen.getByTestId("thread-line-picture").querySelector("img")?.getAttribute("src")).toContain("/api/outputs/s/files/shot.png");
    // Opened, the line shows its steps; the picture is behind its own row.
    fireEvent.click(screen.getByRole("button", { name: /Viewed an image/i }));
    expect(screen.queryByTestId("thread-line-picture")).toBeNull();
    expect(screen.getByTestId("thread-steps").querySelector("img")?.getAttribute("src")).toContain("/api/outputs/s/files/shot.png");
  });
});

describe("pictures in the agent's own words", () => {
  const shown: TurnBlock = { kind: "text", id: "m2", text: "The chart:\n\n![Build times](</api/outputs/s/files/chart.png/download?disposition=inline>)" };
  const pickedUp: TurnBlock = { ...picture, id: "media-def" };

  it("keep both explicit and picked-up pictures compact in coding threads", () => {
    render(<ThreadTimeline items={[turn([shown, pickedUp])]} sessionId="s1" bottomInset={0} />);
    const media = [...document.querySelectorAll("[data-testid=chat-media]")];
    expect(media).toHaveLength(2);
    for (const entry of media) expect(entry.getAttribute("data-layout")).toBe("compact");
    const [own, found] = media.map((entry) => entry.closest(".prose")?.className ?? "");
    expect(own).toContain("max-h-[200px]");
    expect(found).toContain("max-h-48");
  });

  it("groups consecutive media blocks into one horizontal thumbnail strip", () => {
    const blocks: TurnBlock[] = [
      { kind: "text", id: "m1", text: "Generated assets:" },
      { kind: "text", id: "media-1", text: "![Logo A](</api/outputs/s/files/a.png/download?disposition=inline>)" },
      { kind: "text", id: "media-2", text: "![Logo B](</api/outputs/s/files/b.png/download?disposition=inline>)" },
      { kind: "text", id: "media-3", text: "![Logo C](</api/outputs/s/files/c.png/download?disposition=inline>)" },
    ];
    render(<ThreadTimeline items={[turn(blocks)]} sessionId="s1" bottomInset={0} />);
    const strip = screen.getByTestId("chat-media-strip");
    expect(strip.querySelectorAll("img")).toHaveLength(3);
  });

  it("keeps expanded work-log screenshots compact instead of 440px tall", () => {
    render(<ThreadTimeline items={[turn([viewed, picture, answer])]} sessionId="s1" bottomInset={0} />);
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    const preview = screen.getByTestId("thread-line-picture").querySelector("img");
    expect(preview?.className).toContain("max-h-48");
    expect(preview?.className).not.toContain("max-h-[440px]");
  });
});
