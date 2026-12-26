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

// Even with the animation throttle lifted, a covered Windows renderer
// can be demoted to IDLE_PRIORITY_CLASS before its first frame. Normal
// scheduling is enough. Never touch other views or a renderer with a
// higher priority. Chromium owns future priority changes after startup.
function normalizeIdleRenderer(contents, os) {
  if (contents.isDestroyed()) return;
  const pid = contents.getOSProcessId();
  if (!Number.isInteger(pid) || pid <= 0 || pid === process.pid) return;
  const priority = os.constants.priority;
  try {
    if (os.getPriority(pid) === priority.PRIORITY_LOW && contents.getOSProcessId() === pid) {
      os.setPriority(pid, priority.PRIORITY_NORMAL);
    }
  } catch {
    // A renderer that exited or cannot be adjusted keeps Chromium's policy.
  }
}

function allowStartupPaint(contents, trusted, schedule = setTimeout) {
  let finished = false;
  const priorityTimer = process.platform === "win32" ? setInterval(() => {
    if (!finished) normalizeIdleRenderer(contents, require("node:os"));
  }, 250) : null;
  const release = () => {
    if (finished) return;
    finished = true;
    clearTimeout(timer);
    clearInterval(priorityTimer);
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

// Windows DWM sometimes reports a visible window as covered. Chromium then
// stops animation frames until the next click, so a loading spinner freezes
// in place while the page still accepts input. A screenshot is one frame and
// cannot show that. The occlusion tracker is the feature that does this.
function disableFalseWindowOcclusion(commandLine, platform = process.platform) {
  if (platform !== "win32" || !commandLine || typeof commandLine.appendSwitch !== "function") {
    return false;
  }
  const feature = "CalculateNativeWinOcclusion";
  const current =
    typeof commandLine.getSwitchValue === "function"
      ? commandLine.getSwitchValue("disable-features")
      : "";
  const parts = String(current || "")
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);
  if (!parts.includes(feature)) parts.push(feature);
  commandLine.appendSwitch("disable-features", parts.join(","));
  return true;
}

module.exports = { allowStartupPaint, disableFalseWindowOcclusion, normalizeIdleRenderer };
