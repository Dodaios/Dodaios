// The only media path is the local UE WebRTC sender. No camera, microphone,
// application input forwarding, discovery server or STUN service is needed.
// A decoder can advertise AV1 support yet fail to recover after large
// intra frames at 2160p. Prefer the locally tested H.264 path, with VP9 as
// the independent software fallback. Never invent an RTP capability.
export function preferVideo(peer, sdp, receiver = globalThis.RTCRtpReceiver) {
  const available = receiver?.getCapabilities?.("video")?.codecs;
  if (!available?.length || !peer.getTransceivers) return false;
  const offered = new Set(
    [...sdp.matchAll(/^a=rtpmap:\d+ (\w+)\/90000/gim)].map((m) => "video/" + m[1].toLowerCase()),
  );
  const wanted = ["video/h264", "video/vp9"].filter((mime) => offered.has(mime));
  const codecs = wanted.flatMap((mime) => available.filter((c) => c.mimeType.toLowerCase() === mime));
  if (!codecs.length) return false;
  for (const codec of available) {
    if (
      ["video/rtx", "video/red", "video/ulpfec", "video/flexfec-03"].includes(
        codec.mimeType.toLowerCase(),
      )
    )
      codecs.push(codec);
  }
  let applied = false;
  for (const item of peer.getTransceivers()) {
    if (item.receiver?.track?.kind !== "video" || typeof item.setCodecPreferences !== "function")
      continue;
    try {
      item.setCodecPreferences(codecs);
      applied = true;
    } catch (e) {
      // Some engines advertise receive-only profiles that cannot be set
      // on a transceiver. Preserve their platform default in that case.
      if (
        ![
          "InvalidModificationError",
          "InvalidAccessError",
          "NotSupportedError",
          "InvalidStateError",
        ].includes(e?.name)
      )
        throw e;
    }
  }
  return applied;
}

export function needsSoftwareProfile(receiver = globalThis.RTCRtpReceiver) {
  const formats = receiver?.getCapabilities?.("video")?.codecs;
  return (
    !!formats?.length &&
    !formats.some((c) => c.mimeType.toLowerCase() === "video/h264") &&
    formats.some((c) => /^(video\/vp8|video\/vp9)$/i.test(c.mimeType))
  );
}

export class Channel {
  constructor(node, onMessage, onVideo, onError) {
    this.node = node;
    this.event = onMessage;
    this.notify = onVideo;
    this.error = onError;
    this.generation = 0;
    this.last = 0;
    this.token = "";
    this.frameWait = null;
    this.fps = 0;
    this.measure = 0;
    this.closed = false;
  }
  get connected() {
    return !this.closed && this.control?.readyState === WebSocket.OPEN;
  }
  async open(signal) {
    this.closed = false;
    const r = await fetch("/session", {
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
      signal,
    });
    if (!r.ok) throw new Error("offline");
    const config = await r.json();
    if (this.closed || signal?.aborted) throw new Error("cancelled");
    this.token = config.token;
    delete config.token;
    this.event(config);
    this.control = this.socket("control");
    return await new Promise((ok, fail) => {
      const socket = this.control;
      const timer = setTimeout(() => {
        socket.close();
        fail(new Error("timeout"));
      }, 8500);
      socket.onopen = () => {
        clearTimeout(timer);
        ok(config);
      };
      socket.onmessage = ({ data }) => {
        if (this.control === socket && this.connected) this.event(JSON.parse(data));
      };
      socket.onclose = () => {
        clearTimeout(timer);
        if (this.control === socket && !this.closed) this.error("link");
        fail(new Error("closed"));
      };
    });
  }
  socket(name, args = {}) {
    const params = new URLSearchParams({ token: this.token, ...args });
    return new WebSocket("ws://" + location.host + "/" + name + "?" + params);
  }
  send(payload) {
    if (this.control?.readyState === WebSocket.OPEN) this.control.send(JSON.stringify(payload));
  }
  async request(path, body = null, signal) {
    const r = await fetch(path, {
      method: "POST",
      credentials: "omit",
      redirect: "error",
      headers: { "X-Canopy-Session": this.token },
      body,
      signal,
    });
    if (!r.ok) throw Object.assign(new Error("rejected"), { status: r.status });
    return r.json();
  }
  manage(action, signal) {
    return this.request("/manage/" + action, null, signal);
  }
  // Share the decoder's existing callback. Visibility changes can update
  // the liveness clock without a single new frame reaching the compositor.
  afterFrames(count, done) {
    if (!this.node.requestVideoFrameCallback) return false;
    this.frameWait = { count, done };
    return true;
  }
  cancelFrameWait() {
    this.frameWait = null;
  }
  async play(map, keepViewer = false) {
    // The station releases the pilot when the last screen disconnects.
    // Keep that screen registered until the replacement has been accepted.
    const old = keepViewer && this.stream?.readyState === WebSocket.OPEN;
    const previous = old ? { stream: this.stream, peer: this.peer } : null;
    if (previous) this.stream = this.peer = null;
    this.stopVideo();
    this.previous = previous;
    const id = this.generation;
    const socket = (this.stream = this.socket("screen", {
      map: String(map),
      ...(needsSoftwareProfile() ? { profile: "compat" } : {}),
    }));
    const peer = (this.peer = new RTCPeerConnection({
      iceServers: [],
      bundlePolicy: "max-bundle",
      rtcpMuxPolicy: "require",
    }));
    const send = (packet) => {
      if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(packet));
    };
    const candidates = [];
    let active = false;
    const me = () => id === this.generation;
    socket.onopen = () => {
      if (me()) this.closePrevious();
    };
    peer.onicecandidate = ({ candidate }) => {
      if (me() && candidate) send({ type: "iceCandidate", candidate: candidate.toJSON() });
    };
    peer.ontrack = ({ track }) => {
      if (!me() || track.kind !== "video") return;
      this.node.srcObject = new MediaStream([track]);
      this.node.muted = true;
      this.node.play().catch(() => {
        if (me()) this.error("unsupported");
      });
      let presented = 0,
        time = 0,
        count = 0;
      const tick = (stamp, meta) => {
        if (!me()) return;
        this.last = performance.now();
        if (meta.width > 64 && meta.presentedFrames > presented) {
          presented = meta.presentedFrames;
          const wait = this.frameWait;
          if (wait && --wait.count === 0) {
            this.cancelFrameWait();
            wait.done();
          }
        }
        if (!active && meta.width > 64) {
          active = true;
          this.notify();
          time = stamp;
          count = meta.presentedFrames;
        }
        if (stamp - time > 900) {
          this.fps = Math.round(((meta.presentedFrames - count) * 1000) / (stamp - time));
          count = meta.presentedFrames;
          time = stamp;
        }
        this.callback = this.node.requestVideoFrameCallback(tick);
      };
      if (this.node.requestVideoFrameCallback) {
        this.callback = this.node.requestVideoFrameCallback(tick);
      } else
        this.node.onplaying = () => {
          if (me() && !active) {
            active = true;
            this.notify();
          }
        };
    };
    peer.onconnectionstatechange = () => {
      if (me() && peer.connectionState === "failed") this.error("unsupported");
    };
    socket.onclose = () => {
      if (me()) this.error("link");
    };
    let order = Promise.resolve();
    socket.onmessage = ({ data }) => {
      order = order
        .then(async () => {
          if (!me()) return;
          const message = JSON.parse(data);
          if (message.type === "offer") {
            await peer.setRemoteDescription({ type: "offer", sdp: message.sdp });
            for (const candidate of candidates.splice(0)) await peer.addIceCandidate(candidate);
            preferVideo(peer, message.sdp);
            const answer = await peer.createAnswer();
            await peer.setLocalDescription(answer);
            send({ type: "answer", sdp: peer.localDescription.sdp });
          } else if (["iceCandidate", "icecandidate", "candidate"].includes(message.type)) {
            const value = message.candidate ?? message.iceCandidate;
            const candidate =
              typeof value === "string"
                ? {
                    candidate: value,
                    sdpMLineIndex: message.sdpMLineIndex ?? 0,
                    sdpMid: message.sdpMid,
                  }
                : value;
            if (!candidate) return;
            if (peer.remoteDescription) await peer.addIceCandidate(candidate);
            else candidates.push(candidate);
          } else if (message.type === "ping") send({ ...message, type: "pong" });
        })
        .catch((cause) => {
          if (me()) this.error("unsupported", cause);
        });
    };
  }
  closePrevious() {
    this.previous?.stream.close();
    this.previous?.peer?.close();
    this.previous = null;
  }
  stopVideo() {
    this.generation++;
    this.closePrevious();
    this.cancelFrameWait();
    if (this.callback) this.node.cancelVideoFrameCallback?.(this.callback);
    this.node.onplaying = null;
    this.callback = null;
    this.stream?.close();
    this.stream = null;
    this.peer?.close();
    this.peer = null;
    this.node.srcObject = null;
    this.fps = 0;
    this.last = 0;
  }
  dispose() {
    this.closed = true;
    this.stopVideo();
    this.control?.close();
    this.control = null;
    this.token = "";
  }
}
// Copy only the current native stream frame at its delivered resolution.
// The canvas is transient and never enters the scene or the user interface.
export function still(video, doc = document) {
  const { videoWidth: w, videoHeight: h } = video;
  if (!w || !h || w > 7680 || h > 4320 || video.readyState < 2)
    return Promise.reject(new Error("No decoded frame"));
  return new Promise((resolve, reject) => {
    const canvas = doc.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const context = canvas.getContext("2d", { alpha: false });
    if (!context) throw Error("No frame buffer");
    context.drawImage(video, 0, 0, w, h);
    canvas.toBlob((blob) => {
      canvas.width = 0;
      canvas.height = 0;
      if (blob?.size) resolve({ blob, w, h });
      else reject(new Error("Export failed"));
    }, "image/png");
  });
}
