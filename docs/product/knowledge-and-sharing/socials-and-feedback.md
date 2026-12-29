---
title: "Social Links and Feedback"
slug: socials-and-feedback
summary: "Find official community links and share useful feedback without accidentally including private information."
section: "Knowledge and sharing"
section_order: 4
order: 4
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [socials, feedback, community, privacy]
related: [profile-and-contacts, jarvis-board, privacy-and-local-data]
---

**Socials** gives you a local directory of project and community links.
**Feedback** turns a bug report or a feature request into a prefilled GitHub
issue and points questions to the project's Discord server.

Neither view posts to a community for you. The Discord and GitHub paths open
in an external browser where you decide what to share.

## Before You Start

- You need an internet connection to visit a destination. The Socials directory
  itself is stored locally and can still load while you are offline.
- On a desktop installation, make sure the operating system can open web links.
  In a browser connected to a headless server, allow the Dodaios page to open a
  new tab.
- To file a report, use a free GitHub account. To ask a question, use a Discord
  account and join the Dodaios server.
- Prepare a report that contains enough detail to reproduce the problem but no
  credentials, contact records, private conversation text, or personal paths.

> [!warning] Treat a community post and every attachment as shared with other
> people. Crop screenshots carefully, and never include API keys, passwords,
> recovery codes, private messages, or account details.

## Browse Social Links

1. Ask your assistant to open **Socials**. No menu lists the page any more; it
   still opens on request and shows enabled links, grouped by platform.
2. On a fresh installation, look for Discord, GitHub, X, YouTube, and
   Instagram. GitHub contains separate **GitHub (Repo)** and
   **GitHub (Profile)** destinations.
3. Select a platform with one link to open it in an external browser. Select a
   platform that shows several links to open its detail page first.
4. Choose the destination from the detail page. Use the arrow button labelled
   **Back** to return to the platform grid.
5. Check the address in the browser before signing in or sharing information.
   The destination's account, cookie, and privacy rules apply after it opens.

Dodaios writes the initial directory only when the local Socials store does not
exist. An existing installation keeps its saved entries, including edits and
older destinations, when project defaults change. Disabled entries are hidden.

> [!note] The current Socials page is read-only. It has no **Add**, **Edit**,
> **Hide**, or **Delete** controls, even though the supported command-line
> interface can change the local list. If you administer an installation, use
> `dodaios socials --help` and the [CLI Reference](cli-reference) rather than
> editing a data file by hand. The CLI accepts absolute `http` and `https`
> addresses; prefer `https` when it is available.

## Send Useful Feedback

1. Open **Feedback**: press **Ctrl+Space** (**Option+Space** on macOS), type
   `Feedback`, and press **Enter**.
2. Check the lists **What others are asking for** and **Known bugs** when they
   appear. They come from the public GitHub tracker, so you can see whether
   your report already exists.
3. Under **What is it?**, choose **Bug** or **Feature**, then write a title and
   fill in both text fields. For a bug, explain what happened, what you
   expected instead, and the smallest repeatable set of steps.
4. Select **Report the bug on GitHub** or **Suggest the feature on GitHub**.
   Your browser opens the matching issue form with your text filled in; a bug
   report also carries the operating system and the Python version.
5. Sign in to GitHub if it asks, add a cropped screenshot if it helps, review
   the issue, and submit it there.

If your text is too long for a web address, Dodaios shortens it in the prefilled
issue and copies the full report to your clipboard so you can paste it.

For a question, choose **Question** and select **Open Discord**. Questions are
answered in the community rather than on the issue tracker.

An installation whose operator configured a direct feedback channel also shows
**Send without a GitHub account** and a screenshot picker (up to 8 MB). That
path sends the report with the app version, the operating system name, and the
Python version. A normal download does not have this channel. The form never
sends conversations or logs, and it does not queue a report while you are
offline.

## How It Fits Together

1. **Socials reads its local directory.** This does not require a brain provider
   or an account on any listed platform.
2. **You choose a destination.** Dodaios passes that web address to its local
   external-link opener. It does not add Profile, Contacts, chat, or Board data
   to the link.
3. **The browser takes over.** A desktop host tries an installed browser. A
   headless host reports that it cannot open one, so the Dodaios page tries a new
   tab in the browser you are already using. Browser popup rules can block that
   fallback.
4. **Feedback's GitHub and Discord buttons follow the same opening path**, and
   its form passes on only what you typed plus basic system details. Dodaios
   does not turn the active chat, a voice session, or an output file into a
   report.
5. **Sharing remains separate.** A card from [Dodaios Board](jarvis-board) is not
   attached to Feedback. Review anything you paste or upload, using
   [Privacy and Local Data](privacy-and-local-data) as a guide.
6. **A failed external link does not stop Dodaios.** Chats, voice, tasks, and
   local files continue to work if a platform or browser is unavailable.

## Check That It Works

1. Open **Socials**. On an unchanged fresh install, select GitHub and confirm
   that **GitHub (Repo)** and **GitHub (Profile)** appear.
2. Use **Back**, then select any single-link platform. Confirm that an external
   browser or browser tab opens the selected site.
3. Return to Dodaios, open **Feedback**, and confirm that **Bug**, **Feature**,
   and **Question** appear and that **Report the bug on GitHub** stands below
   the form.

You do not need to sign in or publish a post to complete this check. If your
saved Socials directory differs from the fresh-install list, use any group with
two or more links for the detail-page check.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| Socials keeps loading or shows an error | The local web service is still starting or did not answer | Wait for startup to finish, leave and reopen **Socials**, then use the main troubleshooting guide if the error remains. |
| **No social links are available** appears, but there is no add button | The saved list is empty, all entries are disabled, or the store could not be read | Run `dodaios socials list`. Use the supported CLI to add an entry or enable one; the read-only page cannot repair the list. |
| A saved destination is old | The initial list was written on first use and is not replaced when defaults change | Compare the entry with the current project destination, then update it with `dodaios socials edit` if you administer the installation. |
| A Socials tile or Feedback button does not open anything | The host has no working browser, a popup was blocked, or the destination is offline | Check the internet connection and desktop browser settings. On a headless installation, allow popups for the Dodaios page and try again. |
| Discord opens a welcome page or denies the forum | The account has not joined the server or completed onboarding | Return to **Feedback**, choose **Question**, select **Open Discord** to join, finish onboarding, then open the forum again. |
| GitHub asks you to sign in | A GitHub issue needs a free account | Sign in; GitHub returns to the prefilled report. Nothing is delivered until you submit it on [GitHub Issues](https://github.com/Dodaios/Dodaios/issues). |
| The submit button stays disabled | The title or the first text field is empty, or the local service has not answered yet | Fill in both, then wait a moment for Dodaios to finish starting. |

## Next Steps

- Review [Profile and Contacts](profile-and-contacts) to understand which
  personal details stay separate from the public Socials directory.
- Read [Dodaios Board](jarvis-board) before creating a statistics card or
  choosing an external sharing destination.
- Use [Privacy and Local Data](privacy-and-local-data) to decide what is safe to
  include in a community post, screenshot, or issue report.
