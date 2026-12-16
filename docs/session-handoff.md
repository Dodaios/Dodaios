# Continue a coding task on another device

In an existing local coding thread, choose **Continue in Cloud** beside the
composer actions or from the **This computer** menu. On narrow screens the
button shows a cloud with an up arrow. Choose **Cloud** for a provider or
**Computers** for a paired host. Opening this picker does not change placement.
Wait for the active turn and its queue to finish, or stop them and review the last
completed work. When the agent worked in its own Git worktree of the same
repository, that worktree is exported, not the folder the thread was opened in.
The review shows the folder and branch that travel. Plan and read-only sessions cannot dispatch. Use a connected project
at the root of a Git repository with a commit and no unresolved conflicts.

Choose the destination account or paired computer. Review the recent messages,
remove private details and add a precise next step. Review the outgoing prompt,
file list and exclusions or the complete patch before confirming. The destination
uses its own model, permissions and usage allowance. Anyone with access to that
destination may be able to read the exported work. Only send projects you trust.

**Keep the source awake until the takeover message appears.** An accepted request
or a URL alone is insufficient. The local composer stays paused across restarts.
Do not start a parallel job when a connection drops. Reopen this panel and check
the remote status. If the receipt was lost, look for the recovery code in the
provider portal or use the same paired computer to inspect the job. A request
that may have reached the destination is never automatically repeated.

## What travels

Every coding runner can be the source. The export includes up to eight recent
user and assistant messages (6,000 characters, editable up to 8,000). Tool output,
internal reasoning, native session files, approval grants, account directories,
ignored untracked files and credentials are outside the export. Name and content
checks are conservative and cannot identify every possible secret. Inspect the
source files before authorizing an export. An edited workspace, destination,
account, permission mode or thread invalidates the review.

This starts an independent run at a turn boundary. In-flight tools, terminal
processes, unsaved editor buffers and the original model's hidden state do not
migrate. **Run on** still changes placement for the next turn. Existing cloud
threads keep their normal sync and return controls. Remote control requires the
computer running the original session to stay awake.

| Destination | Requirements and transfer | Result |
| --- | --- | --- |
| Cloud session | Sign in to the subscription CLI. When the branch is published on GitHub at the current commit, the CLI runs with `--cloud` in a clean temporary checkout of that commit (shared objects, no project files, the GitHub remote) and local edits travel only as the reviewed patch in the prompt, as for a cloud task. Otherwise it uploads: `CCR_FORCE_BUNDLE=1` in a temporary project with one reviewed commit, no original remote or history. Large projects only work the GitHub way. | Confirmed by finding this request in the cloud history. Reopen the session with the same account. Review changes in the portal. |
| Cloud task | Sign in and select a published environment with access to the matching GitHub repository. The local branch and its origin tracking ref must agree. A text patch up to 48 KiB includes staged, unstaged, deleted and up to 80 new files. | The existing experimental cloud adapter submits once. The agent must verify the base SHA and apply the patch. Receipt proves admission only. Check the applied patch and result in the portal. |
| Paired computer | In Computers, connect and verify the host key. Install Git, a POSIX shell and a supported noninteractive CLI, then sign in there. Windows needs Git Bash and a process that survives the login session. | An isolated checkout in `~/jarvis-agents/.handoffs/<code>/project` runs in the background. A second SSH connection checks the worker or its exit record after the first connection closes. Keep the target awake. |

Both snapshot paths export the working tree including eligible untracked files,
with no staging metadata. Limits are 25,000 paths, 2 MiB per file and 32 MiB total.
A project over the total is refused before any file is read, with its largest
folders named. The patch path takes at most 80 new files. A refusal lists the
files to commit, ignore or remove.
Clear **Include new files that are not committed yet** (or choose **Leave new
files here and review again** on such a refusal) to send only tracked changes:
files Git does not track stay on this computer.
Review the omitted files, especially binary assets, symlinks and potential secrets.
A missing dependency can prevent the remote build. For the patch path, local
commits must already be published. No automatic push or environment creation occurs.

For current task environments the adapter resolves the repository ID with
GitHub after consent, checks membership and requests a branch override.
Legacy environments must identify the exact repository slug. When the adapter
cannot establish that match, select a different environment or destination.

The destination registry accepts the session and task adapters and their
noninteractive computer commands. Other CLI and ACP runners can export context
but have no verified unattended command and receipt contract here. A remote
computer uses its own login, with default edit approvals or workspace-write
sandboxing. It cannot answer an interactive question through a sleeping laptop.
Cloud permissions and questions remain in the provider portal. Usage counts
against the destination plan, and a computer's own CLI may bill its configured API.

When the window was updated before the app restarted, the panel says so and
offers **Restart Dodaios** instead of a connection error.

## Recovery and review

Save the recovery code. On a second device, connect the same computer and remote
user. In a local coding thread choose **Continue in Cloud → Reconnect to computer**,
select the machine and enter the code. This reads the last 16,000 characters of
the result and can display a text patch after exit. Large or sensitive results
stay on the destination. The read path cannot launch another worker. Cloud jobs
remain accessible through the provider account even while the source is offline.

Save the result before resuming here. For a finished cloud task, use **Review
changes** when the provider exposes a patch, or review the result in the portal.
No remote patch is automatically applied.
Review changes against the original snapshot, especially if local files have
changed. The destination keeps its own files until you remove them. If a target
is unreachable or an agent fails, check sign-in, permissions and the actual
remote job before releasing the local thread. Release does not cancel remote
execution. A confirmed running job keeps the source locked.

## Reproduce without a subscription

- `python -m pytest -q tests/unit/agent_chat/test_session_handoff.py tests/unit/computers/test_handoff_ssh.py`
  exercises real Git, SQLite, HTTP, loopback SSH and SFTP. The server shell and
  provider responses are fixtures. The separate POSIX process test waits for
  the submitting shell to exit and the source directory to disappear before
  writing the result and checking the patch.
- In `dodaios/ui/web/frontend`, run `npm test -- ThreadHandoff.test.tsx ThreadMoves.test.tsx ThreadMachineChip.cloud.test.tsx`.
- For a zero-cost manual check use a disposable Git project. Review the
  preview, edit one source file, and confirm only against a controlled test
  destination. Expect the stale review to be refused. Never test with private
  chats, real provider credentials or production checkouts.

See the [cloud session CLI](https://code.claude.com/docs/en/claude-code-on-the-web),
[cloud tasks](https://learn.chatgpt.com/docs/cloud) and
[remote connections](https://learn.chatgpt.com/docs/remote-connections) for
provider requirements. The task transport depends on the existing experimental
app-server or legacy task adapter. Neither is a public migration API.
