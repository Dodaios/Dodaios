/**
 * Builds the SKILL.md text representation from frontmatter + body. The PUT
 * route expects the complete file — we reconstruct it here client-side,
 * instead of having the backend offer a separate "body-only" endpoint.
 */
export function buildSkillMdText(
  data: { body: string; frontmatter: Record<string, unknown> | null },
): string {
  if (!data.frontmatter) return data.body;
  const fmYaml = serializeFrontmatter(data.frontmatter);
  return `---\n${fmYaml}---\n\n${data.body}`;
}

export function serializeFrontmatter(fm: Record<string, unknown>): string {
  // Minimal YAML dumper — no complex cases (refs, anchors). We know that
  // SkillFrontmatter only contains primitives + lists + flat dicts.
  // Nested lists (e.g. trigger.language: ["de","en"]) MUST go through dump(),
  // never String(array) — JS Array.toString joins with commas and Save
  // would write `language: de,en`, which the loader rejects.
  const lines: string[] = [];
  const dump = (key: string, val: unknown, indent = 0): void => {
    const pad = " ".repeat(indent);
    if (val === null || val === undefined) {
      lines.push(`${pad}${key}: null`);
      return;
    }
    if (Array.isArray(val)) {
      if (val.length === 0) {
        lines.push(`${pad}${key}: []`);
        return;
      }
      lines.push(`${pad}${key}:`);
      for (const item of val) {
        if (typeof item === "object" && item !== null && !Array.isArray(item)) {
          const entries = Object.entries(item as Record<string, unknown>);
          if (entries.length === 0) {
            lines.push(`${pad}  - {}`);
            continue;
          }
          const [firstKey, firstVal] = entries[0];
          if (firstVal === null || typeof firstVal !== "object") {
            lines.push(`${pad}  - ${firstKey}: ${formatScalar(firstVal)}`);
            for (const [k, v] of entries.slice(1)) {
              dump(k, v, indent + 4);
            }
          } else {
            lines.push(`${pad}  -`);
            for (const [k, v] of entries) {
              dump(k, v, indent + 4);
            }
          }
        } else {
          lines.push(`${pad}  - ${formatScalar(item)}`);
        }
      }
      return;
    }
    if (typeof val === "object") {
      lines.push(`${pad}${key}:`);
      for (const [k, v] of Object.entries(val as Record<string, unknown>)) {
        dump(k, v, indent + 2);
      }
      return;
    }
    lines.push(`${pad}${key}: ${formatScalar(val)}`);
  };

  for (const [k, v] of Object.entries(fm)) {
    dump(k, v);
  }
  return lines.join("\n") + "\n";
}

function formatScalar(val: unknown): string {
  if (val === null || val === undefined) return "null";
  if (typeof val === "boolean" || typeof val === "number") return String(val);
  const str = String(val);
  // Quote numeric-looking strings so YAML does not turn schema_version "1"
  // into integer 1 (Literal["1"] then rejects the file on Save).
  if (
    /[:#\n]/.test(str) ||
    str.trim() !== str ||
    str === "" ||
    /^-?\d+(\.\d+)?$/.test(str)
  ) {
    return JSON.stringify(str);
  }
  return str;
}
