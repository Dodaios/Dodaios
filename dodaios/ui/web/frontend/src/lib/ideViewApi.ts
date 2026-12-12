/**
 * Report the active Agentic-IDE view (chat or grid) to the backend so Dodaios
 * spawns new coding agents into the view the user is currently working in (or
 * used last).
 */
export async function reportIdeView(view: "chat" | "grid", onScreen?: boolean): Promise<void> {
  const payload: { view: "chat" | "grid"; on_screen?: boolean } = { view };
  if (typeof onScreen === "boolean") payload.on_screen = onScreen;
  const res = await fetch("/api/agentic-ide/ide-view", {
    method: "PUT",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
}
