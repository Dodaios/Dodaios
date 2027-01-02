"""How a page, an address or a log line writes a login value.

For the worker, which hides logins from the browser model
(``live_runner.scrub_secrets``). Standalone like the worker: no Dodaios imports.
The app hides them from the agent with ``credentials.printed``.
"""

from __future__ import annotations

import html
import json
import re
from urllib.parse import quote, quote_plus


def written_forms(value: str) -> set[str]:
    """``value`` as it stands plain, in an address, in HTML and in JSON."""
    percent = {
        quote(value, safe=""),
        quote(value, safe="!'()*"),  # encodeURIComponent
        quote(value, safe=";,/?:@&=+$#!'()*"),  # encodeURI, an address bar
        quote_plus(value, safe=""),
        quote_plus(value, safe="*").replace("~", "%7E"),  # a form sent by GET
    }
    return {
        value,
        *percent,
        *(re.sub(r"%[0-9A-F]{2}", lambda code: code.group().lower(), form) for form in percent),
        html.escape(value),
        html.escape(value).replace("&#x27;", "&#39;"),
        html.escape(value, quote=False),
        json.dumps(value)[1:-1],
        json.dumps(value, ensure_ascii=False)[1:-1],
    }


def hide(text: str, form: str, instead: str) -> str:
    """``text`` with ``instead`` for every ``form``; an email address in any letter case."""
    if "@" in form or "%40" in form:
        return re.sub(re.escape(form), lambda _: instead, text, flags=re.I)
    return text.replace(form, instead)
