---
title: "Plugins"
slug: plugins
summary: "Connect packaged capabilities, understand sign-in and health states, and see how plugins can expose tools and skills."
section: "Extend and automate"
section_order: 5
order: 3
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [plugins, connections, marketplace, oauth, mcp, skills]
related: [skills, mcp-connections, providers-and-api-keys, credentials-and-secrets]
---

Plugins connect Dodaios to services you already use, such as code hosting,
project, and messaging tools. After you connect one, Dodaios can use the
capabilities that service makes available for a relevant request.

This page covers the services in the **Plugins** view. Dodaios also uses
packaged entry points for components such as speech, Brain providers, channels,
and tools. Those components are installed with Dodaios and are not managed from
this view.

The built-in catalog is packaged with Dodaios. Connecting one of its plugins
saves access to the listed service; it does not download an extension from the
internet. Plugins you add yourself or from the community appear separately,
under **Yours**.

## Browse the Current Catalog

The packaged catalog focuses on developer tools. It contains 17 plugins in six
categories:

| Category | Services |
|---|---|
| **Home & Devices** | AMD GPU Status |
| **Lists & Tasks** | Atlassian (Jira & Confluence) |
| **Messaging** | Slack, Discord, Telegram |
| **Knowledge & Reading** | Notion |
| **Media & Creativity** | Figma |
| **Developer** | GitHub, Vercel, Supabase, Linear, Stripe, Cloudflare, AWS, Microsoft Azure, Google Cloud, GitLab |

Only Atlassian has passed a recorded end-to-end check so far. Treat the others
as previews: signing in may still need extra steps.

Categories only organize the list. Each service has its own account,
permissions, connection method, and availability requirements.

> [!info] Version 7.0 removed the older marketing, music, mail, and
> productivity plugins from the built-in catalog, including Gmail, Google
> Calendar, Google Drive, and Home Assistant. Plugins you added yourself or
> from the community stay in place.

## Add a Plugin That Is Not Built In

Open **Plugins**, select **Add**, and choose one of these:

| Choice | Use it for |
|---|---|
| **Custom connector (URL)** | Any remote Model Context Protocol (MCP) server you trust, by its address. Dodaios detects whether it needs a browser sign-in, an access token, or no sign-in. |
| **Upload plugin folder** | A plugin package you have as a folder |
| **Custom APIs** | A service that has an API key but no MCP server. Enter its name and key; Dodaios looks up the available actions. |
| **From the community marketplace** or **Open the Marketplace** | Plugins and skills published by other people |

Community entries are not reviewed by the Dodaios team. Read **What's inside**
and the address or command an entry uses before you install it. Installing does
not connect anything yet; you still sign in afterwards.

## Understand the Plugin States

| What you see | What it means | What to expect |
|---|---|---|
| **Built in** | The plugin ships in the packaged catalog | You can search by name and open a category's full list |
| **Yours** | You added the plugin by address, folder, or community install | You can connect it or remove it completely |
| **Installed** | A saved connection exists or its status needs attention, or you added the plugin | It stays in the sidebar list and under **Manage installed plugins** so you can reconnect or remove it |
| **Connected** | A saved access grant is not marked for reauthorization | The credential is present, but an action tool may still be unavailable |
| **Live** | The plugin has a callable action tool in the current session | Dodaios can offer that tool when your request is relevant |
| **Reconnect needed** | The service rejected or revoked the saved grant | Run the connection flow again |
| **Error** | Dodaios could not read the saved connection normally | Reconnect first, then check the service if the error returns |

Telegram and Discord act as message channels rather than action tools. They
can work without a **Live** badge, so test them by sending a message from the
account you allowed during setup.

## Before You Start

- Have an account for the service you want to connect. The service may charge
  for its own plan or restrict connections through an administrator.
- Decide what Dodaios should be allowed to read or change. Choose the smallest
  useful permission set on the service's consent or token page.
- Keep service credentials separate from Brain provider credentials. A Brain
  provider answers your requests; a plugin gives Dodaios access to another
  service.
- Some browser sign-ins need an OAuth client, a registration that identifies
  the app to the service. If Dodaios does not ship one for that service, the
  dialog says so: create one in the service's developer console, or use **Paste
  a token instead** where the dialog offers it.

> [!warning]
> Enter a service credential only in the plugin's protected connection dialog.
> Never paste it into chat, speak it, or include it in a screenshot.

## Connect a Plugin

1. Open **Plugins** from the sidebar or from **Settings**, then search for the
   service by name or open a category. Select a plugin to see its access,
   tools, and, under **Technical details**, its sign-in method.
2. Select **Connect**. Dodaios opens the matching connection flow.
3. Complete the steps shown for that method. The current packaged catalog uses
   these methods:

   | Method | Current services | What you do |
   |---|---|---|
   | **One-Click** | Vercel, Supabase, Notion, Linear, Stripe, Cloudflare, Atlassian, and AWS | Authorize Dodaios on the service's browser page, then return to the app while it finishes connecting. |
   | **Browser Login** | Slack, Discord, Microsoft Azure, Google Cloud, GitLab, and Figma | Enter your OAuth client in the dialog when needed, continue in your browser, and approve the requested access. OAuth is the standard browser-based authorization flow. |
   | **Device Flow** | GitHub | Copy the code from the dialog, open GitHub, and enter the code there. |
   | **Access Token** | Telegram | Create a bot token at the service and enter it in the protected field. Dodaios validates it before saving it. |
   | **Local device** | AMD GPU Status | Nothing to sign in to; it needs supported hardware on this computer. |

   GitHub, Vercel, Supabase, Stripe, Discord, GitLab, and Figma can also accept
   an access token when browser sign-in is not available.
4. If a browser does not open, use **Copy link** in the dialog and open the link
   in your browser. Keep the dialog open while Dodaios waits for the service.
5. Return to **Plugins** and look for **Connected**. Action plugins also show
   **Live** when their tools are ready. Dodaios normally adds the tools to the
   running session without an app restart.

For a channel plugin, use the recommended owner lock when the dialog offers
it. Enter your numeric service user ID so the bot accepts commands only from
that account. Leaving it blank can allow the first person who messages the bot
to claim access.

### Review Access Before Approving

The plugin page gives a description, its access, and its tools, but it does not
list every requested scope. The service's consent page or token settings are
the authoritative permission review.

Cancel the flow if the requested access is broader than you expect. When a
service offers read-only or repository-, workspace-, or folder-specific
access, prefer that narrower option unless your task needs writes.

## Manage a Connection

### Reconnect or change settings

Use **Reconnect** when a plugin says **Reconnect needed** or **Error**. An
amber dot on your name in the sidebar points to it as well. Dodaios runs the same
connection method again. Refreshable browser connections are renewed in the background when the
service allows it; a revoked grant still requires you to reconnect.

There is no separate **Configure** action. Reconnect the plugin to replace its
token, account, or channel owner lock. **Use your own OAuth client (advanced)**
under **More actions** changes the OAuth client.

### Refresh, update, and restart

**Refresh catalog** asks the backend for the catalog and connection states
again. It does not repair a connection, reload a tool, or install an update.

Built-in plugin definitions and connection support arrive with Dodaios updates.
A built-in plugin has no **Install**, **Enable**, **Disable**, **Update**,
**Configure**, or **Test** action. Connecting grants access and makes a tool or
channel available. Disconnecting stops that access. Update Dodaios to receive a
newer packaged connector.

Saved connections survive an app restart. Action tools are refreshed in the
running session after a connect or removal. Telegram and Discord also try to
reload immediately, but a saved channel change can require the next app start
if the live channel manager or an optional channel dependency is unavailable.

### Disconnect or remove

Open the plugin and select **Disconnect**, review **Remove _service_?**, then
choose **Remove**. Dodaios deletes that plugin's stored credentials and removes
its tools from new requests. An OAuth client that you entered separately can
remain available for other plugins in the same service family. A plugin you
added yourself also offers **Remove** under **More actions**, which deletes the
plugin itself.

Removing a plugin from Dodaios does not necessarily revoke the authorization
record held by the service. For complete revocation, also open the service's
account security or connected-app settings and revoke Dodaios or the token
there.

### Use the CLI

Marketplace routes also have `dodaios marketplace` commands. The command-line
interface can list connections, start and poll browser authorization,
disconnect a plugin, and browse, install, or remove community entries. Run
`dodaios marketplace --help` to see the current commands. Use the protected
**Plugins** dialog for service credentials.

## Platform and Provider Support

The packaged service catalog and its HTTP-based action tools run on Windows,
macOS, and Linux. The built-in plugins use hosted HTTP servers or tools that
ship with Dodaios, so they do not require Docker or Node.js. Desktop browser
authorization uses a local callback and works when the browser and Dodaios run
on the same computer. AMD GPU Status needs a supported AMD graphics card.
Discord needs the channel dependency included in the standard full install.

The catalog and marketplace routes also load on a headless Linux server.
Browser authorization on a remote server needs an operator-configured public
HTTPS callback. The **Plugins** view does not currently provide a setting for
that callback. Without it, use a desktop instance for the browser connection
or an access-token connection where the service offers one.

A plugin connection is separate from the selected Brain provider. Calling an
action still needs a Brain path that supports tools, a reachable service, and
the permissions granted by that service. Dodaios does not treat one service as
a fallback for another.

## How It Fits Together

| Related feature | Relationship to a plugin |
|---|---|
| **Skills** | Most action plugins have a paired skill that teaches Dodaios when and how to use the service. It does not contain the credential or create the connection. A message channel such as Telegram can work without an action-tool skill. |
| **MCP connections** | Many plugins use Model Context Protocol (MCP) to expose service tools. Manually added MCP servers are managed separately, and some plugins use a native tool or a message channel instead. |
| **API Keys** | Brain provider keys choose the service that reasons about your request. Plugin sign-in authorizes the external service on which Dodaios may act. |
| **Permissions and safety** | The service's scopes set the outer access boundary. Most marketplace MCP tools use the **monitor** tier, which records the action without asking first; AWS, Microsoft Azure, Google Cloud, GitLab, and Figma tools use **ask**. Outside Bypass, paying, deleting for good, and a first message to someone new ask at either tier. Native plugin tools can use a stricter tier, and blacklist rules can block an action. Whether an ask-level call shows a card also depends on the chat's permission mode. A connection badge does not mean every call will ask for approval. |
| **Dodaios-Agents** | For longer work, a Dodaios-Agent can receive only the connected tools relevant to that mission through a short-lived grant. The worker does not receive the stored credential itself. |

A typical action request follows this path:

1. You name a service or ask for work that clearly matches it.
2. Its paired skill and live tool definitions help Dodaios recognize the right
   capability.
3. Dodaios offers relevant live tools and applies the safety rules for the
   proposed action.
4. The plugin sends the allowed request to the service and returns the result
   to the conversation or Dodaios-Agent mission.

If one plugin is unavailable, Dodaios keeps other connected capabilities
running. The step that needs the unavailable service can still fail or require
you to reconnect; Dodaios does not silently substitute an unrelated service.

## Check That It Works

There is no generic **Test** button, so use one small observable request:

1. Connect an action plugin and confirm under **Manage installed plugins** that
   it shows **Connected** and **Live**.
2. Ask for a small read-only result and name the service, such as asking Dodaios
   to list a few recent items from it.
3. Confirm that Dodaios returns service data rather than a setup prompt. If an
   approval appears, review the proposed action before allowing it.

For Telegram or Discord, send a simple test message from the allowed account.
A reply confirms the channel even though the plugin does not show **Live**.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| **Backend unreachable** or an empty catalog | The interface cannot reach the local Dodaios service | Wait for Dodaios to finish starting, then choose **Refresh catalog**. Restart the app only if other views are also unavailable. |
| A plugin you used before is missing | Version 7.0 removed many non-developer plugins from the built-in catalog | Add the service with **Custom connector (URL)** or **Custom APIs** if it offers an MCP address or an API key |
| No browser page opens | The desktop shell or browser blocked the automatic open | Use **Copy link** in the connection dialog, open the link in your browser, and leave the dialog open. |
| The dialog says browser sign-in is pending publisher setup | That service needs a client registered to your own account | Reopen the plugin, use **Use your own OAuth client (advanced)**, and enter the values created in the service's developer console. Do not put them in chat. |
| **Connected** appears without **Live** on an action plugin | The grant was saved, but no callable tool loaded | Wait for startup to finish, then choose **Refresh catalog** to reread the status. If it remains unchanged, reconnect and check the service's status and permissions. |
| **Reconnect needed** keeps returning | The service revoked the grant, the consent app is still temporary, or an administrator blocked it | Reauthorize with the intended account and review the provider's connected-app or administrator settings. |
| A channel is connected but does not reply | Its live reload failed, its runtime dependency is missing, or the sender is not allowed | Confirm the standard full install is present, send from the owner account, and restart Dodaios once. Reconnect if it still does not reply. |
| Browser authorization on a remote server never completes | The provider cannot reach a callback on the Dodaios server | Use a desktop instance for the connection, or ask the server operator to configure a public HTTPS callback. |

## Next Steps

- Read [Skills](skills) to understand the instructions that help Dodaios choose
  a connected capability at the right time.
- Use [MCP Connections](mcp-connections) when you need to add and inspect a
  server that is not packaged as a plugin card.
- Compare [Providers and API Keys](providers-and-api-keys) to keep reasoning
  providers separate from service connections.
- Review [Credentials and Secrets](credentials-and-secrets) to learn where
  Dodaios stores sensitive values and how to remove them safely.
