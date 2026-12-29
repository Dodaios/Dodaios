import { describe, expect, it } from "vitest";

import {
  isPluginOwnedSkill,
  marketplacePluginId,
  pluginFamily,
} from "./pluginFamilies";

describe("marketplacePluginId", () => {
  it("maps the connector, its MCP tools and its bundled skill to one family", () => {
    expect(marketplacePluginId("plugin:gitlab")).toBe("gitlab");
    expect(marketplacePluginId("gitlab")).toBe("gitlab");
    expect(marketplacePluginId("plugin-gitlab")).toBe("gitlab");
    expect(marketplacePluginId("skill:plugin-gitlab")).toBe("gitlab");
    expect(marketplacePluginId("mcp:github/create_issue")).toBe("github");
    expect(marketplacePluginId("google_cloud/play")).toBe("google_cloud");
    expect(marketplacePluginId("google-cloud")).toBe("google_cloud");
  });

  it("does not invent a connector for coding commands or lookalike names", () => {
    expect(marketplacePluginId("plugin:agentic-ide-close-agent-terminals")).toBeUndefined();
    expect(marketplacePluginId("core:search-web")).toBeUndefined();
    expect(marketplacePluginId("cli:gh")).toBeUndefined();
    expect(marketplacePluginId("nonlinear_solver")).toBeUndefined();
    expect(marketplacePluginId("daily-brief")).toBeUndefined();
    expect(marketplacePluginId("mcp:sentry/list_issues")).toBeUndefined();
  });

  it("keeps a human name and @ tag per family", () => {
    expect(pluginFamily("google_cloud")).toEqual(
      expect.objectContaining({
        displayName: "Google Cloud",
        tag: "google-cloud",
      }),
    );
    expect(isPluginOwnedSkill("plugin-gitlab")).toBe(true);
    expect(isPluginOwnedSkill("daily-brief")).toBe(false);
  });
});
