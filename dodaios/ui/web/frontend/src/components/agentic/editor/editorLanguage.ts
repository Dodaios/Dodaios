import { useLayoutEffect, useReducer } from "react";
import * as monaco from "monaco-editor/editor/editor.api";
import { jsonDefaults } from "monaco-editor/languages/features/json/register";
import { INITIAL, type IGrammar, type StateStack } from "shiki/textmate";
import { prepareGrammar, preparedGrammar } from "./syntaxAssets";
import { tokenize } from "./textMate";

const ready = new Set(["plaintext"]);
const pending = new Map<string, Promise<void>>();

function install(id: string, grammar: IGrammar) {
  // The JSON service otherwise replaces the provider when its worker loads.
  if (id === "json") jsonDefaults.setModeConfiguration({ ...jsonDefaults.modeConfiguration, tokens: false });
  const language = monaco.languages.getEncodedLanguageId(id);
  monaco.languages.setTokensProvider(id, {
    getInitialState: () => INITIAL,
    tokenizeEncoded(line: string, state: StateStack) {
      const { tokens, ruleStack } = tokenize(grammar, line, state);
      // TextMate and Monaco use the same encoding except for the language byte.
      for (let i = 1; i < tokens.length; i += 2) tokens[i] = (tokens[i] & ~255) | language;
      return { tokens, endState: ruleStack };
    },
  });
}

async function loadProvider(id: string) {
  const grammar = await prepareGrammar(id);
  if (grammar) return install(id, grammar);
  // colorize waits for register.all's lazy Monarch provider. forceTokenization alone doesn't.
  await monaco.editor.colorize("", id, {});
}

/** A late completion may populate the language cache, never attach a previous file. */
export function useEditorLanguage(id: string): boolean {
  const [, refresh] = useReducer((value: number) => value + 1, 0);
  const installed = ready.has(id);
  useLayoutEffect(() => {
    if (installed) return;
    if (ready.has(id)) return refresh();
    // If the preview or hover already loaded the grammar, attach in this
    // layout pass. An async continuation here costs another React commit.
    const grammar = preparedGrammar(id);
    if (grammar && !pending.has(id)) {
      install(id, grammar);
      ready.add(id);
      return refresh();
    }
    let current = true;
    const request = pending.get(id) ?? loadProvider(id).catch((error: unknown) => {
      console.warn("Could not initialize editor highlighting", error);
    }).then(() => {
      ready.add(id);
      pending.delete(id);
    });
    pending.set(id, request);
    void request.then(() => { if (current) refresh(); });
    return () => { current = false; };
  }, [id, installed]);
  return installed;
}
