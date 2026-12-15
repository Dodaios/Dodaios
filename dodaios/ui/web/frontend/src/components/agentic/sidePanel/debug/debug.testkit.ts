import type { DebugSession } from "@/lib/debugApi";

/** A Python program paused on an uncaught error, as the backend describes it. */
export function pausedSession(overrides: Partial<DebugSession> = {}): DebugSession {
  return {
    id: "s1",
    workspace_id: "w",
    language: "python",
    label: "blog.py",
    args: [],
    module: false,
    status: "paused",
    runtime: "Python 3.12.0",
    exit_code: null,
    stopped: false,
    error: "",
    started_at: 1,
    pause: {
      seq: 1,
      reason: "exception",
      thread: "MainThread",
      exception: { type: "AttributeError", message: "'NoneType' object has no attribute 'lower'" },
      more_frames: 0,
      frames: [
        {
          id: 0,
          name: "matches",
          path: "blog.py",
          line: 12,
          scopes: [
            {
              name: "local",
              more: 0,
              variables: [
                { name: "post", type: "Post", value: "<Post object>", kind: "data", ref: 1 },
                { name: "query", type: "str", value: "'Japan'", kind: "data", ref: 0 },
                { name: "helper", type: "function", value: "<function helper>", kind: "function", ref: 0 },
              ],
            },
          ],
        },
        { id: 1, name: "<module>", path: "blog.py", line: 21, scopes: [{ name: "module", more: 0, variables: [] }] },
      ],
    },
    breakpoints: [{ path: "blog.py", line: 11, condition: "", verified: true, message: "" }],
    output: [
      { stream: "stdout", text: "args []" },
      { stream: "stderr", text: "AttributeError: 'NoneType' object has no attribute 'lower'" },
    ],
    output_dropped: 0,
    ...overrides,
  };
}

/** Answer `fetch` from a table of "METHOD path" (query left out) to JSON bodies; record the calls. */
export function fakeDebugBackend(routes: Record<string, unknown>) {
  const calls: { key: string; body: unknown }[] = [];
  const fetcher = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input.toString();
    const key = `${init?.method ?? "GET"} ${url.split("?")[0]}`;
    calls.push({ key, body: typeof init?.body === "string" ? JSON.parse(init.body) : undefined });
    if (!(key in routes)) {
      return new Response(JSON.stringify({ detail: { message: `no route ${key}`, code: "missing" } }), { status: 404 });
    }
    return new Response(JSON.stringify(routes[key]), { status: 200 });
  };
  return { calls, fetcher: fetcher as typeof fetch };
}
