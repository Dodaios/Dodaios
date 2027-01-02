"""Pre/post verification for Computer-Use v2 actions.

Ports the legacy engine's PROVEN deterministic read-back helpers (type
read-back, focus confirmation, field-value hints, human-handoff detection —
all pure accessibility-tree inspections, no LLM calls) and adds the v2
effect-check primitives:

* :func:`regions_equal` — raw pre/post pixel comparison around an action
  point ("did anything near the click visibly react?").
* :func:`screen_drifted` — has the screen visibly changed since the frame
  the model decided on? If yes, acting on stale coordinates is a guess —
  the loop re-perceives instead (pre-execution UI-state verification).

CRITICAL sourcing rule (documented trap): UIA nodes/values come ONLY from
the dedicated tree-source enumeration below — never from a screenshot-mode
``observation.nodes``, which is always empty in the CU path.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Sequence
from typing import Any

logger = logging.getLogger(__name__)

UIA_TIMEOUT_S = 3.0
TYPE_VERIFY_MIN_CHARS = 3

EDITABLE_UIA_ROLES = frozenset({"Edit", "Document", "ComboBox"})
CLICKABLE_UIA_ROLES = frozenset({
    "Button", "MenuItem", "ListItem", "TabItem", "CheckBox", "RadioButton",
    "Hyperlink", "Edit", "ComboBox", "TreeItem", "SplitButton", "Text",
})

# Human-handoff cues: screens the USER must handle — the agent must never
# type a secret it does not hold (AP-2).
_CAPTCHA_CUES = (
    "captcha", "recaptcha", "hcaptcha", "not a robot", "verify you are human",
    "verify you're human", "are you human", "human verification",
    "kein roboter", "bist du ein mensch",  # i18n-allow: page text to recognise
    "no soy un robot", "verifica que eres humano",  # i18n-allow
    "não sou um robô", "não sou um robo", "confirme que é humano",  # i18n-allow
    "我不是机器人", "人机验证",  # i18n-allow
)
_TWOFACTOR_CUES = (
    "two-factor", "two factor", "2fa", "one-time code", "one time code",
    "verification code", "security code", "authenticator",
)
# In a native window every mention of the words above stops. These need a request or a
# field for the code beside them, there as in a page.
_MORE_TWOFACTOR_CUES = (
    "-digit code", "sms code", "sms-code",
    "2-step verification", "two-step verification", "bestätigung in zwei schritten",  # i18n-allow
    "verificación en dos pasos", "verificação em duas etapas",  # i18n-allow
    "bestätigungscode", "sicherheitscode", "einmalcode", "zwei-faktor",  # i18n-allow
    "verifizierungscode", "zweistufige",  # i18n-allow
    "código de verificación", "código de seguridad", "dos factores",  # i18n-allow
    "código de un solo uso", "código de verificação", "código de segurança",  # i18n-allow
    "dois fatores", "código de uso único",  # i18n-allow
    "验证码", "两步验证", "双重验证",  # i18n-allow
)
_PASSWORD_FIELD_TOKENS = (  # noqa: S105 — field-label tokens, not a credential
    "password", "passcode",
    "passwort", "kennwort", "contraseña", "palavra-passe", "密码",  # i18n-allow
)

# Short words that are also a part of others ("footprint", "desenhar").  # i18n-allow
_OTP_WORD = re.compile(r"\bt?otp\b")
_SENHA_WORD = re.compile(r"\bsenha\b")  # i18n-allow

# A page can ask for a one-time code in many words, so the verb, the noun and where the
# code comes from are read apart: "Enter the 6-digit code", "Bitte TAN eingeben".  # i18n-allow
_CODE_WORD = (
    r"(?:(?:(?:anmelde|bestätigungs|einmal|sicherheits|verifizierungs)-?)?"  # i18n-allow
    r"(?:code|pin)"
    r"|código|codigo|t?otp|(?:chip|m|photo|(?:s-)?push|sms-?)?tan|one[- ]time pass(?:word|code)"
    r"|einmal-?(?:passwort|kennwort)|contraseña de un solo uso|senha de uso único)"  # i18n-allow
)
_ENTER = (
    r"(?:enter(?:ing)?|type|input|gib|geben|introdu\w+|ingres\w+|escrib\w+"  # i18n-allow
    r"|digite|digitar|insira|inserir|informe|escreva)"  # i18n-allow
)
_DIGITS = (
    r"(?:\d|four|six|eight|vier|sechs|acht|cuatro|seis|ocho|quatro|oito)"  # i18n-allow
    r"[ -]?(?:digit|stellige[nrs]?|dígitos|digitos)"  # i18n-allow
)
_WE_SENT = (
    r"(?:we|we've|we have) (?:just )?(?:sent|texted|e-?mailed)\b"
    r"|(?:(?:te|le|les|lhe) )?(?:hemos enviado|enviamos)\b"  # i18n-allow
)
_ASKS_FOR_A_CODE = re.compile(
    rf"\b{_ENTER}\b(?: \S+){{0,6}}? {_CODE_WORD}\b"
    rf"|\b{_CODE_WORD}\b.{{0,60}}\beingeben\b"  # i18n-allow
    rf"|\b(?:bestätigen|autorisieren)\b.{{0,60}}\b\w*tan\b"  # i18n-allow
    rf"|\b(?:{_WE_SENT}).{{0,40}}(?<!#)\b{_CODE_WORD}\b"
    rf"|(?<!#)\b{_CODE_WORD}\b.{{0,80}}\b(?:sent|gesendet|geschickt|enviado)\b"  # i18n-allow
    r"|输入.{0,12}(?:验证码|代码)"  # i18n-allow
)
# A page puts the request at the start of a sentence. A chat, a ticket or a manual talks
# about it: "Hi, we sent the code to your team", "You can enter the code from the app".
_STARTS_WITH_THE_REQUEST = re.compile(
    r"(?:(?:to|for|um|zur?|für|para) [^,:]{1,60}, "  # i18n-allow
    r"|(?:open|öffne\w*|abr[ae]) [^:]{1,60} (?:and|und|y|e) )?"  # i18n-allow
    r"(?:(?:please|bitte|por favor),? )?"  # i18n-allow
    rf"(?:{_ENTER}\b|{_WE_SENT}|wir haben\b|请?输入"  # i18n-allow
    rf"|(?:(?:den|die|ihren|deinen) )?(?:\d\S* )?{_CODE_WORD}\b.{{0,60}}\beingeben\b"  # i18n-allow
    r"|(?:an?|your|the) [^:]{0,50}\b(?:was|has been) (?:just )?sent (?:to|via|by) "
    r"(?:your\b|you\b|sms|text|e-?mail|[^a-z\s]|\S*[*•@])"
    r"|code sent to (?:your\b|[^a-z\s]|\S*[*•@])"
    r"|(?:ein|dein|ihr) [^:]{0,30}\bwurde an (?:deine?|ihre?|[^a-z\s]|\S*[*•@]))"  # i18n-allow
)
_OF_ONE_USE = re.compile(
    rf"\b{_DIGITS}\b|\b(?:sent|sms|phone|e-?mail|gesendet|geschickt|handy|telefon)\b"  # i18n-allow
    r"|\b(?:enviad\w+|enviamos|teléfono|telefone|celular|telemóvel|correo)\b"  # i18n-allow
    r"|\b(?:from|aus|de|desde|do|da)\b.{0,40}\b(?:app|aplicación|aplicativo)\b"  # i18n-allow
    r"|\btext(?:ed| message)\b|\be-?mailed\b|\b(?:log|sign)-?in code\b"
    r"|auth?enti|\bauth code\b|\bmfa\b|verifi|\w*tan\b|\bt?otp\b|验证码"  # i18n-allow
    r"|\bone[- ]time\b|\beinmal|un solo uso|uso único|\b(?:backup|recovery) code\b"  # i18n-allow
)
# There is a code for everything: referral, tracking, meeting, a game. So the word before
# it has to be one of these, and for "código de ..." the word after it.  # i18n-allow
_CODE_IN_CONTEXT = re.compile(
    rf"(?:((?:(?:log|sign)[ -])?[\w%]+)[^\w%]+)?\b{_CODE_WORD}\b"
    r"(?: (?:de|del|do|da) (\w+))?"  # i18n-allow
)
_FITS_BEFORE = re.compile(
    rf"{_ENTER}|the|an?|your|(?:log|sign)[ -]in|please|digits?|character|numeric|time"
    r"|verification|security|auth\w*|confirmation|login|access|sms|text|mail|factor|step|2fa|mfa|guard"
    r"|temporary|unique|secret|new|backup|recovery"
    r"|bitte|de[nr]|die|das|eine?[nr]?|ihre[nr]?|deine[nr]?"  # i18n-allow
    r"|stellige[nrs]?|einmalige[nr]"  # i18n-allow
    r"|erhaltenen|(?:zu)?gesendeten?|zugesandten|neuen"  # i18n-allow
    r"|el|la|un|una|su|tu|o|a|um|uma|seu|sua|novo|nuevo"  # i18n-allow
)
_FITS_AFTER = re.compile(
    r"\d|cuatro|seis|ocho|quatro|oito|una?|uso|tu|su|seu|sms|verifica\w+|segur\w+"  # i18n-allow
    r"|a[cu]\w+|confirma\w+|inicio"  # i18n-allow
)
_OTHER_CODE = re.compile(
    r"\b(?:zip|postal|promo\w*|coupon|gift|voucher|discount|area|country|source|qr|card number"
    r"|this(?! account\b| code to (?:continue|log|sign)\b))\b"
    r"|gutschein|rabatt|diese[nr] code|descuento|desconto|cup[oó][nm]|est[ea] código"  # i18n-allow
    r"|\b(?:i|my|ich|meine?[mnr]?|yo|mi|eu|meu)\b"  # a story, not a request  # i18n-allow
    r"|\bcode (?:of (?!your)|de[rs] )"  # i18n-allow
    # A product key or a gift code is longer than any one-time code.
    r"|\bredeem|\b(?:1[1-9]|[2-9]\d)[ -]?(?:digit|character|stellige)"  # i18n-allow
    r"|\b(?:back of|rückseite|reverso|dorso|verso)\b"  # on a card  # i18n-allow
    # Sent to somebody else.
    r"|\b(?:team|equipo)\b"
    r"|\b(?:code|sent) to (?:the|our) (?!.{0,30}(?:phone|mobile|number|mail|address))"
    r"|\bcode an (?:die|den|das) (?!.{0,30}(?:nummer|mail|adresse|handy|telefon))"  # i18n-allow
    # A message that brings the code: "Your code is 481920".
    r"|(?:[:：是为]|\b(?:is|ist|lautet|es|é)) ?(?:g-)?\d{4,8}\b|^(?:g-)?\d{4,8}\b"  # i18n-allow
)
_MAX_REQUEST_CHARS = 200  # a request is a line, not a paragraph of an article

# The whole label of a field that takes the code, also one digit of it or its
# placeholder. "Postal code" and "Promo code" are ordinary fields.
_CODE_FIELD = re.compile(
    rf"(?:(?:please|bitte) )?(?:{_ENTER} )?"  # i18n-allow
    r"(?:(?:the|your|den|die|ihren|el|su|tu|o|seu) )?"  # i18n-allow
    rf"(?:(?:{_DIGITS}|auth\w*|mfa|backup|confirmation|login|access|recovery|sms)[ -]){{0,2}}"
    rf"{_CODE_WORD}(?: de {_DIGITS})?"
    r"(?: (?:here|from (?:the |your )?app|(?:hier )?eingeben))?[\s*:]*"  # i18n-allow
    r"|(?:digit|character|ziffer|dígito) \d.*|[x0•_-]{4,8}|g-"  # i18n-allow
)
_ONE_DIGIT_OF = re.compile(r"\d ?(?:-|/|of|von|de) ?\d")  # i18n-allow
_BARE_CODE_FIELD = re.compile(r"(?:code|código|codigo|pin)[\s*:]*")
# The number on the back of a card is a "security code" too.
_CARD_CODE = re.compile(r"security code|sicherheitscode|código de segur")  # i18n-allow
_CARD_FIELD = re.compile(
    r"card (?:number|no\b)|\bexp(?:ir|\b)|mm ?/ ?yy"
    r"|kartennummer|gültig bis|ablaufdatum"  # i18n-allow
    r"|número d[eo] (?:la )?(?:tarjeta|cartão)|caducidad|vencimiento|validade"  # i18n-allow
    r"|card ?holder|name on (?:the )?card|karteninhaber|titular|nome (?:no|do) cartão"  # i18n-allow
    r"|\bcv[cv]2?\b|^(?:month|year|monat|jahr|mes|año|mês|ano)$"  # i18n-allow
)
# An airline asks for the confirmation code of a booking, beside the last name.
_BOOKING_CODE = re.compile(r"confirmation code")
_BOOKING_FIELD = re.compile(r"last name|surname|family name")

_HANDOFF_CONTROLS = EDITABLE_UIA_ROLES - {"Document"} | {"CheckBox"}

# Cached UI tree source (constructing one per step pays setup cost for the
# same foreground enumeration).
_UI_TREE_SOURCE: Any = None
_POINTER_RESOLVER: Any = None


def _get_ui_tree_source() -> Any:
    global _UI_TREE_SOURCE
    if _UI_TREE_SOURCE is None:
        from dodaios.vision.tree_factory import make_ui_tree_source  # noqa: PLC0415

        _UI_TREE_SOURCE = make_ui_tree_source()
    return _UI_TREE_SOURCE


def _get_pointer_resolver() -> Any:
    """Cached per-OS accessibility point resolver (hit-test at a point)."""
    global _POINTER_RESOLVER
    if _POINTER_RESOLVER is None:
        from dodaios.vision.element_at_point import (  # noqa: PLC0415
            make_pointer_resolver,
        )

        _POINTER_RESOLVER = make_pointer_resolver()
    return _POINTER_RESOLVER


# ---------------------------------------------------------------------------
# Pure node inspections (ported from the legacy engine, behavior-identical)
# ---------------------------------------------------------------------------

def normalize_for_value_match(text: str) -> str:
    """Lowercase, trim, strip URL scheme + ``www.`` so ``https://example.com``
    matches a goal phrased ``go to example.com``."""
    s = (text or "").strip().casefold()
    for scheme in ("https://", "http://"):
        if s.startswith(scheme):
            s = s[len(scheme):]
            break
    if s.startswith("www."):
        s = s[len("www."):]
    return s.strip("/").strip()


def typed_text_landed(nodes: tuple, typed: str) -> bool | None:
    """Tri-state type read-back (conservative):

    ``True``  — an editable field's value contains the typed text.
    ``False`` — a FOCUSED editable field is readable and no editable holds
                the text (confirmed miss: we positively looked at the surface
                that would have received the input).
    ``None``  — nothing editable readable, text too short, or editables are
                readable but NONE holds focus — then the enumeration likely
                covered the WRONG surface (a start-menu/UWP flyout outside
                the foreground tree, live incident 2026-07-02 18:00) and a
                confident ``False`` would stall the mission on a lie.
    """
    t = normalize_for_value_match(typed)
    if len(t) < TYPE_VERIFY_MIN_CHARS:
        return None
    focused_editable_seen = False
    for node in nodes or ():
        if getattr(node, "role", "") not in EDITABLE_UIA_ROLES:
            continue
        if getattr(node, "focused", False):
            focused_editable_seen = True
        val = normalize_for_value_match(getattr(node, "value", "") or "")
        if t in val:
            return True
    return False if focused_editable_seen else None


#: Roles that are CONTAINERS or large regions, not controls — focus reported
#: on one of these (a browser window, a web view, a list, a document body)
#: is NOT evidence that a click hit its intended target: accepting it would
#: rescue genuine in-window misses and neuter the effect-check. Covers all
#: three role vocabularies (UIA / AX / AT-SPI), since the point resolver
#: returns platform-native role names. (Extended per the 2026-07-02
#: adversarial review: lists/tables/toolbars and the AT-SPI document-canvas
#: family were missing.)
_FOCUS_CONTAINER_ROLES = frozenset({
    # UIA (also the mapped vocabulary of the walked tree nodes)
    "Window", "Pane", "Document", "Group", "Custom", "TitleBar",
    "List", "Tree", "DataGrid", "Table", "ToolBar", "MenuBar",
    # macOS AX
    "AXWindow", "AXSheet", "AXGroup", "AXScrollArea", "AXWebArea",
    "AXApplication", "AXDrawer", "AXList", "AXTable", "AXOutline",
    "AXToolbar", "AXTabGroup", "AXSplitGroup", "AXLayoutArea",
    # AT-SPI role names
    "frame", "window", "panel", "application", "document frame",
    "document web", "filler", "list", "table", "tree", "tree table",
    "tool bar", "menu bar", "scroll pane", "viewport", "page tab list",
    "document text", "document spreadsheet", "document presentation",
    "document email",
})

#: A focused element LARGER than this fraction of the capture area is a
#: region, not a control — its focus is not click-target evidence (same
#: container-trap reasoning as the snap cap in
#: :data:`_SNAP_MAX_AREA_FRACTION`). Applied wherever bounds are known.
_FOCUS_MAX_AREA_FRACTION = 0.15


def click_point_in_focused_element(
    nodes: tuple, x: int, y: int, *, capture_area: int | None = None,
) -> bool | None:
    """Did the click point land inside the CONTROL holding keyboard focus?

    The rescue evidence for the "click produced no visible change" false
    miss: clicking a control that is ALREADY in the desired state (e.g. an
    address bar that is focused by default on a new tab) changes zero
    pixels, so the pixel effect-check alone fails the click, truncates the
    batched type behind it, and stalls the mission right at its goal (live
    incident 2026-07-02 19:06, Chrome guest new-tab). Focus + containment
    from the accessibility tree proves the click hit its target even though
    nothing visibly changed. Works on all three platforms (UIA / AX /
    AT-SPI bounds are screen input units).

    Two container traps never count as evidence (a focused WINDOW/region
    containing the point says nothing about the click's target, and would
    also skip the zoom-refine retry a real miss deserves):
    * role in :data:`_FOCUS_CONTAINER_ROLES`;
    * element area above :data:`_FOCUS_MAX_AREA_FRACTION` of
      ``capture_area`` (when the caller provides one).

    ``True``  — a focused control-sized element's bounds contain the point.
    ``False`` — nodes are readable, no qualifying element contains the point.
    ``None``  — no nodes readable (cannot tell).
    """
    if not nodes:
        return None
    max_area = (
        max(1, int(capture_area * _FOCUS_MAX_AREA_FRACTION))
        if capture_area else None
    )
    for node in nodes:
        if not getattr(node, "focused", False):
            continue
        if str(getattr(node, "role", "") or "") in _FOCUS_CONTAINER_ROLES:
            continue
        bounds = getattr(node, "bounds", None)
        if not bounds:
            continue
        try:
            bx, by, bw, bh = (int(v) for v in bounds)
        except (TypeError, ValueError):
            continue
        if max_area is not None and bw * bh > max_area:
            continue
        if bw > 0 and bh > 0 and bx <= x < bx + bw and by <= y < by + bh:
            return True
    return False


def element_is_focused(nodes: tuple, name: str) -> bool | None:
    """Positive-only focus confirmation after ``click_element`` (``True`` or
    ``None`` — a button legitimately may not retain focus, so absence never
    flips a click to a false failure)."""
    target = (name or "").strip().lower()
    if len(target) < 2:
        return None
    for node in nodes or ():
        if not getattr(node, "focused", False):
            continue
        nm = (getattr(node, "name", "") or "").strip().lower()
        if nm and (nm == target or target in nm or nm in target):
            return True
    return None


def field_values_hint(nodes: tuple) -> str:
    """Model-facing hint listing editable controls that already hold text
    (drives correct ``clear_first`` decisions). Values ride only in the model
    message — never a log line or TTS (AP-2)."""
    from dodaios.cu.text_sanitize import sanitize_untrusted_text  # noqa: PLC0415

    lines: list[str] = []
    for node in nodes or ():
        if getattr(node, "role", "") not in EDITABLE_UIA_ROLES:
            continue
        raw_val = (getattr(node, "value", "") or "").strip()
        if not raw_val:
            continue
        raw_nm = (getattr(node, "name", "") or "").strip()
        nm = sanitize_untrusted_text(raw_nm, max_len=80) or "field"
        val = sanitize_untrusted_text(raw_val, max_len=120)
        lines.append(f'"{nm}" currently contains "{val}"')
        if len(lines) >= 8:
            break
    if not lines:
        return ""
    return (
        "\n\nFIELD CONTENTS (a field already holding text — to REPLACE it, "
        "set clear_first on the type action):\n" + "\n".join(lines)
    )


def _asks_for_a_code(text: str) -> bool:
    """Whether a line of a page asks for a one-time code, rather than names one."""
    if (
        len(text) > _MAX_REQUEST_CHARS
        or not _ASKS_FOR_A_CODE.search(text)
        or not (_OF_ONE_USE.search(text) or _names_two_factor(text))
        or _OTHER_CODE.search(text)
    ):
        return False
    code = _CODE_IN_CONTEXT.search(text)  # the first one it names
    before, after = code.groups() if code else (None, None)
    return (not before or bool(_FITS_BEFORE.fullmatch(before))) and (
        not after or bool(_FITS_AFTER.fullmatch(after))
    )


def _names_two_factor(text: str, more: tuple[str, ...] = _MORE_TWOFACTOR_CUES) -> bool:
    return any(cue in text for cue in _TWOFACTOR_CUES + more) or bool(_OTP_WORD.search(text))


def _name(node: Any) -> str:
    return (getattr(node, "name", "") or "").strip().lower().replace("\u2019", "'")


def _is_deep(node: Any) -> bool:
    from dodaios.vision.pruning import DEFAULT_MAX_DEPTH  # noqa: PLC0415

    return getattr(node, "depth", 0) > DEFAULT_MAX_DEPTH


def _code_field_kind(node: Any) -> str:
    """How well a field could take a code: ``named``, ``bare``, ``unlabelled`` or ``""``."""
    if getattr(node, "role", "") not in _HANDOFF_CONTROLS - {"CheckBox"}:
        return ""
    name = _name(node)
    if not name or _ONE_DIGIT_OF.fullmatch(name):
        return "unlabelled"
    if _asks_for_a_code(name):  # a label that is the request itself
        return "named"
    if not _CODE_FIELD.fullmatch(name):
        return ""
    return "bare" if _BARE_CODE_FIELD.fullmatch(name) else "named"


def _without_other_forms(nodes: Sequence[Any]) -> list[Any]:
    """The nodes without the code of a card or of a booking, when they are such a form."""
    labels = [_name(node) for node in nodes if getattr(node, "role", "") in EDITABLE_UIA_ROLES]
    other = [
        code
        for code, field in ((_CARD_CODE, _CARD_FIELD), (_BOOKING_CODE, _BOOKING_FIELD))
        if any(field.search(label) for label in labels)
    ]
    return [node for node in nodes if not any(code.search(_name(node)) for code in other)]


def _shows_the_request(nodes: Sequence[Any], asking: Sequence[Any], fields: set[str]) -> bool:
    """Whether one of the ``asking`` lines is the request itself, rather than talks about it."""
    if not fields:  # a native window may not show its field at all
        if any(getattr(node, "role", "") in EDITABLE_UIA_ROLES for node in nodes):
            return False
        asking = [node for node in asking if not _is_deep(node)]
    sentences = [s for node in asking for s in re.split(r"(?<=[.!?。]) *|\n", _name(node))]
    return any(map(_STARTS_WITH_THE_REQUEST.match, sentences))


def _is_two_factor(nodes: Sequence[Any]) -> bool:
    """Whether the screen takes a one-time code, rather than only names one."""
    if any(not _is_deep(node) and _names_two_factor(_name(node), ()) for node in nodes):
        return True
    nodes = _without_other_forms(nodes)
    fields = {_code_field_kind(node) for node in nodes} - {""}
    asking = [node for node in nodes if _asks_for_a_code(_name(node))]
    if _shows_the_request(nodes, asking, fields):
        return True
    naming = [node for node in nodes if _names_two_factor(_name(node))]
    if any(getattr(node, "role", "") in _HANDOFF_CONTROLS for node in naming):
        return True
    if "named" in fields and (asking or naming):
        return True
    heading = any(":" not in name and len(name.split()) <= 4 for name in map(_name, naming))
    return "bare" in fields and (bool(asking) or heading)


def human_handoff_reason(nodes: Sequence[Any]) -> str | None:
    """Detect a screen the human must handle (CAPTCHA > 2FA > password entry).

    Inspects only node names/roles + the secure-edit flag, never a field
    VALUE (AP-2). Conservative: a bare "password" word is not enough — a
    real password EDIT field or an explicit CAPTCHA/2FA phrase is required.
    Below the normal tree depth lies the content of a page, a mail list or an
    article: there the phrase must name a control, or stand beside a field that fits it.
    """
    nodes = [node for node in nodes or () if not getattr(node, "is_offscreen", False)]
    captcha = has_password_field = False
    for node in nodes:
        role, nm = getattr(node, "role", ""), _name(node)
        if _is_deep(node) and role not in _HANDOFF_CONTROLS:
            continue
        captcha |= any(c in nm for c in _CAPTCHA_CUES)
        has_password_field |= getattr(node, "is_password", False) or (
            role in EDITABLE_UIA_ROLES
            and (any(t in nm for t in _PASSWORD_FIELD_TOKENS) or bool(_SENHA_WORD.search(nm)))
        )
    if captcha:
        return "captcha challenge"
    if _is_two_factor(nodes):
        return "two-factor / one-time code"
    if has_password_field:
        return "login / password entry"
    return None


def clickable_labels(nodes: tuple, max_n: int = 28) -> list[str]:
    """Foreground clickable control names for the CLICKABLE ELEMENTS hint."""
    from dodaios.cu.text_sanitize import sanitize_clickable_label  # noqa: PLC0415

    names: list[str] = []
    for node in nodes or ():
        if not getattr(node, "enabled", True):
            continue
        if getattr(node, "role", "") not in CLICKABLE_UIA_ROLES:
            continue
        nm = sanitize_clickable_label(getattr(node, "name", "") or "")
        if nm and len(nm) <= 40 and nm not in names:
            names.append(nm)
        if len(names) >= max_n:
            break
    return names


def clickable_rects(
    nodes: tuple, max_n: int = 200,
) -> list[tuple[str, str, tuple[int, int, int, int]]]:
    """Enabled clickable elements WITH their bounding rects, as
    ``(name, role, (x, y, w, h))`` in screen input units.

    The rects come from the accessibility tree the snapshot already walks
    (UIA physical pixels / AX points / AT-SPI pixels — the same units the
    actuator clicks in, now that the process is per-monitor DPI aware).
    Unlike :func:`clickable_labels` this keeps NAMELESS elements too: an
    icon-only button has no label but its rect still anchors a click.
    """
    out: list[tuple[str, str, tuple[int, int, int, int]]] = []
    for node in nodes or ():
        if not getattr(node, "enabled", True):
            continue
        role = getattr(node, "role", "")
        if role not in CLICKABLE_UIA_ROLES:
            continue
        bounds = getattr(node, "bounds", None) or (0, 0, 0, 0)
        try:
            x, y, w, h = (int(v) for v in bounds)
        except (TypeError, ValueError):
            continue
        if w <= 0 or h <= 0:
            continue
        out.append(((getattr(node, "name", "") or "").strip(), role, (x, y, w, h)))
        if len(out) >= max_n:
            break
    return out


#: An element larger than this fraction of the capture area is a CONTAINER
#: (panel, document body) — snapping to its center would be a wrong-but-
#: plausible click far from the model's intent.
_SNAP_MAX_AREA_FRACTION = 0.15


def snap_point_to_element(
    x: int,
    y: int,
    clickables: list[tuple[str, str, tuple[int, int, int, int]]],
    *,
    capture_area: int,
    capture_rect: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, str] | None:
    """Snap a model-predicted point to the CENTER of the smallest clickable
    element whose rect contains it — or ``None`` (keep the raw point).

    Converts the vision model's job from "hit an exact pixel" to "point
    anywhere inside the right element": the residual 1-3% pointing error
    stops mattering, at zero added latency (the rects ride the snapshot that
    already runs in parallel with the capture). The SMALLEST containing rect
    wins (leaf over ancestor); rects above ``_SNAP_MAX_AREA_FRACTION`` of
    the capture area never snap (container trap). When ``capture_rect``
    (left, top, width, height) is given, an element whose center lies
    OUTSIDE it never snaps — a window-scoped capture must not let the
    accessibility tree push a click out of the window the model saw.
    Pure; never raises.
    """
    best: tuple[int, str, int, int] | None = None  # (area, label, cx, cy)
    max_area = max(1, int(capture_area * _SNAP_MAX_AREA_FRACTION))
    for name, _role, (rx, ry, rw, rh) in clickables or ():
        if not (rx <= x < rx + rw and ry <= y < ry + rh):
            continue
        area = rw * rh
        if area > max_area:
            continue
        cx, cy = rx + rw // 2, ry + rh // 2
        if capture_rect is not None:
            cl, ct, cw, ch = capture_rect
            if not (cl <= cx < cl + cw and ct <= cy < ct + ch):
                continue
        if best is None or area < best[0]:
            best = (area, name, cx, cy)
    if best is None:
        return None
    return (best[2], best[3], best[1])


# ---------------------------------------------------------------------------
# Async tree snapshots (best-effort; failures degrade to "cannot tell")
# ---------------------------------------------------------------------------

async def foreground_ui_snapshot(
    timeout_s: float = UIA_TIMEOUT_S,
    max_labels: int = 28,
    observation_guard: Callable[[], bool] | None = None,
) -> tuple[list[str], str, str | None, list[tuple[str, str, tuple[int, int, int, int]]]]:
    """One tree observation → (clickable labels, field-values hint, handoff
    reason, clickable rects). ``([], "", None, [])`` on any failure or a
    label-less surface — that empty path self-gates the loop back to raw
    pixel clicks (canvas apps expose no useful tree)."""
    if observation_guard is not None and not observation_guard():
        raise RuntimeError("foreground window changed before UI-tree observation")
    try:
        obs = await asyncio.wait_for(
            _get_ui_tree_source().observe(), timeout=timeout_s,
        )
    except Exception as exc:  # noqa: BLE001 — best-effort enumeration
        logger.debug("[cu] UI-tree snapshot failed (non-fatal): %s", exc)
        return [], "", None, []
    if observation_guard is not None and not observation_guard():
        raise RuntimeError("foreground window changed during UI-tree observation")
    nodes = tuple(getattr(obs, "nodes", ()) or ())
    return (
        clickable_labels(nodes, max_n=max_labels),
        field_values_hint(nodes),
        human_handoff_reason(nodes) or await _deep_handoff_reason(timeout_s),
        clickable_rects(nodes),
    )


async def _deep_handoff_reason(timeout_s: float) -> str | None:
    """The same question over the whole tree, before depth, name and node limits cut it.

    ``None`` when it cannot be read: the model then decides from the screenshot."""
    deep_nodes = getattr(_get_ui_tree_source(), "deep_nodes", None)
    if deep_nodes is None:
        return None
    try:
        return human_handoff_reason(await asyncio.wait_for(deep_nodes(), timeout=timeout_s))
    except Exception as exc:  # broad-except: an unreadable tree is "cannot tell", never a crash
        logger.debug("[cu] deep handoff walk failed (non-fatal): %s", exc)
        return None


async def verify_typed_text(typed: str) -> bool | None:
    """Fresh tree → :func:`typed_text_landed`. Any error → ``None``."""
    try:
        obs = await asyncio.wait_for(
            _get_ui_tree_source().observe(), timeout=UIA_TIMEOUT_S,
        )
    except Exception:  # noqa: BLE001
        return None
    return typed_text_landed(tuple(getattr(obs, "nodes", ()) or ()), typed)


async def verify_click_focus(name: str) -> bool | None:
    """Fresh tree → :func:`element_is_focused`. Any error → ``None``."""
    try:
        obs = await asyncio.wait_for(
            _get_ui_tree_source().observe(), timeout=UIA_TIMEOUT_S,
        )
    except Exception:  # noqa: BLE001
        return None
    return element_is_focused(tuple(getattr(obs, "nodes", ()) or ()), name)


async def verify_click_focus_point(
    x: int, y: int, *, capture_area: int | None = None,
) -> bool | None:
    """Is the element at ``(x, y)`` the focused control? Error → ``None``.

    Two evidence paths, positive-only, both cross-platform:

    1. Native point hit-test (UIA ``ElementFromPoint`` / AX element-at-
       position / AT-SPI ``getAccessibleAtPoint``) — depth- and pruning-
       independent, so it works even where the walked tree cannot reach the
       control (Chrome nests its omnibox below the walk depth).
    2. Fallback: scan the walked foreground tree
       (:func:`click_point_in_focused_element`).

    Container focus never counts (:data:`_FOCUS_CONTAINER_ROLES`), and a
    focused element larger than :data:`_FOCUS_MAX_AREA_FRACTION` of
    ``capture_area`` is a region, not a target (applied where bounds are
    known — the macOS/Linux hit-test reports no bounds yet and relies on
    the role deny-list). Runs ONLY on the click-miss path (no happy-path
    latency): the engine consults it before declaring a zero-pixel-change
    click a miss.
    """
    try:
        element = await asyncio.wait_for(
            asyncio.to_thread(_get_pointer_resolver().at, int(x), int(y)),
            timeout=UIA_TIMEOUT_S,
        )
    except Exception:  # noqa: BLE001 — hit-test is best-effort
        element = None
    if (
        element is not None
        and getattr(element, "focused", None) is True
        and str(getattr(element, "role", "") or "")
        not in _FOCUS_CONTAINER_ROLES
    ):
        bounds = getattr(element, "bounds", None) or (0, 0, 0, 0)
        area = max(0, int(bounds[2])) * max(0, int(bounds[3]))
        if (
            not capture_area
            or area == 0  # backend reports no bounds: role filter decides
            or area <= max(1, int(capture_area * _FOCUS_MAX_AREA_FRACTION))
        ):
            return True
    try:
        obs = await asyncio.wait_for(
            _get_ui_tree_source().observe(), timeout=UIA_TIMEOUT_S,
        )
    except Exception:  # noqa: BLE001
        return None
    return click_point_in_focused_element(
        tuple(getattr(obs, "nodes", ()) or ()), int(x), int(y),
        capture_area=capture_area,
    )


# ---------------------------------------------------------------------------
# Pixel-effect primitives
# ---------------------------------------------------------------------------

def regions_equal(
    a: tuple[tuple[int, int], bytes] | None,
    b: tuple[tuple[int, int], bytes] | None,
) -> bool | None:
    """Raw pre/post region comparison. ``None`` when either grab failed
    (cannot tell) — never turns a missing grab into a false miss."""
    if a is None or b is None:
        return None
    return a[0] == b[0] and a[1] == b[1]


def crop_raw(
    raw: tuple[tuple[int, int], bytes],
    rect: tuple[int, int, int, int],
    cx: int,
    cy: int,
    radius: int,
) -> tuple[tuple[int, int], bytes] | None:
    """Crop a square around screen point ``(cx, cy)`` out of a raw grab
    covering screen ``rect`` (left, top, width, height in input units).
    ``None`` when the point lies outside the grab. The grab's pixel size may
    differ from the rect (Retina: point rect, pixel grab) — the screen point
    resolves into grab pixels through the ONE central translation
    (:class:`dodaios.cu.geometry.CoordinateMapper`), never hand-rolled math.
    Pure PIL, no re-grab — one grab yields both the local and the global
    effect signal."""
    from dodaios.cu.geometry import CoordinateMapper  # noqa: PLC0415

    (w, h), rgb = raw
    rl, rt, rw, rh = rect
    if rw <= 0 or rh <= 0:
        return None
    try:
        mapper = CoordinateMapper(
            capture_left=rl, capture_top=rt,
            capture_width=rw, capture_height=rh,
            image_width=w, image_height=h,
        )
    except ValueError:  # aspect mismatch: this grab is not of this rect
        return None
    if not mapper.contains_screen(int(cx), int(cy)):
        return None
    px, py = mapper.screen_to_image(int(cx), int(cy))
    from PIL import Image  # noqa: PLC0415

    # Radius in input units -> grab pixels (uniform capture scale).
    r = max(1, int(radius * w / rw))
    left = max(0, px - r)
    top = max(0, py - r)
    right = min(w, px + r)
    bottom = min(h, py + r)
    img = Image.frombytes("RGB", (w, h), rgb).crop((left, top, right, bottom))
    return ((img.width, img.height), img.tobytes())


def screen_drifted(
    reference: tuple[tuple[int, int], bytes] | None,
    current: tuple[tuple[int, int], bytes] | None,
) -> bool:
    """Has the screen visibly changed between two raw grabs? Used as the
    pre-execution check: acting on coordinates from a frame the screen has
    since departed from is a guess. Unknown (failed grab) counts as NOT
    drifted — refusing to act on an unreadable-but-fine screen would stall
    missions on hosts where region grabs are flaky."""
    if reference is None or current is None:
        return False
    from dodaios.cu.capture import frames_differ  # noqa: PLC0415

    return frames_differ(reference, current)
