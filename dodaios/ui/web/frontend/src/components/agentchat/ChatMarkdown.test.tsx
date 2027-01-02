import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ChatLinkCwd } from "./chatPaths";
import { ChatMarkdown, mediaKind, normalizeMediaMarkup, safeMediaUrl } from "./ChatMarkdown";
import { isRemoteMedia, PictureDisplayContext, PictureLayoutContext } from "./MediaPreview";

// The diagram library needs a real layout engine; what it is asked to draw is checked here.
const renderMermaid = vi.hoisted(() => vi.fn());
vi.mock("@/lib/mermaidRender", () => ({ renderMermaid }));

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  renderMermaid.mockReset();
});

async function requestPreview() {
  const button = await screen.findByTestId("visual-preview");
  expect(screen.queryByTestId("inline-html-frame")).toBeNull();
  fireEvent.click(button);
}

describe("chat visual fences", () => {
  it.each(["HTML", "htm", "text/html"])("previews %s instead of leaving source", async language => {
    render(<ChatMarkdown text={`\`\`\`${language}\n<div>Visual card</div>\n\`\`\``} />);
    await requestPreview();
    expect((await screen.findByTestId("inline-html-frame")).getAttribute("srcdoc")).toContain("Visual card");
  });

  it.each(["SVG", "xml", "image/svg+xml", ""])("previews SVG with the %s label", async language => {
    render(<ChatMarkdown text={`\`\`\`${language}\n<svg width="80" height="40"><rect width="80" height="40"/></svg>\n\`\`\``} />);
    await requestPreview();
    const frame = await screen.findByTestId("inline-html-frame");
    // Drawn in the sandboxed frame, and able to scale down to the conversation's width.
    expect(frame.getAttribute("srcdoc")).toContain('<svg viewBox="0 0 80 40" width="80" height="40">');
    expect((await screen.findByTestId("rendered-fence")).getAttribute("data-language")).toBe("svg");
  });

  it.each(["~~~", "````", "```"])("preserves HTML media during streaming in %s fences", async marker => {
    const code = '<div><img src="https://example.test/chart.png"></div>';
    const text = `${marker}html\n${code}\n`;
    expect(normalizeMediaMarkup(text)).toBe(text);
    expect(normalizeMediaMarkup(text + marker)).toBe(text + marker);
    const { rerender } = render(<ChatMarkdown text={text} />);
    // Still being written: its place is held, no half-drawn markup and no code.
    expect(await screen.findByTestId("rendered-fence-pending")).toBeTruthy();
    expect(screen.queryByTestId("inline-html-frame")).toBeNull();
    expect(screen.queryByText(/chart\.png/)).toBeNull();
    rerender(<ChatMarkdown text={text + marker} />);
    await requestPreview();
    expect((await screen.findByTestId("inline-html-frame")).getAttribute("srcdoc")).toContain(code);
    expect(screen.queryByTestId("rendered-fence-pending")).toBeNull();
  });

  it("holds only the block that is still being written", async () => {
    const done = "```svg\n<svg viewBox=\"0 0 4 4\"><title>Done</title></svg>\n```";
    render(<ChatMarkdown text={`${done}\n\nNext:\n\n\`\`\`html\n<div>half`} />);
    expect(await screen.findByTestId("rendered-fence-pending")).toBeTruthy();
    await requestPreview();
    expect((await screen.findAllByTestId("rendered-fence")).map(fence => fence.getAttribute("data-language"))).toEqual(["svg"]);
  });

  it("draws a block the answer never closed once it stands still", async () => {
    vi.useFakeTimers();
    render(<ChatMarkdown text={"```html\n<div>Never closed</div>"} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(screen.queryByTestId("inline-html-frame")).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
    vi.useRealTimers();
    await requestPreview();
    expect((await screen.findByTestId("inline-html-frame")).getAttribute("srcdoc")).toContain("Never closed");
  });

  it("requires another click when the markup changes", async () => {
    const { rerender } = render(<ChatMarkdown text={"```html\n<div>First</div>\n```"} />);
    await requestPreview();
    expect(await screen.findByTestId("inline-html-frame")).toBeTruthy();
    rerender(<ChatMarkdown text={"```html\n<div>Second</div>\n```"} />);
    expect(screen.queryByTestId("inline-html-frame")).toBeNull();
    expect(screen.getByTestId("visual-preview")).toBeTruthy();
  });

  it("draws a mermaid block as a diagram, with its text behind Source", async () => {
    renderMermaid.mockResolvedValue('<svg viewBox="0 0 10 10" id="diagram"><g/></svg>');
    render(<ChatMarkdown text={"```mermaid\nflowchart LR\n  A --> B\n```"} />);
    const frame = await screen.findByTestId("inline-html-frame");
    expect(renderMermaid.mock.calls[0][0]).toBe("flowchart LR\n  A --> B");
    expect(frame.getAttribute("srcdoc")).toContain('id="diagram"');
    // Drawn in the app's own colours, so it sits on the conversation's surface.
    expect(frame.getAttribute("data-look")).toBe("themed");
    const fence = screen.getByTestId("rendered-fence");
    expect(fence.getAttribute("data-language")).toBe("mermaid");
    fireEvent.click(within(fence).getByRole("button", { name: "Source" }));
    expect(within(fence).getByText(/A --> B/)).toBeTruthy();
  });

  it("leaves a mermaid block that is no diagram as the code it is", async () => {
    renderMermaid.mockRejectedValue(new Error("Parse error"));
    render(<ChatMarkdown text={"```mermaid\nnot a diagram\n```"} />);
    expect(await screen.findByText("not a diagram")).toBeTruthy();
    expect(screen.queryByTestId("rendered-fence")).toBeNull();
  });

  it("gives fenced code its language and a copy button", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    render(<ChatMarkdown text={["Here:", "", "```python", "print('hi')", "```"].join("\n")} />);

    expect(screen.getByText("python")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Copy code" }));

    await waitFor(() => expect(writeText).toHaveBeenCalledWith("print('hi')"));
    expect(await screen.findByRole("button", { name: "Code copied" })).toBeTruthy();
  });

  it("keeps JSON results and explicit text as code", () => {
    const { container } = render(<ChatMarkdown text={'```json\n{"ok":true,"artifacts":[]}\n```\n\n```text\n<svg><rect/></svg>\n```'} />);
    expect(container.querySelectorAll("pre")).toHaveLength(2);
    expect(screen.queryByTestId("rendered-fence")).toBeNull();
  });
});

describe("shared chat media", () => {
  it("renders every image and video in a mixed response", () => {
    const { container } = render(<ChatMarkdown text={'![First](/api/media/a.png)\n\n![Second](/api/media/b.webp)\n\n[Clip](/api/media/video.mp4)\n\n[Audio](/api/media/audio.mp3)'} />);
    expect(screen.getAllByRole("img")).toHaveLength(2);
    const video = container.querySelector("video")!;
    expect(video.getAttribute("src")).toBe("/api/media/video.mp4");
    expect(video.hasAttribute("controls")).toBe(true);
    expect(video.hasAttribute("autoplay")).toBe(false);
    expect(video.getAttribute("preload")).toBe("metadata");
    expect(container.querySelector("audio")?.hasAttribute("controls")).toBe(true);
  });

  it.each(["mp4", "webm", "mov", "ogv"])("renders archived %s receipts with video controls", extension => {
    const url = `/api/outputs/run/files/tasks/chat/artifacts/files/clip.${extension}/download?disposition=inline`;
    render(<ChatMarkdown text={`[Clip](<${url}>)`} />);
    expect(screen.getByLabelText("Clip").tagName).toBe("VIDEO");
    expect(screen.getByLabelText("Clip").getAttribute("src")).toBe(url);
  });

  it("honors an extensionless video URL without altering its signed query", () => {
    const url = "/api/media/object?signature=a%2Bb#jarvis-media=video%2Fmp4";
    render(<ChatMarkdown text={`[Video](<${url}>)`} />);
    expect(screen.getByLabelText("Video").getAttribute("src")).toBe(url);
  });

  it("renders a video even when a provider used Markdown image syntax", () => {
    const { container } = render(<ChatMarkdown text="![Movie](/api/media/movie.webm)" />);
    expect(container.querySelector("video")).toBeTruthy();
    expect(container.querySelector("img")).toBeNull();
  });

  it("keeps a download link without duplicating an image preview", () => {
    const base = "/api/outputs/run/files/tasks/chat/artifacts/files/photo.png/download";
    render(<ChatMarkdown text={`![Photo](${base}?disposition=inline)\n\n[Download](${base})`} />);
    expect(screen.getAllByRole("img")).toHaveLength(1);
    expect(screen.getByRole("link", {name:"Download"})).toBeTruthy();
  });

  it("opens images in an accessible viewer with hover and lightbox download icons instead of a bottom text link", () => {
    const url = "/api/outputs/chat-media-1/files/tasks/chat/artifacts/files/shot.png/download?disposition=inline";
    render(<ChatMarkdown text={`![Compact Chat/Grid dropdown card](<${url}>)`} />);
    const media = screen.getByTestId("chat-media");
    expect(media.textContent).not.toContain("Download ·");
    const hoverDownload = screen.getByTestId("chat-media-download");
    expect(hoverDownload.getAttribute("href")).toBe(url);
    expect(hoverDownload.getAttribute("download")).toBe("");
    expect(hoverDownload.getAttribute("aria-label")).toBe("Download · Compact Chat/Grid dropdown card");
    expect(hoverDownload.className).toContain("not-prose");
    expect(hoverDownload.textContent).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "Enlarge Compact Chat/Grid dropdown card" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("img").getAttribute("src")).toBe(url);
    const viewerDownload = within(dialog).getByTestId("chat-media-viewer-download");
    expect(viewerDownload.getAttribute("href")).toBe(url);
    expect(viewerDownload.getAttribute("download")).toBe("");
    expect(viewerDownload.getAttribute("aria-label")).toBe("Download · Compact Chat/Grid dropdown card");
  });

  it("restores the fallback link when a rendered image fails to load and gives data-URL images a clean filename", () => {
    const pixel = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";
    const { rerender } = render(<ChatMarkdown text={`![Chart preview](${pixel})`} />);
    expect(screen.getByTestId("chat-media-download").getAttribute("download")).toBe("media.png");
    rerender(<ChatMarkdown text="![Photo](/api/media/photo.png)" />);
    fireEvent.click(screen.getByRole("button", { name: "Enlarge Photo" }));
    expect(within(screen.getByRole("dialog")).getByTestId("chat-media-viewer-download").getAttribute("href")).toBe("/api/media/photo.png");
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Close" }));
    fireEvent.error(screen.getByRole("img"));
    expect(screen.queryByTestId("chat-media-actions")).toBeNull();
    expect(screen.getByRole("status").textContent).toContain("cannot be loaded or played");
    expect(screen.getByRole("link", { name: /Open file/ }).getAttribute("href")).toBe("/api/media/photo.png");
  });

  it("lists a picture as its download link where the transcript lists files, and still plays a video", () => {
    const base = "/api/outputs/run/files/tasks/chat/artifacts/files/photo.png/download";
    const { container } = render(
      <PictureDisplayContext.Provider value="files">
        <ChatMarkdown text={`![Photo](${base})\n\n[Clip](/api/media/video.mp4)`} />
      </PictureDisplayContext.Provider>,
    );
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByRole("link", { name: /Photo/ }).getAttribute("href")).toBe(base);
    expect(container.querySelector("video")).not.toBeNull();
  });

  it("shows an explicit error and retains access to a failed video", () => {
    render(<ChatMarkdown text="[Clip](/api/media/clip.mp4)" />);
    fireEvent.error(screen.getByLabelText("Clip"));
    expect(screen.getByRole("status").textContent).toContain("cannot be loaded or played");
    expect(screen.getByRole("link", {name:/Open file/}).getAttribute("href")).toBe("/api/media/clip.mp4");
  });

  it("retries a changed source without retaining the previous error", () => {
    const {rerender} = render(<ChatMarkdown text="![Photo](/api/media/old.png)" />);
    fireEvent.error(screen.getByRole("img"));
    rerender(<ChatMarkdown text="![Photo](/api/media/new.png)" />);
    expect(screen.getByRole("img").getAttribute("src")).toBe("/api/media/new.png");
  });

  it("preserves playback when streamed text and another image arrive", () => {
    const text = "[Clip](/api/media/clip.mp4)";
    const {rerender} = render(<ChatMarkdown text={text} />);
    (screen.getByLabelText("Clip") as HTMLVideoElement).currentTime = 1.25;
    rerender(<ChatMarkdown text={text + "\n\nMore text.\n\n![Photo](/api/media/photo.png)"} />);
    expect((screen.getByLabelText("Clip") as HTMLVideoElement).currentTime).toBe(1.25);
  });

  it("retries without changing a signed media URL", () => {
    const url = "/api/media/clip.mp4?signature=abc";
    render(<ChatMarkdown text={`[Clip](${url})`} />);
    fireEvent.error(screen.getByLabelText("Clip"));
    fireEvent.click(screen.getByRole("button", {name:"Retry"}));
    expect(screen.getByLabelText("Clip").getAttribute("src")).toBe(url);
  });

  it("recognizes safe HTML media tags without running their handlers", () => {
    const {container} = render(<ChatMarkdown text={'<video controls><source src="/api/media/clip.mp4" type="video/mp4"></video>\n\n<img src="/api/media/photo.png" onerror="alert(1)" alt="Photo">'} />);
    expect(container.querySelector("video")).toBeTruthy();
    expect(screen.getByRole("img").hasAttribute("onerror")).toBe(false);
    expect(container.querySelector("script")).toBeNull();
  });

  it("loads nothing from a remote address: a picture, a video and a sound are links that open in the browser", () => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({ opened: true }) }));
    vi.stubGlobal("fetch", fetchMock);
    const picture = "https://example.test/a.png?d=c2VjcmV0";
    const { container } = render(<ChatMarkdown text={[
      `![Chart](${picture})`,
      "![Movie](https://example.test/movie.webm)",
      "[Clip](https://example.test/video.mp4)",
      "[Audio](https://example.test/audio.mp3)",
      '<video controls><source src="https://example.test/tag.mp4" type="video/mp4"></video>',
      '<img src="https://example.test/tag.png" alt="Tag">',
    ].join("\n\n")} />);
    // No element that would fetch: the answer was drawn and no host was asked.
    expect(container.querySelector("img, video, audio, source, iframe")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
    const media = screen.getAllByTestId("chat-media");
    expect(media).toHaveLength(6);
    for (const item of media) expect(item.getAttribute("data-remote")).toBe("true");
    // The link says where it leads before the click, and opens it outside the window.
    const link = screen.getByRole("link", { name: /Chart/ });
    expect(link.getAttribute("title")).toBe(picture);
    expect(link.hasAttribute("download")).toBe(false);
    fireEvent.click(link);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith("/api/settings/open-external", expect.objectContaining({
      body: JSON.stringify({ url: picture }),
    }));
    vi.unstubAllGlobals();
  });

  it.each([
    "//example.test/a.png",
    "http://example.test/a.png",
    "HTTPS://EXAMPLE.TEST/a.png",
  ])("treats %s as remote however it is written", url => {
    const { container } = render(<ChatMarkdown text={`![Chart](<${url}>)`} />);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByTestId("chat-media").getAttribute("data-remote")).toBe("true");
  });

  it("tells what the app serves from what another host serves", () => {
    for (const own of ["/api/media/a.png", "/api/outputs/run/files/a.png/download", `${window.location.origin}/api/media/a.png`, "data:image/png;base64,AAAA"]) {
      expect(isRemoteMedia(own), own).toBe(false);
    }
    // A leading slash is not enough: these begin like a path of the app and lead to another host.
    for (const other of ["https://example.test/a.png", "//example.test/a.png", "/\\example.test/a.png", "\\\\example.test\\a.png", "http://localhost.example.test/a.png", "http://[bad"]) {
      expect(isRemoteMedia(other), other).toBe(true);
    }
  });

  it("still draws a picture inside the text itself and one the app serves", () => {
    const pixel = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";
    render(<ChatMarkdown text={`![Inline](${pixel})\n\n![Stored](/api/media/photo.png)`} />);
    expect(screen.getAllByRole("img").map(image => image.getAttribute("src"))).toEqual([pixel, "/api/media/photo.png"]);
  });

  it("lists a remote video as a link where the transcript lists files too", () => {
    const { container } = render(
      <PictureDisplayContext.Provider value="files">
        <ChatMarkdown text={"[Clip](https://example.test/video.mp4)\n\n![Photo](https://example.test/photo.png)"} />
      </PictureDisplayContext.Provider>,
    );
    expect(container.querySelector("img, video")).toBeNull();
    expect(screen.getByRole("link", { name: /Clip/ }).getAttribute("href")).toBe("https://example.test/video.mp4");
    expect(screen.getByRole("link", { name: /Photo/ }).getAttribute("href")).toBe("https://example.test/photo.png");
  });

  it("does not turn HTML code examples into media tags", () => {
    const text = '```text\n<video src="https://example.test/clip.mp4"></video>\n```';
    expect(normalizeMediaMarkup(text)).toBe(text);
  });

  it.each(["javascript:alert(1)", "file:///private/image.png", "C:\\private\\image.png", "data:text/html;base64,PHNjcmlwdD4=", "https://user:password@example.test/image.png"])("rejects unsafe or unarchived media URL %s", url => {
    expect(safeMediaUrl(url)).toBeNull();
    expect(mediaKind(url)).toBeNull();
  });

  it("opens a local file link on this computer instead of navigating", () => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({ opened: true }) }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ChatMarkdown text="[Report](C:/Users/me/Downloads/Report.pdf)" />);
    const link = screen.getByRole("link", { name: "Report" });
    expect(link.getAttribute("href")).toBe("#jarvis-local=" + encodeURIComponent("C:/Users/me/Downloads/Report.pdf"));
    fireEvent.click(link);
    expect(fetchMock).toHaveBeenCalledWith("/api/settings/open-path", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ path: "C:/Users/me/Downloads/Report.pdf" }),
    }));
    vi.unstubAllGlobals();
  });

  it.each([
    ["[notes.md](notes.md)", "notes.md"],
    ["[Report](file:///C:/Users/Administrator/Downloads/Report.pdf)", "C:/Users/Administrator/Downloads/Report.pdf"],
    ["[data.csv](data.csv)", "data.csv"],
  ])("opens %s on this computer", (markdown, path) => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({ opened: true }) }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ChatMarkdown text={markdown} />);
    const event = new MouseEvent("click", { bubbles: true, cancelable: true });
    screen.getByRole("link").dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    expect(fetchMock).toHaveBeenCalledWith("/api/settings/open-path", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ path }),
    }));
    vi.unstubAllGlobals();
  });

  it("draws a picture, video or sound the answer links on this computer", () => {
    const { container } = render(<ChatMarkdown text={[
      "[Clip](clip.mp4)",
      "![Shot](shot.png)",
      "[Tune](song.mp3)",
      "[Vector](logo.svg)",
    ].join("\n\n")} />);
    expect(container.querySelector("video")?.getAttribute("src")).toBe("/api/agent-chat/local-media?path=clip.mp4");
    expect(screen.getByRole("img").getAttribute("src")).toBe("/api/agent-chat/local-media?path=shot.png");
    expect(container.querySelector("audio")?.getAttribute("src")).toBe("/api/agent-chat/local-media?path=song.mp3");
    // SVG can carry script: it stays a link that opens on the computer, not a drawn file.
    const svg = screen.getByRole("link", { name: "Vector" });
    expect(svg.getAttribute("href")).toBe("#jarvis-local=" + encodeURIComponent("logo.svg"));
  });

  it("resolves a relative media link inside the chat's folder", () => {
    const { container } = render(
      <ChatLinkCwd.Provider value="C:/work/project">
        <ChatMarkdown text="[Clip](out/clip.mp4)" />
      </ChatLinkCwd.Provider>,
    );
    expect(container.querySelector("video")?.getAttribute("src")).toBe(
      "/api/agent-chat/local-media?path=out%2Fclip.mp4&cwd=C%3A%2Fwork%2Fproject",
    );
  });

  it("plays a Windows drive video linked with a leading slash", () => {
    const { container } = render(<ChatMarkdown text="[playtest_v2.mp4](</D:/IdeaProjects/project/playtest_v2.mp4>)" />);
    expect(container.querySelector("video")?.getAttribute("src")).toBe(
      "/api/agent-chat/local-media?path=D%3A%2FIdeaProjects%2Fproject%2Fplaytest_v2.mp4",
    );
  });

  it("sends the chat's folder when a relative link opens on this computer", () => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({ opened: true }) }));
    vi.stubGlobal("fetch", fetchMock);
    render(
      <ChatLinkCwd.Provider value="C:/work/project">
        <ChatMarkdown text="[docs](docs/)" />
      </ChatLinkCwd.Provider>,
    );
    fireEvent.click(screen.getByRole("link", { name: "docs" }));
    expect(fetchMock).toHaveBeenCalledWith("/api/settings/open-path", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ path: "docs/", cwd: "C:/work/project" }),
    }));
    vi.unstubAllGlobals();
  });

  it("still opens a web link outside the window", () => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({ opened: true }) }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ChatMarkdown text="[Notes](https://example.test/notes)" />);
    fireEvent.click(screen.getByRole("link", { name: "Notes" }));
    expect(fetchMock).toHaveBeenCalledWith("/api/settings/open-external", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ url: "https://example.test/notes" }),
    }));
    vi.unstubAllGlobals();
  });
});

describe("a page an answer shows", () => {
  const stored = "/api/outputs/chat-media-abc/files/tasks/chat/artifacts/files/media.html/download?disposition=inline";
  const page = "<!doctype html><html><head><title>Inner</title></head><body><h1>Latency</h1><script>go()</script></body></html>";

  it("draws the stored page in the sandboxed frame, not as a picture and not as a page of the app", async () => {
    const fetched = vi.fn(async () => new Response(page));
    vi.stubGlobal("fetch", fetched);
    const { container } = render(<ChatMarkdown text={`Here it is:\n\n![Latency report](<${stored}>)`} />);
    expect(fetched).not.toHaveBeenCalled();
    await requestPreview();
    const frame = await screen.findByTestId("inline-html-frame");
    expect(fetched).toHaveBeenCalledWith(stored);
    expect(frame.getAttribute("srcdoc")).toContain("<h1>Latency</h1>");
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
    expect(frame.getAttribute("data-scripts")).toBe("off");
    expect(frame.hasAttribute("src")).toBe(false);
    expect(container.querySelector("img")).toBeNull();
    // The answer's own words for it are the caption; its scripts wait for a click.
    const fence = screen.getByTestId("rendered-fence");
    expect(within(fence).getByText("Latency report")).toBeTruthy();
    expect(within(fence).getByTestId("inline-html-run-scripts")).toBeTruthy();
    expect(within(fence).getByTestId("page-download").getAttribute("href")).toBe(stored);
    // A figure cannot stand inside a paragraph.
    expect(fence.closest("p")).toBeNull();
  });

  it("keeps a stored SVG closed until requested", async () => {
    const src = stored.replace("media.html", "drawing.svg");
    const { container } = render(<ChatMarkdown text={`![Drawing](<${src}>)`} />);
    expect(container.querySelector("img")).toBeNull();
    await requestPreview();
    expect(container.querySelector("img")).toBeTruthy();
  });

  it("says so when the stored page cannot be read", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("gone", { status: 404 })));
    render(<ChatMarkdown text={`![Report](<${stored}>)`} />);
    await requestPreview();
    expect(await screen.findByRole("status")).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("cannot be loaded"));
    expect(screen.queryByTestId("inline-html-frame")).toBeNull();
  });

  it("lists the page as a file where the transcript lists files", () => {
    const fetched = vi.fn();
    vi.stubGlobal("fetch", fetched);
    render(<PictureDisplayContext.Provider value="files"><ChatMarkdown text={`![Report](<${stored}>)`} /></PictureDisplayContext.Provider>);
    expect(screen.getByRole("link", { name: /Report/ }).getAttribute("href")).toBe(stored);
    expect(fetched).not.toHaveBeenCalled();
  });

  it("draws only what the chat stored itself", () => {
    expect(mediaKind(stored)).toBe("page");
    expect(mediaKind("https://example.test/index.html")).toBeNull();
    expect(mediaKind("/api/outputs/run-1/files/report.html/download")).toBeNull();
    expect(mediaKind("/api/outputs/chat-media-abc/files/tasks/chat/artifacts/files/media.png/download")).toBe("image");
  });
});

describe("pages named in an answer", () => {
  it("draws a page link as the page's name and opens it in the node window", async () => {
    const { useNodePeek } = await import("@/store/nodePeek");
    const page = "run-1::tasks/report/artifacts/files/plan.html";
    render(<ChatMarkdown text={`I made [Business plan v1](artifact:${page}) and [a site](https://example.test/x).`} />);
    const link = screen.getByTestId("page-link");
    expect(link.textContent).toBe("Business plan v1");
    // The other link stays a web link.
    const web = screen.getByTestId("web-link");
    expect(web.textContent).toBe("a site");
    expect(web.getAttribute("href")).toBe("https://example.test/x");
    fireEvent.click(link);
    expect(useNodePeek.getState().peek).toMatchObject({ ref: page, title: "Business plan v1" });
    useNodePeek.setState({ peek: null, touched: {} });
  });
});

describe("web links in an answer", () => {
  it("draws a named link as the site's logo and its words", () => {
    render(<ChatMarkdown text="See the [Dodaios repo](https://github.com/Dodaios/Dodaios)." />);
    const link = screen.getByTestId("web-link");
    expect(link.getAttribute("href")).toBe("https://github.com/Dodaios/Dodaios");
    expect(link.textContent).toBe("Dodaios repo");
    expect(within(link).getByTestId("web-link-icon").getAttribute("src")).toBe("/api/link-icon?host=github.com");
  });

  it("shortens a bare address to a few words", () => {
    render(<ChatMarkdown text="Thread: https://www.reddit.com/r/LocalLLaMA/comments/1oxk2z/local_first_open_source_alternative/" />);
    const link = screen.getByTestId("web-link");
    expect(link.textContent).toBe("Local first open source alternative");
    expect(link.getAttribute("data-host")).toBe("reddit.com");
    expect(screen.queryByText(/reddit\.com\/r\//)).toBeNull();
  });

  it("names a post on X in the reader's language", () => {
    render(<ChatMarkdown text="https://x.com/ai_hakase_/status/1988" />);
    expect(screen.getByTestId("web-link").textContent).toMatch(/@ai_hakase_/);
  });

  it("shows the site and the full address when the pointer rests on a link, and opens it from there", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({ opened: true }) }));
    vi.stubGlobal("fetch", fetchMock);
    const url = "https://www.reddit.com/r/LocalLLaMA/comments/1oxk2z/local_first/";
    render(<ChatMarkdown text={`[Local-first thread](${url})`} />);
    fireEvent.mouseEnter(screen.getByTestId("web-link").parentElement!);
    const card = await screen.findByTestId("web-link-card");
    expect(card.textContent).toContain("Reddit");
    expect(within(card).getByTestId("web-link-address").textContent).toBe("www.reddit.com/r/LocalLLaMA/comments/1oxk2z/local_first");
    fireEvent.click(card);
    expect(fetchMock).toHaveBeenCalledWith("/api/settings/open-external", expect.objectContaining({
      body: JSON.stringify({ url }),
    }));
    vi.unstubAllGlobals();
  });

  it("draws a globe when a named site's logo does not load", async () => {
    const { resetLinkIconsForTests } = await import("./WebLink");
    resetLinkIconsForTests();
    render(<ChatMarkdown text="[Repo](https://github.com/Dodaios/Dodaios)" />);
    fireEvent.error(screen.getByTestId("web-link-icon"));
    expect(screen.getByTestId("web-link-globe")).toBeTruthy();
    expect(screen.queryByTestId("web-link-icon")).toBeNull();
    resetLinkIconsForTests();
  });

  it.each([
    "https://nologo.example/",
    "http://localhost:3000/dashboard",
    "https://127.0.0.1:8080/health",
    "https://service.internal/status",
    "https://printer.local/",
  ])("draws a globe and asks for no logo for non-public %s", async url => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({ opened: true }) }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ChatMarkdown text={`[Somewhere](${url})`} />);
    const link = screen.getByTestId("web-link");
    expect(within(link).getByTestId("web-link-globe")).toBeTruthy();
    // The card on the pointer names the address and asks for no logo either.
    fireEvent.mouseEnter(link.parentElement!);
    const card = await screen.findByTestId("web-link-card");
    expect(within(card).getByTestId("web-link-globe")).toBeTruthy();
    expect(document.querySelector("img")).toBeNull();
    expect(screen.queryByTestId("web-link-icon")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it.each([
    ["https://docs.python.org/3/library/re.html", "/api/link-icon?host=python.org"],
    ["https://forums.unrealengine.com/t/1", "/api/link-icon?host=unrealengine.com"],
    ["https://c2vjcmv0lxrva2vu.collect.example.net/x", "/api/link-icon?host=example.net"],
    ["https://en.wikipedia.org/wiki/Alan_Turing", "/api/link-icon?host=wikipedia.org"],
  ])("loads the apex domain icon for %s without sending sub-domains", (url, expectedSrc) => {
    render(<ChatMarkdown text={`[Page](${url})`} />);
    expect(screen.getByTestId("web-link-icon").getAttribute("src")).toBe(expectedSrc);
  });

  it("keeps bold words inside a link", () => {
    render(<ChatMarkdown text="[**Release notes**](https://example.com/v5)" />);
    expect(screen.getByTestId("web-link").textContent).toBe("Release notes");
  });
});

describe("compact media strips and inline image links", () => {
  it("keeps archived image links inline inside prose and opens the lightbox on click", () => {
    const png = "/api/outputs/chat-media-1/files/tasks/chat/artifacts/files/media.png/download?disposition=inline";
    const svg = "/api/outputs/chat-media-2/files/tasks/chat/artifacts/files/media.svg/download?disposition=inline";
    const { container } = render(
      <PictureLayoutContext.Provider value="compact">
        <ChatMarkdown text={`Copied from ([dodaios-logo.png](<${png}>)) and vector ([dodaios-logo.svg](<${svg}>)).`} />
      </PictureLayoutContext.Provider>,
    );
    // Plain links never inject block images into the sentence.
    expect(container.querySelector("img")).toBeNull();
    const links = screen.getAllByTestId("chat-inline-image-link");
    expect(links.map((el) => el.textContent)).toEqual(["dodaios-logo.png", "dodaios-logo.svg"]);
    expect(links[0].closest("p")).not.toBeNull();
    // Clicking the inline link opens the full-size lightbox.
    fireEvent.click(links[0]);
    const dialog = screen.getByTestId("chat-media-viewer");
    expect(within(dialog).getByRole("img").getAttribute("src")).toBe(png);
  });

  it("groups consecutive images into one compact thumbnail strip with +N overflow and gallery lightbox", () => {
    const imgs = [1, 2, 3, 4, 5, 6, 7, 8].map((n) => `![Asset ${n}](/api/media/asset-${n}.png)`).join("\n\n");
    render(
      <PictureLayoutContext.Provider value="compact">
        <ChatMarkdown text={imgs} />
      </PictureLayoutContext.Provider>,
    );
    const strip = screen.getByTestId("chat-media-strip");
    // Unmeasured container falls back to 6 visible tiles plus a +2 overflow tile.
    expect(strip.querySelectorAll("img")).toHaveLength(6);
    const more = screen.getByTestId("chat-media-strip-more");
    expect(more.textContent).toBe("+2");

    // Clicking +2 jumps straight to image 7 of 8 in the gallery lightbox.
    fireEvent.click(more);
    const viewer = screen.getByTestId("chat-media-viewer");
    expect(within(viewer).getByTestId("chat-media-gallery-count").textContent).toBe("7 of 8");
    expect(within(viewer).getByAltText("Asset 7").getAttribute("src")).toBe("/api/media/asset-7.png");

    // Keyboard and button navigation move between images cleanly.
    fireEvent.click(within(viewer).getByRole("button", { name: "Next image" }));
    expect(within(viewer).getByTestId("chat-media-gallery-count").textContent).toBe("8 of 8");
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(within(viewer).getByTestId("chat-media-gallery-count").textContent).toBe("7 of 8");
  });

  it("renders a single compact image bounded at 200px without a permanent bottom download text row", () => {
    const url = "/api/outputs/chat-media-9/files/tasks/chat/artifacts/files/media.png/download?disposition=inline";
    render(
      <PictureLayoutContext.Provider value="compact">
        <ChatMarkdown text={`![Logo](<${url}>)`} />
      </PictureLayoutContext.Provider>,
    );
    const media = screen.getByTestId("chat-media");
    expect(media.getAttribute("data-layout")).toBe("compact");
    expect(media.className.split(/\s+/)).toContain("block");
    expect(media.className.split(/\s+/)).not.toContain("inline-block");
    const img = screen.getByRole("img", { name: "Logo" });
    expect(img.className).toContain("max-h-[200px]");
    expect(media.textContent).not.toContain("Download · Logo");
    // The download action remains accessible via the hover overlay icon.
    expect(screen.getByRole("link", { name: "Download · Logo" }).getAttribute("href")).toBe(url);
  });

  it("navigates across separate images in the same answer from the lightbox", () => {
    render(
      <PictureLayoutContext.Provider value="compact">
        <ChatMarkdown text={"First:\n\n![One](/api/media/1.png)\n\nSecond:\n\n![Two](/api/media/2.png)"} />
      </PictureLayoutContext.Provider>,
    );
    expect(screen.queryByTestId("chat-media-strip")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Enlarge One" }));
    const viewer = screen.getByTestId("chat-media-viewer");
    expect(within(viewer).getByTestId("chat-media-gallery-count").textContent).toBe("1 of 2");
    fireEvent.click(within(viewer).getByRole("button", { name: "Next image" }));
    expect(within(viewer).getByTestId("chat-media-gallery-count").textContent).toBe("2 of 2");
    expect(within(viewer).getByAltText("Two").getAttribute("src")).toBe("/api/media/2.png");
  });
});

describe("a web link's logo and first word", () => {
  it("stay on one line together", () => {
    render(<ChatMarkdown text="[Local-first open source alternative](https://www.reddit.com/r/LocalLLaMA/)" />);
    const link = screen.getByTestId("web-link");
    const kept = link.querySelector(".whitespace-nowrap");
    expect(kept?.textContent).toBe("Local-first");
    expect(within(kept as HTMLElement).getByTestId("web-link-icon")).toBeTruthy();
    expect(link.textContent).toBe("Local-first open source alternative");
  });
});

describe("windows paths written with backslashes", () => {
  const media = (container: HTMLElement) => container.querySelector("img")?.getAttribute("src");

  it("draws a picture whose path uses backslashes, even before punctuation", () => {
    const { container } = render(<ChatMarkdown text={"![A](C:\\Users\\me\\repo-wt\\docs\\shot.png)\n\n![B](C:\\Users\\me\\.jarvis\\_evidence\\-run\\shot.png)\n\n![C](<C:\\Users\\My Docs\\.jarvis\\shot.png>)"} />);
    const sources = Array.from(container.querySelectorAll("img"), img => img.getAttribute("src"));
    expect(sources).toEqual([
      "/api/agent-chat/local-media?path=C%3A%2FUsers%2Fme%2Frepo-wt%2Fdocs%2Fshot.png",
      "/api/agent-chat/local-media?path=C%3A%2FUsers%2Fme%2F.jarvis%2F_evidence%2F-run%2Fshot.png",
      "/api/agent-chat/local-media?path=C%3A%2FUsers%2FMy+Docs%2F.jarvis%2Fshot.png",
    ]);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("opens a linked document whose path uses backslashes", () => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({ opened: true }) }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ChatMarkdown text={"[Report](C:\\Users\\me\\Downloads\\Report.pdf)"} />);
    fireEvent.click(screen.getByRole("link", { name: "Report" }));
    expect(fetchMock).toHaveBeenCalledWith("/api/settings/open-path", expect.objectContaining({
      body: JSON.stringify({ path: "C:/Users/me/Downloads/Report.pdf" }),
    }));
  });

  it("leaves code, shares and escaped parentheses as written", () => {
    for (const text of [
      "`![x](C:\\Users\\me\\shot.png)`",
      "```\n![x](C:\\Users\\me\\shot.png)\n```",
      "![x](\\\\server\\share\\shot.png)",
      "![x](docs/img\\(1\\).png)",
    ]) expect(normalizeMediaMarkup(text)).toBe(text);
    expect(normalizeMediaMarkup("![x](C:\\Users\\me\\shot.png)")).toBe("![x](C:/Users/me/shot.png)");
    expect(media(render(<ChatMarkdown text={"![x](\\\\server\\share\\shot.png)"} />).container) ?? "").not.toContain("local-media");
  });
});
