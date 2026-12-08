"""A final caption may recover a lost delegation only for an explicit new agent."""

import pytest

from dodaios.live.launch_order import (
    is_additive_request,
    is_status_aside,
    requests_launch,
    withdraws_launch,
)


@pytest.mark.parametrize("order, aside", [
    ("Could you put a coding agent on testing the calendar import, please?",
     "Oh, and while that gets under way, what are the other agents working on?"),
    ("Kannst du bitte einen Agenten losschicken, der den Kalender prüft?",  # i18n-allow
     "Wie weit sind die anderen Agenten?"),  # i18n-allow: synthetic speech
    ("¿Puedes iniciar un agente para probar el calendario?",
     "Mientras tanto, ¿qué están haciendo los otros agentes?"),
    ("Podes criar um agente para testar o calendário?",
     "Entretanto, como estão os outros agentes?"),
])
def test_recognizes_new_work_and_an_independent_status_question(order, aside):
    assert requests_launch(order)
    assert is_status_aside(aside)
    assert not withdraws_launch(aside)


@pytest.mark.parametrize("utterance", [
    "Create a list of agents.",
    "Create an agent report.",
    "Open the thread about calendars.",
    "Send a coding agent a reminder.",
    "Start an agent-based simulation.",
    "Open a report about agents.",
    "Start a coding agent only if I confirm.",
    "Start a coding agent? No, do not.",
    "Start a coding agent. Actually, cancel that.",
    "Could you explain how to create a coding agent?",
    "Öffne eine Liste der Agenten.",  # i18n-allow: synthetic speech
    "Crea una lista de agentes.",
    "Cria uma lista de agentes.",
])
def test_mentioning_an_agent_does_not_authorize_a_create(utterance):
    assert not requests_launch(utterance)


@pytest.mark.parametrize("utterance", [
    "Cancel the music.",
    "Don't forget to check on the other agents.",
    "While that runs, stop the timer.",
])
def test_other_work_does_not_withdraw_the_pending_launch(utterance):
    assert not withdraws_launch(utterance)


def test_an_independent_question_and_a_correction_have_different_authority():
    assert is_status_aside("What are my agents doing right now?")
    assert is_status_aside("Check the status of the coding agents.")
    assert is_additive_request("While that runs, tell me the build status.")
    assert not is_status_aside("While that runs, tell me the build status.")
    assert not is_status_aside("While that runs, check on the agent named Meadow.")
    assert not is_status_aside("Send the status to the coding agent.")
    assert not is_status_aside("Actually, inspect the existing coding agent instead.")
    assert not is_additive_request("Instead of starting it, also show the build status.")


def test_recognizes_a_disfluent_second_part_of_an_explicit_order():
    assert requests_launch(
        "That covers the setup. Could you open the sample calendar and spawn a, um, "
        "a small testing agent that checks imports?"
    )
    assert not requests_launch(
        "Could you explain how to open the calendar and spawn a testing agent?"
    )
    assert not requests_launch(
        "Could you describe how to open the calendar and spawn a testing agent?"
    )
    assert requests_launch(
        "Please open the example and spawn a, uh, a Meadow CLI, Meadow CLI agent, "
        "that checks keyboard navigation."
    )
    assert not requests_launch("Spawn a process for the Meadow agent to connect to.")
    assert not requests_launch(
        'Read the instruction "Open the calendar and spawn a testing agent."'
    )


def test_polite_order_with_a_spoken_model_name():
    order = "Ich möchte bitte kurz, dass du einen Meadow Neon Agent startest."  # i18n-allow
    assert requests_launch(order)
    assert not requests_launch("Erklär mir, wie du einen Meadow Neon Agent startest.")  # i18n-allow
