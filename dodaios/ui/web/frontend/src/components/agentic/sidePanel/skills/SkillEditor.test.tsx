import type { ComponentProps } from "react";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { SkillEditor } from "@/components/agentic/sidePanel/skills/SkillEditor";

afterEach(cleanup);

it("shows a remote picture in a saved skill as a link and loads nothing", () => {
  const content = "![pic](https://outside.example/a.png)\n\n![two](//outside.example/b.png)\n\n![three][r]\n\n[r]: https://outside.example/c.png";
  const seed = { skill: { id: "s", title: "S", content, description: "", hue: "blue", icon: "auto" } };
  render(<SkillEditor seed={seed as ComponentProps<typeof SkillEditor>["seed"]} onClose={() => {}} onSave={async () => {}} targetPane={null} />);

  const preview = within(screen.getByTestId("skill-editor-preview"));
  const loaded = [...screen.getByTestId("skill-editor-preview").querySelectorAll("img")].map((img) => img.src);
  expect(loaded.filter((src) => src.includes("outside.example"))).toEqual([]);
  expect(preview.getByText(/pic/)).toBeTruthy();
});
