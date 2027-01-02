"""Reacquire the exact CC0 scans used on the landscape. Developer tool only."""

import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def fetch(url):
    address = urlsplit(url)
    if address.scheme != "https" or address.hostname not in {
        "api.polyhaven.com",
        "dl.polyhaven.org",
    }:
        raise ValueError(f"Unrecognized asset host: {address.hostname}")
    return urlopen(  # noqa: S310 - allowlisted HTTPS only.
        Request(  # noqa: S310 - allowlisted HTTPS only.
            url, headers={"User-Agent": "Dodaios-FjordWorks/1.0 (environment art acquisition)"}
        ),
        timeout=180,
    )


def main():
    directory = Path(__file__).parent
    records = []
    for surface in ("rock_boulder_cracked", "snow_03", "coast_sand_rocks_02"):
        with fetch(f"https://api.polyhaven.com/files/{surface}") as response:
            files = json.load(response)
        for channel, file_tag in (
            ("Diffuse", "Base"),
            ("nor_dx", "Normal"),
            ("Rough", "Roughness"),
        ):
            resolution = "1k" if surface == "snow_03" and channel == "nor_dx" else "2k"
            entry = files[channel][resolution]["jpg"]
            target = directory / "Pbr" / f"T_{surface}_{file_tag}.jpg"
            if (
                target.is_file()
                and hashlib.md5(target.read_bytes(), usedforsecurity=False).hexdigest()
                == entry["md5"]
            ):
                content = target.read_bytes()
            else:
                with fetch(entry["url"]) as response:
                    content = response.read()
                if hashlib.md5(content, usedforsecurity=False).hexdigest() != entry["md5"]:
                    raise ValueError(f"{target.name}: provider integrity check failed")
                target.write_bytes(content)
            records.append(
                {
                    "name": target.name,
                    "source": entry["url"],
                    "sha256": hashlib.sha256(content).hexdigest(),
                }
            )
    (directory / "surfaces.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
