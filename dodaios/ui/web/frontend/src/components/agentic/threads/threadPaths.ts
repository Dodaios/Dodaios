/**
 * How a thread names a file to the person: by its place in the thread's
 * folder. Pure, so the conversation and the overview card read the same name.
 */

function slashes(path: string): string {
  return path.replace(/\\/g, "/");
}

/**
 * A changed file as the project sees it: relative to the thread's folder,
 * else (an absolute path elsewhere) its last three parts.
 */
export function projectPath(path: string, root: string): string {
  const clean = slashes(path);
  const base = slashes(root).replace(/\/+$/, "");
  if (base && clean.toLowerCase().startsWith(`${base.toLowerCase()}/`)) return clean.slice(base.length + 1);
  const absolute = clean.startsWith("/") || /^[A-Za-z]:\//.test(clean);
  const parts = clean.split("/").filter(Boolean);
  return absolute && parts.length > 3 ? `…/${parts.slice(-3).join("/")}` : clean;
}

/** A path split into its folder (read quieter) and its file name. */
export function splitPath(path: string): { folder: string; name: string } {
  const clean = slashes(path);
  const cut = clean.lastIndexOf("/");
  return cut < 0 ? { folder: "", name: clean } : { folder: clean.slice(0, cut + 1), name: clean.slice(cut + 1) };
}
