/**
 * The charter of a project: reached from the project's head, it says first
 * whether anything is in force, shows every drafted line with the passage and
 * the file it rests on, and sends each of the person's changes and their
 * confirmation with the stamp of what they read. A refusal is said in words
 * beside the buttons.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { FolioView } from "@/views/FolioView";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import { CHARTER_SECTIONS, type Charter, type CharterLine } from "@/lib/folioCharterApi";
import { useEventStore } from "@/store/events";
import { workingOverview } from "@/views/folio/testFixtures";

type Call = { url: string; method: string; body: Record<string, unknown> | undefined };

const drafted = (id: string, text: string, quote: string): CharterLine => ({
  id,
  text,
  by: "folio",
  file: "README.md",
  quote,
  change: "",
});

function charterOf(state: Charter["state"], over: Partial<Charter> = {}): Charter {
  const none = () => Object.fromEntries(CHARTER_SECTIONS.map((s) => [s, []])) as unknown as Charter["sections"];
  const sections = none();
  if (state !== "none") {
    sections.audience = [drafted("a1", "Field engineers who work offline.", "field engineers who work without a network")];
    sections.limits = [
      drafted("l1", "No change may need a server of our own.", "It runs without servers of our own."),
      drafted("l2", "Every feature works on three operating systems.", "It works on Windows, macOS and Linux."),
    ];
  }
  return {
    project: "harbor-notes",
    state,
    in_force: state === "confirmed" || state === "amendment",
    stamp: 100,
    revision: "a".repeat(40),
    confirmed_ms: state === "confirmed" || state === "amendment" ? Date.now() - 3_600_000 : 0,
    drafted_ms: state === "none" ? 0 : Date.now() - 60_000,
    sections,
    removed: none(),
    missing: state === "none" ? [] : ["docs_index", "decisions"],
    drafted: state === "none" ? 0 : 4,
    kept: state === "none" ? 0 : 3,
    ...over,
  };
}

let charter: Charter;
let calls: Call[];
let failing: Record<string, [number, string]>;

function backend() {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : undefined;
    calls.push({ url, method, body });
    const json = (payload: unknown, status = 200) => new Response(JSON.stringify(payload), { status });
    for (const [suffix, [status, detail]] of Object.entries(failing)) {
      if (url.endsWith(suffix) && method !== "GET") return json({ detail }, status);
    }
    if (url === "/api/folio") return json(workingOverview());
    const match = /^\/api\/folio\/projects\/([^/]+)\/charter(\/\w+)?$/.exec(url);
    if (!match) return json({ detail: "Not found" }, 404);
    if (match[1] !== "harbor-notes") return json(charterOf("none", { project: match[1] }));
    if (method === "POST" && match[2] === "/draft") charter = charterOf("draft", { stamp: charter.stamp + 1 });
    if (method === "POST" && match[2] === "/confirm") charter = { ...charter, state: "confirmed", in_force: true, confirmed_ms: Date.now(), stamp: charter.stamp + 1 };
    if (method === "POST" && match[2] === "/discard") charter = charterOf(charter.in_force ? "confirmed" : "none");
    if (method === "PUT") {
      const sent = body!.sections as Record<string, { id: string; text: string }[]>;
      const before = new Map(CHARTER_SECTIONS.flatMap((s) => charter.sections[s]).map((line) => [line.id, line]));
      const sections = Object.fromEntries(
        CHARTER_SECTIONS.map((s) => [
          s,
          sent[s].map((row, n): CharterLine => {
            const old = before.get(row.id);
            return old && old.text === row.text
              ? old
              : { id: row.id || `${s}-own-${n}`, text: row.text, by: "person", file: old?.file ?? "", quote: old?.quote ?? "", change: "" };
          }),
        ]),
      ) as Charter["sections"];
      charter = { ...charter, state: charter.in_force ? "amendment" : "draft", sections, stamp: charter.stamp + 1 };
    }
    return json(charter);
  });
}

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <FolioView />
    </QueryClientProvider>,
  );
}

async function openCharter(): Promise<HTMLElement> {
  renderView();
  fireEvent.click(await screen.findByTestId("folio-charter-open"));
  const page = await screen.findByTestId("folio-charter");
  await within(page).findByTestId("folio-charter-lead");
  return page;
}

const sent = (suffix: string) => calls.filter((c) => c.method !== "GET" && c.url.endsWith(suffix));
const lineTexts = (section: HTMLElement) =>
  within(section)
    .queryAllByTestId("folio-charter-line")
    .map((line) => line.querySelector("p")?.textContent?.trim());

/** A catalog key that reached the screen unresolved. */
function rawKeys(): string[] {
  const found = new Set<string>();
  const scan = (text: string | null) => {
    for (const match of (text ?? "").matchAll(/\bfolio\.[a-z0-9_]+(?:\.[a-z0-9_]+)*/g)) found.add(match[0]);
  };
  scan(document.body.textContent);
  for (const element of document.body.querySelectorAll("[title], [aria-label], [placeholder]")) {
    for (const name of ["title", "aria-label", "placeholder"]) scan(element.getAttribute(name));
  }
  return [...found];
}

beforeAll(async () => {
  setUiLanguage("en");
  await loadLocaleChunk("folio");
});

beforeEach(() => {
  charter = charterOf("draft");
  calls = [];
  failing = {};
  useEventStore.setState({ activeSection: "folio", toasts: [], assistantName: "Nova" });
  vi.stubGlobal("fetch", backend());
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the way to the charter", () => {
  it("stands on the project's head and says when a draft waits", async () => {
    renderView();
    const link = await screen.findByTestId("folio-charter-open");
    await waitFor(() => expect(link.dataset.state).toBe("draft"));
    expect(link.textContent).toContain("Charter");
    expect(link.textContent).toContain("A draft waits for you");
    // The project's work is still what the page shows until the person opens the charter.
    expect(screen.getByTestId("folio-project")).toBeTruthy();
    expect(screen.queryByTestId("folio-charter")).toBeNull();
  });

  it("opens in place of the project's work and leads back to it", async () => {
    await openCharter();
    expect(screen.queryByTestId("folio-project")).toBeNull();
    fireEvent.click(screen.getByTestId("folio-charter-back"));
    expect(await screen.findByTestId("folio-project")).toBeTruthy();
    expect(screen.queryByTestId("folio-charter")).toBeNull();
  });
});

describe("a draft", () => {
  it("says that nothing is in force, and shows each line with its passage and file", async () => {
    const page = await openCharter();
    const lead = within(page).getByTestId("folio-charter-lead");
    expect(lead.dataset.state).toBe("draft");
    expect(lead.textContent).toContain("Nothing in it is in force until you confirm it");
    const limits = within(page).getByTestId("folio-charter-limits");
    expect(within(limits).getByRole("heading", { name: "Hard limits" })).toBeTruthy();
    expect(lineTexts(limits)).toEqual(["No change may need a server of our own.", "Every feature works on three operating systems."]);
    const evidence = within(limits).getAllByTestId("folio-charter-evidence")[0];
    expect(evidence.textContent).toContain("It runs without servers of our own.");
    expect(evidence.textContent).toContain("README.md");
    // The counts of the draft, as "x of n", and what was not found.
    const facts = within(page).getByTestId("folio-charter-facts").textContent;
    expect(facts).toContain("3 of 4 drafted lines were kept");
    expect(facts).toContain("Not found in this project: an index of the docs, decision records.");
    expect(within(within(page).getByTestId("folio-charter-jobs")).getByTestId("folio-charter-empty")).toBeTruthy();
    expect(rawKeys()).toEqual([]);
  });

  it("is confirmed with the stamp of what was read", async () => {
    const page = await openCharter();
    fireEvent.click(within(page).getByTestId("folio-charter-confirm"));
    await waitFor(() => expect(within(page).getByTestId("folio-charter-lead").dataset.state).toBe("confirmed"));
    expect(sent("/charter/confirm").map((c) => c.body)).toEqual([{ seen: 100 }]);
    expect(within(page).getByTestId("folio-charter-lead").textContent).toContain("You confirmed this charter");
    expect(within(page).queryByTestId("folio-charter-confirm")).toBeNull();
    expect(rawKeys()).toEqual([]);
  });

  it("keeps the person's rewording, their own line and their removal as one request each", async () => {
    const page = await openCharter();
    const limits = () => within(page).getByTestId("folio-charter-limits");

    fireEvent.click(within(limits()).getAllByTestId("folio-charter-edit")[0]);
    fireEvent.change(within(limits()).getByTestId("folio-charter-edit-text"), { target: { value: "Nothing may need a server we run." } });
    fireEvent.click(within(limits()).getByTestId("folio-charter-save"));
    await waitFor(() => expect(lineTexts(limits())[0]).toBe("Nothing may need a server we run."));
    const first = sent("/charter")[0];
    expect(first.method).toBe("PUT");
    expect(first.body!.seen).toBe(100);
    expect((first.body!.sections as Record<string, unknown>).limits).toEqual([
      { id: "l1", text: "Nothing may need a server we run." },
      { id: "l2", text: "Every feature works on three operating systems." },
    ]);
    expect((first.body!.sections as Record<string, unknown>).audience).toEqual([{ id: "a1", text: "Field engineers who work offline." }]);
    expect(within(limits()).getAllByTestId("folio-charter-line")[0].dataset.by).toBe("person");
    expect(within(limits()).getByTestId("folio-charter-yours").textContent).toBe("Your line");

    fireEvent.change(within(limits()).getByTestId("folio-charter-add-text"), { target: { value: "No telemetry." } });
    fireEvent.click(within(limits()).getByTestId("folio-charter-add"));
    await waitFor(() => expect(lineTexts(limits())).toHaveLength(3));
    expect(sent("/charter")[1].body!.seen).toBe(101);
    expect((within(limits()).getByTestId("folio-charter-add-text") as HTMLInputElement).value).toBe("");

    fireEvent.click(within(limits()).getAllByTestId("folio-charter-remove")[1]);
    await waitFor(() => expect(lineTexts(limits())).toEqual(["Nothing may need a server we run.", "No telemetry."]));
    expect(rawKeys()).toEqual([]);
  });

  it("says a refusal in words beside the buttons", async () => {
    failing = { "/charter/draft": [409, "charter_no_model"], "/charter/confirm": [409, "charter_changed"] };
    const page = await openCharter();
    fireEvent.click(within(page).getByTestId("folio-charter-draft"));
    const error = await within(page).findByTestId("folio-charter-action-error");
    expect(error.textContent).toContain("No subscription or local model is free for this right now");
    fireEvent.click(within(page).getByTestId("folio-charter-confirm"));
    await waitFor(() =>
      expect(within(page).getByTestId("folio-charter-action-error").textContent).toContain("The charter changed since you read it"),
    );
    expect(rawKeys()).toEqual([]);
  });
});

describe("the other states", () => {
  it("a project without a charter offers a draft and room for the person's own lines", async () => {
    charter = charterOf("none");
    const page = await openCharter();
    expect(within(page).getByTestId("folio-charter-lead").textContent).toContain("This project has no charter yet. Nova can draft one");
    expect(within(page).queryByTestId("folio-charter-confirm")).toBeNull();
    expect(within(page).queryByTestId("folio-charter-facts")).toBeNull();
    expect(within(page).getAllByTestId("folio-charter-add")).toHaveLength(5);
    fireEvent.click(within(page).getByTestId("folio-charter-draft"));
    await waitFor(() => expect(within(page).getByTestId("folio-charter-lead").dataset.state).toBe("draft"));
    expect(sent("/charter/draft")).toHaveLength(1);
    expect(rawKeys()).toEqual([]);
  });

  it("a draft for a project without a README is short, says what was not found and cannot be confirmed empty", async () => {
    const empty = charterOf("none");
    charter = { ...empty, state: "draft", drafted_ms: Date.now(), missing: ["readme", "docs_index", "decisions", "instructions"] };
    const page = await openCharter();
    expect(within(page).getByTestId("folio-charter-facts").textContent).toBe(
      "Not found in this project: a README, an index of the docs, decision records, instruction files for coding agents.",
    );
    expect(within(page).queryAllByTestId("folio-charter-line")).toHaveLength(0);
    expect((within(page).getByTestId("folio-charter-confirm") as HTMLButtonElement).disabled).toBe(true);
    expect(rawKeys()).toEqual([]);
  });

  it("an amendment shows what would be new and what would go, and that the confirmed charter still stands", async () => {
    const base = charterOf("amendment");
    charter = {
      ...base,
      sections: {
        ...base.sections,
        limits: [base.sections.limits[0], { ...drafted("l3", "No account is needed.", "It needs no account."), change: "new" }],
      },
      removed: { ...base.removed, limits: [base.sections.limits[1]] },
    };
    const page = await openCharter();
    expect(within(page).getByTestId("folio-charter-lead").textContent).toContain("The charter you confirmed stays in force until you confirm them");
    const limits = within(page).getByTestId("folio-charter-limits");
    expect(within(limits).getByTestId("folio-charter-change").textContent).toBe("New");
    const removed = within(limits).getByTestId("folio-charter-removed");
    expect(removed.textContent).toContain("Would be removed");
    expect(removed.textContent).toContain("Every feature works on three operating systems.");
    expect(within(page).getByTestId("folio-charter-confirm").textContent).toBe("Confirm the changes");
    fireEvent.click(within(page).getByTestId("folio-charter-discard"));
    await waitFor(() => expect(within(page).getByTestId("folio-charter-lead").dataset.state).toBe("confirmed"));
    expect(sent("/charter/discard").map((c) => c.body)).toEqual([{ seen: 100 }]);
    expect(rawKeys()).toEqual([]);
  });

  it("a backend without the route leaves the link in place and says so on the page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) =>
        String(input) === "/api/folio"
          ? new Response(JSON.stringify(workingOverview()))
          : new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }),
      ),
    );
    renderView();
    fireEvent.click(await screen.findByTestId("folio-charter-open"));
    const error = await screen.findByTestId("folio-charter-error");
    expect(error.textContent).toContain("The charter could not be read. Not found");
    expect(rawKeys()).toEqual([]);
  });
});
