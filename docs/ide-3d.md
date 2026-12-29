# 3D models in coding threads

Pick `$3d` at the start of a message to open the 3D side panel. Sending the command alone opens a local sample without calling an agent. Add a description to request a model from the selected agent. The ordinary thread delivery path handles the request, including attachments, queues and existing provider permissions. CLI and ACP runners need only text support. Other dollar completions remain provider-dependent.

A completed response can contain a fenced `partdown` block for a single part, or several blocks with filenames such as `partdown main.asm` and `partdown frame.part`. The first file is the entry point. Names resolve within the response. The version selector uses completed replies in the current thread. Local parameter and source edits are temporary. Export before leaving the panel or selecting another version.

The browser compiles supported Open Partdown 2 geometry in a disposable worker, without host imports or a remote CAD fallback. The STL download uses millimeters. WebGL 2 is required for interactive viewing. The bundled module comes from [the upstream distribution](https://github.com/3d-builds/open-3d-builds/tree/055746c6b6ddb98af37025d375dea9a4f45c7295/src/engine). The frontend notices record its digest and licenses. To update, verify the digest and dependency notices, inspect imports and run the model tests and browser walkthrough.

The drop test approximates one rigid assembly using a convex hull per part. Holes and independent joints do not participate. The stress estimate assumes a single steel part clamped at the negative X end with a load toward negative Z. It reports peak stress and displacement. Neither calculation establishes structural safety or printability.
