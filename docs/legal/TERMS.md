# Dodaios — Terms of Use & Disclaimer (v1.2)

Dodaios (called Personal Jarvis until October 2026) is free, open-source software
maintained by **Ruben Lütke** (`contact@dodaios.ai`). <!-- i18n-allow -->

These terms distinguish between (a) the Dodaios open-source software itself, which is
licensed to you free of charge under the [Apache License, Version 2.0](../../LICENSE),
and (b) optional third-party services and the optional project-run OAuth broker that you
may choose to connect. By using Dodaios, you acknowledge and agree:

1. **Open-source license vs. connected services.** Your rights to use, modify, and
   redistribute the Dodaios software are governed by the Apache License, Version 2.0
   (`LICENSE`) and the attributions in `NOTICE`. Third-party AI models, voice engines,
   coding agents, plugins, and external APIs are separate services not provided by this
   project.
2. **Your responsibility.** You alone are responsible for how you configure and use this
   software and for complying with the laws that apply to you.
3. **Activation word & trademarks.** Dodaios is the software project's name; the
   assistant name and activation ("wake") word you choose are your own local
   configuration. You choose your own activation word and are solely responsible for
   ensuring it does not infringe any trademark or other third-party rights. We provide
   informational trademark-register links to help you check; they may be incomplete or
   out of date and are not a substitute for your own review.
4. **No affiliation.** This project is independent and is not affiliated with, endorsed
   by, or sponsored by Marvel, Disney, Amazon, Apple, Google, Microsoft, Meta (including
   WhatsApp), Samsung, OpenAI, Anthropic, xAI, GitHub, Cursor (Anysphere), Cognition AI
   (Devin), Moonshot AI, Zhipu AI / Z.ai, DeepSeek, OpenRouter, NVIDIA, Slack, Figma,
   Notion, Linear, Dropbox, Spotify, YouTube, Home Assistant, or any other AI, voice, or
   service provider it connects to, nor by any other rights holder whose products or
   characters may share a name with a word you choose. "Dodaios" is an unregistered
   trademark of Ruben Lütke, maintainer of the Dodaios project; see <!-- i18n-allow -->
   [`TRADEMARK.md`](TRADEMARK.md).
5. **Local storage & external processing.** Dodaios runs on the computer or server where
   you install it and stores working data (chats, memory, documents, settings) locally.
   Remote AI, voice, plugin, messaging, and other connected features transmit only the
   data needed for those features to the services you configure.
6. **Optional project OAuth broker (Google, Slack, and Figma).** The shipped sign-in
   clients for **Google, Slack, and Figma** can optionally use the project-run Dodaios
   OAuth broker at `token.personaljarvis.ai` (a hostname kept from the project's former
   name), hosted on Cloudflare, for OAuth token exchange and refresh. When you use this
   broker, it receives authorization codes, PKCE verifiers, client and redirect
   information, and refresh tokens, and forwards provider token responses (and browser
   callbacks where required, such as for Slack and Figma). The broker processes these
   codes, refresh tokens, and provider token responses **ephemerally in memory only** to
   complete the token exchange or refresh and does not persistently store OAuth tokens or
   request payloads. Because the broker runs on Cloudflare infrastructure, standard
   network-edge transport metadata is handled by Cloudflare under its operational
   practices. Using the project broker is optional: you can always bring your own OAuth
   client credentials (BYO) to authenticate directly with the provider without routing
   authentication through the project broker.
7. **Third-party services.** When you connect external services (such as AI provider
   subscriptions, API keys, coding-agent CLIs, or plugins), your use of those services is
   governed solely by their own terms and privacy policies. Your accounts, credentials,
   provider compliance, and any resulting costs are your sole responsibility.
8. **Voice & recording.** Dodaios can capture microphone audio and, when explicitly
   requested, screen context. You are responsible for using recording and capture
   features lawfully, including obtaining any notice or consent required where you live
   or work.
9. **No legal, tax, financial, or medical advice.** Dodaios and its AI-assisted features
   (including summaries, drafts, document generation, and life-admin deadline reminders)
   are provided for general informational and productivity purposes only. Dodaios does
   not provide legal, tax, financial, or medical advice. You must independently verify
   all statutory, contractual, tax, financial, and medical deadlines, obligations, and
   third-party provider terms before relying on or acting on any output.
10. **Liability & warranty.**
    - **Unlimited mandatory liability.** Nothing in these terms or the Apache-2.0 license
      excludes or limits liability for willful intent, gross negligence, injury to life,
      body, or health, fraudulent concealment of a defect, an expressly assumed guarantee
      of quality, or any mandatory statutory liability (in particular under the German
      Product Liability Act, ProdHaftG).
    - **Free open-source software.** Subject to the preceding paragraph, Dodaios is
      provided free of charge without warranty as open-source software. To the extent
      permitted by applicable statutory law (including the statutory provisions governing
      gratuitous provision under Sections 521, 523, and 524 of the German Civil Code,
      BGB, and Section 309 No. 7 BGB), liability of the maintainer and contributors for
      slight negligence and warranty claims for defects is excluded.
    - **Third-party services.** The maintainer and contributors are not responsible for
      the availability, accuracy, pricing, or terms of third-party services you connect.
11. **Language & statutory rights.** The English version of these terms is the reference
    text; any translation is provided for convenience only. Nothing in these terms limits
    or waives mandatory statutory consumer or user rights under applicable local law
    (including EU and German law).
12. **Maintainer & contact.** Maintained by Ruben Lütke. Questions, legal notices, or <!-- i18n-allow -->
    trademark inquiries may be sent to `contact@dodaios.ai`.

Accepting records the version and date locally so you don't see this again.
