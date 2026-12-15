import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { pictureScale, ViewerPicture } from "./ChatThumbnail";

const box = { width: 1200, height: 700 };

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
