# README recordings

The recordings of Dodaios that the README, the feature tour and the project page
on PyPI show.

| File | Where it plays | What it shows |
|---|---|---|
| `hero.webp` | At the top of the README since 23 December 2026 | One assistant briefs two coding tools on separate tasks and brings both results back to the same chat. 28 s, 1280 x 720, 15 frames a second: a full-window recording played 2.4 times as fast |
| `agents.webp` | On the PyPI pages of 7.2.1 and 7.3.1 | A walk through the Agentic IDE: a review finding goes through two coding threads, a regression test and a local commit. 179 s, 1152 x 648 |
| `nodes.webp` | In the [feature tour](../../../docs/feature-tour.md) | A slide deck made from one sentence, and its title changed by hand. 14 s, 1120 x 630 |
| `assistant.webp` | On the PyPI pages of 5.3.4 and 5.5.1 | A question about a bank export on the computer, answered with the sums and a column chart. 12 s, 1120 x 630 |
| `dodaios-demo.mp4` | Linked from the translated READMEs in `docs/i18n/` | A live voice recording from 3 December 2026. 90 s, 1920 x 1080, 60 frames a second, H.264 with sound |

Each `.webp` is an animated WebP picture: it starts by itself, loops, has no
sound and needs no player. The README links its picture with an absolute
`raw.githubusercontent.com` URL on `main`, so it also plays on PyPI. The page of
a published release keeps that URL for good: before you delete or replace a
file, check which releases still show it.

## What a recording must be

- A recording of the real app: no mock-ups and no staged answers. A wait for a
  model is cut out, never replaced by something else.
- A workspace that is in use, never the first-run setup.
- Nothing private on screen: no real names, email addresses, account ids or
  keys. Film a throwaway instance with made-up projects, never the app you use.
  A model copies what it reads into what it writes, so check the text fields
  too, and check every take for leaks before it is cut.
- Movement the way the app moves. Decode the finished file and look for the
  longest stretch in which nothing changes: stills show what is in the picture,
  not how it moves.
- Readable at the size the README shows it, about 830 pixels wide: use a small
  window.
- Under 5 MB. Every version stays in the history of the repository.

## Replace a recording

1. Replace the file in place, so that every link stays valid.
   `scripts/ci/check_repo_junk.py` lets no other recording in; a new one needs a
   line in `scripts/ci/repo-junk-allowlist.txt`.
2. Update its SHA-256 in `external-licenses/inventory.json`.
3. Update the table above, and the picture's alternative text and caption in
   the README.

For a player with sound on GitHub, the video must be a user attachment: drop it
into a comment on an issue or a pull request, post the comment, and put the
`https://github.com/user-attachments/assets/...` URL on a line of its own.
GitHub does not turn a `<video>` tag or a link to a file in the repository into
a player, and PyPI shows such a line as a bare link.

## Screenshots

The pictures of the app in `assets/readme/` belong to the
[feature tour](../../../docs/feature-tour.md). The plots and method figures there
are described in [README figures](../../../docs/readme-figures.md).

## How the earlier clips were made

The recording scripts (`scripts/readme_demo/`) left the repository on
12 December 2026. They are still in the history:

- [the scripts as they last were](https://github.com/Dodaios/Dodaios/tree/94938e1d44c99c826f52a81efb4378317dc025c1/scripts/readme_demo)
- [the full notes on every clip up to December 2026](https://github.com/Dodaios/Dodaios/blob/c21a2dac52467d1da6b794f419aaabee81268a5f/assets/demo/readme/README.md):
  how each one was filmed and cut, how to run a demo instance, and the
  unfinished Telegram, Slack and voice clips
- [the film of 55 seconds that opened the README until 14 November 2026](https://github.com/Dodaios/Dodaios/blob/8c0d31b3c096561b2770fcbaf4f34f5270abb4b6/assets/demo/readme/dodaios-demo.mp4).
  Its music is "Making It Look Easy" by Lee Rosevere, from
  [Music For Podcasts 6](https://archive.org/details/leerosevere_musicforpodcasts_6),
  licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); the licence
  asks for the credit wherever the film is shown.

Recordings uploaded before November 2026 that no page links any more:

| Recording | Shows |
|---|---|
| [Run every coding agent at once](https://github.com/user-attachments/assets/83c50d16-8c3c-420f-baab-e6d06381307b) | 38 s: three coding agents in panes, the Git panel and the browser preview |
| [A team of agents](https://github.com/user-attachments/assets/4c29df69-2114-4ed1-a220-703f6ff8386a) | 35 s: a new agent gets a research job, writes a brief and sets up a routine |
| [Code by talking](https://github.com/user-attachments/assets/1daa832e-a566-4f22-add6-8b21eb8aaaad) | 53 s with sound, recorded before the rename: the app and the voice still say Personal Jarvis, and some panes show German text |
| [Tour](https://github.com/user-attachments/assets/3cbe1d63-0ad4-4f39-88e9-9b56ede17f1c) | 54 s: a click-through of eight sections, one of which (Verse) has since been removed |
