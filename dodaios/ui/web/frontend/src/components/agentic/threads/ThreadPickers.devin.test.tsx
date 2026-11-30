import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ComposerDraft, ProviderOption } from "@/store/agentChat";
import { AccessPicker, AgentModelPicker, DevinInstallOffer, canSubmitToProvider, modelsOf } from "./ThreadPickers";

vi.mock("@/i18n", () => ({ useT: () => (key: string) => key }));
vi.mock("@/components/agentic/AgentInstallDialog", () => ({
  AgentInstallDialog: ({ onClose }: { onClose: (installed: boolean) => void }) =>
    <button type="button" data-testid="fake-install" onClick={() => onClose(true)}>finish</button>,
}));

afterEach(cleanup);

const row = (id: string, installed: boolean) =>
  ({ id, agent: "devin", cli_installed: installed } as ProviderOption);

describe("DevinInstallOffer", () => {
  it("lets an existing signed-out Devin thread reach its sign-in gate", () => {
    const signedOut = { ...row("devin", true), connected: false };
    expect(canSubmitToProvider(signedOut)).toBe(true);
    expect(canSubmitToProvider({ ...signedOut, id: "devin-cloud" })).toBe(true);
    expect(canSubmitToProvider({ ...signedOut, cli_installed: false })).toBe(false);
    expect(canSubmitToProvider(null)).toBe(false);
  });
  it("offers one installer when both picker rows lack their shared CLI", async () => {
    const onInstalled = vi.fn();
    render(<DevinInstallOffer providers={[row("devin", false), row("devin-cloud", false)]} onInstalled={onInstalled} />);
    fireEvent.click(screen.getByTestId("devin-install-offer"));
    fireEvent.click(await screen.findByTestId("fake-install"));
    expect(onInstalled).toHaveBeenCalledOnce();
  });

  it("does not offer an installer when the CLI is present", () => {
    const { container } = render(<DevinInstallOffer providers={[row("devin", true)]} onInstalled={vi.fn()} />);
    expect(container.innerHTML).toBe("");
  });

  it("names the shared account on both provider choices", () => {
    const providers = [row("devin", true), row("devin-cloud", true)].map((provider) => ({
      ...provider, label: provider.id, runner: "devin-cli", family: "devin", account_label: "Ada",
      connected: true, models_source: "curated", curated_models: [], permission_modes: [], keyless: true,
    })) as ProviderOption[];
    const draft = { provider: "devin", model: "", permissionMode: "ask" } as ComposerDraft;
    render(<AgentModelPicker providers={providers} liveModels={{}} draft={draft} lockedProvider={null} onPick={vi.fn()} />);
    fireEvent.click(screen.getByTestId("thread-model-picker"));
    expect(screen.getByText(/Ada/)).toBeTruthy();
    fireEvent.click(screen.getByTestId("composer-model-rail-devin-cloud"));
    expect(screen.getByText(/Ada/)).toBeTruthy();
  });
});

describe("Devin choices", () => {
  it("shows the offered modes with their explanations", () => {
    const provider = { ...row("devin", true), permission_modes: [
      { id: "ask", label: "Ask", description: "Ask before acting." },
      { id: "smart", label: "Smart", description: "Choose actions automatically." },
    ] } as ProviderOption;
    render(<AccessPicker provider={provider} draft={{ permissionMode: "ask" } as ComposerDraft} onPick={vi.fn()} />);
    fireEvent.click(screen.getByTestId("thread-access-picker"));
    expect(screen.getByText("Ask before acting.")).toBeTruthy();
    expect(screen.getByText("Choose actions automatically.")).toBeTruthy();
  });

  it("uses the live account model list", () => {
    const provider = { ...row("devin", true), models_source: "live", curated_models: [{ id: "old", label: "Old" }] } as ProviderOption;
    expect(modelsOf(provider, { devin: [{ id: "current", label: "Current" }] }).map((model) => model.id)).toEqual(["current"]);
  });
});
