# Browser profiles and shared logins

**Status:** the **Browser profiles** dialog this page describes opens from an
agent's card on the Agents page. That page was retired with the named agents
(2026-11-11), so the app has no way to open the dialog at present. The profiles,
the shared default and the routes under `/api/society/browser/` still work, and
the Agentic IDE's Browser tab has a profile picker of its own.

Sign in once in an agent's browser. New installations use one persistent shared
browser profile by default, including for agents created later. It is initialized
when the first browser opens; viewing the profile list does not launch a browser
or change assignments. Agents still retain their individual website restrictions.

Open **Browser profiles** only when choosing a different account or changing
sharing. An explicit separate-profile choice remains separate. Creating an
additional named profile alone does not change existing assignments.

An existing agent profile can become the shared default without moving or
copying its data. The registry keeps the original directory and lock identity;
the source browser can remain open. A queued conversion activates on a future
browser opening after the updated backend loads. If another affected browser
is busy, activation waits without changing its account or dropping the request.
Choosing a separate profile for the original source agent uses a different
directory, so it cannot accidentally reuse the shared account.

## Choose a browser

- **Extra Dodaios browser** creates a durable managed browser identity. Sign
  in through manual control in the visible browser. Assigned agents reuse it.
- **Your regular Chrome** connects the real Chrome profile in which the
  extension is installed. Website sessions stay in Chrome. Enter permitted
  website domains explicitly, for example `x.com`.

The Chrome connector is an initial implementation. Download its ZIP from the
profile dialog, unpack it, enable Developer mode at `chrome://extensions`, and
choose **Load unpacked** in the intended Chrome profile. Open the extension
popup and enter the local server address and five-minute pairing code displayed
by Dodaios. Refresh the profile list to verify the connection. Chrome Web Store
distribution is not included; the UI does not claim one-click installation.

Each extension installation receives a distinct local pairing identity. Google
account email, extension ID and tab ID are not used as profile identity. Pairing
state persists locally, is not synchronized through Chrome Sync, and can be
revoked from Dodaios. Reinstalling the extension requires pairing again.

## Use logins from your browser

The person can copy their website logins from a browser on this computer into
a Dodaios browser profile, so agents start signed in. **Browser profiles → Use
logins from your browser** lists the installed browsers and their profiles:
Google Chrome, Chromium, Brave, Microsoft Edge, Arc, Vivaldi and Firefox.
Listing reads only each browser's profile list and counts its cookies. It
reads no key and no cookie value.

- **What is imported.** The cookies of the chosen profile that have not
  expired. Partitioned (third-party embed) cookies and Firefox container
  cookies are left out. Passwords, history and bookmarks are not read.
- **Where they stay.** The import goes to the running agent browser over its
  local worker pipe (`import_cookies`, browser-wide `Storage.setCookies`).
  Chromium stores them in the Dodaios profile with its own encryption. If the
  agent browser is not running, the import starts it first, the same way the
  live view does. Values never appear in a log, a job result, the flight
  recorder, an approval card or a model prompt. The API returns counts and a
  count per site only. The person's own browser is never changed: its cookie
  database is read from a private temporary copy.
- **Keychain consent (macOS).** Chromium browsers encrypt cookies with a key
  in the login Keychain ("Chrome Safe Storage", "Brave Safe Storage", ...).
  The first import shows one macOS dialog. Choose **Always Allow** so later
  refreshes do not ask again. Firefox needs no key.
- **Auto-refresh.** Dodaios remembers which browser profile feeds which
  Dodaios profile, and when it last imported. Each time that agent browser
  starts and the source's cookie file changed since the last import, it
  imports again. If the key cannot be read, the browser starts anyway with the
  logins it already has, and `/browser/open` reports the status in
  `login_source`.
- **Windows.** Chrome 127 and later lock cookies to Chrome itself (app-bound
  `v20` encryption). Dodaios does not try to get around that and lists Chrome
  as not supported. Other Chromium browsers that still use the Windows user
  key can be imported. Chrome users on Windows can sign in through the
  in-window Chrome sign-in described below.
- **No supported browser.** Use Firefox or another Chromium browser, or sign
  in once in the Dodaios browser with **Take control**. That login stays in
  the Dodaios profile.

Code: `society/browser/login_import.py` (detection, decryption, CDP
conversion), `LiveSessions.import_logins` in `society/browser/live.py`, and the
`login_sources` table in the profile registry.

## Sharing and account changes

**Use for all agents** updates current assignments and sets the default for
future agents. An individual **Own private profile** override can subsequently
opt out. **Or choose individual agents** grants exactly the selected existing
agents access to that profile. Existing agents losing an assignment wait for an explicit new choice;
they do not silently resume an old account. Changing an assignment stops the
affected browser turn and disconnects its old viewer. A profile's websites and
who uses it are set in this dialog, not by the assistant's app actions or CLI.

A profile has one active owner. Another agent must wait until the current
task, manual control and open viewer have released it. A profile lock also
prevents another Dodaios instance from opening the same profile concurrently.
Distinct tabs in one Chrome profile are not separate account containers; use
different profiles for different website accounts.

Removing a profile revokes Dodaios access. It does not log the person out of
their personal Chrome or delete browser cookies. Removed assignments remain
unavailable until the user chooses a replacement.

## Google sign-in rejection

Google may reject a browser controlled by automation. A Google rejection page
in the managed browser is not evidence that the user's password is wrong.
On Windows, choose **Sign in** in the managed browser panel. Dodaios closes the
automation connection and opens installed regular Google Chrome with the same
owned profile inside the existing preview. Mouse and keyboard input come only
from the person controlling that panel. No extension installation is needed for
this mode. Complete the login in that window, then choose **Hand back to agent**.

A fresh browser opened by the person starts directly in regular Chrome when
installed Chrome and native capture are available. Agent-initiated browsers
retain automation, and viewing an existing task never replaces its browser.
If Google rejects sign-in while the person owns manual control, the preview
requests the disconnected sign-in mode once for that rejection. It does not
retry automatically after a failure or solve provider human-verification checks.

The handover waits for Chrome to close cleanly before reopening the same profile
for agent use. Both phases use the same installed Chrome executable, whose
identity is remembered for future launches. An older Chrome version is never
allowed to downgrade the profile. Existing browser data is retained; no cookies
are exported or copied and the person's ordinary Chrome profile is not opened.

Starting sign-in cancels the current browser task. Losing the viewer or failing
a transition leaves agent control paused until the person explicitly returns
it. A locked desktop, missing installed Chrome, or unsupported platform does not
silently switch to another browser. On supported managed sessions, **Take
control** and the first manual click also enter regular Chrome. This stops the
current browser task; observing an agent's browser does not. A new browser
generation discards queued clicks from the previous window.

The header identifies regular Chrome only after its owned native window exists
and every automation handle is disconnected. A failed transition keeps the
agent paused, hides stale images, and offers a retry. Public login API calls
use the same handoff and release their temporary lease for the actual viewer.

Local browser instructions explicitly stop at human-verification requirements.
They do not assume the browser library's cloud CAPTCHA-solving service is
available. This is agent guidance, not a guarantee that every provider challenge
can be detected automatically. See the [browser review](browser-verification-review.md)
for confirmed findings and the remaining live acceptance checks.

This does not promise that every service accepts automation after sign-in;
service-side restrictions and session revocation still apply. Google's
[supported browser guidance](https://support.google.com/accounts/answer/7675428)
documents the sign-in limitation. Website sign-in and Chrome profile/sync
sign-in are different flows; an X task does not require signing into Chrome Sync.

## Restart and login behavior

Profile assignments and pairing survive application restarts. Managed profile
directories are stable and are not deleted during browser shutdown. Chrome
retains its own website sessions independently of Dodaios. No always-running
service is needed to retain the assignment.

Persistent browser data does not guarantee permanent website authentication.
Websites can expire or revoke sessions and require MFA again. The UI reports
profile availability and connection state, not a cookie-file-based assertion
that a website is logged in.

For a profile connected through the extension, take manual control to sign in
directly in Chrome. During that connector's manual login,
the debugger is detached, captured previews are cleared, and model observations
stop. Losing the Dodaios viewer does not return control to the agent. Reclaim
control in the viewer and explicitly return it when finished.

Without manual control, a page the extension takes for a sign-in page (by its
address, or by a visible password or one-time-code field) returns no text and
no picture either. That is best effort: a sign-in page can look like any other
page, and only manual control guarantees that nothing of it is read.

## Connector boundaries

The extension creates a visible owned tab. It never adopts arbitrary user tabs,
copies profiles, exports cookies, or exposes arbitrary CDP commands to the
model. Permitted actions are DOM navigation, clicking, text input, scrolling
and waiting through the existing Dodaios model and ToolExecutor gates. File
upload/download, arbitrary JavaScript, cross-frame automation and switching
unrelated tabs are not supported by this connector. Managed-browser features
are unchanged.

The local connection uses exact loopback HTTP/WebSocket endpoints authenticated
with single-use pairing and installation-bound credentials. The general Dodaios
control key is never supplied to the extension. Website grants, owned-tab and
foreground checks, locked-desktop checks and single-use observations constrain
actions. On X, a visible account identity is required for clicks and input and
is rechecked before dispatch. A disconnected operation is never replayed. When a
control says or leads to something else than what was observed, nothing is sent
to the page: the agent looks again and decides anew. A counter that ran on
("346 likes") and the hint inside a field are not compared. A clock in the text
("14:59", "133 s left") costs one more look, for another time can be another
slot; after that it may tick on. So may a progress in brackets ("(43%)") and an
audience ("12,301 viewers"). Any other number that changes, such as a price, is
another thing: after three refusals in a row the task ends and says why.

## Verification scope

Focused backend and extension tests use fakes; frontend tests exercise sharing,
overrides, missing profiles, manual-login privacy and viewer reconnection. They
do not establish successful Google authentication, real X posting, actual
PC-reboot persistence, or desktop behavior on every operating system. In-window
login tests cover process arguments, Chrome identity/version checks, transition
failures, frame generations and explicit handover without launching a browser.
Real acceptance checks require the visible Dodaios browser or connected Chrome,
as appropriate, and must not be replaced with hidden/headless browser launches.
