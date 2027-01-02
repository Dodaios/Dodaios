"""Write ``dodaios/assets/public_suffixes.txt`` from the Public Suffix List.

    python scripts/build_public_suffixes.py public_suffix_list.dat

The list is at https://publicsuffix.org/list/public_suffix_list.dat. The snapshot keeps its
rules of two and more labels, as a browser writes them (punycode), several on one line.
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "dodaios" / "assets" / "public_suffixes.txt"
HEADER = """\
# The Public Suffix List, https://publicsuffix.org/list/, {version}
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
# Changed for Dodaios: only the rules of two and more labels, in punycode, without the comments.
# Written by scripts/build_public_suffixes.py.
"""


def main(source: str) -> None:
    lines = Path(source).read_text(encoding="utf-8").splitlines()
    version = next(line for line in lines if line.startswith("// VERSION: "))
    rules = [line.split()[0] for line in lines if line.strip() and not line.startswith("//")]
    plain = sorted({rule.encode("idna").decode("ascii") for rule in rules if "." in rule})
    body = textwrap.fill(" ".join(plain), 100, break_long_words=False, break_on_hyphens=False)
    text = HEADER.format(version=version.removeprefix("// ").lower()) + body + "\n"
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(plain)} rules, {TARGET}")


if __name__ == "__main__":
    main(sys.argv[1])
