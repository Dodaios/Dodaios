import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentChatProvider, AgentChatSession } from "@/lib/agentChatApi";
import type { CloudCapability } from "@/lib/agentCloudApi";
import type { NoticeItem } from "@/components/agentchat/reduce";

const cloudApi = vi.hoisted(() => ({
  fetchSessionCloudStatus: vi.fn(),
  fetchSessionCloudDiff: vi.fn(),
  applySessionCloudResult: vi.fn(),
}));
vi.mock("@/lib/agentCloudApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/agentCloudApi")>()),
  ...cloudApi,
}));

const computers = vi.hoisted(() => ({ rows: [] as unknown[] }));
vi.mock("@/hooks/useComputers", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useComputers")>()),
  useComputerChoiceList: () => ({ computers: computers.rows, loaded: true }),
}));

import { ThreadCloudBar } from "./ThreadCloudBar";
import { computersApi } from "@/lib/computersApi";
import { MOVE_HERE, ThreadMachineChip } from "./ThreadMachineChip";
import { THREAD_MOVED_KIND, ThreadMovedLine, threadMovedText } from "./ThreadNoticeLines";

const CLOUD: CloudCapability = {
  label: "Agent Cloud",
  mode: "session",
  requires_env: false,
  supports_env: false,
  portal_url: "https://cloud.example/code",
  supports_apply: true,
  supports_diff: false,
  continues_locally: true,
};

const CLOUD_ONLY: CloudCapability = { ...CLOUD, label: "Task Cloud", continues_locally: false };

function provider(cloud: CloudCapability | null): Pick<AgentChatProvider, "id" | "cloud"> {
  return { id: "agent", cloud };
}

const session = {
  session_id: "s-1",
  title: "Cloud thread",
  provider: "agent",
  model: "",
  effort: "",
  cwd: "/repo",
  permission_mode: "",
  computer_id: "cloud",
  vendor_session: "session_01ABC",
  created_ms: 0,
  updated_ms: 0,
  message_count: 2,
  preview: "",
} as AgentChatSession;

function notice(data: Record<string, unknown>): NoticeItem {
  return {
    type: "notice", id: "n1", kind: THREAD_MOVED_KIND, text: "Moved (backend text).", agentName: "", agentId: "",
    status: "", tsMs: 0, data, resolved: "",
  } as NoticeItem;
}

const t = (key: string): string => key;

beforeEach(() => {
  computers.rows = [
    { id: "vps-1", name: "Build box", enabled: true, health: { status: "online" } },
    { id: "vps-2", name: "GPU box", enabled: true, health: { status: "online" } },
  ];
  cloudApi.fetchSessionCloudStatus.mockReset().mockResolvedValue({ status: "ready", can_diff: false, can_apply: true });
  cloudApi.fetchSessionCloudDiff.mockReset();
  cloudApi.applySessionCloudResult.mockReset();
});

afterEach(() => cleanup());

describe("ThreadMachineChip while the agent works", () => {
  it("stays usable and a pick is handed on to wait for the answer", () => {
    const onChange = vi.fn();
    render(<ThreadMachineChip computerId="" onChange={onChange} draft={false} locked className="" provider={provider(CLOUD)} />);
    const button = screen.getByTestId("thread-machine") as HTMLButtonElement;
    expect(button.disabled).toBe(false);
    expect(button.dataset.working).toBe("true");
    fireEvent.click(button);
    fireEvent.click(screen.getByRole("menuitem", { name: /Build box/ }));
    expect(onChange).toHaveBeenCalledWith("vps-1");
  });

  it("names the waiting target and takes the move back on a pick of the current place", () => {
    const onChange = vi.fn();
    render(<ThreadMachineChip computerId="" onChange={onChange} draft={false} locked className=""
      provider={provider(CLOUD)} pendingMove="vps-2" />);
    const button = screen.getByTestId("thread-machine");
    expect(screen.getByTestId("thread-machine-waiting").textContent).toContain("GPU box");
    expect(button.getAttribute("title")).toContain("GPU box");
    fireEvent.click(button);
    expect(screen.getByRole("menuitem", { name: /GPU box/ }).textContent).toContain("after this answer");
    fireEvent.click(screen.getByRole("menuitem", { name: /This computer/ }));
    expect(onChange).toHaveBeenCalledWith("");
  });

  it("shows a move back to this computer as waiting for this computer", () => {
    render(<ThreadMachineChip computerId="vps-1" onChange={vi.fn()} draft={false} locked className=""
      provider={provider(CLOUD)} pendingMove={MOVE_HERE} />);
    expect(screen.getByTestId("thread-machine").textContent).toContain("Build box");
    expect(screen.getByTestId("thread-machine-waiting").textContent).toContain("This computer");
  });

  it("does not resend the place the thread is already on when nothing waits", () => {
    const onChange = vi.fn();
    render(<ThreadMachineChip computerId="vps-1" onChange={onChange} draft={false} locked={false} className=""
      provider={provider(CLOUD)} />);
    fireEvent.click(screen.getByTestId("thread-machine"));
    fireEvent.click(screen.getByRole("menuitem", { name: /Build box/ }));
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe("ThreadCloudBar continue here", () => {
  it("offers to continue the cloud session on this computer when the cloud allows it", () => {
    const onContinueHere = vi.fn();
    render(<ThreadCloudBar session={session} cloud={CLOUD} onContinueHere={onContinueHere} />);
    fireEvent.click(screen.getByTestId("thread-cloud-continue-here"));
    expect(onContinueHere).toHaveBeenCalledTimes(1);
    // The teleport command stays available as an icon button.
    expect(screen.getByTestId("thread-cloud-apply").getAttribute("aria-label")).toBe("Copy teleport");
  });

  it("is off while a move already waits", () => {
    render(<ThreadCloudBar session={{ ...session, pending_move: MOVE_HERE }} cloud={CLOUD} onContinueHere={vi.fn()} />);
    expect((screen.getByTestId("thread-cloud-continue-here") as HTMLButtonElement).disabled).toBe(true);
  });

  it("is not offered for a cloud whose session cannot come here", () => {
    render(<ThreadCloudBar session={session} cloud={CLOUD_ONLY} onContinueHere={vi.fn()} />);
    expect(screen.queryByTestId("thread-cloud-continue-here")).toBeNull();
    expect(screen.getByTestId("thread-cloud-apply").textContent).toContain("Copy teleport");
  });
});

describe("thread_moved notice", () => {
  it("says where the thread runs now and what became of the conversation", () => {
    expect(threadMovedText(notice({ phase: "moved", conversation: "kept", to_kind: "computer", to_name: "Build box" }), t))
      .toBe("thread_turn.thread_moved.kept");
    render(<ThreadMovedLine item={notice({ phase: "moved", conversation: "kept", to_kind: "computer", to_name: "Build box" })} />);
    expect(screen.getByTestId("thread-moved-notice").textContent)
      .toBe("Now runs on Build box. The agent keeps its conversation.");
  });

  it("names this computer and the cloud in the reader's language", () => {
    render(<>
      <ThreadMovedLine item={notice({ phase: "moved", conversation: "fresh", to_kind: "here", to_name: "" })} />
      <ThreadMovedLine item={notice({ phase: "moved", conversation: "teleport", to_kind: "here", to_name: "" })} />
      <ThreadMovedLine item={notice({ phase: "carry_failed", from_kind: "computer", from_name: "GPU box" })} />
      <ThreadMovedLine item={notice({ phase: "dropped" })} />
    </>);
    const lines = screen.getAllByTestId("thread-moved-notice").map((line) => line.textContent);
    expect(lines[0]).toContain("Now runs on this computer.");
    expect(lines[1]).toContain("brings the cloud session here");
    expect(lines[2]).toContain("from GPU box");
    expect(lines[3]).toContain("stays where it is");
  });

  it("falls back to the backend text for data it does not know", () => {
    expect(threadMovedText(notice({ phase: "moved", conversation: "something-new" }), t)).toBe("Moved (backend text).");
  });
});

it("checks the selected provider before choosing an automatic thread target", async () => {
  const options = vi.spyOn(computersApi, "placement").mockResolvedValue({ enabled: true, local_weight: 2 });
  const choose = vi.spyOn(computersApi, "pickPlacement").mockResolvedValue("vps-2");
  const change = vi.fn();
  try {
    render(<ThreadMachineChip computerId="" onChange={change} draft locked={false} className="" provider={provider(CLOUD)} />);
    fireEvent.click(screen.getByTestId("thread-machine"));
    fireEvent.click(await screen.findByRole("menuitem", { name: /Automatic/ }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("vps-2"));
    expect(choose).toHaveBeenCalledWith({ provider: provider(CLOUD).id });
  } finally {
    choose.mockRestore();
    options.mockRestore();
  }
});
