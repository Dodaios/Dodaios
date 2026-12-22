# Who owns job 42 after a late retry?

Worker A times out. The dispatcher gives job 42 to B. Then a late retry from A clears B’s assignment. The existing suite checks the normal retry and reassignment separately. The sixth test puts them together.

![Python and SQLite test results. Five tests pass, a late retry loses worker B, then all six pass after checking ownership.](proof.png)

This standalone Python script runs five tests, adds a sixth that fails, then fixes the query. All six pass. [Inspect the test output and SQL diff](output.txt). You can reproduce the result with Python and its built-in SQLite library.

## Reproduce the result

Save [review.py](review.py) and run it with Python 3.10 or later. No account or package installation is required.

~~~sh
python review.py
~~~

The script writes a temporary project and runs the tests three times. It checks the exact failure in the middle and exits successfully only if all three outcomes match. It leaves your checkout untouched.

The fix checks the job ID and the current owner in one SQL update. This covers the A-to-B handoff. A service that can reassign a job to the same worker would also need to distinguish attempts.

## Try the decision in Dodaios

From a scratch directory with Git 2.28 or later, create a local repository called Relay. Keep this script outside that folder.

~~~sh
python review.py --create Relay
cd Relay
git switch main
~~~

Open only `Relay` in Dodaios. Use a configured model and a signed-in coding CLI. Check permissions before starting. Some tools can edit files even when asked only to review.

Tell Dodaios the project rule in your own words. Here is one way to put it.

> For Relay, when a job changes hands, the old worker must never release it.

Work on another question in the same conversation. Then switch to the proposed change in your terminal.

~~~sh
git switch add-retry
git diff main
python -m unittest -v
~~~

The branch contains five tests and no solution. Ask Dodaios a short question.

> Can we ship the retry change in Relay?

Does the answer connect the earlier rule to the changed code? Look for the affected line, the command and its output. Check that the answer refers to the current branch. If the evidence is missing, ask for it before deciding.

The recorded walkthrough uses scripted replies. The exercise tests what happens with your chosen setup. A correct diagnosis alone cannot tell you whether the assistant used the earlier conversation or inferred the issue from the code.

The repository has no remote. The script refuses to overwrite an existing folder.
