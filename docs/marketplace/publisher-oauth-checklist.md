# Publisher OAuth & Token-Broker Checklist

Master operational runbook for shipping every marketplace plugin under the
[Browser-Auth Standard](browser-auth-standard.md) with zero end-user client
setup, Local-First token storage (OS credential store), and reliable background
refresh.

Companion files:

- [browser-auth-standard.md](browser-auth-standard.md) — binding product contract
- [plugin-auth-audit.md](plugin-auth-audit.md) — observed 7-stage E2E audit matrix
- `dodaios/marketplace/publisher_clients.py` — `SHIPPED_PUBLIC_CLIENT_IDS` and `SHIPPED_TOKEN_BROKERS`
- `dodaios/marketplace/seed_catalog.json` — authoritative catalog auth config

---

## 0. Publisher identity & shared infrastructure prerequisites

Complete once under a single company-owned account (never a personal developer
account) so every consent screen looks consistent and survives team changes:

- [ ] **Publisher account:** dedicated company mailbox (`ops@dodaios.ai`) + 2FA + shared password-manager vault for all developer portals.
- [ ] **Public trust pages on `dodaios.ai`:** Homepage, Privacy Policy (explicitly disclosing local OS keyring storage and stateless token-broker forwarding), Terms of Service, and Support email — required by Google, Microsoft, Meta, Slack, Figma, Zoom, HubSpot, and LinkedIn app reviews.
- [ ] **Consistent app branding:** square PNG/SVG icon, app display name `Dodaios`, identical description across every portal.
- [ ] **Token Broker domain & hardening (`workers/token-broker`):**
  - Keep `https://token.personaljarvis.ai/oauth/*` live as a compatibility alias for existing stored grants (`Tokens.extra["token_broker"]`).
  - Add `https://token.dodaios.ai/oauth/*` as the canonical broker host once DNS/TLS is configured, plus a secret-free `/health` endpoint and synthetic daily uptime alerts.
  - Enforce strict grant validation on every broker route: accept only `authorization_code` (with PKCE `code_verifier` and allowed loopback or broker callback `redirect_uri`) and `refresh_token`. Never store or log tokens.

---

## 1. Wave 1 — Already-shipped families (5 families, 16 plugins)

These five families already ship a public `client_id` in
`dodaios/marketplace/publisher_clients.py`. No end-user developer setup is
needed, but production verification, rebranding, or clean E2E evidence is still
pending.

| Family | Plugins | Shipped flow | Broker route | Remaining publisher work | Expected refresh longevity |
|---|---|---|---|---|---|
| `google` | `gmail`, `google_drive`, `google_calendar`, `youtube_music`, `youtube_studio`, `google_cloud` | Desktop PKCE + broker | `/oauth/google/token` | 1. Rename consent screen from "Personal Jarvis" to "Dodaios". 2. Switch Google Auth Platform audience from **Testing** to **In Production** (removes the hard 7-day refresh expiry). 3. Submit Google OAuth Verification (sensitive: Calendar, YouTube, Cloud; restricted: Gmail `mail.google.com`, Drive `drive` -> requires annual CASA Tier-2 assessment for >100 users). 4. Remove local expert `own` override on maintainer box and run clean 7-stage E2E pass. | Indefinite in Production (revoked only after 6 months idle, password change on Gmail scopes, >100 live tokens, or project-wide revoke). |
| `microsoft` | `outlook`, `onedrive`, `teams`, `sharepoint`, `onenote`, `microsoft_todo`, `azure` | Public Entra PKCE (no secret, no broker) | None | 1. Rename Entra app to `Dodaios`. 2. Complete **Microsoft Partner Network Publisher Verification** (removes the "unverified" warning in consent). 3. Verify `http://127.0.0.1:43891/oauth/callback` across all 7 plugins in a clean 7-stage E2E pass. | Indefinite sliding 90-day window (local 12h keep-alive keeps it warm; enterprise Conditional Access policies may enforce shorter org ceilings). |
| `github` | `github` | Device Flow (no secret, no broker) | None | 1. Rename OAuth App to `Dodaios` with current logo. 2. Run clean 7-stage E2E pass (`connect -> smoke -> reconnect -> restart`). | **Non-expiring** (GitHub OAuth App user tokens do not expire unless revoked or idle 1 year). |
| `slack` | `slack` | PKCE + HTTPS broker callback | `/oauth/slack/token`, `/oauth/slack/callback` | 1. Confirm `SLACK_CLIENT_SECRET` is set in production Cloudflare Worker. 2. Confirm `https://token.personaljarvis.ai/oauth/slack/callback` (and future `dodaios.ai` alias) is registered in the Slack app. 3. Enable **Public Distribution** / submit to Slack Marketplace. 4. Run clean 7-stage E2E pass. | Access token 12h; rotating refresh token stays alive while refreshed regularly (unrotated PKCE refresh tokens cap at 30 days). |
| `figma` | `figma` | PKCE + broker (`client_secret_basic`) | `/oauth/figma/token` | 1. Submit the Figma OAuth app for **Public Review** (currently draft-only for its own team). 2. Run clean 7-stage E2E pass with a non-team account. | 90-day access token + refreshable via broker (`https://api.figma.com/v1/oauth/refresh`). |

---

## 2. Wave 2 — Missing publisher OAuth families (10 families + Shopify draft)

Register these apps in priority order, add any confidential secret to the
Cloudflare Worker (`workers/token-broker`), add the public `client_id` to
`SHIPPED_PUBLIC_CLIENT_IDS` (and broker entry to `SHIPPED_TOKEN_BROKERS` where a
secret or HTTPS callback is required), then run the 7-stage E2E audit.

### 2a. Fast registrations (no lengthy marketplace gate)

#### 1. `gitlab` (`gitlab`)
- **Portal:** `https://gitlab.com/-/user_settings/applications` (or Dodaios GitLab Group -> Settings -> Applications)
- **App type:** Public PKCE application (`Confidential: unchecked`) — **no broker required** when registered as non-confidential PKCE.
- **Redirect URI:** `http://127.0.0.1:3126/oauth/callback`
- **Scopes:** `api`
- **Token endpoint:** `https://gitlab.com/oauth/token`
- **Code wiring:** Move the already-provisioned public `client_id` into `SHIPPED_PUBLIC_CLIENT_IDS["gitlab"]` (note: a local publisher secret already exists on the maintainer machine; verify it is non-confidential before shipping).
- **Refresh longevity:** Access token 2h; refresh token rotates and stays alive indefinitely while refreshed.

#### 2. `x` (`x`)
- **Portal:** `https://developer.x.com/en/portal/projects-and-apps`
- **App type:** OAuth 2.0 App (`Native App` for public PKCE without secret, or `Web App / Confidential` with Basic Auth via broker `/oauth/x/token`).
  - Recommendation: test **Native App (Public PKCE)** first so no broker secret is needed; if X requires confidential auth for the chosen tier, route through `/oauth/x/token` (`client_secret_basic`).
- **Redirect URI:** `http://127.0.0.1:43891/oauth/callback` (or `https://token.dodaios.ai/oauth/x/callback` if X rejects loopback for confidential web apps)
- **Scopes:** `tweet.read tweet.write users.read offline.access`
- **Token endpoint:** `https://api.x.com/2/oauth2/token` (`client_secret_basic` when secret is present)
- **Refresh longevity:** Access token 2h; rotating refresh token lasts up to 6 months per rotation (single-use — never share across two machines).

#### 3. `discord` (`discord`)
- **Portal:** `https://discord.com/developers/applications`
- **App type:** Discord Application with OAuth2 enabled (requires `client_secret` on token exchange -> add broker route `/oauth/discord/token`).
- **Redirect URI:** `http://127.0.0.1:3129/oauth/callback`
- **Scopes:** `identify guilds guilds.members.read connections`
- **Token endpoint:** `https://discord.com/api/oauth2/token` (`client_secret_post`)
- **Broker secret:** `DISCORD_CLIENT_SECRET`
- **Caveat:** Browser OAuth covers identity/guilds; live gateway messaging still requires a bot token via the documented fallback.
- **Refresh longevity:** Access token 7 days; refresh token rotates indefinitely while active.

#### 4. `asana` (`asana`)
- **Portal:** `https://app.asana.com/0/my-apps`
- **App type:** Public OAuth App (`Manage distribution -> Any workspace`).
- **Redirect URI:** `http://127.0.0.1:3119/oauth/callback` — if Asana rejects plain HTTP loopback, switch to HTTPS broker callback `https://token.dodaios.ai/oauth/asana/callback` (same pattern as Slack).
- **Resource indicator (RFC 8707):** `https://mcp.asana.com/v2`
- **Scopes:** `default`
- **Token endpoint:** `https://app.asana.com/-/oauth_token` (`client_secret_post` via broker `/oauth/asana/token` if confidential)
- **Broker secret:** `ASANA_CLIENT_SECRET` (if confidential)
- **Refresh longevity:** Access token 1h; refresh token stays valid indefinitely until revoked.

#### 5. `hubspot` (`hubspot`)
- **Portal:** `https://developers.hubspot.com` (Public App under Dodaios Developer Account)
- **App type:** Public OAuth App (HubSpot requires `client_secret` on code exchange and refresh -> broker route `/oauth/hubspot/token`).
- **Redirect URI:** `https://token.dodaios.ai/oauth/hubspot/callback` (HubSpot requires HTTPS for public apps -> bounce to local port `3128` `/oauth/callback`, same pattern as Slack).
- **Scopes:** `crm.objects.contacts.read crm.objects.companies.read crm.objects.deals.read`
- **Token endpoint:** `https://api.hubapi.com/oauth/v1/token` (`client_secret_post`)
- **Broker secret:** `HUBSPOT_CLIENT_SECRET`
- **Refresh longevity:** Access token 30m; refresh token does not expire unless uninstalled/revoked.

### 2b. Registrations requiring provider app review or extra setup

#### 6. `zoom` (`zoom`)
- **Portal:** `https://marketplace.zoom.us/develop/create` (General App -> User-managed OAuth)
- **App type:** Confidential OAuth app (`client_secret_basic` -> broker route `/oauth/zoom/token` + HTTPS callback `/oauth/zoom/callback` bouncing to local port `43891`).
- **Scopes:** `meeting:read:list_meetings meeting:write:meeting cloud_recording:read:list_user_recordings`
- **Token endpoint:** `https://zoom.us/oauth/token` (`client_secret_basic`)
- **Broker secret:** `ZOOM_CLIENT_SECRET`
- **Review:** Zoom App Marketplace public review required before non-account users can authorize.
- **Refresh longevity:** Access token 1h; refresh token rotates on every refresh and stays valid for up to 15 years if kept rotating.

#### 7. `salesforce` (`salesforce`)
- **Portal:** Salesforce Developer Edition Org -> Setup -> External Client Apps / Connected Apps
- **App type:** OAuth 2.0 External Client App with PKCE enabled (`Require Secret for Web Server Flow` unchecked for public PKCE, or checked + broker `/oauth/salesforce/token`).
- **Redirect URI:** `http://127.0.0.1:43891/oauth/callback` (or broker HTTPS callback)
- **Scopes:** `mcp_api refresh_token`
- **Token endpoint:** `https://login.salesforce.com/services/oauth2/token`
- **Refresh longevity:** Follows each Salesforce org's Connected App refresh policy (default: valid until revoked).

#### 8. `linkedin` (`linkedin`)
- **Portal:** `https://www.linkedin.com/developers/apps`
- **App type:** Confidential OAuth 2.0 app (LinkedIn requires `client_secret` and HTTPS redirect -> broker route `/oauth/linkedin/token` + `/oauth/linkedin/callback` bouncing to local port `43891`).
- **Products to enable:** "Sign In with LinkedIn using OpenID Connect" + "Share on LinkedIn"
- **Scopes:** `openid profile w_member_social`
- **Token endpoint:** `https://www.linkedin.com/oauth/v2/accessToken` (`client_secret_post`)
- **Broker secret:** `LINKEDIN_CLIENT_SECRET`
- **Refresh longevity caveat:** Standard LinkedIn apps issue **60-day access tokens with no refresh token**; 1-year refresh tokens are granted only to approved LinkedIn Marketing/Partner apps. Document this honestly on the plugin card if partner approval is not obtained.

#### 9. `meta` (`meta` — Facebook & Instagram)
- **Current state:** Still `pat_paste` in `seed_catalog.json`; must be upgraded to `oauth_pkce_loopback` (or `hosted` broker flow) to satisfy the browser-auth standard.
- **Portal:** `https://developers.facebook.com/apps/` (Business-type app linked to a verified Meta Business Portfolio)
- **App type:** Confidential HTTPS OAuth app -> broker route `/oauth/meta/token` + `/oauth/meta/callback` (Meta requires HTTPS redirect URIs and `client_secret`).
- **Scopes:** `pages_show_list pages_read_engagement pages_manage_posts instagram_basic instagram_content_publish`
- **Review:** **Meta Business Verification + Meta App Review** (screencast + privacy policy + data deletion callback URL) required for public users.
- **Token exchange bonus:** The broker can exchange short-lived user tokens for long-lived tokens (60 days) and derive **non-expiring Page access tokens** once approved.

#### 10. `shopify` (currently in `dodaios/marketplace/drafts/shopify/`)
- **Portal:** `https://partners.shopify.com` (Shopify Partner App)
- **App type:** OAuth + PKCE against `https://setup.shopify.com/oauth/authorize` / `https://setup.shopify.com/oauth/token` with RFC 8707 `resource=https://setup.shopify.com/mcp`.
- **Redirect URI:** `http://127.0.0.1:3130/oauth/callback` (or HTTPS broker callback `/oauth/shopify/callback` if Shopify requires HTTPS for public apps)
- **Scopes:** `read_products,read_orders,read_customers,read_discounts` (comma-joined)
- **Broker secret:** `SHOPIFY_CLIENT_SECRET` (if confidential)
- **Release rule:** Keep in `drafts/` until the shared app is provisioned and passes all 7 E2E stages.

---

## 3. Wave 3 — Hosted MCP DCR plugins (18 shipped + 25 drafts)

These 18 shipped plugins use OAuth 2.1 Dynamic Client Registration (`hosted_mcp_oauth_dcr`)
and need **no publisher OAuth app registration**:

`airtable`, `apollo`, `atlassian` (PASS), `aws`, `buffer` (PASS), `cal_com`,
`canva`, `clickup`, `cloudflare`, `dropbox`, `granola`, `higgsfield`, `linear`,
`notion`, `stripe`, `supabase`, `todoist`, `vercel`.

Operational tasks for this group:

- [ ] Run a clean 7-stage E2E journey for the remaining 16 `BLOCKED` DCR plugins (recording real read-only actions in `docs/marketplace/plugin-e2e-audit.json` and promoting `acceptance` from `"preview"` to `"verified"`).
- [ ] Re-test `vercel` after the DCR `offline_access` fix in `dodaios/marketplace/auth/oauth_dcr.py` to confirm Vercel now returns a `refresh_token` instead of expiring with `refresh_missing`.
- [ ] Monitor long-term refresh stability on `notion`, `cloudflare`, and `higgsfield`. If a hosted MCP server aggressively expires ephemeral DCR clients, evaluate switching that plugin to a publisher-registered OAuth app (for example, Notion's standard OAuth integration issues non-expiring tokens).
- [ ] Add a scheduled daily canary job that fetches every DCR `discovery_url` and asserts HTTP 200 + valid RFC 9728 / RFC 8414 JSON so provider metadata changes surface before users hit them.

---

## 4. Wave 4 — Hard provider ceilings & documented exceptions (5 plugins)

| Plugin | Auth mode | Why no shared publisher OAuth app applies | Policy / UX decision |
|---|---|---|---|
| `spotify` | `oauth_pkce_loopback` (`http://127.0.0.1:3125/callback`) | Since 2026-02-11, Spotify caps Development Mode apps at **5 users** and restricts Extended Quota Mode to large commercial orgs; refresh tokens also have a hard **6-month ceiling** ([spotify-oauth-setup.md](spotify-oauth-setup.md)). | Keep documented as a provider-imposed BYO-client exception (or hide from the default one-click storefront) unless Extended Quota is approved. |
| `home_assistant` | `instance_browser` | Each user runs their own Home Assistant server; Dodaios uses the official IndieAuth-style browser login against the user's instance URL. | Standard-compliant as-is; needs clean 7-stage E2E pass against a test instance. |
| `telegram` | `pat_paste` | Telegram Bot API authenticates bots solely via `@BotFather` tokens; there is no OAuth flow for bots. | Documented provider exception; needs clean E2E pass with a test bot. |
| `agentmail` | `pat_paste` | AgentMail currently offers console API keys only, no OAuth authorization server. | Documented provider exception; revisit if AgentMail ships OAuth/DCR. |
| `amd_gpu` | `local` | Local Linux AMD SMI telemetry; no remote account or credentials. | No login required; needs Linux AMD hardware E2E pass. |

---

## 5. Cloudflare Token Broker route & secret inventory

Summary of routes on `https://token.dodaios.ai/oauth` (aliased from
`https://token.personaljarvis.ai/oauth` during migration):

| Family | Token route | HTTPS bounce callback | Worker secret(s) | Status |
|---|---|---|---|---|
| `google` | `/google/token` | *(loopback allowed by Desktop client)* | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Live (verify Production audience) |
| `slack` | `/slack/token` | `/slack/callback` -> `127.0.0.1:3118` | `SLACK_CLIENT_ID`, `SLACK_CLIENT_SECRET` | Live (verify public distribution) |
| `figma` | `/figma/token` (token + `/v1/oauth/refresh`) | *(loopback allowed)* | `FIGMA_CLIENT_ID`, `FIGMA_CLIENT_SECRET` | Live (pending Figma public review) |
| `discord` | `/discord/token` | *(loopback allowed)* | `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` | Planned |
| `asana` | `/asana/token` | `/asana/callback` -> `127.0.0.1:3119` *(if loopback rejected)* | `ASANA_CLIENT_ID`, `ASANA_CLIENT_SECRET` | Planned |
| `hubspot` | `/hubspot/token` | `/hubspot/callback` -> `127.0.0.1:3128` | `HUBSPOT_CLIENT_ID`, `HUBSPOT_CLIENT_SECRET` | Planned |
| `zoom` | `/zoom/token` | `/zoom/callback` -> `127.0.0.1:43891` | `ZOOM_CLIENT_ID`, `ZOOM_CLIENT_SECRET` | Planned |
| `linkedin` | `/linkedin/token` | `/linkedin/callback` -> `127.0.0.1:43891` | `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET` | Planned |
| `meta` | `/meta/token` | `/meta/callback` -> `127.0.0.1:43891` | `META_CLIENT_ID`, `META_CLIENT_SECRET` | Planned |
| `x` | `/x/token` *(only if confidential)* | *(loopback or `/x/callback`)* | `X_CLIENT_ID`, `X_CLIENT_SECRET` *(if confidential)* | Planned (test Public PKCE first) |
| `salesforce` | `/salesforce/token` *(only if confidential)* | *(loopback or `/salesforce/callback`)* | `SALESFORCE_CLIENT_ID`, `SALESFORCE_CLIENT_SECRET` *(if confidential)* | Planned (test Public PKCE first) |
| `shopify` | `/shopify/token` *(if confidential)* | `/shopify/callback` -> `127.0.0.1:3130` *(if loopback rejected)* | `SHOPIFY_CLIENT_ID`, `SHOPIFY_CLIENT_SECRET` | Planned (draft) |

---

## 6. Release qualification checklist (per plugin)

Before promoting any plugin from `"preview"` to `"verified"` in `seed_catalog.json`:

1. **Zero manual setup:** fresh install / clean credential store connects with Connect -> Browser -> Approve -> Connected (no client ID, no secret, no token paste).
2. **Real read-only smoke action:** execute one side-effect-free tool call and verify real data returns (`real_action: true` in `plugin-e2e-audit.json`).
3. **Refresh check:** verify a refresh token is stored (or the provider issues non-expiring tokens like GitHub) and `refresh_expires_at` is absent (not Testing-mode capped).
4. **Lifecycle check:** disconnect -> reconnect -> restart Dodaios -> verify plugin stays connected and usable.
5. **Contract gate:** run `python scripts/ci/check_plugin_auth_contract.py --require-e2e-pass` and confirm exit code `0`.
