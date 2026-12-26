import { stageForProject, type AlpineOutput, type AlpineProject, type OutputKind } from "./evidence";
import { isOpaqueDocument } from "./outputTitle";
import { isOutputKind, type ReceiptRef } from "./plots";
import type { WorldSite } from "./worldSite";

export function physicalWorkpieces(history: readonly AlpineOutput[], originalId?: string): AlpineOutput[] {
  const eligible = history.filter(output => !isOpaqueDocument(output));
  const pieces = eligible.slice(0, 4);
  const original = eligible.find(output => output.id === originalId);
  if (original && !pieces.includes(original)) pieces.splice(3, 1, original);
  return pieces;
}

/** Before the kind was persisted separately, it was already part of both receipt ID formats. */
function referenceKind(ref: ReceiptRef): OutputKind | undefined {
  if (isOutputKind(ref.kind)) return ref.kind;
  try {
    const key: unknown = JSON.parse(ref.outputId);
    if (Array.isArray(key) && key.length === 5 && key[0] === ref.sessionId && isOutputKind(key[3])) return key[3];
  } catch {
    // Unrecognized old references can still be checked explicitly against their source.
  }
  return undefined;
}

/** Reserve the original slot across history windows without persisting user content. */
export function worldWorkpieces(history: readonly AlpineOutput[], milestone: (ReceiptRef & { readable?: true }) | undefined,
  title: (item: AlpineOutput) => string, archivedLabel: string): WorldSite["pieces"] {
  const original = milestone?.readable ? milestone : undefined;
  const pieces = physicalWorkpieces(history, original?.outputId).map(o => ({
    id: o.id, label: title(o), kind: o.kind, passed: o.passed,
  }));
  if (original && !history.some(o => o.id === original.outputId)) {
    const kind = referenceKind(original);
    if (kind && kind !== "check") pieces.splice(3, 1, { id: original.outputId, label: archivedLabel, kind, passed: undefined });
  }
  return pieces;
}

export function commissioningOutput(project: AlpineProject): AlpineOutput | undefined {
  const completed = new Map(project.agents.filter(agent => agent.id === agent.sessionId && agent.state === "delivered")
    .map(agent => [agent.id, agent]));
  const verified = new Map<string, boolean>();
  return project.outputs.find(output => {
    const owner = completed.get(output.sessionId);
    if (isOpaqueDocument(output) || output.kind === "check" || !owner || output.turnId !== owner.turnId) return false;
    if (!verified.has(owner.id)) {
      verified.set(owner.id, stageForProject({ ...project, agents: [owner] }) === "complete");
    }
    return verified.get(owner.id);
  });
}
