# Evidence for engineering advice

At the baseline, `briefs/synthesizer.py` offered four repository tools.
`briefs/kit.py` combined file hints, checks, the project's glossary and field terms.
The chat picker in `agent_chat/typeahead.py` can probe a CLI or load account
definitions. The assistant's recall tools can retrieve conversations. Neither
is a suitable source of automatic project evidence.

`briefs/engineering.evidence` calls `briefs/references.lookup` in a worker for
substantive requests with a local project. It sends at most six complete
JSON records under an untrusted-data heading, within the caller's character
budget. Treat these as leads to check against the current code.

| Source | What can enter a brief | Limit |
|---|---|---|
| Project documentation and skills | Relative path, matching line and literal names such as an API or a numbered standard | Read the main documentation files and a ranked sample from `docs`, its `adr` and `guides` folders, and project skill folders. An isolated word cannot select a document. |
| Installed manuals | README path, installed version and relevant symbols | Up to three named, directly declared root JavaScript dependencies with matching local package metadata and a stable three-part version. No install or package execution. |
| Connected capabilities | A matching active app skill slug or MCP server name | Availability in the app says nothing about the receiving agent's permissions. No account files, tool calls or server starts. |
| Previously confirmed checks | An existing, relevant test path in this checkout | Read up to 16 completed deliveries from the last 90 days. All criteria must match confirmed results. Turning off brief recording or acceptance disables reuse. A previous run cannot verify this change. |

Document indexing reads up to 8 KiB per file through the repository reader.
A 64-entry process cache uses path, file identity, size and timestamps.
Requests, prior conversations, commands and tool output stay out of reference
records. A link, stale manifest, unavailable registry or missing evidence
can leave a source empty. Literal matching can miss paraphrases or a
different language in a manual.

For material version uncertainty, the writer guidance prefers project
sources and official documentation for the installed version, within existing
permissions. The automatic lookup makes no web requests. MCP adapters in
`mcp/adapter.py` describe connected actions and require the normal approval
path. A retrieved statement grants no new permission.

Run `python -m pytest -q tests/unit/briefs/test_references.py` for context
isolation, cache invalidation, version checks and adversarial examples.
