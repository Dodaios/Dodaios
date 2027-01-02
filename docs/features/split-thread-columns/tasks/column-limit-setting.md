---
id: T1
title: "Make the split thread column limit a setting"
layer: "frontend"
deps: []
acs: ["AC-01", "AC-02", "AC-03", "AC-04", "AC-05"]
owner: "GVRO"
estimate: "S"
status: "done"
---

# T1: Make the split thread column limit a setting

- [x] Keep the limit in `store/ideThreads.ts` and read it wherever a column opens.
- [x] Add the settings row, its translations and its search words.
- [x] Cover raising, lowering, reload and other windows with tests.
