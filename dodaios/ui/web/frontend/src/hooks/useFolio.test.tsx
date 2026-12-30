import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { folioApi, type FolioDiff } from "@/lib/folioApi";
import { useFolioActions, useFolioDiff } from "./useFolio";

it("reads the diff again when the run has another commit, so an approval covers what is shown", async () => {
  const read = vi.spyOn(folioApi, "diff").mockResolvedValue({} as FolioDiff);
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { rerender } = renderHook(({ head }) => useFolioDiff("r-1", head, true), {
    wrapper,
    initialProps: { head: "aaa" },
  });
  await waitFor(() => expect(read).toHaveBeenCalledTimes(1));
  rerender({ head: "aaa" });
  expect(read).toHaveBeenCalledTimes(1);
  rerender({ head: "bbb" });
  await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
});

it("keeps where each control's last action started, and its error, when another control acts", async () => {
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { result } = renderHook(() => useFolioActions(), { wrapper });
  await act(async () => {
    await result.current.run("charter:p", () => Promise.reject(new Error("charter_changed")), "line:l1");
  });
  // Two other controls act, one going through and one refused.
  await act(async () => {
    await result.current.run("pause", () => Promise.resolve());
    await result.current.run("project:p", () => Promise.reject(new Error("project_missing")), "head");
  });
  expect(result.current.place("charter:p")).toBe("line:l1");
  expect(result.current.error("charter:p")).toBe("charter_changed");
  expect(result.current.error("project:p")).toBe("project_missing");
  // The control's own next action is what moves its place and ends its error.
  await act(async () => {
    await result.current.run("charter:p", () => Promise.resolve(), "head");
  });
  expect(result.current.place("charter:p")).toBe("head");
  expect(result.current.error("charter:p")).toBe("");
});
