# Assistant avatar motion glossary

## Glossary

| Term | Meaning |
|---|---|
| Assistant identity | The person's primary assistant, independently of its current visual representation. |
| Appearance | A selectable visual representation of the assistant. It may contain a static portrait and motion assets. |
| Motion state | A semantic activity already observed by the app, such as `idle`, `listening`, or `working`. It does not identify a media file. |
| Motion pack | A versioned manifest plus local assets that map supported motion states to renderable media. |
| Renderer | A format-specific presentation adapter for a still image, sprite sheet, video, or model. |
| Poster | A stable still image used before media loads, when motion is reduced, or after playback failure. |
| Surface | A place where the assistant is drawn, with its own size, aspect ratio, and interaction rules. |
| Active pet | The person's currently selected pet; its existing behavior is authoritative until the appearance preference is explicitly changed. |

The person's name for the character, “Nelson”, is a product intent in this request. No production component or asset with that identifier was found in the inspected checkout. The implementation target is the assistant identity and its rendering surfaces, not a rename of unrelated code.
