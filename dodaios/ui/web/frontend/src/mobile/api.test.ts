import { describe, expect, it, vi } from "vitest";

import { ApiError, MobileApi, TOKEN_KEY, Unpaired, pairingCodeFromHash, type Storage } from "./api";

function storage(): Storage {
  const map = new Map<string, string>();
  return {
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => void map.set(k, v),
    removeItem: (k) => void map.delete(k),
  };
}

function reply(status: number, body: unknown): Response {
  return { status, ok: status < 300, json: async () => body } as Response;
}

describe("MobileApi", () => {
  it("reads the pairing code from the fragment only", () => {
    expect(pairingCodeFromHash("#pair=abcde23456")).toBe("ABCDE23456");
    expect(pairingCodeFromHash("#x=1&pair=ZZ")).toBe("ZZ");
    expect(pairingCodeFromHash("")).toBe("");
    expect(pairingCodeFromHash("?pair=NO")).toBe("");
  });

  it("throws Unpaired when the server answers 401 without an HttpOnly cookie", async () => {
    const fetchMock = vi.fn().mockResolvedValue(reply(401, { detail: "This phone is not paired." }));
    const api = new MobileApi(storage(), fetchMock as unknown as typeof fetch);
    await expect(api.me()).rejects.toBeInstanceOf(Unpaired);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/mobile/app/me",
      expect.objectContaining({ credentials: "same-origin" }),
    );
  });

  it("pairs via HttpOnly cookie without persisting any token in localStorage", async () => {
    const store = storage();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      expect(init?.credentials).toBe("same-origin");
      if (url === "/api/mobile/pair/redeem") {
        expect(init?.method).toBe("POST");
        expect(JSON.parse(String(init?.body))).toEqual({ code: "ABCDE23456", name: "iPhone" });
        return reply(200, { paired: true, assistant_name: "Nova", device: {} });
      }
      expect(new Headers(init?.headers).get("authorization")).toBeNull();
      return reply(200, { assistant_name: "Nova", push_key: "k", push_subscribed: false, device: {} });
    });
    const api = new MobileApi(store, fetchMock as unknown as typeof fetch);
    expect((await api.pair("ABCDE23456", "iPhone")).assistant_name).toBe("Nova");
    expect(store.getItem(TOKEN_KEY)).toBeNull();
    expect((await api.me()).assistant_name).toBe("Nova");
  });

  it("migrates a legacy localStorage token once on me() and immediately clears it", async () => {
    const store = storage();
    store.setItem(TOKEN_KEY, "mdt_legacy");
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      expect(new Headers(init?.headers).get("authorization")).toBe("Bearer mdt_legacy");
      expect(init?.credentials).toBe("same-origin");
      return reply(200, { assistant_name: "Nova", push_key: "k", push_subscribed: false, device: {} });
    });
    const api = new MobileApi(store, fetchMock as unknown as typeof fetch);
    expect((await api.me()).assistant_name).toBe("Nova");
    expect(store.getItem(TOKEN_KEY)).toBeNull();
  });

  it("forgets any legacy token on a 401 and reports other errors with their detail", async () => {
    const store = storage();
    store.setItem(TOKEN_KEY, "mdt_old");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(409, { detail: "a turn is already running" }))
      .mockResolvedValueOnce(reply(401, { detail: "This phone is not paired." }));
    const api = new MobileApi(store, fetchMock as unknown as typeof fetch);
    await expect(api.sendMessage("x")).rejects.toMatchObject({ status: 409, message: "a turn is already running" });
    await expect(api.lead()).rejects.toBeInstanceOf(Unpaired);
    expect(store.getItem(TOKEN_KEY)).toBeNull();
  });

  it("a failed pairing keeps no token and carries the server's reason", async () => {
    const store = storage();
    const fetchMock = vi.fn().mockResolvedValue(reply(401, { detail: "This pairing code is wrong or has expired." }));
    const api = new MobileApi(store, fetchMock as unknown as typeof fetch);
    await expect(api.pair("WRONG", "Phone")).rejects.toBeInstanceOf(ApiError);
    expect(store.getItem(TOKEN_KEY)).toBeNull();
  });

  it("posts a voice note as raw PCM with its sample rate", async () => {
    const store = storage();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      expect(String(input)).toBe("/api/mobile/app/lead/voice-note?sample_rate=16000&language=de");
      expect(new Headers(init?.headers).get("content-type")).toBe("application/octet-stream");
      expect(init?.credentials).toBe("same-origin");
      expect(init?.body).toBeInstanceOf(ArrayBuffer);
      return reply(200, { text: "Hallo" });
    });
    const api = new MobileApi(store, fetchMock as unknown as typeof fetch);
    expect((await api.voiceNote(new ArrayBuffer(32), "de")).text).toBe("Hallo");
  });

  it("uploads a file in chunks, recovers from 409 expected_offset, and completes", async () => {
    const store = storage();
    const calls: string[] = [];
    const payload = new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
    const file = {
      name: "notes.bin",
      type: "application/octet-stream",
      arrayBuffer: async () => payload.buffer.slice(0),
    } as unknown as File;
    let firstChunk = true;
    const baseRecord = {
      id: "tr_1",
      filename: "notes.bin",
      mime_type: "application/octet-stream",
      total_bytes: 10,
      received_bytes: 0,
      chunk_size: 4,
      sha256: "abc",
      state: "uploading",
      created_at: 1,
      updated_at: 1,
      completed_at: null,
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url === "/api/mobile/app/transfers" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        expect(body.filename).toBe("notes.bin");
        expect(body.total_bytes).toBe(10);
        expect(body.sha256).toMatch(/^[0-9a-f]{64}$/);
        return reply(200, baseRecord);
      }
      if (url === "/api/mobile/app/transfers/tr_1/chunk?offset=0" && firstChunk) {
        firstChunk = false;
        expect(new Headers(init?.headers).get("x-upload-offset")).toBe("0");
        return reply(409, { detail: "Offset mismatch", expected_offset: 4 });
      }
      if (url === "/api/mobile/app/transfers/tr_1/chunk?offset=4") {
        return reply(200, { ...baseRecord, received_bytes: 8 });
      }
      if (url === "/api/mobile/app/transfers/tr_1/chunk?offset=8") {
        return reply(200, { ...baseRecord, received_bytes: 10 });
      }
      if (url === "/api/mobile/app/transfers/tr_1/complete") {
        return reply(200, { ...baseRecord, received_bytes: 10, state: "complete", completed_at: 2 });
      }
      throw new Error(`Unexpected call: ${url}`);
    });
    const progress: [number, number][] = [];
    const api = new MobileApi(store, fetchMock as unknown as typeof fetch);
    const done = await api.uploadFileResumable(file, {
      chunkSize: 4,
      onProgress: (sent, total) => progress.push([sent, total]),
    });
    expect(done.state).toBe("complete");
    expect(progress).toEqual([
      [8, 10],
      [10, 10],
    ]);
    expect(calls).toEqual([
      "POST /api/mobile/app/transfers",
      "PUT /api/mobile/app/transfers/tr_1/chunk?offset=0",
      "PUT /api/mobile/app/transfers/tr_1/chunk?offset=4",
      "PUT /api/mobile/app/transfers/tr_1/chunk?offset=8",
      "POST /api/mobile/app/transfers/tr_1/complete",
    ]);
  });

  it("lists and deletes transfers and reads/switches the brain", async () => {
    const store = storage();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/mobile/app/transfers" && !init?.method) {
        return reply(200, { transfers: [{ id: "tr_1", filename: "a.txt", state: "complete" }] });
      }
      if (url === "/api/mobile/app/transfers/tr_1" && init?.method === "DELETE") {
        return reply(200, { deleted: true });
      }
      if (url === "/api/mobile/app/brain" && !init?.method) {
        return reply(200, {
          available: true,
          active_provider: "openai",
          active_model: "gpt-5",
          providers: [{ id: "openai", label: "OpenAI", configured: true, active: true, model: "gpt-5", models: ["gpt-5"] }],
        });
      }
      if (url === "/api/mobile/app/brain" && init?.method === "PUT") {
        expect(JSON.parse(String(init.body))).toEqual({ provider: "anthropic", model: "claude-sonnet", persist: true });
        return reply(200, { ok: true, provider: "anthropic", model: "claude-sonnet", persisted: true, applied_live: true });
      }
      throw new Error(`Unexpected call: ${url}`);
    });
    const api = new MobileApi(store, fetchMock as unknown as typeof fetch);
    expect((await api.listTransfers()).transfers).toHaveLength(1);
    expect((await api.deleteTransfer("tr_1")).deleted).toBe(true);
    expect((await api.getBrain()).active_provider).toBe("openai");
    expect((await api.switchBrain("anthropic", "claude-sonnet", true)).applied_live).toBe(true);
  });
});
