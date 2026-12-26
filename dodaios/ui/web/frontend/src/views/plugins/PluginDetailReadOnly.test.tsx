import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PluginDetail } from "@/views/plugins/PluginDetail";
import type { Plugin } from "@/views/plugins/pluginTypes";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function makePlugin(overrides: Partial<Plugin> = {}): Plugin {
  return {
    id: "gmail",
    name: "Gmail",
    description: "Read, send, organize and delete mail in your inbox",
    category: "Calendar & Mail",
    logoSlug: "gmail",
    authMode: "oauth_pkce_loopback",
    authConfig: { mode: "oauth_pkce_loopback", callback_port: 3121, callback_path: "" },
    status: "not_connected",
    longevity: "provider_limited",
    oauthClientFamily: "google",
    oauthClientConfigured: true,
    browserReady: true,
    fromMarketplace: false,
    selfUploaded: false,
    readOnlySupported: true,
    readOnly: false,
    grantReadOnly: null,
    ...overrides,
  };
}

function renderDetail(plugin: Plugin, onToggleReadOnly = vi.fn()) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <PluginDetail
        plugin={plugin}
        onBack={vi.fn()}
        onConnect={vi.fn()}
        onDisconnect={vi.fn()}
        onToggleReadOnly={onToggleReadOnly}
      />
    </QueryClientProvider>,
  );
  return { onToggleReadOnly };
}

describe("PluginDetail read-only access switch", () => {
  it("renders the switch for supported Google plugins and calls onToggleReadOnly", () => {
    const plugin = makePlugin();
    const { onToggleReadOnly } = renderDetail(plugin);
    const toggle = screen.getByTestId("plugin-read-only-switch");
    fireEvent.click(toggle);
    expect(onToggleReadOnly).toHaveBeenCalledWith(plugin, true);
  });

  it("hides the switch for plugins without read-only support", () => {
    renderDetail(makePlugin({ id: "slack", name: "Slack", readOnlySupported: false }));
    expect(screen.queryByTestId("plugin-read-only-row")).toBeNull();
  });

  it("warns to reconnect when enabled on an existing write grant", () => {
    renderDetail(
      makePlugin({
        status: "connected",
        readOnly: true,
        grantReadOnly: false,
      }),
    );
    expect(screen.getByTestId("plugin-read-only-reconnect-hint").textContent).toContain(
      "Write actions are blocked now",
    );
  });

  it("warns to reconnect when disabled on an existing read-only grant", () => {
    renderDetail(
      makePlugin({
        status: "connected",
        readOnly: false,
        grantReadOnly: true,
      }),
    );
    expect(screen.getByTestId("plugin-read-only-reconnect-hint").textContent).toContain(
      "read-only",
    );
  });
});
