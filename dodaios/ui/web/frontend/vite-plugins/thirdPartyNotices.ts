import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import type { OutputBundle } from "rollup";
import type { Plugin } from "vite";

interface SourceDocument {
  file: string;
  source: string;
  sha256: string;
}

interface PackageSource {
  version: string;
  reason?: string;
  documents: SourceDocument[];
}

interface PackageNotice {
  name: string;
  version: string;
  documents: Map<string, string>;
  hasLicense: boolean;
  hasDeclaredLicense: boolean;
}

const NOTICE_NAME = "THIRD_PARTY_NOTICES.txt";
const LEGAL_FILE = /^(?:licen[cs]e|copying|copyright(?:notice)?|notice|third[-_ ]?party[-_ ]?(?:notices?|licenses?))(?:$|[._-])/i;
const LICENSE_FILE = /^(?:licen[cs]e|copying)(?:$|[._-])/i;
const TEXT_FILE = /(?:\.(?:txt|md|markdown|rst)$|^[^.]+$)/i;

/** Permissive SPDX identifiers permitted in shipped frontend production bundles. */
export const ALLOWED_SPDX_LICENSES = new Set<string>([
  "MIT",
  "MIT-0",
  "ISC",
  "Apache-2.0",
  "BSD-2-Clause",
  "BSD-3-Clause",
  "0BSD",
  "CC0-1.0",
  "Unlicense",
  "OFL-1.1",
  "Zlib",
  "PSF-2.0",
  "CC-BY-4.0",
]);

/** Patterns in raw license texts that indicate a disallowed copyleft or non-commercial license. */
const DISALLOWED_LICENSE_TEXT_PATTERNS: readonly { label: string; pattern: RegExp }[] = [
  { label: "AGPL", pattern: /GNU AFFERO GENERAL PUBLIC LICENSE/i },
  { label: "GPL", pattern: /GNU GENERAL PUBLIC LICENSE/i },
  { label: "LGPL", pattern: /GNU LESSER GENERAL PUBLIC LICENSE/i },
  { label: "SSPL", pattern: /SERVER SIDE PUBLIC LICENSE/i },
  { label: "BSL", pattern: /BUSINESS SOURCE LICENSE/i },
  { label: "CC-BY-NC", pattern: /Attribution-NonCommercial/i },
];

function stripOuterParens(expr: string): string {
  let trimmed = expr.trim();
  while (trimmed.startsWith("(") && trimmed.endsWith(")")) {
    let depth = 0;
    let wrapsWhole = true;
    for (let i = 0; i < trimmed.length - 1; i += 1) {
      if (trimmed[i] === "(") depth += 1;
      else if (trimmed[i] === ")") {
        depth -= 1;
        if (depth === 0) {
          wrapsWhole = false;
          break;
        }
      }
    }
    if (!wrapsWhole) break;
    trimmed = trimmed.slice(1, -1).trim();
  }
  return trimmed;
}

function splitTopLevel(expr: string, operator: "OR" | "AND"): string[] {
  const parts: string[] = [];
  let depth = 0;
  let start = 0;
  const token = ` ${operator} `;
  for (let i = 0; i <= expr.length - token.length; i += 1) {
    const ch = expr[i];
    if (ch === "(") depth += 1;
    else if (ch === ")") depth -= 1;
    else if (depth === 0 && expr.slice(i, i + token.length) === token) {
      parts.push(expr.slice(start, i));
      start = i + token.length;
      i += token.length - 1;
    }
  }
  if (parts.length === 0) return [expr];
  parts.push(expr.slice(start));
  return parts;
}

/**
 * Evaluate an SPDX license expression against ALLOWED_SPDX_LICENSES.
 * - `A OR B` passes if at least one branch is allowed (e.g. `(MPL-2.0 OR Apache-2.0)`).
 * - `A AND B` passes only if every branch is allowed (e.g. `MIT AND ISC`).
 * - Copyleft (GPL/AGPL/LGPL), source-available (SSPL/BSL), non-commercial
 *   (CC-BY-NC), and unknown identifiers are rejected.
 */
export function isAllowedSpdxExpression(raw: string): boolean {
  const expr = stripOuterParens(raw);
  if (!expr) return false;
  const orParts = splitTopLevel(expr, "OR");
  if (orParts.length > 1) return orParts.some(isAllowedSpdxExpression);
  const andParts = splitTopLevel(expr, "AND");
  if (andParts.length > 1) return andParts.every(isAllowedSpdxExpression);
  return ALLOWED_SPDX_LICENSES.has(expr);
}

interface PackageMetadata {
  name: string;
  version: string;
  license?: string | { type?: string };
  licenses?: Array<{ type?: string }>;
}

function assertAllowedPackageLicense(metadata: PackageMetadata): boolean {
  const { name, version, license, licenses } = metadata;
  if (typeof license === "string") {
    if (!isAllowedSpdxExpression(license)) {
      throw new Error(`Disallowed license "${license}" for bundled ${name}@${version}`);
    }
    return true;
  }
  if (license && typeof license === "object" && typeof license.type === "string") {
    if (!isAllowedSpdxExpression(license.type)) {
      throw new Error(`Disallowed license "${license.type}" for bundled ${name}@${version}`);
    }
    return true;
  }
  if (Array.isArray(licenses) && licenses.length > 0) {
    const types = licenses.map((entry) => entry?.type).filter((t): t is string => typeof t === "string");
    if (types.length > 0) {
      if (!types.some(isAllowedSpdxExpression)) {
        throw new Error(`Disallowed license "${types.join(" OR ")}" for bundled ${name}@${version}`);
      }
      return true;
    }
  }
  return false;
}

function legalDocuments(directory: string): string[] {
  if (!fs.existsSync(directory)) return [];
  return fs.readdirSync(directory, { withFileTypes: true })
    .filter((entry) => entry.isFile() && LEGAL_FILE.test(entry.name)
      && TEXT_FILE.test(entry.name) && !/\.(?:js|json|svg|map)$/i.test(entry.name))
    .map((entry) => path.join(directory, entry.name))
    .sort();
}

/** Only files that actually reach chunks/assets contribute package notices. */
export class NoticeCollector {
  private readonly packages = new Map<string, PackageNotice>();
  private readonly sources: Record<string, PackageSource>;
  private readonly repository: string;
  private readonly errors = new Set<string>();

  constructor(private readonly root: string) {
    this.repository = path.resolve(root, "../../../..");
    const manifest = path.join(this.repository, "third_party/frontend-notice-sources.json");
    this.sources = fs.existsSync(manifest)
      ? JSON.parse(fs.readFileSync(manifest, "utf8")).packages : {};
  }

  addFile(id: string): void {
    const file = path.resolve(this.root, id.replace(/^\0/, "").split("?", 1)[0]);
    const normalized = file.replace(/\\/g, "/");
    const marker = normalized.lastIndexOf("/node_modules/");
    if (marker < 0) return;
    const segments = normalized.slice(marker + 14).split("/");
    const length = segments[0].startsWith("@") ? 2 : 1;
    const packageRoot = path.resolve(normalized.slice(0, marker + 14), ...segments.slice(0, length));
    const metadataFile = path.join(packageRoot, "package.json");
    if (!fs.existsSync(metadataFile)) {
      throw new Error(`Cannot identify bundled package: ${segments.slice(0, length).join("/")}`);
    }
    const metadata = JSON.parse(fs.readFileSync(metadataFile, "utf8")) as PackageMetadata;
    const hasDeclaredLicense = assertAllowedPackageLicense(metadata);
    let notice = this.packages.get(packageRoot);
    if (!notice) {
      notice = {
        name: metadata.name,
        version: metadata.version,
        documents: new Map(),
        hasLicense: false,
        hasDeclaredLicense,
      };
      this.packages.set(packageRoot, notice);
      const rootDocuments = legalDocuments(packageRoot);
      for (const document of rootDocuments) this.addDocument(notice, document, path.basename(document));
      // Some npm tarballs omit LICENSE. Each exception is version-pinned and
      // retains a real, unedited upstream document with its source and digest.
      // A package bundled in two versions at once (a dependency that pins an
      // older copy for itself) is keyed `name@version`; the plain name covers
      // the common case of one version.
      const source = this.sources[`${notice.name}@${notice.version}`] ?? this.sources[notice.name];
      if (source) {
        if (source.version !== notice.version) {
          throw new Error(`Review notice source for ${notice.name}@${notice.version}; recorded version is ${source.version}`);
        }
        if (source.reason) notice.documents.set("Source provenance", source.reason);
        for (const document of source.documents) {
          const text = fs.readFileSync(path.join(this.repository, document.file), "utf8").replace(/\r\n?/g, "\n");
          if (createHash("sha256").update(text).digest("hex") !== document.sha256) {
            throw new Error(`Notice source digest changed: ${document.file}`);
          }
          this.addText(notice, document.file, text, `${document.file}\nSource: ${document.source}`);
        }
      }
    }
    if (!notice.hasLicense) {
      throw new Error(`No full license document for bundled ${notice.name}@${notice.version}; add a verified, version-pinned upstream source`);
    }
    // Vendored submodules (e.g. victory-vendor/lib-vendor/d3-*) have their own
    // licenses. Collect only the ancestor directories of the emitted files.
    let directory = path.dirname(file);
    while (directory !== packageRoot && directory.startsWith(packageRoot + path.sep)) {
      for (const document of legalDocuments(directory)) {
        this.addDocument(notice, document, path.relative(packageRoot, document).replace(/\\/g, "/"));
      }
      directory = path.dirname(directory);
    }
  }

  private addDocument(notice: PackageNotice, file: string, label: string): void {
    const text = fs.readFileSync(file, "utf8").replace(/\r\n?/g, "\n").trim();
    this.addText(notice, file, text, label);
  }

  private addText(notice: PackageNotice, file: string, text: string, label: string): void {
    const terms = text.trim();
    if (LICENSE_FILE.test(path.basename(file))) {
      if (terms.length < 100) throw new Error(`Incomplete legal document for ${notice.name}: ${label}`);
      if (!notice.hasDeclaredLicense) {
        for (const { label: forbidden, pattern } of DISALLOWED_LICENSE_TEXT_PATTERNS) {
          if (pattern.test(terms)) {
            throw new Error(`Disallowed ${forbidden} license text for bundled ${notice.name}@${notice.version}: ${label}`);
          }
        }
      }
      notice.hasLicense = true;
    }
    // Copyright notices can legitimately be a single line. They must not be
    // used as substitutes for a full license, nor rejected for being short.
    if (terms) notice.documents.set(label, terms);
  }

  collect(bundle: OutputBundle): void {
    const collectFile = (file: string) => {
      try { this.addFile(file); }
      catch (error) { this.errors.add(error instanceof Error ? error.message : String(error)); }
    };
    for (const output of Object.values(bundle)) {
      if (output.type === "chunk") {
        for (const [id, module] of Object.entries(output.modules)) {
          // Extracted CSS still ships even when its JS representation is empty.
          if (module.renderedLength > 0 || /\.css(?:\?|$)/i.test(id)) collectFile(id);
        }
      } else {
        for (const file of output.originalFileNames) collectFile(file);
      }
    }
  }

  render(): string {
    if (this.errors.size) {
      throw new Error(`Third-party notice generation failed:\n${Array.from(this.errors).sort().join("\n")}`);
    }
    const copied = fs.readFileSync(path.join(this.root, "public", NOTICE_NAME), "utf8").replace(/\r\n?/g, "\n").trim();
    const entries = Array.from(this.packages.entries())
      .sort(([a, left], [b, right]) => {
        const first = `${left.name}@${left.version}`;
        const second = `${right.name}@${right.version}`;
        return first < second ? -1 : first > second ? 1 : a < b ? -1 : a > b ? 1 : 0;
      })
      .map(([, notice]) => {
        const documents = Array.from(notice.documents.entries()).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)
          .map(([label, text]) => `${label}\n\n${text}`).join("\n\n");
        return `${notice.name}@${notice.version}\n\n${documents}`;
      });
    return [copied, "Bundled production packages (including web workers and font assets)", ...entries]
      .join("\n\n----------------------------------------------------------------------\n\n") + "\n";
  }
}

/** Share the collector with Vite's separate worker builds before main output. */
export function thirdPartyNotices(root: string): { plugin: Plugin; workerPlugin: () => Plugin } {
  let collector: NoticeCollector;
  return {
    plugin: {
      name: "third-party-notices",
      apply: "build",
      buildStart() { collector = new NoticeCollector(root); },
      generateBundle: {
        order: "post",
        handler(_options, bundle) {
          collector.collect(bundle);
          // These SVGs are copied directly by materialIconAssets, outside Rollup.
          collector.addFile(path.join(root, "node_modules/material-icon-theme/icons"));
          // The whiteboard editor's fonts are copied by whiteboardAssets, outside
          // Rollup (its code reaches the notices through the chunks anyway).
          const boardFonts = path.join(root, "node_modules/@excalidraw/excalidraw/dist/prod/fonts");
          if (fs.existsSync(boardFonts)) collector.addFile(boardFonts);
          this.emitFile({ type: "asset", fileName: NOTICE_NAME, source: collector.render() });
        },
      },
    },
    workerPlugin: () => ({
      name: "worker-third-party-notices",
      generateBundle(_options, bundle) { collector.collect(bundle); },
    }),
  };
}
