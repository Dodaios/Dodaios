// Shiki ships VS Code's TextMate engine, grammars and themes with the app.
// The preview and Monaco share grammar state machinery, never file contents.
import initOnig from "shiki/onig.wasm?init";
import { createOnigurumaEngine } from "shiki/engine/oniguruma";
import { bundledLanguages, type BundledLanguage } from "shiki/langs";
import { INITIAL, Registry, Theme, type IGrammar, type StateStack } from "shiki/textmate";
import darkPlus from "shiki/themes/dark-plus.mjs";
import lightPlus from "shiki/themes/light-plus.mjs";

const grammars = new Map<string, { registry: Registry; grammar: IGrammar }>();
const loading = new Map<string, Promise<IGrammar | null>>();
let engine: ReturnType<typeof createOnigurumaEngine> | undefined;
let darkTheme = document.documentElement.classList.contains("dark");
let theme = themeFor(darkTheme);
let colors = Theme.createFromRawTheme(theme).getColorMap();

function themeFor(dark: boolean, foreground?: string, background?: string) {
  const base = dark ? darkPlus : lightPlus;
  return { settings: [
    { settings: { foreground: foreground ?? base.colors!["editor.foreground"], background: background ?? base.colors!["editor.background"] } },
    ...(base.tokenColors ?? base.settings),
  ] };
}

/** Monaco's encoded tokens and TextMate must use exactly the same color indices. */
export function syntaxColors(dark: boolean, foreground?: string, background?: string): string[] {
  darkTheme = dark;
  theme = themeFor(dark, foreground, background);
  for (const { registry } of grammars.values()) registry.setTheme(theme);
  colors = Theme.createFromRawTheme(theme).getColorMap();
  return colors.slice(1);
}

// Monaco shares a language service between the JS/TS extensions and their JSX variants.
const aliases: Record<string, string> = {
  javascript: "jsx", typescript: "tsx", json: "jsonc", shell: "shellscript", bash: "shellscript", toml: "ini",
};
const grammarName = (id: string) => Object.hasOwn(aliases, id) ? aliases[id] : id;

export function preparedGrammar(id: string): IGrammar | undefined {
  return grammars.get(grammarName(id))?.grammar;
}

export function prepareGrammar(id: string): Promise<IGrammar | null> {
  const name = grammarName(id);
  const grammar = preparedGrammar(id);
  if (grammar) return Promise.resolve(grammar);
  if (!Object.hasOwn(bundledLanguages, name)) return Promise.resolve(null);
  const pending = loading.get(name);
  if (pending) return pending;
  engine ??= createOnigurumaEngine(initOnig);
  const request = Promise.all([engine, bundledLanguages[name as BundledLanguage]()])
    .then(([onig, { default: languages }]) => {
      // A registry remembers missing includes. Markdown's optional fenced-code
      // scopes must never make subsequently opened languages unavailable.
      const registry = new Registry({
        theme,
        onigLib: { createOnigString: onig.createString, createOnigScanner: onig.createScanner },
        loadGrammar: (scope) => languages.find((definition) => definition.scopeName === scope),
      });
      const main = languages[languages.length - 1];
      const result = registry.loadGrammarWithConfiguration(main.scopeName, 1, { balancedBracketSelectors: ["*"] });
      if (result) grammars.set(name, { registry, grammar: result });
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

export function tokenize(grammar: IGrammar, line: string, state: StateStack = INITIAL) {
  // Keep Monaco's long-line safeguard for minified or generated files.
  if (line.length >= 20_000) return { tokens: new Uint32Array([0, 1 << 15]), ruleStack: state };
  return grammar.tokenizeLine2(line, state, 1000);
}

export function previewTokens(grammar: IGrammar, lines: string[], dark: boolean) {
  if (dark !== darkTheme) syntaxColors(dark);
  let state = INITIAL;
  return lines.map((line) => {
    const { tokens, ruleStack } = tokenize(grammar, line, state);
    state = ruleStack;
    const spans = [];
    for (let i = 0; i < tokens.length; i += 2) {
      const color = (tokens[i + 1] >>> 15) & 511;
      spans.push({ start: tokens[i], text: line.slice(tokens[i], tokens[i + 2]), color: color === 1 ? undefined : colors[color] });
    }
    return spans;
  });
}
