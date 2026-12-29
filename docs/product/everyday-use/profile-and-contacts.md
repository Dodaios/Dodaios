---
title: "Profile and Contacts"
slug: profile-and-contacts
summary: "Keep your own preferences and the people you mention organized, and understand how both support more relevant conversations."
section: "Everyday use"
section_order: 2
order: 7
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [profile, contacts, personalization, privacy]
related: [instructions-and-persona, wiki-and-memory, privacy-and-local-data]
---

Use **Profile** for facts and preferences about you. Use **Contacts** for people
your assistant may recognize, message, or call. The memory page replaces neither.

## Choose the Authoritative Place

| Place | What belongs there | Important boundary |
|---|---|---|
| **Profile** | Your name, languages, devices, communication and work style, values, and feedback preference | Authoritative for these structured preferences |
| **Contacts** | Another person's name, aliases, relationship, emails, phones, postal address, and short note | Managed through your assistant or the `dodaios contacts` commands; the app has no Contacts page |
| **Memory** | Short sentences about you, people, projects, and decisions | They can overlap with Profile but do not rewrite it |

Profile language fields do not change the app's language or voice settings.
Your photo is shown in Profile, but is not an identity check or conversation
context.

## Update Your Profile

1. Select your name at the bottom of the sidebar. **Settings** opens on
   **Profile**.
2. Open **What Dodaios knows about you** at the top right. The panel holds four
   groups: **About you**, **How Dodaios talks to you**, **How you work**, and
   **What matters to you**. The labels use your assistant's name.
3. Choose **Edit** beside a filled field, or **Add** for an empty one, enter the
   value, and save it.
4. Remove values or list items when they are no longer correct.
5. Choose the image or **Upload photo** to add, change, or remove a photo.

You can ask your assistant in chat or voice to remember a durable fact, such as
how you prefer to be addressed. Verify important changes in Profile. Temporary
requests and selected sensitive categories are not saved there; the list is
under **Memory and privacy > Only when you ask**.

> [!warning] **Memory and privacy > Profile file** opens an advanced editor for
> the complete `USER.md` profile. A malformed structured header can make the
> profile details appear empty. Prefer the normal field editors.

## Add, Edit, and Delete Contacts

The app has no Contacts page. Ask your assistant to save, change, or look up a
contact, for example "save Laura's email address" or "add Christoph's phone
number". An exact name or alias match is updated; otherwise a contact is created.
A contact has a name and, if useful, aliases, a relationship, emails, phones, an
address, and a README note. A spoken address is saved as one line in the street
field; `dodaios contacts edit <name> --json-body` can split it.

A lookup needs the full name or an alias, in any letter case. It does not search
emails, phones, addresses, or README text. When names match, inspect the record
before editing.

The same address book is available in a terminal while the app is running:

```bash
dodaios contacts list
dodaios contacts add --name "Laura" --email laura@example.com --yes
dodaios contacts edit laura --alias "Lau" --yes
dodaios contacts delete laura --yes
dodaios contacts import people.vcf --yes
dodaios contacts export --out contacts.vcf
```

`list` shows the short name each other command expects. The import reads a vCard
file, merges it, and never overwrites existing details. There is no CSV or phone
import. Contacts work without a brain provider in the terminal.

## Understand the Memory Relationships

**Memory** holds longer-lived facts about you, including preferences,
relationships, projects, and decisions. Profile remains authoritative for
structured fields. If they disagree, correct Profile and review **Memory**
separately.

Contacts and **Memory** are separate too: saving a contact creates no memory. Wiki
pages an earlier version created for contacts stay where they are and are not
updated.

## Privacy and Provider Processing

Profile, Contacts, and the photo stay in this installation's data folder and do
not travel with an update.

The brain provider can receive selected Profile context and Contact names,
aliases, and relationships. Full details are fetched when an action needs them
and may reach its message, email, or call service.

> [!warning] Never put passwords, API keys, recovery codes, private keys, or
> other credentials in Profile, Contacts, or Memory. Add
> provider credentials only through the protected connection screens. See
> [Privacy and Local Data](privacy-and-local-data) before storing personal data.

Clearing a Profile field does not remove a matching memory. Deleting a
Contact does not delete chats or service records. Review every relevant
system for complete removal.

## How It Fits Together

1. Profile supplies structured conversation preferences.
2. Contacts supplies a name index; actions fetch details when needed.
3. Memory adds facts that fit the current message.
4. No store automatically becomes authoritative for another.

Persona sets your assistant's baseline character, while Instructions are your
standing rules. Neither is automatically copied into Profile or Contacts.

## Check That It Works

1. Edit a non-sensitive Profile field, reload, and confirm it remains.
2. Ask your assistant to save a made-up contact, run `dodaios contacts list`,
   then delete it.

## Troubleshooting

| What you see | What to do |
|---|---|
| Profile reports that `USER.md` is unavailable | Wait for startup and choose **Retry**. Contacts remains separate |
| A spoken Profile change did not appear | The assistant may not have had the Profile action. Edit the field directly and verify it |
| The assistant does not find a saved person | Use the exact name or an alias; `dodaios contacts show <name>` prints the full record |

## Next Steps

- Read [Instructions and Persona](instructions-and-persona) for standing rules
  and assistant behavior.
- Read [Memory](wiki-and-memory) for what the assistant remembers between
  conversations.
- Read [Privacy and Local Data](privacy-and-local-data) before connecting a
  provider or storing sensitive personal information.
