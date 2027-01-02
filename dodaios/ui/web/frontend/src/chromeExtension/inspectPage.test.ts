/** What the extension's page script reads and presses (`dodaios/assets/chrome-extension/page.mjs`). */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
// @ts-expect-error -- the extension ships as plain modules without types
import { inspectPage } from "../../../../../assets/chrome-extension/page.mjs";

const target = () => document.querySelector("#target")!;

beforeEach(() => {
  vi.spyOn(Element.prototype, "getBoundingClientRect")
    .mockReturnValue({ x: 10, y: 10, width: 80, height: 20 } as DOMRect);
  // jsdom has no layout: innerText and elementFromPoint are missing there.
  Object.defineProperty(HTMLElement.prototype, "innerText", {
    configurable: true,
    get(this: HTMLElement) { return this.textContent ?? ""; },
  });
  document.elementFromPoint = () => target();
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(HTMLElement.prototype, "innerText");
  Reflect.deleteProperty(document, "elementFromPoint");
  Reflect.deleteProperty(globalThis, "__jarvisOwnedTab");
  document.body.innerHTML = "";
});

const observe = (url: string, html: string) => {
  vi.stubGlobal("location", new URL(url));
  document.body.innerHTML = html;
  return inspectPage("observe");
};
const shop = (html: string) => observe("https://shop.example/", html);
const aim = (seen: { observation_id: string; url: string }, more = {}) => inspectPage("target", {
  index: 1, observation_id: seen.observation_id, expected_url: seen.url, expected_identity: "", ...more,
});
const says = (text: string) => (element: Element) => { element.textContent = text; };

it.each([
  ["that did not change", "<button id=target>Next</button>", (_element: Element) => {}],
  ["whose counter ran on", '<button id=target aria-label="346 Likes. Like">x</button>',
    (element: Element) => element.setAttribute("aria-label", "1.3K Likes. Like")],
  ["whose hint rotates", '<input id=target placeholder="Try shoes">',
    (element: Element) => element.setAttribute("placeholder", "Try hats")],
  ["whose hint is its text", "<div id=target contenteditable=true>Write here</div>", says("")],
])("accepts the observed control %s", (_name, html, change) => {
  const seen = shop(html);
  change(target());
  expect(aim(seen)).toMatchObject({ x: 50, y: 20 });
});

it("reads what a control says before the pointer is on it, and where it leads until the click", () => {
  const seen = shop('<a id=target href="https://shop.example/1">Shoe</a>');
  target().textContent = "Shoe. Quick view";
  expect(() => aim(seen)).toThrow("Element changed");
  expect(aim(seen, { pointed: true })).toMatchObject({ href: "https://shop.example/1" });
  target().setAttribute("href", "https://bank.example/transfer");
  expect(() => aim(seen, { pointed: true })).toThrow("Element changed");
});

it.each([
  ["a button with another label", "<button id=target>Next page</button>", says("Delete my account")],
  ["a button with another price", "<button id=target>Pay 100 kr</button>", says("Pay 90000 kr")],
  ["a button for another order", "<button id=target>Cancel order 1001</button>", says("Cancel order 1002")],
  ["a button for another account", "<button id=target>Send to 4711</button>", says("Send to 9999")],
  ["a button for more of them", "<button id=target>Delete 5 comments</button>", says("Delete 500 comments")],
  ["a button with a fixed name and other text", "<button id=target aria-label=Kim>Follow</button>", says("Block")],
  ["a submit button with another value", '<input id=target type=submit value="Save draft">',
    (element: Element) => { (element as HTMLInputElement).value = "Publish now"; }],
  ["a form that sends somewhere else", "<form action=/a><button id=target>Send</button></form>",
    (element: Element) => element.closest("form")!.setAttribute("action", "https://bank.example/")],
  ["a field with another label", "<label for=target>Search</label><input id=target>",
    () => { document.querySelector("label")!.textContent = "Public comment"; }],
  ["a link to another address", '<a id=target href="https://shop.example/help">Help</a>',
    (element: Element) => element.setAttribute("href", "https://bank.example/transfer")],
  ["a field that became another field", '<input id=target aria-label="Search">',
    (element: Element) => element.setAttribute("aria-label", "Public comment")],
])("refuses %s", (_name, html, change) => {
  const seen = shop(html);
  change(target());
  expect(() => aim(seen)).toThrow("Element changed");
});

it.each([
  ["a countdown", "Checkout 14:59", "Checkout 14:57", "Checkout 14:56", true],
  ["seconds that run out", "Place bid (133 s left)", "Place bid (131 s left)", "Place bid (130 s left)", true],
  ["a name that ticks", "Pause 0:12 / 4:33", "Pause 0:13 / 4:33", "Pause 0:14 / 4:33", true],
  ["a progress", "Cancel download (43%)", "Cancel download (44%)", "Cancel download (46%)", true],
  ["an audience", "Live now 12,301 viewers", "Live now 12,305 viewers", "Live now 12,299 viewers", true],
  ["another share", "Sell 10%", "Sell 50%", "Sell 100%", false],
  ["another amount", "Pay 100 kr", "Pay 200 kr", "Pay 300 kr", false],
  ["another thing with a clock", "Bid on A 0:12", "Bid on A 0:11", "Bid on B 0:10", false],
])("looks once more at %s, and then takes only what runs on for the same control", (name, first, later, last, same) => {
  const show = (text: string) => name === "a name that ticks"
    ? target().setAttribute("aria-label", text) : says(text)(target());
  shop("<button id=target>x</button>");
  show(first);
  const seen = inspectPage("observe");
  show(later);
  expect(() => aim(seen)).toThrow("Element changed");
  const again = inspectPage("observe");
  show(last);
  if (same) expect(aim(again)).toMatchObject({ x: 50, y: 20 });
  else expect(() => aim(again)).toThrow("Element changed");
});

it("does not report a hidden X account as the visible one", () => {
  observe("https://x.com/home",
    '<div data-testid="SideNav_AccountSwitcher_Button" style="display:none">@me</div><button id=target>Post</button>');
  expect(inspectPage("guard").identity).toBe("");
});

it.each([
  "https://login.live.com/login.srf",
  "https://login.yahoo.com/",
  "https://example.com/users/sign_in",
  "https://example.com/log-in",
  "https://example.com/login.php",
  "https://example.com/app#/login",
])("%s returns no page text", (url) => {
  const page = "<h1>Sign in</h1><p>PRIVATE</p><input type=email name=loginfmt><button>Next</button>";
  expect(observe(url, page)).toEqual({ blocked: true, url: url.replace(/#.*/, "") });
});

it("finds a password field in an open shadow root and in a frame of the same site", () => {
  shop("<p>PRIVATE</p><div id=host></div>");
  document.querySelector("#host")!.attachShadow({ mode: "open" }).innerHTML = "<input type=password>";
  expect(inspectPage("observe").blocked).toBe(true);

  shop("<p>PRIVATE</p><iframe></iframe>");
  const inner = document.querySelector("iframe")!.contentDocument!;
  inner.body.innerHTML = "<input type=password>";
  inner.querySelector("input")!.getBoundingClientRect = () => ({ width: 80, height: 20 }) as DOMRect;
  expect(inspectPage("observe").blocked).toBe(true);
});

it.each([
  "https://example.com/blog/login-tips",
  "https://example.com/design/signs",
  "https://loginova.example/#login",
])("still reads the ordinary page %s", (url) => {
  expect(observe(url, "<p>Public</p>").text).toBe("Public");
});
