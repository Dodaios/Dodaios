import { describe, expect, it } from "vitest";
import { cliState, mergeDiscoveredClis } from "./connectDetection";

describe("mergeDiscoveredClis", () => {
  it("merges all 10 built-in CLIs and custom CLIs generically while excluding plain shells and ollama wrappers", () => {
    const builtInAgents = [
      "claude",
      "codex",
      "cursor",
      "opencode",
      "kimi",
      "glm",
      "grok-build",
      "antigravity",
      "deepseek-harness",
      "devin",
    ];
    const merged = mergeDiscoveredClis(
      [
        ...builtInAgents.map((name) => ({
          name,
          display_name: name.toUpperCase(),
          installed: name === "cursor" || name === "opencode",
          install_command: `install ${name}`,
          kind: "cli",
          custom: false,
          login: name === "devin" ? ("ready" as const) : ("unverified" as const),
        })),
        { name: "my-custom", display_name: "My Custom", installed: true, install_command: null, kind: "cli", custom: true },
        { name: "shell", display_name: "Plain Terminal", installed: true, install_command: null, kind: "shell" },
      ],
      [
        { id: "devin", label: "Devin", agent: "devin", cli_installed: true, family: "devin" },
        { id: "ollama-claude", label: "Ollama", agent: "", harness_agent: "claude", cli_installed: true },
        { id: "catalog-only", label: "Catalog Only", agent: "catalog-only", cli_installed: true, family: "custom" },
      ],
    );

    const names = merged.map((c) => c.agent);
    for (const expected of builtInAgents) {
      expect(names).toContain(expected);
    }
    expect(names).toContain("my-custom");
    expect(names).toContain("catalog-only");
    expect(names).not.toContain("shell");
    expect(names).not.toContain("ollama-claude");

    const devin = merged.find((c) => c.agent === "devin");
    expect(devin?.installed).toBe(true);
    expect(devin?.login).toBe("ready");
    expect(devin?.installCommand).toBe("install devin");

    const custom = merged.find((c) => c.agent === "my-custom");
    expect(custom?.custom).toBe(true);
  });
});

describe("cliState", () => {
  it("follows the registry's word, and only a confirmed login is ready", () => {
    expect(cliState({ installed: true, login: "ready" })).toBe("ready");
    expect(cliState({ installed: true, login: "needs_login" })).toBe("needs_login");
    expect(cliState({ installed: true, login: "unverified" })).toBe("unverified");
    // A saved key does not make a CLI that is not there ready.
    expect(cliState({ installed: false, login: "ready" })).toBe("not_installed");
    expect(cliState(undefined)).toBe("not_installed");
  });

  it("prefers the CLI's own account check where there is one", () => {
    const cli = { installed: true, login: "unverified" as const };
    expect(cliState(cli, { checking: true, connected: false })).toBe("checking");
    expect(cliState(cli, { checking: false, connected: false })).toBe("needs_login");
    expect(cliState(cli, { checking: false, connected: true })).toBe("ready");
    expect(cliState(cli, { checking: false, connected: false, installed: false })).toBe("not_installed");
  });
});
