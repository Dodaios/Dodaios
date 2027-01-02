// Shiki ships VS Code's TextMate engine, grammars and themes with the app.
// The preview and Monaco share grammar state machinery, never file contents.
import type { LanguageRegistration } from "shiki";
import type { createOnigurumaEngine } from "shiki/engine/oniguruma";
import { INITIAL, Registry, Theme, type IGrammar, type StateStack } from "shiki/textmate";
import darkPlus from "shiki/themes/dark-plus.mjs";
import lightPlus from "shiki/themes/light-plus.mjs";

const registries = new Set<Registry>();
let darkTheme = document.documentElement.classList.contains("dark");
let theme = themeFor(darkTheme);
let colors = Theme.createFromRawTheme(theme).getColorMap();

function themeFor(dark: boolean, foreground?: string, background?: string) {
  const base = dark ? darkPlus : lightPlus;
  // Monaco removes alpha from token colors. Normalize before TextMate assigns
  // indices so Light+ black and opaque black cannot shift every later color.
  return { settings: [
    { settings: { foreground: foreground ?? base.colors!["editor.foreground"], background: background ?? base.colors!["editor.background"] } },
    ...(base.tokenColors ?? base.settings),
  ].map(({ settings, ...rule }) => ({ ...rule, settings: {
    ...settings,
    foreground: settings.foreground?.slice(0, 7),
    background: settings.background?.slice(0, 7),
  } })) };
}

/** Monaco's encoded tokens and TextMate must use exactly the same color indices. */
export function syntaxColors(dark: boolean, foreground?: string, background?: string): string[] {
  darkTheme = dark;
  theme = themeFor(dark, foreground, background);
  for (const registry of registries) registry.setTheme(theme);
  colors = Theme.createFromRawTheme(theme).getColorMap();
  return colors.slice(1);
}

export function loadGrammar(onig: Awaited<ReturnType<typeof createOnigurumaEngine>>, languages: LanguageRegistration[]) {
  // A registry remembers missing includes. Markdown's optional fenced-code
  // scopes must never make subsequently opened languages unavailable.
  const registry = new Registry({
    theme,
    onigLib: { createOnigString: onig.createString, createOnigScanner: onig.createScanner },
    loadGrammar: (scope) => languages.find((definition) => definition.scopeName === scope),
  });
  const main = languages[languages.length - 1];
  const result = registry.loadGrammarWithConfiguration(main.scopeName, 1, { balancedBracketSelectors: ["*"] });
  if (result) registries.add(registry);
  return result;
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
