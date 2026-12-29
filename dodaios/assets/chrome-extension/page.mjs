// Fixed functions evaluated in a fresh isolated world of the one owned tab.
// Arguments are JSON data. No model-provided expression or selector is evaluated.
export function inspectPage(mode, input = {}) {
  if (mode === "clear") {
    document.getElementById("jarvis-browser-pointer")?.remove();
    return {};
  }
  const visible = (element) => {
    const rect = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    return rect.width > 0 && rect.height > 0 && style.visibility !== "hidden" && style.display !== "none";
  };
  const sensitive = (element) => /password|one.?time.?code|cc-number|cc-csc|otp|secret|token|verification.?code|security.?code/i.test(
    `${element.type || ""} ${element.autocomplete || ""} ${element.name || ""} ${element.id || ""}`,
  );
  // Also in open shadow roots and frames of the same site; Chrome shows a script no others.
  const asksForSecret = (root) => [...root.querySelectorAll("input")].some((element) => sensitive(element) && visible(element))
    || [...root.querySelectorAll("*")].some((element) => (element.shadowRoot && asksForSecret(element.shadowRoot))
      || (element.tagName === "IFRAME" && visible(element) && element.contentDocument && asksForSecret(element.contentDocument)));
  // Best effort: only manual control guarantees that a sign-in is not read (docs/browser-profiles.md).
  const login = [location.pathname, location.hash].some((path) =>
      /\/(log[-_]?[io]n|sign[-_]?[io]n|oauth|authorize|password|2fa|mfa|two[-_]factor|challenge)(\.[a-z]{2,5})?(\/|$|\?)/i.test(path))
    || /^(login|log-in|logon|signin|sign-in|auth|sso)\.|accounts\.(google|microsoft)\./i.test(location.hostname)
    || asksForSecret(document);
  const state = globalThis.__jarvisOwnedTab ||= {elements: [], observation: ""};
  if (login) {
    state.elements = [];
    state.observation = "";
    return {blocked: true, url: location.origin + location.pathname};
  }
  const redact = (value) => String(value || "").replace(/(?:sk-|ghp_|xox[baprs]-)[A-Za-z0-9_-]{12,}/g, "[redacted]")
    .replace(/\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b/g, "[redacted]");
  // Names a control and reads what stands around it like society/browser/commit_target.py does
  // in the managed browser: the approval card and its rules are the same for both.
  const squash = (value) => String(value || "").replace(/\s+/g, " ").trim();
  const labelOf = (element) => {
    const attribute = (name) => element.getAttribute(name);
    const named = (attribute("aria-labelledby") || "").split(/\s+/)
      .map((id) => (id && document.getElementById(id)?.innerText) || "").join(" ");
    const inner = element.querySelector?.("[aria-label], img[alt], svg title");
    // The lines stay apart: a second line says more about the first, not another deed.
    const lines = String(element.innerText || "").split("\n").map(squash).filter(Boolean).join("\n");
    return redact(lines || (/^(submit|button|reset)$/.test(element.type || "") ? element.value : "")
      || attribute("aria-label") || squash(named) || attribute("placeholder") || attribute("title") || attribute("alt")
      || (inner && (inner.getAttribute("aria-label") || inner.getAttribute("alt") || inner.textContent))).slice(0, 180);
  };
  const editor = "[contenteditable]:not([contenteditable=false])";
  const message = /messag|repl(y|ies)|chat|write|nachricht|antwort|schreib|mensaj|mensagem|escri/i;
  const apart = `select, datalist, textarea, [role=listbox], ${editor}`;
  const saidIn = (element) => {
    if (element.matches(apart) || getComputedStyle(element).display === "none") return "";
    if (!element.querySelector(`${apart}, button`)) return element.innerText || "";
    return [...element.childNodes].map((node) => node.nodeType === 1 ? saidIn(node) : node.nodeType === 3 ? node.data : "").join(" ");
  };
  const boxOf = (element) => element.closest("dialog, [role=dialog], [role=alertdialog]") || element.closest("form");
  const surroundings = (box) => {
    const text = redact(squash(saidIn(box)));
    const shown = (kinds) => [...box.querySelectorAll(kinds)].filter(visible);
    return {
      context: text.length > 4000 ? `${text.slice(0, 2000)} … ${text.slice(-2000)}` : text,
      in_dialog: box.tagName === "FORM" ? "" : "1",
      message: redact(squash([...box.querySelectorAll(editor)].map((one) => one.innerText).join(" "))).slice(0, 600),
      writes: shown(`textarea, input:not([type]), input[type=text], ${editor}`).some((one) => one.tagName !== "INPUT"
        || message.test(`${one.placeholder} ${one.getAttribute("aria-label")}`)) ? "1" : "",
      fields: shown("input").filter((one) => /^(text|number|tel|email|url|password)$/.test(one.type)).slice(0, 40)
        .map((one) => squash([one.type, one.inputMode, one.autocomplete, one.name, one.placeholder,
          one.getAttribute("aria-label"), ...[...(one.labels || [])].map((label) => label.innerText)].join(" "))).join("\n"),
      buttons: shown("button, [role=button], input[type=submit], input[type=button], input[type=image]")
        .slice(0, 40).map((one) => squash(labelOf(one))).join("\n"),
    };
  };
  // The rule of says_the_same there: letter case, blanks and a clock that ran down by
  // about the waiting time leave a control the same one.
  const saysTheSame = (before, now, waited) => {
    const read = (label) => {
      const clocks = [];
      const words = label.replace(/\b(\d?\d):([0-5]\d)\b(?!:)|\b(\d+) ?(?:s|secs?|seconds?|sek\w*|seg\w*)\b/gi,
        (_all, minutes, rest, seconds) => {
          clocks.push([Number(minutes || 0) * 60 + Number(rest || seconds), Boolean(minutes)]);
          return "#";
        });
      return {clocks, words: words.toLowerCase().replace(/\s+/g, "")};
    };
    const first = read(before), later = read(now);
    return first.words === later.words && first.clocks.length === later.clocks.length && first.clocks.every(([was, colon], i) => {
      const isNow = later.clocks[i][0], ran = was - isNow;
      if (!ran) return true;
      if (colon && was % 5 === 0 && isNow % 5 === 0) return false;
      return ran >= (colon ? waited * 0.9 - 2 : waited / 2) && ran <= waited + 2;
    });
  };
  const account = document.querySelector('[data-testid="SideNav_AccountSwitcher_Button"]');
  const identity = account && visible(account) ? (account.innerText.match(/@[A-Za-z0-9_]+/) || [""])[0] : "";
  // Only a counter that runs on ("346 likes") leaves a text the same: for "Delete 5 files" and
  // "Order 1002" another number is another thing.
  const plain = (value) => String(value || "").replace(/\s+/g, " ").trim().toLowerCase()
    .replace(/(^|[.,;·] ?)\d[\d.,]*( ?[kmb])? (likes?|repl(?:y|ies)|reposts?|retweets?|quotes?|views?|comments?|bookmarks?|followers?)\b/g, "$1# $3");
  // What a control is, where it leads and what it sends. Pointer and focus do not change that.
  const bound = (element) => JSON.stringify([element.tagName, element.type, element.getAttribute("name"),
    plain(element.getAttribute("aria-label")), element.closest("a")?.href, element.getAttribute("formaction"),
    /^(submit|image)$/.test(element.type || "") ? element.closest("form")?.getAttribute?.("action") : null]);
  // What it says: a page can use it for something else while the model thinks. A field says it
  // with its name alone, for its hint and its content come and go.
  const told = (element) => {
    const text = (node) => node?.innerText;
    const button = element.tagName === "INPUT" && /^(submit|button|reset|image)$/.test(element.type || "");
    const field = !button && (/^(INPUT|TEXTAREA)$/.test(element.tagName) || element.getAttribute("contenteditable") === "true");
    const named = (element.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean);
    return [element.getAttribute("title"), ...named.map((id) => text(document.getElementById(id))),
      ...[...(element.labels || [])].map(text), button && element.value,
      ...(field ? [] : [text(element), ...[...(element.querySelectorAll?.("img[alt]") || [])].map((image) => image.alt)]),
      element.getAttribute("alt")].map(plain).join("\n");
  };
  // A running clock ("Checkout 14:59", "133 s left", "5 seconds ago"), an audience or a progress
  // ("(43%)") changes with every look.
  const untimed = (value) => String(value).replace(/\b\d{1,3}(:\d\d){1,2}\b|\b\d+ ?(s|secs?|seconds?|sek|sekunden?|seg(undos?)?|秒)(?![\p{L}\d])|\b\d[\d.,]*( ?[kmb])? (viewers?|watching|online)\b|\(\d{1,3}([.,]\d+)? ?%\)/gu, "#");
  if (mode === "guard") return {url: location.href, identity, blocked: false, width: innerWidth, height: innerHeight};
  if (mode === "observe") {
    state.elements = [...document.querySelectorAll("a,button,input,textarea,select,[role=button],[contenteditable=true]")]
      .filter((element) => visible(element) && !sensitive(element)).slice(0, 200);
    state.bound = state.elements.map(bound);
    state.told = state.elements.map(told);
    // crypto.randomUUID exists only in secure contexts; Chrome 156 does not treat the
    // extension-created about:blank tab as one. getRandomValues works everywhere.
    state.observation = typeof crypto.randomUUID === "function" ? crypto.randomUUID()
      : [...crypto.getRandomValues(new Uint8Array(16))].map((byte) => byte.toString(16).padStart(2, "0")).join("");
    // Read visible text nodes only; form values and hidden application data stay in Chrome.
    const texts = [];
    const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
    let node, size = 0;
    while ((node = walker.nextNode()) && size < 18000) {
      const parent = node.parentElement;
      if (!parent || parent.closest("input,textarea,script,style,[contenteditable=true]") || !visible(parent)) continue;
      const text = node.textContent.trim();
      if (text) { texts.push(text); size += text.length; }
    }
    // Many controls stand in one dialog or form: each is read once.
    const boxes = [...new Set(state.elements.map(boxOf).filter(Boolean))];
    return {url: location.href, title: redact(document.title).slice(0, 300), identity, boxes: boxes.map(surroundings),
      observation_id: state.observation, text: redact(texts.join(" ")).slice(0, 18000),
      elements: state.elements.map((element, i) => {
        const attribute = (name) => element.getAttribute(name) || "";
        const names = [...(element.labels || [])].map((label) => label.innerText);
        return {index: i + 1, tag: element.tagName.toLowerCase(),
          label: labelOf(element),
          href: element.tagName === "A" ? element.href : undefined,
          // What the approval card needs to say what this control does.
          type: attribute("type") || undefined,
          role: attribute("role") || (element.isContentEditable ? "textbox" : undefined),
          field: [element.autocomplete, element.name, element.id, ...names].filter(Boolean).join(" ").slice(0, 160) || undefined,
          box: boxes.indexOf(boxOf(element))};
      })};
  }
  if (mode === "target") {
    if (location.href !== input.expected_url || identity !== input.expected_identity) {
      throw new Error("Page or account changed");
    }
    if (!input.observation_id || state.observation !== input.observation_id) throw new Error("Observation expired");
    const element = state.elements[input.index - 1];
    if (!element || !element.isConnected || !visible(element) || sensitive(element)) throw new Error("Element expired");
    const then = [state.bound[input.index - 1]], now = [bound(element)];
    // Read once, before the pointer is there: many a page says more under the pointer.
    if (!input.pointed) { then.push(state.told[input.index - 1]); now.push(told(element)); }
    // A yes on the approval card is for what the card said, under the pointer too.
    const asked = input.expected_label !== undefined;
    const same = asked && saysTheSame(plain(input.expected_label), plain(labelOf(element)), input.waited_s);
    if (`${then}` !== `${now}` || (asked && !same)) {
      // Another time can be another slot, so one more look is due, unless the clock on the card
      // only ran on while the person was asked; what runs on after that look is no choice.
      const ticks = untimed(then) === untimed(now), clocks = state.clocks ||= new WeakSet();
      if (!ticks || !(asked ? same : clocks.has(element))) {
        if (ticks) clocks.add(element);
        throw new Error(input.focused ? "Input target changed" : "Element changed");
      }
    }
    if (input.focused && document.activeElement !== element && !element.contains(document.activeElement)) {
      throw new Error("Input focus changed");
    }
    if (element.matches("input[type=file],select")) throw new Error("Unsupported input");
    const label = `${element.getAttribute("aria-label") || ""} ${element.innerText || ""}`;
    if (element.closest('[data-testid="SideNav_AccountSwitcher_Button"]')
        || /\b(log\s?out|sign\s?out|switch account|add account|change password)\b/i.test(label)) {
      throw new Error("Account changes require manual control");
    }
    const rect = element.getBoundingClientRect();
    const x = rect.x + rect.width / 2, y = rect.y + rect.height / 2;
    if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) throw new Error("Element outside viewport");
    const top = document.elementFromPoint(x, y);
    if (top !== element && !element.contains(top)) throw new Error("Element is covered");
    const anchor = element.closest("a");
    const form = element.closest("form");
    const href = anchor?.href || (element.type === "submit" ? form?.action : "") || "";
    return {x, y, href, target: anchor?.target || form?.target || "", editable: element.matches("input,textarea,[contenteditable=true]")};
  }
  if (mode === "pointer") {
    let pointer = document.getElementById("jarvis-browser-pointer");
    if (!pointer) {
      pointer = document.createElement("div");
      pointer.id = "jarvis-browser-pointer";
      pointer.textContent = "↖ Dodaios";
      pointer.style.cssText = "position:fixed;z-index:2147483647;pointer-events:none;color-scheme:light dark;background:Highlight;color:HighlightText;border:2px solid Canvas;border-radius:5px;padding:3px;font:12px sans-serif;";
      document.documentElement.append(pointer);
    }
    pointer.style.left = `${input.x}px`;
    pointer.style.top = `${input.y}px`;
    return {};
  }
  throw new Error("Unsupported inspection");
}
