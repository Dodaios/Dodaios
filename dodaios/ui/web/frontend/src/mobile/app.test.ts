import { describe, expect, it, vi } from "vitest";
import type { MobileApi } from "./api";
import { PhoneApp } from "./app";

describe("PhoneApp", () => {
  it("cancels this browser's pushes when it unpairs, also when the computer is away", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const unsubscribe = vi.fn().mockResolvedValue(true);
    const registration = {
      pushManager: { getSubscription: async () => ({ unsubscribe }) },
    } as unknown as ServiceWorkerRegistration;
    const api = {
      token: null,
      unpair: vi.fn().mockRejectedValue(new TypeError("offline")),
    } as unknown as MobileApi;
    const app = new PhoneApp({ root: document.createElement("div"), api, registration });

    await (app as unknown as { unpair(): Promise<void> }).unpair();

    expect(unsubscribe).toHaveBeenCalledOnce();
    expect(api.unpair).toHaveBeenCalledOnce();
  });
});
