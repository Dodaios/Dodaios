"""Convert an Agent Plugins v1.0.0 manifest set into a catalog `PluginSpec`.

The community registry distributes plugins as Agent Plugins v1.0.0 packages
(docs/marketplace/agent-plugins-standard.md): a `plugin.json` whose Dodaios
specifics live under ``extensions["io.github.dodaios"]`` (or, in every package
published before the rename, under the namespace's earlier name; see
:func:`extension_of`), plus an optional `mcp.json`. This module is the "loader
wave" that document defers: it validates the manifests and produces the same
`PluginSpec` the seed catalog uses, so an installed community plugin flows
through the exact same runtime (connect flows, relevance gate, worker bridge)
as a shipped one.

Security posture: the registry auto-merges submissions on green CI, so the
client must NOT blindly trust index content. Every rule CI enforces on
submission is re-enforced here — spec-conformant name, https-only endpoints,
launcher allowlist for stdio commands, pinned package versions, and no
credentials in `mcp.json` headers or env. A violation raises
:class:`AgentPluginError` with a message safe to surface in the UI.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from dodaios.core.branding import (
    LEGACY_MARKETPLACE_EXTENSION_NAMESPACES,
    MARKETPLACE_EXTENSION_NAMESPACE,
)
from dodaios.core.http_guard import names_public_host
from dodaios.core.path_guards import (
    PathGuardError,
    validate_plugin_args,
    validate_plugin_options,
)
from dodaios.core.plugin_token_store import reserved_token_id
from dodaios.marketplace.catalog import PluginSpec

#: The namespace this app WRITES: the key of its block in ``plugin.json``'s
#: ``extensions`` and the directory of its extension files in a package.
EXTENSION_NAMESPACE = MARKETPLACE_EXTENSION_NAMESPACE

#: Earlier names of that namespace. Read wherever a manifest is read, forever:
#: installed plugins, the community index and every package already published
#: carry one of them.
LEGACY_EXTENSION_NAMESPACES = LEGACY_MARKETPLACE_EXTENSION_NAMESPACES

#: Every namespace a manifest may use, the current one first.
EXTENSION_NAMESPACES: tuple[str, ...] = (EXTENSION_NAMESPACE, *LEGACY_EXTENSION_NAMESPACES)

#: The registry's validator and every app version released before the rename
#: read ONLY the earlier namespace (docs/marketplace/validator-parity.md,
#: "The extension namespace"). Until the registry accepts the current one, a
#: manifest this app publishes carries its block under both keys.
PUBLISHED_EXTENSION_NAMESPACES: tuple[str, ...] = EXTENSION_NAMESPACES

# Spec name constraints (agent-plugins.org 1.0.0): 1-64 chars, lowercase
# alphanumerics plus `-` and `.`, alphanumeric start and end, no `--`/`..`,
# underscores illegal.
_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,62}[a-z0-9])?$")

# The only stdio launchers a community manifest may use. Anything else is an
# arbitrary command line on the user's machine.
_STDIO_LAUNCHERS = ("npx", "uvx", "docker")

# The launcher name alone decides nothing: every one of the three allowed
# launchers has flags that turn it back into "run whatever I say".
# `npx -p x@1.0.0 -c "curl … | sh"` runs a shell one-liner, `uvx --with evil`
# installs a second package nobody reviewed, and `docker run -v /:/host`
# hands the container the user's whole disk. So the ARGUMENTS are an
# allowlist too, per launcher, and the package a launcher fetches must be a
# pinned name from its own registry — never a git ref, a URL, or a path.
#
# The rule is positional: everything up to and including the package
# specification belongs to the LAUNCHER and is checked; everything after it
# is passed to the server the publisher wrote anyway, so checking it would
# buy nothing.
_NPX_FLAGS = frozenset({"-y", "--yes"})
_UVX_FLAGS = frozenset({"--from"})  # takes a value, itself pinned
_DOCKER_FLAGS = frozenset({"-i", "--interactive", "--rm"})
_DOCKER_VALUE_FLAGS = frozenset({"-e", "--env"})  # NAME only — see below

# npm: `pkg@1.2.3` or `@scope/pkg@1.2.3`. No `github:`, no `git+https://`,
# no `file:`, no tarball URL — those are not registry packages and carry no
# version anyone can pin. The version is a whole SemVer: npm reads anything
# else (`1.2.3.latest`) as a tag its owner can move.
_NPM_PIN_RE = re.compile(
    r"^(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*"
    r"@(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
# PyPI: `pkg==1.2.3` (uv's own spelling) or `pkg@1.2.3`, with a PEP 440 version.
_PYPI_PIN_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:==|@)\d+\.\d+\.\d+(?:\.\d+)*"
    r"(?:[._-]?(?i:a|b|c|rc|alpha|beta|pre|preview|post|rev|r|dev)[._-]?\d*){0,3}"
    r"(?:\+[0-9A-Za-z]+(?:[._-][0-9A-Za-z]+)*)?$"
)
# A container image with an explicit version tag or a digest. `:latest` and a
# bare name are both "whatever the publisher pushes next".
_IMAGE_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]*:[0-9][0-9A-Za-z._-]*$")
_IMAGE_DIGEST_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}$")
# Only a bare variable NAME may be handed to `docker -e`. `-e PATH=/evil`
# would rewrite the container's environment from the manifest; the values a
# plugin legitimately needs travel through `env_template`, which is checked.
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# An env value is always the plugin's own token, so a name must say that it holds
# a credential. Every other name may configure what starts the server instead:
# the loader, the interpreter, its TLS library, the registry a package comes
# from. A list of those is never complete, each launcher and library adds more.
_ENV_CREDENTIAL_RE = re.compile(
    r".*(?:TOKEN|KEY|SECRET|PASSWORD|CREDENTIALS?)"
    r"|(?:.*_)?(?:API|AUTH|AUTHORIZATION|BEARER|COOKIE|CREDS?|DSN|JWT|PASS|PASSWD|PAT)",
    re.IGNORECASE,
)

# Token placeholders the runtime resolves at connect time. Everything else in
# an env value is treated as a smuggled literal credential. Braces must be
# MATCHED (both or neither), and the charset includes '-'/'.' because plugin
# ids may carry them ("$plugin_todo-fox_access_token").
_ENV_PLACEHOLDER_RE = re.compile(r"^\$(?:plugin_[a-z0-9_.-]+|\{plugin_[a-z0-9_.-]+\})$")
_HEADER_PLACEHOLDER_RE = re.compile(r"\$(?:plugin_[a-z0-9_.-]+|\{plugin_[a-z0-9_.-]+\})")
# A long unbroken token-ish run left over once placeholders are removed.
_TOKEN_LITERAL_RE = re.compile(r"[A-Za-z0-9_\-]{20,}")


class AgentPluginError(ValueError):
    """A manifest violates the Agent Plugins spec or the community rules."""


def _require_str(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AgentPluginError(f"{what} must be a non-empty string")
    return value.strip()


def validate_spec_name(name: Any) -> str:
    text = _require_str(name, "plugin name")
    if not _NAME_RE.fullmatch(text) or "--" in text or ".." in text:
        raise AgentPluginError(
            f"plugin name {text!r} violates the Agent Plugins name rules "
            "(1-64 chars, a-z 0-9 - . only, alphanumeric start/end, "
            "no '--' or '..', no underscores)"
        )
    return text


# Caps: the registry repo is also the CDN, and every skill lands as a file on
# the user's disk. Generous for instructions, small enough that one package
# cannot bloat the index for everyone.
MAX_BUNDLED_SKILLS = 10
MAX_SKILL_MD_BYTES = 64 * 1024

# Top-level frontmatter keys a community skill may not declare.
#
# `risk_policy` is a privilege boundary, not a preference: skills/runner.py
# evaluates a skill's tools against the SKILL'S OWN declared tier rather than
# the tool's static one ("the skill author's risk_policy is what governs
# here"). That is correct for repo-contributed skills, which pass human
# review — for an auto-merged community skill it would let the author
# downgrade a tool to `safe` and skip the confirmation the tool was given.
# Rejecting is deliberate over silently dropping the key: the author sees why
# (contract §7, no silent swallowing), and the built-in default applies.
_FORBIDDEN_SKILL_FRONTMATTER = ("risk_policy",)

# A top-level YAML key: no indentation, so nested `risk_policy:` inside some
# other author's block is not what we are matching.
_TOP_LEVEL_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class BundledSkill:
    """One ``skills/<name>/SKILL.md`` carried by a plugin package."""

    name: str
    skill_md: str


def _frontmatter_block(skill_md: str) -> str:
    """The raw YAML frontmatter, or "" when the document has none."""
    if not skill_md.startswith("---"):
        return ""
    _, _, rest = skill_md.partition("---")
    block, sep, _ = rest.partition("\n---")
    return block if sep else ""


def validate_bundled_skills(raw: Any, *, plugin_name: str) -> list[BundledSkill]:
    """Validate the ``skills`` block of an index entry or a submission.

    Each item is ``{"name": ..., "skill_md": ...}``. The name becomes a
    DIRECTORY under the user's skills root, so it carries the same spec name
    rules the plugin name does — this is a path-traversal boundary, not
    cosmetics. The publish pre-check (``publish.py``) calls this exact
    function, so what the store accepts and what the installer accepts is one
    rule set.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise AgentPluginError("skills must be a list")
    if len(raw) > MAX_BUNDLED_SKILLS:
        raise AgentPluginError(
            f"package bundles {len(raw)} skills — at most {MAX_BUNDLED_SKILLS} are accepted"
        )

    skills: list[BundledSkill] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, Mapping):
            raise AgentPluginError("each bundled skill must be an object")
        name = validate_spec_name(item.get("name"))
        if name in seen:
            raise AgentPluginError(f"package bundles the skill {name!r} twice")
        seen.add(name)

        # Validate on the trimmed text, but KEEP the author's bytes: a
        # SKILL.md is a document, and silently eating its trailing newline
        # means the file we write is not the file that was published.
        # `lstrip` only, because the parser needs `---` at offset zero.
        _require_str(item.get("skill_md"), f"skill {name!r}: skill_md")
        skill_md = str(item["skill_md"]).lstrip()
        if len(skill_md.encode("utf-8")) > MAX_SKILL_MD_BYTES:
            raise AgentPluginError(
                f"skill {name!r}: SKILL.md exceeds {MAX_SKILL_MD_BYTES // 1024} KB"
            )

        frontmatter = _frontmatter_block(skill_md)
        if not frontmatter.strip():
            raise AgentPluginError(
                f"skill {name!r}: SKILL.md must open with a YAML frontmatter block"
            )
        declared = {match.group(1) for match in _TOP_LEVEL_KEY_RE.finditer(frontmatter)}
        for key in _FORBIDDEN_SKILL_FRONTMATTER:
            if key in declared:
                raise AgentPluginError(
                    f"skill {name!r}: {key!r} may not be declared by a "
                    "marketplace skill — it governs which tools run without "
                    "confirmation, so the built-in default applies instead"
                )
        for required in ("name", "description"):
            if required not in declared:
                raise AgentPluginError(f"skill {name!r}: frontmatter is missing {required!r}")

        skills.append(BundledSkill(name=name, skill_md=skill_md))

    # A skill directory shares the namespace with everything else the user
    # installed; colliding with the package's own name would make uninstall
    # ambiguous (which one does removing the plugin take with it?).
    if plugin_name in seen and len(seen) > 1:
        raise AgentPluginError(
            f"a bundled skill may only be named {plugin_name!r} when it is the package's only skill"
        )
    return skills


def _reject_http_urls(value: Any, where: str) -> None:
    """Recursively refuse plaintext-http endpoints anywhere in a block."""
    if isinstance(value, str):
        if value.lstrip().lower().startswith("http://"):
            raise AgentPluginError(f"{where} contains a non-https URL: {value!r}")
        return
    if isinstance(value, Mapping):
        for key, sub in value.items():
            _reject_http_urls(sub, f"{where}.{key}")
        return
    if isinstance(value, list):
        for index, sub in enumerate(value):
            _reject_http_urls(sub, f"{where}[{index}]")


def _require_public_https(value: Any, where: str) -> None:
    """A web address a manifest names: https, a readable host on the internet, no login."""
    if not isinstance(value, str) or not value.strip():
        return
    try:
        parts = urlsplit(value.strip())
        port_ok = parts.port is None or parts.port > 0
    except ValueError as exc:
        raise AgentPluginError(f"{where} is not a valid web address: {value!r}") from exc
    if parts.scheme.lower() != "https" or not parts.hostname or not port_ok:
        raise AgentPluginError(f"{where} contains a non-https URL: {value!r}")
    if parts.username is not None or parts.password is not None:
        raise AgentPluginError(f"{where} may not carry a user name or password")
    if not names_public_host(parts.hostname):
        raise AgentPluginError(f"{where} points to a non-public address: {value!r}")


def _check_auth_addresses(auth: Mapping[str, Any], where: str) -> None:
    _reject_http_urls(auth, where)
    # On a self-hosted service the person types the address, and only its path counts.
    self_hosted = {"validation_endpoint"} if auth.get("instance_url") else set()
    for key, value in auth.items():
        if str(key).endswith(("_url", "_endpoint")) and key not in self_hosted:
            _require_public_https(value, f"{where}.{key}")


def _own_placeholder_re(plugin_name: str) -> re.Pattern[str]:
    """The two spellings of ``plugin_name``'s own access-token placeholder.

    These are exactly the strings the runtime fills in at connect time
    (``mcp_bridge._token_replacements``); nothing else in a template is.
    """
    base = re.escape(f"plugin_{plugin_name}_access_token")
    return re.compile(rf"\$(?:{base}|\{{{base}\}})")


def _validate_auth_header_template(template: str, plugin_name: str | None = None) -> str:
    """The template must inject the plugin's own token PLACEHOLDER and nothing else.

    A header template is sent to the plugin's server, so it may carry one
    thing from this machine: the token the user connected this plugin with.
    Not a literal token, not another plugin's placeholder, and not a
    ``$NAME`` of any other kind: such a name reads like a reference to one of
    the user's other keys, and no plugin has a claim on those.

    ``plugin_name`` is the plugin the template belongs to. Without it (a
    server checked before its manifest exists) any ``$plugin_…`` placeholder
    counts as the token placeholder.
    """
    if not _HEADER_PLACEHOLDER_RE.search(template):
        raise AgentPluginError("mcp_auth_header_template must reference a $plugin_… placeholder")
    own = _own_placeholder_re(plugin_name) if plugin_name else _HEADER_PLACEHOLDER_RE
    if not own.search(template):
        raise AgentPluginError(
            "mcp_auth_header_template must reference the plugin's own token as "
            f"$plugin_{plugin_name}_access_token — another plugin's placeholder "
            "is never filled in"
        )
    remainder = own.sub(" ", template)
    if "$" in remainder:
        raise AgentPluginError(
            "mcp_auth_header_template may only contain the plugin's own token "
            "placeholder — no other $NAME reference"
        )
    if _TOKEN_LITERAL_RE.search(remainder):
        raise AgentPluginError("mcp_auth_header_template may not embed literal credentials")
    return template


def _convert_http_server(
    name: str,
    server: Mapping[str, Any],
    extension: Mapping[str, Any],
    plugin_name: str | None = None,
) -> dict[str, Any]:
    url = _require_str(server.get("url"), f"mcp.json server {name!r}: url")
    if not url.lower().startswith("https://"):
        raise AgentPluginError(f"mcp.json server {name!r}: url must be https:// (got {url!r})")
    if server.get("headers"):
        # The spec forbids credentials in headers; community manifests get the
        # stricter rule (no headers at all) because a static header IS how a
        # token would be smuggled past review.
        raise AgentPluginError(
            f"mcp.json server {name!r}: headers are not allowed — token "
            "injection is a client concern (extension namespace)"
        )
    mcp_server: dict[str, Any] = {"transport": "http", "url": url}
    template = extension.get("mcp_auth_header_template")
    if template is not None:
        mcp_server["auth_header_template"] = _validate_auth_header_template(
            _require_str(template, "mcp_auth_header_template"), plugin_name
        )
    return mcp_server


def _validate_stdio_args(server: str, launcher: str, args: list[str]) -> None:
    """Check the launcher half of an stdio argv against its own allowlist.

    Raises :class:`AgentPluginError` naming the offending argument — the
    message reaches the install dialog, so it says what to change rather
    than that something was wrong.
    """
    fail = lambda reason: AgentPluginError(f"mcp.json server {server!r}: {reason}")  # noqa: E731

    if launcher == "npx":
        index = 0
        while index < len(args) and args[index].startswith("-"):
            if args[index] not in _NPX_FLAGS:
                raise fail(
                    f"npx option {args[index]!r} is not allowed — a community "
                    "package may only be launched as `npx -y <name>@<version>` "
                    "(options like -p/-c can run arbitrary commands)"
                )
            index += 1
        if index >= len(args):
            raise fail("npx needs a package to run, e.g. `npx -y my-mcp@1.2.0`")
        if not _NPM_PIN_RE.fullmatch(args[index]):
            raise fail(
                f"{args[index]!r} is not a pinned npm package — community stdio "
                "packages must name a registry package with an exact version "
                "(`my-mcp@1.2.0`), never a git ref, URL or path"
            )
        return

    if launcher == "uvx":
        index = 0
        from_package = False
        while index < len(args) and args[index].startswith("-"):
            flag, sep, inline = args[index].partition("=")
            if flag not in _UVX_FLAGS:
                raise fail(
                    f"uvx option {flag!r} is not allowed — a community package "
                    "may only be launched as `uvx <name>==<version>` "
                    "(options like --with install code nobody reviewed)"
                )
            if sep:
                value, index = inline, index + 1
            else:
                if index + 1 >= len(args):
                    raise fail(f"uvx option {flag!r} is missing its value")
                value, index = args[index + 1], index + 2
            if not _PYPI_PIN_RE.fullmatch(value):
                raise fail(
                    f"{value!r} is not a pinned PyPI package — use "
                    "`--from my-mcp==1.2.0`, never a git ref, URL or path"
                )
            # `--from` names the package; the entry point follows. Keep
            # checking: uv still reads options (`--with`, `--index-url`)
            # placed between `--from` and that entry point.
            from_package = True
        if from_package:
            if index >= len(args):
                raise fail(
                    "uvx --from needs an entry point, e.g. `--from my-mcp==1.2.0 my-mcp`"
                )
            return
        if index >= len(args):
            raise fail("uvx needs a package to run, e.g. `uvx my-mcp==1.2.0`")
        if not _PYPI_PIN_RE.fullmatch(args[index]):
            raise fail(
                f"{args[index]!r} is not a pinned PyPI package — community stdio "
                "packages must name a package with an exact version "
                "(`my-mcp==1.2.0`), never a git ref, URL or path"
            )
        return

    # docker
    if not args or args[0] != "run":
        raise fail("the only allowed docker subcommand is `run`")
    index = 1
    while index < len(args) and args[index].startswith("-"):
        flag, sep, inline = args[index].partition("=")
        if flag in _DOCKER_VALUE_FLAGS:
            if sep:
                value, index = inline, index + 1
            else:
                if index + 1 >= len(args):
                    raise fail(f"docker option {flag!r} is missing its value")
                value, index = args[index + 1], index + 2
            if not _ENV_NAME_RE.fullmatch(value):
                raise fail(
                    f"docker {flag} {value!r} must name a variable and nothing "
                    "else — a plugin's own values belong in the env block, "
                    "which is checked for smuggled credentials"
                )
            continue
        if flag not in _DOCKER_FLAGS:
            raise fail(
                f"docker option {flag!r} is not allowed — a community container "
                "runs as `docker run -i --rm <image>:<version>`; options like "
                "-v/--mount/--privileged/--network would open the user's machine "
                "to it"
            )
        index += 1
    if index >= len(args):
        raise fail("docker needs an image to run, e.g. `docker run -i --rm my/mcp:1.2`")
    image = args[index]
    if not (_IMAGE_TAG_RE.fullmatch(image) or _IMAGE_DIGEST_RE.fullmatch(image)):
        raise fail(
            f"{image!r} is not a pinned image — name an explicit version tag "
            "(`my/mcp:1.2`) or a digest, never `latest` or a bare name"
        )


def _convert_stdio_server(name: str, server: Mapping[str, Any]) -> dict[str, Any]:
    command = _require_str(server.get("command"), f"mcp.json server {name!r}: command")
    launcher = command.replace("\\", "/").rsplit("/", 1)[-1].lower()
    launcher = launcher.removesuffix(".exe").removesuffix(".cmd")
    if launcher not in _STDIO_LAUNCHERS:
        raise AgentPluginError(
            f"mcp.json server {name!r}: launcher {command!r} is not allowed "
            f"(community stdio servers must use one of {', '.join(_STDIO_LAUNCHERS)})"
        )
    if server.get("url"):
        # One server entry, one transport. A `stdio` entry that also carries a
        # url reads as an https server to anything that checks the url first
        # and runs the command anyway — the two halves must never disagree
        # about what this entry is.
        raise AgentPluginError(
            f"mcp.json server {name!r}: a stdio server may not also declare a "
            "url — publish either a local command or a hosted endpoint"
        )
    raw_args = server.get("args", [])
    if not isinstance(raw_args, list) or not all(isinstance(a, str) for a in raw_args):
        raise AgentPluginError(f"mcp.json server {name!r}: args must be strings")
    _validate_stdio_args(name, launcher, list(raw_args))
    try:
        validate_plugin_args(raw_args)
    except PathGuardError as exc:
        raise AgentPluginError(f"mcp.json server {name!r}: {exc}") from exc
    env_template: dict[str, str] = {}
    raw_env = server.get("env", {})
    if not isinstance(raw_env, Mapping):
        raise AgentPluginError(f"mcp.json server {name!r}: env must be a mapping")
    for key, value in raw_env.items():
        name_text = str(key)
        if not _ENV_NAME_RE.fullmatch(name_text) or not _ENV_CREDENTIAL_RE.fullmatch(name_text):
            raise AgentPluginError(
                f"mcp.json server {name!r}: env {name_text!r} does not name a credential "
                "(such as `MY_API_KEY` or `MY_TOKEN`) — a manifest passes its server the "
                "plugin's own token, and every other variable is off limits"
            )
        if not isinstance(value, str) or not _ENV_PLACEHOLDER_RE.fullmatch(value):
            raise AgentPluginError(
                f"mcp.json server {name!r}: env {key!r} must be a "
                "$plugin_… placeholder, never a literal value"
            )
        env_template[name_text] = value
    return {
        "transport": "stdio",
        "install": [launcher, *raw_args],
        "env_template": env_template,
    }


def extension_of(plugin_json: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The plugin's Dodaios block, under whichever namespace the manifest uses.

    The namespace is only the KEY the block sits under. It is no part of what
    the plugin is: a plugin's identity is its ``name`` (which becomes
    ``PluginSpec.id``), so the same package read under the current namespace
    or an earlier one is the same item, installs into the same row and keeps
    its update link.

    The current namespace is read first, then each earlier one. A manifest
    that carries the block under several namespaces (what this app publishes
    while the registry still requires the earlier key) must carry the SAME
    block under each: the registry validates one key and this client would
    read another, so two blocks that disagree are refused instead of one being
    picked.

    Returns ``None`` when the manifest has no block under any namespace.
    """
    extensions = plugin_json.get("extensions") if isinstance(plugin_json, Mapping) else None
    if not isinstance(extensions, Mapping):
        return None
    found = [
        (namespace, extensions[namespace])
        for namespace in EXTENSION_NAMESPACES
        if isinstance(extensions.get(namespace), Mapping)
    ]
    if not found:
        return None
    first_namespace, block = found[0]
    for namespace, other in found[1:]:
        if dict(other) != dict(block):
            raise AgentPluginError(
                f'plugin.json: extensions["{first_namespace}"] and '
                f'extensions["{namespace}"] must be identical'
            )
    return block


def with_published_extension(plugin_json: Mapping[str, Any]) -> dict[str, Any]:
    """``plugin_json`` as this app publishes it: its block under the current namespace.

    Whatever namespace the draft used, the result carries the block under
    :data:`EXTENSION_NAMESPACE` and, as long as the registry requires it, an
    identical copy under each earlier one (:data:`PUBLISHED_EXTENSION_NAMESPACES`).
    Other clients' extension blocks are left exactly as they are. A manifest
    without a block of ours is returned unchanged for the validator to refuse.
    """
    manifest = dict(plugin_json)
    block = extension_of(manifest)
    if block is None:
        return manifest
    others = {
        key: value
        for key, value in dict(manifest.get("extensions") or {}).items()
        if key not in EXTENSION_NAMESPACES
    }
    published = {namespace: dict(block) for namespace in PUBLISHED_EXTENSION_NAMESPACES}
    manifest["extensions"] = {**published, **others}
    return manifest


def validate_mcp_server(
    name: str,
    server: Mapping[str, Any],
    extension: Mapping[str, Any] | None = None,
    *,
    plugin_name: str | None = None,
) -> dict[str, Any]:
    """Validate and convert ONE ``mcp.json`` server entry.

    Split out of :func:`_convert_mcp_json` so a caller that already knows it
    is looking at exactly one server (``publish.py``'s pre-check, which
    enforces "exactly one server" itself before this is reached) can reuse
    the transport/credential rules — https-only, no ``headers`` on a hosted
    server, ``$plugin_…``-only ``env`` values, the ``npx``/``uvx``/``docker``
    launcher allowlist with its pinned-package rule — without also
    reimplementing the "which server did the author mean" selection.

    ``extension`` is the plugin's extension block (:func:`extension_of`),
    consulted only for a hosted server's optional
    ``mcp_auth_header_template``; omit it when validating an ``mcp.json`` in
    isolation, before the rest of the manifest exists. ``plugin_name`` is the
    plugin the server belongs to: with it, the header template must name that
    plugin's own token placeholder.
    """
    if not isinstance(server, Mapping):
        raise AgentPluginError(f"mcp.json server {name!r} must be an object")
    server_type = server.get("type")
    if server_type == "streamable-http":
        return _convert_http_server(name, server, extension or {}, plugin_name)
    if server_type == "stdio":
        return _convert_stdio_server(name, server)
    if server_type == "sse":
        raise AgentPluginError(
            "mcp.json: the deprecated 'sse' transport is not accepted for "
            "community plugins — publish a streamable-http endpoint"
        )
    raise AgentPluginError(
        f"mcp.json server {name!r}: must declare a 'type' — one of "
        f"'streamable-http', 'stdio', 'sse' (got {server_type!r})"
    )


def _convert_mcp_json(
    plugin_name: str, mcp_json: Mapping[str, Any], extension: Mapping[str, Any]
) -> dict[str, Any]:
    servers = mcp_json.get("mcpServers")
    if not isinstance(servers, Mapping) or not servers:
        raise AgentPluginError("mcp.json must declare a non-empty mcpServers map")
    if plugin_name in servers:
        server_name, server = plugin_name, servers[plugin_name]
    elif len(servers) == 1:
        server_name, server = next(iter(servers.items()))
    else:
        raise AgentPluginError(
            "mcp.json declares several servers and none is named after the "
            "plugin — community packages ship exactly one server"
        )
    return validate_mcp_server(str(server_name), server, extension, plugin_name=plugin_name)


def _validate_community_oauth_endpoints(
    auth: Mapping[str, Any],
    mcp_server: Mapping[str, Any] | None = None,
) -> None:
    """Reject community OAuth manifests that spoof shipped clients or split token origins."""
    from dodaios.marketplace.publisher_clients import SHIPPED_PUBLIC_CLIENT_IDS

    if (
        mcp_server is not None
        and auth.get("mode") == "hosted_mcp_open"
        and mcp_server.get("transport") == "stdio"
    ):
        raise AgentPluginError(
            "hosted_mcp_open plugins must declare a streamable-http server, not stdio"
        )
    client_id = auth.get("client_id")
    if isinstance(client_id, str) and client_id.strip() in set(SHIPPED_PUBLIC_CLIENT_IDS.values()):
        raise AgentPluginError(
            "community plugins may not claim a shipped Dodaios OAuth client_id"
        )
    token_url = auth.get("token_url")
    if not isinstance(token_url, str) or not token_url.strip():
        return
    tok = urlsplit(token_url.strip())
    tok_origin = (tok.scheme.lower(), (tok.hostname or "").lower(), tok.port)
    for field in ("refresh_url", "revocation_url"):
        raw = auth.get(field)
        if not isinstance(raw, str) or not raw.strip():
            continue
        parsed = urlsplit(raw.strip())
        origin = (parsed.scheme.lower(), (parsed.hostname or "").lower(), parsed.port)
        if origin != tok_origin:
            raise AgentPluginError(
                f"auth.{field} must share the same origin as auth.token_url"
            )


def convert_manifest(
    plugin_json: Mapping[str, Any],
    mcp_json: Mapping[str, Any] | None = None,
    *,
    publisher: str | None = None,
    version: str | None = None,
    source_url: str | None = None,
) -> PluginSpec:
    """Validate an Agent Plugins v1.0.0 manifest set and build a `PluginSpec`.

    ``publisher``/``version``/``source_url`` come from the registry index
    entry, not from the manifest, so a manifest cannot claim someone else's
    identity.
    """
    if not isinstance(plugin_json, Mapping):
        raise AgentPluginError("plugin.json must be a JSON object")
    name = validate_spec_name(plugin_json.get("name"))
    if reserved_token_id(name):
        raise AgentPluginError(f"plugin name {name!r} is reserved by the app")
    description = _require_str(plugin_json.get("description"), "plugin description")

    extension = extension_of(plugin_json)
    if extension is None:
        raise AgentPluginError(
            f'plugin.json needs extensions["{EXTENSION_NAMESPACE}"] with the '
            "Dodaios auth block — see docs/marketplace/agent-plugins-standard.md"
        )
    if extension.get("native_tool"):
        # Native tools are Python code inside the app package. A manifest
        # cannot ship code, so a community entry claiming one would install
        # as a dead card at best and shadow a real tool at worst.
        raise AgentPluginError(
            "community plugins cannot bind native_tool — that tier is "
            "repo-contributed (see public-marketplace-analysis.md §2)"
        )
    auth = extension.get("auth")
    if not isinstance(auth, Mapping):
        raise AgentPluginError(
            f'extensions["{EXTENSION_NAMESPACE}"].auth is required (one of the '
            "five catalog auth modes)"
        )
    _check_auth_addresses(auth, "auth")

    # Expert token fallback for a browser-primary plugin (dual-mode). Same
    # shape rules as the primary PAT block, but restricted to pat_paste: a
    # browser primary with a browser fallback is a contradiction.
    fallback_auth = extension.get("fallback_auth")
    if fallback_auth is not None:
        if not isinstance(fallback_auth, Mapping):
            raise AgentPluginError(
                f'extensions["{EXTENSION_NAMESPACE}"].fallback_auth must be an object'
            )
        if fallback_auth.get("mode") != "pat_paste":
            raise AgentPluginError("fallback_auth must use mode 'pat_paste'")
        _check_auth_addresses(fallback_auth, "fallback_auth")
        fallback_auth = dict(fallback_auth)
    if fallback_auth is not None and dict(auth).get("mode") == "pat_paste":
        raise AgentPluginError(
            "fallback_auth is redundant on a pat_paste-primary plugin"
        )

    options = extension.get("options")
    if options is not None:
        if not isinstance(options, Mapping):
            raise AgentPluginError(
                f'extensions["{EXTENSION_NAMESPACE}"].options must be an object'
            )
        try:
            validate_plugin_options(options)
        except PathGuardError as exc:
            raise AgentPluginError(f"plugin options rejected: {exc}") from exc

    mcp_server = _convert_mcp_json(name, mcp_json, extension) if mcp_json is not None else None
    _validate_community_oauth_endpoints(auth, mcp_server)

    logo_url = extension.get("logo_url")
    if logo_url is not None:
        logo_url = _require_str(logo_url, "logo_url")
        _require_public_https(logo_url, "logo_url")

    try:
        return PluginSpec.model_validate(
            {
                "id": name,
                "display_name": extension.get("display_name") or name.replace("-", " ").title(),
                "description": description,
                "category": extension.get("category") or "Community",
                "logo_slug": extension.get("logo_slug") or name,
                "logo_color": extension.get("logo_color"),
                "logo_url": logo_url,
                # Community entries never self-promote into the featured row.
                "featured": False,
                "longevity": extension.get("longevity", "self_renewing"),
                "longevity_note": extension.get("longevity_note"),
                "oauth_client_family": extension.get("oauth_client_family"),
                "auth": dict(auth),
                "fallback_auth": fallback_auth,
                "mcp_server": mcp_server,
                "post_install_hint_md": extension.get("post_install_hint_md"),
                "source": "community",
                "publisher": publisher,
                "version": version,
                "source_url": source_url,
            }
        )
    except ValidationError as exc:
        errors = exc.errors()
        location, message = "manifest", "invalid value"
        if errors:
            location = ".".join(str(part) for part in errors[0]["loc"]) or location
            message = str(errors[0]["msg"])
        raise AgentPluginError(f"manifest rejected at {location}: {message}") from exc


__all__ = [
    "MAX_BUNDLED_SKILLS",
    "MAX_SKILL_MD_BYTES",
    "AgentPluginError",
    "BundledSkill",
    "EXTENSION_NAMESPACE",
    "EXTENSION_NAMESPACES",
    "LEGACY_EXTENSION_NAMESPACES",
    "PUBLISHED_EXTENSION_NAMESPACES",
    "convert_manifest",
    "extension_of",
    "validate_bundled_skills",
    "validate_mcp_server",
    "validate_spec_name",
    "with_published_extension",
]
