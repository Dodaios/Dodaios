"""Credential file names excluded when sharing workspace material with another process."""

from __future__ import annotations

import fnmatch
import re

#: File names that hold credentials. Matched on the base name, case-insensitive.
#: A change of one of these is kept out of a thread's change list too, here and
#: on a connected computer.
LOCAL_SECRET_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.tfvars",
    "*credentials*.json",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".netrc",
    ".pypirc",
    ".npmrc",
    "login data",
    "cookies",
)
#: What stays here when a folder is shared with another process or computer, together with
#: ``_SECRET_DATA`` and the folders below.
SECRET_PATTERNS = (
    *LOCAL_SECRET_PATTERNS,
    ".env[-_]*",
    ".envrc",
    ".envrc.*",
    ".dev.vars",
    ".dev.vars.*",
    "*.env",
    "*.env.local",
    "_netrc",
    ".dockercfg",
    ".boto",
    ".databrickscfg",
    ".git-credentials",
    ".htpasswd",
    ".my.cnf",
    ".mylogin.cnf",
    ".pgpass",
    ".s3cfg",
    ".secrets",
    ".terraformrc",
    "kaggle.json",
    "local.settings.json",
    ".vault-token",
    ".*vault[-_]pass*",
    ".password",
    ".*_history",
    "credentials",
    "kubeconfig",
    "*[-_.]kubeconfig",
    ".token",
    ".*[-_]token",
    "rclone.conf",
    "vault.y*ml",
    "*.tfstate",
    "*.jks",
    "*.kdbx",
    "*.keystore",
    "*.p8",
    "*.ppk",
    ".control_api_key*",
    "vapid.json",
    "pty_host*.json",
    "turn_host*.json",
)
#: A data file whose name ends in what it holds, and maybe for which stage:
#: ``db-password.txt``, ``serviceAccountKey.json``, ``secrets.prod.yaml``.
#: Source code does not count: ``password_reset.py`` holds no password.
_SECRET_DATA = re.compile(
    r"(?:(?:secrets?|credentials?|creds|passwd|kubeconfig"
    r"|(?:access|account|api|deploy|private|root|service|ssh)[-_]?keys?"
    # Alone it is a design system's word: tokens.json, color-tokens.yaml.
    r"|(?:access|api|auth|bearer|bot|github|gitlab|refresh)[-_]?tokens?"
    r"|(?:gcp|gcloud|google|firebase|(?<![a-z])sa)[-_]?key(?:file)?|keyfile"
    # As YAML it is a chart's manifest.
    r"|service[-_]?account[\w-]*(?=.*\.json$)|client[-_]?secret[\w.-]*|adminsdk[\w-]*)"
    r"(?:[._-](?:dev|stag|prod|test|qa|local|live|env)\w*)?"
    r"\.(?:cfg|conf|csv|ini|json|properties|toml|txt|xml|ya?ml)"
    r"|(?:passwords?|vault[-_]pass)\.(?:csv|ini|txt|ya?ml)"
    r"|(?:^|[-_.])token\.txt"
    # Not every key opens something: answer_key.txt, public_key.txt.
    r"|(?:anthropic|auth|aws|azure|cohere|deepgram|deepseek|elevenlabs|encryption|gemini|github"
    r"|groq|master|mistral|openai|openrouter|secret|signing|stripe|xai)[-_]key\.txt)$"
)
#: Folders whose data files only speak of secrets: the words of an interface, one file per
#: page (``locales/de/secrets.json``), the manifests of a chart and the shape of a type.
_ONLY_WORDS = frozenset(
    "crds i18n lang locale locales messages schemas templates translations".split()
)
#: Made-up values for a test. What is no key file or ``.env`` counts as ordinary there.
_FIXTURES = frozenset({"__fixtures__", "fixtures", "testdata", "testfixtures"})
#: Folders that hold nothing but credentials and the settings that go with them.
SECRET_DIRS = (
    ".aws",
    ".azure",
    ".config/gcloud",
    ".config/gh",
    ".env",
    ".gnupg",
    ".kube",
    ".password-store",
    ".secrets",
    ".ssh",
)
#: Files that show a secret's shape or say where it is kept, a file Rails encrypts to be
#: committed, and the key every Android project has for its debug builds.
SECRET_TEMPLATES = re.compile(
    r"\.(?:env|envrc|dev\.vars)[._-](?:example|sample|template|dist)"
    r"|(?:example|sample|template|defaults?)\.env"
    r"|[\w.-]*(?:external|sealed)[-_]?secrets?\.ya?ml|[\w-]+\.yml\.enc|debug\.keystore"
)
#: A kept copy holds what the file held: ``server.key.bak``, ``server.key.1``, ``.netrc~``,
#: ``credentials.json.unreadable-1767225600`` (``core/credential_file.py``).
_KEPT_COPY = re.compile(r"(?:\.(?:bak|backup|old|orig|save|enc|unreadable-\d+|\d+)|~)+$")
#: The plugin that mounts Dodaios for Antigravity: it holds the control key while
#: a turn runs, and app versions before the cleanup left it in the folder.
_CONTROL_KEY_FILE = "/.agents/plugins/jarvis-hands/mcp_config.json"


def is_secret_name(path: str, patterns: tuple[str, ...] = SECRET_PATTERNS) -> bool:
    """True for a file whose name, or a folder it lies in, says it holds credentials.

    A path that ends in ``/`` names a folder, which is judged by the folder names alone.
    """
    shared = patterns is SECRET_PATTERNS
    path = path.replace("\\", "/").casefold()
    if f"/{path}".endswith(_CONTROL_KEY_FILE):
        return True
    *folders, name = path.split("/")
    where = f"/{'/'.join(folders)}/"
    if shared and any(f"/{folder}/" in where for folder in SECRET_DIRS):
        return True
    if SECRET_TEMPLATES.fullmatch(name):
        return False
    if shared and not _FIXTURES.isdisjoint(folders):
        patterns, shared = LOCAL_SECRET_PATTERNS, False
    name = _KEPT_COPY.sub("", name) or name
    if any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns):
        return True
    if not shared:
        return False
    # A login at the top or in a tool's own folder. A model has a tokens.txt too.
    if name in ("auth.json", "token.json", "tokens.txt"):
        return all(folder.startswith(".") for folder in folders)
    if name == "config.json":
        return where.endswith("/.docker/")
    return bool(_SECRET_DATA.search(name)) and _ONLY_WORDS.isdisjoint(folders)
