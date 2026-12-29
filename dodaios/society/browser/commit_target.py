"""What a browser action is about to press, read from the page by the worker.

The host decides whether a step commits something for the person
(``commit_gate.py``) and what the approval card says. For that it needs the
control's own words: its label, what kind of control it is, and the dialog or
form around it. This module reads exactly that and nothing else, for a click
on an indexed element, a click by coordinates and a key in the focused field.

Runs inside the browser worker next to ``live_runner.py``: no imports from the
app, and no import of the browser library (its nodes are read by attribute).
Reading never fails an action: anything unreadable yields ``None``, and the
host treats a press nobody can name as one that asks.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

_LABEL_CHARS = 160
_CONTEXT_CHARS = 4000
_ANCESTOR_DEPTH = 14
_READ_TIMEOUT_S = 3.0
#: Inputs that are buttons: only their ``value`` is a label. In any other field
#: it is what somebody typed, which a card must never quote.
_BUTTON_INPUTS = frozenset({"submit", "button", "reset", "image"})
_MODIFIERS = frozenset({"ctrl", "control", "alt", "option", "meta", "cmd", "command", "shift"})
_KEY_NAMES = _MODIFIERS | {
    "enter", "return", "tab", "delete", "backspace", "escape", "esc", "space",
    "up", "down", "left", "right", "arrowup", "arrowdown", "arrowleft", "arrowright",
    "pageup", "pagedown", "home", "end", *(f"f{number}" for number in range(1, 13)),
}


def pressed_key(name: str, params: dict) -> str:
    """``enter`` or ``space`` when this action presses the focused control, else ``""``.

    One reading for the worker and the host, by the rules of the browser
    library: it takes several names for a key, sends a line break inside typed
    text as Enter, and a blank inside sent keys presses a focused button.
    """
    if name in {"input", "input_text"}:
        return "enter" if re.search(r"[\r\n]", str(params.get("text") or "")) else ""
    if name not in {"send_keys", "browser_window_key"}:
        return ""
    keys = str(params.get("keys") or params.get("key") or "")
    last = keys.rsplit("+", 1)[-1].strip().lower()
    if last in {"enter", "return"} or re.search(r"[\r\n]", keys):
        return "enter"
    return "space" if last == "space" or " " in keys else ""


def typed_text(name: str, params: dict) -> str:
    """The text this action types into a field; a key or a shortcut types none."""
    if name != "send_keys":
        return str(params.get("text") or "") if name in {"input", "input_text"} else ""
    keys = str(params.get("keys") or "")
    *held, last = (part.strip().lower() for part in keys.split("+"))
    is_key = last in _KEY_NAMES if not held else all(key in _MODIFIERS for key in held)
    return "" if is_key else keys


#: What a control calls itself. Shared by the two scripts below.
_NAME_JS = """
  const squash = (s) => (s || "").replace(/\\s+/g, " ").trim();
  const EDITOR = "[contenteditable]:not([contenteditable=false])";
  const MESSAGE = new RegExp("messag|repl(y|ies)|chat|write|mensaj|mensagem|escri|"
    + "nachricht|antwort|schreib|"  // i18n-allow: page labels
    + "消息|訊息|留言|私信|回复|回覆|聊天", "i");  // i18n-allow: page labels
  // What the page itself says in a box: no list of choices, nothing somebody wrote.
  const saidIn = (el) => {
    const apart = "select, datalist, textarea, [role=listbox], " + EDITOR;
    if (el.matches(apart) || getComputedStyle(el).display === "none") return "";
    // innerText runs a button and the word before it into one.
    if (!el.querySelector(apart + ", button")) return el.innerText || "";
    return [...el.childNodes].map((node) => node.nodeType === 1 ? saidIn(node)
      : node.nodeType === 3 ? node.data : "").join(" ");
  };
  // What stands around a control, also around the web component it stands in.
  const boxOf = (el, kind) => {
    const host = el.getRootNode().host;
    return el.closest(kind) || (host && boxOf(host, kind));
  };
  const surroundings = (el) => {
    // A dialog often has a form around its buttons only: the question stands outside it.
    const box = boxOf(el, "dialog, [role=dialog], [role=alertdialog]") || boxOf(el, "form");
    if (!box) return {context: "", in_dialog: ""};
    const text = squash(saidIn(box));
    const shown = (kinds) => [...box.querySelectorAll(kinds)]
      .filter((one) => one.getClientRects().length);
    return {
      // Of a longer text both ends are read: the sum stands next to the button.
      context: text.length > 4000 ? text.slice(0, 2000) + " … " + text.slice(-2000) : text,
      in_dialog: box.tagName !== "FORM" ? "1" : "",
      // What somebody wrote there: a card quotes it, but the page does not ask it.
      message: squash([...box.querySelectorAll(EDITOR)].map((one) => one.innerText).join(" "))
        .slice(0, 600),
      // A window to write in. A chat may have a plain field for it, named "Type a message".
      writes: shown("textarea, input:not([type]), input[type=text], " + EDITOR)
        .some((one) => one.tagName !== "INPUT" || MESSAGE.test(
          one.placeholder + " " + one.getAttribute("aria-label"))) ? "1" : "",
      // What its one-line fields are called: a chat has one, whatever its name.
      fields: shown("input")
        .filter((one) => /^(text|number|tel|email|url|password)$/.test(one.type))
        .slice(0, 40).map((one) => squash([one.type, one.inputMode, one.autocomplete, one.name,
          one.placeholder, one.getAttribute("aria-label"),
          ...[...(one.labels || [])].map((label) => label.innerText)].join(" "))).join("\\n"),
      buttons: shown(
        "button, [role=button], input[type=submit], input[type=button], input[type=image]"
      ).slice(0, 40).map((one) => squash(nameOf(one))).join("\\n"),
    };
  };
  const nameOf = (el) => {
    const button = ["submit", "button", "reset", "image"].includes(el.type);
    const inner = el.querySelector && el.querySelector("[aria-label], img[alt], svg title");
    // A button of a web component gets its words from the page around it.
    const given = [...el.querySelectorAll("slot")]
      .flatMap((slot) => slot.assignedNodes({flatten: true}))
      .map((node) => node.innerText || node.textContent).join(" ");
    const words = [el.innerText, given].filter(Boolean).join(" ");
    const others = (el.getAttribute("aria-labelledby") || "").split(/\\s+/)
      .map((id) => (id && (el.getRootNode().getElementById(id) || {}).innerText) || "");
    // The lines stay apart: a second line says more about the first, not another deed.
    const lines = words.split("\\n").map(squash).filter(Boolean).join("\\n");
    return (lines || squash((button ? el.value : "") || el.getAttribute("aria-label")
      || squash(others.join(" ")) || el.getAttribute("title") || el.getAttribute("alt") || (inner
        ? inner.getAttribute("aria-label") || inner.getAttribute("alt") || inner.textContent
        : ""))).slice(0, 160);
  };
  const roleOf = (el) => (el.getAttribute("role") || (el.isContentEditable ? "textbox" : ""))
    .toLowerCase();
  const isControl = (el) => el.matches(
    "button, a[href], summary, input[type=submit], input[type=button], input[type=reset], "
    + "input[type=image]")
    || (el.hasAttribute("role") && !("value" in el) && !el.isContentEditable);
"""

#: The focused field and the control its Enter would press, as one JS object.
#: A focused button is that control itself; ``typing`` marks a field, where a
#: Space is a character.
_ACTIVE_SCRIPT = """() => {""" + _NAME_JS + """
  let el = document.activeElement;
  for (let next = el; next; ) {
    el = next;
    next = el.shadowRoot ? el.shadowRoot.activeElement : null;
    if (el.tagName === "IFRAME") {
      try { next = el.contentDocument && el.contentDocument.activeElement; } catch { next = null; }
      if (!next) return null;
    }
  }
  if (!el || el.tagName === "BODY") return {tag: "body", label: ""};
  const tag = el.tagName.toLowerCase();
  if (isControl(el)) {
    return {
      tag, type: (el.getAttribute("type") || "").toLowerCase(),
      role: (el.getAttribute("role") || "").toLowerCase(), href: el.getAttribute("href") || "",
      label: nameOf(el), field: "", ...surroundings(el),
    };
  }
  const field = squash([
    el.getAttribute("type"), el.getAttribute("name"), el.id, el.getAttribute("placeholder"),
    el.getAttribute("aria-label"), el.getAttribute("role"), el.getAttribute("autocomplete"),
    ...[...(el.labels || [])].map((label) => label.innerText),
  ].filter(Boolean).join(" "));
  const form = el.form || el.closest("form");
  if (form) {
    // The form's first submit button in the page, also one that stands outside it.
    const submit = [...form.getRootNode().querySelectorAll("button, input")].find(
      (one) => one.form === form && (one.type === "submit" || one.type === "image")
    );
    return {
      tag: submit ? submit.tagName.toLowerCase() : "form",
      type: "submit", role: "", href: "", label: submit ? nameOf(submit) : "",
      field: squash(field + " " + (form.getAttribute("role") || "")), typing: "1",
      ...surroundings(el),
    };
  }
  if (tag !== "input" && tag !== "textarea" && !el.isContentEditable) return null;
  const typed = tag === "input" && el.type === "password" ? "" : el.value || el.innerText;
  return {
    tag, type: "composer", role: "", href: "", label: "Enter",
    context: squash(typed).slice(0, 600), field, typing: "1", in_dialog: "",
  };
}"""


#: The control under a viewport point (a click by coordinates), as one JS object.
_POINT_SCRIPT = """([x, y]) => {""" + _NAME_JS + """
  let el = document.elementFromPoint(x, y);
  while (el && el.shadowRoot && el.shadowRoot.elementFromPoint(x, y)
      && el.shadowRoot.elementFromPoint(x, y) !== el) {
    el = el.shadowRoot.elementFromPoint(x, y);
  }
  if (!el) return null;
  const control = el.closest(
    "button, a, input, summary, label, [role=button], [role=menuitem], [role=link]"
  ) || el;
  return {
    tag: control.tagName.toLowerCase(),
    type: (control.getAttribute("type") || "").toLowerCase(),
    role: roleOf(control),
    href: control.getAttribute("href") || "",
    label: nameOf(control),
    field: "",
    ...surroundings(control),
  };
}"""


def _viewport_point(params: dict, browser_session: Any) -> list[int]:
    """A click's model coordinates as viewport pixels (the library scales the same way)."""
    x, y = int(params["coordinate_x"]), int(params["coordinate_y"])
    shown = getattr(browser_session, "llm_screenshot_size", None)
    real = getattr(browser_session, "_original_viewport_size", None)
    if shown and real and shown[0] and shown[1]:
        return [int(x / shown[0] * real[0]), int(y / shown[1] * real[1])]
    return [x, y]


def _squash(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _both_ends(value: Any) -> str:
    text = _squash(value, 1_000_000)
    half = _CONTEXT_CHARS // 2
    return text if len(text) <= _CONTEXT_CHARS else f"{text[:half]} … {text[-half:]}"


def _children_text(node: Any) -> str:
    read = getattr(node, "get_all_children_text", None)
    if not callable(read):
        return ""
    try:
        return str(read() or "")
    except Exception:  # noqa: BLE001 - an unreadable subtree has no label
        return ""


def _label_of(node: Any) -> str:
    attrs = dict(getattr(node, "attributes", None) or {})
    is_button = str(attrs.get("type") or "").lower() in _BUTTON_INPUTS
    return (
        _children_text(node)
        or str(getattr(getattr(node, "ax_node", None), "name", "") or "")
        or str(attrs.get("aria-label") or (attrs.get("value") if is_button else "") or "")
        or str(attrs.get("title") or attrs.get("alt") or "")
    )


def _submit_label(node: Any) -> str | None:
    """The label of the control Enter in this field presses; ``None`` outside a form."""

    def owner(item: Any) -> str | None:
        """The form a control belongs to: the one it names, else the one around it."""
        named = (getattr(item, "attributes", None) or {}).get("form")
        while item is not None and _tag_of(item) != "form":
            item = getattr(item, "parent_node", None)
        own = item and ((getattr(item, "attributes", None) or {}).get("id") or f"#{id(item)}")
        return named or own

    form = owner(node)
    if form is None:
        return None
    page = node
    while getattr(page, "parent_node", None) is not None:
        page = page.parent_node
    rest = [page]
    while rest:
        item = rest.pop(0)
        kind = str((getattr(item, "attributes", None) or {}).get("type") or "").lower()
        presses = (_tag_of(item) == "button" and kind in {"", "submit"}) or (
            _tag_of(item) == "input" and kind in {"submit", "image"}
        )
        if presses and owner(item) == form:
            return _squash(_label_of(item), _LABEL_CHARS)
        rest[:0] = [
            *(getattr(item, "children_nodes", None) or []),
            *(getattr(item, "shadow_roots", None) or []),
        ]
    return ""


def _tag_of(node: Any) -> str:
    return str(getattr(node, "tag_name", "") or getattr(node, "node_name", "") or "").lower()


def describe_node(node: Any) -> dict[str, str] | None:
    """The label, kind and surroundings of one DOM node of the browser library."""
    if node is None:
        return None
    attrs = dict(getattr(node, "attributes", None) or {})
    ax = getattr(node, "ax_node", None)
    tag = _tag_of(node)
    label = _label_of(node)
    writes = str(attrs.get("contenteditable", "false")).lower()
    editor = "textbox" if writes in {"", "true", "plaintext-only"} else ""
    context = ""
    in_dialog = False
    parent = getattr(node, "parent_node", None)
    for _ in range(_ANCESTOR_DEPTH):
        if parent is None:
            break
        parent_attrs = dict(getattr(parent, "attributes", None) or {})
        parent_tag = _tag_of(parent)
        if parent_tag in {"dialog", "form"} or str(parent_attrs.get("role") or "").lower() in {
            "dialog",
            "alertdialog",
        }:
            context = _children_text(parent)
            in_dialog = parent_tag != "form"
            if in_dialog:
                break  # A form may hold only the buttons of a dialog.
        parent = getattr(parent, "parent_node", None)
    return {
        "tag": tag,
        "type": str(attrs.get("type") or "").lower(),
        "role": str(attrs.get("role") or editor or getattr(ax, "role", "") or "").lower(),
        "href": str(attrs.get("href") or ""),
        "label": _squash(label, _LABEL_CHARS),
        "context": _both_ends(context),
        # What a field is for, so typing a card number can ask (``commit_gate.payment_step``).
        "field": _squash(
            " ".join(
                str(attrs.get(key) or "")
                for key in ("autocomplete", "name", "id", "placeholder", "aria-label")
            ),
            _LABEL_CHARS,
        ),
        "in_dialog": "1" if in_dialog else "",
    }


async def _as_shown(browser_session: Any, node: Any) -> dict[str, str]:
    """The control's words and what stands around it now; ``node`` is from the
    library's last look, which also holds hidden text and every choice of a list."""
    try:
        session = await browser_session.cdp_client_for_node(node)
        send = session.cdp_client.send
        found = await send.DOM.resolveNode(
            params={"backendNodeId": node.backend_node_id}, session_id=session.session_id
        )
        said = await send.Runtime.callFunctionOn(
            params={
                "functionDeclaration": f"function() {{{_NAME_JS} "
                "return {label: nameOf(this), ...surroundings(this)}; }",
                "objectId": found["object"]["objectId"],
                "returnByValue": True,
            },
            session_id=session.session_id,
        )
        return {key: value for key, value in said["result"]["value"].items() if value}
    except Exception:  # broad-except: any browser fault; the words of the last look stay
        return {}


#: A running clock in a label: "Pay now (299s)", "Pay now (09:42)". A bare number
#: ("Delete selected (12)") is none, and a time of day ("Book 14:30") never falls
#: by just the seconds that passed.
_CLOCK = re.compile(
    r"\b(\d?\d):([0-5]\d)\b(?!:)|\b(\d+) ?(?:s|secs?|seconds?|sek\w*|seg\w*)\b", re.I
)


def says_the_same(before: str, now: str, waited_s: float) -> bool:
    """Whether a control is still the one the person was asked about.

    Letter case and blanks depend on how the page draws it, and a clock may have
    run down by about the time that passed. Any other word or number is another
    control. ``page.mjs`` of the Chrome extension follows the same rule.
    """

    def read(label: str) -> tuple[str, list[tuple[int, bool]]]:
        clocks = [
            (int(minutes or 0) * 60 + int(rest or seconds), bool(minutes))
            for minutes, rest, seconds in _CLOCK.findall(label)
        ]
        return "".join(_CLOCK.sub("#", label).casefold().split()), clocks

    def ran_down(was: int, is_now: int, colon: bool) -> bool:
        if colon and not (was % 5 or is_now % 5):
            return False  # "9:30" and "9:00" are times to book.
        least = waited_s * 0.9 - 2 if colon else waited_s / 2
        return least <= was - is_now <= waited_s + 2

    (words, first), (words_now, later) = read(before), read(now)
    return words == words_now and all(
        was == is_now or ran_down(was, is_now, colon)
        for (was, colon), (is_now, _) in zip(first, later, strict=True)
    )


async def describe_target(proposal: dict, browser_session: Any, page: Any) -> dict[str, str] | None:
    """What ``proposal`` presses or types into: the indexed control, the control
    under the clicked point, or what is focused for a key.

    ``page`` is an awaitable that yields the focused page; it is only awaited
    for a click by coordinates and for a key press.
    """
    try:
        async with asyncio.timeout(_READ_TIMEOUT_S):
            for name, params in proposal.items():
                if not isinstance(params, dict):
                    continue
                if name in {"click", "click_element_by_index", "input", "input_text"} and (
                    params.get("index") is not None
                ):
                    lookup = getattr(browser_session, "get_element_by_index", None)
                    if not callable(lookup):
                        return None
                    node = await lookup(int(params["index"]))
                    described = describe_node(node)
                    if described is None:
                        return None
                    if name in {"click", "click_element_by_index"}:
                        described |= await _as_shown(browser_session, node)
                    elif pressed_key(name, params):
                        described |= {**await _as_shown(browser_session, node),
                                      "label": described["label"]}
                        submit = _submit_label(node)
                        if submit is not None:
                            described["submit"] = submit
                    return described
                if name == "click" and params.get("coordinate_x") is not None:
                    # A model that clicks by coordinates names no element: the
                    # control under the point is read from the page instead.
                    point = _viewport_point(params, browser_session)
                    found = await (await page()).evaluate(_POINT_SCRIPT, point)
                    return dict(found) if isinstance(found, dict) else None
                if name == "send_keys":
                    found = await (await page()).evaluate(_ACTIVE_SCRIPT)
                    return dict(found) if isinstance(found, dict) else None
    except Exception:  # noqa: BLE001 - reading a label never fails the action
        return None
    return None


async def field_address(browser_session: Any, index: Any) -> str:
    """The address of the document the indexed field stands in, ``""`` when unknown.

    A frame can hold another site's form on the right page. The browser is
    asked, never the document itself, which could give any answer.
    """
    try:
        async with asyncio.timeout(_READ_TIMEOUT_S):
            node = await browser_session.get_element_by_index(int(index))
            session = await browser_session.cdp_client_for_node(node)
            tree = await session.cdp_client.send.DOM.getDocument(
                params={"depth": -1, "pierce": True}, session_id=session.session_id
            )
    except Exception:  # broad-except: any browser fault; an unknown document gets no login
        return ""
    rest = [(tree["root"], "")]
    while rest:
        item, address = rest.pop()
        if item.get("nodeType") == 9:
            address = str(item.get("documentURL") or "")
        if item.get("backendNodeId") == node.backend_node_id:
            return address
        inner = [*(item.get("children") or []), *(item.get("shadowRoots") or [])]
        if item.get("contentDocument"):
            inner.append(item["contentDocument"])
        rest += [(child, address) for child in inner]
    return ""
