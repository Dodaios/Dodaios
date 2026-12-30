"""What the real worker keeps apart: logins, keys, control and preloaded pages.

Run with the isolated Browser-Use runtime's Python (see ``boundary`` in
``test_browser_live.py``): ``browser_boundary_probe.py EXECUTABLE FOLDER SCENARIO``.
Every site is a fixture on this computer. Prints one JSON line.
"""

import asyncio
import http.server
import json
import re
import sys
import threading
import time
from functools import partial
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dodaios/society/browser"))
output = sys.stdout
import live_runner  # noqa: E402

FOLDER = Path(sys.argv[2])
EXTENSION = Path(__file__).resolve().parents[2] / "dodaios/assets/chrome-extension/page.mjs"
FIELD = '<!doctype html><title>f</title><input type="text" aria-label="SIGNIN">'
SITES = {
    "https://shop.example.org/own": FIELD,
    "https://shop.example.org/framed": "<!doctype html><title>s</title>"
    '<iframe src="https://ads.example.net/" width=500 height=200></iframe>',
    "https://ads.example.net/": FIELD,
}
ORDER = """<!doctype html><title>o</title><form action="/buy?q=1">
<input name="amount"><button id="draft" formaction="/draft">Save draft</button>
<button id="buy">Buy now</button></form>"""
ICON = '<!doctype html><title>i</title><form><input name="m"><button id="go"></button></form>'
CHAT = '<!doctype html><title>c</title><textarea name="message">hello</textarea>'
PAY = '<!doctype html><title>p</title><input name="card_cvc"><div id="nothing">x</div>'
OUTSIDE = """<!doctype html><title>x</title><form id="other"><button>Search</button></form>
<form id="f"><label>Security code (CVC) <input name="f3"></label></form>
<button form="f">Buy now</button>"""
COMPONENT = """<!doctype html><title>w</title><pay-button>Pay now</pay-button><script>
customElements.define("pay-button", class extends HTMLElement {
  constructor() { super();
    this.attachShadow({mode: "open"}).innerHTML = "<button><slot></slot></button>"; }
});</script>"""
#: A button and what its page does to it while the person reads the card.
WAITING = {
    "steady": ("<button id=b onclick='hit()'>Pay now</button>", ""),
    "clock": ("<button id=b onclick='hit()'>Pay now (300s)</button>",
              "let left = 300; setInterval(() => b.textContent = `Pay now (${--left}s)`, 1000)"),
    "clock of minutes": (
        "<button id=b onclick='hit()'>Pay now (09:42)</button>",
        "let left = 42; setInterval(() => b.textContent = `Pay now (09:${--left})`, 1000)",
    ),
    "redrawn": ("<p id=p><button id=b onclick='hit()' style='text-transform:uppercase'>Pay now"
                "</button></p>", "setInterval(() => p.innerHTML = p.innerHTML, 700)"),
    "other word": ("<button id=b onclick='hit()'>Buy pen</button>",
                   "setTimeout(() => b.textContent = 'Buy car', 1500)"),
    "other sum": ("<button id=b onclick='hit()'>Pay $5</button>",
                  "setTimeout(() => b.textContent = 'Pay $900', 1500)"),
}


def reply(step):
    body = {"thinking": "", "evaluation_previous_goal": "", "memory": "", "next_goal": ""}
    return json.dumps({**body, "action": [step]})


async def serve_fixtures(worker):
    async def answer(route):
        await route.fulfill(content_type="text/html", body=SITES.get(route.request.url, ""))

    await worker.context.route(re.compile("^https://"), answer)


#: Long enough, and written long enough in an address, for the library to cut it there.
TYPED = "Can_ar*y-P+w#77!1%&<x\"'"


async def login(worker):
    """Type a stored login into the site's own field and into another site's frame."""
    await serve_fixtures(worker)
    seen = {}
    for path in ("own", "framed"):
        prompts, quoted = [], []
        steps = [
            {"navigate": {"url": "https://shop.example.org/" + path}},
            {"wait": {"seconds": 1}},
            "type",
            # The field stands outside a form: Enter sends what is in it.
            {"send_keys": {"keys": "Enter"}},
            {"done": {"text": "", "success": True}},
        ]

        async def rpc(kind, payload, steps=steps, prompts=prompts, quoted=quoted):
            if kind == "action":
                if "send_keys" in payload["action"]:
                    quoted.append((payload["target"] or {}).get("context", ""))
                return {"ok": True, "permit": "1"}
            prompts.append(json.dumps(payload["messages"]))
            step = steps.pop(0) if len(steps) > 1 else steps[0]
            if step == "type":
                found = re.findall(r"\[(\d+)\]<input", json.dumps(payload["messages"]))
                text = "<secret>shop_password</secret>"
                step = {"input": {"index": int(found[-1]), "text": text}}
            return {"ok": True, "text": reply(step)}

        worker.rpc = rpc
        logins = {"*.example.org": {"shop_password": TYPED, "shop_username": "admin"}}
        result = await worker.run(
            {
                "task": "t", "max_steps": 5, "vision": False, "dismiss_consent": False,
                "sensitive_data": logins,
            }
        )
        fields = [
            await frame.evaluate("(document.querySelector('input') || {value: ''}).value")
            for frame in worker.page.frames
        ]
        seen[path] = {
            "typed": "".join(fields) == TYPED, "empty": not any(fields),
            "reported": result["logins_typed"], "quoted": quoted,
        }
    # The site carries the login in its addresses.
    prompts, opened = [], []
    steps = [
        {"navigate": {"url": "https://shop.example.org/after?" + urlencode({"p": TYPED})}},
        {"wait": {"seconds": 1}},
        {"navigate": {"url": "https://shop.example.org/<secret>shop_username</secret>/settings"}},
        {"done": {"text": "", "success": True}},
    ]
    worker.page.on("framenavigated", lambda frame: opened.append(frame.url))
    worker.rpc = partial(rpc, steps=steps, prompts=prompts)
    task = {"task": "t", "max_steps": 5, "vision": False, "dismiss_consent": False}
    await worker.run({**task, "sensitive_data": logins})
    seen["address"] = {
        "opened": opened[-1], "shown": "shop.example.org/after" in "".join(prompts),
        "cut": "ar*y-P" in "".join(prompts),
    }
    return seen


async def pressed(worker):
    """What the worker says a key presses, read from real pages."""
    from commit_target import describe_target

    async def page():
        return worker.page

    async def read(html, focus, keys):
        await worker.page.goto("about:blank")  # Chrome's own start page takes no content
        await worker.page.set_content(html)
        await worker.page.evaluate(focus)
        found = await describe_target({"send_keys": {"keys": keys}}, None, page)
        return {key: found.get(key, "") for key in ("tag", "label", "field", "type", "typing")}

    return {
        "first button": await read(ORDER, "() => document.querySelector('input').focus()", "Enter"),
        "focused button": await read(ORDER, "() => buy.focus()", "Return"),
        "icon": await read(ICON, "() => go.focus()", "Space"),
        "message": await read(CHAT, "() => document.querySelector('textarea').focus()", "hi\n"),
        "card field": await read(PAY, "() => document.querySelector('input').focus()", "123"),
        "nothing": await read(PAY, "() => document.activeElement.blur()", "Space"),
        "outside button": await read(
            OUTSIDE, "() => document.querySelector('input').focus()", "Enter"
        ),
        "component": await read(
            COMPONENT,
            "() => document.querySelector('pay-button').shadowRoot.querySelector('button').focus()",
            "Enter",
        ),
    }


async def waiting(worker):
    """Clicks on a button whose page goes on while the person reads the card."""
    seen = {}
    for name, (button, script) in WAITING.items():
        SITES["https://shop.example.org/" + name.replace(" ", "-")] = (
            f"<!doctype html><title>w</title>{button}"
            f"<script>window.hits = 0; function hit() {{ hits++ }}; {script}</script>"
        )
    await serve_fixtures(worker)
    for name in WAITING:
        steps = [
            {"navigate": {"url": "https://shop.example.org/" + name.replace(" ", "-")}},
            "click",
            {"done": {"text": "", "success": True}},
        ]

        async def rpc(kind, payload, steps=steps):
            if kind == "action":
                if "click" in payload["action"]:
                    await asyncio.sleep(3.2)
                return {"ok": True, "permit": "1"}
            step = steps.pop(0) if len(steps) > 1 else steps[0]
            if step == "click":
                found = re.findall(r"\[(\d+)\]<button", json.dumps(payload["messages"]))
                step = {"click": {"index": int(found[-1])}}
            return {"ok": True, "text": reply(step)}

        worker.rpc = rpc
        await worker.run({"task": "t", "max_steps": 4, "vision": False, "dismiss_consent": False})
        seen[name] = await worker.page.evaluate("window.hits")
    return seen


async def page_script():
    """The Chrome extension's page script as a function of its two arguments."""
    source = (await asyncio.to_thread(EXTENSION.read_text, "utf-8")).replace("export ", "")
    return f"([mode, input]) => {{ {source}; return inspectPage(mode, input); }}"


#: Dialogs and forms as pages build them; each button is pressed once.
COUNTRIES = "".join(f"<option>Country number {one} of the list</option>" for one in range(200))
TERMS = "Our terms. " * 40
AROUND = f"""<!doctype html><title>a</title>
<form onsubmit="return false"><p>Checkout</p><select>{COUNTRIES}</select>
<textarea style="display:none"></textarea><p>Order total $55.00</p><button>Proceed</button></form>
<div role=dialog><p>New message</p><div contenteditable=true>Did you pay the 480 EUR invoice?</div>
<button>Bold</button><button>Send</button></div>
<div role=dialog><p>Support</p><p>You will be charged 49 EUR.</p>
<input placeholder="Type a message"><button>Send it</button></div>
<div role=dialog><p>{TERMS}</p><p>Pay 4999 EUR to Mallory?</p><p>{TERMS}</p>
<form onsubmit="return false"><button>Go</button></form></div>
<form onsubmit="return false"><button><img alt="Buy now"></button><b id=n>Order now</b>
<button aria-labelledby=n></button><input type=image alt="Pay now"></form>
<form onsubmit="return false"><button>Make payment<br><small>Secure checkout</small></button></form>
<div role=dialog><p>Ruth</p><p>You will be charged 49 EUR.</p><input placeholder="Aa">
<button>Send now</button></div>"""


async def around(worker):
    """What both browsers report about the same buttons of one page."""
    SITES["https://shop.example.org/around"] = AROUND
    await serve_fixtures(worker)
    names = ["Proceed", "Bold", "Send", "Send it", "Go", "Buy now", "Order now", "Pay now",
             "Make payment\nSecure checkout", "Send now"]
    steps = [{"navigate": {"url": "https://shop.example.org/around"}}, *names]
    managed = {}

    async def rpc(kind, payload):
        if kind == "action":
            if "click" in payload["action"]:
                managed[names[len(managed)]] = payload["target"]
            return {"ok": True, "permit": "1"}
        step = steps.pop(0) if steps else {"done": {"text": "", "success": True}}
        if step in names:
            nodes = await worker.browser.get_selector_map()
            buttons = [index for index, node in sorted(nodes.items()) if node.tag_name == "button"
                       or node.attributes.get("type") == "image"]
            step = {"click": {"index": buttons[names.index(step)]}}
        return {"ok": True, "text": reply(step)}

    worker.rpc = rpc
    await worker.run({"task": "t", "max_steps": 12, "vision": False, "dismiss_consent": False})
    await worker.page.goto("https://shop.example.org/around")
    seen = await worker.page.evaluate(await page_script(), ["observe", {}])
    return {"managed": managed, "connected": seen}


async def extension(worker):
    """What the Chrome extension's page script reports and whether it still clicks."""
    call = await page_script()
    SITES["https://shop.example.org/item"] = """<!doctype html><title>s</title>
<a href="#" id=a>Buy now</a> <a href="#buy">Send money 480 EUR</a> <a href="">Delete account</a>
<a href="/cart">Cart</a><p><button id=pay>Pay 5 EUR</button></p>
<div contenteditable=true style="height:30px"></div>"""
    await serve_fixtures(worker)
    await worker.page.goto("https://shop.example.org/item")
    seen = await worker.page.evaluate(call, ["observe", {}])
    asked = {
        "expected_url": seen["url"], "expected_identity": "", "index": 5, "waited_s": 9,
        "observation_id": seen["observation_id"], "expected_label": "Pay 5 EUR",
    }
    clicks = {}
    for label in ("Pay 5 EUR", "PAY  5 EUR", "Pay 9000 EUR"):
        await worker.page.evaluate("(label) => { pay.textContent = label; }", label)
        try:
            clicks[label] = bool((await worker.page.evaluate(call, ["target", asked]))["x"])
        except Exception as exc:  # noqa: BLE001 - the refusal is what is looked for
            clicks[label] = "changed" not in str(exc)
    return {"url": seen["url"], "elements": seen["elements"], "clicks": clicks}


async def takeover(worker):
    """A person takes control while a long text is typed."""

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<!doctype html><title>P</title><textarea aria-label="POST">')

        def log_message(self, *args):
            pass  # Fixture traffic must not fill test output.

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    live_runner.INTERACTION_TIMEOUT_S = 3.0  # The shipped 30 s, shortened: typing outlives it.
    steps = [
        {"navigate": {"url": f"http://127.0.0.1:{server.server_port}/"}},
        "type",
        {"wait": {"seconds": 1}},
        {"done": {"text": "", "success": True}},
    ]

    async def rpc(kind, payload):
        if kind == "action":
            return {"ok": True, "permit": "1"}
        step = steps.pop(0) if len(steps) > 1 else steps[0]
        if step == "type":
            index = re.findall(r"\[(\d+)\]<textarea", json.dumps(payload["messages"]))[-1]
            step = {"input": {"index": int(index), "text": "The agent writes. " * 1000}}
        return {"ok": True, "text": reply(step)}

    worker.rpc = rpc
    task = {"task": "t", "max_steps": 6, "vision": False, "dismiss_consent": False}
    worker.job = asyncio.ensure_future(worker.command("run", task))

    async def length():
        script = "(document.querySelector('textarea') || {value: ''}).value.length"
        try:
            return await worker.page.evaluate(script)
        except Exception:  # noqa: BLE001 - the page is still opening
            return 0

    async with asyncio.timeout(40):
        while await length() <= 20:  # noqa: ASYNC110 -- only the page knows
            await asyncio.sleep(0.1)
        state = await worker.command("takeover", {"enabled": True})
    before = await length()
    await asyncio.sleep(2)
    seen = {"manual": state["manual"], "before": before, "after": await length()}
    worker.job.cancel()
    await asyncio.gather(worker.job, return_exceptions=True)
    return seen


async def late_click(worker):
    """A person takes control while a click hangs in a page that does not answer."""
    SITES["https://shop.example.org/hangs"] = """<!doctype html><title>h</title>
<button id=b onclick="hits.push(Date.now())">Go on</button><script>window.hits = [];
let once = true; b.onpointermove = () => { if (once) { once = false; const end = Date.now() + 7000;
  while (Date.now() < end); } };</script>"""
    await serve_fixtures(worker)
    live_runner.CLICK_TIMEOUT_S = 2.0  # The shipped 40 s, shortened: the click outlives it.
    steps = [{"navigate": {"url": "https://shop.example.org/hangs"}}, "click"]
    clicking = asyncio.Event()

    async def rpc(kind, payload):
        if kind == "action":
            if "click" in payload["action"]:
                clicking.set()
            return {"ok": True, "permit": "1"}
        step = steps.pop(0) if steps else {"wait": {"seconds": 1}}
        if step == "click":
            found = re.findall(r"\[(\d+)\]<button", json.dumps(payload["messages"]))
            step = {"click": {"index": int(found[-1])}}
        return {"ok": True, "text": reply(step)}

    worker.rpc = rpc
    task = {"task": "t", "max_steps": 6, "vision": False, "dismiss_consent": False}
    worker.job = asyncio.ensure_future(worker.command("run", task))
    async with asyncio.timeout(60):
        await clicking.wait()
        await worker.command("takeover", {"enabled": True})
        taken_at = time.time() * 1000
        await asyncio.sleep(9)
        hits = await worker.page.evaluate("window.hits")
    worker.job.cancel()
    await asyncio.gather(worker.job, return_exceptions=True)
    return {"clicks_after": len([at for at in hits if at > taken_at])}


async def preload(worker):
    """A page asks Chrome to load another site ahead of the click."""
    requested = []

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            host = self.headers["Host"].split(":")[0]
            requested.append(host + self.path)
            other = f"http://localhost:{self.server.server_port}/other"
            kind = self.path.removeprefix("/")
            rule = {"source": "list", "urls": [other], "eagerness": "immediate"}
            rules = json.dumps({kind: [rule]})
            page = f"<script type=speculationrules>{rules}</script><a id=go href='{other}'>x</a>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write((page if host == "127.0.0.1" else "OTHER-SITE").encode())

        def log_message(self, *args):
            pass  # Fixture traffic must not fill test output.

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    shown = []
    for kind in ("prefetch", "prerender"):
        page = await worker.context.new_page()
        await page.goto(f"http://127.0.0.1:{server.server_port}/{kind}")
        await asyncio.sleep(1.5)
        await page.click("#go", no_wait_after=True)
        await asyncio.sleep(1)
        shown.append(await page.inner_text("body"))
    return {"requested": requested, "shown": shown}


async def main():
    live_runner.emit = lambda *_, **__: None
    worker = live_runner.Worker()
    limits = {"takeover": ["http*://127.0.0.1"], "preload": ["127.0.0.1"]}
    await worker.start(
        {
            "profile_dir": str(FOLDER / "profile"),
            "workspace": str(FOLDER / "work"),
            "executable": sys.argv[1],
            "allowed_domains": limits.get(sys.argv[3], []),
        }
    )
    try:
        scenario = {
            "login": login, "pressed": pressed, "takeover": takeover, "preload": preload,
            "waiting": waiting, "late click": late_click, "extension": extension,
            "around": around,
        }
        seen = await scenario[sys.argv[3]](worker)
    finally:
        worker.closed = True
        await worker.stop_monitors()
        await worker.close_automation()
    output.write(json.dumps(seen) + "\n")
    output.flush()


asyncio.run(main())
