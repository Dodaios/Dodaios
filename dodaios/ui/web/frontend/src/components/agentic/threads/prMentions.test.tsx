import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import {
  PR_DRAG_MIME,
  dragCarriesPullRequest,
  formatPullRequestPlainText,
  insertTextAtSelection,
  linksToPullRequestMentions,
  loadPullRequestDrag,
  prMentionLabel,
  prMentionSpans,
  prMentionsToLinks,
  prepareDroppedPrMention,
  readPullRequestDrag,
  rememberPullRequestStates,
  splitPullRequestLinks,
  type PullRequestDragPayload,
} from "./prMentions";
import { MagicWordText, SentTextWithPullRequests } from "./MagicWordText";
import { PULL_REQUEST_TONE } from "../pullRequestTone";

afterEach(cleanup);

function fakeDataTransfer(): DataTransfer {
  const store = new Map<string, string>();
  return {
    effectAllowed: "none",
    dropEffect: "none",
    get types() {
      return Array.from(store.keys());
    },
    setData(type: string, value: string) {
      store.set(type, value);
    },
    getData(type: string) {
      return store.get(type) ?? "";
    },
  } as unknown as DataTransfer;
}

describe("sidebar pull request drag and inline mentions", () => {
  const samplePr: PullRequestDragPayload = {
    number: 2459,
    state: "draft",
    repo: "Dodaios/Dodaios",
    url: "https://github.com/Dodaios/Dodaios/pull/2459",
    title: "Keep the node preview",
  };

  it("loads PR drag data for both rich composers and plain text inputs", () => {
    const dt = fakeDataTransfer();
    loadPullRequestDrag(dt, samplePr);

    expect(dt.effectAllowed).toBe("copy");
    expect(dragCarriesPullRequest(dt)).toBe(true);
    expect(dt.getData("text/plain")).toBe("https://github.com/Dodaios/Dodaios/pull/2459");
    expect(dt.getData("text/uri-list")).toBe("https://github.com/Dodaios/Dodaios/pull/2459");
    expect(readPullRequestDrag(dt)).toEqual(samplePr);
  });

  it("falls back to repo#number or PR #number when a PR has no URL", () => {
    expect(formatPullRequestPlainText({ number: 42, repo: "acme/app", url: "" })).toBe("acme/app#42");
    expect(formatPullRequestPlainText({ number: 42, repo: "", url: "" })).toBe("PR #42");
  });

  it("deduplicates labels when two repositories share a PR number", () => {
    expect(prMentionLabel({ number: 12, repo: "acme/app" }, [])).toBe("PR #12");
    expect(prMentionLabel({ number: 12, repo: "acme/site" }, ["PR #12"])).toBe("acme/site#12");
    expect(prMentionLabel({ number: 12, repo: "acme/site" }, ["PR #12", "acme/site#12"])).toBe("PR #12 (2)");
  });

  it("converts inline PR mentions to Markdown links on send and back on recall", () => {
    const { mention } = prepareDroppedPrMention(samplePr, []);
    const text = `Please check @${mention.label} before merging`;
    const spans = prMentionSpans(text, [mention]);
    expect(spans.map((s) => text.slice(s.start, s.end))).toEqual(["@PR #2459"]);

    const sent = prMentionsToLinks(text, [mention]);
    expect(sent).toBe("Please check [PR #2459](https://github.com/Dodaios/Dodaios/pull/2459) before merging");

    const recalled = linksToPullRequestMentions(sent);
    expect(recalled.text).toBe(text);
    expect(recalled.prs).toHaveLength(1);
    expect(recalled.prs[0].number).toBe(2459);
    expect(recalled.prs[0].repo).toBe("Dodaios/Dodaios");
    expect(recalled.prs[0].url).toBe("https://github.com/Dodaios/Dodaios/pull/2459");
  });

  it("splits sent messages into plain text and GitHub PR links", () => {
    const sent = "Review [PR #2459](https://github.com/Dodaios/Dodaios/pull/2459) and [PR #2456](https://github.com/Dodaios/Dodaios/pull/2456)";
    expect(splitPullRequestLinks(sent)).toEqual([
      { text: "Review " },
      { label: "PR #2459", url: "https://github.com/Dodaios/Dodaios/pull/2459", repo: "Dodaios/Dodaios", number: 2459 },
      { text: " and " },
      { label: "PR #2456", url: "https://github.com/Dodaios/Dodaios/pull/2456", repo: "Dodaios/Dodaios", number: 2456 },
    ]);
  });

  it("inserts plain text at a selection with clean spacing", () => {
    expect(insertTextAtSelection("Check this", "https://github.com/a/b/pull/1", 10, 10)).toEqual({
      text: "Check this https://github.com/a/b/pull/1",
      caret: 40,
    });
    expect(insertTextAtSelection("Checkplease", "https://github.com/a/b/pull/1", 5, 5)).toEqual({
      text: "Check https://github.com/a/b/pull/1 please",
      caret: 36,
    });
  });

  it("renders inline PR mentions in MagicWordText as a PR pill", () => {
    const { mention } = prepareDroppedPrMention(samplePr, []);
    const text = "Look at @PR #2459 now";
    const spans = prMentionSpans(text, [mention]);
    render(<MagicWordText text={text} prMentions={spans} />);
    const pill = screen.getByTestId("pr-mention");
    expect(pill.textContent).toBe("@PR #2459");
  });

  it("rejects malformed PR drag payloads", () => {
    const dt = fakeDataTransfer();
    dt.setData(PR_DRAG_MIME, "{bad json");
    expect(readPullRequestDrag(dt)).toBeNull();
  });

  it("renders sent PR chips with their real live GitHub state colour and updates reactively", () => {
    rememberPullRequestStates([
      { repo: "Dodaios/Dodaios", number: 2475, state: "open" },
      { repo: "Dodaios/Dodaios", number: 2465, state: "closed" },
    ]);
    render(
      <SentTextWithPullRequests
        text="[PR #2475](https://github.com/Dodaios/Dodaios/pull/2475) [PR #2465](https://github.com/Dodaios/Dodaios/pull/2465) What about these two?"
        magic={false}
      />,
    );
    const openChip = screen.getByTestId("sent-pr-link-2475");
    const closedChip = screen.getByTestId("sent-pr-link-2465");
    expect(openChip.getAttribute("data-pr-state")).toBe("open");
    expect(closedChip.getAttribute("data-pr-state")).toBe("closed");
    expect(openChip.querySelector("svg")?.getAttribute("class")).toContain(PULL_REQUEST_TONE.open);
    expect(closedChip.querySelector("svg")?.getAttribute("class")).toContain(PULL_REQUEST_TONE.closed);

    act(() => {
      rememberPullRequestStates([{ repo: "Dodaios/Dodaios", number: 2475, state: "merged" }]);
    });
    expect(openChip.getAttribute("data-pr-state")).toBe("merged");
    expect(openChip.querySelector("svg")?.getAttribute("class")).toContain(PULL_REQUEST_TONE.merged);
  });
});
