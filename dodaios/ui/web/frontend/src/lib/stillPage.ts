/**
 * Markup somebody else wrote, drawn as a still page: it shows what is in it,
 * contacts no address and stays on its own document until the reader asks for
 * more.
 *
 * A Content-Security-Policy stops what a page loads. It does not stop a
 * refresh, or a `<link>` that opens a connection or a whole page early
 * (`preconnect`, `prerender`), so those elements are taken out.
 */

const STILL_PAGE_CSP =
  "default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; " +
  "media-src data: blob:; form-action 'none'; base-uri 'none';";

/**
 * `noscript` and `iframe` hold markup this parser and the frame's read
 * differently, or that is a page of its own; neither shows in such a frame.
 * The browser connects to a `frame`'s host before the policy refuses the page.
 */
const WAYS_OUT = "meta[http-equiv], link, base, noscript, iframe, frame";

function waysOut(root: ParentNode): Element[] {
  const inside = [...root.querySelectorAll("template")].flatMap((template) => waysOut(template.content));
  return [...root.querySelectorAll(WAYS_OUT), ...inside];
}

/**
 * `doc` without the elements that lead out of it; its first `http-equiv` meta is
 * the caller's policy. Read by the browser's own parser, and read
 * again after each removal, so no spelling or nesting hides one.
 */
export function withoutWaysOut(doc: string): string {
  let text = doc;
  for (let round = 0; round < 8; round += 1) {
    const tree = new DOMParser().parseFromString(text, "text/html");
    const policy = tree.querySelector("meta[http-equiv]");
    const found = waysOut(tree).filter((element) => element !== policy);
    if (found.length === 0) return text;
    for (const element of found) element.remove();
    const doctype = tree.doctype ? new XMLSerializer().serializeToString(tree.doctype) : "";
    text = doctype + tree.documentElement.outerHTML;
  }
  return ""; // It never settles: nothing is drawn rather than something unread.
}

/** `html` as a document for a frame that runs no scripts (`sandbox=""`). */
export function stillPage(html: string): string {
  const page = html.replace(/^\uFEFF/, "");
  // HTML's own white space only: any other character in front of the doctype opens
  // the body, and a policy in the body does not count.
  const doctype = /^[\t\n\f\r ]*<!doctype[^>]*>/i.exec(page)?.[0] ?? "";
  const policy = `<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${STILL_PAGE_CSP}">`;
  // Such a frame opens no window, so a clicked link does nothing. Without the `base` the
  // browser would put its own error in place of the page: the frame goes to no web address.
  return withoutWaysOut(doctype + policy + page.slice(doctype.length)).replace(policy, `${policy}<base target="_blank">`);
}
