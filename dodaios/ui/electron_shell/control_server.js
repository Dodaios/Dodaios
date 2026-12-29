"use strict";

const crypto = require("node:crypto");
const http = require("node:http");

const MAX_BODY_BYTES = 1024 * 1024;

function constantTimeMatch(expected, actual) {
  if (typeof expected !== "string" || typeof actual !== "string" || !expected) {
    return false;
  }
  const a = Buffer.from(expected, "utf8");
  const b = Buffer.from(actual, "utf8");
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    req.on("data", (chunk) => {
      total += chunk.length;
      if (total > MAX_BODY_BYTES) {
        reject(new Error("Request body too large"));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      if (chunks.length === 0) {
        resolve({});
        return;
      }
      try {
        const parsed = JSON.parse(Buffer.concat(chunks).toString("utf8"));
        resolve(parsed && typeof parsed === "object" ? parsed : {});
      } catch (err) {
        reject(err);
      }
    });
    req.on("error", reject);
  });
}

function sendJson(res, status, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Content-Length": Buffer.byteLength(body),
    "Cache-Control": "no-store",
  });
  res.end(body);
}

/**
 * Loopback-only authenticated HTTP server allowing the Python FastAPI backend
 * (`ElectronDesktopHost`) to control Electron windows and embedded browser
 * `WebContentsView` surfaces safely.
 */
function createControlServer({ token, handlers }) {
  const server = http.createServer(async (req, res) => {
    const provided = req.headers["x-dodaios-shell-token"];
    if (Array.isArray(provided) || !constantTimeMatch(token, provided)) {
      sendJson(res, 401, { ok: false, reason: "unauthorized" });
      return;
    }
    const url = new URL(req.url || "/", "http://127.0.0.1");
    const routeKey = `${req.method || "GET"} ${url.pathname}`;
    const handler = Object.hasOwn(handlers, routeKey) ? handlers[routeKey] : null;
    if (typeof handler !== "function") {
      sendJson(res, 404, { ok: false, reason: "not_found", route: routeKey });
      return;
    }
    try {
      const body = req.method === "GET" || req.method === "HEAD" ? {} : await readJsonBody(req);
      const result = await handler(body, url.searchParams);
      sendJson(res, 200, result === undefined ? { ok: true } : result);
    } catch (err) {
      sendJson(res, 500, {
        ok: false,
        reason: err && err.message ? String(err.message).slice(0, 500) : "internal_error",
      });
    }
  });

  server.keepAliveTimeout = 60_000;
  server.headersTimeout = 65_000;

  return {
    listen() {
      return new Promise((resolve, reject) => {
        server.once("error", reject);
        server.listen(0, "127.0.0.1", () => {
          server.removeListener("error", reject);
          const addr = server.address();
          resolve({
            host: "127.0.0.1",
            port: addr && typeof addr === "object" ? addr.port : 0,
            url: `http://127.0.0.1:${addr && typeof addr === "object" ? addr.port : 0}`,
          });
        });
      });
    },
    close() {
      return new Promise((resolve) => {
        // Drop idle keep-alive sockets immediately so shutdown never stalls.
        if (typeof server.closeIdleConnections === "function") {
          server.closeIdleConnections();
        }
        server.close(() => resolve());
        if (typeof server.closeAllConnections === "function") {
          server.closeAllConnections();
        }
      });
    },
  };
}

module.exports = { createControlServer, constantTimeMatch };
