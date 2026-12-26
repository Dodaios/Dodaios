/** Parse the local workstation document without fetching resources or running scripts. */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";

export function verifiedScript(source, JSDOM) {
  const document = JSDOM.fragment(source);
  const scripts = document.querySelectorAll("script");
  assert.equal(scripts.length, 1, "Expected a single workstation script");
  assert.equal(scripts[0].hasAttribute("src"), false, "External script in workstation");
  const code = scripts[0].textContent;
  assert.ok(code.trim().length > 0);
  const hash = createHash("sha256").update(code).digest("base64");
  const policy = document.querySelector('meta[http-equiv="Content-Security-Policy" i]');
  const directives = policy?.content.split(";").map((value) => value.trim());
  assert.ok(directives?.includes("script-src 'sha256-" + hash + "'"));
  assert.ok(directives.includes("connect-src 'none'"));
  assert.ok(directives.includes("worker-src 'none'"));
  return code;
}
