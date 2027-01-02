import { describe, expect, it } from "vitest";
import {
  loadSettingsSearchLocale,
  searchSettingsOptions,
  searchSettingsPages,
} from "./settingsSearch";

const translate = (key: string) => key;

describe("searchSettingsOptions", () => {
  it("finds labels inside a Settings group", () => {
    const matches = searchSettingsOptions("en", "microphone", translate);
    expect(matches.some((match) => match.id === "audio-devices" && match.detail === "Microphone"))
      .toBe(true);
  });

  it("finds localized options in the selected UI language", () => {
    const matches = searchSettingsOptions("de", "Lautstärke", translate); // i18n-allow
    expect(matches.some((match) => match.id === "volume")).toBe(true);
  });

  it("finds a field in another visible Settings page", () => {
    const notifyMatches = searchSettingsPages("en", "Quiet hours", translate);
    expect(notifyMatches.some((match) => match.id === "notifications")).toBe(true);
    const costMatches = searchSettingsPages("en", "Spend", translate);
    expect(costMatches.some((match) => match.id === "costs")).toBe(true);
  });

  it.each([
    ["en", "Screenshot", "Video bitrate"],
    ["de", "Bildschirmfoto", "Bildschirmaufnahme"],
    ["es", "Captura", "Grabación de pantalla"],
    ["pt", "Captura de ecrã", "Gravação do ecrã"],
    ["zh", "截图", "屏幕录制"],
  ] as const)("finds both capture pages in %s", async (language, shot, video) => {
    await loadSettingsSearchLocale(language);
    expect(searchSettingsPages(language, shot, translate).some((m) => m.id === "appshots")).toBe(true);
    expect(searchSettingsPages(language, video, translate).some((m) => m.id === "recordings")).toBe(true);
  });

  it("does not return settings removed from the simplified UI", () => {
    expect(searchSettingsOptions("en", "Independent agent server", translate)).toEqual([]);
    expect(searchSettingsOptions("en", "Self-building", translate)).toEqual([]);
    expect(searchSettingsPages("en", "What is it?", translate)).toEqual([]);
  });

  it("finds My Pets, which this app keeps", () => {
    expect(searchSettingsPages("en", "Create pet", translate).map((m) => m.id)).toContain("pets");
  });

  it("ignores empty queries", () => {
    expect(searchSettingsOptions("en", "   ", translate)).toEqual([]);
  });

  it("finds the recorder by its familiar name as well as by the screen recording label", () => {
    expect(searchSettingsPages("en", "App recordings", translate).some((m) => m.id === "recordings")).toBe(true);
    expect(searchSettingsPages("de", "App-Aufnahmen", translate).some((m) => m.id === "recordings")).toBe(true);
  });

  it("loads non-initial languages on demand for full localized search", async () => {
    await loadSettingsSearchLocale("pt");
    await loadSettingsSearchLocale("zh");
    expect(searchSettingsOptions("pt", "Microfone", translate).some((m) => m.id === "audio-devices")).toBe(true); // i18n-allow
    expect(searchSettingsOptions("zh", "麦克风", translate).some((m) => m.id === "audio-devices")).toBe(true); // i18n-allow
  });
});
