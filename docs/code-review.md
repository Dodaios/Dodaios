# Code Review

Open Code Review on the rail, between Nodes and Ideas & Implementation. Agents lists coding threads, including
team members and delegated sessions, plus coding panes in open workspaces. Each
session has a review page before any commit or pull request exists. Select a
session to switch between its verified PRs and its local changes. Agents with
no separate session share their parent thread's page.

The three indicators describe the selected revision. GitHub PR links to a known
request. GitHub main compares that revision (the merge commit after a squash)
with the live main branch. Local main checks ancestry in refs/heads/main. A
missing object, checkout, or permission can leave the result unknown. Uncommitted
edits appear separately and are never treated as integrated. Local branch reviews
use a branch attributed to the session, with the creation or last rebase in its
reflog as the starting point. Shared checkouts without that evidence show no
inferred commit history. Remote-only sessions can still show their PRs.

Connect GitHub in Plugins to use the GitHub inbox. It lists open pull requests
by author, direct review request and team request.
Press Enter to search across accessible repositories with GitHub search terms or
open a GitHub pull request URL or an owner/repository#number reference. A direct
link also works for a closed or merged pull request.

Overview shows a short description, reviews, discussion, labels, conflicts and
branches. Commits lists up to 100 revisions and links to the full history on
GitHub. Checks shows individual results. Changes pages through the file patches. Select the plus sign beside a
line, then Add to review to keep an inline draft. Review collects those drafts,
a decision and a message. The final Send to GitHub button publishes the review.
The same confirmation applies to title, label, reviewer and auto-merge changes.
Auto-merge can merge a pull request when the repository's conditions are met.
A changed base or head requires a fresh review. GitHub enforces repository rules.

The author is the GitHub identity. Agent links come from verified thread records
or a matching tool receipt around the creation time. The provider and model come
from the recorded turn, so switching providers later does not rewrite history.
A missing turn leaves the thread link alone. Without evidence the agent is unknown.
Imported sessions, other computers and runners that omit tool history may not
have that evidence. Several verified threads are listed separately.

The conversation uses the common coding session catalog and the selected agent's
available permission modes. The prompt includes the GitHub address and head commit.
The agent needs read access to that repository. Selecting review instructions fills
an editable question. Sending a question uses the selected provider. It does not
submit a GitHub review. Local pins and recents are scoped to the GitHub login.
Viewed files are scoped to both revision hashes. Inline drafts stay in memory.

The inbox pages in groups of 30. Summary shows up to 100 checks, 50 recent
comments and reviews, 50 review threads with 20 recent replies each and 50 labels.
GitHub may omit binary or very large patches and limits the files API to 3,000
files. Open the source link to inspect missing data. While a frontend rollout is in progress an earlier backend can still list up to
1,000 sessions. Unavailable revision comparisons stay unknown.
