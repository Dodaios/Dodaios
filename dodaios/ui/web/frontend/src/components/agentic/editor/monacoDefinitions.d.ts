declare module "monaco-editor/languages/definitions/*" {
  export const conf: import("monaco-editor/editor/editor.api").languages.LanguageConfiguration;
  export const language: import("monaco-editor/editor/editor.api").languages.IMonarchLanguage;
}

declare module "monaco-editor/languages/features/json/tokenization" {
  export function createTokenizationSupport(
    supportComments: boolean,
  ): import("monaco-editor/editor/editor.api").languages.TokensProvider;
}
