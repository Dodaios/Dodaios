import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PluginsDialog } from "@/views/PluginsDialog";
import { AccountsSetupView } from "./AccountsSetupView";

const APPROVED = [
  "demovedu1345@gmail.com",
  "krishnarawal156@gmail.com",
  "rawal.mahesh3@gmail.com",
  "abhayrawal88033@gmail.com",
  "visuals.marketings@gmail.com",
];

function makeAccount(email: string, index: number) {
  return {
    id: email.replace(/[^a-z0-9]+/g, "-"),
    email,
    display_name: `Account ${index + 1}`,
    selected: index === 0,
    chrome_profile_dir: index === 0 ? "Profile 1" : null,
    chrome_profile_name: index === 0 ? "Demo" : null,
    character_id: null,
    agent_account_ids: {},
    selected_services: ["gmail", "google_drive"],
    custom_services: [],
    services: {
      gmail: {
        service_id: "gmail",
        label: "Gmail",
        status_label: index === 0 ? "Verified" : "Not connected",
        connection_method: "oauth_pkce_loopback",
        status: index === 0 ? "verified" : "not_connected",
        verified_email: index === 0 ? email : null,
        expected_email: email,
        identity_mismatch: false,
        supported: true,
      },
      google_drive: {
        service_id: "google_drive",
        label: "Drive",
        status_label: index === 1 ? "Failed" : "Not connected",
        connection_method: "oauth_pkce_loopback",
        status: index === 1 ? "failed" : "not_connected",
        verified_email: index === 1 ? "demovedu1345@gmail.com" : null,
        expected_email: email,
        identity_mismatch: index === 1,
        mismatch_message: index === 1 ? "Signed in as demovedu1345@gmail.com, expected krishnarawal156@gmail.com." : null,
        supported: true,
      },
    },
  };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("AccountsSetupView and 5-Account Setup Wizard", () => {
  it("renders all 5 approved accounts, mismatch alerts, and opens the Setup Wizard", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.startsWith("/api/accounts/chrome-profiles")) {
          return new Response(
            JSON.stringify({
              available: true,
              metadata_only: true,
              last_used: "Profile 1",
              profiles: [
                {
                  directory: "Profile 1",
                  name: "Demo",
                  gaia_name: "Demo",
                  email: "demovedu1345@gmail.com",
                  active_time: 100,
                  hosted_domain: "",
                  is_managed: false,
                  avatar_icon: "",
                  matched_account_email: "demovedu1345@gmail.com",
                },
              ],
            }),
          );
        }
        if (url.startsWith("/api/society/agents")) {
          return new Response(JSON.stringify({ agents: [{ agent_id: "jarvis", name: "Dodaios" }] }));
        }
        return new Response(
          JSON.stringify({
            accounts: APPROVED.map(makeAccount),
            summary: {
              total_approved: 5,
              selected_count: 1,
              status_counts: { verified: 1, not_connected: 8, failed: 1 },
              mismatches: [],
              service_catalog: [],
            },
            approved_emails: APPROVED,
            service_catalog: [
              {
                id: "gmail",
                label: "Gmail",
                connection_method: "oauth_pkce_loopback",
                connection_summary: "Google OAuth PKCE",
                supports_identity_check: true,
                supported: true,
              },
              {
                id: "google_drive",
                label: "Drive",
                connection_method: "oauth_pkce_loopback",
                connection_summary: "Google Drive OAuth PKCE",
                supports_identity_check: true,
                supported: true,
              },
            ],
            statuses: ["not_connected", "waiting_for_sign_in", "connected_awaiting_verification", "verified", "expired", "failed", "unsupported"],
          }),
        );
      }),
    );

    render(<AccountsSetupView />);
    for (const email of APPROVED) {
      await screen.findByRole("heading", { name: email });
    }
    expect(screen.getByTestId("accounts-mismatch-banner").textContent).toContain(
      "Signed in as demovedu1345@gmail.com",
    );
    expect(screen.getAllByText(/Signed in as demovedu1345@gmail.com/).length).toBeGreaterThanOrEqual(2);

    fireEvent.click(screen.getByTestId("launch-accounts-wizard"));
    await screen.findByTestId("accounts-setup-wizard");
    expect(screen.getByText(/Discovered Chrome Profiles/i)).toBeDefined();

    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findByText(/Choose which of the 5 approved accounts/i);

    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findByText(/Review each selected account/i);

    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(screen.getByText(/Guided Sequential Sign-In/i)).toBeDefined());
  });

  it("shows a clear error banner when /api/accounts returns 503", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/accounts") {
          return new Response(JSON.stringify({ detail: "Registry offline" }), { status: 503 });
        }
        return new Response(JSON.stringify({ available: false, metadata_only: true, profiles: [] }));
      }),
    );

    render(<AccountsSetupView />);
    const banner = await screen.findByTestId("accounts-error-banner");
    expect(banner.textContent).toContain("Registry offline");
    expect(banner.textContent).toContain("503");
  });

  it("displays device codes on sequential sign-in and lets Agent bindings update without unhandled rejections", async () => {
    let driveWaiting = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/accounts/chrome-profiles")) {
        return new Response(JSON.stringify({ available: false, metadata_only: true, profiles: [] }));
      }
      if (url.startsWith("/api/society/agents")) {
        return new Response(JSON.stringify({ agents: [{ agent_id: "jarvis", name: "Dodaios" }] }));
      }
      if (url === "/api/accounts/agents/jarvis/context") {
        return new Response(JSON.stringify({ agent_id: "jarvis", account_id: null, account_email: null, chrome_profile_dir: null, agent_account_ids: {} }));
      }
      if (url === "/api/accounts/agents/jarvis/binding") {
        return new Response(JSON.stringify({ ok: true, binding: { agent_id: "jarvis", account_id: "demovedu1345-gmail-com", account_email: APPROVED[0] } }));
      }
      if (url === "/api/settings/open-external") {
        return new Response(JSON.stringify({ opened: true }));
      }
      if (url.includes("/connect/start")) {
        driveWaiting = true;
        return new Response(
          JSON.stringify({
            ok: true,
            kind: "device_code",
            user_code: "ABCD-1234",
            open_url: "https://example.com/device",
            state: {
              ...makeAccount(APPROVED[0], 0).services.google_drive,
              status: "waiting_for_sign_in",
              status_label: "Waiting for sign-in",
            },
          }),
        );
      }
      const accountsPayload = APPROVED.map(makeAccount);
      if (driveWaiting) {
        accountsPayload[0].services.google_drive = {
          ...accountsPayload[0].services.google_drive,
          status: "waiting_for_sign_in",
          status_label: "Waiting for sign-in",
        };
      }
      return new Response(
        JSON.stringify({
          accounts: accountsPayload,
          summary: {
            total_approved: 5,
            selected_count: 1,
            status_counts: { verified: 1, not_connected: 8, failed: 1 },
            mismatches: [],
            service_catalog: [],
          },
          approved_emails: APPROVED,
          service_catalog: [
            { id: "gmail", label: "Gmail", connection_method: "oauth_pkce_loopback", connection_summary: "Google OAuth", supports_identity_check: true, supported: true },
            { id: "google_drive", label: "Drive", connection_method: "oauth_pkce_loopback", connection_summary: "Google Drive", supports_identity_check: true, supported: true },
          ],
          statuses: ["not_connected", "waiting_for_sign_in", "connected_awaiting_verification", "verified", "expired", "failed", "unsupported"],
        }),
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<AccountsSetupView />);
    await screen.findByTestId("accounts-mismatch-banner");

    const agentSelect = await screen.findByLabelText("Agent binding Dodaios");
    fireEvent.click(agentSelect);
    fireEvent.click(await screen.findByRole("option", { name: "demovedu1345@gmail.com" }));
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([u]) => String(u) === "/api/accounts/agents/jarvis/binding")).toBe(true);
    });

    fireEvent.click(screen.getByTestId("launch-accounts-wizard"));
    await screen.findByTestId("accounts-setup-wizard");
    fireEvent.click(screen.getByRole("button", { name: "3. Connection Summary" }));
    fireEvent.click(screen.getByRole("button", { name: "4. Sequential Sign-In" }));
    await screen.findByTestId("wizard-mismatch-banner");
    fireEvent.click(screen.getByTestId("wizard-connect-next"));
    await waitFor(() => {
      expect(screen.getByTestId("wizard-device-code-demovedu1345-gmail-com:google_drive").textContent).toContain("ABCD-1234");
    });
  });

  it("opens Accounts & Setup and Workflows inside PluginsDialog and keeps PluginsDialog open while interacting with the wizard", async () => {
    const onClose = vi.fn();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.startsWith("/api/marketplace/plugins")) {
          return new Response(JSON.stringify({ version: 1, schema_version: "test", total: 0, connected: 0, category_order: [], plugins: [] }));
        }
        if (url.startsWith("/api/workflows")) {
          return new Response(JSON.stringify({ workflows: [], summary: { total: 0, enabled: 0, cron_enabled: 0 }, recent_runs: [] }));
        }
        if (url.startsWith("/api/accounts/chrome-profiles")) {
          return new Response(JSON.stringify({ available: false, metadata_only: true, profiles: [] }));
        }
        if (url.startsWith("/api/society/agents")) {
          return new Response(JSON.stringify({ agents: [] }));
        }
        return new Response(
          JSON.stringify({
            accounts: APPROVED.map(makeAccount),
            summary: { total_approved: 5, selected_count: 1, status_counts: { verified: 1, not_connected: 8, failed: 1 }, mismatches: [], service_catalog: [] },
            approved_emails: APPROVED,
            service_catalog: [],
            statuses: [],
          }),
        );
      }),
    );

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <PluginsDialog onClose={onClose} />
      </QueryClientProvider>,
    );

    fireEvent.click(screen.getByTestId("extensions-open-workflows"));
    await screen.findByTestId("workflows-view");

    fireEvent.click(screen.getByTestId("extensions-open-accounts"));
    await screen.findByTestId("accounts-setup-view");

    fireEvent.click(screen.getByTestId("launch-accounts-wizard"));
    const wizard = await screen.findByTestId("accounts-setup-wizard");
    fireEvent.pointerDown(wizard);
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByTestId("accounts-setup-wizard")).toBeNull());
    expect(onClose).not.toHaveBeenCalled();
  });
});
