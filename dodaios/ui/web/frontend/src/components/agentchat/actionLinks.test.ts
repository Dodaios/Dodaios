import { describe, expect, it } from "vitest";
import { classifyActionUrl, extractActionLinks, MAX_ACTION_LINKS } from "./actionLinks";
import { STEER_PREFIX, type ToolBlock, type TurnItem } from "./reduce";

function makeTurn(overrides: Partial<TurnItem> = {}): TurnItem {
  return {
    type: "turn",
    id: "turn-1",
    startedMs: 1_700_000_000_000,
    durationMs: 1200,
    status: "done",
    provider: "claude_code",
    model: "claude-sonnet",
    effort: "",
    runner: "cli",
    usage: null,
    liveUsage: null,
    costUsd: null,
    error: null,
    blocks: [],
    ...overrides,
  };
}

function makeTool(overrides: Partial<ToolBlock> & Pick<ToolBlock, "callId" | "name">): ToolBlock {
  return {
    kind: "tool",
    input: {},
    output: "",
    isError: false,
    durationMs: 100,
    approval: null,
    startedMs: 1,
    ...overrides,
  };
}

describe("classifyActionUrl", () => {
  it("classifies GitHub Actions workflow runs and workflows", () => {
    const run = classifyActionUrl("https://github.com/Dodaios/Dodaios/actions/runs/47066820001.");
    expect(run).toMatchObject({
      kind: "github_workflow_run",
      host: "github.com",
      site: "GitHub",
      context: "Dodaios/Dodaios",
      ref: "47066820001",
      url: "https://github.com/Dodaios/Dodaios/actions/runs/47066820001",
    });

    const wf = classifyActionUrl("https://github.com/Dodaios/Dodaios/actions/workflows/release-cut.yml");
    expect(wf).toMatchObject({
      kind: "github_workflow",
      context: "Dodaios/Dodaios",
      ref: "release-cut.yml",
    });
  });

  it("classifies GitHub PRs, new PR links, releases, and issues", () => {
    expect(classifyActionUrl("https://github.com/Dodaios/Dodaios/pull/2223/files")).toMatchObject({
      kind: "github_pr",
      url: "https://github.com/Dodaios/Dodaios/pull/2223",
      context: "Dodaios/Dodaios",
      ref: "2223",
    });
    expect(classifyActionUrl("https://github.com/Dodaios/Dodaios/pull/new/agy/feature")).toMatchObject({
      kind: "github_pr_new",
      context: "Dodaios/Dodaios",
      ref: "agy/feature",
    });
    expect(classifyActionUrl("https://github.com/Dodaios/Dodaios/releases/tag/v6.0.0")).toMatchObject({
      kind: "github_release",
      context: "Dodaios/Dodaios",
      ref: "v6.0.0",
    });
    expect(classifyActionUrl("https://github.com/Dodaios/Dodaios/issues/42")).toMatchObject({
      kind: "github_issue",
      context: "Dodaios/Dodaios",
      ref: "42",
    });
  });

  it("classifies GitLab MRs/pipelines, deployments, and collaborative docs", () => {
    expect(classifyActionUrl("https://gitlab.com/acme/web/-/merge_requests/19")).toMatchObject({
      kind: "gitlab_mr",
      site: "GitLab",
      context: "acme/web",
      ref: "19",
    });
    expect(classifyActionUrl("https://gitlab.com/acme/web/-/pipelines/99123")).toMatchObject({
      kind: "gitlab_pipeline",
      context: "acme/web",
      ref: "99123",
    });
    expect(classifyActionUrl("https://preview-abc.vercel.app")).toMatchObject({
      kind: "deployment",
      site: "Vercel",
      context: "preview-abc.vercel.app",
    });
    expect(classifyActionUrl("https://docs.google.com/document/d/abc123/edit")).toMatchObject({
      kind: "document",
      site: "Google Docs",
    });
    expect(classifyActionUrl("https://linear.app/dodaios/issue/DOD-77/action-cards")).toMatchObject({
      kind: "document",
      site: "Linear",
      ref: "DOD-77",
    });
  });

  it("ignores non-actionable URLs and non-http schemes", () => {
    expect(classifyActionUrl("https://github.com/Dodaios/Dodaios")).toBeNull();
    expect(classifyActionUrl("https://github.com/Dodaios/Dodaios/blob/main/README.md")).toBeNull();
    expect(classifyActionUrl("https://en.wikipedia.org/wiki/TypeScript")).toBeNull();
    expect(classifyActionUrl("javascript:alert(1)")).toBeNull();
  });
});

describe("extractActionLinks", () => {
  it("merges a workflow run from tool output with the descriptive markdown label from prose", () => {
    const turn = makeTurn({
      blocks: [
        makeTool({
          callId: "c1",
          name: "Bash",
          input: { command: "gh workflow run release-cut.yml -f bump=major" },
          output: "Created workflow run: https://github.com/Dodaios/Dodaios/actions/runs/47066820001",
        }),
        {
          kind: "text",
          id: "t1",
          text: "The release cut is running!\n- Workflow run: [Release cut #47066820001](https://github.com/Dodaios/Dodaios/actions/runs/47066820001)",
        },
      ],
    });

    const links = extractActionLinks(turn);
    expect(links).toHaveLength(1);
    expect(links[0]).toMatchObject({
      kind: "github_workflow_run",
      url: "https://github.com/Dodaios/Dodaios/actions/runs/47066820001",
      label: "Release cut #47066820001",
      context: "Dodaios/Dodaios",
      ref: "47066820001",
      fromActionTool: true,
    });
  });

  it("extracts a PR link created by git push or gh pr create even if prose omits the URL", () => {
    const turn = makeTurn({
      blocks: [
        makeTool({
          callId: "c1",
          name: "shell",
          input: { command: "gh pr create --fill" },
          output: "https://github.com/Dodaios/Dodaios/pull/2223\n",
        }),
        {
          kind: "text",
          id: "t1",
          text: "Opened the pull request and enabled auto-merge.",
        },
      ],
    });

    const links = extractActionLinks(turn);
    expect(links).toHaveLength(1);
    expect(links[0]).toMatchObject({
      kind: "github_pr",
      url: "https://github.com/Dodaios/Dodaios/pull/2223",
      label: null,
      ref: "2223",
      fromActionTool: true,
    });
  });

  it("suppresses list/search dumps of many PRs or issues in prose without an action tool", () => {
    const turn = makeTurn({
      blocks: [
        {
          kind: "text",
          id: "t1",
          text: [
            "Open PRs:",
            "- https://github.com/Dodaios/Dodaios/pull/2201",
            "- https://github.com/Dodaios/Dodaios/pull/2202",
            "- https://github.com/Dodaios/Dodaios/pull/2203",
            "- https://github.com/Dodaios/Dodaios/pull/2204",
          ].join("\n"),
        },
      ],
    });
    expect(extractActionLinks(turn)).toEqual([]);
  });

  it("ignores URLs inside fenced code blocks, steer messages, and failed tools", () => {
    const turn = makeTurn({
      blocks: [
        makeTool({
          callId: "c1",
          name: "Bash",
          input: { command: "gh pr create" },
          output: "error: https://github.com/Dodaios/Dodaios/pull/999",
          isError: true,
        }),
        {
          kind: "text",
          id: `${STEER_PREFIX}1`,
          text: "Check https://github.com/Dodaios/Dodaios/pull/888",
        },
        {
          kind: "text",
          id: "t1",
          text: "Example:\n```bash\nopen https://github.com/Dodaios/Dodaios/actions/runs/12345\n```",
        },
      ],
    });
    expect(extractActionLinks(turn)).toEqual([]);
  });

  it("prioritizes action-tool links and caps at MAX_ACTION_LINKS", () => {
    const turn = makeTurn({
      blocks: [
        makeTool({
          callId: "c1",
          name: "Bash",
          input: { command: "gh workflow run release-cut.yml" },
          output: "https://github.com/Dodaios/Dodaios/actions/runs/100",
        }),
        {
          kind: "text",
          id: "t1",
          text: [
            "[Release v6.0.0](https://github.com/Dodaios/Dodaios/releases/tag/v6.0.0)",
            "[PR #2223](https://github.com/Dodaios/Dodaios/pull/2223)",
            "[Issue #10](https://github.com/Dodaios/Dodaios/issues/10)",
            "[Spec doc](https://docs.google.com/document/d/abc123/edit)",
          ].join("\n"),
        },
      ],
    });

    const links = extractActionLinks(turn);
    expect(links).toHaveLength(MAX_ACTION_LINKS);
    expect(links.map((l) => l.kind)).toEqual([
      "github_workflow_run",
      "github_release",
      "github_pr",
    ]);
  });
});
