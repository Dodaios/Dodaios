import { Score } from "./audio.js";
import { icon, paintIcons } from "./interface.js";
import { lexicon } from "./locale.js";
import { Channel, still } from "./video.js";
import {
  cameraName,
  ids,
  localTime,
  machines,
  ownerSeat,
  panel,
  profiles,
  projectedTeam,
  qualityName,
  resolutions,
  resultsFor,
  teamAt,
  viewsFor,
  workshopBadge,
  workshopFor,
} from "./panels.js";

const $ = (id) => document.getElementById(id);
const $$ = (sel) => document.querySelectorAll(sel);
const audio = new Score();
const params = new URLSearchParams(location.search);
const code = (params.get("lang") || navigator.language || "en").split(/[-_]/)[0].toLowerCase();
const s = {
  lang: lexicon[code] ? code : "en",
  words: {},
  status: {},
  workshop: null,
  feed: { agents: [] },
  stats: { map: 0, view: "home", selected: -1, time: 15.8, speed: 1 },
  scene: "gate",
  arriving:
    !location.hash &&
    (params.get("join") === "1" ||
      (window.parent === window && !params.has("join") && !document.referrer)),
  active: 0,
  selected: 0,
  drawer: "",
  hidden: false,
  audio: false,
  pins: true,
  meter: false,
  tour: false,
  follow: null,
  connected: false,
  video: false,
  ready: false,
  changing: false,
  waiting: false,
  offline: false,
  fail: "",
  install: false,
  interrupted: false,
  quit: "",
  switching: false,
  boot: 0,
  cameraReady: false,
  latest: 0,
  third: false,
};
const t = (k) => lexicon[s.lang]?.[k] || lexicon.en[k] || k;
const word = (k) => s.words[s.lang]?.[k] || s.words.en?.[k] || "—";
const net = new Channel($("screen"), eventFrame, onVideo, onFailure);
const send = (type, value, extra = {}) => net.send({ type, value, ...extra });
const clock = () => performance.now();
const count = (n) => Number(n || 0).toLocaleString(s.lang);
const rate = (n) => Number(n || 1).toLocaleString(s.lang, { maximumFractionDigits: 2 }) + "×";
let noticeTimer, hintTimer, topTimer, transitTimer, slowTimer, openingTimer, errorTimer;
let arrival;
const destination = document.createElement("small");
$("transit").after(destination);
$("transfer").setAttribute("role", "status");
let restoringVideo = 0,
  allowVideoRetry = 0;
let firstFrameDue = 0;
let connecting = null;
let removeTimer;
const frames = new Map();
let announced;
function tellHost() {
  if (window.parent === window) return;
  const host = location.ancestorOrigins?.[0];
  if (
    !host ||
    !/^http:\/\/(?:127\.0\.0\.1|localhost|\[::1\]):(?:47821|47822|47921|5173|5174)$/.test(host)
  )
    return;
  const row = s.scene === "world" && s.video ? s.feed.agents[s.stats.selected] : null;
  const digest = /^[0-9a-f]{64}$/.test(row?.thread || "") ? row.thread : null;
  if (digest === announced) return;
  announced = digest;
  window.parent.postMessage({ type: "canopy:desk", digest }, host);
}
function note(txt, ms = 3700) {
  clearTimeout(noticeTimer);
  if (s.hidden) return;
  $("notice").textContent = txt;
  $("notice").hidden = false;
  noticeTimer = setTimeout(() => ($("notice").hidden = true), ms);
}
function help(txt, ms = 5400) {
  clearTimeout(hintTimer);
  $("hint").textContent = txt;
  $("hint").hidden = false;
  hintTimer = setTimeout(() => ($("hint").hidden = true), ms);
}
function grow() {
  $("sites").innerHTML = ids
    .map(
      (k, i) =>
        '<button data-map="' +
        i +
        '" aria-pressed="' +
        (i === s.selected) +
        '"><em>0' +
        (i + 1) +
        "</em>" +
        t(k) +
        "</button>",
    )
    .join("");
}
function applyLanguage() {
  clearRemoval();
  document.documentElement.lang = s.lang;
  $$("[data-i]").forEach((n) => {
    n.textContent = t(n.dataset.i);
  });
  $$("button[data-tip]").forEach((n) => n.setAttribute("aria-label", t(n.dataset.tip)));
  $("language").textContent = s.lang.toUpperCase();
  grow();
  updateGate();
  if (s.connected) send("lang", s.lang);
}
function fileSize(bytes) {
  const n = bytes / (1024 * 1024);
  return n > 1024
    ? (n / 1024).toLocaleString(s.lang, { maximumFractionDigits: 2 }) + " GB"
    : Math.ceil(n) + " MB";
}
// Progress belongs to the station. Only the window requesting installation
// should enter the campus automatically when it finishes.
function packageAction() {
  if (!s.connected) return false;
  if (s.status.phase === "removing") return "uninstall";
  if (["checking", "extracting"].includes(s.status.phase)) return "install";
  return s.install;
}
function disconnect() {
  // Keep the initiating window's intent, never another window's install.
  s.interrupted = s.install || s.interrupted;
  s.connected = false;
  s.install = false;
  s.feed = { agents: [] };
  s.workshop = null;
  $("working").hidden = true;
  delete s.stats.workshop;
  cancelArrival();
  connecting?.abort();
  net.dispose();
  clearRemoval();
}
function districts() {
  const { ready, travelLoaded, travelTotal } = s.stats;
  if (
    s.scene !== "loading" ||
    ready !== false ||
    !Number.isInteger(travelTotal) ||
    travelTotal < 1 ||
    travelTotal > 10 ||
    !Number.isInteger(travelLoaded) ||
    travelLoaded < 0 ||
    travelLoaded > travelTotal
  )
    return "";
  return t("districts") + " · " + count(travelLoaded) + " / " + count(travelTotal);
}
function updateGate() {
  const m = s.status;
  const operation = packageAction();
  const busy = s.arriving || !!operation || s.scene === "loading" || s.switching;
  const problem = s.fail || m.error || (m.phase_game === "materials" && "materials");
  const repair = m.error === "runtime_changed" || m.phase_game === "damaged";
  const installed = !!m.installed;
  $("entrance").classList.toggle("preparing", busy);
  paintText("chapter", busy ? t(ids[s.selected]) : t("edition"));
  $("call").hidden = busy || !!s.quit;
  $("loading").hidden = !busy || !!s.quit;
  $("start").disabled = !!connecting || (!s.connected && !s.fail);
  $("startText").textContent = t(
    !s.connected
      ? "retry"
      : repair
        ? "repair"
        : !installed
          ? "install"
          : ["error", "link", "unsupported", "materials"].includes(problem)
            ? "retry"
            : "enter",
  );
  $("stamp").textContent = m.version ? "V " + m.version : "";
  $("stamp").hidden = busy;
  $("options").hidden = !s.connected;
  $("options").title = t("quality");
  $("options").querySelector("span").textContent = qualityName[m.quality] || "4K UHD";
  const preset = $("gateProfile");
  preset.hidden = !s.connected || !m.profiles;
  if (!preset.hidden) {
    preset.setAttribute("aria-label", t("graphics"));
    if (preset.lang !== s.lang) {
      preset.lang = s.lang;
      preset.replaceChildren(
        ...profiles.map((key) => {
          const item = document.createElement("option");
          item.value = key;
          item.textContent = t("profile_" + key);
          return item;
        }),
      );
    }
    preset.value = m.graphics;
  }
  $("startLinks").hidden = busy || !s.connected || !!s.quit;
  const nativeDownload = window.parent !== window && params.get("host") === "desktop";
  $("setupLink").hidden = busy || !s.connected || !m.download || nativeDownload;
  $("remove").hidden = busy || !s.connected || !installed || m.staging;
  if ($("remove").hidden && $("remove").dataset.confirm) clearRemoval();
  $("quit").hidden = busy || !s.connected;
  $("music").disabled = s.quit === "quitting" || s.quit === "quitDone";
  $("quitPanel").hidden = !s.quit;
  $("quitActions").hidden = s.quit === "quitting";
  $("confirmQuit").hidden = $("cancelQuit").hidden = s.quit !== "confirmQuit";
  $("reconnect").hidden = s.quit !== "quitDone";
  $("sites").hidden = busy || !!s.quit;
  $("explain").hidden = !!s.quit;
  if (s.quit) paintText("quitMessage", t(s.quit));
  let tell = installed ? t("record") : m.total ? t("space") + " · " + fileSize(m.total) : "";
  const track = $("loading").querySelector(".track");
  if (operation) {
    paintText(
      "step",
      t(operation === "uninstall" ? "removeBusy" : m.phase === "checking" ? "check" : "extract"),
    );
    track.classList.remove("busy");
    const progress = Math.min(100, Number(m.progress || 0));
    track.setAttribute("aria-valuenow", progress);
    $("progress").style.width = progress + "%";
    $("done").textContent = progress + "%";
  } else if (busy) {
    const preparing = s.arriving
      ? "connecting"
      : m.phase_game === "verifying"
        ? "check"
        : m.phase_game === "playing"
          ? "connecting"
          : m.phase_game === "loading"
            ? "warming"
            : "start";
    paintText(
      "step",
      districts() || (s.video ? t("reveal") + " · " + t(ids[s.selected]) : t(preparing)),
    );
    track.removeAttribute("aria-valuenow");
    track.classList.add("busy");
    const seconds = Math.floor((clock() - s.boot) / 1000);
    paintText("done", !s.arriving && seconds > 0 ? count(seconds) + " " + t("sec") : "");
    tell = t(ids[s.selected] + "Sub");
  } else if (problem) {
    tell = t(
      (repair && s.fail === "missing" ? "damaged" : s.fail) ||
        (m.phase_game === "materials" && "materials") ||
        {
          runtime_changed: "damaged",
          missing_package: "missing",
          bad_manifest: "missing",
          wrong_platform: "wrongPlatform",
          disk_space: "spaceError",
          busy: "closeError",
        }[problem] ||
        "installError",
    );
  }
  $("explain").textContent = tell;
  $("explain").classList.toggle("notice", !!problem && !busy);
}
function reportDisplay() {
  // Focus can belong to a coding window on the other display. Only actual
  // document visibility affects rendering when a stream is attached.
  if (s.connected)
    send("display", s.scene === "gate" ? "gate" : document.hidden ? "hidden" : "visible");
}
async function connect() {
  if (connecting) return false;
  const attempt = new AbortController();
  connecting = attempt;
  const timeout = setTimeout(() => attempt.abort(), 12000);
  s.connected = false;
  s.fail = "";
  updateGate();
  try {
    const lang = fetch("/words.json", {
      credentials: "omit",
      cache: "no-store",
      signal: attempt.signal,
    }).then((r) => r.json());
    const [words] = await Promise.all([lang, net.open(attempt.signal)]);
    if (attempt.signal.aborted || !net.connected) throw new Error("offline");
    // Channel.open dispatched /session before the socket connected. A later
    // status can already be newer than that response while translations load.
    s.words = words;
    s.connected = true;
    send("lang", s.lang);
    reportDisplay();
    return true;
  } catch {
    if (connecting === attempt) {
      attempt.abort();
      net.dispose();
      s.fail = "network";
    }
    return false;
  } finally {
    clearTimeout(timeout);
    if (connecting === attempt) {
      connecting = null;
      updateGate();
    }
  }
}
async function reconnect(play) {
  if (!(await connect())) return;
  const previous = s.interrupted;
  s.interrupted = false;
  if (packageAction()) {
    if (previous === "install" && packageAction() === "install") s.install = "install";
    return;
  }
  // Retrying a disconnected removal must never start another installation.
  if (
    (play || previous === "install") &&
    previous !== "uninstall" &&
    s.status.installed &&
    !s.status.error &&
    !["damaged", "materials"].includes(s.status.phase_game)
  )
    await enter();
}
function onVideo() {
  firstFrameDue = 0;
  s.video = true;
  s.latest = clock();
  if (restoringVideo) {
    restoringVideo = 0;
    if (s.changing) watchArrival();
    else $("transfer").hidden = true;
  }
  finishIntro();
}
function finishIntro() {
  if (
    s.scene !== "loading" ||
    s.changing ||
    !s.ready ||
    !s.video ||
    s.stats.map !== s.selected ||
    s.cameraReady
  )
    return;
  s.cameraReady = true;
  clearTimeout(openingTimer);
  openingTimer = setTimeout(
    () => {
      s.cameraReady = false;
      if (!s.video || !s.ready || s.scene !== "loading" || s.changing || s.stats.map !== s.selected)
        return;
      s.scene = "world";
      s.switching = false;
      document.body.classList.remove("loading");
      $("entrance").classList.add("depart");
      $("hud").hidden = s.hidden;
      $("return").hidden = !s.hidden;
      $("stage").focus();
      clearTimeout(slowTimer);
      audio.accent("arrive");
      setTimeout(() => {
        if (s.scene === "world") {
          $("entrance").hidden = true;
          if (!s.hidden && !flightData()) help(t(s.third ? "playerHelp" : "pan"));
        }
      }, 1170);
      drawHud();
      if (s.tour) nextTour();
    },
    Math.max(520, 1750 - (clock() - s.boot)),
  );
}
function gate() {
  s.arriving = false;
  firstFrameDue = 0;
  restoringVideo = allowVideoRetry = 0;
  clearTimeout(slowTimer);
  clearTimeout(openingTimer);
  clearTimeout(transitTimer);
  cancelArrival();
  cancelProductionRequest();
  clearTimeout(errorTimer);
  net.stopVideo();
  resetStride();
  s.scene = "gate";
  s.video = s.ready = false;
  changeDrawer("");
  stopTour();
  showInterface(true);
  reportDisplay();
  tellHost();
  s.changing = false;
  s.waiting = false;
  s.switching = false;
  $("transfer").hidden = true;
  $("entrance").hidden = false;
  $("entrance").classList.remove("depart");
  $("hud").hidden = true;
  $("return").hidden = true;
  $("setupLink").hidden = true;
  document.body.classList.remove("loading");
  grow();
  updateGate();
  updateSound();
}
function onFailure(key) {
  if (s.quit === "quitting" || s.quit === "quitDone") return;
  if (key === "network" || key === "link") {
    disconnect();
    s.quit = "";
  }
  if (s.scene === "gate" && key !== "link") {
    s.fail = key;
    s.switching = false;
    updateGate();
    return;
  }
  if (s.switching && key !== "link") return;
  s.fail = key;
  gate();
}
async function changePackage(action) {
  const link = net.control;
  s.install = action;
  updateGate();
  try {
    await net.manage(action);
  } catch (error) {
    if (link !== net.control || s.install !== action) return;
    if (!error.status || error.status === 403) {
      onFailure("network");
      return;
    }
    s.install = false;
    onFailure(error.status === 409 ? "closeError" : "installError");
  }
}
async function start() {
  if (s.scene !== "gate" || s.quit || connecting || packageAction() || s.waiting || s.switching) return;
  s.waiting = true;
  try {
    if (!s.connected) return await reconnect(true);
    if (s.status.phase_game === "materials") await net.manage("stop");
    s.fail = "";
    if (
      !s.status.installed ||
      s.status.error === "runtime_changed" ||
      s.status.phase_game === "damaged"
    ) {
      return await changePackage("install");
    }
    await enter();
  } catch {
    onFailure(net.connected ? "unsupported" : "network");
  } finally {
    s.waiting = false;
  }
}
function armLoadingTimeout() {
  // A hidden document can suspend video callbacks for as long as it sleeps.
  clearTimeout(slowTimer);
  clearTimeout(transitTimer);
  transitTimer = undefined;
  if (document.hidden) return;
  if (s.scene === "loading") {
    slowTimer = setTimeout(() => {
      if (s.scene === "loading" && !document.hidden) onFailure("unsupported");
    }, 140000);
  } else if (s.scene === "world" && s.changing) {
    const timer = setTimeout(() => {
      if (transitTimer === timer && s.changing && !document.hidden) onFailure("error");
    }, 65000);
    transitTimer = timer;
  }
}
async function enter() {
  firstFrameDue = 0;
  s.scene = "loading";
  reportDisplay();
  s.cameraReady = s.video = s.ready = s.changing = false;
  s.stats.travelTotal = 0;
  s.boot = clock();
  s.status.phase_game = "idle";
  document.body.classList.add("loading");
  $("entrance").hidden = false;
  $("entrance").classList.remove("depart");
  $("hud").hidden = true;
  $("return").hidden = true;
  armLoadingTimeout();
  updateGate();
  await net.play(s.selected);
  setTimeout(() => {
    if (s.scene === "loading") finishIntro();
  }, 520);
}
function chooseProfile(key) {
  if (!profiles.includes(key) || !s.status.profiles) return;
  const [mode, fps] = s.status.profiles[key];
  if (s.status.graphics === key && s.status.quality === mode && s.status.eco === (fps === 30)) return;
  return resolution(mode, key);
}
$("gateProfile").addEventListener("change", (e) => chooseProfile(e.target.value));
async function resolution(mode, preset) {
  if (
    !s.connected ||
    s.quit ||
    packageAction() ||
    !resolutions.includes(mode) ||
    (!preset && s.status.quality === mode) ||
    s.switching
  )
    return;
  const link = net.control;
  const world = s.scene === "world",
    previous = s.status.quality;
  if (world) {
    s.selected = s.stats.map;
    gate();
  }
  s.status.quality = mode;
  s.switching = true;
  s.boot = clock();
  updateGate();
  try {
    const status = await net.manage("quality?mode=" + mode + (preset ? "&preset=" + preset : ""));
    if (link !== net.control) return;
    s.status.quality = status.quality || mode;
    if (preset) {
      s.status.graphics = preset;
      s.status.eco = s.status.profiles[preset][1] === 30;
    }
    s.switching = false;
    // The local streamer handshake serializes shutdown, restart and attach.
    if (world) await enter();
    else updateGate();
  } catch {
    if (link !== net.control) return;
    s.status.quality = previous;
    s.switching = false;
    onFailure("error");
  }
}
async function saveInstaller() {
  try {
    const data = await net.manage("download");
    const a = document.createElement("a");
    a.href = data.url;
    a.download = "Canopy-Setup.exe";
    a.click();
  } catch {
    note(t("missing"));
  }
}
let saving = false;
async function saveFrame() {
  if (saving || s.scene !== "world" || s.changing || !s.video) return;
  saving = true;
  const site = ids[s.stats.map];
  try {
    if (s.status.nativePhoto) {
      const { name, width, height } = await net.request("/photo");
      if (typeof name !== "string" || !name.endsWith(".png")) throw Error("Missing photograph");
      if (!s.hidden)
        note(
          t(s.status.staging ? "frameProof" : "frameSaved") +
            " · " +
            width +
            " × " +
            height +
            " · " +
            name,
          5100,
        );
      return;
    }
    if (window.parent !== window && params.get("host") === "desktop")
      throw Error("No native photo destination");
    const { blob, w, h } = await still($("screen"));
    const url = URL.createObjectURL(blob);
    try {
      const file = document.createElement("a");
      const date = new Date().toISOString().replaceAll(/[-:]/g, "").replace(".", "-");
      file.href = url;
      file.download = "Canopy-" + site + "-" + date + ".png";
      file.click();
      if (!s.hidden) note(t("frameReady") + " · " + w + " × " + h, 2000);
    } finally {
      setTimeout(() => URL.revokeObjectURL(url), 4000);
    }
  } catch {
    note(t("frameError"));
  } finally {
    saving = false;
  }
}
let admission = null,
  reprint = null,
  cameraSerial = 0;
function cancelProductionRequest() {
  admission?.controller.abort();
  admission = null;
  clearTimeout(reprint?.timer);
  reprint = null;
}
function paintAdmission() {
  const box = $("admission");
  if (!box) return;
  box.hidden = !admission;
  paintText("admission", admission?.message || "");
  $$("[data-action='load'], [data-action='pictures'], [data-edition], [data-exhibit]").forEach((b) => {
    b.setAttribute("aria-disabled", String(!!admission));
  });
}
function admissionError(status, paper) {
  return t(
    {
      403: "link",
      404: "handoffFailed",
      409: "productionBusy",
      429: "productionFull",
      503: "storageError",
    }[status] || (paper ? "badImage" : "badModel"),
  );
}
function modelBay(id) {
  const bay = workshopFor(s).bays?.findIndex((job) => job && id && job.id === id);
  return bay >= 0 ? "bay" + bay : "";
}
// One authenticated, raw body at a time. Never include a path in a request
// or echo a file name or server diagnostic in the shared player's UI.
async function submitMedia(paper, files, id = "") {
  if (s.scene !== "world" || !files.length || (id && !/^[a-f0-9]{24}$/.test(id))) return;
  if (admission) return note(t("productionBusy"));
  const request = { controller: new AbortController(), message: "" };
  const serial = cameraSerial;
  admission = request;
  let received = 0,
    failure = "",
    lastId = id;
  try {
    for (const [index, file] of files.entries()) {
      const step = index + 1 + "/" + files.length;
      request.message = t("processing") + " · " + step;
      paintAdmission();
      let route;
      if (id) route = (paper ? "/edition/" : "/exhibit/") + id;
      else {
        const ext = /\.([a-z0-9]+)$/i.exec(file.name)?.[1].toLowerCase();
        const allowed = paper ? ["png", "jpg", "jpeg", "webp"] : ["glb", "stl", "obj"];
        if (!allowed.includes(ext) || file.size < 1 || file.size > (paper ? 24 : 64) * 1024 ** 2) {
          failure ||= step + " · " + t(paper ? "badImage" : "badModel");
          continue;
        }
        route = (paper ? "/image/" : "/model/") + (ext === "jpeg" ? "jpg" : ext);
      }
      const timeout = setTimeout(() => request.controller.abort(), 90000);
      try {
        const result = await net.request(route, file, request.controller.signal);
        if (admission !== request) return;
        if (result?.ok === false) throw new Error("rejected");
        received++;
        lastId = result?.id || id;
      } catch (error) {
        if (admission !== request) return;
        const reason =
          request.controller.signal.aborted || error instanceof TypeError
            ? t("link")
            : admissionError(error.status, paper);
        failure ||= step + " · " + reason;
        if (request.controller.signal.aborted || error.status !== 422) break;
      } finally {
        clearTimeout(timeout);
      }
    }
    if (received && serial === cameraSerial && !s.changing && !s.hidden) {
      chooseView(paper ? "plotter" : id ? "model" : modelBay(lastId) || "model");
    }
    const label = id && !paper ? t("onDisplay") : t("accepted");
    const summary =
      files.length > 1 ? label + " " + received + "/" + files.length : received ? label : "";
    note([summary, failure].filter(Boolean).join(" · "), failure ? 6800 : 2800);
  } finally {
    if (admission === request) {
      admission = null;
      paintAdmission();
    }
  }
}
function importFiles(input, paper) {
  const files = Array.from(input.files);
  input.value = "";
  return submitMedia(paper, files);
}
function followReprint() {
  const command = reprint;
  if (!command) return;
  const bay = modelBay(command.id);
  if (!bay) return;
  clearTimeout(command.timer);
  reprint = null;
  if (cameraSerial === command.serial && !s.hidden && !s.changing) {
    chooseView(bay);
    note(t("accepted") + " · " + cameraName(bay, s.stats.map, t), 2400);
  }
}
function runModel() {
  const id = s.status.model?.id;
  if (admission) return note(t("productionBusy"));
  stopTour();
  clearTimeout(reprint?.timer);
  reprint = null;
  if (!id && workshopFor(s).bays?.some(Boolean)) return note(t("productionBusy"));
  note(t("processing"), 1800);
  send("reprint", true);
  if (!id) return chooseView("nozzle");
  // Wait for the station to assign the job. A later manual camera choice
  // always wins, even if admission is delayed by the queue.
  reprint = { id, serial: cameraSerial, timer: setTimeout(() => (reprint = null), 12000) };
  followReprint();
}
async function showArtifact() {
  const who = s.feed.agents[s.stats.selected];
  const edit = who?.excerpt;
  if (!s.status.extra || !edit || !["html", "obj"].includes(edit.artifact)) return;
  stopTour();
  note(t("processing"), 18000);
  try {
    const data = await net.request(
      "/from-desk",
      JSON.stringify({
        agent: who.id,
        receipt: who.receipt,
        at_ms: edit.at_ms,
        kind: edit.artifact,
      }),
    );
    if (!data.ok || data.kind !== edit.artifact) throw new Error("expired");
    if (
      s.scene !== "world" ||
      !s.status.extra ||
      !s.feed.online ||
      s.feed.agents[s.stats.selected]?.id !== who.id ||
      s.feed.agents[s.stats.selected]?.receipt !== who.receipt
    )
      return;
    changeDrawer("");
    chooseView(data.kind === "html" ? "review" : "model");
    note(t("onDisplay"));
  } catch {
    note(t("handoffFailed"));
  }
}
function showTransfer(map) {
  const district = ids[map];
  const overlay = $("transfer");
  if (district) overlay.dataset.district = district;
  else delete overlay.dataset.district;
  paintText("transit", t(district || "connecting"));
  destination.hidden = !district;
  destination.textContent = district ? t(district + "Sub") : "";
  overlay.hidden = false;
}
function pauseArrival() {
  if (!arrival) return;
  clearTimeout(arrival.timer);
  arrival.timer = undefined;
  net.cancelFrameWait();
}
function cancelArrival() {
  pauseArrival();
  arrival = null;
}
function awaitCamera() {
  if (!arrival) return;
  pauseArrival();
  arrival.ready = false;
}
function trackArrival(m, prior) {
  if (!m.ready || !Number.isInteger(m.map) || !ids[m.map]) return awaitCamera();
  if (m.map !== s.selected) {
    // Ignore packets in flight until our map is acknowledged. After that,
    // another viewer can move the shared camera while this tab is asleep.
    if (!arrival) return;
    s.selected = m.map;
    showTransfer(m.map);
    armLoadingTimeout();
  }
  if (prior.map !== m.map || prior.view !== m.view || prior.selected !== m.selected) pauseArrival();
  arrival ??= {};
  arrival.ready = true;
  watchArrival();
}
// A map command may have no intermediate stats. Its first ready packet
// acknowledges the camera, while the video decoder can still show the last
// district. Count presentations only after that acknowledgement.
function watchArrival() {
  if (!arrival?.ready || arrival.timer !== undefined || !s.video || document.hidden) return;
  const generation = net.generation;
  const current = () =>
    arrival?.timer === timer && generation === net.generation && net.connected && !document.hidden;
  const reveal = () => {
    if (!current()) return;
    cancelArrival();
    clearTimeout(transitTimer);
    s.changing = false;
    $("transfer").hidden = true;
    drawPins();
    audio.accent("arrive");
  };
  // Legacy players only report onplaying once for this entire stream.
  // A stalled frame-capable player gets one covered media-only retry.
  const measured = net.afterFrames(2, reveal);
  const timer = setTimeout(
    () => {
      if (!current()) return;
      if (!measured) return reveal();
      pauseArrival();
      retryVideo(clock());
    },
    measured ? 3500 : 600,
  );
  arrival.timer = timer;
}
function switchMap(i) {
  if (i < 0 || i > 3 || s.scene === "loading" || (s.changing && i === s.selected)) return;
  cameraSerial++;
  s.selected = i;
  audio.accent("select");
  if (s.scene === "gate") {
    grow();
    return;
  }
  changeDrawer("");
  stopTour();
  if (!s.changing && s.stats.map === i) {
    chooseView("home");
    return;
  }
  coverTravel(i);
  send("map", i);
}
function coverTravel(i) {
  cameraSerial++;
  cancelArrival();
  s.selected = i;
  s.changing = true;
  showTransfer(i);
  drawPins();
  armLoadingTimeout();
}
function forgetExcerpts() {
  for (const actor of s.feed.agents) if (actor) delete actor.excerpt;
}
function paintWorkshopBadge() {
  const value = workshopBadge(workshopFor(s), s.stats.view);
  const badge = $("working");
  if (badge.textContent === value && badge.hidden === !value) return;
  badge.hidden = !value;
  paintText("working", value);
  badge.parentElement.setAttribute("aria-label", [t("studio"), value].filter(Boolean).join(" · "));
}
function receiveWorkshop(data) {
  if (!data || !Array.isArray(data.bays) || data.bays.length !== 3) return;
  const prior = s.workshop;
  if (data.revision < prior?.revision) return;
  s.workshop = data;
  if (s.scene !== "world") return;
  followReprint();
  if (prior && data.errors > prior.errors) note(t("productionFailed"));
  if (prior && (data.completed > prior.completed || data.printed > prior.printed))
    audio.accent("complete");
  return !prior || data.revision !== prior.revision;
}
function eventFrame(m) {
  if (m.type === "status") {
    const last = s.status;
    s.status = m;
    const changed = receiveWorkshop(m.workshop);
    if (s.scene === "world") paintWorkshopBadge();
    if (m.extra === false) {
      forgetExcerpts();
    }
    if (s.drawer === "agent" && (changed || m.extra !== last.extra)) drawPanel();
    if (packageAction() && s.quit === "confirmQuit") s.quit = "";
    if (s.scene === "world" && !m.workshop && m.model?.delivered && last.model?.id !== m.model.id) {
      audio.accent("complete");
      note(t("asset") + " · " + count(m.model.triangles) + " " + t("triangles"));
      if (
        s.tour ||
        ["nozzle", "print", "proofing", "plotter", "edition", "model"].includes(s.stats.view)
      )
        chooseView("model", -1, true);
    }
    if (s.scene === "world" && m.page && m.revision !== last.revision) {
      note(t("newSite"));
      if (s.tour || s.stats.view === "review") chooseView("review", -1, true);
    }
    if (s.install === "install" && m.phase === "installed" && m.installed) {
      s.install = false;
      if (s.scene === "gate" && s.connected && net.connected)
        enter().catch(() => onFailure(net.connected ? "unsupported" : "link"));
    } else if (s.install === "uninstall" && m.phase === "idle" && !m.installed) {
      s.install = false;
    }
    if (s.install && m.phase === "error") s.install = false;
    if (m.phase_game === "materials" && s.scene !== "gate" && !s.switching) {
      onFailure("materials");
      return;
    }
    if (s.scene === "world" && m.phase_game === "idle" && last.phase_game !== "idle") {
      gate();
      return;
    }
    if (s.scene !== "gate" && !s.switching && ["damaged", "missing", "error"].includes(m.phase_game)) {
      clearTimeout(errorTimer);
      errorTimer = setTimeout(() => {
        if (s.status.phase_game === m.phase_game) onFailure(m.phase_game);
      }, 1400);
    }
    if (s.scene !== "world") updateGate();
    if (s.drawer === "config" || s.drawer === "studio") drawPanel();
  } else if (m.type === "travel") {
    if (!Number.isInteger(m.map) || !ids[m.map]) return;
    // This comes from the same ordered channel as the station's accepted
    // commands. Supersede an earlier request without echoing a new command.
    if (s.scene === "world") {
      if (s.changing && s.selected === m.map) return;
      changeDrawer("");
      stopTour();
      coverTravel(m.map);
    } else if (s.scene === "loading") {
      s.selected = m.map;
      s.changing = true;
      updateGate();
    }
  } else if (m.type === "site_error") {
    note(t("badSite"));
  } else if (m.type === "model_error" || m.type === "image_error" || m.type === "production_full") {
    clearTimeout(reprint?.timer);
    reprint = null;
    if (m.type === "image_error") return note(t("badImage"));
    if (m.type === "production_full") return note(t("productionFull"));
    note(t(m.action === "original" ? "restoreFailed" : "badModel"));
  } else if (m.type === "stats") {
    const prior = s.stats;
    if (prior.selected !== m.selected || m.view === "team") forgetExcerpts();
    if (prior.view === "ferry" && m.view !== "ferry") keys.clear();
    s.stats = m;
    syncThird();
    $("helmView").hidden = m.view !== "ferry" || !m.helm;
    if (m.view !== "ferry" || !m.helm?.power || (m.helm.auto && !prior.helm?.auto)) resetDeck();
    if (m.view === "ferry" && m.ferryView && !grabs.size && !keys.size && clock() - lastHelm > 450)
      ferryView = m.ferryView;
    const changed = receiveWorkshop(m.workshop);
    s.ready = m.ready;
    s.latest = clock();
    if (s.scene === "loading" && !s.video && !document.hidden) {
      if (!m.ready) firstFrameDue = 0;
      else if (!firstFrameDue) firstFrameDue = s.latest + 8000;
    }
    if (s.scene === "loading" && s.video && m.ready && m.map !== s.selected) {
      if (!s.changing) {
        s.changing = true;
        send("map", s.selected);
      }
    }
    if (s.changing && s.scene === "world") trackArrival(m, prior);
    if (s.scene === "loading") {
      if (m.ready && m.map === s.selected) s.changing = false;
      finishIntro();
      if (m.travelTotal || prior.travelTotal) updateGate();
    }
    if (s.scene === "world") {
      const moved = prior.selected !== m.selected || prior.map !== m.map || prior.view !== m.view;
      if (changed && ["agent", "studio"].includes(s.drawer)) drawPanel();
      else if (moved && s.drawer === "studio") {
        $$("#contents [data-view]").forEach((button) => {
          const current = button.dataset.view === m.view;
          if (button.classList.contains("machine"))
            button.setAttribute("aria-pressed", String(current));
          else button.classList.toggle("chosen", current);
        });
      } else if (moved) drawPanel();
      drawHud();
      updateSound();
    }
  } else if (m.type === "frame") {
    const previous = s.feed;
    const past = s.feed.history?.completed || 0;
    s.feed = m;
    if (!m.online || s.status.extra === false || s.stats.view === "team") forgetExcerpts();
    s.active = m.agents.filter((a) => a?.active).length;
    if (past && past < m.history?.completed && s.scene === "world") audio.accent("complete");
    if (s.scene === "world") {
      followWork();
      drawHud();
      if (s.drawer === "studio") {
        // A roster update can remove an owner without moving the print.
        for (const key of ["finished", "gallery"]) {
          const latest = resultsFor(workshopFor(s)[key], s.feed, t);
          $$("#contents ." + key + " button b").forEach((node, i) => {
            const label = latest[i]?.label || "";
            if (node.textContent !== label) node.textContent = label;
          });
        }
      }
      if (
        ["crew", "history", "agent"].includes(s.drawer) &&
        JSON.stringify(m) !== JSON.stringify(previous)
      )
        drawPanel();
    }
  }
}
function paintText(id, value) {
  const n = $(id);
  if (n && n.textContent !== value) n.textContent = value;
}
function paintMachines() {
  const jobs = machines(workshopFor(s), s.feed, t);
  $$("#contents .machine").forEach((node, i) => {
    const job = jobs[i];
    for (const [part, text] of [
      [".medium", job.format],
      [".operator", job.source],
      [".percent", job.amount],
      [".layers", job.layer],
    ]) {
      const element = node.querySelector(part);
      if (element.textContent !== text) element.textContent = text;
    }
    if (node.dataset.live !== String(job.active)) node.dataset.live = String(job.active);
    if (node.getAttribute("aria-label") !== job.summary) node.setAttribute("aria-label", job.summary);
    const amount = node.querySelector(".gauge span");
    if (amount.style.width !== job.percent + "%") amount.style.width = job.percent + "%";
  });
}
function toggleMark(id, key, value) {
  const node = $(id);
  if (node.dataset.activeIcon !== key) {
    node.dataset.activeIcon = key;
    node.innerHTML = icon(key);
  }
  if (value !== undefined) node.dataset.tip = value;
}
const deskHold = 10000,
  detailHold = 11000,
  teamHold = 9000;
const editLifetime = 45000;

function freshEdit(actor, wall) {
  if (!Array.isArray(actor.recent)) return 0;
  for (const item of actor.recent.slice(0, 4)) {
    if (!Array.isArray(item) || item.length !== 3) continue;
    const [phase, outcome, at] = item;
    if (
      phase === "writing" &&
      outcome === "done" &&
      Number.isSafeInteger(at) &&
      at > 0 &&
      at <= wall + 1000 &&
      at >= wall - editLifetime
    )
      return at;
  }
  return 0;
}

function activeDelegation(actors, seat) {
  for (const [member, parent] of teamAt(actors, seat)) {
    if (
      parent >= 0 &&
      actors[member].active === true &&
      actors[parent].active === true &&
      actors[parent].state === "running" &&
      actors[parent].activity === "delegating"
    )
      return true;
  }
  return false;
}

// An edit can drop out of the four-event strip before the next shot. Keep
// only its time and opaque turn identity, never an actor, project or source.
function followCandidates(plan, actors) {
  const wall = Date.now(),
    active = [];
  for (let seat = 0; seat < 38; seat++) {
    const actor = actors[seat];
    if (actor?.active !== true || !["running", "waiting"].includes(actor.state)) {
      plan.visits.delete(seat);
      continue;
    }
    const turn =
      typeof actor.receipt === "string" && /^[a-f0-9]{20}$/.test(actor.receipt) ? actor.receipt : "";
    let visit = plan.visits.get(seat);
    if (visit?.turn !== turn) {
      visit = { turn, seen: 0, write: 0, when: null };
      plan.visits.set(seat, visit);
    }
    visit.write = Math.max(freshEdit(actor, wall), visit.write);
    const fresh =
      visit.write > visit.seen && visit.write >= wall - editLifetime && visit.write <= wall + 1000
        ? visit.write
        : 0;
    const priority = ["building", "testing", "writing"].includes(actor.activity) ? 7500 : 0;
    active.push({ seat, actor, visit, fresh, priority });
  }
  const running = active.filter((entry) => entry.actor.state === "running");
  const pool = running.length ? running : active;
  // Prefer unseen confirmed edits, then rotate fairly. A busy tool breaks
  // ties without letting one long-running build monopolize the screen.
  return pool.sort(
    (a, b) =>
      b.fresh - a.fresh ||
      Number(a.visit.when !== null) - Number(b.visit.when !== null) ||
      (a.visit.when ?? 0) - (b.visit.when ?? 0) + b.priority - a.priority ||
      a.seat - b.seat,
  );
}

function followDetail(actor) {
  if (s.status.extra !== true) return "hands";
  const edit = actor.excerpt;
  const visible =
    edit &&
    actor.id &&
    edit.agent_id === actor.id &&
    Number.isSafeInteger(edit.at_ms) &&
    edit.at_ms > 0 &&
    Array.isArray(edit.lines) &&
    edit.lines.length > 0;
  if (edit && !visible) return "hands";
  if (visible) return "code";
  return ["testing", "building", "shell"].includes(actor.activity) ? "tools" : "hands";
}

// Follow a confirmed work item across displays and machines. Remember only
// opaque tickets currently in the room. Starting follow never replays old
// gallery results, and losing the current turn revokes a pending close-up.
function followOutput(plan, now) {
  const { bays = [], finished = [], paper, gallery = [] } = workshopFor(s);
  const stages = (plan.production ??= new Map());
  const present = new Set();
  const choices = [];
  function consider(job, view, completed = false) {
    if (!job || typeof job.ticket !== "string" || !/^[a-f0-9]{20}$/.test(job.ticket)) return;
    const seat = ownerSeat(job, s.feed);
    if (seat < 0 || !job.receipt || job.receipt !== s.feed.agents[seat].receipt) return;
    const previous = stages.get(job.ticket);
    present.add(job.ticket);
    if (completed) {
      if (previous && previous !== "complete")
        choices.push({
          ticket: job.ticket,
          view,
          seat: -1,
          stage: "complete",
          priority: 3,
          hold: 5200,
        });
      return;
    }
    if (previous === "machine" || previous === "complete") return;
    if (view === "plotter") {
      choices.push({ ticket: job.ticket, view, seat: -1, stage: "machine", priority: 0, hold: 8200 });
    } else if (
      !previous &&
      s.status.extra === true &&
      Number.isFinite(job.fraction) &&
      job.fraction < 0.7
    ) {
      choices.push({ ticket: job.ticket, view: "tools", seat, stage: "desk", priority: 2, hold: 4300 });
    } else {
      choices.push({ ticket: job.ticket, view, seat: -1, stage: "machine", priority: 1, hold: 7400 });
    }
  }
  bays.slice(0, 3).forEach((job, i) => consider(job, "bay" + i));
  consider(paper, "plotter");
  finished.slice(0, 3).forEach((job) => consider(job, "output", true));
  gallery.slice(0, 3).forEach((job) => consider(job, "edition", true));
  for (const key of stages.keys()) if (!present.has(key)) stages.delete(key);
  const pick = choices.sort((a, b) => a.priority - b.priority)[0];
  if (!pick) return false;
  for (const item of choices)
    if (item.ticket === pick.ticket || (pick.stage === "complete" && item.view === pick.view))
      stages.set(item.ticket, pick.stage);
  if (pick.seat !== s.stats.selected || pick.seat < 0) forgetExcerpts();
  plan.seat = pick.seat;
  plan.view = pick.view;
  plan.until = now + pick.hold;
  plan.returned = false;
  if (s.stats.view !== pick.view || s.stats.selected !== pick.seat || s.stats.drift)
    chooseView(pick.view, pick.seat, true);
  return true;
}

// Advance only on a fresh roster frame. A quiet connection or a suspended tab
// must never drive an independent timer through a series of stale selections.
function followWork() {
  const plan = s.follow,
    now = clock();
  if (
    !plan ||
    s.tour ||
    s.scene !== "world" ||
    !s.connected ||
    !net.connected ||
    !s.video ||
    !s.ready ||
    !s.feed.online ||
    s.stats.paused ||
    s.changing ||
    s.switching ||
    document.hidden ||
    s.drawer ||
    touches.size ||
    keys.size
  )
    return;
  const actors = s.feed.agents;
  const pool = followCandidates(plan, actors);
  if (now < plan.until) return;
  if (followOutput(plan, now)) return;
  const next = pool[0];
  if (!next) {
    plan.visits.clear();
    if (plan.view === "home") return;
    plan.view = "home";
    plan.seat = -1;
    forgetExcerpts();
    if (s.stats.view !== "home" || s.stats.drift) {
      plan.until = now + teamHold;
      chooseView("home", -1, true);
    }
    return;
  }
  const current = pool.find((entry) => entry.seat === plan.seat && entry.visit.when !== null);
  const selected = current && current.seat === s.stats.selected;
  if (selected && current.actor.state === "waiting" && plan.view === "seat") return;
  let target = next,
    view = "seat";
  if (current && plan.view === "team") {
    target = current;
  } else if (
    selected &&
    plan.view === "seat" &&
    current.actor.state === "running" &&
    !(plan.returned && next.seat !== current.seat)
  ) {
    target = current;
    view = followDetail(current.actor);
  } else if (
    selected &&
    (plan.view === "code" || plan.view === "hands") &&
    now >= plan.teamDue &&
    !next.fresh &&
    activeDelegation(actors, current.seat)
  ) {
    target = current;
    view = "team";
    plan.teamDue = now + 75000;
  }
  const { seat, visit } = target;
  visit.when = now;
  visit.seen = visit.write;
  plan.returned = plan.view === "team" && seat === plan.seat;
  plan.seat = seat;
  plan.view = view;
  plan.until = now + (view === "seat" ? deskHold : view === "team" ? teamHold : detailHold);
  if (view === "team" || seat !== s.stats.selected) forgetExcerpts();
  if (s.stats.selected !== seat || s.stats.view !== view || s.stats.drift) chooseView(view, seat, true);
}
function updateSound() {
  audio.update({ ...s.stats, active: s.active, ready: s.scene === "world" && s.ready });
}
async function toggleSound(on = !s.audio) {
  try {
    s.audio = !!(await audio.enable(on));
    updateSound();
  } catch {
    s.audio = false;
    note(t("soundOff"));
  }
  for (const name of ["music", "audio"]) {
    toggleMark(name, s.audio ? "sound" : "muted", "music");
    $(name).classList.toggle("on", s.audio);
    $(name).setAttribute("aria-pressed", String(s.audio));
  }
  drawPanel();
}
function drawHud() {
  drawFlight();
  tellHost();
  const m = s.stats,
    who = s.feed.agents?.[m.selected];
  const team = currentTeam();
  const seat = m.selected >= 0;
  paintText("region", t(ids[m.map]));
  paintText("active", s.feed.online ? count(s.active) + " " + t("active") : t("offline"));
  $("signal").className = "signal" + (s.feed.online ? (s.active ? "" : " off") : " wait");
  const hour = localTime(m.time);
  paintText("clock", hour);
  paintText("now", hour);
  paintWorkshopBadge();
  if ($("hour") && document.activeElement !== $("hour")) $("hour").value = m.time;
  if (s.drawer === "studio") paintMachines();
  paintText("speed", rate(m.speed));
  const title =
    m.view === "team"
      ? team.size
        ? [t("team"), s.feed.agents[m.members[0]].project].filter(Boolean).join(" · ")
        : t("free")
      : cameraName(m.view, m.map, t);
  paintText("shottext", title);
  if ($("shot").title !== title) $("shot").title = title;
  paintText(
    "actor",
    who?.label ? who.label + " · " + word(who.activity) : t("seat") + " " + (m.selected + 1),
  );
  toggleMark("pause", m.paused ? "play" : "pause", m.paused ? "resume" : "pause");
  $("glide").classList.toggle("on", !!m.drift);
  $("roam").classList.toggle("on", s.tour);
  $("selection").hidden = !seat;
  $("produce").hidden = seat;
  $$("[data-focus]").forEach((n) => n.classList.toggle("on", n.dataset.focus === m.view));
  $("inspect").hidden = !s.meter || !!s.drawer;
  if (s.meter) {
    const block = $("inspect");
    block.style.whiteSpace = "pre";
    block.textContent =
      (m.width || 0) +
      " × " +
      (m.height || 0) +
      "\n" +
      t("server") +
      "  " +
      Number(m.fps || 0).toFixed(1) +
      " " +
      t("fps") +
      "   " +
      Number(m.ms || 0).toFixed(1) +
      " ms\n" +
      t("viewer") +
      "  " +
      (net.fps || "—") +
      " " +
      t("fps");
    if (m.game_ms && m.render_ms) {
      block.textContent +=
        "\n" +
        t("gameTime") +
        "  " +
        m.game_ms.toFixed(1) +
        " ms" +
        "\n" +
        t("renderTime") +
        "  " +
        m.render_ms.toFixed(1) +
        " ms";
    }
    if (m.gpu_ms) block.textContent += "\nGPU  " + m.gpu_ms.toFixed(1) + " ms";
  }
  drawPins(team);
}
function currentTeam() {
  const m = s.stats;
  return m.view === "team" && m.selected === -1 && s.feed.online && m.ready
    ? projectedTeam(s.feed.agents, m.members)
    : new Map();
}
function drawPins(team = currentTeam()) {
  const enabled =
    s.pins &&
    s.stats.view !== "review" &&
    !s.hidden &&
    !s.changing &&
    !document.hidden &&
    s.scene === "world" &&
    s.stats.selected === -1;
  const focused = s.stats.view === "team";
  const keep = new Set(),
    occupied = [],
    anchors = new Map(),
    pins = new Map();
  const width = $("frame").clientWidth,
    height = $("frame").clientHeight;
  if (enabled && Array.isArray(s.stats.pins) && s.stats.pins.length <= 38) {
    for (const pin of s.stats.pins) {
      if (!Array.isArray(pin) || pin.length !== 3 || !pin.every(Number.isInteger)) continue;
      const [seat, x, y] = pin;
      if (seat < 0 || seat >= 38 || x < 250 || x > 9750 || y < 1100 || y > 9400) continue;
      pins.set(seat, pin);
    }
  }
  for (const seat of focused ? team.keys() : pins.keys()) {
    if (!pins.has(seat)) continue;
    const [, x, y] = pins.get(seat);
    const data = s.feed.agents?.[seat];
    if (!data || (!focused && !data.active)) continue;
    let node = frames.get(seat);
    if (!node) {
      node = document.createElement("button");
      node.type = "button";
      node.dataset.seat = seat;
      for (const tag of ["b", "small", "span", "em"]) node.append(document.createElement(tag));
      $("pins").append(node);
      frames.set(seat, node);
    }
    // Keep keyboard traversal in camera order as desks enter the frame.
    if (focused && $("pins").children[keep.size] !== node)
      $("pins").insertBefore(node, $("pins").children[keep.size] || null);
    const parent = team.get(seat);
    const role = parent === -1 ? "lead" : "member";
    if (focused && node.dataset.team !== role) node.dataset.team = role;
    if (!focused) delete node.dataset.team;
    const tone =
      data.state === "waiting"
        ? " wait"
        : data.state === "done"
          ? " done"
          : data.state === "error"
            ? " error"
            : data.active
              ? ""
              : " off";
    if (node.firstChild.className !== "signal" + tone) node.firstChild.className = "signal" + tone;
    const index = String(seat + 1).padStart(2, "0");
    const label = data.label && data.label !== "Agent" ? data.label : t("agent");
    const state = word(data.state === "running" ? data.activity || data.state : data.state);
    const text = label + " · " + state;
    const parts = focused ? [index, label, state] : ["", text, ""];
    parts.forEach((value, i) => {
      const item = node.children[i + 1];
      if (item.textContent !== value) item.textContent = value;
    });
    const relation = !focused
      ? ""
      : parent === -1
        ? t("coordinator")
        : t("assignedBy") + " " + t("seat") + " " + String(parent + 1).padStart(2, "0");
    const caption = [t("seat") + " " + index, relation, text, data.project].filter(Boolean).join(" · ");
    if (node.title !== caption) {
      node.title = caption;
      node.setAttribute("aria-label", caption);
    }
    const cx = (width * x) / 10000,
      cy = (height * y) / 10000;
    const w = node.offsetWidth,
      h = node.offsetHeight;
    let place = null;
    for (const dy of [0, -1.25, 1.35, -2.5]) {
      const left = Math.max(2, Math.min(width - w - 2, cx - w / 2)),
        top = cy - 1.25 * h + dy * h;
      if (top < 3 || top + h > height - 3) continue;
      if (
        occupied.every(
          (r) =>
            left + w + 5 <= r.x || left >= r.x + r.w + 5 || top + h + 3 <= r.y || top >= r.y + r.h + 3,
        )
      ) {
        place = { x: left, y: top, w, h };
        break;
      }
    }
    node.style.visibility = place ? "visible" : "hidden";
    if (place) {
      occupied.push(place);
      node.style.left = place.x + w / 2 + "px";
      node.style.top = place.y + 1.25 * h + "px";
      if (focused) anchors.set(seat, [place.x + w / 2, place.y + h / 2]);
    }
    keep.add(seat);
  }
  for (const [seat, node] of frames) {
    if (keep.has(seat)) continue;
    node.remove();
    frames.delete(seat);
  }
  // Draw only observed direct relationships between two visible labels. The
  // numeric SVG geometry shares the video's letterboxed coordinate system.
  const paths = [];
  for (const [child, parent] of team) {
    if (!anchors.has(child) || !anchors.has(parent)) continue;
    const [x, y] = anchors.get(parent),
      [u, v] = anchors.get(child);
    const arc = Math.min(20, Math.abs(x - u) * 0.07);
    paths.push("M" + x + " " + y + " Q" + (x + u) / 2 + " " + ((y + v) / 2 - arc) + " " + u + " " + v);
  }
  const d = paths.join(" "),
    links = $("teamLinks");
  if (links.getAttribute("d") !== d) links.setAttribute("d", d);
}
window.addEventListener("resize", () => drawPins());
function drawPanel() {
  if (!s.drawer) return;
  const box = $("contents"),
    scroll = box.scrollTop;
  const html = panel(s.drawer, s, t, word);
  if (box.dataset.key === s.drawer && box.innerHTML === html) return;
  if (box.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return;
  const retained =
    s.drawer === "studio" && box.dataset.key === "studio" && box.contains(document.activeElement)
      ? document.activeElement.dataset
      : null;
  box.innerHTML = html;
  box.scrollTop = box.dataset.key === s.drawer ? scroll : 0;
  box.dataset.key = s.drawer;
  if (s.drawer === "studio") {
    paintAdmission();
    if (retained) {
      const key = ["action", "view", "exhibit", "edition"].find((name) => retained[name]);
      if (key) {
        const candidate = [...box.querySelectorAll("button")].find(
          (b) => b.dataset[key] === retained[key],
        );
        candidate?.focus({ preventScroll: true });
      }
    }
  }
  paintText("panelTitle", t(s.drawer === "leave" ? "return" : s.drawer));
}
function changeDrawer(id) {
  if (id && s.third) resetStride();
  if (["agent", "studio"].includes(s.drawer) && id !== s.drawer) $("contents").replaceChildren();
  s.drawer = id || "";
  drawFlight();
  const n = $("panel");
  n.hidden = !id;
  n.classList.toggle("right", ["agent", "sun", "config", "studio", "leave"].includes(id));
  n.classList.toggle("bottom", ["agent", "studio", "views"].includes(id));
  n.classList.toggle("studio", id === "studio");
  $$("button[data-drawer]").forEach((k) =>
    k.setAttribute("aria-expanded", String(k.dataset.drawer === id)),
  );
  $("hint").hidden = true;
  $("tip").hidden = true;
  $("inspect").hidden = !!id || !s.meter;
  drawPanel();
}
function showInterface(visible) {
  cameraSerial++;
  s.hidden = !visible;
  $("hud").hidden = s.scene !== "world" || s.hidden;
  $("return").hidden = s.scene !== "world" || !s.hidden;
  changeDrawer("");
  drawPins();
  $("notice").hidden = true;
  clearTimeout(tipTimer);
  $("return").classList.remove("awake");
}
function wakeButton() {
  if (!s.hidden) return;
  $("return").classList.add("awake");
  clearTimeout(topTimer);
  topTimer = setTimeout(() => $("return").classList.remove("awake"), 1500);
}
function chooseView(key, seat = -1, automatic = false) {
  cameraSerial++;
  awaitCamera();
  if (!automatic) stopTour();
  if (s.stats.view === "team") {
    s.stats.members = [];
    drawPins();
  }
  if (s.drawer !== "agent" && s.drawer !== "studio" && s.drawer !== "history") changeDrawer("");
  if (key === "map" || key === "home" || key === "player") changeDrawer("");
  if (s.drawer === "studio" && !automatic && innerWidth <= 760) changeDrawer("");
  askedView = { third: key === "player", until: clock() + 2500 };
  syncThird();
  send("drift", false);
  if (seat >= 0) send(key, seat);
  else send("view", key);
  if (key === "ferry") {
    resetDeck();
    ferryView = 1;
    if (!automatic) help(t("helm"), 8500);
  }
  if (!automatic) audio.accent("select");
}
// The stats confirm a view several packets after it was asked for. Follow the
// request until then, so the camera picker never flashes on the way in or out.
let askedView = null;
function syncThird() {
  const actual = s.stats.view === "player";
  if (askedView && (askedView.third === actual || clock() > askedView.until)) askedView = null;
  const third = askedView ? askedView.third : actual;
  if (third === s.third) return;
  s.third = third;
  document.body.classList.toggle("third", third);
  if (!third) return resetStride();
  pointerFreed = false;
  keys.clear();
  if (s.drawer === "views") changeDrawer("");
  $("stage").focus();
  help(t("playerHelp"), 9000);
}
function cycleView(delta) {
  if (s.third) return;
  const list = viewsFor(s.stats.map).filter((k) => k !== "player");
  let i = list.indexOf(s.stats.view);
  if (i < 0) i = 0;
  chooseView(list[(i + delta + list.length) % list.length]);
}
let tourTimer,
  tourStep = 0,
  tourActor = -1;
function stopTour() {
  s.tour = false;
  s.follow = null;
  clearTimeout(tourTimer);
  $("roam").classList.remove("on");
}
function nextTour() {
  if (!s.tour || s.scene !== "world") return;
  const workshop = workshopFor(s);
  const active = (workshop.bays || []).flatMap((job, i) => (job ? ["bay" + i] : []));
  const route = [
    "home",
    "atrium",
    "walk",
    active.length ? active : "model",
    "crew",
    "proofing",
    s.stats.map === 0 ? ["tram", "ferry", "garden"] : "ride",
    "trio",
    workshop.finished?.length ? "output" : "library",
    "review",
    workshop.paper || !workshop.gallery?.length ? "plotter" : "edition",
    s.stats.map === 0 ? ["grove", "map"] : "map",
  ];
  const round = Math.floor(tourStep / route.length);
  const stop = route[tourStep++ % route.length];
  const item = Array.isArray(stop) ? stop[round % stop.length] : stop;
  if (item === "crew" || item === "trio") {
    const recent = s.feed.agents.map((a, i) => (a?.active ? i : -1)).filter((i) => i >= 0);
    const actor = recent.find((i) => i > tourActor) ?? recent[0] ?? -1;
    tourActor = actor;
    if (actor < 0) chooseView(item === "crew" ? "garden" : "line", -1, true);
    else chooseView(item === "crew" ? "seat" : "trio", actor, true);
  } else chooseView(item, -1, true);
  tourTimer = setTimeout(nextTour, ["ride", "tram", "ferry"].includes(item) ? 21500 : 14400);
}
function toggleTour() {
  if (s.tour) {
    stopTour();
    note(t("tourOff"), 1600);
    return;
  }
  s.follow = null;
  s.tour = true;
  tourStep = 0;
  $("roam").classList.add("on");
  changeDrawer("");
  nextTour();
  note(t("tourOn"), 1600);
}
async function fullscreen() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen({ navigationUI: "hide" });
  } catch {
    note(t("unsupported"));
  }
}
document.addEventListener("fullscreenchange", () => {
  $$('[data-action="expand"]').forEach((n) => {
    n.innerHTML = icon(document.fullscreenElement ? "shrink" : "full");
    n.dataset.tip = document.fullscreenElement ? "exitfull" : "full";
  });
});
function clearRemoval() {
  clearTimeout(removeTimer);
  delete $("remove").dataset.confirm;
  paintText("remove", t("remove"));
}
async function quitStation() {
  if (s.quit !== "confirmQuit" || !s.connected || packageAction()) return;
  s.quit = "quitting";
  updateGate();
  const request = new AbortController();
  const timeout = setTimeout(() => request.abort(), 12000);
  try {
    // The control socket may close before the HTTP acknowledgement arrives.
    const reply = await net.manage("exit", request.signal);
    if (reply.ok !== true) throw new Error("exit");
    s.quit = "quitDone";
    disconnect();
    s.status = {};
    if (s.audio) await toggleSound(false);
    updateGate();
    $("reconnect").focus();
  } catch (error) {
    s.quit = "";
    onFailure(error.status === 409 && net.connected ? "quitBusy" : "network");
  } finally {
    clearTimeout(timeout);
  }
}
async function action(key) {
  switch (key) {
    case "helmView":
      return switchHelm();
    case "start":
      return start();
    case "download":
      return saveInstaller();
    case "quit":
      if (s.scene !== "gate" || !s.connected || s.quit || packageAction() || s.switching) return;
      clearRemoval();
      s.quit = "confirmQuit";
      updateGate();
      $("cancelQuit").focus();
      return;
    case "cancelQuit":
      if (s.quit !== "confirmQuit") return;
      s.quit = "";
      updateGate();
      $("quit").focus();
      return;
    case "confirmQuit":
      return quitStation();
    case "reconnect":
      if (s.quit !== "quitDone") return;
      s.quit = "";
      return reconnect(false);
    case "remove": {
      if (!s.connected || s.quit || packageAction() || s.scene !== "gate") return;
      if (!$("remove").dataset.confirm) {
        $("remove").dataset.confirm = "yes";
        paintText("remove", t("confirm"));
        removeTimer = setTimeout(clearRemoval, 6500);
        return;
      }
      clearRemoval();
      return changePackage("uninstall");
    }
    case "quality":
      return resolution(resolutions[(resolutions.indexOf(s.status.quality) + 1) % resolutions.length]);
    case "language": {
      const names = Object.keys(lexicon);
      s.lang = names[(names.indexOf(s.lang) + 1) % names.length];
      applyLanguage();
      return;
    }
    case "audio":
      return toggleSound();
    case "expand":
      return fullscreen();
    case "photo":
      return saveFrame();
    case "hide":
      return showInterface(s.hidden);
    case "studio":
      if (!s.hidden) changeDrawer(s.drawer === "studio" ? "" : "studio");
      return;
    case "leave":
      return changeDrawer("leave");
    case "stop":
      gate();
      await net.manage("stop");
      break;
    case "dismiss":
      return changeDrawer("");
    case "prev":
      return cycleView(-1);
    case "next":
      return cycleView(1);
    case "speed": {
      const list = [1, 1.5, 2, 0.5];
      send("rate", list[(list.indexOf(s.stats.speed) + 1) % list.length]);
      return;
    }
    case "pause":
      send("pause", !s.stats.paused);
      return;
    case "cycle":
      send("cycle", !s.stats.cycle);
      s.stats.cycle = !s.stats.cycle;
      break;
    case "drift":
      stopTour();
      send("drift", !s.stats.drift);
      return;
    case "tour":
      return toggleTour();
    case "team": {
      const seat = s.stats.selected;
      if (
        s.scene !== "world" ||
        s.hidden ||
        s.changing ||
        !s.ready ||
        s.drawer !== "agent" ||
        !s.feed.online ||
        !teamAt(s.feed.agents, seat).size
      )
        return;
      stopTour();
      forgetExcerpts();
      changeDrawer("");
      $("stage").focus();
      send("drift", false);
      send("team", seat);
      audio.accent("select");
      return;
    }
    case "meter":
      s.meter = !s.meter;
      break;
    case "follow": {
      const willFollow = !s.follow;
      stopTour();
      if (willFollow) {
        s.follow = { visits: new Map(), seat: -1, view: "", until: 0, teamDue: 0 };
        changeDrawer("");
        followWork();
      }
      break;
    }
    case "eco":
      s.status.eco = !s.status.eco;
      send("eco", s.status.eco);
      break;
    case "pins":
      s.pins = !s.pins;
      drawPins();
      break;
    case "detail":
      s.status.extra = !s.status.extra;
      if (!s.status.extra) forgetExcerpts();
      send("detail", s.status.extra);
      break;
    case "load":
      $("upload").click();
      return;
    case "pictures":
      $("pictures").click();
      return;
    case "automatic":
      send("automatic", !workshopFor(s).automatic);
      return;
    case "presentFile":
      return showArtifact();
    case "site":
      $("webDraft").click();
      return;
    case "clearSite":
      await net.request("/site/clear");
      chooseView("review");
      return;
    case "reprint":
      return runModel();
    case "original":
      send("original", true);
      chooseView("model");
      break;
  }
  drawPanel();
}
function choose(b) {
  const a = b.dataset;
  $("tip").hidden = true;
  if (b.getAttribute("aria-disabled") === "true") return note(t("productionBusy"));
  if (a.flight) return flightAction(a.flight);
  if (a.axis) return;
  if (a.action) {
    action(a.action).catch(() => {
      s.install = false;
      note(t("link"));
      updateGate();
    });
  } else if (a.map !== undefined) switchMap(Number(a.map));
  else if (a.drawer) changeDrawer(a.drawer === s.drawer ? "" : a.drawer);
  else if (a.view) {
    if (s.drawer === "agent") changeDrawer("");
    chooseView(a.view);
  } else if (a.seat !== undefined) {
    changeDrawer("");
    chooseView("seat", Number(a.seat));
  } else if (a.focus && s.stats.selected >= 0) {
    if (s.drawer === "agent" && innerWidth <= 760) changeDrawer("");
    chooseView(a.focus, s.stats.selected);
  } else if (a.hour) {
    send("time", Number(a.hour));
    s.stats.cycle = false;
    drawPanel();
  } else if (a.preset) chooseProfile(a.preset);
  else if (a.quality) resolution(a.quality);
  else if (a.exhibit || a.edition) submitMedia(!!a.edition, [null], a.edition || a.exhibit);
}
$("stage").addEventListener("click", (e) => {
  const button = e.target.closest("button");
  if (!button || button.disabled) return;
  choose(button);
  // A locked pointer would swallow every later tap on a touch screen.
  if (button.dataset.view === "player" && e.pointerType !== "touch") capturePointer();
});
$("contents").addEventListener("input", (e) => {
  if (e.target.id === "hour") {
    send("time", Number(e.target.value));
    paintText("now", localTime(e.target.value));
  }
});
$("upload").addEventListener("change", () => importFiles($("upload"), false));
$("pictures").addEventListener("change", () => importFiles($("pictures"), true));
$("webDraft").addEventListener("change", async () => {
  const input = $("webDraft"),
    file = input.files[0];
  if (!file) return;
  input.value = "";
  if (!/\.html?$/i.test(file.name) || file.size > 1048576) {
    note(t("badSite"));
    return;
  }
  try {
    await net.request("/site/upload", file);
    chooseView("review");
  } catch {
    note(t("badSite"));
  }
});
let tipTimer;
$("hud").addEventListener("pointerover", (e) => {
  const b = e.target.closest("[data-tip]");
  if (!b || e.pointerType === "touch" || b.contains(e.relatedTarget)) return;
  clearTimeout(tipTimer);
  tipTimer = setTimeout(() => {
    if (!b.matches(":hover")) return;
    let tip = $("tip");
    tip.textContent = t(b.dataset.tip);
    tip.hidden = false;
    const r = b.getBoundingClientRect();
    const x = Math.max(
      9,
      Math.min(innerWidth - tip.offsetWidth - 9, r.x + (r.width - tip.offsetWidth) / 2),
    );
    tip.style.left = x + "px";
    tip.style.top = (r.top < innerHeight / 2 ? r.bottom + 10 : r.top - tip.offsetHeight - 10) + "px";
  }, 530);
});
$("hud").addEventListener("pointerout", (e) => {
  const b = e.target.closest("[data-tip]");
  if (b && !b.contains(e.relatedTarget)) {
    clearTimeout(tipTimer);
    $("tip").hidden = true;
  }
});
const glass = $("frame");
const touches = new Map();
let pressed = null,
  pinch = 0;
// Positions come from the rendered camera, in video coordinates without letterboxing.
const grabs = new Map();
let helmTimer = 0,
  rudder = 0,
  lever = null;
function deckPoint(e) {
  const box = glass.getBoundingClientRect();
  return { x: (e.clientX - box.left) / box.width, y: (e.clientY - box.top) / box.height };
}
function deckTarget(e) {
  const { view, ferryView, helm } = s.stats;
  if (view !== "ferry" || ferryView !== 2 || !helm) return "";
  const p = deckPoint(e);
  for (const [part, w, h] of [
    ["start", 0.032, 0.05],
    ["pilot", 0.032, 0.05],
    ["lamp", 0.032, 0.05],
    ["grip", 0.065, 0.085],
    ["rim", 0.126, 0.222],
    ["chart", 0.151, 0.116],
  ]) {
    const center = helm[part];
    if (!center) continue;
    const dx = Math.abs(p.x - center.x) / w,
      dy = Math.abs(p.y - center.y) / h;
    if (part === "rim" ? dx * dx + dy * dy <= 1 : dx <= 1 && dy <= 1) return part;
  }
  return "";
}
function resetDeck() {
  grabs.clear();
  rudder = 0;
  lever = null;
  clearInterval(helmTimer);
  helmTimer = 0;
  glass.style.cursor = "";
}
function deckPulse() {
  if (s.scene !== "world" || s.stats.view !== "ferry" || document.hidden) {
    resetDeck();
    return;
  }
  steerFerry(clock());
  if (!grabs.size && !lever) resetDeck();
}
function grabDeck(e) {
  const part = deckTarget(e);
  if (!part || e.button !== 0) return false;
  e.preventDefault();
  e.stopPropagation();
  stopTour();
  if (s.drawer) changeDrawer("");
  if (part !== "rim" && part !== "grip") {
    const action = { start: "power", pilot: "auto", lamp: "lights", chart: "chart" }[part];
    if (action === "power" || action === "auto") resetDeck();
    send("helm", 2, { action });
    return true;
  }
  if (!s.stats.helm.power) {
    help(t("engineOff"));
    return true;
  }
  if ([...grabs.values()].some((g) => g.part === part)) return true;
  glass.setPointerCapture(e.pointerId);
  const p = deckPoint(e),
    center = s.stats.helm[part];
  const dx = p.x - center.x,
    dy = (p.y - center.y) * 0.5625;
  grabs.set(e.pointerId, {
    part,
    p,
    center,
    angle: Math.atan2(dy, dx),
    central: Math.hypot(dx, dy) < 0.043,
    initial: part === "grip" ? s.stats.helm.handle : rudder,
  });
  if (part === "grip") lever = s.stats.helm.handle;
  ferryView = 2;
  glass.style.cursor = "grabbing";
  if (!helmTimer) helmTimer = setInterval(deckPulse, 90);
  deckPulse();
  return true;
}
function dragDeck(e) {
  const g = grabs.get(e.pointerId);
  if (!g) return false;
  const p = deckPoint(e);
  const clamp = (v) => Math.max(-1, Math.min(1, v));
  if (g.part === "grip") {
    lever = clamp(g.initial + (g.p.y - p.y) * 6);
    if (Math.abs(lever) < 0.075) lever = 0;
  } else if (g.central) rudder = clamp((p.x - g.p.x) * 7);
  else {
    const a = Math.atan2((p.y - g.center.y) * 0.5625, p.x - g.center.x);
    const delta = a - g.angle;
    rudder = clamp(rudder + Math.atan2(Math.sin(delta), Math.cos(delta)) / 1.98);
    g.angle = a;
  }
  if (clock() - lastHelm >= 24) deckPulse();
  return true;
}
function dropDeck(e) {
  const g = grabs.get(e.pointerId);
  if (!g) return false;
  if (e.type === "pointerup") dragDeck(e);
  grabs.delete(e.pointerId);
  if (g.part === "rim") rudder = 0;
  if (e.type !== "pointerup") lever = null;
  if (!grabs.size) glass.style.cursor = "";
  deckPulse();
  return true;
}
function switchHelm() {
  if (s.stats.view !== "ferry") return;
  ferryView = (ferryView % 4) + 1;
  stopTour();
  if (keys.size || helmTimer) steerFerry(clock());
  else send("helm", ferryView, { action: "view" });
  if (ferryView === 2 && !s.hidden) help(t("deckHelp"), 6000);
}

glass.addEventListener("lostpointercapture", dropDeck);
glass.addEventListener("contextmenu", (e) => e.preventDefault());
glass.addEventListener("pointerdown", (e) => {
  if (s.scene !== "world" || e.target.closest("button")) return;
  if (grabDeck(e) || grabs.size) return;
  e.preventDefault();
  if (s.drawer) changeDrawer("");
  $("stage").focus();
  if (s.third && e.pointerType === "mouse") return capturePointer();
  if (document.pointerLockElement === glass) document.exitPointerLock();
  else glass.setPointerCapture(e.pointerId);
  touches.set(e.pointerId, [e.clientX, e.clientY]);
  if (touches.size === 2) {
    const [a, b] = [...touches.values()];
    pinch = Math.hypot(a[0] - b[0], a[1] - b[1]);
    pressed = null;
    return;
  }
  pressed = {
    id: e.pointerId,
    x: e.clientX,
    y: e.clientY,
    lastX: e.clientX,
    lastY: e.clientY,
    kind: s.third || e.button === 2 || e.altKey || e.button === 1 ? "orbit" : "pan",
    drag: false,
    at: clock(),
  };
  glass.classList.add("dragging");
});
function userMove(type, x = 0, y = 0, value = 0) {
  if (flightData()?.stage) {
    if (type === "pan" || type === "orbit") flightCommand("look", { x: -x, y: -y });
    return;
  }
  cameraSerial++;
  stopTour();
  send(type, value, { x, y });
}
// Third person looks around without a held button. The pointer is locked when
// the browser allows it. Otherwise the free pointer turns the camera, unless
// the viewer released the lock to reach the controls.
let pointerFreed = false,
  hover = null,
  turnX = 0,
  turnY = 0,
  turnFrame = 0;
function capturePointer() {
  if (document.pointerLockElement === glass) return;
  pointerFreed = false;
  // A refusal needs no message: the free pointer turns the camera as well.
  glass.requestPointerLock?.()?.catch(() => {});
}
document.addEventListener("pointerlockchange", () => {
  hover = null;
  if (document.pointerLockElement !== glass) pointerFreed = true;
  else if (!s.third) document.exitPointerLock();
});
function look(x, y) {
  if (!s.third || s.scene !== "world" || s.changing || s.drawer) return;
  turnX += x / 1500;
  turnY += y / 1500;
  turnFrame ||= requestAnimationFrame(turn);
}
// One command per frame. A command carries at most 1, so a fast flick keeps
// its remainder for the next frame.
function turn() {
  turnFrame = 0;
  if (!s.third) turnX = turnY = 0;
  const x = Math.max(-1, Math.min(1, turnX)),
    y = Math.max(-1, Math.min(1, turnY));
  if (!x && !y) return;
  turnX -= x;
  turnY -= y;
  userMove("orbit", x, y);
  if (turnX || turnY) turnFrame = requestAnimationFrame(turn);
}
glass.addEventListener("mousemove", (e) => {
  if (document.pointerLockElement === glass) look(e.movementX, e.movementY);
});
glass.addEventListener("pointerleave", () => (hover = null));
glass.addEventListener("pointermove", (e) => {
  if (s.scene !== "world" || dragDeck(e)) return;
  if (!pressed && !grabs.size && s.stats.view === "ferry") {
    const part = deckTarget(e);
    glass.style.cursor =
      part === "rim" ? "grab" : part === "grip" ? "ns-resize" : part ? "pointer" : "";
  }
  if (e.pointerType === "mouse" && document.pointerLockElement !== glass) {
    if (hover && !pointerFreed && document.hasFocus()) look(e.clientX - hover[0], e.clientY - hover[1]);
    hover = [e.clientX, e.clientY];
  }
  if (s.hidden && e.clientX > innerWidth * 0.7 && e.clientY < innerHeight * 0.28) wakeButton();
  if (touches.has(e.pointerId)) touches.set(e.pointerId, [e.clientX, e.clientY]);
  if (touches.size > 1) {
    const [a, b] = [...touches.values()];
    const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
    if (pinch > 0 && d > 0) userMove("zoom", 0, 0, Math.log(pinch / d));
    pinch = d;
    return;
  }
  if (!pressed || e.pointerId !== pressed.id) return;
  if (Math.abs(e.clientX - pressed.x) + Math.abs(e.clientY - pressed.y) > 4) pressed.drag = true;
  if (pressed.drag) {
    const width = glass.offsetWidth;
    const dx = (e.clientX - pressed.lastX) / width;
    const dy = (e.clientY - pressed.lastY) / width;
    if (dx || dy) userMove(pressed.kind, dx, dy);
    pressed.lastX = e.clientX;
    pressed.lastY = e.clientY;
  }
});
function pointerUp(e) {
  if (dropDeck(e)) return;
  touches.delete(e.pointerId);
  if (!touches.size) glass.classList.remove("dragging");
  if (pressed && e.pointerId === pressed.id) {
    if (
      !flightData()?.stage &&
      e.type === "pointerup" &&
      !pressed.drag &&
      clock() - pressed.at < 680 &&
      e.button === 0
    ) {
      const r = glass.getBoundingClientRect();
      if (s.hidden && e.pointerType === "touch") {
        showInterface(true);
      } else if (!s.third) {
        stopTour();
        awaitCamera();
        cameraSerial++;
        send("pick", null, { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height });
      }
    }
    pressed = null;
  }
}
glass.addEventListener("pointerup", pointerUp);
glass.addEventListener("pointercancel", pointerUp);
glass.addEventListener(
  "wheel",
  (e) => {
    if (s.scene !== "world") return;
    e.preventDefault();
    const r = glass.getBoundingClientRect();
    const amount = Math.max(-0.35, Math.min(0.35, e.deltaY * (e.deltaMode === 1 ? 0.049 : 0.00147)));
    userMove(
      "zoom",
      (e.clientX - r.left) / r.width - 0.5,
      (e.clientY - r.top - r.height * 0.5) / r.width,
      amount,
    );
  },
  { passive: false },
);

// Flight controls remain local to the campus player and use its authenticated
// channel. Held controls expire on the renderer if the last key-up is lost.
const flightBits = {
  KeyR: 1,
  KeyF: 2,
  KeyW: 4,
  KeyS: 8,
  KeyA: 16,
  KeyD: 32,
  KeyQ: 64,
  KeyE: 128,
  KeyT: 256,
  KeyG: 512,
  ShiftLeft: 1024,
  ShiftRight: 1024,
};
const flightKeys = new Set(),
  flightTouches = new Map();
let flightPulse,
  flightLayout = "",
  showingFlightHelp = false;
function flightData() {
  return s.scene === "world" && s.stats.view === "kestrel" ? s.stats.flight : null;
}
function flightCommand(value, fields = {}) {
  send("flight", value, fields);
}
function sendFlightInput() {
  let mask = 0;
  if (
    flightData()?.stage === 5 &&
    !restoringVideo &&
    !s.stats.paused &&
    !document.hidden &&
    !s.drawer
  ) {
    for (const key of flightKeys) mask |= flightBits[key];
    for (const bit of flightTouches.values()) mask |= bit;
  }
  flightCommand("keys", { mask });
  for (const button of $$("#flight [data-axis]"))
    button.classList.toggle("held", Boolean(mask & Number(button.dataset.axis)));
  if (mask && !flightPulse) flightPulse = setInterval(sendFlightInput, 90);
  if (!mask) {
    clearInterval(flightPulse);
    flightPulse = undefined;
  }
}
function releaseFlight() {
  if (!flightPulse && !flightKeys.size && !flightTouches.size) return;
  flightKeys.clear();
  flightTouches.clear();
  sendFlightInput();
}
function flightAction(cmd) {
  const f = flightData();
  if (!f) return;
  if (cmd === "help") {
    showingFlightHelp = !showingFlightHelp;
    flightLayout = "";
    drawFlight();
    return;
  }
  if (cmd === "board") {
    stopTour();
    changeDrawer("");
    keys.clear();
    showingFlightHelp = false;
    if (s.stats.paused) send("pause", false);
    if (s.stats.speed !== 1) send("rate", 1);
  }
  if (cmd === "cancel" || cmd === "reset") {
    showingFlightHelp = false;
    if (s.stats.paused) send("pause", false);
  }
  if (cmd === "cancel" || cmd === "reset" || cmd === "stop") releaseFlight();
  flightCommand(cmd);
  $("stage").focus();
}
function flightShortcut(e) {
  const f = flightData();
  if (!f || s.drawer) return false;
  const code = e.code;
  if (!f.stage && code !== "Enter") return false;
  if (code in flightBits) {
    e.preventDefault();
    if (f.stage === 5 && !e.repeat && !s.stats.paused) {
      flightKeys.add(code);
      sendFlightInput();
    }
    return true;
  }
  const next = ["cabin", "chase", "seat"][f.lens];
  const command = {
    KeyC: next,
    Enter: f.stage === 0 ? "board" : f.stage === 3 ? "start" : f.stage === 8 ? "reset" : null,
    KeyX: f.stage === 3 ? "start" : "stop",
    KeyL: "leave",
    Escape: "cancel",
    KeyI: "help",
    KeyZ: "reset",
  }[code];
  if (command && (code !== "Enter" || e.target.tagName !== "BUTTON")) {
    e.preventDefault();
    if (!e.repeat) flightAction(command);
    return true;
  }
  if (
    f.stage &&
    (code === "ArrowLeft" || code === "ArrowRight" || code === "ArrowDown" || code === "ArrowUp")
  ) {
    e.preventDefault();
    flightCommand("look", {
      x: code === "ArrowLeft" ? -0.045 : code === "ArrowRight" ? 0.045 : 0,
      y: code === "ArrowUp" ? 0.055 : code === "ArrowDown" ? -0.055 : 0,
    });
    return true;
  }
  return false;
}
function drawFlight() {
  const f = flightData(),
    box = $("flight");
  if (!f || s.drawer) {
    box.hidden = true;
    releaseFlight();
    if (!f) {
      flightLayout = "";
      showingFlightHelp = false;
    }
    return;
  }
  box.hidden = false;
  $("hint").hidden = true;
  const stage = f.stage;
  box.classList.toggle("in-flight", stage >= 3 && stage <= 6);
  box.classList.toggle("has-guide", showingFlightHelp);
  box.classList.toggle("at-controls", f.lens === 0);
  const lost = stage === 8;
  const flying = stage === 5;
  const available = stage >= 3 && stage <= 6;
  if (!flying || s.stats.paused) releaseFlight();
  const layout = [stage, f.lens, showingFlightHelp, s.lang].join("/");
  if (layout !== flightLayout) {
    flightLayout = layout;
    const button = (cmd, key, primary = false) =>
      '<button type="button" class="' +
      (primary ? "go" : "") +
      '" data-flight="' +
      cmd +
      '">' +
      t(key) +
      "</button>";
    const lens = ["seat", "cabin", "chase"]
      .map(
        (cmd, i) =>
          '<button type="button" data-flight="' +
          cmd +
          '" aria-pressed="' +
          (i === f.lens) +
          '">' +
          t(["pit", "salon", "chase"][i]) +
          "</button>",
      )
      .join("");
    const meters = ["velocity", "height", "climb", "thrust", "vector", "fuel", "heat"]
      .map((key) => "<div><small>" + t(key) + '</small><b id="fly-' + key + '"></b></div>')
      .join("");
    const pairs = [
      ["R", "F", "thrust"],
      ["W", "S", "pitchAxis"],
      ["A", "D", "bankAxis"],
      ["Q", "E", "yawAxis"],
      ["T", "G", "vector"],
    ];
    const pad = pairs
      .map(
        ([a, b, label], i) =>
          "<div><span>" +
          t(label) +
          '</span><button data-axis="' +
          (1 << (2 * i)) +
          '">' +
          a +
          '</button><button data-axis="' +
          (2 << (2 * i)) +
          '">' +
          b +
          "</button></div>",
      )
      .join("");
    box.innerHTML =
      (stage
        ? '<div class="fly-label"><b>K06</b><span role="status">' +
          t(
            [
              "",
              "pendingFlight",
              "boarding",
              "onDeck",
              "spooling",
              "flightActive",
              "spinDown",
              "departing",
              "flightLost",
            ][stage],
          ) +
          '</span><output id="fly-rpm"></output></div>'
        : "") +
      (available ? '<div class="fly-data">' + meters + "</div>" : "") +
      (available
        ? '<div class="fly-range"><span id="fly-home"></span><strong id="fly-alert"></strong></div>'
        : "") +
      (lost ? "<p>" + t(["", "hardLanding", "impact", "flightLimit"][f.impact]) + "</p>" : "") +
      (showingFlightHelp
        ? '<section class="fly-help"><p>' +
          t("airGuide") +
          "</p><p>" +
          t("landingGuide").replace("{limit}", f.limit) +
          "</p><p>" +
          t("keyGuide") +
          "</p></section>"
        : "") +
      (flying
        ? '<div class="fly-pad">' + pad + '<button data-axis="1024">' + t("boost") + "</button></div>"
        : "") +
      '<div class="fly-actions">' +
      (!stage ? button("board", "board", true) : "") +
      (stage === 3 ? button("start", "ignition", true) + button("leave", "walkOff") : "") +
      (flying || stage === 4 ? button("stop", "shutDown") : "") +
      (available ? lens : "") +
      (lost ? button("reset", "retryFlight", true) : "") +
      (available || !stage ? button("help", "flightHelp") : "") +
      (stage ? button("cancel", "endFlight") : "") +
      "</div>" +
      (flying && f.lens !== 1
        ? '<div class="fly-reticle" aria-hidden="true"><div id="fly-bank"><i></i><i></i></div><b>+</b><small id="fly-course"></small></div>'
        : "");
  }
  const shutdown = box.querySelector('[data-flight="stop"]');
  if (shutdown) shutdown.hidden = f.air;
  if (stage) paintText("fly-rpm", Math.round(100 * f.rpm) + "% N1");
  if (available) {
    for (const [k, v] of Object.entries({
      velocity: Math.round(f.speed) + " km/h",
      height: f.height.toFixed(1) + " m",
      climb: (f.climb > 0 ? "+" : "") + f.climb.toFixed(1) + " m/s",
      thrust: Math.round(f.power * 100) + "%",
      vector: Math.round(f.tilt * 90) + "°",
      fuel: Math.round(f.fuel * 100) + "%",
      heat: Math.round(f.heat * 100) + "%",
    }))
      paintText("fly-" + k, v);
    paintText(
      "fly-home",
      "H 06   " +
        Math.round(f.home) +
        " m  " +
        (f.home < 1 ? "◎" : (f.bearing < 0 ? "◀ " : "▶ ") + Math.round(Math.abs(f.bearing)) + "°"),
    );
    paintText(
      "fly-alert",
      t(
        f.hot
          ? "overheat"
          : f.stall
            ? "stall"
            : f.home > f.limit * 0.8 || f.height > 300
              ? "nearLimit"
              : f.boost
                ? "boost"
                : f.air && f.height < 9 && f.climb < -2.25
                  ? "sink"
                  : flying && !f.air
                    ? "liftHint"
                    : "",
      ),
    );
  }
  if ($("fly-bank")) {
    $("fly-bank").style.transform =
      "translateY(" + Math.max(-92, Math.min(92, f.pitch * 3.1)) + "px) rotate(" + -f.roll + "deg)";
    paintText("fly-course", String(Math.round(f.heading) % 360).padStart(3, "0") + "°");
  }
}
$("flight").addEventListener("pointerdown", (e) => {
  const target = e.target.closest("[data-axis]");
  if (!target) return;
  e.preventDefault();
  target.setPointerCapture(e.pointerId);
  flightTouches.set(e.pointerId, Number(target.dataset.axis));
  sendFlightInput();
});
for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
  $("flight").addEventListener(event, (e) => {
    if (flightTouches.delete(e.pointerId)) sendFlightInput();
  });
}
window.addEventListener("keyup", (e) => {
  if (flightKeys.delete(e.code)) sendFlightInput();
});
window.addEventListener("blur", () => {
  releaseFlight();
  if (flightData()?.stage === 5 && !s.stats.paused) send("pause", true);
});

const keys = new Set();
let strideTimer;
function stride() {
  const x = Number(keys.has("d")) - Number(keys.has("a"));
  const y = Number(keys.has("w")) - Number(keys.has("s"));
  send("stride", keys.has("shift"), { x, y });
  clearTimeout(strideTimer);
  strideTimer = x || y ? setTimeout(stride, 65) : undefined;
}
function resetStride() {
  if (document.pointerLockElement === glass) document.exitPointerLock();
  keys.clear();
  if (strideTimer) stride();
}
let lastKey = 0;
let ferryView = 1;
let lastHelm = -Infinity;
function steerFerry(now) {
  stopTour();
  lastHelm = now;
  const axis = (plus, minus) => Number(keys.has(plus)) - Number(keys.has(minus));
  if (keys.has("w") || keys.has("s")) lever = null;
  send("helm", ferryView, {
    x: axis("d", "a") || rudder,
    y: lever ?? axis("w", "s"),
    ...(lever !== null ? { lever: true } : {}),
  });
}
window.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.altKey || e.metaKey || ["INPUT", "SELECT"].includes(e.target.tagName)) return;
  const key = e.key.toLowerCase();
  if (key === "escape" && s.quit === "confirmQuit") {
    action("cancelQuit");
    return;
  }
  if (s.scene === "gate" && key === "enter" && e.target.tagName !== "BUTTON") {
    e.preventDefault();
    start();
    return;
  }
  if (s.scene !== "world") return;
  if (flightShortcut(e)) return;
  if (key === "escape") {
    // Browsers usually keep this first press to themselves. Where the page
    // sees it too, it still only frees the pointer.
    if (document.pointerLockElement === glass) document.exitPointerLock();
    else if (s.hidden) showInterface(true);
    else if (s.drawer) changeDrawer("");
    else if (s.tour || s.follow) stopTour();
    else chooseView("home");
    return;
  }
  if (key === "v" && (s.third || s.stats.view !== "ferry")) {
    if (e.repeat) return;
    chooseView(s.third ? "home" : "player");
    if (s.third) capturePointer();
    return;
  }
  if (s.third) {
    if (s.drawer && ["w", "a", "s", "d", "shift", " "].includes(key)) return;
    if (key === " ") {
      e.preventDefault();
      if (!e.repeat) send("jump", true);
      return;
    }
    if (["w", "a", "s", "d", "shift"].includes(key)) {
      e.preventDefault();
      if (!e.repeat) {
        keys.add(key);
        stride();
      }
      return;
    }
  }
  if (key === " " && e.target.tagName === "BUTTON") return;
  if (s.stats.view === "ferry" && key === "v") {
    e.preventDefault();
    if (!e.repeat) switchHelm();
    return;
  }
  const shortcuts = {
    h: "hide",
    p: "photo",
    f: "expand",
    t: "tour",
    " ": "pause",
    arrowleft: "prev",
    arrowright: "next",
    m: "audio",
    b: "studio",
  };
  if (key in shortcuts) {
    e.preventDefault();
    if (!e.repeat) action(shortcuts[key]);
  } else if (key === "0" || key === "home") chooseView("home");
  else if (/^[1-4]$/.test(key)) switchMap(Number(key) - 1);
  else if (
    ["w", "a", "s", "d", "q", "e", "+", "-", "=", "r", "c", "arrowup", "arrowdown"].includes(key)
  ) {
    e.preventDefault();
    if (!keys.size) {
      lastKey = clock();
      requestAnimationFrame(motion);
    }
    keys.add(key);
  }
});
window.addEventListener("keyup", (e) => {
  const key = e.key.toLowerCase();
  if (!keys.delete(key)) return;
  if (s.third && ["w", "a", "s", "d", "shift"].includes(key)) stride();
  else if (s.scene === "world" && s.stats.view === "ferry" && /^[wasd]$/.test(key)) steerFerry(clock());
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) resetStride();
});
window.addEventListener("blur", () => {
  const driven = helmTimer || keys.size;
  resetDeck();
  resetStride();
  if (driven && s.stats.view === "ferry") steerFerry(clock());
  pressed = null;
  touches.clear();
  glass.classList.remove("dragging");
});
function motion(now) {
  if (s.scene !== "world") keys.clear();
  if (!keys.size) return;
  const dt = Math.max(0.001, Math.min((now - lastKey) / 1000, 0.065));
  lastKey = now;
  const down = (k) => (keys.has(k) ? 1 : 0);
  let x = down("a") - down("d"),
    y = down("w") - down("s");
  if (!s.third && s.stats.view === "ferry" && (x || y)) {
    if (now - lastHelm >= 45) steerFerry(now);
  } else if (!s.third && (x || y)) userMove("pan", x * dt * 0.43, y * dt * 0.32);
  x = down("e") - down("q");
  y = down("arrowdown") - down("arrowup");
  if (x || y) userMove("orbit", x * dt * 0.35, y * dt * 0.34);
  const z = down("-") - down("+") - down("=");
  if (z) userMove("zoom", 0, 0, z * dt * 1.41);
  const v = down("r") - down("c");
  if (v) userMove("rise", 0, 0, v * dt * 0.32);
  requestAnimationFrame(motion);
}
// A healthy control channel can outlive a stalled decoder. Reattach once,
// without restarting the shared game, changing resolution or replaying a
// stale desk selection. A persistent failure goes back to the quality menu.
function recoverVideo(now) {
  // Cold map loads have their own budget. Once the renderer is live, a
  // missing first frame needs the same recovery as a stalled decoder.
  if (s.scene === "loading" && !s.video && firstFrameDue && now >= firstFrameDue) {
    if (!net.connected || now - s.latest > 5000) return onFailure("link");
    if (restoringVideo) return onFailure("unsupported");
    firstFrameDue = now + 12000;
    return retryVideo(now);
  }
  if (s.scene !== "world" || s.switching) return;
  if (restoringVideo) {
    if (now - restoringVideo > 16000) onFailure("unsupported");
    return;
  }
  if (s.changing || !net.last || now - net.last <= 7000) return;
  if (now - net.last > 30000) return onFailure("unsupported");
  if (now < allowVideoRetry || !s.connected || !net.connected || !s.ready || now - s.latest > 2400)
    return;
  retryVideo(now);
}
function retryVideo(now) {
  if (now < allowVideoRetry) return onFailure("unsupported");
  restoringVideo = now;
  allowVideoRetry = now + 60000;
  s.video = false;
  forgetExcerpts();
  tellHost();
  if (s.drawer === "agent") changeDrawer("");
  if (s.scene === "world" && !s.changing) showTransfer();
  releaseFlight();
  net.play(s.stats.map, Boolean(flightData()?.stage)).catch(() => {
    if (restoringVideo === now) onFailure("unsupported");
  });
}
function tick() {
  if (document.hidden) return;
  if (s.scene === "loading" || packageAction() || s.switching) updateGate();
  if (s.scene === "loading" && s.video && !s.ready && clock() - s.latest > 16000) onFailure("link");
  if (s.scene === "world" && !s.changing && s.latest > 0 && clock() - s.latest > 30000)
    onFailure("link");
  recoverVideo(clock());
}
document.addEventListener("visibilitychange", () => {
  firstFrameDue = 0;
  if (document.hidden) releaseFlight();
  reportDisplay();
  armLoadingTimeout();
  if (document.hidden) pauseArrival();
  else watchArrival();
  drawPins();
  if (!document.hidden) {
    // The onplaying fallback never reports decoded frame timestamps.
    if (net.last) net.last = clock();
    if (restoringVideo) restoringVideo = clock();
    s.latest = clock();
  }
});
let restoreWorld = false;
window.addEventListener("pagehide", (event) => {
  releaseFlight();
  clearInterval(ticker);
  cancelProductionRequest();
  cancelArrival();
  clearTimeout(transitTimer);
  restoreWorld = s.scene === "world" || s.scene === "loading";
  if (s.scene === "world") s.selected = s.stats.map;
  if (!event.persisted) {
    connecting?.abort();
    net.dispose();
    audio.dispose();
    return;
  }
  // A restored document keeps its JS state but none of the disposed sockets.
  if (s.quit !== "quitDone") s.quit = "";
  disconnect();
  connecting = null;
  gate();
  if (s.audio) toggleSound(false);
});
window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  clearInterval(ticker);
  ticker = setInterval(tick, 420);
  if (!s.quit) reconnect(restoreWorld).catch(() => onFailure("link"));
});
paintIcons();
applyLanguage();
let ticker = setInterval(tick, 420);
async function arrive() {
  const online = await connect();
  const join = s.arriving;
  s.arriving = false;
  // Consume the launch request once. A return to the menu, an interrupted
  // transfer or a damaged installation must never trigger a package write.
  if (
    online &&
    join &&
    s.connected &&
    s.status.installed &&
    !s.status.error &&
    !packageAction() &&
    !["damaged", "missing", "error", "materials"].includes(s.status.phase_game)
  ) {
    await start();
  } else {
    updateGate();
  }
}
arrive();
