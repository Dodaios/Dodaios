"""Signature validation + per-call secret + URL helper tests."""

from __future__ import annotations

from urllib.parse import quote, urlencode

from twilio.request_validator import RequestValidator

from dodaios.telephony.security import (
    constant_time_equals,
    generate_call_secret,
    public_url_for,
    public_wss_url,
    signature_algorithm_from_header,
    validate_twilio_signature,
)


def test_generate_call_secret_is_unique_and_urlsafe():
    a = generate_call_secret()
    b = generate_call_secret()
    assert a != b
    assert all(c.isalnum() or c in "-_" for c in a)
    assert len(a) >= 24


def test_constant_time_equals():
    assert constant_time_equals("abc", "abc")
    assert not constant_time_equals("abc", "abd")
    assert not constant_time_equals("abc", "")
    assert constant_time_equals("", "")


def test_validate_signature_accepts_real_signature():
    token = "abcdef1234567890"
    url = "https://jarvis.example.com/api/telephony/voice"
    params = {"CallSid": "CA1", "From": "+4930", "To": "+4940"}
    sig = RequestValidator(token).compute_signature(url, params)
    assert validate_twilio_signature(auth_token=token, signature=sig, url=url, params=params)


def test_validate_signature_rejects_tampered_params():
    token = "abcdef1234567890"
    url = "https://jarvis.example.com/api/telephony/voice"
    params = {"CallSid": "CA1", "From": "+4930"}
    sig = RequestValidator(token).compute_signature(url, params)
    tampered = {"CallSid": "CA1", "From": "+666"}
    assert not validate_twilio_signature(auth_token=token, signature=sig, url=url, params=tampered)


def test_validate_signature_rejects_missing_inputs():
    assert not validate_twilio_signature(auth_token=None, signature="x", url="https://x", params={})
    assert not validate_twilio_signature(auth_token="t", signature=None, url="https://x", params={})
    assert not validate_twilio_signature(auth_token="t", signature="x", url="", params={})


def test_public_url_for_normalises_slashes():
    assert (
        public_url_for("https://x.com/", "api/telephony/voice")
        == "https://x.com/api/telephony/voice"
    )
    assert (
        public_url_for("https://x.com", "/api/telephony/voice")
        == "https://x.com/api/telephony/voice"
    )


def test_public_wss_url_swaps_scheme():
    assert (
        public_wss_url("https://x.com", "/api/telephony/media") == "wss://x.com/api/telephony/media"
    )
    assert (
        public_wss_url("http://localhost:8765", "/api/telephony/media")
        == "ws://localhost:8765/api/telephony/media"
    )


def test_validate_signature_accepts_query_encoding_equivalents():
    token = "abcdef1234567890"
    base = "https://jarvis.example.com/api/telephony/voice"
    opening = "Hey vedant sir, it's Omen. Can you hear me clearly now?"
    params = {"CallSid": "CA1", "From": "+4930", "To": "+4940"}

    plus_url = f"{base}?{urlencode({'opening': opening})}"
    pct_url = f"{base}?{urlencode({'opening': opening}, quote_via=quote, safe='')}"
    subdelim_url = (
        f"{base}?opening=Hey%20vedant%20sir,%20it's%20Omen.%20Can%20you%20hear%20me%20clearly%20now?"
    )

    sig_plus = RequestValidator(token).compute_signature(plus_url, params)
    sig_pct = RequestValidator(token).compute_signature(pct_url, params)
    sig_sub = RequestValidator(token).compute_signature(subdelim_url, params)

    assert validate_twilio_signature(
        auth_token=token, signature=sig_plus, url=pct_url, params=params
    )
    assert validate_twilio_signature(
        auth_token=token, signature=sig_pct, url=plus_url, params=params
    )
    assert validate_twilio_signature(
        auth_token=token, signature=sig_sub, url=plus_url, params=params
    )


def test_validate_signature_preserves_security_invariants_with_query():
    token = "abcdef1234567890"
    base = "https://jarvis.example.com/api/telephony/voice"
    params = {"CallSid": "CA1", "From": "+4930"}

    # Queryless signature must not validate a request with a query string.
    sig_no_query = RequestValidator(token).compute_signature(base, params)
    assert not validate_twilio_signature(
        auth_token=token,
        signature=sig_no_query,
        url=f"{base}?opening=Hello",
        params=params,
    )

    # %2B (literal '+') must not match '+' (space), and vice versa.
    sig_literal_plus = RequestValidator(token).compute_signature(f"{base}?opening=1%2B1", params)
    assert not validate_twilio_signature(
        auth_token=token,
        signature=sig_literal_plus,
        url=f"{base}?opening=1+1",
        params=params,
    )

    # Duplicate keys must preserve order and multiplicity.
    sig_dup = RequestValidator(token).compute_signature(
        f"{base}?opening=safe&opening=evil",
        params,
    )
    assert not validate_twilio_signature(
        auth_token=token,
        signature=sig_dup,
        url=f"{base}?opening=safe",
        params=params,
    )
    assert not validate_twilio_signature(
        auth_token=token,
        signature=sig_dup,
        url=f"{base}?opening=evil&opening=safe",
        params=params,
    )

    # Malformed percent-escapes never match a different query.
    sig_bad = RequestValidator(token).compute_signature(f"{base}?opening=bad%25ZZ", params)
    assert not validate_twilio_signature(
        auth_token=token,
        signature=sig_bad,
        url=f"{base}?opening=bad%ZZ",
        params=params,
    )


def test_validate_signature_normalises_host_case_and_whitespace():
    token = "abcdef1234567890"
    params = {"CallSid": "CA1", "From": "+4930"}
    sig = RequestValidator(token).compute_signature(
        "https://jarvis.example.com/api/telephony/voice",
        params,
    )
    assert validate_twilio_signature(
        auth_token=token,
        signature=f"  {sig}  ",
        url="  https://Jarvis.Example.COM/api/telephony/voice  ",
        params=params,
    )


def test_validate_signature_preserves_multi_valued_form_params():
    class _MultiDict(dict):
        def __init__(self, items):
            super().__init__()
            self._items = items
            self._lists = {}
            for k, v in items:
                self._lists.setdefault(k, []).append(v)
                self[k] = v

        def getlist(self, k):
            return self._lists[k]

    token = "abcdef1234567890"
    url = "https://jarvis.example.com/api/telephony/voice"
    pairs = [("CallSid", "CA1"), ("Tag", "alpha"), ("Tag", "beta")]
    sig = RequestValidator(token).compute_signature(url, _MultiDict(pairs))

    assert validate_twilio_signature(auth_token=token, signature=sig, url=url, params=pairs)
    # Tampering one of the repeated values must fail.
    assert not validate_twilio_signature(
        auth_token=token,
        signature=sig,
        url=url,
        params=[("CallSid", "CA1"), ("Tag", "alpha"), ("Tag", "gamma")],
    )


def test_validate_signature_supports_algorithm_header_and_json_body_sha256():
    import hashlib

    token = "abcdef1234567890"
    assert signature_algorithm_from_header(None) is None
    assert (
        signature_algorithm_from_header("key=webhooks_sharedkey_1,algorithm=HMAC_SHA256")
        == "HMAC_SHA256"
    )

    body = '{"CallSid":"CA1"}'
    body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    url = f"https://jarvis.example.com/api/telephony/voice?bodySHA256={body_hash}"
    sig = RequestValidator(token).compute_signature(url, {}, algorithm="HMAC_SHA256")
    assert validate_twilio_signature(
        auth_token=token,
        signature=sig,
        url=url,
        params=body,
        algorithm="HMAC_SHA256",
    )
