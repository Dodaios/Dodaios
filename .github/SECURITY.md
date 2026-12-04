# Security Policy

## Reporting a vulnerability

Please do **not** open a public GitHub issue, pull request, or Discord thread for an
unpatched security vulnerability.

Report vulnerabilities privately through either channel:

- **GitHub Private Vulnerability Reporting (preferred):**
  [Report a vulnerability](https://github.com/Dodaios/Dodaios/security/advisories/new)
- **Email (non-GitHub contact):** `security@dodaios.ai`

Include:

- A clear description of the vulnerability and its potential impact.
- Step-by-step reproduction instructions or a minimal proof of concept.
- The affected Dodaios version (or commit SHA), operating system, and install method.
- Any suggested mitigation or patch, if you have one.

## Response & Coordinated Vulnerability Disclosure (CVD) timelines

We follow Coordinated Vulnerability Disclosure (CVD) practices aligned with EU Cyber
Resilience Act (CRA) reporting expectations:

- **Initial acknowledgement:** within **72 hours** of receiving a report.
- **Triage & status updates:** initial severity assessment within **7 days**, with
  regular updates until resolved.
- **Coordinated disclosure window:** **90 calendar days** from report receipt to allow
  a fix to be developed, verified, and shipped before public disclosure. We may agree
  on a shorter or extended window with the reporter when justified.
- **Active-exploitation escalation:** if credible evidence shows a vulnerability is
  being actively exploited in the wild, we prioritize an emergency fix and publish a
  security advisory as quickly as possible (targeting initial public notice or mitigation
  guidance within **72 hours** of confirmation).

## Scope

**In scope:**

- The Dodaios desktop application, Python backend, CLI, and web UI in this repository.
- Official installation, verification, and update scripts (`install/`).
- Official project-operated services used by the app: the optional OAuth token broker
  (`token.personaljarvis.ai`) and the supplemental native cryptography package index
  (`https://dodaios.github.io/Dodaios/native-crypto/`).

**Out of scope:**

- Third-party AI model providers, coding-agent CLIs, or external plugin APIs (report
  vulnerabilities in those services directly to their respective vendors).
- Self-hosted forks or modified third-party redistributions.
- Denial-of-service (DoS/DDoS), spam, social engineering, or physical attacks.

## Safe Harbor

We support good-faith security research. If you make a good-faith effort to comply with
this policy while researching vulnerabilities on your own local Dodaios installation or
project-operated endpoints within scope, we will not pursue legal action against you or
ask law enforcement to investigate you. To qualify for Safe Harbor:

- Test only on your own installations and accounts; never access, modify, or exfiltrate
  another user's data.
- Avoid service degradation, volumetric testing, or destructive actions against
  project-operated endpoints (`token.personaljarvis.ai`, GitHub Pages).
- Report findings promptly and give us reasonable time to remediate before public
  disclosure.

## Supported versions & security support statement

Dodaios is free, open-source software maintained on a best-effort basis by the project
maintainer (Ruben Lütke) and community contributors, without a commercial SLA. <!-- i18n-allow -->

| Version | Security updates |
| --- | --- |
| Latest published release (`main` / newest `v*.*.*` tag) | Supported (best-effort security fixes) |
| Earlier releases | Unsupported — please upgrade to the latest release |

## Privacy

Dodaios is designed around **local-first storage**:

- Chats, memory, documents (Nodes), settings, and logs stay on the computer or server
  where you run Dodaios.
- API keys and credentials are stored in your operating system's credential store
  (keychain), not in plain-text repository files.
- Dodaios does **not** include third-party analytics, crash-reporting trackers, or
  advertising telemetry.

External network connections occur only in these cases:

- **User-configured integrations:** AI model providers, speech engines, coding-agent
  CLIs, MCP servers, messaging bridges, and plugins you explicitly connect receive only
  the data needed for the requests you initiate.
- **Optional OAuth token broker:** The shipped Google, Slack, and Figma sign-in clients
  can optionally use `token.personaljarvis.ai` (hosted on Cloudflare) to exchange and
  refresh OAuth tokens ephemerally in memory with no persistent storage of tokens or
  payloads. You may also bring your own OAuth client credentials (BYO) to bypass the
  broker completely.
- **Update checks:** Managed desktop installations check GitHub Releases for newer
  published versions (and download release artifacts when you choose to update).

For full details, see
[Privacy and Local Data](../docs/product/privacy-safety-and-support/privacy-and-local-data.md)
and [Terms of Use & Disclaimer](../docs/legal/TERMS.md).
