# Connect an independent Dodaios server

In **Settings → Computers → Add computer**, choose **Server address** to
connect another running Dodaios instance. Choose **SSH** for remote shell,
terminal, agent installation, and computer execution features.

On the target instance, open the same Server address form and expand
**Allow another computer to connect to this Dodaios**. Generate a pairing code.
The code grants access to that instance's Dodaios interface, expires after five
minutes, and can be used once. Enter the target's HTTPS address and code on
the connecting computer, or paste the pairing URL. HTTP is accepted only for
direct loopback connections, such as an SSH tunnel. Generating a code does not
open network ports, change the bind address, or configure a reverse proxy.
Both instances must support the `jarvis-pairing-v1` protocol.

A successful exchange adds the server to the **Dodaios servers** list. **Open
server** obtains a one-minute, single-use link and opens the server's normal
authenticated interface in the browser. Checks verify the saved credential
without invoking a model. The last check's result is displayed explicitly;
there is no background polling or paid health probe.

Server credentials use the existing OS keyring and headless credential-file
fallback. Connection metadata contains no codes or credentials. The target
persists credential hashes and offers client revocation in the pairing panel.
Disconnecting from the client revokes its remote credential before deleting
the local record; an unreachable target reports failure and keeps that record.
Revocation blocks future connections and pending links. Browser sessions that
were already opened remain signed in until their normal session lifetime ends.

Pairing is an independent-server UI connection, not an SSH transport. Paired
servers are therefore not offered as SSH execution or IDE offload targets.
Use SSH for those workflows, or run work from the paired server's own UI.
The IDE lists both kinds of computer in the same switcher.

## Choose where work runs

- Choose **This PC** to work locally. The switcher stays hidden with no
  remote computers. **All** shows threads managed here, including SSH
  threads. A paired server owns its own history.
- Choose an SSH computer and a project to open a draft. The project lives
  here. Sending the first message copies it to the selected computer.
  Selecting a computer on a running thread queues the move for the end of
  the turn. Selecting the current computer cancels the queued move.
  Removing or switching off the target before the move drops the request.
- Choose a paired server to browse its projects and recent coding threads.
  Pick a project to open a new draft in that server's browser UI or choose
  an existing thread. A draft sends nothing until you submit a message.
  The server validates the selection and binds it to a one-use ticket.
  Older servers still open with **Open server**. Update both sides for
  project and thread navigation.
- In the thread toolbar or a remote pane's menu, **Remote files and changes**
  reads the managed SSH copy. Files open read-only. The changes view shows
  Git status and a diff against the last upload. The regular editor and
  branch controls still address the local checkout. Use the remote terminal
  to work directly on the other computer. A paired server's own UI runs its
  filesystem, Git, diff, and terminal operations on that server.

The resource-aware picker is opt-in. It checks Git and the required commands
on eligible SSH hosts before copying anything. The client allows 8 seconds
for the choice. Health readings expire after 15 seconds. The score combines
the configured weight, CPU count, estimated idle fraction and free memory.
A one-minute load average divided by CPU count approximates CPU pressure.
Hosts without complete readings get conservative estimates. Saturated hosts
and machines set to **Never** drop out. This PC remains the fallback if no
machine qualifies. The picker resolves to a concrete machine once. A later
change of load cannot move a running turn.

## Recovery and limitations

| Event | Behavior |
| --- | --- |
| An SSH route stops answering | The connection service tries other saved addresses for the pinned host. A failed login or changed key requires attention in Computers. |
| A detached stream falls silent | The follower checks for frames, times out after 75 seconds, and reconnects from complete byte offsets. The worker stays on the server. |
| The client restarts | Persisted turns replay acknowledged lines to restore the parser and display missed output. A lost host process cannot be restored by reconnecting. |
| Two threads use one repository | Each thread has its own stable checkout on the host. Panes continue to share their workspace copy. Old copies keep their original names and are left in place. |
| Local work changes while a turn is away | Git applies the returned patch if it fits. On conflict a recovery branch keeps the returned work. A failed delivery blocks a reset until recovery succeeds. |
| The folder has no Git history | Copying uses an archive. There is no automatic return path for this folder. Save work on the host before sending another copy. |
| The desktop quits | The opt-in transfer only considers live local IDE panes. Each group checks its commands before moving. Computers displays the last confirmed and unconfirmed workspace counts. Reopen an unconfirmed pane to check its location. |
| A tunnel stops unexpectedly | The client clears an exited process's URL. If shutdown cannot be verified it retains the provider and offers Stop again. A tunnel that outlived the app (a crash, a hard exit) is shown as running at the next start, with Stop. |

A pane move restarts the command. Runners with transferable conversation
files can resume. Other runners start fresh, and a pending command in the
old process cannot be transferred. A live terminal in tmux is the
confirmation for quit transfer. It does not prove a model accepted a task.
Windows SSH terminals and interactive ACP processes depend on their SSH
channel. Windows hosts cannot be quit targets. The background SSH worker
requires a POSIX host. Closing a client during a direct turn can interrupt
that turn. Quit transfer does not migrate a running local chat process.

## Protocol and implementation references

The reference review used upstream revision
[55644d7394](https://github.com/pingdotgg/t3code/tree/55644d739447a21fed03846d40cc4d30ec3efc26).
The local implementation keeps its existing SSH transport and pairing grants.

| Upstream source area | Design compared | Local implementation |
| --- | --- | --- |
| `packages/client-runtime/src/environment/scoped.ts` and `connection/` | Environment-qualified identifiers, routes, credential ownership, wakeup, retries, diagnostics | `computers/environments.py` distinguishes local, SSH and paired targets. Only the pairing service can send its stored token. Refreshes cannot replace a different target's selection. |
| `packages/ssh/src/tunnel.ts` and `apps/desktop/src/ssh/` | Managed bootstrap, forwards, readiness, reuse and ownership | Native SSH connections, host keys, SFTP and shared terminal pools. The target needs its own tools. No server runtime is installed in the background. |
| `apps/server/src/auth/`, `peer/PeerLinks.ts` and `infra/relay/` | One-time pairing, server-held credentials, link scopes, device approval and relay access | Existing independent-server grants and browser cookies. A paired UI grant allows access to that instance. There is no account relay, automatic peer discovery or delegated chain of agents. |
| `apps/server/src/peer/handoff/` and `peer/RemoteDelegation.ts` | One live owner, deferred moves, Git bundles, branch safety and recovery | Queued thread moves, scoped SSH copies and recovery branches. A pane already on a different server must return before it moves again. Moving a thread does not move separate subagent worktrees. |
| `apps/server/src/socketHeartbeat.ts`, `orchestration-v2/ThreadStream.ts` and `terminal/OutputProtocol.ts` | WebSocket liveness, limited replay and output windows | The browser retains the existing host WebSocket protocol. SSH uses bounded byte frames, heartbeats, reconnect offsets and line acknowledgements. |
| `packages/client-runtime/src/load-balancing.ts` and `apps/web/src/components/settings/` | Eligibility, resource freshness, machine preference and status | `computers/placement.py` uses current health and runner checks. Automatic placement does not collect a long-term uptime history. See `NOTICE` and `third_party/t3code/LICENSE`. |

The environment catalog returns a `transport` discriminator. The overview
of an SSH target uses the client's projects. An overview of a paired server
uses its authenticated status endpoint with `overview=true`. The response
contains registered project identifiers and paths, plus titles and ids of
up to 100 recent matching threads. It omits conversation content.
`POST /api/environments/{id}/threads` accepts `project_id` or a registered
`cwd`, and an optional paired `session_id`. It returns a host-scoped draft
selection or a one-use browser URL. It never forwards a prompt to an HTTP
port inferred from an SSH address. Keep opening URLs private.


The mounted `computer-pairing` API group exposes code creation, redemption,
server listing/checking/opening, and client revocation through the dynamic
Dodaios CLI. Supply secrets through stdin or request-body files, never command
arguments. Code, credential, and ticket responses use `Cache-Control: no-store`.

Validation includes two-sided ASGI HTTP tests through the application's
Host/Origin/credential boundary, persistent-store reload, one-use and expiry
checks, blocked redirects/plaintext remote origins, and frontend interactions.
A Windows loopback HTTP probe with the application's credential backend also
verified pairing, persisted reload, browser session exchange, replay rejection,
remote revocation, and removal of the test credential.
These tests do not constitute proof of an arbitrary external deployment's
TLS, firewall, or network configuration.
