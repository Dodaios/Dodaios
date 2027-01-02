# Context — Nelson voice, Pilot and Android

## Glossary

- **Owner:** authenticated owner of a DodaiOS installation; not synonymous with a matched speaker.
- **Speaker:** consented person represented by a local biometric template; recognition is a hint, not authentication.
- **Principal:** authenticated account/device/session with explicit scope.
- **Subject:** whose personal memory a row belongs to; empty means the principal (owner), otherwise one household member's voice profile (ADR 0006).
- **Household member:** a consented speaker other than the owner; has personal memory only inside the owner's installation and session.
- **Pilot:** opt-in incremental computer-use mode, not a new independent desktop controller.
- **Observation:** bounded view of a current foreground window/frame or accessibility tree, identified by a generation.
- **Operation:** one validated intent with stable ID, exact arguments, scope and receipt.
- **Native companion:** separate Android client, not the restricted existing PWA or the elder-care application.
- **Unknown:** safe outcome when identity, effect or target cannot be established; never success.

## Evidence baseline

Fork revision: c0e60a502afcdd164b1df377075f9d6bb9150f58. Reference revision: b17508f0b3a995313b14b2f9684f09e6c69dfcac. See [survey](survey.md). No audio, credentials, personal profiles, device addresses or runtime data belong in this public repository.
