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

Choose **Ask the current agent** to spend one read-only turn in this thread.
Opening the picker or reconnecting alone consumes no model turn. The current seat
receives the chronological record and must return its final record code, objective,
corrections, decisions, progress, files, tests, blockers and next steps.
A missing or invalid response is reported. Use the manual option when the runtime
cannot enforce a read-only turn or cannot read the temporary record.
Check both the brief and the expandable conversation. Remove private details.
Choose a destination and inspect the folder, source and base revisions, file
list, exclusions and outgoing prompt before confirming. The destination uses its
own model, permissions and usage allowance. Anyone with access to that destination
may be able to read the exported work. Only send projects you trust.

**Keep the source awake until the takeover message appears.** An accepted request
or a URL alone is insufficient. The local composer stays paused across restarts.
Do not start a parallel job when a connection drops. Reopen this panel and check
the remote status. If the receipt was lost, look for the recovery code in the
provider portal or use the same paired computer to inspect the job. A request
that may have reached the destination is never automatically repeated.

## What travels

The current runner determines the only provider cloud offered. All local coding
sessions can send a portable checkpoint to a paired computer, including API,
custom and ACP sources. Choose one of the supported unattended runtimes there.
The record covers visible messages since the last clear, steering, question
answers, plan decisions and available summaries. It excludes hidden reasoning,
tool logs, attachments, native session files, approval grants, ignored new files
and detected secrets. Affected event numbers appear beside the record. Check
both text and files yourself. No scanner can find every secret.

The record has no sliding window. Above 12,000 bytes the source reads a temporary
file. Long computer records go beside the checkout. For a cloud session the
record travels in the private synthetic commit as a named text file. Do not
publish that commit. Environment tasks carry the record inline and refuse
prompts above 256 KiB. Command-line limits can also prevent a cloud session.
If the record is too big, use a computer or explicitly edit it before review.
A changed thread, workspace, target, account or permission mode invalidates review.

This starts an independent run at a turn boundary. In-flight tools, terminal
processes, unsaved editor buffers and the original model's hidden state do not
migrate. **Run on** still changes placement for the next turn. Existing cloud
threads keep their normal sync and return controls. Remote control requires the
computer running the original session to stay awake.

| Destination | Requirements and transfer | Result |
| --- | --- | --- |
| Cloud session | Sign in to the matching subscription CLI. Start a new session with a clean checkout of a published base on GitHub and an explicit patch, or upload a synthetic commit without history or remotes. | The provider must replay the full prompt and a successful workspace check. |
| Cloud task | Select a matching environment with access to the GitHub repository. The task receives the branch, expected base and exact patch. | The experimental adapter submits once. A task ID or prompt receipt alone cannot confirm takeover. |
| Paired computer | Verify the SSH host key. Install Git, a POSIX shell and a supported CLI, then sign in there. Windows needs Git Bash and a process that survives the login session. | Before launch, check the runtime login, uploaded bytes and Git tree. A fresh SSH connection checks the verified tree and worker or exit record after the first connection closes. Keep the target awake. |

The snapshot captures the resulting files including local commits, renames,
deletions, binaries and staged and unstaged edits. It does not publish history
or copy the index. If a staged file was edited again, a separate recovery
patch preserves that staged version. The final working copy wins. A GitHub
start needs an already published ancestor on the current branch, main or master.
The patch is limited to 48 KiB and 80 new files. A full snapshot supports
25,000 paths, 2 MiB per file and 32 MiB of project data. Check omitted files
and links for missing dependencies. Uncheck **Include new files that are not
committed yet** to omit untracked files explicitly.

On cloud destinations the agent checks the base, applies the patch to the
index and working tree and runs a specified clean-tree command. The source
compares its tool result to an independently computed tree ID. If the provider
omits that evidence, including on legacy task histories, the panel leaves
takeover unconfirmed. Check the destination manually. Never resubmit just
because the check is unavailable.

For current task environments the adapter resolves the repository ID with
GitHub after consent, checks membership and requests a branch override.
Legacy environments must identify the exact repository slug. When the adapter
cannot establish that match, select a different environment or destination.

A remote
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
