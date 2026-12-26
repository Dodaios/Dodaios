import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import { JSDOM } from "jsdom";
import { verifiedScript } from "../DeskUI/readDocument.mjs";

const code = 'window.sentinel = "read only";';
const hash = createHash("sha256").update(code).digest("base64");
const policy = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-${hash}'; connect-src 'none'; worker-src 'none'">`;
const script = `<ScRiPt>${code}</ScRiPt>`;

test("parse inline script elements case-insensitively without executing them", () => {
  const page = `<!doctype html><html><head>${policy}</head><body>${script}</body></html>`;
  assert.equal(verifiedScript(page, JSDOM), code);
});

test("reject additional scripts, external references, and a mismatched integrity declaration", () => {
  for (const html of [
    `${policy}${script}<SCRIPT defer>other()</SCRIPT>`,
    `${policy}<script SRC="other.js">${code}</script>`,
    `${policy}<script>${code}other()</script>`,
    `${policy}<!--${script}-->`,
    `${policy.replace("connect-src 'none'", "connect-src *")}${script}`,
  ]) {
    assert.throws(() => verifiedScript(html, JSDOM), assert.AssertionError);
  }
});
