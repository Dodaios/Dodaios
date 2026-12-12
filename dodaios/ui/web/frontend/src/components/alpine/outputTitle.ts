import type { Say } from "@/components/factory/line/plateArt";
import type { AlpineOutput } from "./evidence";

function isOpaqueLine(text: string): boolean {
  const line = text.trim();
  return /^[a-z\d+/_-]{48,}={0,2}$/i.test(line) && /[A-Z\d+/=]/.test(line);
}

export function isOpaqueDocument(output: Pick<AlpineOutput, "kind" | "name" | "body">): boolean {
  return output.kind === "document" && isOpaqueLine(output.name) && isOpaqueLine(output.body || output.name);
}

/** Document names are first-line previews of agent messages or finished answers. */
export function outputTitle(output: Pick<AlpineOutput, "kind" | "name" | "path">, say: Say): string {
  if (output.kind === "document" && isOpaqueLine(output.name)) {
    return say(output.path ? "alpine.agent_message" : "alpine.agent_response");
  }
  return output.name;
}
