# Project evidence for engineering briefs

The writer needs to know when to reuse an existing subsystem, and which claims
require a closer look. At `7d3ddc8a2`, the IDE's `folders.probe_project` supplied
a shallow stack summary to its voice composer. The synthesizer's
`_seed_context` separately read project test commands and glossary entries.
`repo_facts.lookup` ranked files for delegation. None of those paths supplied
a shared, version-aware inventory.

## How a request selects evidence

`briefs.engineering.evidence` skips the inventory for depth zero and unknown
workspaces. For other local projects it calls `briefs.discovery.discover` in a
worker. The inventory gets 350 characters per advice item, currently up to
1,400. It drops whole observations that do not fit. [Reference search](engineering-references.md)
has a separate budget.

1. Resolve the project folder. Refuse an unavailable folder, the home folder,
   its ancestors, account credential stores and OS-protected app directories.
   Report an empty folder separately from an inconclusive scan.
2. Reuse up to 256 matching names from an existing IDE file index. Sample up
   to 16 directories, with 256 entries at the root and 96 per subdirectory.
   The inventory neither builds an index nor runs Git, package managers,
   application binaries, network searches or repository scripts.
3. Match named identifiers and adjacent words to source filenames. Restrict
   nested manifests to plausible project roots. In small projects the remaining
   source files can supply leads. In larger workspaces a term like
   “editor” alone has too many meanings to identify a subsystem.
4. Sample declarations and imports in the first 16,000 bytes of up to three
   source files. Show up to four symbols per file. A declaration-shaped line
   is a lead to inspect, even when it came from an example or comment.
5. Check up to five manifests. A long list of declarations is filtered by
   explicit names, imports in selected source files and runtime or check
   metadata. Return up to ten declarations per manifest. List relevant design,
   API, instruction, build, CI and test paths. No raw scripts, document prose,
   dependency URLs or repository code bodies enter this inventory.

## What version and host facts mean

| Evidence | Interpretation and limits |
|---|---|
| `package.json`, `pyproject.toml`, requirements, Cargo, Go and project files | Declared package names, constraints, runtime settings or script names. A declaration alone cannot establish installation or compatibility. |
| `package-lock.json`, `uv.lock`, `Cargo.lock` | A distinct locked version for a matched declaration when unambiguous in the sample. Ignore the npm lock if another package manager is declared. Verify the active environment and lock before selecting an API. |
| Engine project files | Numeric engine associations, feature versions or editor versions. These are project metadata. |
| Host observations | Operating system and architecture, reported logical CPUs and memory when relevant, and names of selected executables found on PATH. The app host may differ from the agent's machine or container. No GPU, display, permission, working installation or launch is inferred. |

Manifest and lock reads skip files over 96,000 bytes and examine at most 256
declarations. Malformed files, unusual version expressions, optional dependency
groups, large monorepos and unsupported formats can leave gaps. An empty
declaration list is a reason to check the file. The 64-entry process cache
keys extracted metadata on the validated path, file identity, size and
timestamps. Executable-name probes cache presence for up to a minute and
invalidate when PATH changes. Neither cache stores requests or account details.

## Separate read-only writer tools

At baseline, `repo_reader.read_file` accepted sensitive files within the root,
`search_code` exposed raw Git matches, and `repo_facts.DiskFiles.read` truncated
only after reading an entire file. The reader now filters private and hidden
names, checks containment and rejects links to other files, hard links and
special files. The package manual lookup can inspect a named installed
package's README and manifest. That exception does not open the dependencies
directory to general tool reads.

The optional writer tools can use passive Git queries with hooks, filesystem
monitoring, lazy downloads and index refreshes disabled. Search reads matching
files through the path checks before returning redacted lines. In a checkout
root, an explicit file read must also match a tracked or non-ignored path.
The Git context tool returns the branch, staged count and recent commit IDs
without unrelated dirty paths or commit titles.

One reader permits twelve calls and 16,000 characters of repository material.
An individual whole-file read accepts up to 512,000 bytes and 200 lines,
with at most 8,000 characters plus a truncation notice. A search samples up
to 800 files, 120,000 bytes per file and 4,000,000 bytes overall, with a
0.75-second scan deadline after candidate selection. Git subprocesses have
their own timeouts. These are limits on inspected or returned content.
Operating system directory enumeration, subprocess output buffering and a slow
filesystem can still take time. The synthesis timeout remains necessary.

Credential patterns and name filters are defense in depth. They cannot detect
every private value embedded in ordinary source code. Repository content and
tool output remain untrusted. They confer no permission to act.

## Isolated inventory measurements

The added inventory step had no equivalent on the baseline direct route.
The table reports its incremental cost on Linux x86-64, Python 3.12.14.
Each row used 20 calls with the metadata and PATH caches cleared, followed
by 100 warm calls. The files were already on local storage. All timings
exclude model inference, other brief stages, worker scheduling, module
imports and initial file indexing. Tokens count the returned text using
`o200k_base` with `gpt-tokenizer` 3.4.0. They are separate from provider billing.

| Case | Cache cleared, median ms | Warm median ms | Warm p95 ms | Tokens |
|---|---:|---:|---:|---:|
| `button-blue` | skipped | skipped | skipped | 0 |
| `selective-undo` | 0.68 | 0.51 | 0.62 | 49 |
| `ticket-voice` | 0.75 | 0.53 | 0.83 | 82 |
| `flaky-ci` | 1.56 | 1.17 | 1.35 | 88 |
| `shared-engine` | 0.93 | 0.72 | 0.91 | 75 |
| `selective-undo` in Dodaios, no index | 11.20 | 4.49 | 13.64 | 62 |
| Same checkout with an existing index | 30.92 | 18.64 | 37.93 | 161 |

The indexed lookup found the time-machine UI, its test and the dependencies
imported there. The shallow scan found only root metadata. Neither result
guarantees comprehensive coverage of the checkpoint backend. A different
filesystem, index, active tools or hardware will change the observations.

To repeat, use the matching `request` and materialize the named project from
`tests/fixtures/engineering_briefs/{cases,projects}.yaml` in a temporary directory.
Call `discover(str(root), request, max_chars=350 * depth(request))` when depth
is positive. Clear `discovery._extract` and `discovery._on_path` through
`cache_clear()` before each of the first twenty calls. Time with
`time.perf_counter_ns()` and take the 95th sorted observation for warm p95.
For the checkout rows use the repository root, first in a new process and then
after `file_index.build_index_now(root)`. The comparison harness in
`scripts/bench/engineering_briefs.py` provides `count_tokens` and separate
measurements for the full translation.

Run `python -m pytest -q tests/unit/briefs/test_discovery.py` for the
workspace selection, version, privacy, cache and budget regressions.
