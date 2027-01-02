import { beforeEach, expect, test, vi } from "vitest";

const locatePath = vi.fn();
const openPathBeside = vi.fn();
vi.mock("./openPathBeside", () => ({
  isRelative: () => true,
  resolveChatPath: vi.fn(),
  locatePath: (...args: unknown[]) => locatePath(...args),
  openPathBeside: (...args: unknown[]) => openPathBeside(...args),
}));
vi.mock("./openCodingThread", () => ({ showCodingThreads: vi.fn() }));
vi.mock("@/lib/agenticIdeApi", () => ({ fetchIdeProjects: vi.fn(async () => ({ projects: [], active_workspace_id: null })) }));
vi.mock("@/lib/openLocalPath", () => ({ openLocalPath: vi.fn(async () => {}) }));

import { openNamedPath } from "./openChatPathInExplorer";

beforeEach(() => {
  locatePath.mockReset();
  openPathBeside.mockReset();
});

test("a file keeps opening beside the conversation at the line the answer names", async () => {
  locatePath.mockResolvedValue({ kind: "file" });
  await openNamedPath("src/a.ts", "/work", 12);
  expect(openPathBeside).toHaveBeenCalledWith("src/a.ts", "/work", 12);
});

test("a folder does not open beside the conversation", async () => {
  locatePath.mockResolvedValue({ kind: "folder" });
  await openNamedPath("src", "/work");
  expect(openPathBeside).not.toHaveBeenCalled();
});
