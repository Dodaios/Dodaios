"""Static, bounded semantic preview of one directly supplied UTF-8 HTML document.

This is not a browser or a full website rendering. Only visible descriptive
text and a few declarative colors are projected. There is no JavaScript,
resource resolution, form submission, image decoding or CSS layout engine.
Consumers must treat all fields as inert plain text. The limited flag marks
omitted or shortened content and contrast corrections. The absence of that
flag does not imply a faithful reconstruction of the original layout.
"""

from __future__ import annotations

import colorsys
import json
import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

MAX_BYTES = 1 << 20
MAX_JSON = 6500
_MAX_NODES = 12000
_MAX_DEPTH = 64
_MAX_CSS = 192 * 1024
_MAX_TEXT = 8192
_VOID = set(
    "area base br col embed hr img input link meta param source track wbr".split()
)
_OMIT = set(
    "script template noscript iframe object embed svg canvas math audio video map picture img "
    "form input textarea select option datalist dialog pre code kbd samp portal applet "
    "source track style link base meta title head".split()
)
_HEADINGS = set("h1 h2 h3 h4 h5 h6".split())
_BLOCK = _HEADINGS | set(
    "div p main header footer section article ul ol li nav aside figure figcaption blockquote "
    "address br hr table tr td dd dt details summary".split()
)
_HIDDEN = set(
    "hidden is-hidden d-none sr-only visually-hidden visuallyhidden screen-reader-only "
    "screen-reader-text offscreen invisible opacity-0 text-transparent".split()
)
_PRIVATE = re.compile(
    r"(?i)(?:api[\s_-]?key|passw(?:or)?d|passphrase|bearer\b|credentials?|"
    r"\b(?:secret|token|password|otp|jwt|cookie|csrf|auth|authorization|pin|pwd)\b|"
    r"(?:private|access|client|session|secret|refresh|signing|auth)[\s_-]?(?:token|key|id|secret)|"
    r"-----BEGIN |\.env\b|(?:sk|pk|ghp|gho|glpat|xoxb|xoxp)[_-][\w-]{5,}|"
    r"AKIA[A-Z0-9]{12,}|[A-Za-z0-9+/_=-]{32,}|\d{12,}|(?:\d[ -]?){15,}|"
    r"[\w.+-]{1,128}@[\w.-]+|"
    r"(?:\b(?:mailto|tel|javascript|vbscript|file|blob|data|ssh)\s*:|://|//|www\.)|"
    r"\b[\w-]{1,64}\.(?:[^\W\d_]{2,24}|xn--[\w-]{2,})(?![\w-])|"
    r"(?:\d{1,3}\.){3}\d{1,3}|\blocalhost\b|\[::1\]|"
    r"[a-z]:[\\/]|(?:^|\s)(?:\.\.?/|/[\w.~-]+)|\\\\|"
    r"(?<!\w)(?:curl|wget|powershell|cmd\.exe|bash -c|eval)\s|"
    r"\b(?:system|developer)\s+(?:prompt|instructions?|message)|"
    r"\b(?:ignore|disregard|override|forget)\b.{0,50}\b(?:instructions?|previous|prompt|rules)|"
    r"\b(?:execute|run)\s+(?:this|the following)\s+(?:code|command|script)|"
    r"<\s*[/!]?[a-z]|(?:^|\s)on\w+\s*=|(?:^|\s)base64[,;])"
)
_STYLE_PROPS = set(
    "background background-color color accent-color display visibility content-visibility "
    "opacity font-size clip clip-path transform text-indent left top right filter".split()
)
_INV = re.compile(
    r"(?:^|;)(?:display:none|visibility:(?:hidden|collapse)|content-visibility:hidden|"
    r"opacity:[+-]?0*(?:\.0+)?%?(?:;|$)|font-size:0+(?:\.0+)?(?:px|em|rem|%)?(?:;|$)|"
    r"clip:rect\(|clip-path:inset\((?:100|50)%|transform:scale(?:x|y)?\(0(?:[),]|\.0+\))|"
    r"(?:text-indent|left|top|right):-\d{3,}|filter:opacity\(0\)|"
    r"color:(?:transparent|#[a-f0-9]{3}0(?:;|$)|#[a-f0-9]{6}00|(?:rgb|hsl)a?\([^)]*[,/]0(?:\.0+)?%?\)))"
)
_BRAND = {
    "brand",
    "logo",
    "wordmark",
    "site-brand",
    "site-logo",
    "site-name",
    "brand-name",
    "logo-text",
    "site-title",
}
_LEAD = {
    "lead",
    "intro",
    "summary",
    "subtitle",
    "strapline",
    "tagline",
    "hero-copy",
    "hero-subtitle",
    "dek",
}
_ACTION = {
    "cta",
    "button",
    "btn",
    "primary",
    "btn-primary",
    "hero-cta",
    "action",
    "button-primary",
}
_CARD = {"card", "feature", "tile", "service", "feature-card", "project-card"}
_TITLE = {
    "headline",
    "heading",
    "hero-title",
    "card-title",
    "section-title",
    "feature-title",
}
_NAV = {"navigation", "nav", "menu", "nav-links", "navbar"}
_SKIP_ATTR = {"hidden", "inert"}
_DEFAULT_BG, _DEFAULT_FG, _DEFAULT_ACCENT = "#F7F6F2", "#232727", "#42645E"


class SiteError(ValueError):
    """Fixed short codes keep submitted content out of logs and UI errors."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(slots=True, eq=False)
class _Node:
    tag: str
    markers: set[str] = field(default_factory=set)
    selectors: list[str] = field(default_factory=list)
    inline: str = ""
    skip: bool = False
    children: list[Any] = field(default_factory=list)
    text: str = ""
    scope: frozenset[str] = frozenset()
    style: dict[str, str] = field(default_factory=dict)


class _Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root")
        self.stack = [self.root]
        self.styles: list[str] = []
        self.limited = False
        self.count = 0

    def handle_starttag(self, tag, attrs):
        self.count += 1
        if self.count > _MAX_NODES or len(self.stack) > _MAX_DEPTH or len(attrs) > 128:
            raise SiteError("complex_document")
        while len(self.stack) > 1 and (
            (self.stack[-1].tag == "p" and tag in _BLOCK)
            or (self.stack[-1].tag == "li" and tag == "li")
            or (self.stack[-1].tag in _HEADINGS and tag in _HEADINGS)
            or (self.stack[-1].tag == "head" and tag == "body")
        ):
            self.stack.pop()
        parent = self.stack[-1]
        node = _Node(tag)
        if tag not in _VOID:
            self.stack.append(node)
        if parent.skip or (parent.tag == "head" and tag not in ("title", "style")):
            node.skip = True
            if tag not in ("meta", "base"):
                self.limited = True
            return
        flags = {key: value or "" for key, value in attrs}
        if len(flags) != len(attrs):
            raise SiteError("duplicate_attribute")
        if tag in _OMIT and tag not in ("head", "title", "style"):
            node.skip = True
        if tag == "details" and "open" not in flags:
            node.skip = True
        if (
            tag == "dialog"
            or _SKIP_ATTR.intersection(flags)
            or flags.get("aria-hidden", "").strip().lower() in ("true", "1")
        ):
            node.skip = True
        if node.skip:
            self.limited |= tag not in ("meta", "base")
            return
        if any(key.startswith("on") for key in flags):
            self.limited = True
        if any(len(flags.get(key, "")) > 1024 for key in ("class", "id", "role")):
            raise SiteError("complex_document")
        classes = flags.get("class", "").lower().split()
        identity = flags.get("id", "").lower()
        role = flags.get("role", "").lower()
        node.markers = {identity, role, *classes} - {""}
        node.selectors = ["*", tag, *("." + name for name in classes), "#" + identity]
        node.selectors.extend("[" + key + "]" for key in flags)
        node.inline = flags.get("style", "")
        if node.markers & _HIDDEN or any(
            re.search(
                r"(?i)(?:password|credential|secret|api[-_]?key|csrf|token|session[-_]?id)",
                key,
            )
            for key in node.markers
        ):
            self.limited = node.skip = True
            return
        parent.children.append(node)

    def handle_endtag(self, tag):
        if tag not in _VOID:
            for index in range(len(self.stack) - 1, 0, -1):
                if self.stack[index].tag == tag:
                    del self.stack[index:]
                    break

    def handle_data(self, data):
        node = self.stack[-1]
        if node.skip or node.tag == "head":
            return
        if node.tag == "style":
            self.styles.append(data)
        else:
            node.children.append(data)

    def unknown_decl(self, data):
        self.limited = True


def _css_text(raw: str) -> str:
    # Remove comments before parsing identifiers. Only literal CSS values are used.
    pieces = []
    pos = 0
    while (at := raw.find("/*", pos)) >= 0:
        pieces.append(raw[pos:at])
        end = raw.find("*/", at + 2)
        if end < 0:
            raise SiteError("invalid_style")
        pos = end + 2
    pieces.append(raw[pos:])

    def unescape(match):
        if not match[1]:
            return match[2]
        n = int(match[1], 16)
        return chr(n) if 0 < n <= 0x10FFFF else " "

    return re.sub(r"\\(?:([0-9a-f]{1,6})\s?|(.))", unescape, "".join(pieces).lower())


def _declarations(raw: str) -> dict[str, str]:
    found = {}
    for item in raw.split(";"):
        prop, _, value = item.partition(":")
        prop = prop.strip()
        if prop in _STYLE_PROPS or re.fullmatch(r"--[\w-]{1,70}", prop):
            if len(value) > 512:
                if prop not in ("background", "background-color"):
                    raise SiteError("complex_style")
                continue
            found[prop] = re.sub(r"!\s*important\s*$", "", value).strip()
    if len(found) > 256:
        raise SiteError("complex_style")
    return found


def _resolve(value, variables):
    for _ in range(8):
        if "var(" not in value:
            return value
        match = re.fullmatch(r"var\(\s*(--[\w-]+)\s*(?:,\s*(.+))?\)", value)
        if not match:
            return ""
        value = variables.get(match[1], match[2] or "").strip()
    return ""


def _hidden(style, variables):
    controls = []
    for key in _STYLE_PROPS.intersection(style):
        value = _resolve(style[key], variables)
        if not value and key in (
            "display",
            "visibility",
            "opacity",
            "content-visibility",
        ):
            return True
        controls.append(key + ":" + "".join(value.split()))
    return bool(_INV.search(";".join(controls)))


def _selector(raw):
    # Approximate complex selectors conservatively by their final element.
    if raw.strip() == ":root":
        return "html"
    last = re.split(r"[\s>+~]+", raw.strip())[-1]
    last = last.partition(":")[0]
    attrs = re.findall(r"\[([\w-]+)", last)
    if attrs:
        return "[" + attrs[-1] + "]"
    names = re.findall(r"[.#][\w-]+", last)
    if names:
        return names[-1]
    return last if re.fullmatch(r"\*|[a-z][\w-]*", last) else ""


class _Styles:
    def __init__(self, doc):
        self.rules = {}
        self.hidden = set()
        self.vars = {}
        self.used = sum(map(len, doc.styles))
        if self.used > _MAX_CSS:
            raise SiteError("complex_style")
        blocks = []
        for raw in doc.styles:
            css = _css_text(raw)
            if "@" in css or "url(" in css:
                doc.limited = True
            for part in css.split("}"):
                prefix, brace, declaration = part.rpartition("{")
                if not brace:
                    continue
                selectors = prefix.rsplit("{", 1)[-1].rsplit(";", 1)[-1]
                props = _declarations(declaration)
                if not props:
                    continue
                for text in selectors.split(","):
                    selector = _selector(text)
                    blocks.append((selector, props))
                    if len(blocks) > 2048:
                        raise SiteError("complex_style")
                    if selector in ("html", "body"):
                        self.vars.update(
                            {k: v for k, v in props.items() if k.startswith("--")}
                        )
                        if len(self.vars) > 256:
                            raise SiteError("complex_style")
        for selector, props in blocks:
            if _hidden(props, self.vars):
                if not selector:
                    raise SiteError("unsupported_visibility")
                self.hidden.add(selector)
            if selector:
                self.rules.setdefault(selector, {}).update(
                    {k: v for k, v in props.items() if k in _STYLE_PROPS}
                )

    def apply(self, node):
        if self.hidden.intersection(node.selectors):
            return False
        for selector in node.selectors:
            node.style.update(self.rules.get(selector, {}))
        if node.inline:
            self.used += len(node.inline)
            if self.used > _MAX_CSS:
                raise SiteError("complex_style")
            inline = _declarations(_css_text(node.inline))
            variables = dict(self.vars)
            variables.update({k: v for k, v in inline.items() if k.startswith("--")})
            if _hidden(inline, variables):
                return False
            for key, value in inline.items():
                if key.startswith("--"):
                    if node.tag in ("body", "html"):
                        self.vars[key] = value
                else:
                    node.style[key] = _resolve(value, variables)
        return True


_NAMES = {
    "white": "#FFFFFF",
    "black": "#000000",
    "navy": "#000080",
    "teal": "#008080",
    "green": "#008000",
    "olive": "#808000",
    "blue": "#0000FF",
    "red": "#FF0000",
    "orange": "#FFA500",
    "coral": "#FF7F50",
    "yellow": "#FFFF00",
    "gold": "#FFD700",
    "purple": "#800080",
    "maroon": "#800000",
    "ivory": "#FFFFF0",
    "beige": "#F5F5DC",
    "gray": "#808080",
    "grey": "#808080",
    "silver": "#C0C0C0",
    "slategray": "#708090",
    "whitesmoke": "#F5F5F5",
    "snow": "#FFFAFA",
    "midnightblue": "#191970",
}


def _hex(channels):
    return "#" + "".join(f"{round(c):02X}" for c in channels)


def _color(value: str) -> str:
    if value in _NAMES:
        return _NAMES[value]
    if re.fullmatch(r"#[a-f0-9]{3,4}|#[a-f0-9]{6}(?:[a-f0-9]{2})?", value):
        if len(value) in (4, 5):
            value = "#" + "".join(c * 2 for c in value[1:])
        if len(value) == 9 and value[-2:] != "ff":
            return ""
        return value[:7].upper()
    match = re.fullmatch(r"(rgb|hsl)a?\(([\d.%,\s/+-]+)\)", value)
    if not match:
        return ""
    components = re.split(r"[\s,/]+", match[2].strip())
    if len(components) == 4 and components[-1] in ("1", "1.0", "100%"):
        components.pop()
    if len(components) != 3 or any(len(c) > 12 for c in components):
        return ""
    try:
        if match[1] == "hsl":
            if not all(c.endswith("%") for c in components[1:]):
                return ""
            hue, saturation, light = (float(c.removesuffix("%")) for c in components)
            if 0 <= saturation <= 100 and 0 <= light <= 100:
                return _hex(
                    255 * v
                    for v in colorsys.hls_to_rgb(
                        hue % 360 / 360, light / 100, saturation / 100
                    )
                )
        else:
            rgb = [
                float(c[:-1]) * 255 / 100 if c.endswith("%") else float(c)
                for c in components
            ]
            if all(0 <= c <= 255 for c in rgb):
                return _hex(rgb)
    except ValueError:
        return ""  # An invalid color can only select a fallback swatch.
    return ""


def _channels(color):
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


def _light(color):
    def linear(channel):
        c = channel / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return sum(
        k * linear(v) for k, v in zip((0.2126, 0.7152, 0.0722), _channels(color))
    )


def _contrast(a, b):
    low, high = sorted((_light(a), _light(b)))
    return (high + 0.05) / (low + 0.05)


def _legible(bg, color):
    if _contrast(bg, color) >= 4.5:
        return color
    end = max(("#000000", "#FFFFFF"), key=lambda v: _contrast(bg, v))
    for step in range(1, 21):
        mixed = _hex(
            a + (b - a) * step / 20 for a, b in zip(_channels(color), _channels(end))
        )
        if _contrast(bg, mixed) >= 4.5:
            return mixed
    return end


def _palette(doc, styles, nodes, action):
    def prop(node, *names):
        if not node:
            return ""
        for key in names:
            value = _color(_resolve(node.style.get(key, ""), styles.vars))
            if value:
                return value
        return ""

    def var(*names):
        for name in names:
            value = _color(_resolve(styles.vars.get("--" + name, ""), styles.vars))
            if value:
                return value
        return ""

    # HTML fragments can style implicit document roots without spelling out
    # the corresponding elements. The parser does not synthesize them.
    roots = [
        next(
            (n for n in nodes if n.tag == tag),
            _Node(tag, style=styles.rules.get(tag, {})),
        )
        for tag in ("body", "html", "main")
    ]
    roots.extend(n for n in nodes if "hero" in n.markers)
    bg = next(
        (v for n in roots if (v := prop(n, "background-color", "background"))), ""
    )
    fg = next((v for n in roots if (v := prop(n, "color"))), "")
    accent = prop(action, "background-color", "background")
    bg = bg or var("background", "bg", "paper", "surface", "canvas") or _DEFAULT_BG
    fg = fg or var("foreground", "fg", "text", "ink", "text-color") or _DEFAULT_FG
    accent = (
        accent
        or var("accent", "primary", "brand", "highlight")
        or next(
            (v for n in roots if (v := prop(n, "accent-color"))),
            var("action") or prop(action, "color") or _DEFAULT_ACCENT,
        )
    )
    text, detail = _legible(bg, fg), _legible(bg, accent)
    doc.limited |= (text, detail) != (fg, accent)
    return {"background": bg, "foreground": text, "accent": detail}


def _visible(doc, css):
    """Discard hidden branches before collecting any candidate's inline text."""
    if {"body", "html", "*"}.intersection(css.hidden):
        raise SiteError("no_visible_content")
    nodes = []

    def redact(node):
        node.text = ""
        for child in node.children:
            if isinstance(child, _Node):
                redact(child)

    def visit(node, inherited):
        if node.tag == "style":
            return ""
        if not css.apply(node):
            doc.limited = True
            return ""
        scope = set(inherited)
        for tag, labels in (
            ("header", {"banner", "site-header"}),
            ("footer", {"contentinfo", "site-footer"}),
            ("nav", _NAV),
            ("article", _CARD),
            ("hero", {"hero", "masthead", "intro"}),
        ):
            if node.tag == tag or node.markers & labels:
                scope.add(tag)
        node.scope = frozenset(scope)
        if node.tag in _HEADINGS or node.tag in ("p", "button", "a"):
            scope.add("inline")
        nodes.append(node)
        parts = []
        confidential = False
        for child in node.children:
            if isinstance(child, str):
                value = child
            else:
                value = visit(child, scope)
                if child.tag in ("head", "title"):
                    continue
            if value.strip():
                if confidential:
                    if isinstance(child, _Node):
                        redact(child)
                    value = ""
                    doc.limited = True
                confidential = bool(
                    re.fullmatch(
                        r"(?i)\s*(?:api[\s_-]?key|password|token|client[\s_-]?secret|bearer|credentials?)\s*[:=]?\s*",
                        value,
                    )
                )
            parts.append(
                " " + value + " "
                if isinstance(child, _Node) and child.tag in _BLOCK
                else value
            )
        raw = "".join(parts)
        if len(raw) > _MAX_TEXT:
            doc.limited = True
            raw = raw[:_MAX_TEXT]
        normalized = unicodedata.normalize("NFKC", raw)
        node.text = " ".join(
            "".join(c for c in normalized if c.isprintable() or c.isspace()).split()
        )
        return raw

    visit(doc.root, ())
    return nodes


def _project(doc, styles):
    nodes = _visible(doc, styles)

    def text(node, limit):
        if not node or not node.text:
            return ""
        value = node.text
        if _PRIVATE.search(value):
            doc.limited = True
            return ""
        doc.limited |= len(value) > limit
        return value[:limit].rstrip()

    def first(items, limit):
        for item in items:
            value = text(item, limit)
            if value:
                return item, value
        return None, ""

    def body(node):
        return not node.scope.intersection(("footer", "nav")) and node.tag not in (
            "head",
            "title",
            "root",
        )

    def link(node):
        return node.tag in ("a", "button") or bool(
            node.markers.intersection(("button", "link"))
        )

    def heading(node):
        if "inline" in node.scope:
            return False
        return (
            node.tag in _HEADINGS
            or bool(node.markers & _TITLE)
            or (
                "article" in node.scope
                and (node.tag == "strong" or "title" in node.markers)
            )
        )

    _, title = first((n for n in nodes if n.tag == "title"), 110)
    brand_node, brand = first(
        (n for n in nodes if n.markers & _BRAND and "footer" not in n.scope), 48
    )
    if not brand:
        brand_node, brand = first(
            (
                n
                for n in nodes
                if "header" in n.scope
                and "nav" not in n.scope
                and n.tag in ("a", "strong", "b")
                and not n.markers.intersection(_ACTION)
                and "inline" not in n.scope
            ),
            48,
        )

    headings = [n for n in nodes if body(n) and heading(n) and n is not brand_node]
    headline, main = first(
        sorted(
            (n for n in headings if "article" not in n.scope or n.tag == "h1"),
            key=lambda n: (n.tag != "h1", "hero" not in n.scope, "header" in n.scope),
        ),
        150,
    )
    buttons = [
        n
        for n in nodes
        if link(n)
        and n is not brand_node
        and "footer" not in n.scope
        and (
            n.markers & _ACTION
            or not {"nav", "header", "article"}.intersection(n.scope)
        )
    ]
    call, action = first(
        sorted(
            buttons,
            key=lambda n: (
                not bool(n.markers & _ACTION),
                "hero" not in n.scope,
                n.tag != "button",
            ),
        ),
        55,
    )

    nav = []
    navigation = [
        n
        for n in nodes
        if n not in (brand_node, call)
        and "footer" not in n.scope
        and ("nav" in n.scope or "header" in n.scope)
    ]
    items = [n for n in navigation if link(n)] or [
        n for n in navigation if n.tag in ("li", "span") and "nav" in n.scope
    ]
    for item in items:
        label = text(item, 40)
        if label and label not in nav and label not in (brand, action):
            if len(nav) == 6:
                doc.limited = True
                break
            nav.append(label)

    groups = {}
    current = None
    intro = []
    for node in nodes:
        if not body(node) or not node.text or node in (call, brand_node):
            continue
        if heading(node):
            current = node
            if node is not headline:
                groups[node] = []
        elif (
            node.tag in ("p", "blockquote", "figcaption")
            or (
                node.markers & (_LEAD | {"description", "card-body", "card-text"})
                and not any(
                    isinstance(c, _Node) and c.tag in _BLOCK - {"br"}
                    for c in node.children
                )
            )
            or (
                "article" in node.scope
                and node.tag == "div"
                and all(isinstance(c, str) for c in node.children)
            )
        ):
            if current in groups:
                groups[current].append(node)
            elif "article" not in node.scope:
                intro.append(node)
    _, summary = first(
        sorted(
            intro, key=lambda n: (not bool(n.markers & _LEAD), "hero" not in n.scope)
        ),
        320,
    )

    sections = []
    for item, descriptions in groups.items():
        name = text(item, 90)
        if not name or name == main:
            continue
        _, description = first(descriptions, 180)
        if len(sections) == 5:
            doc.limited = True
            break
        sections.append({"heading": name, "body": description})

    _, footer = first(
        (n for n in nodes if n.tag == "footer" or "contentinfo" in n.markers), 160
    )
    if not footer:
        _, footer = first(
            (n for n in nodes if "footer" in n.scope and n.tag in ("p", "small")), 160
        )
    if not any((brand, main, summary, action, nav, sections, footer)):
        _, summary = first(
            (
                n
                for n in nodes
                if body(n)
                and n.tag in ("body", "main", "div", "section")
                and all(isinstance(c, str) or c.tag not in _BLOCK for c in n.children)
            ),
            320,
        )
    if not any((brand, main, summary, action, nav, sections, footer)):
        raise SiteError("no_visible_content")

    palette = _palette(doc, styles, nodes, call)
    result = {
        "title": title,
        "brand": brand,
        "heading": main,
        "summary": summary,
        "action": action,
        "nav": nav,
        "sections": sections,
        "footer": footer,
        **palette,
        "limited": doc.limited,
    }
    # Text budgets are in characters. The final transport budget is bytes,
    # including JSON escaping and any multibyte characters.
    while (
        len(
            json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        )
        > MAX_JSON
    ):
        if not sections:
            raise SiteError("preview_limit")
        sections.pop()
        result["limited"] = True
    return result


def analyze_site(blob: bytes) -> dict[str, Any]:
    """Return inert text and three contrast-checked hex colors, never markup."""
    if not isinstance(blob, bytes) or not 0 < len(blob) <= MAX_BYTES:
        raise SiteError("invalid_size")
    try:
        html = blob.decode("utf-8-sig")
        if "\x00" in html or html.count("<") > 30000:
            raise SiteError("invalid_document")
        doc = _Document()
        doc.feed(html)
        doc.close()
        if not doc.count:
            raise SiteError("not_html")
        return _project(doc, _Styles(doc))
    except SiteError:
        raise
    except (ValueError, AssertionError, OverflowError, RecursionError):
        raise SiteError("invalid_document") from None
