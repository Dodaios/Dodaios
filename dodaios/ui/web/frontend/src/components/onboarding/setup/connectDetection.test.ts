import { describe, expect, it } from "vitest";
import { cliConnectionState, mergeDiscoveredClis } from "./connectDetection";

describe("cliConnectionState", () => {
  it("distinguishes confirmed ready, needs_login, unverified, and not_installed", () => {
    expect(cliConnectionState({ installed: false, signedIn: undefined })).toBe("not_installed");
    expect(cliConnectionState({ installed: false, signedIn: true })).toBe("not_installed");
    expect(cliConnectionState({ installed: true, signedIn: true })).toBe("ready");
    expect(cliConnectionState({ installed: true, signedIn: false })).toBe("needs_login");
    expect(cliConnectionState({ installed: true, signedIn: undefined })).toBe("unverified");
  });
});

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
          version: name === "opencode" ? "1.2.3" : null,
          install_command: `install ${name}`,
          kind: "cli",
          custom: false,
        })),
        { name: "my-custom", display_name: "My Custom", installed: true, install_command: null, kind: "cli", custom: true },
        { name: "shell", display_name: "Plain Terminal", installed: true, install_command: null, kind: "shell" },
      ],
      [
        { id: "devin", label: "Devin", agent: "devin", cli_installed: true, signed_in: true, family: "devin" },
        { id: "glm", label: "GLM Coding Plan", agent: "glm", cli_installed: true, signed_in: false, family: "glm" },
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
    expect(devin?.signedIn).toBe(true);
    expect(devin?.installCommand).toBe("install devin");

    const glm = merged.find((c) => c.agent === "glm");
    expect(glm?.installed).toBe(true);
    expect(glm?.signedIn).toBe(false);

    const opencode = merged.find((c) => c.agent === "opencode");
    expect(opencode?.version).toBe("1.2.3");

    const custom = merged.find((c) => c.agent === "my-custom");
    expect(custom?.custom).toBe(true);
  });
});
