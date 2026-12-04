import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OpenSourceLicensesRow, parseNoticeSections } from "./OpenSourceLicensesModal";

const SAMPLE_NOTICES = [
  "Third-party notices header\n\nIncludes open-source packages.",
  "react@19.0.0\n\nLICENSE\n\nMIT License\nCopyright (c) Meta Platforms",
  "lucide-react@0.500.0\n\nLICENSE\n\nISC License\nCopyright (c) Lucide Contributors",
].join("\n\n----------------------------------------------------------------------\n\n");

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("OpenSourceLicensesModal", () => {
  it("parses divider-separated notices into searchable sections", () => {
    const sections = parseNoticeSections(SAMPLE_NOTICES);
    expect(sections).toHaveLength(3);
    expect(sections[1].title).toBe("react@19.0.0");
    expect(sections[2].title).toBe("lucide-react@0.500.0");
  });

  it("loads /THIRD_PARTY_NOTICES.txt on demand and filters sections by query", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === "/THIRD_PARTY_NOTICES.txt") {
        return new Response(SAMPLE_NOTICES, { status: 200 });
      }
      return new Response("Not Found", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<OpenSourceLicensesRow />);
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("open-source-licenses-button"));
    await waitFor(() => expect(screen.getAllByTestId("license-section")).toHaveLength(3));
    expect(fetchMock).toHaveBeenCalledWith("/THIRD_PARTY_NOTICES.txt", { cache: "no-store" });

    fireEvent.change(screen.getByTestId("licenses-search-input"), { target: { value: "lucide" } });
    expect(screen.getAllByTestId("license-section")).toHaveLength(1);
    expect(screen.getByTestId("license-section").textContent).toContain("ISC License");
  });
});
