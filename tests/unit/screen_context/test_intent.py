"""Visual-intent classification: the three-valued verdict.

The cases below are the behaviour contract, not a sample. Two of them are
regressions waiting to happen and are pinned deliberately:

* a look-verb inside an idiom ("looks like", "mal sehen", "a ver si") must not
  capture — this is the failure mode ``dodaios/brain/cu_gate.py`` hit in
  production with product names, and the same masking approach is used here;
* a plain content question must produce neither a capture nor a question,
  because a feature that interrupts to ask "shall I look?" on every third turn
  is worse than one that never looks at all.
"""
from __future__ import annotations

import time

import pytest

from dodaios.screen_context.intent import (
    SUPPORTED_CLARIFY_LOCALES,
    agreed_request,
    clarifying_question,
    classify,
    only_looks,
    requests_screen_operation,
)
from dodaios.screen_context.models import VisualIntent


@pytest.mark.parametrize(
    "utterance",
    [
        # -- English
        "can you see this?",
        "take a look at this",
        "look at the error",
        "what does it say?",
        "read this out to me",
        "what's on my screen?",
        "check this out",
        "take a screenshot",
        "look at my screen",
        "analyze the screenshot",
        "what can you see on my monitor?",
        "inspect the current window",
        # -- German (the two phrasings the feature is specified around)
        "Kannst du mal sehen?",
        "Kannst du mal schauen?",
        "Schau dir das an",
        "Schau dir das mal an",
        "schau mal",
        "guck dir das mal an",
        "siehst du das?",
        "was steht da?",
        "lies mir das vor",
        "auf dem Bildschirm ist eine Fehlermeldung",  # i18n-allow: DE input
        "Wenn sowas auf meinem Bildschirm ist, was bedeutet das?",  # i18n-allow: DE input
        "mach einen Screenshot",  # i18n-allow: DE input
        "Schau dir bitte meinen Bildschirm an",  # i18n-allow: DE input
        "Pruef bitte, was auf meinem Monitor steht",  # i18n-allow: DE input
        "Lies bitte dieses Fenster",  # i18n-allow: DE input
        "Kannst du meinen Bildschirm anschauen?",  # i18n-allow: DE input
        "Was steht in diesem Fenster?",  # i18n-allow: DE input
        # Spoken German uses the anglicisms freely; the miss sent a live turn
        # into a blind tool loop instead of the one-shot look (voice session
        # 2026-08-06 20:51). i18n-allow: German speech-input fixtures
        (
            "Hallo, hallo, ich wollte mal wissen, irgendwas, "  # i18n-allow
            "was du auf meinen Screen siehst."  # i18n-allow: DE input
        ),
        "Was ist auf meinem Display?",  # i18n-allow: DE input
        "Was siehst du auf meinem Screen?",  # i18n-allow: DE input
        # -- Spanish
        "mira esto",
        "puedes ver esto?",
        "que dice ahi?",
        "echa un vistazo",
        "haz una captura de pantalla",
        "analiza esta captura de pantalla",
        "que ves en mi monitor",
        # -- European Portuguese
        "Vê o meu ecrã.",
        "O que está no ecrã?",
        "Consegues ver isto?",
        "Dá uma vista de olhos.",
        "Tira-me uma captura de ecrã.",
        "O que diz aí?",
        "Lê a mensagem de erro",
    ],
)
def test_unambiguous_requests_capture(utterance: str) -> None:
    verdict = classify(utterance)
    assert verdict.wants_capture, f"{utterance!r} -> {verdict.intent}"
    assert verdict.evidence, "an unambiguous verdict must record its evidence"


@pytest.mark.parametrize(
    "utterance",
    [
        "click the button on my screen",
        "look at this and then scroll down",
        "use Computer-Use and take a screenshot",
        "submit this form on my screen",
        "zoom in on my screen",
        "save this document on my screen",
        "delete this file on my screen",
        "Refresh this page",
        "Log in",
        "Would you mind clicking the button?",
        "Klick den Knopf auf meinem Bildschirm",  # i18n-allow: DE input
        "Kannst du den Button auf meinem Bildschirm anklicken?",  # i18n-allow: DE input
        "Bitte den Knopf auf meinem Bildschirm anklicken",  # i18n-allow: DE input
        "Schau dir das an und scrolle dann nach unten",  # i18n-allow: DE input
        "pulsa el botón en mi pantalla",
        "Clica no botão no meu ecrã",
        "Fecha esta janela.",
        "Abre esta página no meu ecrã",
        "Explica o que está no meu ecrã e depois fecha a janela.",
        "Explain this, then close the window.",
    ],
)
def test_desktop_operations_belong_to_computer_use(utterance: str) -> None:
    assert requests_screen_operation(utterance)
    assert classify(utterance).intent is VisualIntent.NONE


@pytest.mark.parametrize(
    "utterance",
    [
        # i18n-allow: German speech-input fixtures
        "Mach das Fenster zu",  # i18n-allow: DE input
        "Mach den Browser auf",  # i18n-allow: DE input
        "Bitte mach den Browser auf",  # i18n-allow: DE input
        "Mach das Fenster zu, bitte",  # i18n-allow: DE input
        "Machst du das Fenster zu?",  # i18n-allow: DE input
        "Fahr den Rechner runter",  # i18n-allow: DE input
        "Schalt den Bildschirm aus",  # i18n-allow: DE input
        "Klapp das Menü zu",  # i18n-allow: DE input
        # The joined infinitive is the same verb with the particle back on the
        # front — the shape a transcript usually carries.
        "Kannst du das Fenster zumachen?",  # i18n-allow: DE input
        "Kannst du bitte den Browser aufmachen?",  # i18n-allow: DE input
        # A look glued to an action: the action owns the turn.
        "Schau mal hier. Mach das Fenster zu.",  # i18n-allow: DE input
        "Schau dir das an und mach das Fenster zu",  # i18n-allow: DE input
    ],
)
def test_german_separable_verbs_are_desktop_operations(utterance: str) -> None:
    """A separable verb parks its particle at the clause END.

    Anchoring action verbs on the clause-initial token saw only the bare stem
    ("mach"), so an unambiguous command read as a pure look while
    ``dodaios/brain/cu_gate.py`` already read the same sentence as an action.
    """
    assert requests_screen_operation(utterance)
    assert classify(utterance).intent is VisualIntent.NONE


@pytest.mark.parametrize(
    "utterance",
    [
        # The particle words are ordinary prepositions mid-clause. These are
        # the sentences the separable-verb rule must never swallow.
        # i18n-allow: German speech-input fixtures
        "Was ist da auf dem Bildschirm?",  # i18n-allow: DE input
        "Was siehst du auf meinem Monitor?",  # i18n-allow: DE input
        "Was steht da auf dem Bildschirm?",  # i18n-allow: DE input
        "Schau mal auf meinen Bildschirm",  # i18n-allow: DE input
    ],
)
def test_a_particle_word_alone_is_not_an_operation(utterance: str) -> None:
    assert not requests_screen_operation(utterance)
    assert classify(utterance).wants_capture


@pytest.mark.parametrize(
    "utterance",
    [
        # A separable stem with no clause-final particle, and nouns that merely
        # start with one. i18n-allow: German speech-input fixtures
        "Mach dir keine Sorgen um das Update",  # i18n-allow: DE input
        "Was macht das Programm auf dem Bildschirm?",  # i18n-allow: DE input
        "Die Ausfahrt Nummer 3 ist gesperrt",  # i18n-allow: DE input
        "Ich fahre morgen nach Berlin",  # i18n-allow: DE input
    ],
)
def test_separable_stems_without_a_closing_particle_stay_quiet(utterance: str) -> None:
    assert not requests_screen_operation(utterance)


@pytest.mark.parametrize(
    "utterance",
    [
        "which button should I click on my screen?",
        "Welchen Knopf soll ich auf meinem Bildschirm anklicken?",  # i18n-allow: DE input
        "¿qué botón debo pulsar en mi pantalla?",
    ],
)
def test_operation_advice_remains_a_read_only_look(utterance: str) -> None:
    assert not requests_screen_operation(utterance)
    assert classify(utterance).wants_capture


@pytest.mark.parametrize(
    "utterance",
    [
        "I clicked the button and now this error is on my screen",
        "can you explain which button to click on my screen?",
        "Save is greyed out on my screen",
        # i18n-allow: German speech-input fixtures
        (
            "Ich habe den Knopf angeklickt und jetzt ist der Fehler "  # i18n-allow
            "auf meinem Bildschirm"  # i18n-allow
        ),
        "Kannst du erklären, welchen Knopf ich auf meinem Bildschirm anklicken soll?",  # i18n-allow
        "Pulsé el botón y ahora aparece este error en mi pantalla",
    ],
)
def test_past_actions_and_action_advice_never_drive_the_desktop(utterance: str) -> None:
    assert not requests_screen_operation(utterance)
    assert classify(utterance).wants_capture


@pytest.mark.parametrize(
    "utterance",
    [
        "look at this window",
        "what does it say in this dialog?",
        "can you see this tab?",
        "schau dir dieses Fenster an",
        "was steht da in diesem Dialog?",
        "mira esta ventana",
        "Olha para esta janela",
    ],
)
def test_window_scope_is_detected(utterance: str) -> None:
    assert classify(utterance).intent is VisualIntent.WINDOW


@pytest.mark.parametrize(
    "utterance",
    [
        "what is that?",
        "why is this?",
        "can you check that?",
        "was ist das?",  # i18n-allow: DE input
        "Was ist das denn?",  # i18n-allow: DE input
        "warum ist das?",  # i18n-allow: DE input
        "kannst du das mal prüfen?",  # i18n-allow: DE input
        "que es esto?",
        "puedes revisar?",
        "O que é isto?",
        "podes verificar?",
    ],
)
def test_weak_signals_ask_instead_of_capturing(utterance: str) -> None:
    verdict = classify(utterance)
    assert verdict.intent is VisualIntent.AMBIGUOUS, f"{utterance!r}"
    assert verdict.needs_clarification
    assert not verdict.wants_capture, "an ambiguous turn must NEVER capture"


@pytest.mark.parametrize(
    "utterance",
    [
        # Plain content questions — the overwhelmingly common case.
        "what did we just talk about?",
        "was haben wir besprochen?",
        "explain recursion to me again",
        "wie spät ist es?",  # i18n-allow: DE input
        "remind me to call the dentist tomorrow",
        # A deictic followed by a content word is a DETERMINER: the sentence
        # is about that word, not the screen. "Was ist das  # i18n-allow: quoted DE input
        # Beliebteste?" continued a boxing conversation and  # i18n-allow: quoted DE input
        # Jarvis derailed it twice with its clarifying question
        # (voice session 2026-08-06 18:33).
        "Was ist das Beliebteste?",  # i18n-allow: DE input — the live nag
        "Was waren die zehn besten Boxer der Geschichte?",  # i18n-allow
        "Warum ist das Wetter heute so schlecht?",  # i18n-allow: DE input
        "Stimmt das Gerücht über die neuen Preise?",  # i18n-allow: DE input
        "Was bedeutet das Wort Serendipität?",  # i18n-allow: DE input
        "Was kostet das Programm?",  # i18n-allow: DE input
        "Das Menü im Restaurant war fantastisch",  # i18n-allow: DE input
        "what is that movie about?",
        "why is that happening so often?",
        "what about that restaurant we discussed?",
        # A look-verb or check-verb WITH a content object is a lookup/research
        # request — the screen answers nothing about it.
        "Schau mal, was kosten die Flüge nach Rom?",  # i18n-allow: DE input
        "Kannst du mal schauen, ob es morgen regnet?",  # i18n-allow: DE input
        "Kannst du mir die Nachrichten vorlesen?",  # i18n-allow: DE input
        "Lies mir das Buch vor",  # i18n-allow: DE input
        "can you check the weather for tomorrow?",
        "have a look at the flight prices",
        "take a look at the hotel reviews",
        "what does the contract say about cancellation?",
        "read the news to me",
        "did you get that message from Anna?",
        "puedes revisar el precio del bitcoin?",
        "échale un vistazo a los precios de los vuelos",
        "mira esta receta de pasta",
        # Idioms that merely CONTAIN a look/see verb.
        "that looks like a good plan",
        "let's see what happens",
        "I see, that makes sense",
        "can you look into the billing issue?",
        "look for a cheaper flight",
        "mal sehen was daraus wird",  # i18n-allow: DE input
        "das sieht gut aus",  # i18n-allow: DE input
        "schauen wir mal",
        "ya veo, gracias",
        "vamos a ver que pasa",
        "Qual é a capital de Portugal?",
        "Vamos lá ver o que acontece",
        "Estou a ver, obrigado",
        "Dá uma vista de olhos aos preços dos voos",
    ],
)
def test_non_visual_turns_are_left_alone(utterance: str) -> None:
    verdict = classify(utterance)
    assert verdict.intent is VisualIntent.NONE, f"{utterance!r} -> {verdict.intent}"


@pytest.mark.parametrize(
    "utterance",
    [
        "How can you look at my screen?",
        "How do I let you take a screenshot?",
        "What happens when I ask for a screenshot?",
        "Wie kannst du meinen Bildschirm sehen?",  # i18n-allow: DE input
        "Wie kann ich dir meinen Bildschirm zeigen?",  # i18n-allow: DE input
        "Was passiert, wenn ich Screenshot sage?",  # i18n-allow: DE input
        "Como puedes ver mi pantalla?",  # i18n-allow: ES input
        "Como podes ver o meu ecrã?",
        "Como é que posso fazer uma captura de ecrã?",
    ],
)
def test_product_questions_are_not_capture_consent(utterance: str) -> None:
    assert classify(utterance).intent is VisualIntent.NONE


def test_idiom_masking_does_not_veto_a_real_request() -> None:
    """An idiom and a real request in one sentence must still capture.

    Masking rather than vetoing is exactly what makes this work; a veto would
    drop the request because the sentence also contains "looks like".
    """
    verdict = classify("that looks like an error — can you see this?")
    assert verdict.wants_capture


def test_empty_turn_is_never_a_request() -> None:
    """Non-conversational callers reach the service without an utterance."""
    assert classify("").intent is VisualIntent.NONE
    assert classify("   ").intent is VisualIntent.NONE


def test_umlauts_and_accents_match_without_diacritics() -> None:
    umlaut = classify("kannst du das mal prüfen?")  # i18n-allow: DE input
    assert umlaut.intent is VisualIntent.AMBIGUOUS
    assert classify("mira esta pestaña").intent is VisualIntent.WINDOW


@pytest.mark.parametrize("locale", sorted(SUPPORTED_CLARIFY_LOCALES))
def test_every_supported_locale_has_a_clarifying_question(locale: str) -> None:
    """§1.3: a phrase table carries ALL supported languages, never de/en only."""
    question = clarifying_question(locale)
    assert question and question.strip().endswith("?")


def test_clarifying_question_falls_back_for_an_unknown_locale() -> None:
    """A locale with no entry gets the default, never an empty string."""
    assert clarifying_question("fr") == clarifying_question("en")
    assert clarifying_question("") == clarifying_question("en")


def test_clarifying_question_accepts_a_full_bcp47_tag() -> None:
    assert clarifying_question("de-DE") == clarifying_question("de")
    assert clarifying_question("es_ES") == clarifying_question("es")
    assert clarifying_question("pt-PT") == clarifying_question("pt") != clarifying_question("en")


@pytest.mark.parametrize(
    "utterance",
    [
        "What do you see on my screen?",
        "Can you explain what's on my screen?",
        "Summarize what's on my screen",
        "Translate the text on my screen",
        "What does the error on my screen mean?",
        "Can you help me understand the chart on my screen?",
        "What does the send button on my screen do?",
        "Who sent the message on my screen?",
        "How many tabs are open on my screen?",
        "Make a screenshot and describe it",
        "Look at my screen. What should I do?",
        "Kannst du mir den Text auf meinem Bildschirm vorlesen?",  # i18n-allow: DE input
        "Was ist auf meinem Bildschirm falsch?",  # i18n-allow: DE input
        "Was ist auf meinem Display?",  # i18n-allow: DE input
        "Mach mal einen Screenshot",  # i18n-allow: DE input
        "Was macht das Programm auf meinem Bildschirm?",  # i18n-allow: DE input
        "Was steht in der Mail auf meinem Bildschirm?",  # i18n-allow: DE input
        "Traduce el texto de mi pantalla",
        "\u00bfQu\u00e9 tengo que hacer en mi pantalla?",
        "Haz una captura de pantalla",
        "Explica o erro no meu ecr\u00e3",
        "O que faz este programa no meu ecr\u00e3?",
        # What follows the look tells or asks, or it is a second thing to look at.
        "Look at my screen and quickly suggest a title",
        "Take a look at my screen and see what's wrong",
        "Take a screenshot and explain it",
        "Compare the chart and table on my screen",
        "What do the red and green lines on my screen mean?",
        "Nova, what is on my screen and is it safe?",
        "Schau auf meinen Bildschirm und lies mir das vor",  # i18n-allow: DE input
        "Kannst du auf meinen Bildschirm schauen und das zusammenfassen?",  # i18n-allow: DE input
        "Mira mi pantalla y expl\u00edcame el error",
        "Olha para o meu ecr\u00e3 e resume o artigo",
        # What is on the screen has the name of something to do.
        "Summarize the page on my screen",
        "Is the login page on my screen real?",
        "Is this update on my screen real?",
        "Explain the error log on my screen",
        "What does the sign up form on my screen ask for?",
        "What time is the call on my screen?",
        "Was bedeutet die Stelle auf meinem Bildschirm?",  # i18n-allow: DE input
        "\u00bfQu\u00e9 fecha sale en mi pantalla?",
        "\u00bfLa reserva en mi pantalla es para dos?",
        "Mira mi pantalla y me lo explicas",
        "O que diz a p\u00e1gina no meu ecr\u00e3?",
        "Qual \u00e9 o n\u00famero de telefone no meu ecr\u00e3?",
        # A question about what should be, or what the screen says must be done, is no wish.
        "What should the total on my screen be?",
        "Do I need the update on my screen?",
        "The page on my screen says you have to wait, is that real?",
        "Look at my screen and check in which year this was written",
        "Look at my screen and give me the total",
        "Was soll die Meldung auf meinem Bildschirm bedeuten?",  # i18n-allow: DE input
        "Ich will das auf meinem Bildschirm verstehen",  # i18n-allow: DE input
        "\u00bfPara qu\u00e9 necesito el archivo en mi pantalla?",
        "Preciso da atualiza\u00e7\u00e3o no meu ecr\u00e3?",
    ],
)
def test_a_look_stays_a_look_however_it_is_phrased(utterance: str) -> None:
    assert classify(utterance).intent in (VisualIntent.SCREEN, VisualIntent.WINDOW)
    assert only_looks(utterance)


@pytest.mark.parametrize(
    "utterance",
    [
        "Look at my screen and do it",
        "Look at my screen, now do that please",
        "Look at this and send it to Anna",
        "Look at my screen and tell Anna what it says",
        "Look at my screen and add the date to my calendar",
        "Look at my screen and follow the instructions",
        "Take a screenshot and email it to Tom",
        "Schau auf meinen Bildschirm und mach das",  # i18n-allow: DE input
        "Schau auf meinen Bildschirm und trag das in den Kalender ein",  # i18n-allow: DE input
        "Mach einen Screenshot und schick ihn Tom",  # i18n-allow: DE input
        "Pr\u00fcfe und schicke Anna das von meinem Bildschirm",  # i18n-allow: DE input
        "Mira mi pantalla y a\u00f1\u00e1delo al calendario",
        "Mira mi pantalla y hazlo",
        "Olha para o meu ecr\u00e3 e corrige o erro",
        "Olha para o meu ecr\u00e3 e faz isso",
        # Verbs that are on no list: their place in the sentence says it.
        "Look at my screen and take a note",
        "Look at my screen and archive that mail",
        "Look at my screen and text Tom",
        "Look at my screen and then debug this",
        "Look at my screen. Archive that mail.",
        "Take a screenshot and crop it",
        "Can you please rewrite the text on my screen?",
        "Extract the table on my screen",
        "Schau auf meinen Bildschirm und pack das in meine Notizen",  # i18n-allow: DE input
        "Kannst du auf meinen Bildschirm schauen und das archivieren?",  # i18n-allow: DE input
        "Mira mi pantalla y archiva el correo",
        "Haz una captura de pantalla y arch\u00edvala",
        "Olha para o meu ecr\u00e3 e arquiva o email",
        "Podes arquivar o email no meu ecr\u00e3?",
        "Update this on my screen",
        "Do that again on my screen",
        "Look at my screen and log on to the server",
        "Kannst du das korrigieren auf meinem Bildschirm?",  # i18n-allow: DE input
        "Paga la factura de mi pantalla",
        "Mira mi pantalla y me lo guardas",
        "Olha para o meu ecr\u00e3 e telefona ao Jo\u00e3o",
        "What does this dialog say? Send it to Anna",
        # A wish says what is to be done without a word of doing.
        "I want this page as a PDF",
        "I'd like the text on my screen in my notes",
        "What is this? I need it as CSV",
        "This button should be green",
        "The title on this page has to be shorter",
        "Diese Seite brauche ich als PDF",  # i18n-allow: DE input
        "Die Schrift auf meinem Bildschirm muss gr\u00f6\u00dfer sein",  # i18n-allow: DE input
        "Quiero esta p\u00e1gina en PDF",
        "Este bot\u00e3o no meu ecr\u00e3 deve ser verde",
        "Preciso do texto no meu ecr\u00e3 em CSV",
        # Going on with what the screen shows.
        "Look at my screen and do the next step",
        "Look at my screen and do what it says",
        "Look at my screen and just carry on",
        "Look at my screen and give it to the team",
        "Look at my screen and check in for the flight",
        "Schau auf meinen Bildschirm und tu, was da steht",  # i18n-allow: DE input
        "Mira mi pantalla y contin\u00faa",
        "Olha para o meu ecr\u00e3 e segue",
    ],
)
def test_a_look_with_something_to_do_is_more_than_a_look(utterance: str) -> None:
    assert not only_looks(utterance)


@pytest.mark.parametrize(
    ("asked", "reply", "looks"),
    [
        ("What does this dialog say?", "yes", True),
        ("What is that?", "Yes, do it please", True),
        ("Was ist das?", "ja, mach das", True),  # i18n-allow: DE input
        ("\u00bfQu\u00e9 es esto?", "s\u00ed, hazlo", True),
        ("O que \u00e9 isto?", "sim, faz isso", True),
        ("What does this dialog say? Send it to Anna", "yes", False),
        ("What is that?", "yes, and send it to Anna", False),
        ("What is that?", "yes, and then do it", False),
        ("What is this? I want it in my notes", "yes", False),
        ("Was ist das?", "ja, mach einen Termin daraus", False),  # i18n-allow: DE input
    ],
)
def test_a_yes_stands_for_the_request_it_answers(asked: str, reply: str, looks: bool) -> None:
    assert only_looks(agreed_request(asked, reply)) is looks


def test_a_long_run_of_filler_words_is_judged_at_once() -> None:
    started = time.monotonic()
    only_looks("Look at my screen and " + "kindly " * 24 + "!")
    assert time.monotonic() - started < 5  # 26 s when two parts of the pattern took each word
