---
title: "Connect Home Assistant"
slug: connect-home-assistant
summary: Connect a self-hosted Home Assistant through its MCP server, protect its long-lived token, and know which actions run without asking.
section: "Extend and automate"
section_order: 5
order: 10
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [home-assistant, plugins, smart-home, access-token, safety, self-hosting]
related: [plugins, skills, workflows-and-commands, credentials-and-secrets]
---

Home Assistant runs your smart home on a server of your own. Your assistant can
read device states and request changes there through a **custom connector**: you
give Dodaios the address of Home Assistant's Model Context Protocol (MCP) server and
sign in once.

> [!info] Version 7.0 removed the built-in Home Assistant plugin and its skill from
> the catalog. If you connected it in version 6, delete its long-lived token in Home
> Assistant and set up the connection below.

## Before You Start

- Turn on the **Model Context Protocol Server** integration in Home Assistant, and
  keep Home Assistant up to date. Its documentation names the address, normally your
  server address followed by `/api/mcp`.
- Decide in Home Assistant what that server may expose, and choose the least you
  need. Dodaios can use every tool the server offers.
- Confirm that the computer running Dodaios can reach the address. A device name
  that works in your browser may not resolve inside a container or across a VPN.
- Treat a long-lived token as a password that Dodaios does not renew. Enter it only
  in the protected field, never in chat, voice, skills, or screenshots.

## Connect Home Assistant

1. Open **Plugins**, select **Add**, and choose **Custom connector (URL)**.
2. Enter a name, such as `Home Assistant`, and the address under **MCP server URL**.
   Then select **Continue**. Dodaios checks the server and how it signs in.
3. If a browser page opens, sign in to Home Assistant and approve the access.
4. If Dodaios says that new apps cannot register themselves, open **Advanced
   settings**, choose **Access token**, and select **Continue** again. Create a
   long-lived access token in your Home Assistant profile under **Security**, paste
   it into the token field, and select **Connect**.
5. Open **Manage installed plugins** and confirm that the entry shows **Connected**
   and **Live**.

**Connected** means a credential is saved. **Live** means the tools can be called.
Neither proves that every device is online.

## Know Which Actions Ask First

Tools of a custom connector use the **monitor** level. Dodaios records each call and
does not ask before it, so a request can switch a device at once. Set the limits in
Home Assistant: expose only devices whose change you can undo, and leave locks,
garage doors, and alarms out unless you accept that.

The Plugins card has no Enable or Disable action. The skill switch is only a
routing preference. Use **Remove** to stop local access, then delete the token
in Home Assistant for complete revocation. Remove and reconnect to replace the
address, account, or token.

## Read and Control Your Home

Name the room or device clearly. Without asking first, the connector can read:

- entities by room, type, or name, plus areas, floors, labels, and devices;
- one entity's state, all its attributes (credentials removed), and when it
  last changed;
- the services each integration offers and their fields;
- state history and the logbook for up to seven days back;
- automation, script, and scene definitions and their run traces;
- repair issues, the system log, a configuration check, dashboards,
  calendars, backups, a rendered template, and an overview of the installation
  (version, integrations, counts, without coordinates or addresses).

After you approve each one, it can:

- call a service, such as changing a light, switch, thermostat, cover, lock,
  or scene;
- create, change, or delete an automation, script, or scene that was made in
  the Home Assistant UI (YAML-defined ones stay read-only); and
- start a backup.

Available changes depend on that entity's Home Assistant services. The skill
finds the entity first, checks the service's fields, prefers one device over an
area, and reports what Home Assistant says actually changed. It does not edit
dashboards, restore backups, add or remove integrations, manage users, or show
camera images.

Reads are **Safe**; every change is **Ask** because it can physically affect a
home or its future behavior. Approve only the expected device, room, and
change, and read a proposed automation before saving it. Safety rules can block
an action; a deliberate allowlist can reduce prompts. Home Assistant account
permissions remain the outer boundary: traces, logs, templates, the
configuration check, backups, and definition edits need an administrator's
token, and a non-admin token gets a clear refusal for them.

## Protect the Network and Your Privacy

Prefer HTTPS with a certificate the Dodaios computer trusts. Dodaios accepts plain
HTTP only for a server on this computer or your local network, because HTTP sends the
token and your home data without encryption. An address without a scheme uses HTTPS.

Requests go from the Dodaios computer straight to your server, and the token stays in
your system's credential store. The device states that come back become context for
the model that answers. A hosted model therefore processes them, even though Home
Assistant runs at home.

To end the access, open the plugin, select **Disconnect**, and confirm with
**Remove**. This deletes the saved credential in Dodaios. Also delete the token in
Home Assistant, because Dodaios cannot revoke it there.

## How It Fits Together

| Related feature | Relationship to Home Assistant |
|---|---|
| [Plugins](plugins) | Holds the connection, its state, and its removal. A custom connector appears under **Yours**. |
| [Skills](skills) | No Home Assistant skill ships with Dodaios. Write your own when you want a fixed way of working, such as an evening routine. |
| [Workflows and App Commands](workflows-and-commands) | Explains the limits of scheduled steps before you plan automation around your home. |
| [Credentials and Secrets](credentials-and-secrets) | Explains where the token is stored and why removing it here and revoking it in Home Assistant are separate steps. |

A request goes from the conversation to the live tool, through the safety check, to
your server, and back with the state Home Assistant reports.

## Check That It Works

1. Confirm **Connected** and **Live** under **Manage installed plugins**.
2. Ask a question about one known device and mention Home Assistant by name.
3. Confirm that the answer contains the current state, not a general explanation.
4. Ask for one change you can undo, on a single device, and check it in Home
   Assistant itself.

## Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| **Could not reach Home Assistant** during Connect | Wrong address, stopped server, blocked port, VPN, container, or local-name resolution | Open the same address from the app host, fix its route or name, then connect again. |
| Certificate or TLS error | The certificate is expired, untrusted, or does not match the address | Repair the certificate or trust chain; do not switch to public HTTP as a shortcut. |
| Token rejected or HTTP 401 | The token is mistyped, deleted, or belongs to the wrong server | Create a new long-lived token for the dedicated account and reconnect. |
| **Connected** but no **Live** badge | The running app has not exposed the shipped native tool | Confirm the app is current, restart it, and reconnect if the badge remains absent. |
| Device cannot be found | Its entity was renamed, removed, or the request was ambiguous | Ask for a narrow list by device type, then retry with the friendly room and device name. |
| Read works but a change fails | The user lacks permission or that entity does not offer the requested service | Check the account and entity in Home Assistant; choose an action it exposes. |
| "Needs an administrator token" | Traces, logs, backups, and definition edits require an admin account | Keep the non-admin token and use the Home Assistant UI for those, or connect an admin token knowingly. |
| It works on desktop but not headless | The headless host cannot reach the home LAN or resolve its local name | Give that host a secure network route and a resolvable server address. |

## Next Steps

- Read [Plugins](plugins) for connection states and other ways to add a service.
- Read [Safety and Approvals](safety-and-approvals) to see what **monitor** means.
- Use [Credentials and Secrets](credentials-and-secrets) when you replace or revoke
  the token.
