# Migration to the fixed Dodaios detector

The former configurable detector chain has been retired. The desktop app
reads the previous activation flag unchanged and normalizes every legacy
phrase and engine to Dodaios. The next toggle removes obsolete wake options
in the same locked, BOM-preserving config write. Existing files in user
storage remain untouched. No custom file is opened, run or uploaded.

Only GET and the activation, self-test and mic-level routes remain. Old
clients cannot install a model or change the phrase. The self-test verifies
the packaged checksum and input level. Recognition is tested separately
using the [offline wheel test](RESEARCH-AND-DESIGN.md).
