import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { prepareGrammar } from "@/components/agentic/editor/syntaxAssets";
import { syntaxColors } from "@/components/agentic/editor/textMate";
import { QuickFileView } from "./QuickFileView";

// The same Oniguruma binary, inlined for jsdom which has no Vite asset server.
vi.mock("shiki/onig.wasm?init", () => import("shiki/wasm"));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  document.documentElement.classList.remove("dark");
});

const props = { hunks: null, label: "Loading" };
const text = [
  "// Welcome a reader",
  "export function greet(name: string) {",
  "  /* A message",
  "     across lines */",
  "  return `Hello ${name}`;",
  "}",
].join("\n");

it("uses the prepared grammar on the first render and follows theme changes", async () => {
  document.documentElement.classList.add("dark");
  const pending = prepareGrammar("typescript");
  expect(prepareGrammar("typescript")).toBe(pending);
  expect(await pending).toBeTruthy();
  render(<QuickFileView {...props} path="greeting.ts" text={text} />);
  const preview = screen.getByTestId("side-file-preview");
  expect(preview.textContent).toBe(text);
  // VS Code Dark+ and Light+ on the same TextMate scopes.
  expect(screen.getByText("export").style.color).toBe("rgb(197, 134, 192)");
  expect(screen.getByText("greet").style.color).toBe("rgb(220, 220, 170)");
  expect(screen.getByText("across lines */").style.color).toBe("rgb(106, 153, 85)");
  expect(screen.getByText("`Hello").style.color).toBe("rgb(206, 145, 120)");
  expect(screen.getByText("${").style.color).toBe("rgb(86, 156, 214)");
  document.documentElement.classList.remove("dark");
  await waitFor(() => expect(screen.getByText("greet").style.color).toBe("rgb(121, 94, 38)"));
  expect(screen.getByText("export").style.color).toBe("rgb(175, 0, 219)");
}, 20_000);

it("cannot reveal plain source or switch back to a superseded file while loading", async () => {
  const view = render(<QuickFileView {...props} path="hello.py" text={'print("late")'} />);
  expect(screen.getByRole("status").textContent).toBe("Loading");
  expect(screen.queryByTestId("side-file-preview")).toBeNull();
  view.rerender(<QuickFileView {...props} path="plain.txt" text="<b>plain</b>" />);
  await prepareGrammar("python");
  expect(screen.getByTestId("side-file-preview").textContent).toBe("<b>plain</b>");
  expect(view.container.querySelector("b")).toBeNull();
  view.rerender(<QuickFileView {...props} path="hello.py" text="def total(): pass" />);
  expect(screen.getByText("total").style.color).toBe("rgb(121, 94, 38)");
}, 20_000);

it("bounds cold preview work independently of file length", async () => {
  document.documentElement.classList.add("dark");
  const grammar = await prepareGrammar("typescript");
  const tokenize = vi.spyOn(grammar!, "tokenizeLine2");
  const huge = "/* start\n" + "more\n".repeat(50_000) + "*/";
  render(<QuickFileView {...props} path="large.ts" text={huge} />);
  expect(screen.getByTestId("side-file-preview").querySelectorAll("[data-n]")).toHaveLength(100);
  expect(tokenize).toHaveBeenCalledTimes(100);
}, 20_000);

it("does not let Markdown's optional fenced languages poison later source opens", async () => {
  expect(await prepareGrammar("markdown")).toBeTruthy();
  expect(await prepareGrammar("css")).toBeTruthy();
  expect(await prepareGrammar("json")).toBeTruthy();
}, 20_000);


it("keeps the Monaco palette aligned when a theme spells black two ways", () => {
  const palette = syntaxColors(false, "#171717", "#ffffff");
  expect(palette).toContain("#0070C1");
  expect(new Set(palette.map((hex) => hex.slice(0, 7))).size).toBe(palette.length);
});
