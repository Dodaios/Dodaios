# Aurora Harbor

Run `python Harbor/harbor.py` from the Dodaios checkout. This standalone viewer
needs Unreal Engine 5.9 with its editor, Python plugin and C++ toolchain.
Set `UE_ROOT` to the installation directory containing Engine if discovery fails.
The first launch builds the module and generates the materials. Use `--build`
after editing native source. The viewer starts independently of the desktop app.
It requires a graphics device for rendering, but no local display or audio device.

Use 1–6 to select a desk, 0 to see the islands, H to toggle panels, the wheel
to zoom and drag to orbit. Tour changes the camera every 14 seconds.
Closing the last viewer stops the renderer after a grace period.

## Data

The Python bridge reads the local event database in read-only mode every two
seconds. It considers the latest 48 sessions, retaining up to six active or
waiting sessions and filling spare desks with recent history. A turn with no
updates in ten minutes is marked stale. A companion indicates an outstanding
delegation. The console builds one tower per distinct recent filename, up to 12.
References can include reads and shell arguments. They do not prove a write.
The list shows the latest tool associated with a file on hover.

Use `--db PATH` for another local database with the same schema. The browser
receives session titles, tool names, filenames, sender names, receipt status and
delegation descriptions. Treat the screen and its private loopback URL as
sensitive. The bridge never runs an agent or executes a captured command.
The renderer receives numeric controls, anonymous desk state and icon geometry.
Frames travel over loopback and stay in memory.

## Verification

Run `python -m pytest tests/unit/harbor/test_harbor_activity.py`. For visual checks, launch with
`--no-browser`, open the printed URL in a browser and wait for entry to unlock.
Verify a colored logo head, the moving camera, the overview and a second desk.
Generated project files and materials are local build outputs.
