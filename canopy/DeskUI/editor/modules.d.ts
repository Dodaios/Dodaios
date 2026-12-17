declare module "canopy:editor-frame" {
  export function Frame(props: {
    edit: import("../contract").DeskEdit;
    cursor: {
      language: string;
      line: number;
      column: number;
      selected: number;
      tabSize?: number;
      insertSpaces?: boolean;
    };
    changes: string;
    notice: string;
    saved: boolean;
    children: import("react").ReactNode;
  }): import("react").ReactElement;
}

declare module "canopy:editor-runtime" {
  export function indentation(lines: string[]): { tabSize: number; insertSpaces: boolean };
  export {
    EDITOR_OPTIONS,
    applyTheme,
    forceTokenizeVisible,
    monaco,
  } from "@/components/agentic/editor/monacoRuntime";
  export { languageFor, languageName } from "@/components/agentic/editor/editorModels";
}
