import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

const openExternalUrl = vi.hoisted(() => vi.fn());
vi.mock("@/lib/openExternal", () => ({ openExternalUrl }));

import { FRAMED_LINK_MESSAGE } from "@/hooks/useFramedPageLinks";

import type { FactoryOrder } from "../data/orders";
import { BenchViewer } from "./BenchViewer";

afterEach(cleanup);

it("opens a web link of a page an order wrote outside its frame", () => {
  const page = { id: "p", kind: "page", name: "report.html", path: "report.html", size: 1, modified_ms: 0, url: "/page" };
  const order = { session_id: "s", code: "1", title: "Report", agent: "a", agent_label: "A", artifacts: [page], changed: [], check: null, finished: null };
  render(<BenchViewer order={order as unknown as FactoryOrder} say={(key) => key} canOpenThread={false} onOpenThread={vi.fn()} onClose={vi.fn()} />);
  fireEvent.click(screen.getByTestId("factory-bench-run"));
  const source = (screen.getByTestId("factory-bench-page") as HTMLIFrameElement).contentWindow;
  const data = { type: FRAMED_LINK_MESSAGE, href: "https://example.test/source" };
  act(() => void window.dispatchEvent(new MessageEvent("message", { source, data })));
  expect(openExternalUrl.mock.calls).toEqual([["https://example.test/source"]]);
});
