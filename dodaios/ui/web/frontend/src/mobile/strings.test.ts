import { describe, expect, it } from "vitest";

import { language, pickLanguage, setLanguage, t } from "./strings";

describe("phone strings", () => {
  it("picks a known language from the phone's list, English otherwise", () => {
    expect(pickLanguage(["fr-FR", "de-DE"])).toBe("de");
    expect(pickLanguage(["pt-BR"])).toBe("pt");
    expect(pickLanguage(["zh-Hans-CN"])).toBe("zh");
    expect(pickLanguage(["fr"])).toBe("en");
    expect(pickLanguage([])).toBe("en");
  });

  it("reads the mobile.app namespace with fills and an English fallback", () => {
    setLanguage("de");
    expect(language()).toBe("de");
    expect(t("approve")).toBe("Erlauben");
    expect(t("approvals_waiting", { count: 2 })).toBe("2 warten auf deine Freigabe");
    expect(t("no_such_key")).toBe("no_such_key");
    setLanguage("en");
    expect(t("approve")).toBe("Allow");
  });
});
