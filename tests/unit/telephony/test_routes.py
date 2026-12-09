"""REST-route tests for the telephony contract (section 4).

These run against a bare FastAPI app with only the telephony router mounted, an
injected fake config, and monkeypatched secrets/config-writer so nothing
touches the real ``jarvis.toml`` or Credential Manager.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from urllib.parse import quote, urlencode

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import dodaios.ui.web.telephony_routes as routes
from dodaios.core.config import JarvisConfig, TwilioConfig
from dodaios.telephony.status import TelephonyManager
from dodaios.ui.web.telephony_routes import router as telephony_router


@pytest.fixture
def fake_cfg() -> JarvisConfig:
    cfg = JarvisConfig()
    cfg.integrations.twilio = TwilioConfig(
        enabled=True,
        account_sid="AC0123456789abcdef0123456789abcdef",
        phone_number="+49301234567",
        allowed_callers=["+4915112345678"],
        public_base_url="https://jarvis.example.com",
        language_code="de-DE",
        max_call_seconds=600,
    )
    return cfg


@pytest.fixture
def app(fake_cfg: JarvisConfig, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    # A realtime voice that can serve a phone line is set up (see the refusal
    # tests below for the other case).
    monkeypatch.setattr(routes, "_phone_ready", lambda _cfg: True)
    application = FastAPI()
    application.include_router(telephony_router)
    application.state.config = fake_cfg
    application.state.telephony_manager = TelephonyManager()
    application.state.bus = None
    return application


@pytest.fixture
def secret_store(monkeypatch):
    store: dict[str, str] = {"twilio_auth_token": "supersecrettoken"}

    def fake_get(key, env_fallback=None):
        return store.get(key)

    def fake_set(key, value):
        store[key] = value
        return True

    monkeypatch.setattr(routes, "get_secret", fake_get)
    monkeypatch.setattr(routes, "set_secret", fake_set)
    return store


def test_status_shape(app, secret_store):
    with TestClient(app) as client:
        r = client.get("/api/telephony/status")
    assert r.status_code == 200
    body = r.json()
    for key in (
        "available",
        "configured",
        "enabled",
        "account_sid_masked",
        "phone_number",
        "public_base_url",
        "webhook_url",
        "auth_token_set",
        "twilio_reachable",
        "twilio_error",
        "tts_provider",
        "tts_voice",
        "active_calls",
        "max_call_seconds",
    ):
        assert key in body, f"missing {key}"
    assert body["configured"] is True
    assert body["webhook_url"] == "https://jarvis.example.com/api/telephony/voice"
    assert body["account_sid_masked"].startswith("AC")
    assert "0123456789abcdef0123456789abcdef" not in body["account_sid_masked"]
    # The voice a call speaks with is the realtime engine's (none set here).
    assert body["tts_provider"] == ""
    assert body["auth_token_set"] is True


def test_status_not_configured_without_token(app, monkeypatch):
    monkeypatch.setattr(routes, "get_secret", lambda *a, **k: None)
    with TestClient(app) as client:
        r = client.get("/api/telephony/status")
    assert r.status_code == 200
    assert r.json()["configured"] is False
    assert r.json()["auth_token_set"] is False


def test_config_get_returns_non_secret_fields(app, secret_store):
    with TestClient(app) as client:
        r = client.get("/api/telephony/config")
    assert r.status_code == 200
    body = r.json()
    assert body["phone_number"] == "+49301234567"
    assert body["auth_token_set"] is True
    assert "auth_token" not in body  # never leak the secret value


def test_config_post_validates_e164(app, secret_store, monkeypatch):
    monkeypatch.setattr(routes, "cfg_mod", routes.cfg_mod)
    with TestClient(app) as client:
        r = client.post("/api/telephony/config", json={"phone_number": "0301234"})
    assert r.status_code == 422
    assert "E.164" in r.json()["error"]


def test_config_post_validates_url(app, secret_store):
    with TestClient(app) as client:
        r = client.post("/api/telephony/config", json={"public_base_url": "not a url"})
    assert r.status_code == 422


def test_config_post_persists_via_writer(app, secret_store, fake_cfg, monkeypatch):
    written: dict[str, object] = {}

    def fake_writer(values, **kw):
        written.update(values)
        # Reflect into the fake config so the re-read returns the new value.
        for k, v in values.items():
            setattr(fake_cfg.integrations.twilio, k, v)

    monkeypatch.setattr("dodaios.core.config_writer.set_telephony_config", fake_writer)
    monkeypatch.setattr(routes.cfg_mod, "load_config", lambda *a, **k: fake_cfg)

    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/config",
            json={"greeting": "Hallo!", "max_call_seconds": 300},
        )
    assert r.status_code == 200
    assert written["greeting"] == "Hallo!"
    assert written["max_call_seconds"] == 300
    assert r.json()["greeting"] == "Hallo!"


def test_credentials_stores_token_and_sid(app, secret_store, fake_cfg, monkeypatch):
    written: dict[str, object] = {}
    monkeypatch.setattr(
        "dodaios.core.config_writer.set_telephony_config",
        lambda values, **kw: written.update(values),
    )
    monkeypatch.setattr(routes.cfg_mod, "load_config", lambda *a, **k: fake_cfg)

    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/credentials",
            json={
                "account_sid": "AC" + "f" * 32,
                "auth_token": "newtoken",
            },
        )
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert secret_store["twilio_auth_token"] == "newtoken"
    assert written["account_sid"] == "AC" + "f" * 32


def test_credentials_rejects_bad_sid(app, secret_store):
    with TestClient(app) as client:
        r = client.post("/api/telephony/credentials", json={"account_sid": "XX123"})
    assert r.status_code == 422


def test_config_post_updates_live_shared_config_without_reload(
    app, secret_store, fake_cfg, monkeypatch
):
    """Bug: POST /config wrote to disk but request.app.state.config (the SAME
    object WebServer holds) was never updated, so the live webhook/media
    socket kept serving stale values until a restart."""

    def fake_writer(values, **kw):
        for k, v in values.items():
            setattr(fake_cfg.integrations.twilio, k, v)

    monkeypatch.setattr("dodaios.core.config_writer.set_telephony_config", fake_writer)
    monkeypatch.setattr(routes.cfg_mod, "load_config", lambda *a, **k: fake_cfg)

    live_twilio_before = app.state.config.integrations.twilio
    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/config",
            json={"greeting": "Servus!", "max_call_seconds": 120},
        )
    assert r.status_code == 200
    # The SAME object app.state.config points at must reflect the update —
    # no reassignment, no reload needed.
    assert app.state.config.integrations.twilio is live_twilio_before
    assert app.state.config.integrations.twilio.greeting == "Servus!"
    assert app.state.config.integrations.twilio.max_call_seconds == 120


def test_credentials_post_updates_live_shared_config_sid(app, secret_store, fake_cfg, monkeypatch):
    monkeypatch.setattr(
        "dodaios.core.config_writer.set_telephony_config",
        lambda values, **kw: setattr(
            fake_cfg.integrations.twilio, "account_sid", values["account_sid"]
        ),
    )
    monkeypatch.setattr(routes.cfg_mod, "load_config", lambda *a, **k: fake_cfg)

    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/credentials",
            json={"account_sid": "AC" + "e" * 32},
        )
    assert r.status_code == 200
    assert app.state.config.integrations.twilio.account_sid == "AC" + "e" * 32


def test_credentials_reports_partial_commit_when_sid_write_fails(
    app, secret_store, fake_cfg, monkeypatch
):
    """Token save succeeds, SID write fails: the response must say so
    honestly (token_saved=True) instead of an opaque bare 409."""

    def _boom(values, **kw):
        raise RuntimeError("disk full (simulated)")

    monkeypatch.setattr("dodaios.core.config_writer.set_telephony_config", _boom)

    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/credentials",
            json={"account_sid": "AC" + "d" * 32, "auth_token": "freshtoken"},
        )
    assert r.status_code == 409
    body = r.json()
    assert body["token_saved"] is True
    assert body["sid_saved"] is False
    # The raw exception text stays in the server log, never in the response.
    assert "disk full" not in body["error"]
    assert body["error"].startswith("config write failed")
    # The token really did land in the credential store despite the SID error.
    assert secret_store["twilio_auth_token"] == "freshtoken"


def test_outbound_route_hides_unexpected_exception_text(app, secret_store, monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("C:/internal/path secret-ish detail")

    monkeypatch.setattr("dodaios.telephony.outbound.place_call", boom)
    with TestClient(app) as client:
        r = client.post("/api/telephony/outbound", json={"to": "+4915112345678", "opening": "Hi"})
    assert r.status_code == 409
    assert "internal/path" not in r.json()["error"]
    assert r.json()["error"].startswith("outbound call failed")


def test_calls_endpoint_returns_ring_buffer(app, secret_store):
    from dodaios.telephony.status import CallRecord

    mgr: TelephonyManager = app.state.telephony_manager
    mgr.record_call(
        CallRecord(call_sid="CA1", from_number="+49", to_number="+1", status="completed", turns=2)
    )
    with TestClient(app) as client:
        r = client.get("/api/telephony/calls?limit=10")
    assert r.status_code == 200
    calls = r.json()["calls"]
    assert len(calls) == 1
    assert calls[0]["call_sid"] == "CA1"
    assert calls[0]["from"] == "+49"
    assert calls[0]["status"] == "completed"


def test_scripts_endpoint_lists_helpers(app, secret_store):
    with TestClient(app) as client:
        r = client.get("/api/telephony/scripts")
    assert r.status_code == 200
    scripts = r.json()["scripts"]
    names = {s["name"] for s in scripts}
    # M7: a cross-platform (cloudflared) tunnel command alongside the Windows one.
    assert "Public tunnel (portable)" in names
    assert "Public tunnel (Windows dev)" in names
    assert any("cloudflared tunnel --url" in s["command"] for s in scripts)
    assert "Provision number" in names
    for s in scripts:
        assert s["command"]
        assert s["description"]


def test_voice_webhook_rejects_when_disabled(app, secret_store, fake_cfg):
    fake_cfg.integrations.twilio.enabled = False
    with TestClient(app) as client:
        r = client.post("/api/telephony/voice", data={"CallSid": "CA1"})
    assert r.status_code == 200
    assert "text/xml" in r.headers["content-type"]
    assert "<Hangup" in r.text


def test_voice_webhook_returns_connect_stream_with_valid_signature(app, secret_store, fake_cfg):
    from twilio.request_validator import RequestValidator

    url = "https://jarvis.example.com/api/telephony/voice"
    params = {"CallSid": "CA42", "From": "+4915112345678", "To": "+4940"}
    sig = RequestValidator(secret_store["twilio_auth_token"]).compute_signature(url, params)
    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/voice",
            data=params,
            headers={"X-Twilio-Signature": sig},
        )
    assert r.status_code == 200
    assert "<Connect>" in r.text
    assert "<Stream" in r.text
    assert "wss://jarvis.example.com/api/telephony/media" in r.text
    # A per-call secret was minted and registered.
    pending = app.state.telephony_manager.peek_pending("CA42")
    assert pending is not None


def test_voice_webhook_refuses_aloud_when_no_realtime_voice_can_take_the_call(
    app, secret_store, monkeypatch
):
    monkeypatch.setattr(routes, "_phone_ready", lambda _cfg: False)
    app.state.telephony_skip_signature = True
    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/voice", data={"CallSid": "CA7", "From": "+4915112345678"}
        )
    assert r.status_code == 200
    assert "<Say>" in r.text and "<Hangup" in r.text
    assert "<Connect>" not in r.text
    assert app.state.telephony_manager.peek_pending("CA7") is None


def test_selftest_reports_a_ready_phone_voice(app, secret_store, fake_cfg):
    fake_cfg.brain.realtime = None
    with TestClient(app) as client:
        body = client.post("/api/telephony/selftest").json()
    assert body["ok"] is True
    assert body["error"] is None
    assert body["audio_bytes"] > 0


def test_selftest_names_the_missing_phone_voice(app, secret_store, monkeypatch):
    monkeypatch.setattr(routes, "_phone_ready", lambda _cfg: False)
    with TestClient(app) as client:
        body = client.post("/api/telephony/selftest").json()
    assert body["ok"] is False
    assert "API Keys > Live calls" in body["error"]


def test_voice_webhook_rejects_bad_signature(app, secret_store):
    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/voice",
            data={"CallSid": "CA1"},
            headers={"X-Twilio-Signature": "garbage"},
        )
    assert r.status_code == 403
    assert "<Hangup" in r.text


def test_voice_webhook_skips_signature_with_test_flag(app, secret_store):
    app.state.telephony_skip_signature = True
    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/voice", data={"CallSid": "CA1", "From": "+4915112345678"}
        )
    assert r.status_code == 200
    assert "<Connect>" in r.text


# ---------------------------------------------------------------------------
# Chunk C — outbound calling (POST /outbound + the /voice outbound branch)
# ---------------------------------------------------------------------------


def test_outbound_route_places_call(app, secret_store, fake_cfg, monkeypatch):
    captured: dict = {}

    def fake_place_call(**kwargs):
        captured.update(kwargs)
        return "CA_OUT_42"

    monkeypatch.setattr("dodaios.telephony.outbound.place_call", fake_place_call)
    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/outbound",
            json={"to": "+4915112345678", "opening": "Hallo Christoph."},
        )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["call_sid"] == "CA_OUT_42"
    # The route resolved config + secret and dialed a raw number.
    assert captured["to"] == "+4915112345678"
    assert captured["opening"] == "Hallo Christoph."
    assert captured["from_number"] == "+49301234567"
    assert captured["public_base_url"] == "https://jarvis.example.com"
    assert captured["account_sid"] == "AC0123456789abcdef0123456789abcdef"
    assert captured["auth_token"] == "supersecrettoken"


def test_outbound_route_rejects_non_e164(app, secret_store):
    with TestClient(app) as client:
        r = client.post("/api/telephony/outbound", json={"to": "0151 123"})
    assert r.status_code == 422
    assert "E.164" in r.json()["error"]


def test_outbound_route_409_when_disabled(app, secret_store, fake_cfg):
    fake_cfg.integrations.twilio.enabled = False
    with TestClient(app) as client:
        r = client.post("/api/telephony/outbound", json={"to": "+4915112345678"})
    assert r.status_code == 409
    assert "error" in r.json()


def test_outbound_route_409_when_no_token(app, monkeypatch):
    monkeypatch.setattr(routes, "get_secret", lambda *a, **k: None)
    with TestClient(app) as client:
        r = client.post("/api/telephony/outbound", json={"to": "+4915112345678"})
    assert r.status_code == 409


def test_outbound_route_graceful_when_twilio_missing(app, secret_store, monkeypatch):
    monkeypatch.setattr(routes, "is_available", lambda: False)
    with TestClient(app) as client:
        r = client.post("/api/telephony/outbound", json={"to": "+4915112345678"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False
    assert "twilio" in body["error"].lower()


def test_outbound_route_surfaces_provision_error(app, secret_store, monkeypatch):
    from dodaios.telephony.provisioning import TelephonyProvisionError

    def boom(**kwargs):
        raise TelephonyProvisionError("Number purchase failed: nope")

    monkeypatch.setattr("dodaios.telephony.outbound.place_call", boom)
    with TestClient(app) as client:
        r = client.post("/api/telephony/outbound", json={"to": "+4915112345678", "opening": "Hi"})
    assert r.status_code == 409
    assert r.json()["ok"] is False
    assert "nope" in r.json()["error"]


def test_voice_webhook_outbound_branch_returns_opening(app, secret_store, fake_cfg):
    from twilio.request_validator import RequestValidator

    query = "opening=Servus"
    url = f"https://jarvis.example.com/api/telephony/voice?{query}"
    params = {
        "CallSid": "CAOUT9",
        "From": "+49301234567",
        "To": "+4915112345678",
        "Direction": "outbound-api",
    }
    sig = RequestValidator(secret_store["twilio_auth_token"]).compute_signature(url, params)
    with TestClient(app) as client:
        r = client.post(
            f"/api/telephony/voice?{query}",
            data=params,
            headers={"X-Twilio-Signature": sig},
        )
    assert r.status_code == 200
    assert "<Connect>" in r.text
    assert 'name="direction" value="outbound"' in r.text
    assert "Servus" in r.text
    assert "wss://jarvis.example.com/api/telephony/media" in r.text
    # A per-call secret was minted and registered for the outbound call too.
    assert app.state.telephony_manager.peek_pending("CAOUT9") is not None


@pytest.mark.parametrize(
    ("signed_query", "request_query"),
    [
        # Exact plus-encoded query (urlencode default)
        (
            urlencode({"opening": "Hello, it's a test call. Can you hear me clearly now?"}),
            urlencode({"opening": "Hello, it's a test call. Can you hear me clearly now?"}),
        ),
        # Signed with plus-encoding, forwarded with RFC 3986 %20 percent-encoding
        (
            urlencode({"opening": "Hello, it's a test call. Can you hear me clearly now?"}),
            urlencode(
                {"opening": "Hello, it's a test call. Can you hear me clearly now?"},
                quote_via=quote,
                safe="",
            ),
        ),
        # Signed with %20 percent-encoding, forwarded with plus-encoding
        (
            urlencode(
                {"opening": "Hello, it's a test call. Can you hear me clearly now?"},
                quote_via=quote,
                safe="",
            ),
            urlencode({"opening": "Hello, it's a test call. Can you hear me clearly now?"}),
        ),
        # Signed with unencoded RFC 3986 sub-delims (, ' ?), forwarded with plus-encoding
        (
            "opening=Hello,%20it's%20a%20test%20call.%20Can%20you%20hear%20me%20clearly%20now?",
            urlencode({"opening": "Hello, it's a test call. Can you hear me clearly now?"}),
        ),
        # Signed with plus-encoding, forwarded with unencoded sub-delims
        (
            urlencode({"opening": "Hello, it's a test call. Can you hear me clearly now?"}),
            "opening=Hello,%20it's%20a%20test%20call.%20Can%20you%20hear%20me%20clearly%20now%3F",
        ),
        # Signed with lowercase hex percent-escapes, forwarded with uppercase hex
        (
            "opening=Hello%2c%20it%27s%20a%20test%20call.%20Can%20you%20hear%20me%20clearly%20now%3f",
            urlencode(
                {"opening": "Hello, it's a test call. Can you hear me clearly now?"},
                quote_via=quote,
                safe="",
            ),
        ),
    ],
)
def test_voice_webhook_outbound_accepts_opening_with_spaces_and_punctuation(
    app,
    secret_store,
    fake_cfg,
    signed_query: str,
    request_query: str,
):
    from twilio.request_validator import RequestValidator

    opening = "Hello, it's a test call. Can you hear me clearly now?"
    signed_url = f"https://jarvis.example.com/api/telephony/voice?{signed_query}"
    params = {
        "CallSid": "CAOUT_PUNCT",
        "From": "+49301234567",
        "To": "+4915112345678",
        "Direction": "outbound-api",
    }
    sig = RequestValidator(secret_store["twilio_auth_token"]).compute_signature(signed_url, params)
    with TestClient(app) as client:
        r = client.post(
            f"/api/telephony/voice?{request_query}",
            data=params,
            headers={"X-Twilio-Signature": sig},
        )
    assert r.status_code == 200
    root = ET.fromstring(r.text)
    twiml_params = {p.get("name"): p.get("value") for p in root.iter("Parameter")}
    assert twiml_params["direction"] == "outbound"
    assert twiml_params["opening"] == opening
    assert app.state.telephony_manager.peek_pending("CAOUT_PUNCT") is not None


def test_voice_webhook_rejects_replayed_queryless_signature_with_opening(
    app,
    secret_store,
    fake_cfg,
):
    from twilio.request_validator import RequestValidator

    base_url = "https://jarvis.example.com/api/telephony/voice"
    params = {
        "CallSid": "CAOUT_REPLAY",
        "From": "+49301234567",
        "To": "+4915112345678",
        "Direction": "inbound",
    }
    sig = RequestValidator(secret_store["twilio_auth_token"]).compute_signature(base_url, params)
    query = urlencode({"opening": "Hello, this is a test call."})
    with TestClient(app) as client:
        r = client.post(
            f"/api/telephony/voice?{query}",
            data=params,
            headers={"X-Twilio-Signature": sig},
        )
    assert r.status_code == 403


def test_voice_webhook_rejects_tampered_opening_and_plus_confusion(
    app,
    secret_store,
    fake_cfg,
):
    from twilio.request_validator import RequestValidator

    params = {
        "CallSid": "CAOUT_TAMPER",
        "From": "+49301234567",
        "To": "+4915112345678",
        "Direction": "outbound-api",
    }
    token = secret_store["twilio_auth_token"]
    # Signature for literal "1+1" (%2B) must NOT validate "1 1" (+).
    sig_plus = RequestValidator(token).compute_signature(
        "https://jarvis.example.com/api/telephony/voice?opening=1%2B1",
        params,
    )
    # Signature for "Hello" must NOT validate a different opening.
    sig_hello = RequestValidator(token).compute_signature(
        "https://jarvis.example.com/api/telephony/voice?opening=Hello",
        params,
    )
    with TestClient(app) as client:
        r_plus = client.post(
            "/api/telephony/voice?opening=1+1",
            data=params,
            headers={"X-Twilio-Signature": sig_plus},
        )
        r_tamper = client.post(
            "/api/telephony/voice?opening=Hello+test+caller",
            data=params,
            headers={"X-Twilio-Signature": sig_hello},
        )
    assert r_plus.status_code == 403
    assert r_tamper.status_code == 403


def test_place_call_url_round_trips_through_voice_webhook(
    app,
    secret_store,
    fake_cfg,
    monkeypatch,
):
    from types import SimpleNamespace
    from urllib.parse import urlsplit

    import twilio.rest
    from twilio.request_validator import RequestValidator

    from dodaios.telephony.outbound import place_call

    created_urls: list[str] = []

    class _Calls:
        def create(self, **kwargs):  # noqa: ANN003, ANN201
            created_urls.append(kwargs["url"])
            return SimpleNamespace(sid="CA_ROUNDTRIP")

    class _Client:
        def __init__(self, account_sid: str, auth_token: str) -> None:
            self.calls = _Calls()

    monkeypatch.setattr(twilio.rest, "Client", _Client)
    opening = "Hello, it's a test call. Can you hear me clearly now?"
    place_call(
        to="+4915112345678",
        opening=opening,
        account_sid=fake_cfg.integrations.twilio.account_sid,
        auth_token=secret_store["twilio_auth_token"],
        from_number=fake_cfg.integrations.twilio.phone_number,
        public_base_url=fake_cfg.integrations.twilio.public_base_url,
    )
    webhook_url = created_urls[0]
    params = {
        "CallSid": "CA_ROUNDTRIP",
        "From": "+49301234567",
        "To": "+4915112345678",
        "Direction": "outbound-api",
    }
    sig = RequestValidator(secret_store["twilio_auth_token"]).compute_signature(
        webhook_url,
        params,
    )
    split = urlsplit(webhook_url)
    with TestClient(app) as client:
        r = client.post(
            f"{split.path}?{split.query}",
            data=params,
            headers={"X-Twilio-Signature": sig},
        )
    assert r.status_code == 200
    root = ET.fromstring(r.text)
    twiml_params = {p.get("name"): p.get("value") for p in root.iter("Parameter")}
    assert twiml_params["opening"] == opening


def _real_twilio_outbound_payload(
    call_sid: str = "CA51b2a925777f6b747da0265545c122bc",
) -> dict[str, str]:
    """Representative form payload sent by Twilio on outbound voice webhooks."""
    return {
        "AccountSid": "AC0123456789abcdef0123456789abcdef",
        "ApiVersion": "2010-04-01",
        "CallSid": call_sid,
        "CallStatus": "in-progress",
        "Called": "+4915112345678",
        "CalledCity": "",
        "CalledCountry": "DE",
        "CalledState": "",
        "CalledZip": "",
        "Caller": "+49301234567",
        "CallerCity": "BERLIN",
        "CallerCountry": "DE",
        "CallerState": "BE",
        "CallerZip": "10115",
        "Direction": "outbound-api",
        "From": "+49301234567",
        "FromCity": "BERLIN",
        "FromCountry": "DE",
        "FromState": "BE",
        "FromZip": "10115",
        "To": "+4915112345678",
        "ToCity": "",
        "ToCountry": "DE",
        "ToState": "",
        "ToZip": "",
    }


def test_voice_webhook_accepts_real_twilio_outbound_form_payload_without_opening(
    app,
    secret_store,
    fake_cfg,
):
    from twilio.request_validator import RequestValidator

    url = "https://jarvis.example.com/api/telephony/voice"
    params = _real_twilio_outbound_payload("CA51b2a925777f6b747da0265545c122bc")
    sig = RequestValidator(secret_store["twilio_auth_token"]).compute_signature(url, params)
    body = urlencode(params)
    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/voice",
            content=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "X-Twilio-Signature": sig,
                "X-Forwarded-Host": "jarvis.example.com",
                "X-Forwarded-Proto": "https",
            },
        )
    assert r.status_code == 200
    root = ET.fromstring(r.text)
    twiml_params = {p.get("name"): p.get("value") for p in root.iter("Parameter")}
    assert twiml_params["direction"] == "outbound"
    assert twiml_params.get("opening", "") == ""
    assert (
        app.state.telephony_manager.peek_pending("CA51b2a925777f6b747da0265545c122bc") is not None
    )


@pytest.mark.parametrize("use_pct_encoding", [True, False])
def test_voice_webhook_accepts_real_twilio_outbound_form_payload_with_opening(
    app,
    secret_store,
    fake_cfg,
    use_pct_encoding: bool,
):
    from twilio.request_validator import RequestValidator

    opening = "Hello, it's a test call. Can you hear me clearly now?"
    signed_query = (
        urlencode({"opening": opening}, quote_via=quote, safe="")
        if use_pct_encoding
        else urlencode({"opening": opening})
    )
    request_query = urlencode({"opening": opening}, quote_via=quote, safe="")
    url = f"https://jarvis.example.com/api/telephony/voice?{signed_query}"
    params = _real_twilio_outbound_payload("CA3c21d6bd9418a5abd0ddbedcaca52359")
    sig = RequestValidator(secret_store["twilio_auth_token"]).compute_signature(url, params)
    with TestClient(app) as client:
        r = client.post(
            f"/api/telephony/voice?{request_query}",
            content=urlencode(params),
            headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "X-Twilio-Signature": sig,
            },
        )
    assert r.status_code == 200
    root = ET.fromstring(r.text)
    twiml_params = {p.get("name"): p.get("value") for p in root.iter("Parameter")}
    assert twiml_params["direction"] == "outbound"
    assert twiml_params["opening"] == opening


def test_voice_webhook_accepts_multi_valued_form_and_mixed_case_public_base_url(
    app,
    secret_store,
    fake_cfg,
):
    from twilio.request_validator import RequestValidator

    class _MultiDict(dict):
        def __init__(self, items):
            super().__init__()
            self._lists = {}
            for k, v in items:
                self._lists.setdefault(k, []).append(v)
                self[k] = v

        def getlist(self, k):
            return self._lists[k]

    fake_cfg.integrations.twilio.public_base_url = "  https://Jarvis.Example.COM/  "
    pairs = [
        ("CallSid", "CAMULTI"),
        ("From", "+4915112345678"),
        ("To", "+49301234567"),
        ("Tag", "alpha"),
        ("Tag", "beta"),
    ]
    sig = RequestValidator(secret_store["twilio_auth_token"]).compute_signature(
        "https://jarvis.example.com/api/telephony/voice",
        _MultiDict(pairs),
    )
    with TestClient(app) as client:
        r = client.post(
            "/api/telephony/voice",
            content=urlencode(pairs),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Twilio-Signature": sig,
            },
        )
    assert r.status_code == 200


def test_voice_webhook_rejection_logs_safe_non_secret_diagnostics(
    app,
    secret_store,
    caplog,
):
    import logging

    bad_sig = "bad-sig"
    raw_query = "opening=ConfidentialCallerGreeting"
    with caplog.at_level(logging.WARNING, logger="dodaios.telephony.routes"):
        with TestClient(app) as client:
            r = client.post(
                f"/api/telephony/voice?{raw_query}",
                data={"CallSid": "CA_BAD", "From": "+4930", "To": "+4940"},
                headers={
                    "X-Twilio-Signature": bad_sig,
                    "X-Forwarded-Host": "proxy.example.com",
                    "X-Forwarded-Proto": "https",
                },
            )
    assert r.status_code == 403
    assert "<Hangup" in r.text
    messages = [rec.getMessage() for rec in caplog.records if "rejected /voice" in rec.getMessage()]
    assert len(messages) == 1
    msg = messages[0]
    assert "path='/api/telephony/voice'" in msg
    assert "public_scheme='https'" in msg
    assert "public_host='jarvis.example.com'" in msg
    assert "query_keys=['opening']" in msg
    assert "query_param_count=1" in msg
    assert "sig_present=True" in msg
    assert f"sig_len={len(bad_sig)}" in msg
    assert "param_keys=['CallSid', 'From', 'To']" in msg
    assert "auth_token_set=True" in msg
    assert "xf_host='proxy.example.com'" in msg
    assert "xf_proto='https'" in msg
    # Raw query values, raw query string, secrets, and signature values must never appear in logs.
    assert "ConfidentialCallerGreeting" not in msg
    assert raw_query not in msg
    assert secret_store["twilio_auth_token"] not in msg
    assert bad_sig not in msg


class _RecordingBus:
    """Records every published event. ``publish`` is async, mirroring
    dodaios.core.bus.EventBus — a bare un-awaited call would silently drop
    the event."""

    def __init__(self) -> None:
        self.events: list[object] = []

    async def publish(self, event: object) -> None:
        self.events.append(event)


async def test_publish_start_delivers_event_via_async_bus() -> None:
    import asyncio

    from dodaios.telephony.events import TelephonyCallStarted

    bus = _RecordingBus()
    routes._publish_start(bus, "CA1", "+491", "+492", "MZ1")

    pending = list(routes._PENDING_PUBLISH_TASKS)
    if pending:
        await asyncio.gather(*pending)

    assert len(bus.events) == 1
    event = bus.events[0]
    assert isinstance(event, TelephonyCallStarted)
    assert event.call_sid == "CA1"
    assert event.stream_sid == "MZ1"
