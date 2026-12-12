import * as Dialog from "@radix-ui/react-dialog";
import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { SentFiles } from "@/components/agentic/threads/ThreadSentFiles";
import { localMediaUrl, MediaViewerContent } from "./MediaPreview";

it("keeps local pictures and rejects remote or non-media items in a gallery", () => {
  const local = { src: "/api/media/first.png", label: "First" };
  render(
    <Dialog.Root open>
      <MediaViewerContent
        src={local.src}
        label={local.label}
        items={[
          local,
          { src: "https://example.test/other.png", label: "Remote" },
          { src: "data:text/plain,not-an-image", label: "Text" },
          { src: "/api/media/last.png", label: "Last" },
        ]}
      />
    </Dialog.Root>,
  );
  expect(screen.getByAltText("First").getAttribute("src")).toBe(local.src);
  expect(screen.getByRole("button", { name: "Last" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Remote" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Text" })).toBeNull();
});

it("maps a cached preview to its original position after filtering the gallery", () => {
  render(
    <Dialog.Root open>
      <MediaViewerContent
        src="blob:cached"
        label="Second"
        items={[
          { src: "/api/media/first.png", label: "First" },
          { src: "//example.test/remote.png", label: "Remote" },
          { src: "/api/media/second.png", label: "Second" },
        ]}
        initialIndex={2}
      />
    </Dialog.Root>,
  );
  expect(screen.getByAltText("Second").getAttribute("src")).toBe("/api/media/second.png");
});

it("does not fetch an external attachment when drawing sent thumbnails", () => {
  const { container } = render(<SentFiles files={[
    { kind: "image", name: "local.png", describedBy: "vision", url: "/api/media/local.png" },
    { kind: "image", name: "external.png", describedBy: "vision", url: "https://example.test/a.png" },
  ]} />);
  expect(Array.from(container.querySelectorAll("img"), img => img.getAttribute("src")))
    .toEqual(["/api/media/local.png"]);
});

it("serializes local media paths without turning a path into another origin", () => {
  expect(localMediaUrl("/assets/../media/a b.png?x=1#preview")).toBe("/media/a%20b.png?x=1#preview");
  expect(localMediaUrl("/assets/..//other.example/picture.png")).toBeNull();
  expect(localMediaUrl("blob:https://example.invalid/anything")).toBeNull();
  expect(localMediaUrl("data:image/png;base64,QQ==")).toBe("data:image/png;base64,QQ==");
});
