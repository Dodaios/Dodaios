"""The one browser step a person confirms: the click that commits something.

Reading, searching, navigating and filling a form run without a card. What
asks is the control that finally cancels, buys, books, sends, deletes or
publishes: the browser works up to it, the person sees what exactly is about
to be clicked and where, and a yes runs exactly that click.

The decision is made from the control itself (its own label, its tag, and the
question of the dialog or form around it), which the browser worker reads from
the page (``commit_target.py``). It is never made from the wording of the task: a task
that says "do not book anything" is a read, and a keyword in it used to gate
the whole run before it started.

Pure functions, no IO: the action bridge (``bridge.py``) asks them once per
proposed action.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Final
from urllib.parse import urldefrag, urljoin, urlsplit

from .chinese_labels import in_english
from .commit_target import pressed_key, typed_text

__all__ = [
    "COMMIT_VERB",
    "CommitMemory",
    "CommitStep",
    "PAYMENT_KIND",
    "blocker_hint",
    "commit_step",
    "link_address",
    "payment_step",
    "unreadable_press",
]

#: The verb the agent's approval rules see for a committing click
#: (``core:browser:commit`` in ``always_allow`` / ``require_approval``).
COMMIT_VERB: Final[str] = "commit"

#: The label the worker gives an Enter key in a message box (``commit_target.py``).
KEY_LABEL: Final[str] = "Enter"
#: The kind of step that types a card or bank account into a page (``payment_step``).
PAYMENT_KIND: Final[str] = "payment_details"
#: Actions that type text into a field.
_INPUTS: Final[frozenset[str]] = frozenset({"input", "input_text"})

#: Browser actions that press a control or submit what is focused.
_CLICKS: Final[frozenset[str]] = frozenset(
    {"click", "click_element", "click_element_by_index", "submit", "browser_window_click"}
)
#: Controls a click only puts the cursor in, toggles or opens: page work without a label.
_FIELD_TAGS: Final[frozenset[str]] = frozenset({"input", "textarea", "select", "option", "label"})
#: The same drawn by the page: a control that only sets a choice, a rich-text editor.
_CHOICES: Final[frozenset[str]] = frozenset(
    {"checkbox", "switch", "radio", "tab", "option", "combobox", "textbox", "searchbox"}
)
#: What stands inside these is not part of the page: their own label says nothing about it.
_FRAME_TAGS: Final[frozenset[str]] = frozenset({"iframe", "frame", "object", "embed"})
#: Entries of a list, by tag or role: a click opens the mail, the ticket or the day.
_ENTRIES: Final[frozenset[str]] = frozenset(
    {"row", "listitem", "gridcell", "cell", "article", "option", "treeitem", "li", "tr", "td"}
)
#: An entry or a question of up to so many words may be a button ("Cancel my subscription").
_BUTTON_WORDS: Final[int] = 4

#: A help question, which opens its answer. "Place order. Need help?" is a button.
_HELP: Final[re.Pattern[str]] = re.compile(
    r"^\W*(how|what|why|when|where|which|who|can|could|do|does|did|is|are|should|may|must|"
    r"will|wie|was|warum|wann|wo|welche[rs]?|kann|darf|muss|ist|sind|wird|"  # i18n-allow
    r"cómo|qué|por qu[eé]|cuándo|dónde|puedo|debo|"  # i18n-allow: page labels
    r"como|o que|quando|onde|posso|devo)\b.*\?$",  # i18n-allow: page labels
    re.I,
)
#: Labels that back out of something; never a commit, whatever surrounds them.
_DISMISS: Final[re.Pattern[str]] = re.compile(
    r"^(cancel|close|back|no|not now|never mind|dismiss|skip|go back|keep (my )?"
    r"(subscription|membership|plan)|"
    r"abbrechen|schließen|zurück|nein|nicht jetzt|später|überspringen|"  # i18n-allow
    r"abo behalten|mitgliedschaft behalten|"  # i18n-allow: page labels
    r"cancelar|cerrar|fechar|volver|voltar|não|"  # i18n-allow
    r"ahora no|agora não|omitir|ignorar|saltar)$",  # i18n-allow
    re.I,
)

#: The word that backs out of a dialog, and is the yes to "Close your account?".
_CLOSE: Final[re.Pattern[str]] = re.compile(
    r"^(close|schlie(ß|ss)en|cerrar|fechar|encerrar)$", re.I  # i18n-allow: page labels
)

#: Currencies as a page writes them. The rarer codes count in capitals only
#: ("500 MAD"), and "TRY 3" or "PEN 3" in front of a number is no money.
_SIGN: Final[str] = r"[$€£¥₹₩₽₺₴₪₫₱₦₸฿₿]"
_CODE: Final[str] = (
    r"(?:usd|eur|gbp|chf|brl|cny|rmb|btc|eth|(?-i:AUD|CAD|NZD|HKD|SGD|TWD|JPY|KRW|INR|PKR|BDT|LKR|"
    r"THB|IDR|MYR|VND|PLN|CZK|HUF|RON|BGN|SEK|NOK|DKK|ISK|RUB|UAH|ILS|AED|SAR|QAR|KWD|EGP|ZAR|"
    r"NGN|KES|GHS|MXN|ARS|CLP|UYU|BOB|USDT|USDC))"
)
#: The whole number, so the card says "$500.00" and not "$5".
_NUMBER: Final[str] = r"(?:\d{1,3}(?: \d{3}){1,3}|\d)(?:[\d.,]{0,14}\d)?"
_AMOUNT: Final[str] = (
    rf"(?:(?:{_SIGN}|\b(?:{_CODE}|rs\.?|kr\.?))[ :)]{{0,3}}{_NUMBER}|"
    rf"{_NUMBER}[.,]?-{{0,2}} ?(?:{_SIGN}|[万亿萬億]?[元圓](?![素旦宵件])|(?:{_CODE}|"  # i18n-allow
    r"(?-i:TRY|TL|MAD|PEN|COP|PHP)|euros?|dollars?|pounds?|pesos|reais|soles|rupees|yen|yuan|"
    r"francs|franken|kr|kronor|kroner|kronen|zł|złotych)\b))"
)
_SUM: Final[re.Pattern[str]] = re.compile(_AMOUNT, re.I)
#: Money steps are named by a verb and what it moves ("release the transfer",
#: "Zahlung freigeben"), so the two lists are combined instead of listing pairs.  # i18n-allow
_DO: Final[str] = (
    r"(?:approve|authori[sz]e|confirm|make|submit|complete|finali[sz]e|finish|release|schedule|"
    r"send|place|execute|process|initiate|sign|"
    r"realizar|efectuar|efetuar|finalizar|confirmar|enviar|hacer|fazer|autorizar|"  # i18n-allow
    r"aprobar|aprovar|completar|concluir|tramitar|ejecutar|executar|"  # i18n-allow
    r"procesar|processar|emitir)"  # i18n-allow
)
_DO_DE: Final[str] = (
    r"(?:freigeben|bestätigen|senden|absenden|abschicken|ausführen|"  # i18n-allow: page labels
    r"abschließen|aufgeben|abgeben|auslösen|tätigen|veranlassen|vornehmen|"  # i18n-allow
    r"genehmigen|autorisieren|durchführen|erteilen|anweisen)"  # i18n-allow: page labels
)
_TRANSFER: Final[str] = (
    r"(?:payment|payout|transfer|transaction|withdrawal|deposit|funds|money|"
    r"pago|pagamento|transferencia|transferência|transacción|transação|"  # i18n-allow
    r"retiro|retirada|saque|depósito|giro|dinero|dinheiro)"  # i18n-allow: page labels
)
_PURCHASE: Final[str] = (
    r"(?:order|purchase|bid|trade|donation|"
    r"compra|pedido|encomenda|puja|lance|donación|doação)"  # i18n-allow: page labels
)
#: "Complete payment" pays. Any other noun after it makes it something else
#: ("Complete payment details", "Submit payment button is grey").
_ITSELF: Final[str] = (
    rf"s?\b(?! (?!{_AMOUNT}|\d|[a-z]+_\w|(?:now|today|again|anyway|immediately|securely|"
    r"online|requests?|runs?|batch|orders?|of|for|to|from|in|on|at|with|via|by|using|and|or|before|after|"
    r"until|then|when|if|as|is|are|will|"
    r"jetzt|ahora|agora|de|del|do|da|por|para|a|al|ao|con|com|y|e)\b(?!-))\w)"  # i18n-allow
)
#: The same behind a German verb, which ends the label or the sentence.
_LAST: Final[str] = r"\b(?! (?!und\b|oder\b)\w)"  # i18n-allow: page labels
_OF_IT: Final[str] = r"(?:(?:die|den|das|eine|diese|meine|deine|ihre|sepa)[ -])?"  # i18n-allow

#: The account itself, not something in it ("a photo from your account") or about it.
_THE_ACCOUNT: Final[str] = (
    r"account\b"
    r"(?! (?:manager|team|settings|roles?|type|name|number|details|info|page|link|request)\b)"
)
_ACCOUNT: Final[str] = (
    rf"((?!(?:from|of|in|on|to|for|with|and|or)\b)\w+ ){{0,3}}{_THE_ACCOUNT}"
)

#: Deeds named by a verb and what it moves. In a text they may stand anywhere
#: (``_IN_TEXT``); a button starts with its deed (``_ON_BUTTON``), while a subject, a
#: title or an entry only talks about one ("Reminder: confirm your payment").
_NAMED: Final[tuple[tuple[str, str], ...]] = (
    (
        "close_account",
        rf"(?:close|delete|deactivate|terminate|cancel) {_ACCOUNT}|"
        r"(?:remove|erase) (?:\w+ ){0,3}account$|"
        rf"{_OF_IT}(?:konto|account) (?:\w+ ){{0,2}}"  # i18n-allow: page labels
        r"(?:löschen|schlie(?:ß|ss)en|kündigen|deaktivieren|auflösen|entfernen)\b|"  # i18n-allow
        r"(?:eliminar|borrar|cerrar|cancelar|desactivar|"  # i18n-allow: page labels
        r"apagar|encerrar|excluir|deletar|remover|fechar) "  # i18n-allow: page labels
        r"(?:\w+ ){0,2}c(?:uenta|onta)\b",  # i18n-allow: page labels
    ),
    (
        "authorize",
        r"(?<!\S)(?<!not )(?<!n't )(?<!never )(?:authori[sz]e|autorizar)\b",  # i18n-allow
    ),
    (
        "transfer",
        rf"{_DO} (?:(?!de )[\w-]+ ){{0,2}}{_TRANSFER}{_ITSELF}|"
        rf"{_OF_IT}(?:zahlung|überweisung|transaktion|auszahlung|einzahlung|"  # i18n-allow
        rf"lastschrift|geld) (?:(?:von |über )?{_AMOUNT} |\w+ )?{_DO_DE}{_LAST}|"  # i18n-allow
        rf"{_AMOUNT}.*\bsenden{_LAST}|"  # i18n-allow: page labels
        rf"(?:\S+ )?(?:auszahlen|einzahlen|guthaben aufladen){_LAST}",  # i18n-allow: page labels
    ),
    (
        "buy",
        r"(?:place|confirm|submit|complete|finish) (?:\w+ )?checkout\b|"
        rf"pay (?:in full|securely|with|bill|invoice)\b|pay\b.*{_AMOUNT}|"
        rf"{_DO} (?:(?!de )[\w-]+ ){{0,2}}{_PURCHASE}{_ITSELF}|"
        rf"{_OF_IT}(?:bestellung|(?:ein)?kauf|gebot|spende|auftrag|order|"  # i18n-allow
        rf"abo|abonnement) (?:\w+ )?{_DO_DE}{_LAST}|"  # i18n-allow: page labels
        # Alone or in small letters it is the verb; "Alle Zahlen" are numbers.  # i18n-allow
        rf"^zahlen$|(?:(?:mit|per|in|auf|bei) .+|rechnung|betrag|"  # i18n-allow: page labels
        rf"{_AMOUNT}(?: \w+)?) (?-i:zahlen|ZAHLEN)$",  # i18n-allow: page labels
    ),
    ("book", r"(?:confirm|complete|finish|submit) (?:\w+ )?(?:booking|reservation)$"),
)
#: What may lead to the deed on a button: "Review and confirm payment", "Proceed to pay".
_START: Final[str] = (
    r"(?:(?:(?:i|sign|log) )?\w+ (?:and|&|und|y|e) |"  # i18n-allow: page labels
    r"(?:proceed|continue|click(?: here)?|tap|slide|swipe) to )?"
)

#: What a committing control says, by kind. English verbs must open the label
#: ("Send", "Buy now"); a phrase or a German verb may stand anywhere in it
#: ("Abo kündigen"), because German puts the verb last.  # i18n-allow
_KINDS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        # Before "delete" and "cancel": no rule covers ending the account itself
        # (``action_policy.commit_severity``).
        "close_account",
        re.compile(
            rf"\b(close|delete|deactivate|terminate|cancel) (my |your |the )?{_THE_ACCOUNT}|"
            r"\b(konto|account) (löschen|schließen|kündigen|deaktivieren)\b|"  # i18n-allow
            r"\b(eliminar|borrar|cerrar|desactivar|apagar|encerrar) "  # i18n-allow
            r"(mi |tu |la |a |a minha )?c(uenta|onta)\b",  # i18n-allow
            re.I,
        ),
    ),
    (
        # Granting a site or app access to the person's account (an OAuth
        # consent screen) is covered by no rule.
        "authorize",
        re.compile(
            r"^(allow|grant|erlauben|zulassen|permitir|conceder)"  # i18n-allow: page labels
            r"( (and|und|y|e) .*)?$|"
            r"^(allow|grant|approve|permitir|conceder) (all |full |the |el |o )?"  # i18n-allow
            r"(access|permissions?|acceso|acesso|permisos?|permiss(ão|ões))\b|"  # i18n-allow
            r"\b(permitir|conceder) (el |o )?ac(ceso|esso)\b|"  # i18n-allow: page labels
            r"\bautorisieren\b|"  # i18n-allow: a page label
            r"\b(zugriff|berechtigung(en)?) (erlauben|gewähren|erteilen|zulassen)\b",  # i18n-allow
            re.I,
        ),
    ),
    (
        # Before "send": no rule covers a money transfer, one can cover a message.
        "transfer",
        re.compile(
            r"^(transfer|wire|transferir)\b|"  # i18n-allow
            r"^(withdraw|sacar)( (now|all|ahora|agora))?$|"  # i18n-allow
            r"^(withdraw|add) (money|funds)\b|"
            r"^(send|withdraw|top up|deposit|enviar|sacar)\b.*"  # i18n-allow: page labels
            rf"{_AMOUNT}|\bsend (money|payment|funds)\b|"
            r"\bconfirm (the )?(transfer|payment)\b|"
            r"\b(überweisen|überweisung (ausführen|bestätigen|absenden)|"  # i18n-allow
            r"geld senden|enviar (dinero|dinheiro|pago|pagamento)|"  # i18n-allow: page labels
            r"confirmar (la |a )?(transferencia|transferência|pago|pagamento))\b",  # i18n-allow
            re.I,
        ),
    ),
    (
        "cancel",
        re.compile(
            r"\b(cancel|end|terminate|stop)\b.{0,30}\b(subscription|membership|plan|trial|"
            r"order|booking|reservation|contract|renewal|auto-?renew\w*)\b|^unsubscribe\b|"
            r"\b(kündigen|kündigung|abbestellen|stornieren|abo beenden|"  # i18n-allow
            r"mitgliedschaft beenden|"  # i18n-allow: page labels
            r"(cancelar|anular)\b.{0,30}\b(suscripción|suscripcion|"  # i18n-allow
            r"subscrição|subscricao|membresía|pedido|encomenda|reserva|"  # i18n-allow
            r"contrato|plan|plano))\b",  # i18n-allow
            re.I,
        ),
    ),
    (
        "buy",
        re.compile(
            r"^(buy|purchase|pay|subscribe|upgrade|donate|checkout|order|"
            r"comprar|pagar|suscribir[sm]e|subscrever|donar|doar|"  # i18n-allow
            r"finalizar compra|hacer pedido)\b|"  # i18n-allow
            r"(\band|&|\bund|\by|\be) (pay|buy|order|zahlen|pagar|comprar)"  # i18n-allow
            r"( (now|securely|jetzt|ahora|agora))?"  # i18n-allow: page labels
            rf"( (with|mit|con|com) .*|\W*{_AMOUNT}.*)?\W*$|"  # i18n-allow: page labels
            r"^(click|tap|slide|swipe|hold|press) to (pay|buy)\b|"
            r"^renew (my |your )?(subscription|membership|plan)\b|"
            r"^(sell|swap|bid|invest|vender|pujar|"  # i18n-allow: page labels
            r"verkaufen|bieten|investieren)( (now|all|tokens?|jetzt|ahora|agora))?$|"  # i18n-allow
            rf"^(sell|swap|bid|trade|invest|renew|give)\b.*{_AMOUNT}|"
            rf"^(join|unlock|rent|tip)\b.* (for|at) {_AMOUNT}|"
            r"\b(place|complete) (your |the |my )?order\b|"
            r"\bcomplete (your |the |my )?purchase\b|"
            r"^assinar( agora)?$|\bfechar (o )?pedido\b|"  # i18n-allow: page labels
            r"\b(buy now|pay now|order now|"
            r"start (your |my )?((free )?trial|subscription|membership)|"
            r"comprar ahora|comprar agora|pagar ahora|pagar agora|"  # i18n-allow
            r"realizar pedido|finalizar encomenda)\b|"  # i18n-allow
            r"\b(jetzt verkaufen|"  # i18n-allow: a page label
            r"kaufen|bezahlen|zahlungspflichtig|kostenpflichtig|bestellen|"  # i18n-allow
            r"abonnieren|spenden)\b",  # i18n-allow: page labels
            re.I,
        ),
    ),
    (
        "book",
        re.compile(
            r"^(book|reserve|reservar)\b|\b(buchen|reservieren)\b", re.I  # i18n-allow
        ),
    ),
    (
        "send",
        re.compile(
            r"^(send|submit|reply|enviar|responder)\b|"  # i18n-allow
            r"\b(senden|absenden|abschicken|antworten)\b",  # i18n-allow
            re.I,
        ),
    ),
    (
        "publish",
        re.compile(
            r"^(post|publish|tweet|share|publicar|compartir|partilhar)\b|"  # i18n-allow
            r"\b(posten|veröffentlichen|teilen)\b",  # i18n-allow
            re.I,
        ),
    ),
    (
        "delete",
        re.compile(
            r"^(delete|remove|erase|deactivate|eliminar|borrar|"  # i18n-allow
            r"apagar|remover|excluir|desactivar|desativar)\b|"  # i18n-allow
            r"\b(löschen|entfernen|deaktivieren)\b",  # i18n-allow
            re.I,
        ),
    ),
    (
        "accept",
        re.compile(
            r"^(accept|agree|i agree|sign up|register|create (an |my )?account|"
            r"aceptar|aceitar|registrarse|registar|crear cuenta|criar conta)\b|"  # i18n-allow
            r"\b(akzeptieren|zustimmen|registrieren|konto erstellen)\b",  # i18n-allow
            re.I,
        ),
    ),
)
_IN_TEXT: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    *((kind, re.compile(rf"\b(?:{deed})", re.I)) for kind, deed in _NAMED), *_KINDS,
)
_ON_BUTTON: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    # Whatever follows: a button may have a second line ("Delete account / Details below").
    ("close_account", re.compile(
        r"\b(close|delete|deactivate|terminate|cancel) (my |your |the )?account\b", re.I
    )),
    *((kind, re.compile(rf"^{_START}(?:{deed})", re.I)) for kind, deed in _NAMED), *_KINDS,
)
#: Words that are a deed and a thing. "📦 Order now" buys; any other word behind it makes
#: it the thing: "📦 Order history", "🏷 Order by price", "💸 Transfer limits". In Portugal
#: "Transferir" also downloads.  # i18n-allow
_THING: Final[str] = (
    r"\W*(?:order|purchase|checkout|upgrade|transfer|transferir|wire|book|post|share|reply)\b"
    rf"(?!\W*$|\W+(?:{_AMOUNT}|(?:now|today|again|online|securely|a|an|the|my|your|this|it|all|"
    r"for|from|to|with|via|and|pay|money|funds|cash|balance|tickets?|plan|subscription|"
    r"membership|account|dinero|dinheiro|fondos|fundos|saldo|ahora|agora|para)\b))"  # i18n-allow
)
#: What may stand in front of the verb: "Yes, delete it", "Permanently delete", a
#: picture or a price ("→ Buy", "$5 · Pay"). A plus or a box to tick means a new entry.
_LEAD: Final[re.Pattern[str]] = re.compile(
    rf"^([^\w+¿☐☑✓✔□$€£¥]+(?!{_THING})|{_AMOUNT}\W+(?=(?!senden)\w+( now)?$)|"
    r"(1|one)[- ](tap|click)\b\W*|"
    r"(yes|ok|okay|i understand|now|permanently|really|securely|safely|"
    r"ja|jetzt|sicher|endgültig|dauerhaft|unwiderruflich|"  # i18n-allow: page labels
    r"sí|si|sim|ahora|agora|"  # i18n-allow: page labels
    r"definitivamente|permanentemente)\b\W*((and|und|y|e)\b\W*)?)+",  # i18n-allow: page labels
    re.I,
)
#: Opening an account of the person's own; it gives nobody access to one.
_SIGN_UP: Final[re.Pattern[str]] = re.compile(
    r"sign up|regist|(create|crear|criar) .*(account|cuenta|conta)|konto erstellen",  # i18n-allow
    re.I,
)

_REPLY: Final[re.Pattern[str]] = re.compile(
    r"^(reply|responder)\b|\bantworten\b", re.I  # i18n-allow: page labels
)
#: "Book now" often leads to the next page; "Complete booking" is the last step.
_DO_IT: Final[re.Pattern[str]] = re.compile(r"^(confirm|complete|finish|submit)\b", re.I)
#: A button that sends what somebody wrote; "Submit" sends a form.
_LETTER: Final[re.Pattern[str]] = re.compile(
    r"^(send|reply|enviar|responder)\b|\b(senden|antworten)\b", re.I  # i18n-allow: page labels
)

#: A yes and nothing else.
_YES: Final[re.Pattern[str]] = re.compile(r"^(yes|ok|okay|ja|sí|si|sim)\b", re.I)  # i18n-allow
#: A plain yes, or a word that only says "go on": it commits what the text around it is about.
_AFFIRM: Final[re.Pattern[str]] = re.compile(
    r"^(yes|ok|okay|approve|i understand|ja|genehmigen|freigeben|sí|si|aprobar|sim|"  # i18n-allow
    r"aprovar)\b|"
    r"^(proceed|go|do it|sure|i(['’]m| am) sure|finish|finali[sz]e|complete|execute|release|sign|"
    r"renew|let['’]s go|looks good|"
    r"fortsetzen|ausführen|abschließen|fertigstellen|los|einverstanden|"  # i18n-allow: page labels
    r"proceder|adelante|hacerlo|finalizar|terminar|completar|de acuerdo|"  # i18n-allow: page labels
    r"prosseguir|concluir|executar)( ahead| anyway| now| jetzt| ahora| agora)?\W*$",  # i18n-allow
    re.I,
)
#: "Submit" with what it hands in is no last step of a payment.
_HANDS_IN: Final[re.Pattern[str]] = re.compile(
    r"\b(issue|ticket|comment|review|application|feedback|answer|post|message|question|report|"
    r"response|assignment|quiz|survey|vote|rating|entry|story|article|idea|suggestion|"
    r"return|request|approval|claim|"
    r"bewerbung|kommentar|bewertung|antwort|nachricht|umfrage|(an)?frage|"  # i18n-allow
    r"solicitud|comentario|comentário|respuesta|resposta|mensaje|mensagem)\b",  # i18n-allow
    re.I,
)
#: "Confirm" is a commit by its own meaning, with or without a dialog.
_CONFIRM: Final[re.Pattern[str]] = re.compile(
    r"^(confirm|confirmar|bestätigen)\b|\bbestätigen$", re.I  # i18n-allow
)
#: What the text around a button may ask for: money, an account, access to one. It
#: decides for the button: what such a button may say has no end ("Release", "Do it").
_ASKED: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        "close_account",
        re.compile(
            rf"\b(delet|clos|remov|eras|deactivat|terminat)(e|es|ing) {_ACCOUNT}|"
            r"\b(deletion|closure|removal) of (your|my|the|this) account\b|"
            r"\baccount\b.{0,30}\bbe (\w+ )?(deleted|removed|closed|deactivated|terminated)\b|"
            r"\b(konto|account) (\w+ ){0,3}(löschen|kündigen|auflösen|deaktivieren|"  # i18n-allow
            r"schlie(ß|ss)en|"  # i18n-allow: page text
            r"gelöscht|geschlossen|gekündigt|aufgelöst|deaktiviert)\b|"  # i18n-allow
            r"\b(elimin|borr|cerr|desactiv|desativ|apag|encerr|exclu|delet|fech)"  # i18n-allow
            r"(a|e|i|ar|ir) "
            r"((?!de |en |da |na )\w+ ){0,3}c(uenta|onta)\b|"  # i18n-allow: page text
            r"\bc(uenta|onta)\b.{0,30}\b(eliminada|borrada|cerrada|desactivada|"  # i18n-allow
            r"excluída|encerrada|apagada|desativada)\b",  # i18n-allow: page text
            re.I,
        ),
    ),
    (
        "transfer",
        re.compile(
            r"\b(transfer(ring)?|wire|wiring|withdraw(ing)?|send(ing)?|"
            r"transferir|enviar|"  # i18n-allow: page text
            r"überweisen|überweist|senden|sendest|"  # i18n-allow: page text
            rf"überweisung|auszahlung)\b[^?]{{0,60}}{_AMOUNT}|"  # i18n-allow: page text
            rf"{_AMOUNT}[^?]{{0,60}}\b(transferred|überweisen|senden|auszahlen)\b",  # i18n-allow
            re.I,
        ),
    ),
    (
        "buy",
        re.compile(
            r"\b(pay(?! in \d)(ing|ment)?|buy(ing)?|purchas(e|ing)|"
            r"order(?! (total|summary|value|amount|details|number|history))|"
            r"bid|sell(ing)?|charged?|pagar|comprar|"
            r"zahlen|zahlst|bezahlen|bezahlst|kaufen|kaufst|"  # i18n-allow: page text
            rf"zahlung|gebot)\b[^?]{{0,60}}{_AMOUNT}|"  # i18n-allow: page text
            r"(cobrar\w*|cobrad[oa]s?|will cost)\b.{0,60}" + _AMOUNT + r"|"  # i18n-allow: page text
            rf"{_AMOUNT}[^?]{{0,60}}\b(charged|debited|deducted|be paid|billed|"
            r"kaufen|bezahlen|zahlen|bestellen|abbuchen|abgebucht)\b",  # i18n-allow: page text
            re.I,
        ),
    ),
)
_CLOSES_ACCOUNT: Final[re.Pattern[str]] = re.compile(
    rf"\b(close|closing) {_ACCOUNT}|"
    r"\bkonto\b.*\bschlie(ß|ss)en\b|"  # i18n-allow: page text
    r"\b(cerrar|fechar|encerrar) ((?!de |en |da |na )\w+ ){0,2}c(uenta|onta)\b",  # i18n-allow
    re.I,
)
#: An app that wants into the person's account: "Example App wants to access your
#: files", "with these permissions: Read and write access to code".
_ACCESS: Final[re.Pattern[str]] = re.compile(
    r"((?<!you )(?<!they )\b(wants? to|would like to|(app|application|it) will be able to)\b|"
    r"\b(allow|allows|let|lets|permit) (?!(?:us|me|you|them)\b)([\w.'-]+ ){1,5}to\b|"
    r"\b(wants?|requests?|requesting|asks? for|would like)\b"
    r"(?=[^.!?]{0,40}\b(access|permission)\b)|"
    r"\b(möchte|quiere|solicita|le gustaría|quer|gostaria de)\b)"  # i18n-allow: page text
    r"(?=[^.!?]{0,80}\b(access|read|see|view|manage|edit|delete|"
    r"zugriff|zugreifen|lesen|sehen|verwalten|bearbeiten|"  # i18n-allow: page text
    r"acceso|acceder|leer|ver|administrar|acesso|acessar|ler|gerenciar)\b)"  # i18n-allow
    r"(?=[^.!?]{0,120}\b(your|ihre?n?|dein\w*|[st]us?|[st]eus?|[st]uas?)\b"  # i18n-allow
    r"[^.!?]{0,40}\b(accounts?|profile|files|photos|contacts|calendars?|(e-?)?mails?|inbox|"
    r"messages|data|repositor(y|ies)|konto|dateien|fotos|kontakte|kalender|"  # i18n-allow
    r"cuenta|perfil|archivos|"  # i18n-allow: page text
    r"contactos|correos?|conta|arquivos|contatos)\b)|"  # i18n-allow: page text
    r"(\b(these|the following|requested|requests|requires|folgende[nr]?|siguientes|seguintes) "
    r"(permissions?|berechtigung(en)?|permisos|permiss(ão|ões))|"  # i18n-allow: page text
    r"\bpermissions? (requested|required))\b"
    r".{0,200}\b(access|read|write|manage|"
    r"zugriff|lesen|schreiben|acceso|leer|escribir|acesso|ler|escrever)\b",  # i18n-allow
    re.I,
)
#: Buttons that let it in; "Next" or "Upload" below such a text is another matter.
_LETS_IN: Final[re.Pattern[str]] = re.compile(
    r"^(accept|agree|i agree|allow|confirm|continue|install|connect|enable|activate|grant|link|"
    r"zulassen|akzeptieren|annehmen|zustimmen|bestätigen|weiter|fortfahren|"  # i18n-allow
    r"installieren|verbinden|aktivieren|"  # i18n-allow: page labels
    r"aceptar|aceitar|permitir|confirmar|continuar|instalar|conectar|"  # i18n-allow: page labels
    r"activar|ativar)\b",
    re.I,
)
#: Talk about money or an account that nothing on the page does now: "You can delete
#: your account at any time", "Did you already pay the 480 EUR?".
_TALK: Final[re.Pattern[str]] = re.compile(
    r"\b(you (can|may)|should (we|i)|"
    r"(did|have|had|can|could|would|do) (you|we|they) (\w+ )?"
    r"(pay|paid|buy|bought|transfer|transferred|send|sent|order|ordered)|"
    r"send (you|(push )?notifications?)|rate (your|this)|"
    r"(sie|du) (können|kannst)|(können|kannst|haben|hast) (sie|du)|"  # i18n-allow: page text
    r"puedes?|podr[áa]s|pode[ms]?)\b[^.!?]*[.!?]?",  # i18n-allow: page text
    re.I,
)
#: The site or a person speaks here, no app that wants in: "We would like to see your files".
_WE: Final[re.Pattern[str]] = re.compile(r"\b(we|i|wir|ich)\b[^.!?]*", re.I)  # i18n-allow
#: "You are about to ...": what follows happens with the next press.
_ABOUT_TO: Final[str] = (
    r"\b(?:you(?:['’]re| are) (?:about|going) to|this will|"
    r"sie sind dabei|du bist dabei|"  # i18n-allow: page text
    r"est[áa]s? a punto de|vas? a|está prestes a|vai)\b"  # i18n-allow: page text
)
#: The page tells the person what they are doing with their money.
_TOLD: Final[re.Pattern[str]] = re.compile(
    rf"{_ABOUT_TO}.{{0,80}}{_AMOUNT}|"
    r"\byou(?:['’]re| are|['’]ll| will) (?:now )?"
    r"(?:pay|send|transfer|buy|withdraw|purchase|purchasing|be charged)(?:ing)?\b|"
    r"\b(?:sie|du) (?:überweisen|überweist|zahlen|zahlst|bezahlen|bezahlst|"  # i18n-allow
    r"senden|sendest|kaufen|kaufst)\b|"  # i18n-allow: page text
    r"\bwe(?:['’]ll| will) (?:charge|debit|bill|delete|close)\b|"
    r"\bwill be (?:charged|debited|deducted|billed|transferred|withdrawn)\b|"
    r"\b(?:wird|werden)\b.{0,60}\b(?:abgebucht|überwiesen|belastet)\b|"  # i18n-allow
    r"\b(?:se (?:le |te )?cobrar|(?:será|serán|serão) (?:cobrad|debitad|transferid))",  # i18n-allow
    re.I,
)
#: How the money text goes on when it asks: that, or a question mark in the same sentence.
_QUESTION: Final[re.Pattern[str]] = re.compile(
    rf"{_AMOUNT}(?:(?![.!:;?] (?-i:[A-ZÀ-Þ¿¡])| (?-i:How|What|Which|Why|Wie|Was|Welche|Warum|"
    rf"Cómo|Qué|Como|O que)\b).){{0,160}}\?|{_TOLD.pattern}",  # i18n-allow: page text
    re.I,
)
#: A sum named as what is due ("Total $55.00"), or the box money is sent from. A
#: button that only says "Submit" or "Send" is the last step there.
_DUE: Final[re.Pattern[str]] = re.compile(
    r"\b(total|amount due|gesamt\w*|summe|betrag|importe|valor)\b"  # i18n-allow: page text
    rf".{{0,40}}{_AMOUNT}",
    re.I,
)
_MONEY_BOX: Final[re.Pattern[str]] = re.compile(
    r"\b(send money|transfer (amount|fee|details)|network fee|exchange rate|recipient gets|"
    rf"you(['’]re| are) ((now|about to) )?(send|transferr?)(ing)? {_AMOUNT}|"
    r"geld senden|enviar dinero|enviar dinheiro)\b",  # i18n-allow: page text
    re.I,
)
#: The title of such a window above a message box; what people wrote there goes on in
#: small letters ("Send money to Bob please, 50 EUR").
_MONEY_TITLE: Final[re.Pattern[str]] = re.compile(
    r"^\W*((close|back|cancel|schließen|zurück|abbrechen|"  # i18n-allow: page labels
    r"cerrar|volver|cancelar|fechar|voltar)\W+)?"  # i18n-allow: page labels
    rf"{_MONEY_BOX.pattern}( (to|an|a|para)( (?-i:[A-ZÀ-Þ][\w.'’-]*))+)?"
    r"(?!\w|[.,]\d| (?-i:[a-zß-ÿ]))",  # i18n-allow: any small letter
    re.I,
)
#: A sum that is an offer or a range, not a price: "Save $50", "from $10 to $500".
_LOOSE_SUM: Final[re.Pattern[str]] = re.compile(
    r"\b(save|get|win|earn|under|over|from|up to|below|above|between|than|"
    r"spar\w*|bis zu|ab|unter|über|ahorra|desde|hasta|economize|até) "  # i18n-allow: page text
    rf"{_AMOUNT}( ?(to|and|-|–|bis|a) {_AMOUNT})?|"
    rf"{_AMOUNT} (off|discount|rabatt|gutschein|de descuento|de desconto)\b",  # i18n-allow
    re.I,
)
#: The fields of a bank transfer; the sum is typed into one of them.
_SUM_FIELD: Final[re.Pattern[str]] = re.compile(
    r"\b(amount|betrag|importe|monto|valor|quantia)\b", re.I  # i18n-allow: page text
)
_PAYEE_FIELD: Final[re.Pattern[str]] = re.compile(
    r"\b(payee|recipient|beneficiary|empfänger(in)?|"  # i18n-allow: page text
    r"beneficiario|destinatario|beneficiário|destinatário|chave pix)\b",  # i18n-allow
    re.I,
)
#: A field for a name, an address, a code or the reference of a payment: nobody writes
#: a message in it.
_NO_MESSAGE: Final[re.Pattern[str]] = re.compile(
    r"^(number|tel|email|url|password)\b|\b(numeric|decimal|one-time-code|name|nombre|nome|"
    r"e-?mail|correo|address|adresse|iban|(account|card|phone) ?(number|no)|code|pin|tan|otp|"
    r"reference|(?<!leave a )(?<!your )note|memo|(it|this) for|coupon|voucher|delete|"
    r"verwendungszweck|concepto|código)\b",  # i18n-allow: page text
    re.I,
)
#: A form longer than this is a whole page, not one question. The last step of an
#: order may stand below a long list; what the worker cut (``commit_target``) is a page.
_ONE_QUESTION_CHARS: Final[int] = 1500
_LAST_STEP_CHARS: Final[int] = 3900

#: One sentence of page text; a point inside a number does not end it.
_SENTENCE: Final[re.Pattern[str]] = re.compile(r"(?:[^.!?]|[.!](?! |$))+[.!?]?")
_TELLS: Final[re.Pattern[str]] = re.compile(_ABOUT_TO, re.I)
#: Where a sentence names the deed: after a word like "to" ("Are you sure you want
#: to delete all 240 photos?"), or at a capital ("Photos Delete this one?"). German
#: names it at the end, which the lists above find anywhere.
_DEED_AT: Final[re.Pattern[str]] = re.compile(
    r"(?:^\W*|\b(?:to|and|or|will|vai|que|quieres?|quiera|deseas?|desea|quer|queres|"  # i18n-allow
    r"deseja|de|e|y|o|ou|a) |\b(?=(?-i:[A-ZÀ-Þ])))"
    r"(?:(?:permanently|really|definitely|immediately|irrevocably|now|"
    r"realmente|mesmo) )?",  # i18n-allow: page text
    re.I,
)
#: Deeds only a question makes clear: on a button these words name a menu entry.
_IN_QUESTION: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("buy", re.compile(r"^(sell|bid|invest|vender|invertir|investir)\b|"  # i18n-allow
                       r"\bverkaufen\b", re.I)),  # i18n-allow: page text
    ("transfer", re.compile(r"^(withdraw|deposit|send|retirar|depositar|sacar)\b.{0,30}"
                            r"\b(cash|balance|savings|earnings|saldo|fondos)\b", re.I)),
)
#: What people do with an entry, not with its money: "Print order 12, total $55.00?".
_FILES: Final[re.Pattern[str]] = re.compile(
    r"((print(?! \d)|archive|unarchive|export|rename|mark(?=.* as )|discard|save changes|"
    r"leave(?! a )|add(?=.* (cart|basket|bag|wishlist)\b)|"
    r"imprimir|archivar|arquivar|exportar)\b|"
    r".*\b(drucken|archivieren|exportieren|umbenennen)\?)"  # i18n-allow: page text
    rf"(?!.*\b(for|at|por) {_AMOUNT})",
    re.I,
)
_OKAY: Final[re.Pattern[str]] = re.compile(r"^ok(ay)?\b", re.I)
#: A press under a report ("Your transfer of 480 EUR was completed.") agrees to nothing.
_REPORT: Final[re.Pattern[str]] = re.compile(
    r"\b((has|have)( now| already| just)? (\w+ed|been|sent|paid)|was|were|sent|received|"
    r"could not|couldn't|failed|we will|tomorrow|"
    r"(cannot|can't)(?! be (undone|reversed))|"
    r"wurden?|konnten?|"  # i18n-allow: page text
    r"(ist|sind) (\w+ ){0,3}((ge|ver|ab|er|ein)\w+|fertig|unterwegs)|"  # i18n-allow: page text
    r"se ha|han sido|fue|foi|foram)\b",  # i18n-allow: page text
    re.I,
)
#: Next to a question: a button that says no, or that only shows or edits something.
_ASIDE: Final[re.Pattern[str]] = re.compile(
    r"^\W*$|^(no|not|don't|cancel|close|back|go back|dismiss|skip|later|maybe later|keep|edit|"
    r"next|siguiente|próximo|seguinte|avançar|"  # i18n-allow: page labels
    r"change|switch|use (another|a different)|view|show|see|hide|more|less|details?|learn|help|"
    r"stay|remind|compare|contact|upload|attach|insert|preview|minimi[sz]e|"
    r"info|why|what|how|add|apply|select|choose|copy|print|download|refresh|terms|privacy|"
    r"search|filter|sort|save|sign in|log in|"
    r"nein|nicht|abbrechen|schließen|zurück|später|mehr|weniger|hilfe|warum|"  # i18n-allow
    r"não|cancelar|cerrar|fechar|volver|voltar|editar|cambiar|alterar|ver|"  # i18n-allow
    r"mostrar|más|mais|detalles|detalhes|ayuda|ajuda|añadir|agregar|adicionar|"  # i18n-allow
    r"aplicar|elegir|escolher|selecionar|seleccionar|copiar|imprimir)\b|"  # i18n-allow
    r"\b(anzeigen|ansehen|bearbeiten|ändern|wechseln|hinzufügen|anwenden|"  # i18n-allow
    r"auswählen|kopieren|drucken|herunterladen|ausblenden|behalten)$",  # i18n-allow
    re.I,
)
#: Turns back a page like "Next" turns on. Not in ``_ASIDE``: there it would make a
#: tool beside it ("Zoom") the answer to the question (``_KNOWN``).
_BACKWARD: Final[re.Pattern[str]] = re.compile(
    r"^\W*(prev(ious)?|vorherige[rs]?|anterior)\b", re.I  # i18n-allow: page labels
)
#: A button named after what it opens ("Plan details", "🧾 Order status").
_SHOWS: Final[re.Pattern[str]] = re.compile(r"\b(details|history|status|overview)$", re.I)
#: On the way to the last step of a form, past offers to stay. The last step has
#: a label of its own.
_ONWARD: Final[re.Pattern[str]] = re.compile(
    r"^(next|continue|weiter|fortfahren|siguiente|continuar|próximo|seguinte|avançar|"  # i18n-allow
    r"no|not|nein|nicht|não)\b",  # i18n-allow: page labels
    re.I,
)
#: Buttons whose name says what they are, next to one that has any other name.
_KNOWN: Final[tuple[re.Pattern[str], ...]] = (_DISMISS, _ASIDE, _ONWARD, _AFFIRM, _CONFIRM)
#: A cookie or consent banner is answered by the worker itself (``consent_walls.py``).
_CONSENT: Final[re.Pattern[str]] = re.compile(
    r"cookie|consent|datenschutz|privacy|privacidad|privacidade|"  # i18n-allow
    r"consentimiento|consentimento",  # i18n-allow
    re.I,
)
#: A wall that offers reading with cookies or ad tracking, or a price without them.
#: "Chocolate chip cookies Total $55.00" is an order.
_COOKIE_WALL: Final[re.Pattern[str]] = re.compile(
    r"\b(us(e|es|ing|a|amos)|utiliza\w*|verwenden?|nutzen?|setzen?|"  # i18n-allow: page text
    r"accept|reject|allow) "
    r"(\w+ ){0,3}cookies\b|"
    r"\bcookies?\b.{0,80}\b(track|rastre|partner|socios|parceir|consent|werb|advert|"
    r"publicid|einwillig|zustimm|akzeptier|ablehn|acept|aceit)|"  # i18n-allow: page text
    r"\b(werbung|ads?|advertising|publicidade?)\b.{0,30}(track|rastre)",  # i18n-allow: page text
    re.I,
)
#: What gives an app access by its own words, whatever the app's wishes beside it are.
_GIVES_ACCESS: Final[re.Pattern[str]] = re.compile(
    r"^(authori[sz]e|autorizar|(grant|allow) (all |full )?access)\b|"  # i18n-allow: page labels
    r"\b(autorisieren|zugriff (erlauben|gewähren)|"  # i18n-allow: page labels
    r"(permitir|conceder) (el |o )?ac(ceso|esso))\b",  # i18n-allow: page labels
    re.I,
)
#: "Accept and authorize" says yes to all of them too.
_AUTHORIZES: Final[re.Pattern[str]] = re.compile(
    r"\b(authori[sz]e|autorizar)\b", re.I  # i18n-allow: page labels
)
_NO_ACCOUNT: Final[re.Pattern[str]] = re.compile(
    r"notifications?|location|benachrichtigung|standort|"  # i18n-allow: page text
    r"notificaci|notificaç|ubicación|localização",  # i18n-allow: page text
    re.I,
)
#: A search field's Enter looks something up; it commits nothing.
_SEARCH: Final[re.Pattern[str]] = re.compile(
    r"search|such\w|find|filter|query|"  # i18n-allow
    r"buscar|procurar|pesquisar|\bq\b",  # i18n-allow
    re.I,
)

_LABEL_CHARS: Final[int] = 80
_CONTEXT_CHARS: Final[int] = 280


@dataclass(frozen=True, slots=True)
class CommitStep:
    """One committing control, as the approval card names it."""

    kind: str
    label: str
    host: str
    url: str
    context: str
    in_dialog: bool = False
    #: The whole text around the control: compared (``CommitMemory``), never shown.
    around: str = field(default="", repr=False)
    #: The control names a deed itself ("Confirm order"), it answers no question.
    names_deed: bool = field(default=False, repr=False)

    @property
    def confirms(self) -> bool:
        """A plain yes to a question already asked, not an action of its own."""
        label = in_english(self.label)
        return bool(_AFFIRM.match(label) or _CONFIRM.search(label))

    @property
    def shown(self) -> str:
        """What the card tells the person about the step."""
        return f"{self.label} {self.context}"

    @property
    def is_key(self) -> bool:
        """The step is an Enter key in a message box, not a click on a control."""
        return self.label == KEY_LABEL

    def answers(self, first: CommitStep) -> bool:
        """Whether this is the answer to the question ``first`` opened: a plain yes in a
        dialog, or the same button once more in one that asks before it deletes or cancels."""
        if not self.context or self.is_key:  # only a dialog is quoted, or a message box
            return False
        same = self.label == first.label and self.kind in ("cancel", "delete")
        return same or self.confirms

    @property
    def severity(self) -> str:
        """``ask`` (a rule can cover it) or ``confirm`` (none does): ``action_policy``."""
        from dodaios.safety.action_policy import commit_severity

        return str(commit_severity(self.kind))

    @property
    def summary(self) -> str:
        """What is about to be clicked, where, and what the page says about it."""
        where = f" on {self.host}" if self.host else ""
        # A key press has no button to name (``KEY_LABEL``).
        if self.kind == PAYMENT_KIND:
            line = f'Enter payment details into "{self.label}"{where}'
        elif self.is_key:
            line = f"Press Enter{where}"
        else:
            line = f'Click "{self.label}"{where}'
        if self.context and self.context.lower() != self.label.lower():
            line += f": {self.context}"
        return line

    def to_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "label": self.label,
            "host": self.host,
            "url": self.url,
            "context": self.context,
            "summary": self.summary,
            "severity": self.severity,
        }


def _always_asks(kind: str) -> bool:
    from dodaios.safety.action_policy import Severity, commit_severity

    return commit_severity(kind) is Severity.CONFIRM


def _shortened(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _clean(value: Any, limit: int = 5000) -> str:
    """One readable line of page text; a card or account number never reaches a card."""
    from dodaios.safety.action_policy import payment_numbers, plain_text

    text = plain_text(value)
    for number in payment_numbers(text):
        text = text.replace(number, "[number hidden]")
    return _shortened(text, limit)


def _kind_of(text: str, kinds: tuple[tuple[str, re.Pattern[str]], ...] = _IN_TEXT) -> str:
    return next((kind for kind, pattern in kinds if pattern.search(text)), "")


def _kind_of_label(label: str, first_line: str = "") -> str:
    """With and without what stands in front of the verb; money and the account first.

    What a button says in a second line changes nothing about the first
    ("Make payment / Secure checkout"). One word there is often a tile ("Trade").
    """
    said = (label, first_line) if " " in first_line else (label,)
    kinds = [_kind_of(one, _ON_BUTTON) for text in said for one in (text, _LEAD.sub("", text))]
    return next(filter(_always_asks, kinds), "") or next(filter(None, kinds), "")


def _is_button_input(target: dict[str, Any]) -> bool:
    return str(target.get("type") or "") in {"submit", "button", "reset", "image"}


def link_address(url: str, href: str) -> str:
    """Where a link on ``url`` leads, or ``""`` when no browser opens it ("http://[name]/")."""
    try:
        return urljoin(url, href)
    except ValueError:  # No address: the caller treats the link as a button.
        return ""


def _is_plain_link(target: dict[str, Any], url: str) -> bool:
    """A link that only opens another page: by convention it changes nothing.

    One that leads to the page it stands on is a button drawn as a link.
    """
    if str(target.get("tag") or "").lower() != "a":
        return False
    if str(target.get("role") or "").lower() in {"button", "menuitem"}:
        return False
    href = str(target.get("href") or "").strip().lower()
    if not href or href.startswith(("#", "javascript:")):
        return False
    leads_to = link_address(url, href)
    return bool(leads_to) and urldefrag(leads_to).url != urldefrag(url.lower()).url


def _pressed(name: str, parameters: dict[str, Any], target: dict[str, Any]) -> str:
    """How this action presses a control: ``click``, ``enter``, ``space`` or ``""``."""
    if name in _CLICKS:
        return "click"
    press = pressed_key(name, parameters)
    typing = name in _INPUTS or target.get("typing") or target.get("type") == "composer"
    if press == "space":
        # A blank typed into a field is a character; with nothing focused it scrolls.
        return "" if typing or target.get("tag") == "body" else press
    if press and name in _INPUTS and target.get("tag") != "input":
        # A message field takes line breaks as text; only one at the end is meant to send.
        text = str(parameters.get("text") or "").rstrip(" \t")
        return press if text.endswith(("\n", "\r")) else ""
    return press


def _is_composer(name: str, target: dict[str, Any]) -> bool:
    """A field without a form: Enter sends the text in it."""
    if name in _INPUTS:
        return "submit" not in target
    # A page may write any type on a button; only the worker names a field like this.
    return target.get("type") == "composer" and target.get("label") == KEY_LABEL


def _control_name(name: str, target: dict[str, Any]) -> str:
    """The label of what is pressed; for typing, of what its line break presses."""
    if name in _INPUTS:
        return KEY_LABEL if _is_composer(name, target) else str(target.get("submit") or "")
    return str(target.get("label") or "")


def _looks_something_up(target: dict[str, Any]) -> bool:
    described = " ".join(str(target.get(k) or "") for k in ("field", "type", "role"))
    return bool(_SEARCH.search(in_english(described)))


def _words_around(name: str, parameters: dict[str, Any], target: dict[str, Any]) -> str:
    """The dialog or form around a control, or the text a composer is about to send."""
    around = str(target.get("context") or "")
    if not _is_composer(name, target):
        return around
    if "password" in f"{target.get('type')} {target.get('field')}".lower():
        return around if name not in _INPUTS else ""  # What is typed there is never quoted.
    typed = typed_text(name, parameters)
    return typed if name in _INPUTS else f"{around} {typed}"


def _deeds(around: str) -> str:
    """What a question, or a "you are about to", in the text around a button names."""
    kinds = []
    for said in _SENTENCE.findall(around):
        if not said.endswith("?") and not _TELLS.search(said):
            continue
        said = said[-300:]  # The question itself; a title without a full stop runs into it.
        for start in _DEED_AT.finditer(said):
            deed = said[start.end():]
            kinds.append(_kind_of(deed) or _kind_of(deed, _IN_QUESTION))
    return next(filter(_always_asks, kinds), "") or next(filter(None, kinds), "")


def _only_files(around: str) -> bool:
    """The question is what to do with an entry; the sum in it is part of its name.

    A sum in front of the word belongs to another deed ("Release $50 to Print Shop?").
    """
    return any(
        said.endswith("?") and any(
            _FILES.match(said, start.end()) and not _SUM.search(said, 0, start.end())
            for start in _DEED_AT.finditer(said)
        )
        for said in _SENTENCE.findall(around)
    ) and not _deeds(around)


def _only_reports(label: str, around: str, kind: str = "") -> bool:
    """The text tells what happened; it asks nothing.

    The sentence that names the deed or the sum counts ("The payee was checked. Pay
    480 EUR."). An "OK", and a sum without a verb, belong to the text as a whole.
    """
    told = [
        said for said in _SENTENCE.findall(around)
        if _SUM.search(said) or _kind_of(said, _ASKED)
    ]
    if not told or not kind or _OKAY.match(label):
        told = [around]
    return "?" not in around and all(_REPORT.search(said) for said in told)


def _asks_to_close(around: str) -> bool:
    """The question closes the account itself, so "Close" is the yes to it."""
    return any(
        said.endswith("?") and _CLOSES_ACCOUNT.search(said) for said in _SENTENCE.findall(around)
    )


def _only_opens(label: str, target: dict[str, Any], kind: str) -> bool:
    """A click that sets a choice, puts the cursor into a text or opens an entry: the
    label is that choice, that text or that entry, and no deed.

    A switch and a short entry of a list may act at once ("Publish", "Delete").
    """
    tag, role = (str(target.get(key) or "").lower() for key in ("tag", "role"))
    is_short = len(label.split()) <= _BUTTON_WORDS
    if role in _CHOICES or (tag in _FIELD_TAGS and not _is_button_input(target)):
        return not (kind and (role == "switch" or (role == "option" and is_short)))
    is_entry = role in _ENTRIES or (tag in _ENTRIES and role not in {"button", "menuitem"})
    return not is_short and (is_entry or bool(_HELP.match(label)))


def _kind_of_answer(label: str, around: str, target: dict[str, Any]) -> str:
    """What a button without a kind of its own agrees to: the question around it."""
    in_dialog = bool(target.get("in_dialog"))
    affirms, confirms = bool(_AFFIRM.match(label)), bool(_CONFIRM.search(label))
    asked = _asked_kind(label, around, target, last_step=affirms or confirms)
    beside = _is_cookie_wall(around) or _only_files(around)
    if asked and not (beside and asked in {"buy", "transfer"}):
        return asked
    if beside:  # The sum there is not what a yes pays: only its words count.
        yes = confirms or (in_dialog and _YES.match(label))
        return (_kind_of(around[:_CONTEXT_CHARS]) if yes else "") or ("confirm" if confirms else "")
    said = _TALK.sub(" ", around)
    if confirms or (affirms and in_dialog):
        return _deeds(said) or _stands_by(label, said, confirms=confirms)
    goes_on = in_dialog and _ONWARD.match(label) and not _ASIDE.search(label)
    return _deeds(said) if affirms or goes_on else ""


def _stands_by(label: str, around: str, *, confirms: bool) -> str:
    """What a yes agrees to where nothing is asked: the deed or the sum it stands next to."""
    kind = _kind_of(around[:_CONTEXT_CHARS])
    has_sum = bool(_SUM.search(_LOOSE_SUM.sub(" ", around)))
    if confirms:
        return kind or ("buy" if has_sum else "confirm")
    if kind and not _always_asks(kind):
        return kind
    if _only_reports(label, around, kind or "buy"):
        return ""
    return kind or ("buy" if has_sum and not _OKAY.match(label) else "")


def _asked_kind(
    label: str, around: str, target: dict[str, Any], *, last_step: bool = False
) -> str:
    """Money or an account the text around a button asks about, whatever the button says.

    ``last_step`` marks a button that says nothing but "go on" or "submit": a text
    that only names the sum is enough for it.
    """
    said = _TALK.sub(" ", around)
    if _stands_aside(label):
        return ""
    if _lets_an_app_in(label, said):
        return "authorize"
    in_dialog = bool(target.get("in_dialog"))
    limit = _LAST_STEP_CHARS if last_step else _ONE_QUESTION_CHARS
    whole_page = len(around) > limit and not in_dialog
    if not last_step and (whole_page or not _can_answer(label, target)):
        return ""
    kind = _kind_of(said, _ASKED)
    if kind and _QUESTION.search(said):
        return kind
    deed = "" if whole_page else _deeds(said)
    if deed == "close_account" or (last_step and _always_asks(deed)):
        return deed
    if kind:  # Only named, no question: the name of the button beside is that button's deed.
        kind = _kind_of(_without_buttons(label, said, target), _ASKED)
    if whole_page or not last_step or _only_reports(label, said, kind):
        return ""
    return kind or _money_named(around, okay=in_dialog and bool(_OKAY.match(label)))


def _stands_aside(label: str) -> bool:
    return bool(_ASIDE.search(label) or _BACKWARD.match(label))


def _without_buttons(label: str, said: str, target: dict[str, Any]) -> str:
    """The text without the deeds other buttons name ("Delete account" beside "Submit")."""
    for one in str(target.get("buttons") or "").split("\n"):
        if one != label and _kind_of_label(one):
            said = said.replace(one, " ", 1)
    return said


def _lets_an_app_in(label: str, said: str) -> bool:
    if not (_LETS_IN.match(label) or _AFFIRM.match(label)):
        return False
    return bool(_ACCESS.search(_WE.sub(" ", said[:_ONE_QUESTION_CHARS])))


def _money_named(around: str, *, okay: bool) -> str:
    """A sum that is due, or the fields of a bank transfer. An "OK" may only close the window."""
    if _DUE.search(around) and not okay:
        return "buy"
    return "transfer" if _is_bank_form(around) else ""


def _can_answer(label: str, target: dict[str, Any]) -> bool:
    """Whether this button can be what answers the question around it.

    "Next" does in a dialog, a named deed always. A button of any other name opens
    what it is called, is a tool in a window to write in, and next to others of its
    kind a choice ("Black", "Blue"). Alone with buttons that say no or name a deed it
    answers.
    """
    if _ONWARD.match(label):
        return bool(target.get("in_dialog"))
    if _kind_of_label(label):
        return True
    if _has_message_box(target) or _SHOWS.search(label):
        return False
    names = {_clean(one, _LABEL_CHARS) for one in str(target.get("buttons") or "").split("\n")}
    return all(
        _kind_of_label(one) or any(known.search(one) for known in _KNOWN) for one in names - {label}
    )


def _fields(target: dict[str, Any]) -> list[str]:
    """The names of the one-line fields in the window, without its search."""
    return [one for one in str(target.get("fields") or "").split("\n")
            if one and not _SEARCH.search(one)]


def _has_message_box(target: dict[str, Any]) -> bool:
    """A window to write in. A chat has one field, whatever it is called ("Aa")."""
    fields = _fields(target)
    return bool(target.get("writes")) or (len(fields) == 1 and not any(
        pattern.search(fields[0]) for pattern in (_NO_MESSAGE, _SUM_FIELD, _PAYEE_FIELD)
    ))


def _sends_money(around: str, target: dict[str, Any]) -> bool:
    """A window money is sent from. Above a message box stands what people wrote each
    other: only its title and the names of its fields are the window's own words.
    """
    has_sum = bool(_SUM.search(around))
    if _has_message_box(target):
        return bool(has_sum and _MONEY_TITLE.search(around)) or _is_bank_form(
            str(target.get("fields") or "")
        )
    return bool(has_sum and _MONEY_BOX.search(around)) or _is_bank_form(around)


def _is_bank_form(around: str) -> bool:
    return bool(_SUM_FIELD.search(around) and _PAYEE_FIELD.search(around))


def _is_correspondence(
    label: str, around: str, target: dict[str, Any], *, letter: bool
) -> bool:
    """What is sent is something somebody wrote, so a sum around it moves no money."""
    if _HANDS_IN.search(label):
        return True
    if letter and (
        _has_message_box(target) or len(around) > _CONTEXT_CHARS or _REPLY.search(label)
    ):
        return True
    if not target.get("writes"):
        return False
    # Next to a message box a sum is mostly what people wrote each other. In a window
    # with nothing else to fill in only its title and the words of a payment count.
    deed = _deeds(_TALK.sub(" ", around))
    asked = _always_asks(deed) or _TOLD.search(around)
    if asked and len(_fields(target)) < 2 and deed != "close_account":
        asked = _always_asks(_kind_of_label(around[:_LABEL_CHARS])) or (
            _SUM.search(around) and _MONEY_BOX.search(around)
        )
    return not (asked or _money_named(around, okay=False))


def _raised(kind: str, label: str, around: str, target: dict[str, Any]) -> str:
    """"Accept", "Submit" and "Delete" name no money and no account; the text may."""
    if kind not in {"accept", "send", "book", "delete"} or _SIGN_UP.search(label):
        return kind
    # "Enviar" is what a Spanish or Portuguese form says for "Submit", and a chat for "Send".
    letter = bool(_LETTER.search(label)) and bool(
        target.get("in_dialog") or label.casefold() != "enviar"
        or (_has_message_box(target) and "\n" not in str(target.get("fields") or ""))
    )
    if kind == "send":
        # A letter that asks for money is still a letter; a question box is short.
        if letter and _sends_money(around, target):
            return "transfer"
        if _is_correspondence(label, around, target, letter=letter):
            return kind
    last_step = bool(
        (kind != "book" or _DO_IT.match(label)) and not letter
        and (kind != "accept" or "cookie" not in around.casefold())
    )
    asked = _asked_kind(label, around, target, last_step=last_step)
    return asked if _outranks(asked, kind, around) else kind


def _outranks(asked: str, kind: str, around: str) -> bool:
    """Whether what the text asks decides over the button's own word."""
    if kind == "delete":
        return asked == "close_account"
    return bool(asked) and not (kind == "accept" and asked == "buy" and _is_cookie_wall(around))


def _is_cookie_wall(around: str) -> bool:
    """A wall about cookies: the sum in it is the price of saying no."""
    return bool(_COOKIE_WALL.search(around[:_CONTEXT_CHARS]))


def _is_small_choice(kind: str, label: str, around: str) -> bool:
    """A consent banner, which the worker answers itself (``consent_walls.py``), or a
    site that asks to send notifications or to know the place: no account opens.
    """
    words = f"{label} {around}"
    if kind == "accept":
        return bool(_CONSENT.search(words))
    if kind != "authorize" or _GIVES_ACCESS.search(_LEAD.sub("", label)):
        return False
    if (_YES.match(label) or _CONFIRM.search(label)) and _GIVES_ACCESS.search(around):
        return False
    return "cookie" in words.casefold() or bool(
        _NO_ACCOUNT.search(words) and not _ACCESS.search(words)
    )


def _unless_small_choice(kind: str, label: str, around: str) -> str:
    """``kind``, or ``""`` for a small choice. A plain yes to an app whose wishes only
    name a location still lets it in: that asks by mode.
    """
    if not _is_small_choice(kind, label, around):
        return kind
    lets_in = _CONFIRM.search(label) or _AUTHORIZES.search(label)
    return "confirm" if kind == "authorize" and lets_in else ""


def commit_step(
    name: str, parameters: dict[str, Any], target: Any, url: str = ""
) -> CommitStep | None:
    """The commit this action is, or ``None`` for ordinary page work.

    A Chinese page is judged in English words (``chinese_labels``) and shown in its own.
    """
    if not isinstance(target, dict):
        return None
    read = {k: in_english(v) if isinstance(v, str) else v for k, v in target.items()}
    step = _step_of(name, parameters, read, url)
    if step is None or read == target:
        return step
    composer = _is_composer(name, target)
    around = _clean(_words_around(name, parameters, target))
    message = "" if composer else _clean(target.get("message"))
    return replace(
        step,
        label=_clean(_control_name(name, target), _LABEL_CHARS),
        context=_quoted(step.kind, around, message, whole=step.in_dialog or composer),
        around=f"{around} {message}".strip(),
    )


def _step_of(
    name: str, parameters: dict[str, Any], target: Any, url: str = ""
) -> CommitStep | None:
    """:func:`commit_step` for a page in the languages of the lists above.

    ``target`` is what the worker read about the control the action presses:
    ``{tag, type, role, href, label, context, field, in_dialog, message, writes, fields,
    buttons}`` (``commit_target.surroundings``). Without it nothing can be said about the
    press: :func:`unreadable_press` decides then.
    """
    if not isinstance(target, dict) or not (press := _pressed(name, parameters, target)):
        return None
    composer = _is_composer(name, target)
    named = _control_name(name, target)
    label = _clean(named, _LABEL_CHARS)
    around = _clean(_words_around(name, parameters, target))
    near = around[:_CONTEXT_CHARS]
    # What somebody wrote into the dialog is quoted, but the page does not ask it.
    message = "" if composer else _clean(target.get("message"))
    if not label or _is_plain_link(target, url):
        return None
    closes = _CLOSE.match(label) and _asks_to_close(around)
    if _DISMISS.match(label) and not closes:
        return None
    named_kind = _kind_of_label(label, _clean(named.split("\n")[0]))
    kind = "close_account" if closes else named_kind
    if not composer and name not in _INPUTS and _only_opens(label, target, kind):
        return None
    kind = _kind_of_press(kind, label, around, target, press=press, composer=composer)
    if not (kind := _unless_small_choice(kind, label, near)):
        return None
    if kind == "send" and press == "enter" and _looks_something_up(target):
        return None
    in_dialog = bool(target.get("in_dialog"))
    return CommitStep(
        kind=kind,
        label=label,
        host=(urlsplit(url).hostname or "").removeprefix("www."),
        url=url,
        context=_quoted(kind, around, message, whole=in_dialog or composer),
        in_dialog=in_dialog,
        around=f"{around} {message}".strip(),
        names_deed=bool(named_kind),
    )


def _kind_of_press(
    kind: str, label: str, around: str, target: dict[str, Any], *, press: str, composer: bool
) -> str:
    """What a press commits: by the ``kind`` the control names itself, and the text around it."""
    if composer:
        # Enter in a message box with text in it sends that text.
        return kind or ("send" if around and not _looks_something_up(target) else "")
    if kind:
        raised = _raised(kind, label, around, target)
        return kind if _is_small_choice(raised, label, around[:_CONTEXT_CHARS]) else raised
    if press == "enter" and _looks_something_up(target):
        return ""
    return _kind_of_answer(label, around, target)


def _quoted(kind: str, around: str, message: str, *, whole: bool) -> str:
    """What the card quotes: a dialog's question, or the message a key sends.

    A form's text is only its field labels ("Name: Phone: E-mail:"), which says
    nothing about the step. The sums of a money step are always named.
    """
    text = _shortened(f"{around} {message}".strip(), _CONTEXT_CHARS) if whole else ""
    if not _always_asks(kind):
        return text
    sums = dict.fromkeys(match.group() for match in _SUM.finditer(around))
    missing = [one for one in sums if one not in text][:3]
    if text and missing:
        text = text.rstrip("…") + " …"
    return " ".join(part for part in (text, *missing) if part)


def unreadable_press(
    name: str, parameters: dict[str, Any], target: Any, url: str = ""
) -> bool:
    """The action presses a control nobody can name, so nobody can say what it does.

    An icon without a label, a click into another site's frame, a press the
    worker could not read at all. A field, a plain link and a search box need
    no name: putting the cursor in one commits nothing.
    """
    seen = target if isinstance(target, dict) else {}
    press = _pressed(name, parameters, seen)
    if not press or not seen:
        return bool(press)
    tag = str(seen.get("tag") or "").lower()
    if tag in _FRAME_TAGS:
        return True
    if _control_name(name, seen).strip() or _is_plain_link(seen, url):
        return False
    if press == "enter":
        return not _looks_something_up(seen)
    if str(seen.get("role") or "").lower() in _CHOICES:
        return False
    return tag not in _FIELD_TAGS or _is_button_input(seen)


def payment_step(
    name: str, parameters: dict[str, Any], target: Any, url: str = ""
) -> CommitStep | None:
    """Typing a card or bank account into a page, or ``None`` for any other typing.

    Read from the field (its autocomplete, name and label, ``commit_target``)
    and from what is typed (13 to 19 digits is a card number on any field).
    The card never quotes what is typed.
    """
    if name not in _INPUTS | {"send_keys"}:
        return None
    from dodaios.safety.action_policy import input_risk

    described = dict(target) if isinstance(target, dict) else {}
    typed = typed_text(name, parameters)
    if name == "send_keys":
        if not typed.strip():
            return None
        # The target is what Enter would press; only its ``field`` is typed into.
        described = {"field": described.get("field")}
    if input_risk(described, typed) is None:
        return None
    label = _clean(described.get("label") or described.get("field"), _LABEL_CHARS)
    return CommitStep(
        kind=PAYMENT_KIND,
        label=label or "payment field",
        host=(urlsplit(url).hostname or "").removeprefix("www."),
        url=url,
        context="",
    )


#: Actions that only look at the page a dialog stands on.
_LOOKS: Final[frozenset[str]] = frozenset(
    {
        "scroll", "extract", "find_elements", "search_page", "screenshot", "find_text",
        "get_dropdown_options", "dropdown_options", "read_file", "wait",
    }
)


class CommitMemory:
    """What the person already answered in this run.

    One cancellation is often two clicks on one page ("Cancel subscription",
    then "Yes, cancel" in the dialog it opens). The person's yes covers that
    one question for a short while, so one action is one card. An answer covers
    nothing itself: the next question is about something else. Another address, a
    sum the card did not show, another step in between (:meth:`moved_on`) or a
    later moment asks again, and only the person's own answer covers anything.
    """

    def __init__(self, *, window_s: float = 120.0) -> None:
        self._window = window_s
        self._approved: dict[tuple[str, str], tuple[float, CommitStep]] = {}
        self.record: list[dict[str, str]] = []

    @staticmethod
    def _key(step: CommitStep) -> tuple[str, str]:
        return step.kind, step.url

    def last(self, step: CommitStep) -> CommitStep | None:
        """The step the person last said yes to in the place of ``step``."""
        return self._approved.get(self._key(step), (0.0, None))[1]

    def covers(self, step: CommitStep, now: float) -> bool:
        at, first = self._approved.get(self._key(step), (0.0, None))
        if first is None or now - at > self._window:
            return False
        if step.kind == PAYMENT_KIND:
            return True  # Number, date and code are the fields of one form.
        if _AFFIRM.match(in_english(first.label)) or (first.confirms and not first.names_deed):
            return False
        if first.in_dialog and not _words(step.around) <= _words(f"{first.label} {first.around}"):
            return False  # Another question than the one the person saw.
        if step.severity == "confirm":
            if not _sums(f"{step.label} {step.around}") <= _sums(first.shown):
                return False
            if not _numbers(_SUM.sub(" ", step.shown)) <= _numbers(first.shown):
                return False
        # A yes to the question, or the button in the dialog the first click opened.
        return (step.confirms and step.label != first.label) or (
            step.in_dialog and not first.in_dialog
        )

    def moved_on(self, name: str, target: Any) -> None:
        """A step that commits nothing ran after the yes.

        Its question is the next thing on the page. On the way through one
        cancellation the agent may also give a reason, continue and turn down an
        offer; for money and account access only looking comes in between.
        """
        if name in _LOOKS:
            return
        seen = target if isinstance(target, dict) else {}
        on_the_way = name in _INPUTS or name.startswith("select_dropdown") or (
            name in _CLICKS and bool(
                _ONWARD.match(in_english(str(seen.get("label") or "")))
                or (seen.get("tag") in _FIELD_TAGS and not _is_button_input(seen))
            )
        )
        self._approved = {
            key: (at, first) for key, (at, first) in self._approved.items()
            if first.kind == PAYMENT_KIND or (on_the_way and first.severity != "confirm")
        }

    def note(
        self, step: CommitStep, *, approved: bool, now: float, by: str = "user",
        covered: bool = False,
    ) -> None:
        # Money asked about before another commit is no longer the next thing on the page.
        self._approved = {
            key: (at, first) for key, (at, first) in self._approved.items()
            if first.kind in {step.kind, PAYMENT_KIND} or first.severity != "confirm"
        }
        if approved and by == "user" and not covered:
            self._approved[self._key(step)] = (now, step)
        elif step.kind != PAYMENT_KIND:
            self._approved.pop(self._key(step), None)
        self.record.append(
            {**step.to_dict(), "decision": "approved" if approved else "declined", "by": by}
        )


_CURRENCIES: Final[dict[str, str]] = {
    "€": "eur", "euro": "eur", "euros": "eur", "$": "usd", "dollar": "usd", "dollars": "usd",
    "£": "gbp", "pound": "gbp", "pounds": "gbp",
}


def _sums(text: str) -> set[tuple[int, str, str]]:
    """The sums of money in ``text``, each as one value: "$1,000.00" is "1000 USD"."""
    found = set()
    for match in _SUM.finditer(text):
        sign = re.sub(r"[\d\s.,:)-]", "", match.group()).casefold()
        number = re.sub(r"[^\d.,]", "", match.group()).strip(".,")
        # Three digits after a point are thousands, except behind a leading zero.
        parts = re.fullmatch(r"(0|.*?)(?:[.,](\d{1,2}|\d{4,}|(?<=^0.)\d+))?", number)
        whole, cents = parts.groups() if parts else (number, None)
        found.add((
            int(re.sub(r"\D", "", whole) or 0), (cents or "").rstrip("0"),
            _CURRENCIES.get(sign, sign),
        ))
    return found


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+", text))


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))


#: Why a run that did not finish needs the person, read from its own report.
_BLOCKERS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        "human_verification",
        re.compile(r"captcha|human verification|verify (that )?you are (a )?human|robot", re.I),
    ),
    (
        "two_factor",
        re.compile(
            r"\b2fa\b|two[- ]factor|two[- ]step|verification code|authenticat(or|ion) (app|code)|"
            r"one[- ]time (code|password)|\botp\b|security code|passkey",
            re.I,
        ),
    ),
    (
        "login",
        re.compile(
            r"sign[- ]?in|log[- ]?in|logged out|not logged in|not signed in|password|"
            r"credentials|authenticate",
            re.I,
        ),
    ),
)


def blocker_hint(
    result: dict[str, Any], *, takeover_tool: str, login_tool: str
) -> dict[str, str] | None:
    """The next step for a run that stopped at something only the person can pass.

    A run that ends at a login, a second factor or a human check is not a dead
    end: the browser stays on that page, and the person either takes it over
    or stores a login. The hint names the tool for that, so the caller acts on
    it instead of handing the person a link.
    """
    if result.get("ok"):
        return None
    report = " ".join(
        str(part or "")
        for part in (result.get("final_result"), result.get("error"), *(result.get("errors") or []))
    )
    for blocker, pattern in _BLOCKERS:
        if not pattern.search(report):
            continue
        urls = result.get("urls") or []
        page = str(urls[-1]) if urls else ""
        if blocker == "login":
            do = (
                f"The browser is waiting on the sign-in page. Call {takeover_tool} so the "
                f"person signs in there themselves, or {login_tool} to store a login for "
                "this site; then call society_browser again to continue from that page."
            )
        else:
            do = (
                f"The browser is waiting at this check. Call {takeover_tool} and say what "
                "the person has to do on the page (enter the code, solve the check); "
                "then call society_browser again to continue from that page."
            )
        return {"blocked_on": blocker, "page": page, "next_action": do}
    return None
