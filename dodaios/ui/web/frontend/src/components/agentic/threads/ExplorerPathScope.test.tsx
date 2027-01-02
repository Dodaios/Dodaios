import { useContext } from "react";
import { render } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { ChatPathOpener } from "@/components/agentchat/chatPaths";
import { ExplorerPathScope } from "./ExplorerPathScope";

const mocks = vi.hoisted(() => ({ openChatPathInExplorer: vi.fn(async (_path: string, _cwd?: string) => {}) }));
vi.mock("./openChatPathInExplorer", () => mocks);

function Probe({ path }: { path: string }) {
  const open = useContext(ChatPathOpener);
  open?.(path);
  return null;
}

beforeEach(() => mocks.openChatPathInExplorer.mockClear());

test("a path an answer names opens in the Explorer, resolved against the chat's folder", () => {
  render(<ExplorerPathScope cwd="/work/app"><Probe path="src/main.ts" /></ExplorerPathScope>);
  expect(mocks.openChatPathInExplorer).toHaveBeenCalledWith("src/main.ts", "/work/app");
});
