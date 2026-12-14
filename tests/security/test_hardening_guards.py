"""Security hardening tests for Lote 8.3:

- RFC 5869 HKDF-SHA256 credential fingerprints & domain separation;
- Linear O(n) forward-only OSC scanner & anti-backtracking GGUF quant parsers (<50ms on 50k chars);
- Lexical symlink / Windows NTFS junction guard executed before Path.resolve().
"""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

import pytest

from dodaios.agent_chat.runner_cli import cloud_pty
from dodaios.agentic_ide import transcript
from dodaios.brain import hf_gguf, ollama_library
from dodaios.claude_auth_state import credential_fingerprint as claude_state_fp
from dodaios.claude_credentials import credential_fingerprint, hkdf_sha256
from dodaios.codex_auth_state import codex_auth_fingerprint
from dodaios.core.path_guards import (
    FILE_ATTRIBUTE_REPARSE_POINT,
    PathGuardError,
    reject_reparse_or_symlink_components,
)
from dodaios.core.terminal_sanitize import strip_osc_sequences
from dodaios.google_cli import pty_runner

# ---------------------------------------------------------------------------
# 8.3(a) HKDF-SHA256 Credential Fingerprints
# ---------------------------------------------------------------------------


def test_hkdf_sha256_matches_rfc5869_test_case_1() -> None:
    """Verify RFC 5869 Appendix A.1 test vector for HKDF-SHA256."""
    ikm = bytes.fromhex("0b" * 22)
    salt = bytes.fromhex("000102030405060708090a0b0c")
    info = bytes.fromhex("f0f1f2f3f4f5f6f7f8f9")
    expected = bytes.fromhex(
        "3cb25f25faacd57a90434f64d0362f2a"
        "2d2d0a90cf1a5a4c5db02d56ecc4c5bf"
        "34007208d5b887185865"
    )
    assert hkdf_sha256(ikm, salt=salt, info=info, length=42) == expected


def test_credential_fingerprint_domain_separation_and_not_bare_sha256() -> None:
    secret = "sk-ant-oat01-example-secret-token"  # noqa: S105
    bare_sha256 = hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16]

    fp_default = credential_fingerprint(secret)
    fp_ctx_a = credential_fingerprint(secret, context="domain-a")
    fp_ctx_b = credential_fingerprint(secret, context="domain-b")
    fp_salt_x = credential_fingerprint(secret, context="domain-a", salt=b"salt-x")
    fp_salt_y = credential_fingerprint(secret, context="domain-a", salt=b"salt-y")

    assert fp_default is not None and len(fp_default) == 16
    assert fp_default != bare_sha256
    assert fp_ctx_a != fp_ctx_b
    assert fp_salt_x != fp_salt_y
    assert fp_ctx_a == credential_fingerprint(secret, context="domain-a")
    assert credential_fingerprint(None) is None
    assert credential_fingerprint("") is None
    assert credential_fingerprint(b"") is None


def test_auth_state_fingerprints_are_domain_separated(tmp_path: Path) -> None:
    raw = "shared-credential-material"
    codex_file = tmp_path / "auth.json"
    codex_file.write_text(raw, encoding="utf-8")

    claude_fp = claude_state_fp(raw)
    codex_fp = codex_auth_fingerprint(codex_file)
    bare_sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    assert claude_fp is not None and codex_fp is not None
    assert claude_fp != codex_fp
    assert claude_fp != bare_sha
    assert codex_fp != bare_sha


# ---------------------------------------------------------------------------
# 8.3(b) Anti-ReDoS: Forward-only OSC Scanner & Linear GGUF Parsing
# ---------------------------------------------------------------------------


def test_strip_osc_sequences_handles_bel_st_and_interrupted() -> None:
    assert strip_osc_sequences("hello \x1b]0;Window Title\x07world") == "hello world"
    assert strip_osc_sequences("a\x1b]8;;https://example.com\x1b\\link\x1b]8;;\x1b\\b") == "alinkb"
    assert strip_osc_sequences("plain text without escapes") == "plain text without escapes"
    assert strip_osc_sequences("pre\x1b]unterminated") == "pre\x1b]unterminated"
    # Interrupted OSC before a real CSI keeps the CSI intact for downstream stripping.
    interrupted = "a\x1b]half\x1b[31mred\x1b[0m"
    assert strip_osc_sequences(interrupted) == interrupted
    assert transcript.strip_ansi(interrupted) == "ahalfred"
    assert cloud_pty.strip_terminal_noise("hi\x1b]0;t\x07!") == "hi!"
    assert pty_runner.strip_terminal_noise("hi\x1b]0;t\x1b\\!") == "hi!"


@pytest.mark.parametrize(
    "payload",
    [
        "\x1b]" + "A" * 50_000,
        "\x1b]x" * 20_000,
        "\x1b]\x1b" * 25_000,
        "\x1b]0;" + "t" * 50_000 + "\x07done",
        "\x1b]0;" + "t" * 50_000 + "\x1b\\done",
    ],
)
def test_strip_osc_sequences_adversarial_50k_is_linear(payload: str) -> None:
    start = time.perf_counter()
    result = strip_osc_sequences(payload)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    assert elapsed_ms < 50.0, f"OSC scanner took {elapsed_ms:.1f}ms"
    if payload.endswith("done"):
        assert result == "done"


def test_gguf_quant_parsers_adversarial_50k_are_linear() -> None:
    adversarial_inputs = [
        "Q4" + "_A" * 25_000 + ".gguf",
        "model-" + "q4_" * 16_000 + "!.gguf",
        "IQ2" + "_" * 50_000 + ".gguf",
        "-" + "q4_a" * 12_500 + "!",
    ]
    for raw in adversarial_inputs:
        start = time.perf_counter()
        _ = hf_gguf.parse_quant(raw)
        _ = hf_gguf.is_valid_quant_label(raw)
        _ = ollama_library._quantization(raw)  # noqa: SLF001
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        assert elapsed_ms < 50.0, f"GGUF quant parser took {elapsed_ms:.1f}ms on {raw[:32]!r}"


def test_gguf_quant_parsers_preserve_valid_labels() -> None:
    assert hf_gguf.parse_quant("Llama-3-8B-Q4_K_M.gguf") == "Q4_K_M"
    assert hf_gguf.parse_quant("model_iq2_xxs.gguf") == "IQ2_XXS"
    assert hf_gguf.parse_quant("model-BF16.gguf") == "BF16"
    assert hf_gguf.parse_quant("model-Q4_0_4_4.gguf") == "Q4_0_4_4"
    assert ollama_library._quantization("27b-q8_0") == "q8_0"  # noqa: SLF001
    assert ollama_library._quantization("8b-bf16") == "bf16"  # noqa: SLF001
    assert ollama_library._quantization("latest") == ""  # noqa: SLF001


# ---------------------------------------------------------------------------
# 8.3(c) Lexical Symlink / NTFS Junction Guard BEFORE Path.resolve()
# ---------------------------------------------------------------------------


def test_reject_reparse_or_symlink_allows_ordinary_nested_path(tmp_path: Path) -> None:
    target = tmp_path / "src" / "pkg" / "mod.py"
    target.parent.mkdir(parents=True)
    target.write_text("x = 1\n", encoding="utf-8")

    resolved = reject_reparse_or_symlink_components(tmp_path, "src/pkg/mod.py")
    assert resolved == target.resolve()


def test_reject_reparse_or_symlink_blocks_intermediate_junction_before_resolve(
    tmp_path: Path,
) -> None:
    nested = tmp_path / "sub" / "link_dir" / "secret.txt"
    nested.parent.mkdir(parents=True)
    nested.write_text("secret", encoding="utf-8")

    checked: list[Path] = []

    def fake_detector(candidate: Path) -> bool:
        checked.append(candidate)
        return candidate.name == "link_dir"

    with pytest.raises(PathGuardError) as exc:
        reject_reparse_or_symlink_components(
            tmp_path,
            "sub/link_dir/secret.txt",
            is_reparse_or_symlink=fake_detector,
        )
    assert exc.value.code == "symlink_or_junction"
    # Stopped lexically at link_dir without descending into secret.txt.
    assert [p.name for p in checked] == ["sub", "link_dir"]


def test_reject_reparse_or_symlink_blocks_final_component_reparse_attribute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file_path = tmp_path / "junction_leaf.txt"
    file_path.write_text("data", encoding="utf-8")

    class _FakeStat:
        st_mode = 0
        st_file_attributes = FILE_ATTRIBUTE_REPARSE_POINT

    real_lstat = os.lstat

    def fake_lstat(path: Path | str):
        if Path(path).name == "junction_leaf.txt":
            return _FakeStat()
        return real_lstat(path)

    monkeypatch.setattr(os, "lstat", fake_lstat)

    with pytest.raises(PathGuardError) as exc:
        reject_reparse_or_symlink_components(tmp_path, "junction_leaf.txt")
    assert exc.value.code == "symlink_or_junction"


def test_reject_reparse_or_symlink_rejects_traversal_and_absolute_paths(tmp_path: Path) -> None:
    for bad in ("../escape.txt", "a/../../escape.txt", "/etc/passwd", "C:\\Windows\\win.ini"):
        with pytest.raises(PathGuardError) as exc:
            reject_reparse_or_symlink_components(tmp_path, bad)
        assert exc.value.code == "traversal"


def test_reject_reparse_or_symlink_blocks_real_symlink_when_supported(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("top-secret", encoding="utf-8")

    root = tmp_path / "workspace"
    root.mkdir()
    link = root / "escape"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except OSError:
        pytest.skip("OS policy does not allow unprivileged symlink creation")

    with pytest.raises(PathGuardError) as exc:
        reject_reparse_or_symlink_components(root, "escape/secret.txt")
    assert exc.value.code == "symlink_or_junction"
