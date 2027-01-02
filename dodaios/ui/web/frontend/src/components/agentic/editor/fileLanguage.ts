const LANGUAGE_BY_EXTENSION: Record<string, string> = {
  py: "python", pyi: "python", ts: "typescript", mts: "typescript", cts: "typescript", tsx: "tsx",
  js: "javascript", mjs: "javascript", cjs: "javascript", jsx: "jsx", json: "json", jsonc: "json",
  yaml: "yaml", yml: "yaml", toml: "toml", ini: "ini", cfg: "ini", xml: "xml", svg: "xml",
  html: "html", htm: "html", css: "css", rs: "rust", go: "go", java: "java", c: "c", h: "c",
  cpp: "cpp", cc: "cpp", cxx: "cpp", hpp: "cpp", cs: "csharp", kt: "kotlin", swift: "swift",
  rb: "ruby", php: "php", lua: "lua", dart: "dart", scala: "scala",
  sql: "sql", md: "markdown", markdown: "markdown", sh: "bash", bash: "bash", zsh: "bash",
  ps1: "powershell", psm1: "powershell", diff: "diff", patch: "diff",
};

/** The highlighter's language for a file name; "" reads it as plain text. */
export function fileLanguage(path: string): string {
  const name = path.split(/[\\/]/).pop() ?? "";
  const dot = name.lastIndexOf(".");
  const extension = dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
  return Object.hasOwn(LANGUAGE_BY_EXTENSION, extension) ? LANGUAGE_BY_EXTENSION[extension] : "";
}

/** Only predict extensions where Monaco agrees. Other languages wait for its registry. */
export function previewLanguage(path: string): string {
  if (/\.(?:txt|log|cfg|zsh|pyi|diff|patch)$/i.test(path)) return "plaintext";
  return fileLanguage(path);
}
