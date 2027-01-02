import { beforeEach, describe, expect, it } from "vitest";
import {
  BROWSER_URL_KEY,
  browserFrameSandbox,
  getBrowserSearchEngine,
  isTransientChallengeUrl,
  localPreviewUrl,
  normalizeBrowserAddress,
  readBrowserInput,
  rememberBrowserAddress,
  restoredBrowserAddress,
  setBrowserSearchEngine,
  wordFromBrokenAddress,
} from "./browserAddress";

beforeEach(() => {
  localStorage.clear();
});

describe("normalizeBrowserAddress", () => {
  it("sends bare ports and local hosts over http", () => {
    expect(normalizeBrowserAddress("5173")).toBe("http://localhost:5173/");
    expect(normalizeBrowserAddress(":3000/app")).toBe("http://localhost:3000/app");
    expect(normalizeBrowserAddress("localhost:8080")).toBe("http://localhost:8080/");
    expect(normalizeBrowserAddress("127.0.0.1:4321/x?y=1")).toBe("http://127.0.0.1:4321/x?y=1");
  });

  it("adds https to other hosts and keeps explicit web schemes", () => {
    expect(normalizeBrowserAddress("  example.com/docs ")).toBe("https://example.com/docs");
    expect(normalizeBrowserAddress("http://intranet.test")).toBe("http://intranet.test/");
  });

  it("refuses non-web schemes, blanks and text with spaces", () => {
    expect(normalizeBrowserAddress("javascript:alert(1)")).toBeNull();
    expect(normalizeBrowserAddress("file:///etc/passwd")).toBeNull();
    expect(normalizeBrowserAddress("")).toBeNull();
    expect(normalizeBrowserAddress("two words")).toBeNull();
  });
});

describe("readBrowserInput", () => {
  it("searches with DuckDuckGo by default for a single word and for text with spaces", () => {
    expect(readBrowserInput("weather")).toEqual({
      kind: "search", query: "weather", url: "https://duckduckgo.com/?q=weather",
    });
    expect(readBrowserInput("  flüge münchen dubai ")).toEqual({ // i18n-allow: a typed search
      kind: "search", query: "flüge münchen dubai", // i18n-allow: a typed search
      url: "https://duckduckgo.com/?q=fl%C3%BCge%20m%C3%BCnchen%20dubai",
    });
    expect(readBrowserInput("javascript: alert(1)")?.kind).toBe("search");
  });

  it("respects the chosen search engine preference", () => {
    expect(getBrowserSearchEngine()).toBe("duckduckgo");
    setBrowserSearchEngine("ecosia");
    expect(getBrowserSearchEngine()).toBe("ecosia");
    expect(readBrowserInput("vite docs")).toEqual({
      kind: "search", query: "vite docs", url: "https://www.ecosia.org/search?q=vite%20docs",
    });
    expect(readBrowserInput("vite docs", "google")).toEqual({
      kind: "search", query: "vite docs", url: "https://www.google.com/search?q=vite%20docs",
    });
  });

  it("keeps addresses, local hosts and bare ports as addresses", () => {
    expect(readBrowserInput("  GiThUb ")).toEqual({ kind: "address", url: "https://github.com/" });
    expect(readBrowserInput("github.com")).toEqual({ kind: "address", url: "https://github.com/" });
    expect(readBrowserInput("localhost")).toEqual({ kind: "address", url: "http://localhost/" });
    expect(readBrowserInput("5173")).toEqual({ kind: "address", url: "http://localhost:5173/" });
    expect(readBrowserInput("nas:5000")).toEqual({ kind: "address", url: "https://nas:5000/" });
    expect(readBrowserInput("http://intranet/")).toEqual({ kind: "address", url: "http://intranet/" });
    expect(readBrowserInput("javascript:alert(1)")).toBeNull();
    expect(readBrowserInput("   ")).toBeNull();
  });
});

describe("transient challenge URL handling", () => {
  it("detects Google /sorry and Cloudflare challenge URLs without flagging normal pages", () => {
    expect(isTransientChallengeUrl("https://www.google.com/sorry/index?continue=https://www.google.com/search%3Fq%3Dtest")).toBe(true);
    expect(isTransientChallengeUrl("https://www.google.de/sorry/index?q=abc")).toBe(true);
    expect(isTransientChallengeUrl("https://ipv4.google.com/sorry")).toBe(true);
    expect(isTransientChallengeUrl("https://example.com/cdn-cgi/challenge-platform/h/b/orchestrate")).toBe(true);
    expect(isTransientChallengeUrl("https://duckduckgo.com/?q=test")).toBe(false);
    expect(isTransientChallengeUrl("https://github.com/sorry/repo")).toBe(false);
    expect(isTransientChallengeUrl("https://www.google.com/")).toBe(false);
  });

  it("drops stored challenge URLs on restore and wipes storage when redirected to a challenge", () => {
    localStorage.setItem(
      BROWSER_URL_KEY,
      "https://www.google.com/sorry/index?continue=https://www.google.com/search%3Fq%3Dweather",
    );
    expect(restoredBrowserAddress()).toBe("");
    expect(localStorage.getItem(BROWSER_URL_KEY)).toBeNull();

    rememberBrowserAddress("https://www.google.com/search?q=weather");
    expect(localStorage.getItem(BROWSER_URL_KEY)).toBe("https://www.google.com/search?q=weather");
    rememberBrowserAddress("https://www.google.com/sorry/index?continue=https://www.google.com/search%3Fq%3Dweather");
    expect(localStorage.getItem(BROWSER_URL_KEY)).toBeNull();
  });
});

describe("wordFromBrokenAddress", () => {
  it("finds the search word the old bar turned into a host", () => {
    expect(wordFromBrokenAddress("https://github/")).toBe("github");
  });

  it("leaves real addresses alone", () => {
    for (const url of ["https://github.com/", "http://localhost:5173/", "https://nas:5000/",
      "http://intranet/", "https://wiki/page", "https://localhost/", "not a url"]) {
      expect(wordFromBrokenAddress(url)).toBeNull();
    }
  });
});

describe("browserFrameSandbox", () => {
  const APP = "http://127.0.0.1:47821";

  it("keeps a dev server's own origin", () => {
    for (const url of ["http://localhost:5173/", "http://127.0.0.1:3000/app", "https://example.test/"]) {
      expect(browserFrameSandbox(url, APP).split(" ")).toContain("allow-same-origin");
    }
  });

  it("never gives a page of the app's own address its origin", () => {
    for (const url of [
      `${APP}/`,
      `${APP}/api/outputs/1/raw`,
      "HTTP://127.0.0.1:47821/x",
      "http://localhost:47821/",
      "http://[::1]:47821/",
      "http://0.0.0.0:47821/",
      "not a url",
    ]) {
      const tokens = browserFrameSandbox(url, APP).split(" ");
      expect(tokens).not.toContain("allow-same-origin");
      expect(tokens).toContain("allow-scripts");
    }
  });
});

describe("localPreviewUrl", () => {
  it("preserves the port, path and fragment of loopback web previews", () => {
    expect(localPreviewUrl("https://[::1]:8443/app?q=1#item")).toBe("https://[::1]:8443/app?q=1#item");
  });

  it("accepts only local HTTP and HTTPS documents", () => {
    expect(localPreviewUrl("file://localhost/example")).toBeNull();
    expect(localPreviewUrl("https://example.com/")).toBeNull();
    expect(localPreviewUrl("localhost:5000")).toBeNull();
    expect(localPreviewUrl("http://127.1:3000/")).toBe("http://127.0.0.1:3000/");
    expect(localPreviewUrl("http://127.0.0.2:3000/")).toBeNull(); // no frame for it: see the app's policy
  });
});
