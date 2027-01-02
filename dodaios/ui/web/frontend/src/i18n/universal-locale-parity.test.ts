/**
 * Universal i18n parity & runtime regression tests covering all 5 shipped UI
 * languages (en, de, es, pt, zh) and core runtime invariants.
 */
import { describe, expect, it, vi, afterEach } from "vitest";
import en from "./locales/en.json";
import de from "./locales/de.json";
import es from "./locales/es.json";
import pt from "./locales/pt.json";
import zh from "./locales/zh.json";
import nodeEditorsEn from "./locales/node_editors/en.json";
import nodeEditorsDe from "./locales/node_editors/de.json";
import nodeEditorsEs from "./locales/node_editors/es.json";
import nodeEditorsPt from "./locales/node_editors/pt.json";
import nodeEditorsZh from "./locales/node_editors/zh.json";
import selfImpEn from "./locales/self_improvement/en.json";
import selfImpDe from "./locales/self_improvement/de.json";
import selfImpEs from "./locales/self_improvement/es.json";
import selfImpPt from "./locales/self_improvement/pt.json";
import selfImpZh from "./locales/self_improvement/zh.json";
import customCliZh from "./locales/custom_cli/zh.json";
import {
  fill,
  hydrateUiLanguage,
  loadUiLocale,
  normalizeUiLanguage,
  useI18nStore,
  type UiLanguage,
} from "./index";
import { localeForUiLanguage } from "@/components/runs/format";

const ROOT_LOCALES: Record<UiLanguage, Record<string, unknown>> = { en, de, es, pt, zh };

function collectLeaves(node: unknown, prefix = "", out: Map<string, unknown> = new Map()): Map<string, unknown> {
  if (node && typeof node === "object" && !Array.isArray(node)) {
    for (const [k, v] of Object.entries(node as Record<string, unknown>)) {
      collectLeaves(v, prefix ? `${prefix}.${k}` : k, out);
    }
  } else {
    out.set(prefix, node);
  }
  return out;
}

function placeholdersOf(text: string): string[] {
  const withoutDouble = text.replace(/\{\{[^}]+\}\}/g, "");
  return [...new Set(Array.from(withoutDouble.matchAll(/\{(\w+)\}/g), (m) => m[1]))].sort();
}

describe("universal frontend locale parity and hygiene", () => {
  const enLeaves = collectLeaves(en);

  it("has zero null tombstones and all leaves are non-empty strings across all 5 root locales", () => {
    for (const [lang, dict] of Object.entries(ROOT_LOCALES)) {
      const leaves = collectLeaves(dict);
      for (const [key, val] of leaves) {
        expect(typeof val, `${lang}:${key}`).toBe("string");
      }
      expect(leaves.has("pets.none_name"), `${lang}:pets.none_name`).toBe(true);
    }
  });

  it("matches English key structure and placeholder sets in de, es, pt, and zh", () => {
    for (const lang of ["de", "es", "pt", "zh"] as const) {
      const leaves = collectLeaves(ROOT_LOCALES[lang]);
      const missing = [...enLeaves.keys()].filter((k) => !leaves.has(k));
      const extra = [...leaves.keys()].filter((k) => !enLeaves.has(k));
      expect(missing, `${lang} missing keys`).toEqual([]);
      expect(extra, `${lang} extra keys`).toEqual([]);

      const DOC_EXAMPLE_KEYS = new Set(["tasks_view.create.when_then_hint"]);
      for (const [key, enVal] of enLeaves) {
        if (typeof enVal !== "string" || DOC_EXAMPLE_KEYS.has(key)) continue;
        const val = leaves.get(key);
        if (typeof val !== "string") continue;
        expect(placeholdersOf(val), `${lang}:${key} placeholders`).toEqual(placeholdersOf(enVal));
      }
    }
  });

  it("sets slash.locale accurately for every language including zh", () => {
    expect((en as { slash: { locale: string } }).slash.locale).toBe("en");
    expect((de as { slash: { locale: string } }).slash.locale).toBe("de");
    expect((es as { slash: { locale: string } }).slash.locale).toBe("es");
    expect((pt as { slash: { locale: string } }).slash.locale).toBe("pt");
    expect((zh as { slash: { locale: string } }).slash.locale).toBe("zh");
  });

  it("avoids {name} collision on non-assistant placeholders across root and chunk locales", () => {
    const renamedRoot: Array<[string, string]> = [
      ["agent_chat.attach_remove", "{file}"],
      ["ide_side_panel.git.scm.delete_untracked_one", "{file}"],
      ["ide_side_panel.git.scm.discard_one", "{file}"],
      ["ide_side_panel.git.scm.delete_unmerged", "{branch}"],
      ["ide_threads.flags.mark", "{flag}"],
      ["ide_threads.in_worktree", "{worktree}"],
      ["nodes.live.working", "{author}"],
      ["assistant_chat.voice_enter_hint", "{agent}"],
    ];
    for (const [lang, dict] of Object.entries(ROOT_LOCALES)) {
      const leaves = collectLeaves(dict);
      for (const [key, token] of renamedRoot) {
        const val = String(leaves.get(key) ?? "");
        expect(val, `${lang}:${key}`).toContain(token);
        expect(val, `${lang}:${key}`).not.toContain("{name}");
      }
    }

    for (const [lang, dict] of Object.entries({ en: nodeEditorsEn, de: nodeEditorsDe, es: nodeEditorsEs, pt: nodeEditorsPt, zh: nodeEditorsZh })) {
      const leaves = collectLeaves(dict);
      const conflictMsg = String(leaves.get("nodes.editor.conflict.message") ?? "");
      expect(conflictMsg, `${lang}:conflict.message`).toContain("{name}");
      expect(conflictMsg, `${lang}:conflict.message`).not.toContain("{assistant}");
      const workingOn = String(leaves.get("nodes.editor.slides.live.working_on") ?? "");
      expect(workingOn, `${lang}:slides.live.working_on`).toContain("{author}");
      expect(workingOn, `${lang}:slides.live.working_on`).not.toContain("{name}");
    }

    for (const [lang, dict] of Object.entries({ en: selfImpEn, de: selfImpDe, es: selfImpEs, pt: selfImpPt, zh: selfImpZh })) {
      const leaves = collectLeaves(dict);
      for (const key of ["self_improvement.locks.lock_named", "self_improvement.locks.unlock_named"]) {
        const val = String(leaves.get(key) ?? "");
        expect(val, `${lang}:${key}`).toContain("{lock}");
        expect(val, `${lang}:${key}`).not.toContain("{name}");
      }
    }
  });

  it("localizes reply_options and keeps custom_cli placeholders free of product names", () => {
    const zhOpts = (zh as { languages_view: { reply_options: Record<string, string> } }).languages_view.reply_options;
    expect(zhOpts.de).not.toContain("Deutsch");
    expect(zhOpts.es).not.toContain("español");
    expect(zhOpts.pt).not.toContain("português");
    expect(zhOpts.en).not.toContain("English");
    expect((customCliZh as { custom_cli: { command_placeholder: string } }).custom_cli.command_placeholder).toBe("aider");
  });
});

describe("i18n runtime safety and race protection", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    useI18nStore.getState().setUi("en", { push: false });
  });

  it("normalizes BCP-47 tags in normalizeUiLanguage and localeForUiLanguage", () => {
    expect(normalizeUiLanguage("pt-PT")).toBe("pt");
    expect(normalizeUiLanguage("de_DE")).toBe("de");
    expect(normalizeUiLanguage("zh-CN")).toBe("zh");
    expect(normalizeUiLanguage("fr-FR")).toBeNull();

    expect(localeForUiLanguage("pt")).toBe("pt-PT");
    expect(localeForUiLanguage("pt-PT")).toBe("pt-PT");
    expect(localeForUiLanguage("de_AT")).toBe("de-DE");
    expect(localeForUiLanguage("zh-CN")).toBe("zh-CN");
  });

  it("fill ignores Object.prototype keys and undefined values", () => {
    expect(fill("Hello {toString} {constructor} {name}", { name: "Ada" })).toBe(
      "Hello {toString} {constructor} Ada",
    );
  });

  it("prevents a stale in-flight hydrateUiLanguage from clobbering a newer local switch", async () => {
    let resolveFetch!: (value: Response) => void;
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (String(input) === "/api/settings/ui-language" && method === "GET") {
        return new Promise<Response>((resolve) => {
          resolveFetch = resolve;
        });
      }
      return Promise.resolve(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    });

    await loadUiLocale("pt");
    const inflightHydrate = hydrateUiLanguage();
    // User switches to Portuguese before the old GET /api/settings/ui-language returns "de"
    useI18nStore.getState().setUi("pt", { push: true });
    resolveFetch(new Response(JSON.stringify({ language: "de" }), { status: 200 }));
    await inflightHydrate;

    expect(useI18nStore.getState().ui).toBe("pt");
    expect(fetchSpy).toHaveBeenCalled();
  });
});
