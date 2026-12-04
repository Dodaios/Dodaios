#!/usr/bin/env python3
"""CI privacy gate — Wave 2, layer 3 (the non-bypassable backstop).

The local pre-push hook (layer 1) can be bypassed with `git push --no-verify`;
this CI job cannot. It re-runs the SAME secret / forbidden-file detection over
the changed files of a PR (reusing scripts/ci/privacy_pre_push.py as the single
source of truth) and — when the private-email digest block-set is provided via
the PRIVACY_PRIVATE_EMAIL_HASHES env var (comma-separated salted SHA-256
digests: ``<salt>:<sha256_hex>`` or ``sha256:<salt>:<sha256_hex>``) — also
re-checks commit identity without exposing plaintext email addresses in public
CI configuration.

To generate an entry for ``PRIVACY_PRIVATE_EMAIL_HASHES``::

    python -c 'import hashlib, secrets; s = secrets.token_hex(8); \
    print(f"{s}:{hashlib.sha256((s + \":you@example.invalid\").encode()).hexdigest()}")'

It deliberately does NOT scan for the maintainer's real name / PII: that is the
ship skill's job on the way to the PUBLIC repo, and a name scan would
false-positive on the PRIVATE repo (where the real name legitimately lives).
The public-repo PII backstop is a separate, ship-time concern.

Secret VALUES and matched emails are never echoed to the CI log (only pattern +
path or commit SHA + role), so the gate cannot itself leak credentials or PII
into a public build log.

Usage:
    python scripts/ci/privacy_scan_ci.py --base <ref> [--head <ref>]
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import re
import sys
from pathlib import Path

# privacy_pre_push lives in the same directory; import it as the single source
# of truth for the detection logic (secret patterns, forbidden basenames,
# allowlist, diff reader, offender parser).
sys.path.insert(0, str(Path(__file__).resolve().parent))
import privacy_pre_push as gate  # noqa: E402

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def hash_email(email: str, salt: str = "") -> str:
    """Return the lowercased SHA-256 hex digest for ``email`` (salted if ``salt`` is given)."""
    normalized = email.strip().lower()
    payload = f"{salt}:{normalized}" if salt else normalized
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def parse_email_hashes(raw: str, default_salt: str = "") -> list[tuple[str, str]]:
    """Parse comma-separated SHA-256 email digest entries into ``(salt, digest)`` pairs.

    Accepted entry forms:
    - ``<salt>:<64-hex>`` (self-contained salted SHA-256, recommended for CI)
    - ``sha256:<salt>:<64-hex>`` (explicit algorithm prefix)
    - ``<64-hex>`` or ``sha256:<64-hex>`` (uses ``default_salt`` if set, else unsalted)
    """
    entries: list[tuple[str, str]] = []
    for token in raw.split(","):
        item = token.strip()
        if not item:
            continue
        if item.lower().startswith("sha256:"):
            item = item[7:]
        if ":" in item:
            salt, digest = item.split(":", 1)
            salt = salt.strip()
            digest = digest.strip().lower()
        else:
            salt = default_salt
            digest = item.lower()
        if not _HEX64_RE.fullmatch(digest):
            raise ValueError("Invalid SHA-256 digest in PRIVACY_PRIVATE_EMAIL_HASHES")
        entries.append((salt, digest))
    return entries


def _email_hashes_from_env() -> list[tuple[str, str]]:
    """Salted SHA-256 private-email digests from ``PRIVACY_PRIVATE_EMAIL_HASHES``."""
    raw = os.environ.get("PRIVACY_PRIVATE_EMAIL_HASHES", "")
    default_salt = os.environ.get("PRIVACY_PRIVATE_EMAIL_SALT", "").strip()
    return parse_email_hashes(raw, default_salt=default_salt)


def _private_emails_from_env() -> set[str]:
    """Legacy local-only plaintext block-set from ``PRIVACY_PRIVATE_EMAILS``.

    CI workflows must pass ``PRIVACY_PRIVATE_EMAIL_HASHES`` instead; this env
    var is retained only for backwards compatibility with local invocations.
    """
    raw = os.environ.get("PRIVACY_PRIVATE_EMAILS", "")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def _matches_hashed_email(email: str, hash_entries: list[tuple[str, str]]) -> bool:
    """Return True iff ``email`` matches any ``(salt, digest)`` entry."""
    normalized = email.strip().lower()
    if not normalized:
        return False
    for salt, expected in hash_entries:
        if hmac.compare_digest(hash_email(normalized, salt), expected):
            return True
    return False


def offenders_from_log_hashed(
    log_text: str, hash_entries: list[tuple[str, str]]
) -> list[dict[str, str]]:
    """Find commits whose author or committer email matches a hashed digest."""
    if not hash_entries:
        return []
    offenders: list[dict[str, str]] = []
    for line in log_text.splitlines():
        line = line.strip("\r")
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        sha, author_email, committer_email = parts[0], parts[1], parts[2]
        if _matches_hashed_email(author_email, hash_entries):
            offenders.append({"sha": sha, "role": "author"})
        if _matches_hashed_email(committer_email, hash_entries):
            offenders.append({"sha": sha, "role": "committer"})
    return offenders


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="CI privacy gate")
    parser.add_argument("--base", required=True, help="diff base ref/sha")
    parser.add_argument("--head", default="HEAD", help="diff head ref/sha")
    args = parser.parse_args(argv[1:])

    blocked = False

    # (1) Secret / forbidden-file scan over the changed files (fail closed). --
    compiled, forbidden, allowlist = gate.load_secret_scanner(gate._repo_root())
    if compiled is None:
        print(
            "privacy-ci: ERROR secret scanner unavailable; failing closed.",
            file=sys.stderr,
        )
        return 1

    try:
        files = gate.pushed_text_files(args.base, args.head)
    except Exception as exc:
        print(
            f"privacy-ci: ERROR could not diff {args.base}..{args.head} ({exc!r}).",
            file=sys.stderr,
        )
        return 1
    for rel, text in files:
        if gate.forbidden_pushed_file(rel, text, forbidden):
            blocked = True
            print(f"PRIVACY-CI BLOCK: forbidden secret file: {rel}", file=sys.stderr)
        for finding in gate.scan_text_for_secrets(rel, text, compiled, allowlist):
            blocked = True
            # Never echo the secret value into the (potentially public) log;
            # resolve rule name from static compiled definitions + untainted rel.
            matched_pattern = finding["pattern"]
            rule_name = next((name for name, _ in compiled if name == matched_pattern), "rule")
            print(
                f"PRIVACY-CI BLOCK: secret ({rule_name}) in {rel}",
                file=sys.stderr,
            )

    # (2) Commit-identity scan (hashed digests preferred; local plaintext compat).
    try:
        email_hashes = _email_hashes_from_env()
    except ValueError as exc:
        print(f"privacy-ci: ERROR {exc}.", file=sys.stderr)
        return 1
    private_emails = _private_emails_from_env()

    if email_hashes or private_emails:
        try:
            log = gate._git("log", "--format=%H%x09%ae%x09%ce", f"{args.base}..{args.head}")
        except Exception as exc:
            print(
                f"privacy-ci: ERROR could not read git log ({exc!r}).",
                file=sys.stderr,
            )
            return 1
        seen: set[tuple[str, str]] = set()
        for off in [
            *offenders_from_log_hashed(log, email_hashes),
            *gate.offenders_from_log(log, private_emails),
        ]:
            key = (off["sha"], off["role"])
            if key in seen:
                continue
            seen.add(key)
            blocked = True
            print(
                f"PRIVACY-CI BLOCK: private maintainer email on {off['sha'][:12]} ({off['role']})",
                file=sys.stderr,
            )
    else:
        print(
            "privacy-ci: note PRIVACY_PRIVATE_EMAIL_HASHES not set; identity check "
            "skipped (set salted SHA-256 digests as a repo variable to enable).",
            file=sys.stderr,
        )

    if blocked:
        print(
            "\nPRIVACY-CI FAILED: remove the findings above before merging.",
            file=sys.stderr,
        )
        return 1
    print("privacy-ci: OK — no secrets / forbidden files / private-email commits in the diff.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
