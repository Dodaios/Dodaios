/**
 * Report the active Agentic-IDE view (chat or grid) to the backend so Dodaios
 * spawns new coding agents into the view the user is currently working in.
 */
export async function reportIdeView(view: "chat" | "grid"): Promise<void> {
  const res = await fetch("/api/agentic-ide/ide-view", {
    method: "PUT",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ view }),
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
}
