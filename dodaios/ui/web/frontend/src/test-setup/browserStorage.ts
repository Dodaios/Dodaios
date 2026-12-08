/// <reference types="vitest/jsdom" />

import { afterAll } from "vitest";

if (typeof jsdom !== "undefined") {
  for (const key of ["localStorage", "sessionStorage"] as const) {
    // Vitest can leave Node's Web Storage globals in place when they already exist.
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, {
      configurable: true,
      writable: true,
      value: jsdom.window[key],
    });
    afterAll(() => {
      if (original) Object.defineProperty(globalThis, key, original);
      else Reflect.deleteProperty(globalThis, key);
    });
  }

  afterAll(async () => {
    if (typeof document !== "undefined" && document.hasFocus()) {
      const active = document.activeElement as HTMLElement | null;
      if (active && active !== document.body && typeof active.blur === "function") active.blur();
      if (document.hasFocus() && document.body) {
        const sentinel = document.createElement("button");
        document.body.appendChild(sentinel);
        sentinel.focus();
        sentinel.blur();
        sentinel.remove();
      }
    }
    const [{ resetBootStaggerForTests }, { resetCapabilitiesForTests }, { resetAgentChatPeersForTests }] = await Promise.all([
      import("@/lib/bootStagger"),
      import("@/hooks/useCapabilities"),
      import("@/store/agentChatPeers"),
    ]);
    resetBootStaggerForTests?.();
    resetCapabilitiesForTests?.();
    resetAgentChatPeersForTests?.();
  });
}
