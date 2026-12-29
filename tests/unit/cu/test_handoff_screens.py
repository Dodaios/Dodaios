"""A login, one-time-code or CAPTCHA screen ends the mission before any model call or input."""
from types import SimpleNamespace as NS

import pytest

import dodaios.cu.engine as eng
import dodaios.cu.verify as verify
from dodaios.vision.uia_tree import UIATreeSource, _flatten
from tests.unit.cu import test_engine_loop as base
from tests.unit.cu.test_engine_loop import FakeBrain, FakeExecutor, _ctx, _run

patched = base.patched


def _el(role, name="", kids=(), pw=False, aid=""):
    return NS(
        control_type=role, name=name, automation_id=aid, enabled=True, is_offscreen=False,
        rectangle=NS(left=10, top=20, right=110, bottom=60), iface_value=None,
        element=NS(CurrentIsPassword=pw, CurrentHasKeyboardFocus=False),
        children=lambda: list(kids),
    )


def _page(leaves, depth=3):
    for _ in range(depth - 1):
        leaves = [_el("Group", "", leaves)]
    return _el("Window", "Sign in", leaves)


PASSWORD = _el("Edit", "Password", pw=True, aid="pw")
SCREENS = {
    "password in a web page": _page([PASSWORD], 10),
    "password next to 160 links": _page(
        [PASSWORD, *(_el("Hyperlink", f"link {i}") for i in range(160))]
    ),
    "one-time code, en": _page([_el("Text", "Enter the 6-digit code we sent to your phone")]),
    "one-time code, de": _page([_el("Text", "Gib den Bestätigungscode ein")]),  # i18n-allow
    "one-time code, es": _page([_el("Text", "Introduce el código de verificación")]),  # i18n-allow
    "captcha, de": _page([_el("CheckBox", "Ich bin kein Roboter")]),  # i18n-allow
    "web page, authentication code": _page(
        [_el("Text", "Two-factor authentication"), _el("Edit", "Authentication code")], 12
    ),
    "web page, 2-step": _page(
        [_el("Text", "2-Step Verification"), _el("Edit", "Enter the code")], 12
    ),
    "web page, one field per digit": _page(
        [
            _el("Text", "Enter the 6-digit code we sent to your phone"),
            *(_el("Edit", f"Digit {i}") for i in range(1, 7)),
        ],
        12,
    ),
    "web page, fields without a label": _page(
        [_el("Text", "Enter the 6-digit code we sent to your phone"), *[_el("Edit")] * 6], 12
    ),
    "web page, de": _page(
        [_el("Text", "Bestätigung in zwei Schritten"), _el("Edit", "Code")], 12  # i18n-allow
    ),
    # The words of the request, then the label of its field ("" is a field without one).
    **{
        f"web page, {text}, {label}": _page(
            [_el("Text", text), *[_el("Edit", label)] * count], 12
        )
        for text, label, count in (
            ("Bestätigung in zwei Schritten", "Code eingeben", 1),  # i18n-allow
            ("Gib den 6-stelligen Code ein", "", 6),  # i18n-allow
            ("Bitte geben Sie die TAN ein", "TAN", 1),  # i18n-allow
            ("Wir haben einen Code an deine E-Mail-Adresse geschickt", "", 1),  # i18n-allow
            ("Verificação em duas etapas", "Digite o código", 1),  # i18n-allow
            ("Verificação em duas etapas", "Inserir código", 1),  # i18n-allow
            ("Digite o código de 6 dígitos", "", 1),  # i18n-allow
            ("Verificación en dos pasos", "Ingresa el código", 1),  # i18n-allow
            ("Introduzca el código que le hemos enviado", "", 1),  # i18n-allow
            ("Enter the 6-digit code from your authenticator app", "", 1),
            ("Enter the code from your Steam Mobile App", "", 5),
            ("请输入验证码", "", 1),  # i18n-allow
            ("Two-factor authentication", "XXXXXX", 1),
            # The label is the request, or the page writes it another way.
            ("Welcome back", "Enter the code from your text message", 1),
            ("Gib den 6-stelligen Code ein", "Gib den 6-stelligen Code ein", 1),  # i18n-allow
            ("Enter the one-time password sent to your phone", "", 1),
            ("We\u2019ve sent a 6-character code to m***@example.com", "", 1),
            ("Enter the 6-digit code we sent to your phone", "SMS-Code", 1),
            ("Enter the 6-digit code we sent to your phone", "1-6", 6),
            ("Enter your one-time password", "", 1),
            ("Enter a backup code", "Backup code", 1),
            ("Enter the 10-digit code we sent to your phone", "", 1),
            ("A text message with a 6-digit verification code was just sent to you", "G-", 1),
            ("To continue, enter the code we sent to the number ending in 1234", "", 6),
            ("Bitte geben Sie den per SMS gesendeten Code ein", "", 1),  # i18n-allow
            ("Bitte bestätigen Sie mit Ihrer pushTAN", "TAN", 1),  # i18n-allow
            ("Te hemos enviado un código por SMS", "Código", 1),  # i18n-allow
            ("Enter an MFA code to complete sign-in", "MFA code", 1),
            ("Enter Discord Auth Code", "6-digit authentication code", 1),
            ("Code sent to +44 7700 900123", "", 6),
            ("We sent a code to me@example.com. Enter this code to continue.", "", 6),
            ("Enter the code from your authenticator app.", "Code from app", 1),
            ("Bitte geben Sie die in der S-pushTAN-App angezeigte TAN ein", "TAN", 1),  # i18n-allow
        )
    },
}
#: The same words without a field that asks for the code.
ORDINARY = {
    "article": [_el("Text", "Two-factor authentication explained"), _el("Edit", "Search")],
    "mail": [_el("Text", "Your verification code is 123456"), _el("Edit", "Search mail")],
    "account": [
        _el("Text", "Two-factor authentication: off"),
        *(_el("Edit", label) for label in ("Postal code", "Promo code", "Country code")),
    ],
    "shop": [_el("Text", "Your order"), _el("Edit", "Code")],
    "shop with a hint": [
        _el("Text", "Turn on two-step verification for safer shopping"), _el("Edit", "Code")
    ],
    "voucher": [_el("Text", "Enter the code from your voucher"), _el("Edit")],
    "address": [_el("Text", "Enter the 5-digit ZIP code"), _el("Edit")],
    "profile": [_el("Text", "Two-factor authentication: off"), *[_el("Edit")] * 4],
    "card": [
        _el("Text", "Enter the 3-digit security code on the back of your card"),
        *(_el("Edit", label) for label in ("Card number", "Expiry date", "Security code")),
    ],
    "card, de": [
        *(_el("Edit", label) for label in ("Kartennummer", "Sicherheitscode")),  # i18n-allow
    ],
    "card, split date": [
        *(_el("Edit", label) for label in ("Number", "Month", "Year", "Security code")),
    ],
    "ticket": [_el("Text", "As a user I enter the code from my phone"), _el("Edit")],
    "card, short labels": [
        *(_el("Edit", label) for label in ("Card No.", "Exp", "Security code")),
    ],
    "gift card": [
        _el("Text", "Enter the 16-digit card number and 4-digit PIN"),
        *(_el("Edit", label) for label in ("Card number", "PIN")),
    ],
    "card, name": [_el("Edit", "Cardholder name"), _el("Edit", "Security code")],
    "airline": [
        _el("Text", "Enter the 6-character confirmation code from your e-mail"),
        *(_el("Edit", label) for label in ("Confirmation code", "Last name")),
    ],
    # There is a code for everything.
    **{
        text: [_el("Text", text), _el("Edit", label)]
        for text, label in (
            ("Enter the referral code your friend sent you", "Code"),
            ("Enter the invite code from the e-mail", "Code"),
            ("We sent a 10% code to your e-mail. Enter it at checkout.", "Code"),
            ("Enter the 8-digit tracking code", ""),
            ("Enter the 6-digit game PIN shown on the screen", ""),
            ("Enter the 25-character code from the e-mail", ""),
            ("Gib den 16-stelligen Code aus der E-Mail ein", ""),  # i18n-allow
            ("Gib den Empfehlungs-Code ein, den man dir geschickt hat", "Code"),  # i18n-allow
            ("Introduce el código de invitación que te enviamos", "Código"),  # i18n-allow
        )
    },
}

#: Talk about a code above a box to write in, in a page and in a native window.
TALK = [
    "Hi, we sent the code to your team yesterday, can you review?",
    "We sent the code to the reviewers",
    "We sent you the code of conduct by email",
    "Your code is 481920. We sent it because you signed in on a new device.",
    "Story: user can enter the code sent by SMS",
    "Enter the 3-digit code on the back of your card",
    "Hallo, wir haben den Code gestern an dein Team geschickt",  # i18n-allow
    "Hola, ya te enviamos el código fuente por correo",  # i18n-allow
]


def _show(monkeypatch, screen):
    def walk(depth, _filter):
        out = []
        _flatten(screen(), depth=0, max_depth=depth, parent_index=-1, out=out)
        return "Sign in", 4, out

    source = UIATreeSource(traverser=walk, monitor_bounds=(0, 0, 1920, 1080))
    monkeypatch.setattr(verify, "_UI_TREE_SOURCE", source)
    monkeypatch.setattr(eng, "foreground_ui_snapshot", verify.foreground_ui_snapshot)


@pytest.mark.parametrize("name", list(SCREENS))
async def test_screen_is_handed_to_the_person(name, patched, monkeypatch):
    _show(monkeypatch, lambda: SCREENS[name])
    brain = FakeBrain(['{"action":"type","text":"123456"}', '{"action":"fail","reason":"end"}'])
    executor = FakeExecutor()
    await _run(_ctx(brain, executor))
    assert not brain.calls and not executor.calls


@pytest.mark.parametrize("name", list(ORDINARY))
async def test_a_page_that_only_talks_about_codes_goes_on(name, patched, monkeypatch):
    _show(monkeypatch, lambda: _page(ORDINARY[name], 12))
    brain = FakeBrain(['{"action":"fail","reason":"end"}'])
    await _run(_ctx(brain, FakeExecutor()))
    assert brain.calls


@pytest.mark.parametrize("depth", [3, 12])
@pytest.mark.parametrize("text", TALK)
async def test_a_message_about_a_code_goes_on(text, depth, patched, monkeypatch):
    _show(monkeypatch, lambda: _page([_el("Text", text), _el("Edit")], depth))
    brain = FakeBrain(['{"action":"fail","reason":"end"}'])
    await _run(_ctx(brain, FakeExecutor()))
    assert brain.calls


@pytest.mark.parametrize(
    "opens",
    ['{"action":"key","keys":["enter"]}', '{"action":"type","text":"someone@example.com\\n"}'],
)
async def test_a_batch_does_not_type_into_a_login_it_just_opened(patched, monkeypatch, opens):
    now = [_page([_el("Button", "Next")])]
    _show(monkeypatch, lambda: now[0])

    class Opens(FakeExecutor):
        async def execute(self, tool, args, **kw):
            now[0] = _page([PASSWORD])
            return await super().execute(tool, args, **kw)

    executor = Opens()
    batch = f'[{opens},{{"action":"type","text":"hunter2"}}]'
    await _run(_ctx(FakeBrain([batch]), executor))
    assert len(executor.calls) == 1 and "hunter2" not in str(executor.calls)
