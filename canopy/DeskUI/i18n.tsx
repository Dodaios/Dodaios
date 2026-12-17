import { createContext, useContext } from "react";
import dictionaries from "canopy:language";
import type { DeskData } from "./contract";

export const Current = createContext<DeskData | null>(null);
export const useDesk = () => {
  const projection = useContext(Current);
  if (!projection) throw new Error("Missing workstation scope");
  return projection;
};

export function useT() {
  const lang = useDesk().lang;
  return (key: string) => {
    const read = (catalog: Record<string, unknown> | undefined) =>
      key
        .split(".")
        .reduce<any>(
          (node, part) => (node && Object.hasOwn(node, part) ? node[part] : undefined),
          catalog,
        );
    const value = read(dictionaries[lang]) ?? read(dictionaries.en);
    return typeof value === "string" ? value : key;
  };
}

export const fill = (text: string, values: Record<string, string | number>) =>
  text.replace(/\{(\w+)\}/g, (original, name) =>
    Object.hasOwn(values, name) ? String(values[name]) : original,
  );

export function useUiLanguage() {
  return useDesk().lang;
}
