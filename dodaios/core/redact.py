"""One mask for what the app writes about itself.

Logs, crash reports, event files and stored previews are derived from live data
that can echo a credential: a provider error that repeats the key it refused, a
tool that printed one, a command line that carried one. :func:`redact_secrets`
is the single list of what such a value looks like, for text.
The process's log output passes it without a call:
``dodaios.core.log_masking`` puts it in front of loguru and stdlib logging.

* Structured data goes through :func:`redact_data` or :func:`redact_json`, which
  mask each string and encode afterwards. The label rules below read text and can
  break a JSON document they are run on.
* What a person approves goes through :func:`redact_request`: nothing but a key or
  a held value is hidden, and never a shell separator or what follows it.
* A provider's error text goes through :func:`redact_error`, which also knows a key
  that was cut short.
* Text the program reads again as data (a webhook payload, a hand-over, anything
  compared) is stored as delivered and masked where it is logged or shown.

Three layers, cheapest first:

* **Held values.** :func:`hold_secret` remembers what the credential store
  handed out in this process, so a key without a recognisable shape (32 plain
  hex characters, a password) is masked as well. ``core.config`` feeds it on
  every read and save. A value that was replaced or removed stays masked for ten
  minutes: that is when a late 401 repeats it. A slot that holds no secret says so
  where its name is made (:func:`public_slot`); a mail address, a file or a folder is
  none in any slot, and of a web address only its password is one. Not covered: a value
  under eight characters, a plain word or number, one that is cut or wrapped, and one
  that only another process has read. Asking an OS keyring for every slot instead can
  open one dialog per entry.
* **Shapes.** Published key formats (:data:`_PREFIXED`, :data:`_SHAPES`).
* **Labels.** ``api_key=...``, ``Authorization: ...``, long opaque runs. Useful
  in a log line, wrong for text that has to stay usable (code, a tool's output
  the model reads): those callers pass ``labels=False``. A value without quotes
  ends at a shell separator, except behind a few names (``password=``, ``api_key=``),
  in a web address and in a line that is one ``Authorization`` header: there it has
  always been masked up to the next space.

The person's own words are never passed through here before they are stored: a
chat, a prompt or a note is kept as written.

It runs on every log line, so a rule's regex is compiled on its first use and
runs only when a literal it needs is in the text. This module lives in the
lowest layer (``dodaios.core``) and imports nothing from the app.
"""
from __future__ import annotations

import functools
import itertools
import json
import logging
import re
import threading
import time
from collections import Counter
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Iterator
    from pathlib import Path

# Default cap for a persisted preview. Big enough to be useful when scrolling
# back through the decision log, small enough that a tool cannot smuggle a large
# blob (a screenshot data-URI, a giant JSON dump) into the session DB / diary.
DEFAULT_PREVIEW_CHARS = 2048

# --- held values ---------------------------------------------------------------

#: Below this a value is too short to replace blindly in other text.
_MIN_HELD_CHARS: Final = 8
#: How long a value is masked after its slot was saved over or emptied.
_RETIRED_SECONDS: Final = 600.0
_HELD_LOCK = threading.Lock()
_HELD: dict[str, tuple[str, ...]] = {}
#: Printed form of a value no slot holds any more -> when it is forgotten.
_RETIRED: dict[str, float] = {}
_NEXT_EXPIRY = float("inf")
_PUBLIC_SLOTS: set[str] = set()
#: The held values that contain an unbroken run (``_RUN``), then those that do not
#: (a password, a key in groups), longest first.
_LONG_NEEDLES: tuple[str, ...] = ()
_NEEDLES: tuple[str, ...] = ()


def public_slot(slot: str) -> str:
    """``slot``, declared to hold no secret: a user name, a file path, a client id.

    Called where the slot's name is made, so before anything is read from it.
    """
    _PUBLIC_SLOTS.add(slot)
    return slot


def hold_secret(slot: str, value: str | None) -> None:
    """Mask ``value`` from now on as the content of ``slot``; ``None`` empties the slot.

    One value per slot: the one it replaces is masked for ten more minutes. The value
    is only referenced, never logged and never handed out again.
    """
    forms = _printed_forms(value, public=slot in _PUBLIC_SLOTS) if value else ()
    if _HELD.get(slot, ()) == forms:
        return
    with _HELD_LOCK:
        old = _HELD.pop(slot, ())
        if forms:
            _HELD[slot] = forms
        _RETIRED.update(dict.fromkeys(old, time.monotonic() + _RETIRED_SECONDS))
        _collect_needles()


def _collect_needles() -> None:
    """What to look for: the held values and those not yet forgotten (lock held)."""
    global _LONG_NEEDLES, _NEEDLES, _NEXT_EXPIRY
    now = time.monotonic()
    for form in [form for form, until in _RETIRED.items() if until <= now]:
        del _RETIRED[form]
    _NEXT_EXPIRY = min(_RETIRED.values(), default=float("inf"))
    # Longest first: a value that contains another one is masked as a whole.
    needles = sorted(
        {*_RETIRED, *(form for held in _HELD.values() for form in held)}, key=len, reverse=True
    )
    has_run = _regex(_RUN).search
    _LONG_NEEDLES = tuple(needle for needle in needles if has_run(needle))
    _NEEDLES = tuple(needle for needle in needles if not has_run(needle))


#: No secret by its kind, whatever slot it is in: a mail address, a file or a folder.
_NOT_HELD: Final = (
    r"^(?:[^\s@/:]+@[^\s@/:]+\.[A-Za-z]{2,}|(?:~|[A-Za-z]:)[\\/].*|\\\\[\w.-]+\\.*"
    r"|/(?:[A-Z]?[a-z]{2,15}(?:/.*)?|.*\.\w{2,5}))"
)


def _printed_forms(value: str, *, public: bool = False) -> tuple[str, ...]:
    """How ``value`` appears in output: as is, escaped for JSON or a URL; a key file by line.

    Of an address on the web only the password in it is one, also in a public slot.
    """
    if "\x00" in value or value.startswith("{"):
        return ()  # a chunk header or a JSON blob: its owner holds the parts by name
    if "\n" in value:
        return tuple(line for line in value.split() if len(line) >= 24 and "-----" not in line)
    if re.match(r"(?i)^[a-z][a-z0-9+.-]*://", value):
        value = value.partition("://")[2].partition("/")[0].rpartition("@")[0].partition(":")[2]
    elif public or re.fullmatch(_NOT_HELD, value):
        return ()
    # A plain word or number ("not-needed", "12345678") or a phone number would mask
    # ordinary text.
    if len(value) < _MIN_HELD_CHARS or (
        len(value) < 20 and re.fullmatch(r"[a-z._ -]+|[A-Z._ -]+|\+?[\d._ ()/:-]+", value)
    ):
        return ()
    from urllib.parse import quote

    encoded = {quote(value), quote(value, safe="")}
    lower = {re.sub("%..", lambda found: found.group().lower(), form) for form in encoded}
    in_json = json.dumps(value)[1:-1]
    return tuple(sorted({value, in_json, in_json.replace("/", r"\/"), *encoded, *lower}))


# --- published key formats -----------------------------------------------------

_W: Final = "[A-Za-z0-9_-]"
_END: Final = "(?![A-Za-z0-9])"
_WEND: Final = "(?![A-Za-z0-9_-])"


def _after(joined: str = "A-Za-z0-9", *, literal: str = "", colour: bool = True) -> str:
    r"""A word start in front of ``literal``: no ``joined`` character before it.

    Unlike ``\b`` it also accepts a key right behind an escape that ends in a letter
    or digit: ``\n``, ``\u201e``, ``\xe4`` or ``\303`` spelled out, ``%20``, ``%2520``, the ``=3D``
    of a mail's source, a colour code of any length (``ESC[38;5;208m``, grep's
    ``ESC[K``), raw or spelled out itself. Without ``colour`` it does not: a random run
    has a ``0m`` or a ``9K`` inside.
    """
    looks = [f"(?<![{joined}]"]
    looks += [r"(?<=\\[0abefnrtv]", r"(?<=\\u[0-9A-Fa-f]{4}", r"(?<=\\x[0-9A-Fa-f]{2}"]
    looks += [r"(?<=\\U[0-9A-Fa-f]{8}", r"(?<=\\[0-7]{3}"]
    looks += ["(?<=%[0-9A-Fa-f]{2}", "(?<=%25[0-9A-Fa-f]{2}", "(?<==3D"]
    looks += [r"(?<=[\d;:\[][mK]"] if colour else []
    return "(?:" + "|".join(f"{look}{literal})" for look in looks) + ")"


_START: Final = _after()
_NUMBER: Final = _after(r"\d")
_APP_ID: Final = _after(r"\d.")

#: ``(label, literal starts, what follows)``. A start counts at a word start only
#: (see :func:`_after`). Every format is published by its vendor or in an open
#: scanner's rule set; a vendor whose key has no published shape is covered by the
#: held values instead.
_PREFIXED: Final[tuple[tuple[str, str, str], ...]] = (
    # First: a part of one can look like a key of another format below.
    ("jwt", "eyJ", rf"{_W}{{6,}}\.(?:eyJ|ewo){_W}{{3,}}\.{_W}{{3,}}"),
    # OpenAI, Anthropic, OpenRouter, DeepSeek, Kimi and LiteLLM share "sk-". The
    # check in front keeps CSS classes ("sk-folding-cube-wrapper") out.
    (
        "openai_key",
        "sk-",
        rf"(?=[a-z_-]{{0,60}}[A-Z0-9]|(?:[a-z]{{2,8}}-)?[a-z]{{16}}){_W}{{16,}}",
    ),
    ("dodaios_internal_token", "jctl_ mdt_", rf"{_W}{{12,}}"),
    ("dodaios_internal_token", "jturn_", rf"{_W}{{8,1000}}\.[0-9a-f]{{64}}"),
    ("dodaios_internal_token", "jarvis_mcp_", rf"(?=[a-z_-]{{0,60}}[A-Z0-9]){_W}{{12,}}"),
    ("provider_key", "AIza", rf"{_W}{{30,}}"),
    ("provider_key", "AQ.", rf"{_W}{{30,}}"),
    ("provider_key", "xai-", r"(?:token-)?[A-Za-z0-9_]{20,}"),
    ("provider_key", "gsk_", r"[A-Za-z0-9]{20,}"),
    ("provider_key", "ghp_ gho_ ghu_ ghr_", r"[A-Za-z0-9]{30,}"),
    (
        "provider_key",
        "ghs_",
        rf"(?:{_W}{{16,1000}}(?:\.{_W}{{16,4000}}){{2}}|[A-Za-z0-9]{{30,}})",
    ),
    ("provider_key", "github_pat_", r"[A-Za-z0-9_]{40,244}"),
    ("nvidia_key", "nvapi-", rf"{_W}{{60,70}}"),
    ("cerebras_key", "csk-", r"[A-Za-z0-9]{48}"),
    ("huggingface_token", "hf_ api_org_", r"[A-Za-z0-9]{34}"),
    ("cartesia_key", "sk_car_", rf"{_W}{{16,64}}"),
    ("elevenlabs_key", "sk_", rf"[0-9a-f]{{48}}{_END}"),
    ("devin_token", "cog_", rf"[a-z2-7]{{52}}{_END}"),
    ("devin_token", "apk_", r"(?:user_)?[A-Za-z0-9+/]{80,180}={0,2}"),
    # Google accounts
    ("google_token", "ya29.", r"[A-Za-z0-9_.-]{20,2048}"),
    ("google_token", r"1//0 1\/\/0 1%2F%2F0 1%2f%2f0", rf"{_W}{{30,512}}"),
    ("google_client_secret", "GOCSPX-", rf"{_W}{{28,64}}"),
    # Code hosting, build, packages
    (
        "gitlab_token",
        "glpat- gloas- gldt- glrt- glrtr- glptt- glft- glimt- glagent- glwt- glsoat- glffct-",
        rf"{_W}{{20,300}}(?:\.[0-9a-z]{{2}}\.?[0-9a-z]{{7,9}})?",
    ),
    ("gitlab_token", "glcbt-", r"[A-Za-z0-9_.-]{20,4000}"),
    ("gitlab_token", "GR1348941", rf"{_W}{{20,50}}"),
    ("atlassian_token", "ATATT3 ATCTT3", r"[A-Za-z0-9_=-]{100,400}"),
    ("atlassian_token", "ATBB", r"[A-Za-z0-9]{32,60}"),
    (
        "buildkite_token",
        "bkua_ bktx_ bkwi_ bkct_ bkar_ bkjat_ bkaa_ bkaj_ bkpt_ bkpat_ bkps_",
        r"[A-Za-z0-9_.-]{40,2048}",
    ),
    ("circleci_token", "CCIPAT_ CCIPRJ_", r"[A-Za-z0-9]{22}_[A-Fa-f0-9]{40}"),
    ("docker_token", "dckr_pat_ dckr_oat_", rf"{_W}{{27,64}}"),
    ("npm_token", "npm_", r"[A-Za-z0-9]{36,64}(?![A-Za-z0-9_])"),
    ("pypi_token", "pypi-", rf"{_W}{{85,1000}}"),
    ("crates_token", "cio", rf"[A-Za-z0-9]{{32}}{_END}"),
    ("rubygems_key", "rubygems_", rf"[a-f0-9]{{48}}{_END}"),
    ("nuget_key", "oy2", rf"[a-p][a-z2-7]{{15}}[aq][a-z2-7]{{25}}[aeimquy4]{_END}"),
    # Hosting, cloud, databases
    ("vercel_token", "vcp_ vci_ vca_ vcr_ vck_", rf"{_W}{{56,120}}"),
    ("heroku_key", "HRKU-AA", rf"{_W}{{58,120}}"),
    ("railway_token", "rlwy_acct_ rlwy_wksp_", r"[A-Za-z0-9]{32,64}"),
    ("fly_token", "fm2_ fm1r_ fm1a_", r"[A-Za-z0-9+/_-]{100,4000}={0,3}"),
    ("fly_token", "fo1_", rf"{_W}{{43}}"),
    ("render_key", "rnd_", r"[A-Za-z0-9]{28,64}(?![A-Za-z0-9_])"),
    ("cloudflare_token", "cfut_ cfat_ cfk_ cfast_", r"[A-Za-z0-9]{48}"),
    ("aws_key", "AKIA ASIA ABIA ACCA", rf"[A-Z0-9]{{16}}{_END}"),
    ("azure_storage_key", "AccountKey=", r"[A-Za-z0-9+/]{86}=="),
    ("digitalocean_token", "dop_v1_ doo_v1_ dor_v1_", r"[a-f0-9]{64}"),
    ("tailscale_key", "tskey-", r"(?:[a-z]{2,12}-)?[A-Za-z0-9]{8,30}-[A-Za-z0-9]{20,64}"),
    ("supabase_key", "sbp_", r"(?:oauth_|v[0-9]_)?[a-z0-9]{40,64}"),
    ("supabase_key", "sb_secret_", rf"{_W}{{31,64}}"),
    ("neon_key", "napi_", rf"[A-Za-z0-9]{{64}}{_END}"),
    ("planetscale_token", "pscale_tkn_ pscale_pw_ pscale_oauth_", r"[A-Za-z0-9_=.-]{32,64}"),
    ("mongodb_secret", "mdb_sa_sk_", rf"{_W}{{40,64}}"),
    # Monitoring
    ("sentry_token", "sntryu_ sntrya_ sntryi_", r"[a-f0-9]{64}"),
    ("sentry_token", "sntrys_ sntrym_ sntryc_", r"[A-Za-z0-9+/=]{20,1000}_[A-Za-z0-9+/]{43}"),
    ("sentry_token", "sntryh_", rf"{_W}{{43}}"),
    ("datadog_key", "ddapp_", rf"[A-Za-z0-9]{{34}}{_END}"),
    ("grafana_token", "glsa_", r"[A-Za-z0-9]{32}_[A-Fa-f0-9]{8}"),
    ("grafana_token", "glc_", r"[A-Za-z0-9+/]{32,400}={0,3}"),
    ("grafana_token", "eyJrIjoi", r"[A-Za-z0-9+/]{40,400}={0,2}"),
    ("newrelic_key", "NRAK-", rf"[A-Za-z0-9]{{27}}{_END}"),
    ("newrelic_key", "NRII-", rf"{_W}{{32}}{_END}"),
    ("posthog_key", "phx_", rf"{_W}{{41,64}}"),
    # Messaging and mail
    ("slack_token", "xoxe.", r"xox[bp]-\d-[A-Za-z0-9]{100,250}"),
    ("slack_token", "xoxa- xoxb- xoxe- xoxo- xoxp- xoxr- xoxs- xapp-", r"[A-Za-z0-9-]{10,}"),
    ("slack_token", "xoxc-", r"(?:\d{9,15}-){3}[a-f0-9]{64}"),
    ("slack_token", "xoxd-", r"[A-Za-z0-9%+/=_-]{60,400}"),
    ("slack_token", "xwfp-", r"[A-Za-z0-9-]{20,300}"),
    (
        "slack_webhook",
        "hooks.slack.com/ hooks.slack-gov.com/",
        r"(?:services|workflows|triggers)/[A-Za-z0-9/+]{30,120}",
    ),
    (
        "discord_webhook",
        "discord.com/api/ discordapp.com/api/",
        rf"(?:v\d{{1,2}}/)?webhooks/\d{{17,20}}/{_W}{{60,80}}",
    ),
    (
        "teams_webhook",
        "webhook.office.com/webhookb2/ outlook.office.com/webhook/",
        r"[0-9a-fA-F-]{36}@[0-9a-fA-F-]{36}/IncomingWebhook/[A-Za-z0-9]{32}/[0-9a-fA-F-]{36}"
        rf"(?:/{_W}{{1,80}})?",
    ),
    ("meta_token", "EAA", r"[A-Za-z0-9]{60,2000}(?![A-Za-z0-9+/_=-])"),
    (
        "matrix_token",
        "syt_ syr_ syl_",
        rf"(?:[A-Za-z0-9+/]{{1,340}}_)?[A-Za-z]{{20}}_[A-Za-z0-9]{{6,7}}{_END}",
    ),
    ("matrix_token", "mat_ mar_ mct_ mcr_ mpt_", rf"[A-Za-z0-9]{{30}}_[A-Za-z0-9]{{6}}{_END}"),
    ("ntfy_token", "tk_", rf"[a-z0-9]{{29}}{_END}"),
    ("telnyx_key", "KEY", rf"(?!-){_W}{{55}}{_WEND}"),
    ("sendgrid_key", "SG.", rf"{_W}{{20,24}}\.{_W}{{39,50}}{_WEND}"),
    ("mailgun_key", "key-", rf"[a-f0-9]{{32}}{_END}"),
    ("resend_key", "re_", rf"[1-9A-HJ-NP-Za-km-z]{{8}}_[1-9A-HJ-NP-Za-km-z]{{24}}{_END}"),
    ("brevo_key", "xkeysib- xsmtpsib-", rf"[a-fA-F0-9]{{64}}-[A-Za-z0-9]{{16}}{_END}"),
    ("mailersend_token", "mlsn.", r"[A-Za-z0-9]{30,100}"),
    ("nylas_key", "nyk_", r"[A-Za-z0-9]{67}"),
    # Office, notes, tasks, design
    ("notion_token", "ntn_", r"\d{11}[A-Za-z0-9]{35}"),
    ("notion_token", "secret_", rf"[A-Za-z0-9]{{43}}{_END}"),
    ("airtable_token", "pat", r"[A-Za-z0-9]{14}\.[a-f0-9]{64}"),
    ("linear_key", "lin_api_", r"[A-Za-z0-9]{40,80}"),
    ("clickup_token", "pk_", rf"\d{{5,12}}_[A-Z0-9]{{32}}{_END}"),
    ("klaviyo_key", "pk_", rf"(?:[A-Za-z0-9]{{6}}_)?[a-f0-9]{{34}}{_END}"),
    ("cal_com_key", "cal_", rf"(?:live_|test_)?[a-f0-9]{{32}}{_END}"),
    ("dropbox_token", "sl.", rf"(?:u\.)?{_W}{{130,2000}}"),
    ("canva_secret", "cnvca", rf"{_W}{{51}}{_WEND}"),
    (
        "figma_token",
        "figd_ figp_ figs_ figu_ figr_ figo_ figoh_ figor_ figuh_ figur_",
        rf"{_W}{{38,64}}{_WEND}",
    ),
    ("miro_token", "eyJtaXJv", rf"[A-Za-z0-9-]{{10,64}}_{_W}{{20,64}}{_WEND}"),
    ("granola_key", "grn_", rf"{_W}{{16,128}}"),
    ("agentmail_key", "am_", rf"(?:[a-z]{{2}}_)?(?=[A-Za-z]{{0,60}}\d)[A-Za-z0-9]{{24,128}}{_END}"),
    ("onepassword_token", "ops_eyJ", r"[A-Za-z0-9+/_-]{250,2000}={0,3}"),
    (
        "onepassword_key",
        "A3-",
        r"[A-Z0-9]{6}-(?:[A-Z0-9]{11}|[A-Z0-9]{6}-[A-Z0-9]{5})(?:-[A-Z0-9]{5}){3}" + _END,
    ),
    # Customers, social, payments
    ("hubspot_token", "pat-", r"[a-z]{2,4}\d-[A-Za-z0-9]{8}-(?:[A-Za-z0-9]{4}-){3}[A-Za-z0-9]{12}"),
    ("intercom_token", "dG9rO", r"[g-v][A-Za-z0-9+/]{52,54}={0,2}(?![A-Za-z0-9+/=])"),
    ("salesforce_token", "5AEP861", r"[A-Za-z0-9._=]{80,300}"),
    ("linkedin_secret", "WPL_AP", r"\d\.[A-Za-z0-9]{16}\.[A-Za-z0-9+/]{6}=="),
    ("linkedin_token", "AQ", rf"{_W}{{300,1200}}{_WEND}"),
    # The end check keeps runs of zero bytes in base64 pictures out.
    ("x_token", "A" * 18, r"A{0,6}[A-Za-z0-9%+/=_-]{60,140}(?![A-Za-z0-9%+/=_-])"),
    ("stripe_key", "sk_live_ sk_test_ sk_prod_ rk_live_ rk_test_ rk_prod_", r"[A-Za-z0-9]{10,247}"),
    ("stripe_key", "sk_org_", r"(?:live|test)_[A-Za-z0-9]{10,247}"),
    ("square_token", "sq0atp- sq0csp-", rf"{_W}{{22,60}}"),
    ("square_token", "EAAA", rf"{_W}{{60}}{_WEND}"),
    ("shopify_token", "shpat_ shpca_ shppa_ shpss_", r"[a-fA-F0-9]{32,64}"),
    ("mercury_token", "mercury_production_", r"[a-z]{3,6}_[A-Za-z0-9]{40,50}(?:_yrucrem)?"),
    ("ramp_secret", "ramp_sec_", r"[A-Za-z0-9]{48}"),
    ("razorpay_key", "rzp_live_ rzp_test_", rf"[A-Za-z0-9]{{14}}{_END}"),
    ("paddle_key", "pdl_live_apikey_", r"[a-z0-9]{26}_[A-Za-z0-9]{22}_[A-Za-z0-9]{3}"),
)

#: ``(label, literals of which one must be present, pattern)`` for formats that do
#: not start with a fixed text. The first group, where there is one, is kept.
_SHAPES: Final[tuple[tuple[str, tuple[str, ...], str], ...]] = (
    (
        "twilio_credentials",
        ("AC", "SK"),
        rf"{_START}(?:AC|SK)[0-9a-fA-F]{{32}}(?::|%3[Aa])[0-9A-Za-z]{{32}}{_END}",
    ),
    # Not an id of the app, whose parts are plain hex: "society:jarvis:<uuid>:<uuid>".
    (
        "telegram_bot_token",
        (":", "%3"),
        rf"(?=\d{{6}}){_NUMBER}\d{{6,12}}(?::|%3[Aa])(?![0-9a-f-]+{_WEND}){_W}{{30,}}",
    ),
    (
        "discord_bot_token",
        (".",),
        rf"{_after('A-Za-z0-9_.-')}[MNO]{_W}{{22,27}}\.{_W}{{6}}\.{_W}{{27,40}}{_WEND}",
    ),
    # Z.ai / Zhipu, Ollama cloud, Mailgun, Mailchimp: 32 hex, then a typed tail.
    (
        "provider_key",
        (".", "-"),
        rf"(?=[0-9a-f]{{32}}){_START}[0-9a-f]{{32}}(?:\.(?:[A-Za-z0-9]{{16,17}}|{_W}{{24}})"
        rf"|-[0-9a-f]{{8}}-[0-9a-f]{{8}}|-us\d{{1,3}}){_WEND}",
    ),
    ("cursor_key", ("key_",), rf"{_after('A-Za-z0-9_')}key_[0-9a-f]{{64}}{_END}"),
    (
        "asana_token",
        ("/",),
        rf"(?=\d{{1,2}}/){_after('A-Za-z0-9_/.-')}\d{{1,2}}/\d{{15,20}}(?:/\d{{15,20}})?:[A-Za-z0-9]{{32,64}}{_END}",
    ),
    # Not "<number>-<git commit>", a common build name.
    (
        "x_token",
        ("-",),
        rf"(?=\d{{9}}){_after('A-Za-z0-9_-')}\d{{9,20}}-(?![0-9a-f]{{40}}{_END})[A-Za-z0-9]{{40}}{_WEND}",
    ),
    ("x_token", ("MToxO",), r"[A-Za-z0-9]{70,90}MToxO(?:mF0|nJ0)OjE(?![A-Za-z0-9+/=_-])"),
    ("meta_token", ("%7",), rf"(?=\d{{13}}){_APP_ID}\d{{13,17}}%7[Cc]{_W}{{27,40}}{_WEND}"),
    (
        "salesforce_token",
        ("!", "%21"),
        rf"{_START}00[A-Za-z0-9]{{13}}(?:!|%21)[A-Za-z0-9._-]{{80,260}}",
    ),
    (
        "microsoft_token",
        (".Ag",),
        rf"{_START}[01]\.A{_W}{{50,200}}(?:\.\d)?\.Ag{_W}{{250,3000}}(?:\.A{_W}{{200,3000}})?",
    ),
    ("home_assistant_webhook", ("/api/webhook/",), rf"(/api/webhook/){_W}{{16,128}}"),
    ("airtable_token", (".v1.",), rf"[A-Za-z0-9]{{10,40}}\.v1\.{_W}{{8,400}}\.[a-f0-9]{{32,128}}"),
    ("terraform_token", (".atlasv1.",), r"[A-Za-z0-9]{14}\.atlasv1\.[A-Za-z0-9_=-]{60,70}"),
    # <user>:<grant>:<secret> of the OAuth library most hosted MCP servers run, no such id.
    (
        "mcp_token",
        (":",),
        rf"(?<=[A-Za-z0-9_@.%+-]):(?![0-9a-f]{{16}}:[0-9a-f]{{32}}){_W}{{16}}:{_W}{{32}}"
        r"(?![A-Za-z0-9_:-])",
    ),
)

#: The same, for text without a long unbroken run (:data:`_RUN` does not apply).
_SHORT_SHAPES: Final[tuple[tuple[str, tuple[str, ...], str], ...]] = (
    ("url_password", ("@",), rf"(://){_W}{{20,255}}(?=@[A-Za-z0-9])"),
    (
        "azure_client_secret",
        ("Q~",),
        rf"{_after('A-Za-z0-9_~.+/-')}[A-Za-z0-9_~.-]{{3}}\dQ~[A-Za-z0-9_~.-]{{31,34}}(?![\w~+/-])",
    ),
    (
        "zapier_webhook",
        ("hooks.zapier.com/",),
        r"hooks\.zapier\.com/hooks/(?:catch|standard)/\d{4,12}/[A-Za-z0-9]{5,16}",
    ),
)
_PEM_BEGIN: Final = r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----"
#: Formats in which a character may stand that a shell reads as the end of a command.
_SPANNING: Final[tuple[tuple[str, tuple[str, ...], str], ...]] = (
    # A whole block, also with escaped line breaks; without its END line (output that
    # was cut off) the base64 lines that follow. Neither can eat a quote.
    (
        "pem_private_key",
        ("PRIVATE KEY",),
        rf"{_PEM_BEGIN}"
        r"(?:[^\"'<>{}]{0,8000}?-----END [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----"
        r"|(?:(?:\\+[nr]|[\r\n])+[A-Za-z0-9+/=]+)*)",
    ),
    (
        "url_password",
        ("@",),
        r"(://(?!anonymous:)[^\s:/?#@\"'<>\\]{0,256}:)(?![$*{])[^\s/?#\"'<>\\]{1,512}"
        r"(?=@[A-Za-z0-9\[])",
    ),
    ("meta_token", ("|",), rf"(?=\d{{13}}){_APP_ID}\d{{13,17}}\|{_W}{{27,40}}{_WEND}"),
)
#: The same for a command a person approves: nothing that crosses a line break or one of
#: ``; & | $ ` ( )``. The lines of a key file are masked by :func:`_mask_key_lines`.
_IN_A_REQUEST: Final[tuple[tuple[str, tuple[str, ...], str], ...]] = (
    (
        "url_password",
        ("@",),
        r"(://(?!anonymous:)[^\s:/?#@\"'<>\\;&|$`()]{0,256}:)(?![*{])"
        r"[^\s/?#\"'<>\\;&|$`()]{1,512}(?=@[A-Za-z0-9\[])",
    ),
)
#: The first full line of a key file. Its data begin as a private key does (DER, OpenSSH,
#: OpenPGP) or stand behind the header of an encrypted one. No ordinary path does.
_KEY_DATA: Final = (
    rf"{_PEM_BEGIN}(?:[\r\n]+(?:(?P<locked>DEK-Info: [A-Z0-9-]+,[0-9A-F]{{16}})|[\w-]{{2,20}}: )"
    r"[^\r\n]*)*(?:[\r\n]|\\+[nr])+"
    r"(?(locked)|(?=MI[A-Z]|M[A-H].CAQ|b3BlbnNzaC1rZXktdjE|l[A-Za-f]|x[Q-Za-f]))"
    r"(?P<line>[A-Za-z0-9+/]{64,}={0,2})"
)
#: Any line that could be one of its others, whose line breaks can be spelled out.
_KEY_LINE: Final = (
    r"(?:(?<![A-Za-z0-9+/=\\])|(?<=\\[nr]))[A-Za-z0-9+/]{64,}={0,2}(?![A-Za-z0-9+/=])"
)

# --- labels --------------------------------------------------------------------

#: A quote, also escaped once or twice (JSON inside JSON). Two backslashes in front
#: of one are an escaped backslash and the end of the string.
_Q: Final = r"(?:(?:\\{3}|\\)?[\"'])"
_NOT_MASKED: Final = r"(?!<redacted:\w+>(?!\w))"
#: A quote that ends a string and opens none ("Password:", null, ...): JSON follows it.
_CLOSING: Final = (
    rf"{_Q}(?:\s?[\],:}}]){{1,8}}"
    r"(?:\s|\\*[\"']|[\[{]|-?\d[\d.eE+-]*[\s,\]}]|(?:null|true|false)\b|$)"
)
#: A character of a value without quotes that no shell reads as the end of a command.
_PLAIN: Final = r"[^\s\"'\\;&|$`()<>]"
_LABEL: Final = (
    r"(?:api[_-]?key|access[_-]?key(?:[_-]?id)?|secret(?:[_-]?(?:access[_-]?)?key)?"
    r"|application[_-]?key|private[_-]?(?:key|token)|(?P<password>passw(?:or[dt]|d)|passphrase|\bpwd)"
    r"|(?:access|auth|refresh|id|bot|app|client|session|bearer|api|proxy)[_-]?token"
    r"|\bx-[a-z0-9-]{1,40}-(?:token|secret|auth)"
    r"|(?-i:_(?:TOKEN|KEY|PAT|PASS|PWD|CREDENTIALS)))"
)
#: The labels whose value has always been masked up to the next space.
_WIDE_LABEL: Final = (
    r"\b(?:api[_-]?key|secret(?:[_-]?key)?|password|passwd|pwd|access[_-]?token|auth[_-]?token"
    r"|client[_-]?secret)\b"
)
_ASSIGN: Final = r"\s*(?:=>|[:=]|\\u003[ad])\s*"
#: From a label to its value. A quoted label takes a quoted value only: anything
#: else behind it is a JSON number or container.
_TO_VALUE: Final = rf"(?P<json>{_Q})?{_ASSIGN}(?(json){_Q}|{_Q}?)"
#: A value in quotes ends at its quote.
_QUOTED: Final = (
    rf"(?P<quote>{_Q}){_NOT_MASKED}(?:(?!(?P=quote))(?:\\.|[^\\\r\n\"])){{8,}}(?=(?P=quote))"
)

_COOKIE: Final = rf"(?:(?!=){_PLAIN}){{1,256}}={_PLAIN}{{0,4096}}"

#: What a how-to writes instead of a key: ``YOUR_API_KEY``, ``your-token``, ``jctl_...``.
_STAND_IN: Final = (
    r"(?!(?i:your[_-][a-z_-]+|(?-i:[A-Z]{2,}(?:_[A-Z]{2,})+)|[a-z_-]{0,12}\.{3})"
    r"(?![\w~+/=-]|\.\w))"
)

#: ``(label, lower-case words of which one must be present, pattern)``; the first
#: group is kept, and so are ``quote`` and ``open``. No value may end on a quote or on the
#: backslash of an escape, so a JSON document in a log line mostly stays one.
_LABELLED: Final[tuple[tuple[str, tuple[str, ...], str], ...]] = (
    # Without quotes up to the next space, over ``;``, ``&`` and spelled-out line breaks:
    # what these labels have always hidden.
    (
        "labelled_secret",
        ("key", "token", "secret", "pass", "pwd"),
        rf"(?i)({_WIDE_LABEL}(?P<json>{_Q})?{_ASSIGN})(?(json)|(?!{_CLOSING}))(?:{_QUOTED}"
        rf"|(?P<open>{_Q}?){_NOT_MASKED}(?=[^\s\"']{{8}})(?:\\[^\"'\s]|[^\s\"'\\])+)",
    ),
    (
        "query_secret",
        ("=",),
        r"(?i)((?:[?&;#]|\\u0026)"
        r"(?:api[_-]?key|key|token|(?:access|refresh|id|auth|session|bot|page)[_-]?token"
        r"|auth|(?:client[_-]?)?secret|password|passwd|pwd|ticket|app[_-]?(?:key|secret)|hapikey|appid"
        r"|webhook[_-]?secret)(?:=|\\u003d))"
        rf"{_NOT_MASKED}(?=[^&\s\"']{{8}})(?:\\[^\"'\s&]|[^&\s\"'\\])+",
    ),
    # Words a link of a shop or a calendar uses as well: only with an opaque value.
    (
        "query_secret",
        ("=",),
        r"(?i)((?:[?&;#]|\\u0026)(?:code|state|(?:x-(?:amz|goog)-)?sig(?:nature)?)(?:=|\\u003d))"
        r"(?=[^&\s\"'<>#\\]{0,200}?(?<![a-z0-9])(?=[a-z]{0,30}\d)(?-i:(?=[A-Z0-9]{0,30}[a-z]))"
        rf"[a-z0-9]{{16}}){_NOT_MASKED}[^&\s\"'<>#\\]{{16,4096}}",
    ),
    # Alone on its line: whole, whatever characters it has.
    (
        "authorization_header",
        ("authorization",),
        rf"(?im)(^[^\S\n]*authorization\s*[:=]\s*){_NOT_MASKED}\S{{12,}}(?=\s*$)",
    ),
    (
        "authorization_header",
        ("authorization",),
        rf"(?i)(authorization{_TO_VALUE}"
        r"(?:(?:bearer|basic|token|bot|apikey|key|digest|klaviyo-api-key)\s{1,3}"
        r"|(?=[^\s\"']{0,80}\d)))"
        # "<number>|<token>" is how one common web framework issues them.
        rf"{_NOT_MASKED}{_STAND_IN}"
        r"(?:\d{1,10}\|(?=[A-Za-z0-9]{30}))?[A-Za-z0-9._~+/=!*%:-]{8,8192}",
    ),
    ("bearer_token", ("bearer",), rf"(?i)\bbearer\s+{_STAND_IN}[A-Za-z0-9._~+/=-]{{16,8192}}"),
    (
        "app_password",
        ("pass",),
        rf"(?i)((?:gmail|google|smtp|imap|app)[\w .-]{{0,24}}pass(?:wor[dt])?{_TO_VALUE})"
        r"(?-i:[a-z]{4}(?:[ \u00a0]?[a-z]{4}){3})(?![A-Za-z0-9])",
    ),
    # Not a word alone, except for a password ("session-token: explained in ...").
    (
        "labelled_secret",
        ("key", "token", "secret", "pass", "pwd", "_pat", "credentials"),
        rf"(?i)({_LABEL}(?P<json>{_Q})?{_ASSIGN})(?(json)|(?!{_CLOSING}))"
        rf"(?(password)|(?={_Q}?(?:\S{{0,80}}?\d|\S{{20}})))(?:{_QUOTED}"
        rf"|(?P<open>(?(json){_Q}|{_Q}?)){_NOT_MASKED}"
        rf"(?:{_PLAIN}|\\(?![\"'\\nrtbfu/])){{8,4096}})",
    ),
    (
        "flag_secret",
        ("--",),
        r"(?i)(--(?:[a-z0-9]+-){0,4}(?:token|api-?key|password|passwd|secret|access-key)"
        rf"(?:=|\s{{1,3}}|{_Q},\s?(?={_Q})){_Q}?)(?![-{{]){_PLAIN}{{8,4096}}",
    ),
    (
        "curl_user",
        ("curl",),
        rf"(\bcurl\b[^\r\n]{{0,400}}?\s(?:-u|--user)(?:=|\s{{0,3}}){_Q}?[^\s:\"']{{1,128}}:)"
        rf"{_NOT_MASKED}{_PLAIN}{{3,512}}",
    ),
    # Its "name=value" pairs, not the rest of the line, if one could be a session.
    (
        "cookie",
        ("cookie",),
        rf"(?im)((?:^|[\"'\s]|\\[nr])(?:set-)?cookie{_TO_VALUE})"
        r"(?=[^\r\n\"'\\]{0,500}?=(?=[^\s;]{0,80}\d)[\w%+/.~-]{12})"
        rf"{_NOT_MASKED}{_COOKIE}(?:;\s?{_COOKIE})*",
    ),
)

#: Not a digest that says it is one.
_NO_DIGEST: Final = r"(?!(?<=sha256:)[0-9a-fA-F]{64}(?![A-Za-z0-9+/]))"
#: Not one character over and over (padding, the hash of nothing) and not a git SHA-1.
_VARIED: Final = r"(?!(?:([A-Za-z0-9+])\2*|[0-9a-f]{40})(?![A-Za-z0-9+]))"
#: A run behind or in front of ``_`` is a part of a name or a link ("report_<sha256>.pdf",
#: "live_<id>" in the link of an invoice). The first group, which stays, is empty or the
#: folder behind a ``_`` ("my_data/<run>").
_OPAQUE_END: Final = "(?![A-Za-z0-9_])"
#: What no format above named: a bare ``token=`` with a digit in its value, and long
#: opaque runs. 64 hex is a SHA-256; a git SHA-1 has 40 and stays, also in a link. A base64
#: run needs a part no folder is called: 20 characters, or eight with a digit and both cases.
_OPAQUE: Final[tuple[tuple[str, tuple[str, ...], str], ...]] = (
    (
        "labelled_secret",
        ("token",),
        # Not a model's name ("gpt-4o-mini-2024-07-18"): a word and short groups.
        rf"(?i)(\btoken{_TO_VALUE})(?!(?-i:[a-z]{{2,12}}(?:[.-][a-z0-9]{{1,8}})+)(?![\w.~+/=-]))"
        r"(?=[A-Za-z._~+/=-]{0,60}\d)[A-Za-z0-9._~+/=-]{16,4096}",
    ),
    (
        "long_hex_secret",
        ("",),
        rf"(){_after('A-Za-z0-9_', colour=False)}(?=[0-9a-fA-F]{{64}}){_NO_DIGEST}{_VARIED}"
        rf"[0-9a-fA-F]+{_OPAQUE_END}",
    ),
    (
        "long_base64_secret",
        ("",),
        rf"({_after('A-Za-z0-9+/_', colour=False)}|(?<=_)[A-Za-z0-9]*(?=[+/])){_NO_DIGEST}"
        # Never from inside an escape or a colour code: its last letter is no part of the run.
        r"(?!(?<=[\x1bbBe3]\[)[\d;]*[mK])(?!(?<=\\)(?:[bfnrt]|u[0-9A-Fa-f]{4}))"
        rf"(?=(?:[A-Za-z0-9+]*/)*?{_VARIED}(?:[A-Za-z0-9+]{{20}}"
        r"|(?=[A-Za-z+]*\d)(?=[a-z\d+]*[A-Z])(?=[A-Z\d+]*[a-z])[A-Za-z0-9+]{8}))"
        rf"[A-Za-z0-9+/]{{64,}}={{0,2}}{_OPAQUE_END}",
    ),
)

# --- matching ------------------------------------------------------------------

#: Every format above holds an unbroken run at least this long; most lines do not.
_RUN: Final = r"[A-Za-z0-9_-]{15}"
_LONG_RUN: Final = r"[A-Za-z0-9_-]{26}"
_OPAQUE_RUN: Final = r"[A-Za-z0-9+/]{64}"
#: The runs of a long text, with what :func:`_after` accepts in front of them. The
#: literals are looked up in these alone: about 4 % of a source file.
_WIDE_RUN: Final = r"(?:\[[\d;:]{0,40}[mK])?[A-Za-z0-9_\-+/=.%~!:|@\\]{15,}"
#: What can stand in or before a key without being part of it: a colour code (grep colours
#: the part it was asked for) or another code of a terminal, raw or spelled out, or a
#: spelled-out ASCII character (``\\u002b`` for ``+``), escaped up to 15 times itself.
_INSIDE: Final = (
    r"(?:\x1b|(?<!\\)\\{1,65535}(?:u001[bB]|x1[bB]|033|e))"
    r"(?:(?P<colour>\[[\d;:]*[mK])|\[[0-?]*[ -/]*[@-~]|[()][0-9A-Za-z]|[78=>cDEHM])"
    r"|(?<!\\)\\{1,65535}u00(?P<char>[2-7][0-9A-Fa-f])"
)
#: How a provider's message shows a key it cut short, and what the error texts of a
#: chat's turn have always hidden behind these words. In the middle of a word
#: ("risk-assessment") only with a digit or a capital letter.
_SHORTENED: Final = (
    rf"{_START}(?i:c?sk)[_-]{_W}{{6,}}|{_START}(?i:[pr]k|gh[op]|xox[abp])[_-]{_W}{{8,}}"
    rf"|{_START}(?i:[pr]k|gh[oprsu]|xox[a-z]|gsk|xai)[_-](?={_W}{{0,40}}[A-Z0-9]){_W}{{6,}}"
    r"|(?:sk-|[sr]k_(?:live|test)_|xox[abop]-|gh[po]_|github_pat_|ya29\.)"
    rf"(?={_W}{{0,40}}[A-Z0-9]){_W}{{6,}}|AIza{_W}{{10,}}|eyJ[A-Za-z0-9._-]{{20,}}"
    r"|(?i:bearer)\s+[A-Za-z0-9._~+/=-]{8,}"
    r"|(?i:authorization|api[_-]?key)[\s:=]+(?=[A-Za-z._-]{0,40}?(?:\d|[a-z][A-Z]|[A-Za-z]{16}))"
    r"[A-Za-z0-9._-]{16,}"
)
_LONG_TEXT: Final = 4096
#: A longer text is masked in parts of this size, so that no other thread waits long.
_PART_CHARS: Final = 16 * 1024
#: A line break that stands between no label and its value.
_BREAK: Final = r"(?<![:=\s])(?<!earer)\n(?!\s*[:=])"

_COMPILED: dict[str, re.Pattern[str]] = {}


def _regex(source: str) -> re.Pattern[str]:
    """``source`` compiled on its first use: start-up pays for no rule it does not need."""
    found = _COMPILED.get(source)
    if found is None:
        found = _COMPILED[source] = re.compile(source)
    return found


@functools.cache
def _starts() -> tuple[tuple[str, str, str], ...]:
    """``(start, label, pattern)``, the literal first: the scan is then a plain text search."""
    return tuple(
        (start, label, text + _after(literal=text) + rest)
        for label, starts, rest in _PREFIXED
        for start in starts.split()
        for text in (re.escape(start),)
    )


@functools.cache
def _word_start() -> re.Pattern[str]:
    """Any start at a plain word start, as one prefix tree (three times faster than a list)."""
    tree: dict[str, Any] = {}
    for start, _, _ in _starts():
        node = tree
        for char in start:
            node = node.setdefault(char, {})
        node[""] = {}

    def source(node: dict[str, Any]) -> str:
        if "" in node:
            return ""
        options = [re.escape(char) + source(rest) for char, rest in sorted(node.items())]
        return options[0] if len(options) == 1 else f"(?:{'|'.join(options)})"

    return re.compile("(?<![A-Za-z0-9])" + source(tree))


def _starts_in(hay: str) -> tuple[str, ...]:
    """The key starts in ``hay``, as texts a full start begins with."""
    # One may stand right behind an escape or a colour code.
    if "\\" in hay or "%" in hay or "=3D" in hay or _regex(r"\[[\d;:]*[mK]").search(hay):
        return tuple(start for start, _, _ in _starts() if start in hay)
    return tuple({found.group() for found in _word_start().finditer(hay)})


def _sub(label: str, source: str, text: str) -> str:
    rule = _regex(source)
    kept = r"\1" if rule.groups else ""
    if "quote" in rule.groupindex:
        kept += r"\g<quote>\g<open>"
    return rule.sub(f"{kept}<redacted:{label}>", text)


def _apply(
    rules: tuple[tuple[str, tuple[str, ...], str], ...], hay: str, text: str, *, probe: bool = False
) -> str:
    """``text`` with every rule applied that has one of its literals in ``hay``.

    ``probe``: ``hay`` holds all a match needs, so it is searched before ``text`` is.
    """
    for label, literals, source in rules:
        for literal in literals:
            if literal in hay:
                if not probe or _regex(source).search(hay):
                    text = _sub(label, source, text)
                break
    return text


def _mask_labelled(text: str) -> str:
    # Each rule needs one of these; most log lines have none.
    if "=" in text or ":" in text or "--" in text or "earer" in text or "EARER" in text:
        return _apply(_LABELLED, text.lower(), text)
    return text


def _mask_runs(text: str) -> str:
    """The formats that need an unbroken run."""
    hay = text if len(text) <= _LONG_TEXT else "\n".join(_regex(_WIDE_RUN).findall(text))
    found = _starts_in(hay)
    if found:
        for start, label, source in _starts():
            if start.startswith(found):
                text = _sub(label, source, text)
    if _regex(_LONG_RUN).search(hay):
        text = _apply(_SHAPES, hay, text, probe=True)
    return text


def redact_secrets(text: str, *, labels: bool = True, exact: bool = False) -> str:
    """Mask credentials in ``text``, leaving the rest of it intact.

    Each one is replaced by ``<redacted:NAME>``, so a reader still sees *that*
    a secret was there and of what kind; a labelled one keeps its label
    (``api_key=<redacted:labelled_secret>``). ``labels=False`` masks held
    values and published key formats only, for text that has to stay usable.
    ``exact`` is for text that is a command: no label rules either, and no format
    that could reach over a shell separator.

    A key with a colour code or a spelled-out character inside, or right behind another
    code of a terminal, is found as well, and the text then loses these; ``exact``
    leaves such a key as it is.
    """
    if not text:
        return text
    if _RETIRED and time.monotonic() >= _NEXT_EXPIRY:
        with _HELD_LOCK:
            _collect_needles()
    labels = labels and not exact
    if len(text) > _PART_CHARS and "PRIVATE KEY" not in text:  # the lines of one belong together
        return "\n".join(_mask_escaped(part, labels, exact) for part in _parts(text))
    return _mask_escaped(text, labels, exact)


def _mask_escaped(text: str, labels: bool, exact: bool) -> str:
    """Every rule on ``text``, and once more on what is left without the escapes in it."""
    out = _mask(text, labels, exact)
    if not exact and ("\x1b" in out or "\\" in out):
        plain = _regex(_INSIDE).sub(_plain_text, out)
        if plain != out:
            masked = _mask(plain, labels, exact)
            if labels:
                masked = _mask_opaque(masked)
            if masked != plain:
                return masked
    return _mask_opaque(out) if labels else out


def _parts(text: str) -> Iterator[str]:
    """``text`` cut at the line breaks behind each :data:`_PART_CHARS`, without them."""
    start = 0
    while found := _regex(_BREAK).search(text, start + _PART_CHARS):
        yield text[start : found.start()]
        start = found.end()
    yield text[start:]


def _plain_text(found: re.Match[str]) -> str:
    """The character unless JSON needs its escape, nothing for a colour, else a space."""
    if found["char"] is None:
        return "" if found["colour"] else " "
    char = chr(int(found["char"], 16))
    return found.group() if char in ('"', "\\", "\x7f") else char


def _mask(text: str, labels: bool, exact: bool) -> str:
    out = text
    has_run = _regex(_RUN).search(out) is not None or "eyJ" in out
    for needle in _LONG_NEEDLES + _NEEDLES if has_run else _NEEDLES:
        if needle in out:
            out = out.replace(needle, "<redacted:stored_credential>")
    if labels:
        if len(out) <= _LONG_TEXT:
            out = _mask_labelled(out)
        else:  # by line: only those with a label word are searched
            out = "\n".join(map(_mask_labelled, _regex(_BREAK).split(out)))
    if exact:
        out = _apply(_IN_A_REQUEST, out, out)
        if "PRIVATE KEY" in out:
            block = rf"(?s){_PEM_BEGIN}.*?(?:-----END [A-Z0-9 ]{{0,40}}PRIVATE KEY|\Z)"
            out = _regex(block).sub(_mask_key_lines, out)
    else:
        out = _apply(_SPANNING, out, out)
    out = _apply(_SHORT_SHAPES, out, out)
    return _mask_runs(out) if has_run else out


def _mask_opaque(text: str) -> str:
    """Last: a run it finds can be a piece of a key that has a colour code in front of it."""
    if "oken" in text or "OKEN" in text or _regex(_OPAQUE_RUN).search(text):
        return _apply(_OPAQUE, text.lower(), text)
    return text


def _mask_key_lines(block: re.Match[str]) -> str:
    """The data of a key file, each line on its own: a command among them stays visible.

    A masked line is as long as the first one, 64 characters or more. The short last line
    of a key stays: it could be a path, and no key can be made from it.
    """
    first = _regex(_KEY_DATA).match(block.group())
    if first is None:
        return block.group()
    width = len(first["line"])
    return _regex(_KEY_LINE).sub(
        lambda line: "<redacted:pem_private_key>" if len(line.group()) == width else line.group(),
        block.group(),
    )


def redact_error(text: str) -> str:
    """:func:`redact_secrets` for a provider's words, which may show a key cut short."""
    return _sub("shortened_key", _SHORTENED, redact_secrets(text)) if text else text


def redact_link(link: str) -> str:
    """A link that has to stay usable: only keys, held values and a query's ``token=`` go."""
    rules = tuple(rule for rule in _LABELLED if rule[0] == "query_secret")
    return _apply(rules, link.lower(), redact_secrets(link, labels=False))


#: Below this a nested value is left out: a structure this deep is no tool's output.
_MAX_DEPTH: Final = 200


def redact_data(
    value: Any, *, labels: bool = True, exact: bool = False, field_chars: int = 1, _depth: int = 0
) -> Any:
    """``value`` with every string in it masked, keys included; its structure stays.

    With ``labels`` a string or a long number under a credential's name
    (``{"password": ...}``) is masked whatever it looks like, from ``field_chars``
    characters on. An unchanged container is returned as is. An object that is no plain
    data is returned untouched: :func:`redact_json` masks what is written of it.
    """
    if isinstance(value, str):
        if len(value) < _MIN_HELD_CHARS:
            return value
        return redact_secrets(value, labels=labels, exact=exact)
    if not isinstance(value, (dict, list, tuple)) or not value:
        return value
    if _depth >= _MAX_DEPTH:
        return "<redacted:nested_too_deep>"
    masked = functools.partial(
        redact_data, labels=labels, exact=exact, field_chars=field_chars, _depth=_depth + 1
    )
    if isinstance(value, dict):
        pairs = {
            masked(key)
            if isinstance(key, str) and len(key) >= 16  # a field name, or a key itself
            else key: "<redacted:labelled_secret>"
            if labels and _is_credential(key, item, field_chars)
            else masked(item)
            for key, item in value.items()
        }
        same = len(pairs) == len(value) and all(
            key in pairs and pairs[key] is item for key, item in value.items()
        )
        return value if same else pairs
    items = [masked(item) for item in value]
    if all(new is old for new, old in zip(items, value, strict=True)):
        return value
    return items if isinstance(value, list) else tuple(items)


_SECRET_FIELD: Final = rf"(?i)(?:.*{_LABEL}|(?:proxy-)?authorization|(?:set-)?cookie)"


def _is_credential(key: object, item: object, field_chars: int) -> bool:
    """Whether the field name alone says that ``item``, if long enough, is a secret."""
    if not isinstance(key, str) or isinstance(item, bool) or not item:
        return False
    if not isinstance(item, str) and not (isinstance(item, int) and abs(item) >= 10_000_000):
        return False
    if len(str(item)) < field_chars:
        return False
    if key.lower() == "token":  # also a word of a text and a count of a model
        return isinstance(item, str) and len(item) >= 16 and any(map(str.isdigit, item))
    return _regex(_SECRET_FIELD).fullmatch(key) is not None


def redact_json(
    value: Any, *, labels: bool = True, exact: bool = False, field_chars: int = 1, **options: Any
) -> str:
    """``value`` masked and then encoded as JSON (``options`` of ``json.dumps``).

    What JSON has no form for is written as its masked text.
    """

    def masked_text(item: Any) -> str:
        return redact_secrets(str(item), labels=labels, exact=exact)

    data = redact_data(value, labels=labels, exact=exact, field_chars=field_chars)
    return json.dumps(data, default=masked_text, **options)


def redact_request(value: Any) -> Any:
    """What a person is about to approve: only keys and held values are hidden.

    No label rule reads its texts, and no format reaches over a shell separator, so the
    whole action stays visible. Masked as a whole are a held value, which is the
    person's own whatever characters it has, and a field of the arguments that is
    named like a credential.
    """
    return redact_data(value, exact=True)


def redact_bytes(raw: bytes, *, labels: bool = True) -> bytes:
    """The raw output of a child process, masked: JSON by line, anything else as text."""
    lines = raw.decode("utf-8", "surrogateescape").split("\n")
    out: list[str] = []
    for is_json, group in itertools.groupby(lines, lambda line: line.lstrip()[:1] in ("{", "[")):
        if is_json:
            out.extend(_mask_json_line(line, labels) for line in group)
        else:
            out.append(redact_secrets("\n".join(group), labels=labels))
    return "\n".join(out).encode("utf-8", "surrogateescape")


def _mask_json_line(line: str, labels: bool) -> str:
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):  # a text that only starts like a document
        return redact_secrets(line, labels=labels)
    masked = redact_data(data, labels=labels)
    if masked is data:
        return line
    # All ASCII: a line can hold half a surrogate pair, which no file can be given.
    return json.dumps(masked) + line[len(line.rstrip("\r")) :]


#: How much of a log is masked in one go: other threads run in between.
_BLOCK_BYTES: Final = 64 * 1024


def redact_file(path: Path, *, start: int = 0) -> None:
    """Mask the log a child process wrote straight into ``path``, once it has ended.

    Only what follows byte ``start`` is read (all of a file that is shorter by now), by
    blocks of whole lines (one over 64 KB is cut); the file is written from the first
    block that changes. An unreadable file stays as it is.
    """
    import shutil  # not on start-up's path, which loads this module
    import tempfile

    try:
        with path.open("r+b") as handle:
            if handle.seek(0, 2) < start:
                start = 0
            handle.seek(start)
            blocks = iter(lambda: handle.read(_BLOCK_BYTES) + handle.readline(_BLOCK_BYTES), b"")
            for raw in blocks:
                masked = redact_bytes(raw)
                if masked != raw:
                    break
                start += len(raw)
            else:
                return
            with tempfile.TemporaryFile() as rest:
                rest.write(masked)
                rest.writelines(map(redact_bytes, blocks))
                rest.seek(0)
                handle.seek(start)
                shutil.copyfileobj(rest, handle)
                handle.truncate()
    except FileNotFoundError:
        return  # the child wrote none
    except OSError as exc:
        logging.getLogger(__name__).warning("child log %s not masked: %s", path.name, exc)


def secret_kinds(text: str, *, labels: bool = True) -> list[str]:
    """The names of what :func:`redact_secrets` would mask, never the values."""
    masked = redact_secrets(text, labels=labels)
    if masked == text:
        return []
    now, before = (Counter(re.findall(r"<redacted:(\w+)>", said)) for said in (masked, text))
    # A mask that stood there before is no secret, unless a new one took its place.
    return list(now - before or now)


def safe_preview(
    value: Any, *, max_chars: int = DEFAULT_PREVIEW_CHARS, exact: bool = False
) -> str:
    """Mask ``value`` -> write it as text -> cap to ``max_chars``.

    The one gate every persisted telemetry preview passes. Structured data becomes
    JSON, not a Python repr: the trace narrative and the UI read it back. Never raises:
    a value whose ``str()`` blows up degrades to its type name. The cap appends a
    ``… (+N more chars)`` marker so a truncated preview is honest about being
    truncated rather than silently cut. ``exact``: see :func:`redact_request`.
    """
    if value is None:
        return ""
    try:
        if isinstance(value, dict | list | tuple):
            text = redact_json(value, exact=exact, ensure_ascii=False)
        else:
            text = redact_secrets(str(value), exact=exact)
    except Exception:  # noqa: BLE001 — a preview must never crash the caller
        return f"<{type(value).__name__}>"
    return cap_text(text, max_chars)


def cap_text(text: str, max_chars: int) -> str:
    """``text`` cut to ``max_chars``, with a note of how much is missing."""
    if max_chars > 0 and len(text) > max_chars:
        dropped = len(text) - max_chars
        text = text[:max_chars] + f"… (+{dropped} more chars)"
    return text


def _masked_attribute(name: str) -> Any:
    """An attribute whose text is masked the moment it is set."""

    def store(record: logging.LogRecord, value: str | None) -> None:
        record.__dict__[name] = redact_secrets(value) if value else value

    return property(lambda record: record.__dict__.get(name), store)


class MaskedLogRecord(logging.LogRecord):
    """The stdlib log record of every process: what a formatter makes of it is masked.

    ``logging.Formatter`` builds a line from :meth:`getMessage`, ``exc_text`` and
    ``stack_info``; it writes the traceback into ``exc_text`` before it prints it. The
    texts in ``args`` are masked for a handler that reads them itself (an access log).
    ``msg`` and ``exc_info`` are as they were passed.
    """

    exc_text = _masked_attribute("exc_text")
    stack_info = _masked_attribute("stack_info")

    @property
    def args(self) -> Any:
        return redact_data(self.__dict__["args"])

    @args.setter
    def args(self, value: Any) -> None:
        self.__dict__["args"] = value

    def getMessage(self) -> str:  # noqa: N802 - stdlib name
        text, args = str(self.msg), self.__dict__["args"]
        return redact_secrets(text % args if args else text)


__all__ = [
    "DEFAULT_PREVIEW_CHARS",
    "MaskedLogRecord",
    "cap_text",
    "hold_secret",
    "public_slot",
    "redact_bytes",
    "redact_data",
    "redact_error",
    "redact_file",
    "redact_json",
    "redact_link",
    "redact_request",
    "redact_secrets",
    "safe_preview",
    "secret_kinds",
]
