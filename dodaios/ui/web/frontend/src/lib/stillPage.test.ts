import { describe, expect, it } from "vitest";
import { stillPage } from "./stillPage";
import { visualDocument, type FenceLanguage } from "@/components/outputs/RenderedFence";

const AWAY = "https://outside.example/x?said=secret";
const REFRESH = `<meta http-equiv="refresh" content="0;url=${AWAY}">`;

/** What a frame may not do before the reader asked: leave, or connect ahead. */
function expectStill(text: string) {
  // Read as the frame reads it, so spelling and nesting do not matter.
  const doc = new DOMParser().parseFromString(text, "text/html");
  const roots: ParentNode[] = [doc, ...[...doc.querySelectorAll("template")].map((t) => t.content)];
  const metas = roots.flatMap((root) => [...root.querySelectorAll("meta[http-equiv]")]);
  expect(metas.map((meta) => meta.getAttribute("http-equiv")?.toLowerCase())).toEqual(["content-security-policy"]);
  expect(metas[0].parentElement).toBe(doc.head); // A policy in the body does not count.
  for (const root of roots) expect(root.querySelectorAll("link, base[href], noscript, iframe, frame")).toHaveLength(0);
  expect(doc.documentElement.textContent).toContain("kept");
  return doc;
}

const BLOCKS: [string, FenceLanguage, string][] = [
  ["a refresh", "html", `<p>kept</p>${REFRESH}`],
  ["a refresh in odd spelling", "html", `<p>kept</p><META content='0;url=${AWAY}' HTTP-EQUIV = ReFresh>`],
  ["a refresh in a whole page", "html", `<!doctype html><html><head>${REFRESH}</head><body><p>kept</p></body></html>`],
  ["a refresh that breaks out of an svg", "svg", `<svg viewBox="0 0 9 9"><title>kept</title>${REFRESH}</svg>`],
  ["a refresh behind noscript", "html", `<p>kept</p><noscript><p title="</noscript>${REFRESH.replaceAll('"', "'")}"></p></noscript>`],
  ["a refresh in a shadow tree", "html", `<p>kept</p><div><template shadowrootmode="open">${REFRESH}</template></div>`],
  ["a page in the page", "html", `<p>kept</p><iframe srcdoc='<link rel="preconnect" href="${AWAY}">'></iframe>`],
  ["a page of frames", "html", `<html><head><title>kept</title></head><frameset cols="*"><frame src="${AWAY}"></frameset></html>`],
  ["a prerendered page", "html", `<p>kept</p><link rel="prerender" href="${AWAY}">`],
  ["an early connection", "html", `<p>kept</p><link rel="preconnect" href="${AWAY}">`],
];

describe("markup somebody else wrote", () => {
  it.each(BLOCKS)("stays on its own page before Run scripts: %s", (_name, language, code) => {
    expectStill(visualDocument(code, { theme: "light", token: "tok", nonce: "n0nce", language }));
  });

  it("keeps what a visual has besides, and an ordinary one as it was written", () => {
    const options = { theme: "light", token: "tok", nonce: "n0nce" } as const;
    const kept = `<style>p{color:red}</style><p class="a" onclick="x()">kept &amp; shown</p><a href="#x">jump</a>`;
    expect(visualDocument(kept, options)).toContain(kept);
    expect(visualDocument(kept + REFRESH, options)).toContain(kept);
    expect(visualDocument(kept + REFRESH, { ...options, scripts: true })).toContain(REFRESH);
  });

  it("loads nothing in the still view of a file or a report", () => {
    const doc = expectStill(stillPage(`<!DOCTYPE html><p>kept</p><img src="${AWAY}"><link rel="stylesheet" href="${AWAY}">${REFRESH}`));
    expect(doc.compatMode).toBe("CSS1Compat");
    const policy = doc.querySelector("meta[http-equiv]")!;
    expect(policy.compareDocumentPosition(doc.querySelector("img")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(policy.getAttribute("content")).toMatch(/^default-src 'none';/);
    expect(policy.getAttribute("content")).not.toMatch(/https?:|\*/);
  });

  it.each(["", REFRESH])("points every link of the still view at a window the frame may not open: %j", (more) => {
    const doc = expectStill(stillPage(`<base href="${AWAY}" target="_self"><p>kept</p><a href="${AWAY}">x</a>${more}`));
    expect(doc.querySelectorAll("base")).toHaveLength(1);
    expect(doc.head.querySelector("base")!.outerHTML).toBe('<base target="_blank">');
  });

  it.each(["", "<!doctype html>"])("opens no frame of a frameset in the still view: %j", (start) => {
    expectStill(stillPage(`${start}<title>kept</title><frameset><FRAMESET><FRAME SRC=${AWAY}></FRAMESET></frameset>`));
  });

  it.each(["", " \n", "\uFEFF", "\u00A0", "\u000B", "\u2028", "text"])("puts its policy before a page that starts with %j", (start) => {
    const doc = expectStill(stillPage(`${start}<!DOCTYPE html><html><body><p>kept</p><img src="${AWAY}"></body></html>`));
    if (!start.trim()) expect(doc.doctype === null).toBe(/[\u00A0\u000B\u2028]/.test(start));
  });
});
