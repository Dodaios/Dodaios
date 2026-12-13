"use strict";

// An occluded new window may get no animation frames at all. The shell
// uses two frames to acknowledge paint, then more to dismiss its splash.
// Keep that window drawing only until the actual UI has had a frame.
const FIRST_VIEW = `new Promise((resolve) => {
  const root = document.getElementById("root");
  if (!root) return resolve();
  const observer = new MutationObserver(check);
  const timeout = setTimeout(finish, 40000);
  function finish() {
    observer.disconnect();
    clearTimeout(timeout);
    resolve();
  }
  function check() {
    if (!root.childElementCount || document.getElementById("jarvis-boot-splash")) return;
    observer.disconnect();
    requestAnimationFrame(() => requestAnimationFrame(finish));
  }
  observer.observe(root, { childList: true, subtree: true });
  check();
})`;

function allowStartupPaint(contents, trusted, schedule = setTimeout) {
  let finished = false;
  const release = () => {
    if (finished) return;
    finished = true;
    clearTimeout(timer);
    if (!contents.isDestroyed()) contents.setBackgroundThrottling(true);
  };
  // The host timer also covers a crashed, hung or replaced page.
  const timer = schedule(release, 45000);
  contents.once("destroyed", release);
  contents.once("did-finish-load", () => {
    if (finished || contents.isDestroyed() || !trusted(contents.getURL())) {
      release();
      return;
    }
    contents.executeJavaScript(FIRST_VIEW).then(release, release);
  });
}

module.exports = { allowStartupPaint };
