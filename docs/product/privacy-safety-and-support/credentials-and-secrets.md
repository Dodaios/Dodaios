---
title: "Credentials and Secrets"
slug: credentials-and-secrets
summary: Understand how credentials are entered, stored, redacted, replaced, and kept out of conversations and documentation.
section: "Privacy, safety, and support"
section_order: 6
order: 2
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [credentials, secrets, api-keys, tokens, privacy, security]
related: [providers-and-api-keys, privacy-and-local-data, control-key, troubleshooting]
---

Credentials are private values that let Dodaios use an account or service on
your behalf. They include API keys, access tokens, OAuth connections, bot
tokens, client secrets, and the Dodaios Control API key.

Enter each credential only in the protected field built for that connection.
After you save it, Dodaios normally returns a configured state or a masked
preview, not the full value. A configured state confirms that Dodaios can read a
credential. It does not prove that the service accepts it.

The Dodaios Control API key is the deliberate display exception. Its dedicated
panel can reveal and copy the full key because you need it to unlock the
browser or connect a local client.

## Before You Start

- Get the credential from the service's official account page or complete the
  sign-in window opened by Dodaios.
- Review the access scopes and any usage charges before you connect.
- Use a trusted Dodaios session. Close screen sharing and keep credentials out
  of screenshots, recordings, and support messages.

## Use the Right Place

| Connection | Safe place in Dodaios | Never put the value here |
|---|---|---|
| Brain, speech, Realtime, or Dodaios-Agent provider | **Settings > API Keys**, under **Agents** or **Live calls** | Chat, voice input, a task, or the configuration file |
| Plugin or messaging channel | **Plugins**, then **Connect**, including the browser sign-in or token field | Plugin descriptions, feedback, screenshots, or source files |
| Command-line tool | **CLIs**, open the tool, then use its login action or **Set API key** | A shell command, command history, or a custom command definition |
| Website login or any other secret your assistant works with | **Settings > Trust and privacy > Vault**, with **Add secret** or **Add login** | Chat text, a memory, or a file in a project |
| Dodaios Control API | **Settings > API Keys > Agents**, on the **Control Key** card (see [Control Key](control-key)) | Chat, docs, issue reports, or an untrusted client |
| MCP server | **Plugins > Add > Custom connector (URL)**, which has a protected sign-in or token field | A literal value in `mcp.json`, including an environment or header value |

> [!warning] A chat box and a password box may look similar, but they have
> different jobs. Never type a credential into a message. When your assistant
> needs one, it opens a secure field in the chat instead; that field saves to
> the vault and never shows the value to the model.

The **MCPs** page can edit `mcp.json`, but it does not have a protected
credential field. A Model Context Protocol (MCP) definition can use a reference
to a credential that already exists in Dodaios's credential store. It must not
contain the literal value. Prefer a plugin or a custom connector. Otherwise,
treat the server as an operator-managed connection.

### Use the Vault

The vault lists every secret you gave your assistant by name and kind, never by
value. Your assistant uses a secret by its name inside commands and never sees
it. A website login is typed by the browser on that site only. To change an
entry, paste a new value with **Replace**. If you already use Bitwarden or
1Password, you can choose it as the source of website logins on the same page.

## Add, Replace, or Remove Access

1. **Open the feature that owns the connection.** Use the table above instead
   of putting every credential into the provider screen.
2. **Enter the value in its protected field.** Password-style fields hide what
   you type by default. Some connections open the service's browser sign-in
   instead.
3. **Save or connect.** Dodaios stores the resulting credential, then returns a
   status rather than the stored value. A provider field can warn about a
   likely key-format mismatch, but the warning does not block the save.
4. **Verify the connection.** Use **Test** beside **Check the key** on a
   provider card, **Save & validate** for an API-key CLI, or the connection
   state shown by a plugin or MCP server.
5. **Replace a credential deliberately.** Create or rotate it at the issuing
   service, select **Replace** on a provider card, save the new value, and test
   it. Reconnect a plugin or CLI through its own connection flow.
6. **Remove access from both sides when needed.** Use **Remove key** on a
   provider card, **Disconnect** for a plugin or a CLI, or the delete control in
   the vault. Then
   revoke the credential in the issuing service's account. Removing Dodaios's
   local copy does not revoke a credential at the service.

Provider-card deletion is fail-closed. It removes the value from the
operating system's credential store, from Dodaios's local file fallback, from
the project `.env` file and from the running app's environment. If any of
these cannot be verified, the app reports a failure and names the store that
kept the key. Unlock the credential store, check that `.env` can be written, and
retry instead of assuming the value is gone. Disconnecting Telegram or Discord
switches the bot off all the same, and removing a plugin you added removes it.

A `credentials.json` that is damaged, that belongs to another account, or that
was left in a project folder which has become read-only stops no deletion. The
key is removed from everything Dodaios reads, and the app names the file, because
it may still hold a copy. **Delete the file** in that message removes it, together
with any other key in it, where the folder allows that.

A `credentials.json` that cannot be read is never replaced, because another
program may only be using it for a moment. Dodaios tries again for half a second,
then refuses to save the new key, names the file and leaves it as it is. A key in
a file that another program holds is not deleted either: the app says so, and you
retry in a moment. Windows does not tell such a file from one of another account.
**Delete the file** makes room for a new one when it stays that way. Only a file
whose content is damaged is put aside, as `credentials.json.unreadable-<time>`, so
that the key you save starts a new one; deleting a key names it until it is gone.

Three current exceptions matter:

- **Telephony** has no page for its authentication token at the moment. A token
  saved earlier stays stored. Revoke it at the phone-service account if you
  need immediate invalidation.
- **The Control API key** cannot be removed. Dodaios creates one on first boot.
  You can replace it with a valid value or regenerate it. Either action
  immediately invalidates the previous key for future authentication.
- A credential that an operator sets as a host environment variable is
  cleared only for the running app and appears as configured again after a
  restart. Clear it through the same deployment mechanism and restart
  Dodaios.

## Shared Provider Credentials

One sign-in or one key per company covers every feature of that provider: live
voice, agents, speech, and the rest.

A key that was saved earlier for one feature only appears under **Separate
keys**. **Use the main key** switches that feature back to the shared one.
Removing a provider's key stops every feature that uses it.

## How Storage Works

The normal path is:

1. **Protected field or browser sign-in** collects the credential.
2. **The operating system's credential store** is used when it works:
   Credential Manager on Windows, Keychain on macOS, or Secret Service on
   Linux.
3. **The feature retrieves the value only when needed.** A provider sends it to
   its service, a CLI receives it for that process, and a plugin or MCP
   connection uses it for its own authenticated request.
4. **The UI receives status, not the stored value.** Provider cards show
   whether a key is saved. Plugin and MCP lists report connection state. The
   Control API key card is the reveal exception.

For normal secret lookup, the source order is the operating-system credential
store, an environment variable, the project `.env` file, and then Dodaios's
local file fallback. Environment variables and `.env` are compatibility inputs;
an in-app save never writes to either one. Deleting a slot in the app does
remove that key's line from `.env`.

If no usable operating-system store exists, or it is locked when you save,
Dodaios uses `credentials.json` in its data directory. The file is restricted to
the account that runs Dodaios where the operating system supports those
permissions, but Dodaios does not encrypt it. This fallback keeps in-app setup
working on a headless Linux server with no Secret Service. A missing or locked
credential store does not prevent Dodaios from starting.

If a failed platform write created a newer file copy, that copy can take
priority over a stale platform copy for the same slot. Environment and `.env`
values still take priority over the file. On the next explicit in-app save,
Dodaios retries the platform store and reconciles the fallback copy when it can.

The Control API key also recognizes a dedicated owner-only `.control_api_key`
fallback. Dodaios writes that file when the general credential backend cannot
store the key, and keeps an existing copy aligned when the key changes. An
operator can also seed the key through its supported environment variable. A key
that is replaced or regenerated in the app outranks that seed, also after a
restart; a new value of the variable takes effect. The app cannot delete the
value at its source, but it takes the variable out of its own environment at
startup, so no program it starts inherits it except its own restart or update,
and keeps an owner-only copy (`.control_api_key.env-seed`) for the CLI of the
same account. Changing or removing the variable replaces or removes that copy at
the next start. If the server that had the variable is still shutting down at that
moment, its value counts until it has ended.

## Backups and Other Devices

Credentials stay on the computer where you saved or connected them. Source
code sync and provider fallback do not copy credentials to another Dodaios
installation. Save the key or reconnect the account separately on each
device.

A backup of the Dodaios data directory can contain the unencrypted local
fallback and the Control API key file. Protect such a backup as carefully as
the original credentials. A backup that contains only project files or an
operating-system credential store may contain only part of the credential
state, so do not rely on it as a portable login backup. Use the issuing
service's recovery or rotation flow when moving to a new device.

## Redaction Is a Safety Net, Not a Vault

Dodaios masks common credential shapes in capped log previews and refuses to
send an email or message that contains something that looks like a secret. It
never stores recognized secrets as memories. Provider, plugin, CLI, and MCP
screens receive status or masked previews rather than full stored tokens.

Provider credential-change events name the storage slot and whether it was set
or deleted; they do not contain the value. Revealing, replacing or regenerating
the Control API key records the action and the requesting client address without
logging the key itself.

These checks are pattern-based. They cannot recognize every private value, and
they do not turn chat, voice, tasks, logs, or documentation into safe
credential-entry surfaces. If a credential appears in any of those places,
assume it may have been exposed: revoke it at the issuing service, create a new
one, and replace it through the correct protected field.

Review diagnostic output before sharing it. A status or error can safely name
a provider, credential slot, or failure category, but an unfamiliar secret
shape may not match the redaction patterns.

## How It Fits Together

| Feature | Relationship to credentials |
|---|---|
| [Providers and API Keys](providers-and-api-keys) | A card stores a dedicated key or uses a compatible shared key. Runtime fallback can choose another ready provider family, but it does not copy credentials between accounts. |
| [Plugins](plugins) | **Connect** stores a pasted token or the result of OAuth sign-in. **Reconnect** repairs expired or revoked access. **Disconnect** deletes Dodaios's local plugin tokens. |
| [MCP Connections](mcp-connections) | MCP servers can resolve placeholders from the credential store at connection time. The current MCP editor is for server definitions, not literal secrets. |
| [CLI Connections](cli-connections) | Dodaios can store an API key and provide it to the launched tool as an environment value for that process. A CLI with its own browser login or config file also owns its logout behavior. |
| [Permissions](permissions) | A credential opens an account connection; permissions decide which tools and operating-system capabilities Dodaios may use. One does not replace the other. |
| [Privacy and Local Data](privacy-and-local-data) | Storage location and service choice determine what stays local and what must travel to an external provider. |
| [Safety and Approvals](safety-and-approvals) | Safety rules can require approval before an action. Possessing a credential does not bypass those checks or grant unlimited authority. |

When a preferred provider is unavailable, Dodaios can use a compatible configured
fallback where that feature supports one. Otherwise, it reports the missing or
rejected connection.

## Check That It Works

1. Open **Settings > API Keys** and select **Agents**.
2. Open an API-key provider that you configured. Confirm that it says **Key
   saved**.
3. Select **Test** beside **Check the key**.
4. Confirm that the result says **Works**.

This verifies that Dodaios can retrieve the credential, reach the selected
service, use the chosen model, and receive a response. A test can make a small
billable provider request.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| **Save failed** or **Keyring write failed** | Dodaios could not complete a verified write to the platform store or local fallback | Check that Dodaios can write to its data directory, unlock the operating-system credential store, and save again in the same protected field. |
| **Credential deletion could not be verified.** | The credential store is locked, unavailable, or retained a copy, or the project `.env` file could not be rewritten | Unlock it and retry. Revoke the credential at the issuing service if access must stop immediately. |
| A removed credential still shows as configured | A shared provider key, a host environment variable (after a restart), or an external CLI login still supplies access | Check **Separate keys** on the provider. Clear or disconnect the original source, restart Dodaios when the source is external, and check again. |
| A saved provider says **Key invalid**, **Out of credits**, or **Rate limited** | Storage worked, but the provider rejected the account or request | Check the official provider account, replace or fund the credential, or activate a ready provider from another compatible family. |
| A plugin says **Reconnect**, an MCP server reports incomplete credentials, or a CLI fails validation | Access expired, required authentication is missing, or the external tool rejected it | Reconnect through that feature's protected flow. The MCPs page has no protected credential form, so do not copy a literal value into `mcp.json`. |

## Next Steps

- Read [Providers and API Keys](providers-and-api-keys) to connect, activate,
  and test the services that power chat, speech, and Dodaios-Agents.
- Review [Privacy and Local Data](privacy-and-local-data) to understand which
  requests stay on your device and which reach a connected service.
- Read [Control Key](control-key) before revealing, replacing, or regenerating
  the Control API key.
- Open [Troubleshooting](troubleshooting) when credential, account, network, or
  app health checks fail together.
