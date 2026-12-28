import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import CallTranscriptWindow from "./CallTranscriptWindow";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("reads the selected call in speaker order without resuming it", async () => {
  const messages = [
    { role: "user", text: "Start the build" },
    { role: "assistant", text: "It is running", display_text: "Está em execução", display_language: "pt" },
    { role: "user", text: "Thank you" },
  ];
  const read = vi.fn(async () => new Response(JSON.stringify({ messages })));
  vi.stubGlobal("fetch", read);
  render(<QueryClientProvider client={new QueryClient()}><CallTranscriptWindow callId="call/2" /></QueryClientProvider>);
  await screen.findByText("Thank you");
  const lines = screen.getByTestId("call-transcript-window").querySelectorAll("[data-speaker]");
  expect([...lines].map((line) => line.getAttribute("data-speaker"))).toEqual(["user", "assistant", "user"]);
  const subtitle = screen.getByTestId("transcript-subtitle");
  expect(subtitle.textContent).toBe("Está em execução");
  expect(subtitle.getAttribute("lang")).toBe("pt");
  expect(read).toHaveBeenCalledWith("/api/chats/voice/call%2F2", expect.objectContaining({ signal: expect.anything() }));
});
