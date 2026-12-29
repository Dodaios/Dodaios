import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import {
  ChatThumbnail,
  pictureScale,
  prefetchViewerImage,
  resetImageCaches,
  ViewerPicture,
} from "./ChatThumbnail";
import { bindSentPreview, clearSentPreviews, rememberSentPreviews } from "./sentPreviews";

const box = { width: 1200, height: 700 };
const ARCHIVE_URL =
  "/api/outputs/chat-media-0123456789abcdef01234567/files/tasks/chat/artifacts/files/media.png/download?disposition=inline";

afterEach(() => {
  resetImageCaches();
  clearSentPreviews();
  vi.restoreAllMocks();
});

it("fits an ordinary picture whole and zooms it to its own pixels on click", () => {
  const scale = pictureScale({ width: 2400, height: 1500 }, box);
  expect(scale.startZoomed).toBe(false);
  expect(scale.fit).toBeCloseTo(0.4667, 3);
  expect(scale.zoom).toBe(1);
});

it("opens a long picture at the full free width instead of a thin strip", () => {
  const scale = pictureScale({ width: 900, height: 4000 }, box);
  expect(scale.startZoomed).toBe(true);
  expect(scale.zoom).toBe(1);
  expect(scale.fit).toBeCloseTo(0.175, 3);
});

it("opens a very wide picture at the full free height", () => {
  const scale = pictureScale({ width: 6000, height: 900 }, box);
  expect(scale.startZoomed).toBe(true);
  expect(scale.zoom).toBeCloseTo(700 / 900, 3);
});

it("never draws a small picture larger than its own pixels", () => {
  const scale = pictureScale({ width: 300, height: 200 }, box);
  expect(scale.fit).toBe(1);
  expect(scale.zoom).toBe(1);
  expect(scale.startZoomed).toBe(false);
});

it("lets a click switch a long picture between readable and whole", () => {
  window.innerWidth = 1000;
  window.innerHeight = 1000;
  render(<ViewerPicture src="/api/media/long.png" alt="Long" className="" area={{ width: 0.8, height: 0.7 }} />);
  const picture = screen.getByAltText("Long") as HTMLImageElement;
  Object.defineProperty(picture, "naturalWidth", { value: 600 });
  Object.defineProperty(picture, "naturalHeight", { value: 3000 });
  fireEvent.load(picture);
  expect(picture.style.width).toBe("600px");
  const toggle = screen.getByRole("button", { name: "Show the whole picture" });
  fireEvent.click(toggle);
  expect(picture.style.height).toBe("700px");
  expect(picture.style.width).toBe("140px");
  expect(screen.getByRole("button", { name: "Zoom in to read" })).toBeTruthy();
});

it("reuses an in-memory sent blob preview immediately in both ChatThumbnail and ViewerPicture and falls back on error", () => {
  window.innerWidth = 1200;
  window.innerHeight = 800;
  const attachment = {
    name: "shot.png",
    kind: "image" as const,
    reference: ".jarvis/drops/shot.png",
    detail: "",
    described_by: "none" as const,
    note: "",
  };
  rememberSentPreviews([attachment], { [attachment.reference]: "blob:http://localhost/shot-1" });
  bindSentPreview(ARCHIVE_URL, "blob:http://localhost/shot-1");

  const { unmount } = render(<ChatThumbnail src={ARCHIVE_URL} alt="Thumb" />);
  const thumb = screen.getByAltText("Thumb") as HTMLImageElement;
  expect(thumb.getAttribute("src")).toBe("blob:http://localhost/shot-1");
  expect(thumb.getAttribute("loading")).toBe("eager");
  Object.defineProperty(thumb, "naturalWidth", { value: 1600 });
  Object.defineProperty(thumb, "naturalHeight", { value: 900 });
  fireEvent.load(thumb);
  unmount();

  render(<ViewerPicture src={ARCHIVE_URL} alt="Full" className="" area={{ width: 0.8, height: 0.75 }} />);
  const picture = screen.getByAltText("Full") as HTMLImageElement;
  expect(picture.getAttribute("src")).toBe("blob:http://localhost/shot-1");
  // Dimensions remembered from the blob load paint at exact final size on frame 0.
  expect(picture.style.width).toBe("960px");
  expect(picture.style.height).toBe("540px");

  // If the blob URL was revoked, ViewerPicture falls back to the archive URL cleanly.
  fireEvent.error(picture);
  expect(picture.getAttribute("src")).toBe(ARCHIVE_URL);
});

it("scales a painted archive thumbnail to fill the viewer stage until the original loads", () => {
  window.innerWidth = 1200;
  window.innerHeight = 800;
  const { unmount } = render(<ChatThumbnail src={ARCHIVE_URL} alt="Thumb" />);
  const thumb = screen.getByAltText("Thumb") as HTMLImageElement;
  expect(thumb.getAttribute("src")).toBe(`${ARCHIVE_URL}&preview=chat`);
  Object.defineProperty(thumb, "naturalWidth", { value: 512 });
  Object.defineProperty(thumb, "naturalHeight", { value: 288 });
  fireEvent.load(thumb);
  unmount();

  render(<ViewerPicture src={ARCHIVE_URL} alt="Full" className="" area={{ width: 0.8, height: 0.75 }} />);
  const imgs = document.querySelectorAll("img");
  expect(imgs.length).toBe(2);
  const tile = imgs[1] as HTMLImageElement;
  expect(tile.getAttribute("src")).toBe(`${ARCHIVE_URL}&preview=chat`);
  expect(tile.style.width).toBe("960px");
  expect(tile.style.height).toBe("540px");
});

it("reserves a non-collapsed placeholder stage on cold loads instead of shrinking to 0x0", () => {
  window.innerWidth = 1200;
  window.innerHeight = 800;
  render(<ViewerPicture src="/api/media/cold.png" alt="Cold" className="" area={{ width: 0.8, height: 0.75 }} />);
  const stage = screen.getByTestId("chat-media-viewer-stage");
  const button = stage.querySelector("button") as HTMLButtonElement;
  expect(button.style.width).toBe("560px");
  expect(button.style.height).toBe("360px");

  const picture = screen.getByAltText("Cold") as HTMLImageElement;
  expect(picture.getAttribute("loading")).toBe("eager");
  Object.defineProperty(picture, "naturalWidth", { value: 800 });
  Object.defineProperty(picture, "naturalHeight", { value: 500 });
  fireEvent.load(picture);
  expect(button.style.width).toBe("");
  expect(picture.style.width).toBe("800px");
});

it("deduplicates prefetchViewerImage calls and skips in-memory blob URLs", () => {
  const created: Array<{ src: string; onload: (() => void) | null }> = [];
  class FakeImage {
    src = "";
    decoding = "";
    naturalWidth = 1000;
    naturalHeight = 500;
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    constructor() {
      created.push(this);
    }
  }
  vi.stubGlobal("Image", FakeImage);

  prefetchViewerImage("blob:http://localhost/local");
  prefetchViewerImage("data:image/png;base64,AAAA");
  expect(created.length).toBe(0);

  prefetchViewerImage(ARCHIVE_URL);
  prefetchViewerImage(ARCHIVE_URL);
  expect(created.length).toBe(1);
  expect(created[0].src).toBe(ARCHIVE_URL);
});
