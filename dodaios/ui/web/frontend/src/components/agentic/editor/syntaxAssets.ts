// Start the requested grammar, Oniguruma binary and tokenizer together on file
// intent. Only the loader is static. No grammar, WASM or Monaco runs on boot.
import initOnig from "shiki/onig.wasm?init";
import { createOnigurumaEngine } from "shiki/engine/oniguruma";
import type { BundledLanguage } from "shiki/langs";
import type { IGrammar } from "shiki/textmate";

// Monaco shares a language service between the JS/TS extensions and their JSX variants.
const aliases: Record<string, string> = {
  javascript: "jsx", typescript: "tsx", json: "jsonc", shell: "shellscript", bash: "shellscript", toml: "ini",
};
const grammarName = (id: string) => Object.hasOwn(aliases, id) ? aliases[id] : id;

const grammars = new Map<string, IGrammar>();
const loading = new Map<string, Promise<IGrammar | null>>();
let engine: ReturnType<typeof createOnigurumaEngine> | undefined;

// The Folder panel already warms the editor on idle. Overlap these two
// shared downloads with it, without guessing a language or reading a file.
export function prepareSyntaxEngine() {
  engine ??= createOnigurumaEngine(initOnig);
  return { engine, languages: import("shiki/langs") };
}

export function preparedGrammar(id: string): IGrammar | undefined {
  return grammars.get(grammarName(id));
}

export function prepareGrammar(id: string): Promise<IGrammar | null> {
  const name = grammarName(id);
  const grammar = grammars.get(name);
  if (grammar) return Promise.resolve(grammar);
  const pending = loading.get(name);
  if (pending) return pending;
  const { engine, languages } = prepareSyntaxEngine();
  const language = languages.then(({ bundledLanguages }) =>
    Object.hasOwn(bundledLanguages, name) ? bundledLanguages[name as BundledLanguage]() : null,
  );
  const request = Promise.all([engine, language, import("./textMate")])
    .then(([onig, bundle, { loadGrammar }]) => {
      if (!bundle) return null;
      const result = loadGrammar(onig, bundle.default);
      if (result) grammars.set(name, result);
      return result;
    })
    .catch((error: unknown) => {
      console.warn("Could not load editor grammar, using Monaco's tokenizer", error);
      return null;
    })
    .finally(() => loading.delete(name));
  loading.set(name, request);
  return request;
}
