"""Which hosts belong to one owner: the Public Suffix List, as a bundled snapshot.

``www.example.co.uk`` and ``shop.example.co.uk`` are one site; ``alice.up.railway.app`` and
``mallory.up.railway.app`` are two people on one platform. The list knows both kinds of
suffix; ``scripts/build_public_suffixes.py`` writes the snapshot.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Final

__all__ = ["OWN_SIGN_IN", "rents_out_names", "site_of"]

#: Platforms that hand out names below their own address and are not on the list.
_PLATFORMS: Final[tuple[str, ...]] = (
    "atlassian.net", "auth0.com", "bigcartel.com", "cloudapp.azure.com", "force.com",
    "freshdesk.com", "ghost.io", "glitch.me", "godaddysites.com", "hs-sites.com", "itch.io",
    "jimdofree.com", "jimdosite.com", "kinsta.cloud", "loca.lt", "mybluehost.me", "myworkday.com",
    "okta.com", "onelogin.com", "powerappsportals.com", "prestashop.com", "scm.azurewebsites.net",
    "service-now.com", "sharepoint.com", "squarespace.com", "substack.com", "teachable.com",
    "thinkific.com", "tumblr.com", "typepad.com", "weebly.com", "wordpress.com",
    "wpcomstaging.com", "wpengine.com", "zendesk.com",
)
#: Platforms whose own sign-in is at the address the names of their tenants hang on, also
#: with "www.". That login belongs there, not to the names below it.
OWN_SIGN_IN: Final[frozenset[str]] = frozenset(
    {"duckdns.org", "eu.pythonanywhere.com", "weebly.com", "wordpress.com", "zendesk.com"}
)


@lru_cache(maxsize=1)
def _rules() -> tuple[frozenset[str], frozenset[str]]:
    """The rules, and every name that has one of them further down."""
    path = Path(__file__).resolve().parents[1] / "assets" / "public_suffixes.txt"
    lines = path.read_text(encoding="utf-8").splitlines()
    rules = frozenset(rule for line in lines if not line.startswith("#") for rule in line.split())
    above = set(_PLATFORMS)
    for rule in (*rules, *_PLATFORMS):
        labels = rule.lstrip("!").split(".")
        above.update(".".join(labels[i:]) for i in range(1, len(labels)))
    return rules, frozenset(above)


def rents_out_names(site: str) -> bool:
    """Whether hosts below ``site`` belong to other people (``railway.app``, ``me.uk``)."""
    return site.startswith("blogspot.") or any(site in names for names in _rules())


def site_of(host: str) -> str | None:
    """The part of ``host`` one owner holds; ``None`` when ``host`` is a shared suffix itself."""
    rules, _ = _rules()
    labels = host.split(".")
    start = len(labels) - 1
    for i in range(len(labels)):
        name, parent = ".".join(labels[i:]), ".".join(labels[i + 1:])
        if f"!{name}" in rules or name in rules or f"*.{parent}" in rules:
            start = i + 1 if f"!{name}" in rules else i
            break
    if start == 0:
        return None
    site = ".".join(labels[start - 1:])
    return host if rents_out_names(site) else site
