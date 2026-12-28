# Where the old name remains, and why

Dodaios was called Personal Jarvis until October 2026. The remaining mentions are
kept on purpose. This page says which kinds there are, so that nobody "cleans up" a
name that an existing install depends on. How each one could be retired is in the
[migration plan](migration-plan.md).

## Find them

Run from the repository root:

```sh
git grep -n -I -E "PersonalJarvis|Personal Jarvis|personaljarvis\.ai|github\.com/PersonalJarvis" -- . ':!CHANGELOG.md' ':!docs/rename/'
```

`docs/rename/` quotes the old names on purpose and is excluded. Counted on
28 December 2026 (7.4.0):

| Area | Hits | Files |
| --- | ---: | ---: |
| Tests | 560 | 128 |
| docs/ | 162 | 41 |
| dodaios/ | 70 | 36 |
| .github/, scripts/ | 40 | 12 |
| packaging/, install/ | 36 | 14 |
| Other files in the root and in assets/ | 7 | 6 |
| **Total** | **875** | **237** |

## What must stay

- **Compatibility names.** Release assets (`PersonalJarvis-*`), executables
  (`PersonalJarvis.exe`), the macOS bundle and shortcuts of older installs
  (`Personal Jarvis.app`, `Personal Jarvis.lnk`), the macOS bundle id
  (`ai.personaljarvis.desktop`), mutex, registry and AppUserModelID names, and the
  old repository addresses that the updater and the installers accept
  (`scripts/ci/installer_aliases.py`).
- **Names of things registered elsewhere.** OAuth apps, certificates, the GitHub
  App "PersonalJarvis Merge Bot", and the ignored folder of the website
  (`personaljarvisweb/`).
- **The old token-broker address.** The app calls `token.dodaios.ai`
  (`_BROKER_BASE` in `dodaios/marketplace/publisher_clients.py`).
  `token.personaljarvis.ai` stays as an alias for grants stored earlier.
- **Legal and trademark text**, and the one-time "(formerly Personal Jarvis)" notes.
- **Tests** that check all of the above.

## What is history

Leave these as they were written: supply-chain audit logs with their certificate
identities and release addresses, dated audits and verification records, decision
records, and quotes of incidents. GitHub redirects the old repository addresses in
them. `personaljarvis.ai/marketplace/submit` in
`docs/marketplace/publishing-plan.md` quotes what an old README promised.

## What can change

Comments that still use the old name in a script or a config file, for example the
first line of `requirements.in`. The scripts in `install/` are signed release
assets, so even a changed comment changes what users verify: reword those in a pull
request of their own.

## The first inventory

Every hit of 26 October 2026 with its category and what was done about it is in
[the earlier version of this page](https://github.com/Dodaios/Dodaios/blob/c21a2dac52467d1da6b794f419aaabee81268a5f/docs/rename/old-name-leftovers.md).
