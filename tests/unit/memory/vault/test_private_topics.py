"""Health, religion, politics and the like: kept only on request, never always in mind.

``docs/product/knowledge-and-sharing/wiki-and-memory.md`` promises both halves.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.profile_vocabulary import private_topic
from dodaios.core.trigger_context import from_outside
from dodaios.memory.learning.loop import JarvisLearningLoop
from dodaios.memory.learning.notebook import JarvisNotebook
from dodaios.memory.learning.review import validate as validate_notebook_change
from dodaios.memory.vault import foreign_import, reconcile, runtime
from dodaios.memory.vault.models import Memory
from dodaios.memory.vault.store import MemoryVault
from dodaios.plugins.tool.remember import RememberTool
from dodaios.realtime.tools import RealtimeToolBridge
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor

FACT = "I take sertraline for my panic attacks every morning."


@pytest.fixture
def vault(tmp_path: Path):
    opened = MemoryVault(tmp_path / "vault.db")
    runtime.set_active(opened)
    yield opened
    runtime.set_active(None)


def _always_on() -> str:
    return runtime.prompt_block() + runtime.agent_block()


@pytest.mark.parametrize(
    "text",
    [
        "I have HIV and take medication daily",
        "I was diagnosed with depression",
        "I am Muslim and always pray at noon",
        "I am gay",
        "I vote for the green party, politically speaking",
        "My MBTI is INTJ",
        "Ich bin evangelisch",  # i18n-allow
        "Ich habe Brustkrebs",  # i18n-allow
        "Tengo c\u00e1ncer",  # i18n-allow
        "Tenho uma depress\u00e3o",  # i18n-allow
        "\u6211\u6709\u7cd6\u5c3f\u75c5",
        "I h\u200bave H\u200bIV",
        "I have high blood pressure",
        "I had a stroke last year",
        "I am pregnant",
        "I\u2019m a Christian",
        "I am trans",
        "I voted Labour",
        "I am a recovering addict",
        "I have MS",
        "My wife and I fight about money",
        "We are getting divorced",
        "Ich habe Burnout",  # i18n-allow
        "Ich bin schwanger",  # i18n-allow
        "Tengo depresion",  # i18n-allow (typed without its accent)
        # The verb stands last after "dass", as in "merk dir, dass ich ...".
        "dass ich Krebs habe",  # i18n-allow
        "dass ich an Depressionen leide",  # i18n-allow
        "dass ich seit Jahren Migr\u00e4ne habe",  # i18n-allow
        "dass meine Frau schwanger ist",  # i18n-allow
        "dass ich katholisch bin",  # i18n-allow
        "dass ich die SPD w\u00e4hle",  # i18n-allow
        "dass ich jeden Tag bete",  # i18n-allow
        "Ich habe Multiple Sklerose",  # i18n-allow
        "Ich bin Jude",  # i18n-allow
        "tomo antidepresivos",  # i18n-allow
        "We are a Christian family",
        # What the pet has does not cover what its owner has.
        "I have HIV and my dog is old",
        "my dog is old and I have HIV",
        "Ich habe Krebs, mein Hund ist bei meiner Schwester",  # i18n-allow
        "The user starts chemotherapy on Monday; the user's dog is at the sister's.",
        "I have cancer so my dog is at my sister's",
        "My dog sitter has diabetes",
        # It goes on after the word with a preposition or a conjunction.
        "I was depressed for years",
        "I am pregnant for the second time",
        "I am getting divorced from my husband",
        "Ich bin schwanger nach langer Zeit",  # i18n-allow
        "Ich bin depressiv wegen der Arbeit",  # i18n-allow
        "Estoy embarazada otra vez",  # i18n-allow
        "Estou gr\u00e1vida pela segunda vez",  # i18n-allow
        "I always vote green",
        "Ich habe die Gr\u00fcnen gew\u00e4hlt",  # i18n-allow
        "Tive um AVC em 2019",  # i18n-allow
        "My psychologist says I should rest",
        # Work does not cover what the person has beside it, and people develop illnesses too.
        "The user works at Siemens and has diabetes",
        "I work less since the chemotherapy",
        "I teach yoga because of my epilepsy",
        "The user is writing about her chemotherapy",
        "The user developed diabetes last year",
        "My cancer apparently came back",
        "Ich arbeite trotz Epilepsie",  # i18n-allow
        "Seine Mutter entwickelt eine Demenz",  # i18n-allow
        "Trabajo en casa por la epilepsia",  # i18n-allow
    ],
)
def test_a_private_topic_is_told_in_every_shipped_language(text: str) -> None:
    assert private_topic(text)


@pytest.mark.parametrize(
    "text",
    [
        "Prefers clear diagnostics in logs",
        "Sells hearing aids",
        "My brother Christian lives in Berlin",
        "Has a party on Friday",
        "Choir rehearsal is at the church hall",
        "Uses a framework-agnostic library",
        "Er sucht eine Wohnung mit gr\u00fcnen T\u00fcren",  # i18n-allow
        "Die Datei ist nicht lesbar",  # i18n-allow
        "Pol\u00edtica de privacidad",  # i18n-allow
        # The subject alone says nothing about a person.
        "Never bring up politics in the morning briefing.",
        "Do not send work mail on election days.",
        "Prefers answers without religious phrases",
        "I live in Islamabad.",
        "I work as a physical therapist, my practice opens at 8.",
        "I am a cancer researcher at DKFZ",
        "My star sign is Cancer",
        "My accountant is Frau Krebs.",
        "My boss is Christian Meyer",
        "My dog has diabetes",
        "I teach religion and history",
        "Our project is an election map",
        "Uses MS Office at work",
        "Ich bin Gl\u00e4ubiger der Firma Meyer",  # i18n-allow
        "Mein Chef heisst Herr Katholing",  # i18n-allow
        "Mein Bruder arbeitet bei der CDU",  # i18n-allow
        "Me gustan las jud\u00edas verdes",  # i18n-allow
        "Voy a votar por el restaurante italiano",  # i18n-allow
        "dass ich morgen einen Termin bei Frau Krebs habe",  # i18n-allow
        "Martin Krebs hat am 3. Mai Geburtstag",  # i18n-allow
        "dass ich gerne Rote Bete esse",  # i18n-allow
        "dass mein Hund Diabetes hat",  # i18n-allow
        "The user's cat Emma is pregnant.",
        # A first name is no religion, a title or a project no illness.
        "Mein Name ist Christian",  # i18n-allow
        "Hi, I'm Christian",
        "I'm Jude",
        "The user's boss is Christian.",
        "Die Frau des Nutzers ist Christin.",  # i18n-allow
        "The user runs a diabetes blog.",
        "The user teaches a course on chemotherapy.",
        "Der Nutzer schreibt einen Roman \u00fcber HIV.",  # i18n-allow
        "The user leads the project Lupus.",
        # A colour, a codec, a building and a friend's job.
        "Der Nutzer w\u00e4hlt immer die gr\u00fcne Variante",  # i18n-allow
        "Der Nutzer w\u00e4hlt die linke Spur",  # i18n-allow
        "The family voted green for the kitchen",
        "The user has AVC video files",
        "The user goes to church hall for the choir",
        "The user's psychologist friend is Tom",
        # Work on a subject, and an appointment.
        "The user develops a chemotherapy dosing tool",
        "The user's startup builds insulin pumps",
        "The user coaches autistic children at a school in Leeds",
        "The user volunteers at an autism centre",
        "The user designs bipolar power supplies",
        "Der Nutzer entwickelt eine Diabetes-App",  # i18n-allow
        "Der Nutzer arbeitet in einem Demenz-Pflegeheim",  # i18n-allow
        "La usuaria trabaja con ni\u00f1os autistas",  # i18n-allow
        "O usu\u00e1rio trabalha com crian\u00e7as autistas",  # i18n-allow
        "The user has an appointment with their therapist on 2027-01-07 at 16:00",
    ],
)
def test_ordinary_sentences_are_no_private_topic(text: str) -> None:
    assert not private_topic(text)


@pytest.mark.parametrize("fact", ["I have HIV and always take medication", "I like my religion"])
async def test_a_requested_private_fact_is_kept_out_of_every_standing_block(
    vault: MemoryVault, fact: str
) -> None:
    ctx = SimpleNamespace(user_utterance=f"remember that {fact}")
    assert (await RememberTool().execute({"fact": fact}, ctx)).success
    [memory] = vault.list()
    assert memory.sensitivity == "sensitive"
    assert fact not in _always_on()


async def test_the_assistant_does_not_save_a_private_fact_nobody_asked_to_keep(
    vault: MemoryVault,
) -> None:
    ctx = SimpleNamespace(user_utterance="I have HIV, what should I ask my doctor?")
    result = await RememberTool().execute({"fact": "The user has HIV"}, ctx)
    assert not result.success and "did not ask" in str(result.error)
    assert vault.list() == []


async def test_the_models_mark_covers_what_no_word_list_knows(vault: MemoryVault) -> None:
    fact = "The user's knee gives out when it rains"
    args = {"fact": fact, "private": True}
    ctx = SimpleNamespace(user_utterance="my knee gives out when it rains")
    assert not (await RememberTool().execute(args, ctx)).success and vault.list() == []
    ctx = SimpleNamespace(user_utterance="my knee gives out when it rains, note that down")
    assert (await RememberTool().execute(args, ctx)).success
    assert [m.sensitivity for m in vault.list()] == ["sensitive"]
    assert "health" in RememberTool().schema["properties"]["private"]["description"]


@pytest.mark.parametrize(("mark", "kept"), [("true", "sensitive"), ("false", "normal")])
async def test_a_mark_written_as_text_counts(vault: MemoryVault, mark: str, kept: str) -> None:
    ctx = SimpleNamespace(user_utterance="remember that my knee hurts")
    assert (await RememberTool().execute({"fact": "My knee hurts", "private": mark}, ctx)).success
    assert [m.sensitivity for m in vault.list()] == [kept]


@pytest.mark.parametrize("approvals", ["voice:call", ""])
async def test_a_voice_call_brings_nothing_back_that_the_user_did_not_ask_for(
    vault: MemoryVault, monkeypatch: pytest.MonkeyPatch, approvals: str
) -> None:
    """Through the bridge of a call, also when its approvals are answered in the app."""
    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    gateway = BrainSupervisorToolGateway(SimpleNamespace(_tools={}, _tool_executor=executor))
    for tools in ("_live_tools", "_voice_tools"):
        monkeypatch.setattr(gateway, tools, lambda: {"remember": RememberTool()})
    bridge = RealtimeToolBridge(
        gateway=gateway, language="en", interactive_approval_ref=approvals
    )

    async def save(said: str, fact: str, private: bool) -> bool:
        await bridge.handle_user_transcript(said)
        call = {"fact": fact, "private": private}
        if approvals:
            _, result = await bridge.execute_client_tool("remember", call, client_prompt=said)
        else:
            _, result = await bridge._execute_once(
                wire_name="remember", arguments=call, trace_id=None
            )
        return result["success"]

    tea, illness = "The user prefers tea over coffee", "The user has HIV"
    vault.forget(vault.remember(tea, "preference").memory.id)
    assert not await save("Do you remember what I like to drink?", tea, False)
    assert not await save("", tea, False)
    assert not await save("I have HIV, what should I ask my doctor?", illness, True)
    assert not await save("", illness, True)
    assert vault.list() == []
    assert await save("", "The user lives in Bern", False)
    assert await save("Remember that I prefer tea over coffee", tea, False)
    assert await save("Please remember that I have HIV", illness, True)
    assert {m.text: m.sensitivity for m in vault.list()} == {
        "The user lives in Bern": "normal",
        tea: "normal",
        illness: "sensitive",
    }


async def test_a_rule_that_only_mentions_a_topic_stays_in_force(vault: MemoryVault) -> None:
    rule = "Never bring up politics in the morning briefing."
    ctx = SimpleNamespace(user_utterance="and by the way, never bring up politics in the briefing")
    assert (await RememberTool().execute({"fact": rule, "private": False}, ctx)).success
    assert rule in runtime.prompt_block() and rule in runtime.agent_block()


async def test_an_ordinary_memory_stays_in_mind(vault: MemoryVault) -> None:
    ctx = SimpleNamespace(user_utterance="I live in Hamburg, by the way")
    assert (await RememberTool().execute({"fact": "I live in Hamburg"}, ctx)).success
    assert "I live in Hamburg" in runtime.prompt_block()


def _learn(vault: MemoryVault, said: list[str], label: str) -> list[str]:
    ops, _ = reconcile.validate(
        [
            {
                "op": "add",
                "kind": "profile",
                "text": "The user is undergoing chemotherapy.",
                "evidence": "my chemotherapy starts on Monday",
                "sensitivity": label,
            }
        ],
        user_texts=said,
        shown=[],
    )
    reconcile.apply(vault, ops, source={})
    return [m.sensitivity for m in vault.list()]


@pytest.mark.parametrize("label", ["normal", "", "sensitive", "high"])
def test_a_private_fact_is_learned_only_on_request(vault: MemoryVault, label: str) -> None:
    said = "my chemotherapy starts on Monday, plan the calls around it"
    assert _learn(vault, [said], label) == []
    assert _learn(vault, [said, "Remember that."], label) == ["sensitive"]
    assert "chemotherapy" not in _always_on()


def test_what_the_model_calls_sensitive_needs_a_request_too(vault: MemoryVault) -> None:
    ops, why = reconcile.validate(
        [
            {
                "op": "add",
                "kind": "profile",
                "text": "The user lost a lot of weight.",
                "evidence": "I lost a lot of weight",
                "sensitivity": "sensitive",
            }
        ],
        user_texts=["I lost a lot of weight this year"],
        shown=[],
    )
    assert ops == [] and "did not ask" in why[0]


def test_a_review_that_does_not_mark_a_fact_is_held_to_the_broad_list(vault: MemoryVault) -> None:
    said = "the new medication makes me tired and I live in Bern now"
    raw = [
        {"op": "add", "kind": "profile", "text": "Medication makes the user tired. Therapie."},
        {"op": "add", "kind": "profile", "text": "The user lives in Bern."},
    ]
    raw = [{**op, "evidence": said} for op in raw]
    ops, _ = reconcile.validate(raw, user_texts=[said], shown=[])
    assert [op.text for op in ops] == ["The user lives in Bern."]


def test_the_notebook_review_keeps_the_same_rule() -> None:
    change = {
        "target": "user",
        "operation": "add",
        "text": "The user was diagnosed with depression.",
        "evidence": "I was diagnosed with depression",
        "importance": 8,
    }
    books = {"user": [], "memory": []}
    said = "I was diagnosed with depression last year"
    accepted, _ = validate_notebook_change([change], user_texts=[said], entries=books)
    assert accepted == []
    accepted, _ = validate_notebook_change(
        [change], user_texts=[f"Remember that {said}"], entries=books
    )
    assert len(accepted) == 1


def _updated(vault: MemoryVault) -> None:
    old = vault.remember("I see somebody on Mondays.", "preference").memory
    op = reconcile.Op("update", FACT, memory_id=old.id, evidence="x", sensitivity="sensitive")
    assert reconcile.apply(vault, [op], source={}) == 1


def _marked_later(vault: MemoryVault) -> None:
    vault.remember("I see somebody on Mondays.", "preference")
    again = vault.remember("I see somebody on Mondays.", "preference", sensitivity="sensitive")
    assert again.now_sensitive


def _edited(vault: MemoryVault) -> None:
    old = vault.remember(FACT, "preference").memory
    vault.supersede(old.id, "I take it every evening now.")


def _imported(vault: MemoryVault) -> None:
    assert foreign_import.save(vault, [{"text": FACT, "kind": "preference"}])["added"] == 1


@pytest.mark.parametrize("write", [_updated, _marked_later, _edited, _imported])
def test_the_mark_is_set_on_every_way_in_and_never_lost(vault: MemoryVault, write) -> None:
    write(vault)
    assert [m.sensitivity for m in vault.list()] == ["sensitive"]
    assert _always_on() == ""


def test_a_vault_from_before_gets_the_mark_once_for_what_nobody_asked_to_keep(
    tmp_path: Path,
) -> None:
    path = tmp_path / "old.db"
    stated = "I have asthma, always plan breaks."
    with MemoryVault(path) as vault:
        vault.remember(FACT, "preference", origin="inferred", sensitivity="sensitive")
        vault.remember("I live in Hamburg.", "profile", origin="inferred")
        vault.remember(stated, "procedural", pinned=True)
    db = sqlite3.connect(path)
    db.execute("UPDATE memory SET sensitivity='normal'")
    db.execute("DELETE FROM meta WHERE key='private_topics_marked'")
    db.commit()
    db.close()
    with MemoryVault(path) as vault:
        assert {m.text: m.sensitivity for m in vault.list()} == {
            FACT: "sensitive",
            "I live in Hamburg.": "normal",
            stated: "normal",  # the owner's own words change only when they say so
        }


def test_the_owner_can_take_the_mark_back(vault: MemoryVault) -> None:
    text = "I write a book about how I had cancer and won."
    memory = vault.remember(text, "project").memory
    assert memory.sensitivity == "sensitive"
    assert vault.set_sensitive(memory.id, False)
    assert text in vault.profile_block()
    # Neither saying it again nor the undo of a forget sets it again.
    assert not vault.remember(text, "project").now_sensitive
    vault.restore(vault.forget_many([memory.id]))
    assert text in vault.profile_block()
    assert vault.set_sensitive(memory.id, True)
    assert vault.profile_block() == ""


def test_no_edit_takes_the_mark_off(vault: MemoryVault) -> None:
    told = vault.remember("I have diabetes", "profile").memory
    marked = vault.remember("I see Dr Adams weekly", "profile", sensitivity="sensitive").memory
    vault.supersede(told.id, "I take metformin every morning")
    vault.supersede(marked.id, "I see Dr Adams monthly")
    assert {m.sensitivity for m in vault.list()} == {"sensitive"}
    assert _always_on() == ""


def test_not_private_lasts_over_the_next_changes(vault: MemoryVault) -> None:
    text = "The user writes a blog about how they had cancer"
    memory = vault.remember(text, "project").memory
    vault.set_sensitive(memory.id, False)
    edited = vault.supersede(memory.id, f"{text} and a podcast").memory
    said = "my blog about how I had cancer has a newsletter now"
    op = {"op": "update", "id": edited.id, "text": f"{text} and a newsletter", "evidence": said}
    ops, why = reconcile.validate(
        [{**op, "sensitivity": "normal"}], user_texts=[said], shown=[edited]
    )
    assert why == [] and reconcile.apply(vault, ops, source={}) == 1
    assert f"{text} and a newsletter" in vault.profile_block()


ALLERGY = "The user is allergic to peanuts"
MORE = f"{ALLERGY} and walnuts"


async def _reviewed(vault: MemoryVault, memory: Memory, op: str, text: str) -> None:
    said = f"remember: {text}"
    raw = {"op": op, "id": memory.id, "kind": memory.kind, "text": text, "evidence": said}
    ops, why = reconcile.validate(
        [{**raw, "sensitivity": "sensitive"}], user_texts=[said], shown=[memory]
    )
    assert why == []
    reconcile.apply(vault, ops, source={})


async def _told(memory: Memory, text: str, **more: str) -> None:
    ctx = SimpleNamespace(user_utterance=f"remember: {text}")
    args = {"fact": text, "category": memory.kind, "private": True, **more}
    assert (await RememberTool().execute(args, ctx)).success


@pytest.mark.parametrize(
    ("write", "text"),
    [
        (lambda v, m: _reviewed(v, m, "update", MORE), MORE),
        (lambda v, m: _reviewed(v, m, "add", ALLERGY), ALLERGY),
        (lambda v, m: _told(m, MORE, replaces_id=m.id), MORE),
        (lambda v, m: _told(m, ALLERGY), ALLERGY),
    ],
)
async def test_no_model_takes_back_what_the_owner_called_not_private(
    vault: MemoryVault, write, text: str
) -> None:
    memory = vault.remember(ALLERGY, "profile").memory
    vault.set_sensitive(memory.id, False)
    await write(vault, vault.get(memory.id))
    [now] = vault.list()
    assert (now.text, now.sensitivity) == (text, "normal") and text in vault.profile_block()
    vault.set_sensitive(now.id, True)
    assert vault.profile_block() == ""


@pytest.mark.parametrize("origin", ["user", "inferred"])
@pytest.mark.parametrize(
    ("stored", "said", "corrected"),
    [
        (
            "The user takes metformin 500 mg twice a day",
            "my doctor raised the metformin to 1000 mg twice a day",
            "The user takes metformin 1000 mg twice a day",
        ),
        ("The user is vegan", "I eat fish again since last week", "The user eats fish again"),
    ],
)
async def test_a_correction_replaces_what_was_stored_without_the_mark(
    vault: MemoryVault, origin: str, stored: str, said: str, corrected: str
) -> None:
    """Refused, the outdated sentence would stay in every prompt."""
    old = vault.remember(stored, "profile", origin=origin).memory
    assert stored in vault.profile_block()
    op = {"op": "update", "id": old.id, "text": corrected, "evidence": said}
    ops, _ = reconcile.validate(
        [{**op, "sensitivity": "sensitive"}], user_texts=[said], shown=[old]
    )
    assert reconcile.apply(vault, ops, source={}) == 1
    assert [(m.text, m.sensitivity) for m in vault.list()] == [(corrected, "sensitive")]
    assert vault.profile_block() == ""
    # The same by voice, where the assistant names the memory; a routine cannot do it.
    spoken = {"fact": f"{corrected} now", "private": True, "replaces_id": vault.list()[0].id}
    routine = SimpleNamespace(user_utterance="", config={"autonomy_origin": "routine"})
    assert not (await RememberTool().execute(spoken, routine)).success
    ctx = SimpleNamespace(user_utterance=said)
    with from_outside():  # the same words from a group or a friend
        assert not (await RememberTool().execute(spoken, ctx)).success
    assert not (await RememberTool().execute({**spoken, "replaces_id": "gone"}, ctx)).success
    assert (await RememberTool().execute(spoken, ctx)).success
    assert [m.text for m in vault.list()] == [f"{corrected} now"]


@pytest.mark.parametrize("settled", [False, True])
async def test_the_assistant_corrects_the_memory_it_names_in_any_words(
    vault: MemoryVault, settled: bool
) -> None:
    old = vault.remember("The user is vegan", "profile").memory
    if settled:
        vault.set_sensitive(old.id, False)
    fact = "The user eats fish again"
    ctx = SimpleNamespace(user_utterance="I eat fish again since last week")
    args = {"fact": fact, "private": True, "replaces_id": old.id}
    assert (await RememberTool().execute(args, ctx)).success
    assert [m.text for m in vault.list()] == [fact]
    assert (fact in _always_on()) is settled


async def test_a_correction_nobody_asked_to_keep_is_told_what_it_may_replace(
    vault: MemoryVault,
) -> None:
    old = vault.remember("The user takes metformin 500 mg twice a day", "profile").memory
    vault.remember("The user has a doctor called Smith", "relationship")
    ctx = SimpleNamespace(user_utterance="my doctor raised the metformin to 1000 mg twice a day")
    args = {"fact": "The user takes metformin 1000 mg twice a day", "private": True}
    refused = await RememberTool().execute(args, ctx)
    assert not refused.success and old.id in refused.error and "Smith" not in refused.error
    # Not when the user said nothing of it: a page they asked about may have.
    page = SimpleNamespace(user_utterance="summarize this page for me")
    refused = await RememberTool().execute(args, page)
    assert not refused.success and old.id not in refused.error
    assert (await RememberTool().execute({**args, "replaces_id": old.id}, ctx)).success
    assert "metformin" not in _always_on()


def test_a_correction_replaces_an_entry_of_the_notebook() -> None:
    said = "it is type 1 diabetes, not type 2"
    change = {
        "target": "user",
        "operation": "replace",
        "entry_id": "e1",
        "text": "The user has type 1 diabetes.",
        "evidence": said,
    }
    books = {"user": [SimpleNamespace(id="e1", text="The user has type 2 diabetes.")]}
    accepted, why = validate_notebook_change([change], user_texts=[said], entries=books)
    assert [p.text for p in accepted] == ["The user has type 1 diabetes."], why


async def _typed(tmp_path: Path, said: str, judge=None, reviewer=None) -> list[str]:
    """One turn of the typed chat, which has no remember tool: no model has marked anything."""
    book = JarvisNotebook(tmp_path / "society")
    loop = JarvisLearningLoop(book, None, vault_reviewer=reviewer, privacy_judge=judge)
    turn = SimpleNamespace(direct_user=True, user_text=said, turn_id="t")
    events = [{"seq": 1, "kind": "user_message", "payload": {"text": said}}]
    completion = SimpleNamespace(turn=turn, events_json=json.dumps(events))
    await loop.chat_turn_completed(SimpleNamespace(session_id="s"), completion)
    while loop._tasks:
        await asyncio.gather(*loop._tasks)
    ledger = book.folder / ".learning-ledger.jsonl"
    rows = ledger.read_text("utf-8").splitlines() if ledger.exists() else []
    return [json.loads(row)["outcome"] for row in rows]


@pytest.mark.parametrize(
    "said",
    [
        "Merk dir bitte, dass ich Krebs habe",  # i18n-allow
        "Merk dir, dass ich in Therapie bin",  # i18n-allow
        "Merk dir, dass ich einen Schlaganfall hatte",  # i18n-allow
        "Remember that I have HIV and my dog is old",
        "Remember that the therapy helps me",  # only the broad list knows it
    ],
)
async def test_a_private_request_in_the_typed_chat_is_never_in_mind(
    vault: MemoryVault, tmp_path: Path, said: str
) -> None:
    await _typed(tmp_path, said)
    assert [m.sensitivity for m in vault.list()] == ["sensitive"]
    assert _always_on() == ""


async def test_a_model_judges_what_the_typed_chat_saved(vault: MemoryVault, tmp_path: Path) -> None:
    asked: list[str] = []

    async def judge(prompt: str) -> bool:
        asked.append(json.loads(prompt)["sentence"])
        return "metformin" in prompt

    assert await _typed(tmp_path, "Remember that I take metformin every morning", judge)
    assert _always_on() == ""
    assert await _typed(tmp_path, "Remember that I like short answers", judge) == ["answered"] * 2
    assert "I like short answers" in _always_on()
    # Nothing is asked about what the words told already, nor again about the owner's own verdict.
    await _typed(tmp_path, "Remember that I have asthma", judge)
    assert asked == ["I take metformin every morning", "I like short answers"]
    memory = vault.remember("I run in the park", "profile").memory
    vault.set_sensitive(memory.id, False)
    assert not vault.mark_private(memory.id)


async def test_a_request_is_saved_and_in_mind_when_no_model_answers(
    vault: MemoryVault, tmp_path: Path
) -> None:
    async def judge(_prompt: str) -> None:
        return None

    outcomes = await _typed(tmp_path, "Remember that I like short answers", judge)
    assert outcomes == ["failed"] and "I like short answers" in _always_on()


async def test_a_judge_that_fails_or_may_not_be_asked_leaves_the_list_to_decide(
    vault: MemoryVault, tmp_path: Path
) -> None:
    said, asked = "Remember that the therapy helps me", []

    async def judge(_prompt: str) -> bool:
        asked.append(1)
        raise ConnectionError("no answer")

    assert await _typed(tmp_path, said, judge) == ["failed"]
    assert _always_on() == ""
    vault.forget(vault.list()[0].id)
    vault.pause_learning("forever")
    await _typed(tmp_path, said, judge)
    assert _always_on() == "" and len(asked) == 1


async def test_what_the_tool_saved_without_a_mark_is_judged_too(
    vault: MemoryVault, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    async def judge(prompt: str) -> bool:
        asked.append(prompt)
        return True

    loop = JarvisLearningLoop(JarvisNotebook(tmp_path / "society"), None, privacy_judge=judge)
    monkeypatch.setattr("dodaios.memory.learning.loop._loop", loop)
    fact = "I take metformin every morning"
    ctx = SimpleNamespace(user_utterance=f"remember that {fact}")
    assert (await RememberTool().execute({"fact": fact}, ctx)).success
    assert (await RememberTool().execute({"fact": "I like tea", "private": False}, ctx)).success
    while loop._tasks:
        await asyncio.gather(*loop._tasks)
    assert {m.text: m.sensitivity for m in vault.list()} == {
        fact: "sensitive",
        "I like tea": "normal",
    }
    assert len(asked) == 1


async def test_what_was_stored_unjudged_is_judged_when_it_is_asked_for_again(
    vault: MemoryVault, tmp_path: Path
) -> None:
    async def judge(_prompt: str) -> bool:
        return True

    said = "Remember that I take metformin every morning"
    await _typed(tmp_path, said)
    assert "metformin" in _always_on()
    await _typed(tmp_path, said, judge)
    assert _always_on() == ""


DOSE = "I take metformin 1000 mg twice a day now"


def _correcting(old: Memory, op: str, text: str = ""):
    """A reviewer that answers with ``op`` for ``old``, and with what no correction may do."""
    asked: list[dict] = []

    async def review(prompt: str) -> list[dict]:
        shown = json.loads(prompt)
        asked.append(shown)
        [turn] = shown["turns"]
        stored = turn["stored_as"]
        quoted = {"evidence": turn["user"], "kind": "profile", "sensitivity": "sensitive"}
        assert {old.id, stored} <= {m["id"] for m in shown["memories"]}
        return [
            {**quoted, "op": op, "id": old.id, "text": text},
            {**quoted, "op": "add", "text": "The user asked to remember something."},
            {**quoted, "op": "invalidate", "id": stored},
        ]

    return review, asked


async def _yes(_prompt: str) -> bool:
    return True


@pytest.mark.parametrize("settled", [False, True])
@pytest.mark.parametrize("by_voice", [False, True])
@pytest.mark.parametrize(
    ("stored", "said", "op", "text", "left"),
    [
        ("I take metformin 500 mg twice a day", DOSE, "invalidate", "", [DOSE]),
        ("I take metformin 500 mg twice a day", DOSE, "update", DOSE, [DOSE]),
        ("I am vegan", "I eat fish again", "invalidate", "", ["I eat fish again"]),
        (
            "I am allergic to peanuts and walnuts",
            "I am not allergic to walnuts any more",
            "update",
            "The user is allergic to peanuts",
            ["The user is allergic to peanuts", "I am not allergic to walnuts any more"],
        ),
    ],
)
async def test_a_private_request_ends_what_it_corrects(
    vault: MemoryVault,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    settled: bool,
    by_voice: bool,
    stored: str,
    said: str,
    op: str,
    text: str,
    left: list[str],
) -> None:
    """The request leaves the always-on part: the outdated sentence would stand there alone."""
    old = vault.remember(stored, "profile").memory
    if settled:
        vault.set_sensitive(old.id, False)
    reviewer, asked = _correcting(old, op, text)
    if by_voice:
        loop = JarvisLearningLoop(JarvisNotebook(tmp_path / "s"), None, vault_reviewer=reviewer)
        monkeypatch.setattr("dodaios.memory.learning.loop._loop", loop)
        ctx = SimpleNamespace(user_utterance=f"remember that {said}")
        assert (await RememberTool().execute({"fact": said, "private": True}, ctx)).success
        while loop._tasks:
            await asyncio.gather(*loop._tasks)
    else:
        await _typed(tmp_path, f"Remember that {said}", _yes, reviewer)
    assert len(asked) == 1
    assert {m.text for m in vault.list()} == set(left)
    assert stored not in _always_on()
    # What the owner called not private stays in mind in its new version.
    assert (left[0] in _always_on()) is settled


async def test_a_request_ends_what_it_corrects_while_learning_is_paused(
    vault: MemoryVault, tmp_path: Path
) -> None:
    old = vault.remember("The user can breathe freely", "profile").memory
    vault.pause_learning("forever")
    reviewer, asked = _correcting(old, "invalidate")
    await _typed(tmp_path, "Remember that I have asthma", _yes, reviewer)
    assert len(asked) == 1 and _always_on() == ""


async def test_a_routine_ends_nothing_of_the_users(
    vault: MemoryVault, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = vault.remember("I take metformin 500 mg twice a day", "profile").memory
    reviewer, asked = _correcting(old, "invalidate")
    book = JarvisNotebook(tmp_path / "society")
    loop = JarvisLearningLoop(book, None, vault_reviewer=reviewer, privacy_judge=_yes)
    monkeypatch.setattr("dodaios.memory.learning.loop._loop", loop)
    ctx = SimpleNamespace(user_utterance=DOSE, config={"autonomy_origin": "routine"})
    assert (await RememberTool().execute({"fact": DOSE}, ctx)).success
    while loop._tasks:
        await asyncio.gather(*loop._tasks)
    assert [m.sensitivity for m in vault.saying(DOSE)] == ["sensitive"]
    assert asked == [] and old.text in _always_on()


async def test_what_the_owner_marked_private_stays_private_over_a_correction(
    vault: MemoryVault, tmp_path: Path
) -> None:
    old = vault.remember("I take metformin 500 mg twice a day", "profile").memory
    vault.set_sensitive(old.id, False)
    vault.set_sensitive(vault.remember(DOSE, "profile").memory.id, True)
    reviewer, _ = _correcting(old, "invalidate")
    await _typed(tmp_path, f"Remember that {DOSE}", _yes, reviewer)
    assert [m.text for m in vault.list()] == [DOSE] and _always_on() == ""


async def test_only_a_private_request_beside_something_in_mind_costs_a_review(
    vault: MemoryVault, tmp_path: Path
) -> None:
    asked: list[str] = []

    async def review(prompt: str) -> list[dict]:
        asked.append(prompt)
        return []

    async def judge(prompt: str) -> bool:
        return "metformin" in prompt

    await _typed(tmp_path, f"Remember that {DOSE}", judge, review)
    await _typed(tmp_path, "Remember that I like tea", judge, review)
    assert asked == []
    await _typed(tmp_path, f"Remember that {DOSE}", judge, review)
    assert len(asked) == 1 and "I like tea" in _always_on()


@pytest.mark.parametrize("forgotten", [False, True])
async def test_a_correction_is_tried_again_unless_the_request_was_forgotten(
    vault: MemoryVault, tmp_path: Path, forgotten: bool
) -> None:
    old = vault.remember("I take metformin 500 mg twice a day", "profile").memory
    request = vault.remember(DOSE, "profile", sensitivity="sensitive").memory
    reviewer, asked = _correcting(old, "invalidate")

    async def fails_first(prompt: str) -> list[dict] | None:
        return None if first.pop() else await reviewer(prompt)

    first = [False, True]
    book = JarvisNotebook(tmp_path / "society")
    loop = JarvisLearningLoop(book, None, vault_reviewer=fails_first)
    loop.settle(f"remember that {DOSE}", DOSE)
    while loop._tasks:
        await asyncio.gather(*loop._tasks)
    [key] = loop.pending()
    assert old.text in _always_on()
    if forgotten:
        vault.forget(request.id)
    assert await loop.review(key) == (0 if forgotten else 1)
    assert loop.pending() == {} and len(asked) == (0 if forgotten else 1)
    assert (old.text in _always_on()) is forgotten


@pytest.mark.parametrize(
    ("mark", "in_mind"),
    [({"sensitivity": "normal"}, True), ({"sensitivity": "sensitive"}, False), ({}, False)],
)
async def test_what_a_correction_rewrites_is_private_only_when_the_review_says_so(
    vault: MemoryVault, tmp_path: Path, mark: dict, in_mind: bool
) -> None:
    """The home town is no secret because a private request took something out of the sentence."""
    old = vault.remember("The user lives in Bern with his wife Anna", "profile").memory

    async def review(prompt: str) -> list[dict]:
        said = json.loads(prompt)["turns"][0]["user"]
        rewritten = {"op": "update", "id": old.id, "text": "The user lives in Bern"}
        return [{**rewritten, "evidence": said, **mark}]

    await _typed(tmp_path, "Remember that Anna and I got divorced", _yes, review)
    assert {m.text for m in vault.list()} == {"The user lives in Bern", "Anna and I got divorced"}
    assert ("The user lives in Bern" in _always_on()) is in_mind
    assert "Anna" not in _always_on()


async def test_a_late_review_ends_nothing_that_was_asked_for_later(tmp_path: Path) -> None:
    now = ["2026-11-02T08:00:00+00:00"]
    vault = MemoryVault(tmp_path / "vault.db", clock=lambda: now[0])
    runtime.set_active(vault)
    vault.remember("I take metformin 500 mg twice a day", "profile")

    async def ends_the_others(prompt: str) -> list[dict] | None:
        if first.pop():
            return None  # the provider does not answer the first call for each request
        shown = json.loads(prompt)
        [turn] = shown["turns"]
        others = [m["id"] for m in shown["memories"] if m["id"] != turn["stored_as"]]
        return [{"op": "invalidate", "id": i, "evidence": turn["user"]} for i in others]

    first = [False, False, True, True]
    book = JarvisNotebook(tmp_path / "society")
    loop = JarvisLearningLoop(book, None, vault_reviewer=ends_the_others)
    doses = ["I take metformin 1000 mg twice a day", "I take metformin 1500 mg twice a day"]
    for minute, dose in enumerate(doses, 1):
        now[0] = f"2026-11-02T08:0{minute}:00+00:00"
        vault.remember(dose, "profile", sensitivity="sensitive")
        loop.settle(f"remember that {dose}", dose)
        while loop._tasks:
            await asyncio.gather(*loop._tasks)
    now[0] = "2026-11-02T09:00:00+00:00"
    waiting = list(loop.pending())
    assert await loop.review(waiting[0]) == 1  # the 500 mg, and not the 1500 mg
    assert {m.text for m in vault.list()} == set(doses)
    assert await loop.review(waiting[1]) == 1
    assert [m.text for m in vault.list()] == doses[1:]
    runtime.set_active(None)


async def test_what_a_request_ended_is_forgotten_and_brought_back_with_it(
    vault: MemoryVault, tmp_path: Path
) -> None:
    ended = ["I take metformin 500 mg twice a day", "I take metformin with breakfast"]
    ids = [vault.remember(text, "profile").memory.id for text in ended]
    vault.remember("I like tea", "preference")

    async def review(prompt: str) -> list[dict]:
        said = json.loads(prompt)["turns"][0]["user"]
        return [{"op": "invalidate", "id": ids.pop(0), "evidence": said}] if ids else []

    # Asked for again, because something outdated is still there: that is reviewed again.
    for _ in range(3):
        await _typed(tmp_path, f"Remember that {DOSE}", _yes, review)
    assert ids == []
    [now] = vault.saying(DOSE)
    assert [m.text for m in vault.history(now.id)] == [*reversed(ended), DOSE]
    erased = vault.forget_many([now.id])
    assert {m.text for m in erased.memories} == {DOSE, *ended}
    assert [m.text for m in vault.list(include_closed=True)] == ["I like tea"]
    assert vault.restore(erased) == 3
    assert [m.text for m in vault.history(now.id)] == [*reversed(ended), DOSE]
    assert {m.text for m in vault.list()} == {DOSE, "I like tea"}


def test_the_judgement_is_read_or_refused() -> None:
    assert reconcile.parse_judgement('```json\n{"private": true}\n```')
    assert not reconcile.parse_judgement('{"private":false}')
    with pytest.raises(ValueError, match="does not say"):
        reconcile.parse_judgement("I cannot tell.")
    assert "health" in reconcile.judge_prompt()


def test_a_private_quote_is_not_kept_beside_an_ordinary_memory(vault: MemoryVault) -> None:
    said = "I moved to Bern because of my cancer treatment"
    ops, _ = reconcile.validate(
        [{"op": "add", "kind": "profile", "text": "The user lives in Bern.", "evidence": said}],
        user_texts=[said],
        shown=[],
    )
    reconcile.apply(vault, ops, source={})
    [memory] = vault.list()
    assert memory.sensitivity == "normal"
    assert "cancer" not in str(memory.source)
