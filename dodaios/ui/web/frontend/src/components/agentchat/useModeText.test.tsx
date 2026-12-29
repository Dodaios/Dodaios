import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { useI18nStore, type UiLanguage } from "@/i18n";
import de from "@/i18n/locales/access_modes/de.json";
import en from "@/i18n/locales/access_modes/en.json";
import es from "@/i18n/locales/access_modes/es.json";
import pt from "@/i18n/locales/access_modes/pt.json";
import zh from "@/i18n/locales/access_modes/zh.json";
import { useModeText } from "./useModeText";

const WORDS = { en, de, es, pt, zh };

afterEach(() => useI18nStore.getState().setUi("en", { push: false }));

describe("useModeText", () => {
  it.each(Object.keys(WORDS) as UiLanguage[])("words a mode without questions in %s", async (language) => {
    act(() => useI18nStore.getState().setUi(language, { push: false }));
    const { result } = renderHook(() => useModeText());
    const mode = { description: "The server's English.", text_key: "assistant" };
    await waitFor(() => expect(result.current(mode)).toBe(WORDS[language].access_modes.assistant));
  });

  it("has a sentence of its own in every language", () => {
    expect(new Set(Object.values(WORDS).map((words) => words.access_modes.assistant)).size).toBe(5);
  });

  it("keeps the server's own words for every other mode", () => {
    const { result } = renderHook(() => useModeText());
    expect(result.current({ description: "Reads and plans." })).toBe("Reads and plans.");
    expect(result.current({ description: "New one.", text_key: "not_known_here" })).toBe("New one.");
  });
});
