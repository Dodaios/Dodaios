import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { folioApi, type FolioDiff } from "@/lib/folioApi";
import { useFolioDiff } from "./useFolio";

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
