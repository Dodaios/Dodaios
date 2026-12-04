# Export Control & Encryption Classification

This document records the cryptographic software classification and export-control
notice for **Dodaios** (maintained by Ruben Lütke, `contact@dodaios.ai`). It is <!-- i18n-allow -->
informational documentation for maintainers, packagers, and redistributors, not formal
legal advice.

## 1. Cryptographic functionality in Dodaios

Dodaios uses standard, publicly available open-source cryptographic libraries for
transport security, authenticated remote sessions, and encrypted push notifications. It
does not implement custom or proprietary cryptographic primitives.

| Component | Cryptographic functionality | Role in Dodaios |
| --- | --- | --- |
| `cryptography` (linking OpenSSL 4.0.3 in project-built native wheels) | TLS, X.509 certificate verification, symmetric/asymmetric ciphers (AES-GCM, RSA, ECDSA, Ed25519), key derivation | Encrypted transport, credential/token handling, and native crypto wheels published for Intel macOS and Windows ARM64 |
| `asyncssh` | SSHv2 transport encryption, key exchange, host-key verification, public-key authentication | Remote coding-agent and computer management over SSH |
| Web Push (`webpush` / AES-GCM / ECDH P-256) | RFC 8291 message payload encryption (AES-128-GCM, ECDH) and VAPID signing | Encrypted push notifications to the paired phone web app |
| Standard TLS/HTTPS clients (`httpx`, `urllib3`, OS TLS stores) | TLS 1.2/1.3 transport encryption | Connections to user-configured AI providers, plugins, and GitHub releases |

## 2. United States Export Administration Regulations (EAR)

### Classification

Because Dodaios incorporates and distributes standard strong cryptographic libraries
(including prebuilt binary installers and supplemental native `cryptography` wheels),
the software is classified under Export Control Classification Number (**ECCN**)
**5D002.c.1** (Information Security software using or performing cryptographic functions).

### Publicly Available Exemption — 15 CFR § 742.15(b) (TSU / Open-Source Notification)

Dodaios is publicly available open-source software whose source code is published openly
under the Apache License, Version 2.0, without restriction on public download, and whose
corresponding object code / compiled binaries (desktop installers and supplemental native
`cryptography` wheels) are built directly from publicly available source code.

Under **15 CFR § 742.15(b)** of the U.S. Export Administration Regulations (implementing
the publicly available encryption source code and corresponding object code provisions
historically associated with License Exception TSU):

- Publicly available encryption source code and corresponding object code compiled from
  that publicly available source code are **not subject to the EAR** once the one-time
  email notification of the public URL(s) has been sent to the U.S. Department of
  Commerce Bureau of Industry and Security (BIS) and the National Security Agency (NSA).
- A new notification is required only if the public download URLs change.

### Ready-to-send one-time BIS / NSA notification email template

Send the following email **once** (and again only if the URLs below change) to:

- **To:** `crypt@bis.doc.gov`, `enc@nsa.gov`
- **Subject:** `TSU / 15 CFR 742.15(b) Notification - Dodaios (ECCN 5D002.c.1)`

```text
SUBMISSION TYPE:      TSU / 15 CFR 742.15(b) Publicly Available Encryption Source Code
                      and Corresponding Object Code Notification
SUBMITTED BY:         Ruben Luetke (Maintainer, Dodaios)
CONTACT EMAIL:        contact@dodaios.ai
DATE:                 <YYYY-MM-DD>

PRODUCT NAME:         Dodaios
ECCN:                 5D002.c.1
LICENSE:              Apache License, Version 2.0 (publicly available open-source software)

PUBLIC URLS:
- Source code repository:
  https://github.com/Dodaios/Dodaios
- Compiled desktop release binaries:
  https://github.com/Dodaios/Dodaios/releases
- Supplemental native cryptography wheels (Intel macOS / Windows ARM64, OpenSSL 4.0.3):
  https://dodaios.github.io/Dodaios/native-crypto/

DESCRIPTION:
Dodaios is a publicly available, free open-source desktop application and Python package
that uses standard open-source cryptographic libraries (Python cryptography / OpenSSL
4.0.3, AsyncSSH for SSHv2 transport, and AES-GCM/ECDH for Web Push encryption). Both the
complete source code and the corresponding compiled object code / binary distributions are
publicly available at the URLs listed above.

No further notification will be sent unless the public URLs above change.
```

> **Maintainer checklist:** Keep a copy of the sent email and timestamp in private
> maintainer records after sending. Do not commit personal correspondence or mail headers
> into this public repository.

## 3. European Union Dual-Use Regulation — (EU) 2021/821

Under **Regulation (EU) 2021/821** (EU Dual-Use Regulation), Annex I, Category 5 Part 2
("Information Security") covers cryptographic software, subject to the **General Software
Note (GSN)** in Annex I:

- **In the public domain:** Category 5 Part 2 controls do not apply to software that is
  "in the public domain" — defined in Annex I as software made available without
  restrictions upon its further dissemination (copyright restrictions, including
  open-source licenses such as Apache-2.0, do not remove software from the public domain
  for dual-use purposes).
- **Dodaios status:** All Dodaios source code, build workflows, and compiled release
  artifacts are published openly without access restrictions, placing the software within
  the Annex I General Software Note public-domain decontrol.

## 4. User and redistributor obligations

Export-control exemptions for publicly available open-source software do not override
applicable trade sanctions, embargoes, or end-user restrictions in your jurisdiction. If
you redistribute, re-host, or incorporate Dodaios into a commercial or restricted
product, you are responsible for complying with all applicable U.S., EU, and local export
control and sanctions laws.
