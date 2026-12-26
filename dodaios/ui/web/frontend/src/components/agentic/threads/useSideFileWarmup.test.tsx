import { cleanup, render } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const schedule = vi.hoisted(() => ({ calls: 0, cancels: 0 }));
vi.mock("@/components/agentic/editor/filePrefetch", () => ({
  scheduleSideFileWarmup: () => { schedule.calls += 1; return () => { schedule.cancels += 1; }; },
}));

import { useSideFileWarmup } from "./useSideFileWarmup";

function Timeline({ withFile }: { withFile: boolean }) {
  const scroller = useRef<HTMLDivElement | null>(null);
  useSideFileWarmup(scroller, withFile ? 1 : 0);
  return <div ref={scroller}>
    <p>An answer</p>
    {withFile && <a data-testid="chat-path-link" data-file-ref="file" href="#x">config.py</a>}
  </div>;
}

beforeEach(() => { schedule.calls = 0; schedule.cancels = 0; });
afterEach(cleanup);

it("prepares the editor only for a conversation that names a file", () => {
  const view = render(<Timeline withFile={false} />);
  expect(schedule.calls).toBe(0);
  view.rerender(<Timeline withFile />);
  expect(schedule.calls).toBe(1);
  view.unmount();
  // Leaving the thread cancels a warm-up that has not run yet.
  expect(schedule.cancels).toBe(1);
});
