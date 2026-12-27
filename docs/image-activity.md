# Image activity in conversations

Every CLI plan, API loop and ACP runtime passes through the chat service. A tool call
provides a capability through its operation and structured arguments. A text-only
runner has no image capability just because its output mentions a picture.

* The service matches the session, turn, agent and call ID. It tags explicit image
  operations with `image_mode` (`inspect` or `generate`). A file reader qualifies
  only for a raster image path. An exact match against an upload in this session
  supplies its archived URL immediately. The lookup is in memory, bounded to 64
  uploads per session and 128 sessions, and forgotten on clear or restart.
  The service never opens a path for this lookup. Native file IDs alone show
  activity only. Receiving an attachment alone does not assert an inspection.
* A runner with a real intermediate raster can emit `image_preview` through
  `preview_event`. The client replaces the frame for the open call. The event has
  sequence zero, like other streaming deltas. There is no partial file on disk.
  In-progress ACP image content is one source. Many runners only send a final
  result or omit the image operation altogether. These have no early pixels.
* On success the media normalizer adds `image_urls` for newly archived images.
  Inspection archives inline content only and never creates an answer. Generated
  output keeps its Markdown delivery for exports. The screen folds matching
  automatic deliveries into one row, preserving authored text. A runner that
  only saves completed files uses the existing thread-specific recovery path.
* Stop, failure and completion discard live frames. Stored call and result
  metadata reconstruct the row when reopening a conversation.

In the IDE, inspected images appear below their group of steps, in first-view
order. A repeated read in the same group keeps one preview. Opening the steps
keeps the previews visible. Finishing the turn folds them with the work log.
Open that log to see them again. Generated results and images embedded in the
answer stay visible. Plain chats without a work log keep their activity row.

For a successful inspection with no archived image, a local IDE thread can
preview a raster file inside its own working folder through the existing
workspace file viewer. It waits for success before requesting the file. The
viewer checks access and serves the current file, so a moved or deleted image
can become unavailable. Remote threads require delivered image data. A file
name in prose, command output or an untagged tool call never triggers this lookup.

The activity row uses the chat viewer and the app's local translations. Try a narrow
window, tab to a tile, press Enter, then Escape to check focus restoration.
The service and UI fixtures in `test_image_activity.py` and
`ImageActivityStrip.test.tsx` need no provider or account.
