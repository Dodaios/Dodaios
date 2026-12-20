import { afterEach, describe, expect, it, vi } from "vitest";
import { readAloudPhase, speakableText, speechStretches, stopReadAloud, toggleReadAloud } from "./readAloud";

describe("speakableText", () => {
  it("leaves out code blocks, tables and link addresses", () => {
    const text = [
      "## Done",
      "",
      "I changed **two** files, see [the diff](https://example.com/diff).",
      "",
      "```ts",
      "const x = 1;",
      "```",
      "",
      "| file | lines |",
      "|------|-------|",
      "| a.ts | 3 |",
      "",
      "- `readAloud.ts` is new",
      "- Tests pass",
    ].join("\n");
    const spoken = speakableText(text);
    expect(spoken).toContain("Done.");
    expect(spoken).toContain("I changed two files, see the diff.");
    expect(spoken).toContain("readAloud.ts is new.");
    expect(spoken).toContain("Tests pass.");
    expect(spoken).not.toMatch(/const x|example\.com|a\.ts \||\*\*|```|`/);
  });

  it("reads inline HTML by its words and skips autolinks", () => {
    expect(speakableText("Press <kbd>Ctrl</kbd> &amp; see <https://example.com> now.")).toBe("Press Ctrl & see now.");
    expect(speakableText("<script>alert(1)</script>Safe.")).toBe("Safe.");
  });

  it("keeps snake_case words and plain sentences as they are", () => {
    expect(speakableText("Rename file_name_here now.")).toBe("Rename file_name_here now.");
  });

  it("drops inline reasoning blocks without swallowing literal code mentions", () => {
    expect(speakableText("<think>Let me check the files first.</think>Only the final answer.")).toBe("Only the final answer.");
    expect(speakableText("<thinking>\nStep 1: inspect.\n```ts\nconst x = 1;\n```\nStep 2: verify.\n</thinking>\n\nFinal result.")).toBe("Final result.");
    expect(speakableText("<thought>Plan A</thought><reasoning>Check B</reasoning><antThinking>Check C</antThinking>Visible output.")).toBe("Visible output.");
    expect(speakableText("<think>Truncated mid-thought without a closing tag")).toBe("");
    expect(speakableText("Prompt-prefilled reasoning before closer.\n</think>\n\nOnly the answer.")).toBe("Only the answer.");
    expect(speakableText("We now strip `<think>` and `</think>` tags before speech.")).toBe("We now strip <think> and </think> tags before speech.");
  });
});

describe("speechStretches", () => {
  it("starts with a short stretch and cuts only at sentence ends", () => {
    const sentence = "This is a sentence of about forty chars. ";
    const stretches = speechStretches(sentence.repeat(40));
    expect(stretches[0].length).toBeLessThanOrEqual(220);
    expect(stretches.slice(1).every((part) => part.length <= 900)).toBe(true);
    expect(stretches.every((part) => part.endsWith("."))).toBe(true);
    expect(stretches.join(" ")).toBe(sentence.repeat(40).trim());
  });

  it("cuts a run-on sentence at a space", () => {
    const stretches = speechStretches("word ".repeat(200));
    expect(stretches.every((part) => part.length <= 900 && !part.startsWith(" "))).toBe(true);
    expect(stretches.join(" ").split(" ").length).toBe(200);
  });

  it("gives nothing for empty text", () => {
    expect(speechStretches("  ")).toEqual([]);
  });
});

describe("pause and resume playback", () => {
  interface ControlledAudio {
    url: string;
    playCalls: number;
    pauseCalls: number;
    ended: boolean;
    onended: (() => void) | null;
    onerror: (() => void) | null;
    finish: () => void;
    rejectPlay?: (err: Error) => void;
  }

  let origAudio: typeof Audio;
  let origCreate: typeof URL.createObjectURL;
  let origRevoke: typeof URL.revokeObjectURL;
  let audios: ControlledAudio[];
  let revoked: string[];
  let fetchSpy: ReturnType<typeof vi.spyOn>;

  function installAudioHarness(fetchImpl?: (text: string, index: number) => Promise<Response>) {
    audios = [];
    revoked = [];
    let urlCounter = 0;
    let fetchCounter = 0;
    origCreate = URL.createObjectURL;
    origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => `blob:stretch-${++urlCounter}`);
    URL.revokeObjectURL = vi.fn((u: string) => { revoked.push(u); });
    origAudio = globalThis.Audio;
    globalThis.Audio = class MockAudio {
      url: string;
      playCalls = 0;
      pauseCalls = 0;
      ended = false;
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      rejectPlay?: (err: Error) => void;
      constructor(url: string) {
        this.url = url;
        audios.push(this);
      }
      play() {
        this.playCalls += 1;
        return new Promise<void>((resolve, reject) => {
          this.rejectPlay = reject;
          queueMicrotask(resolve);
        });
      }
      pause() {
        this.pauseCalls += 1;
      }
      finish() {
        this.ended = true;
        this.onended?.();
      }
    } as unknown as typeof Audio;
    fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as { text?: string };
      const idx = fetchCounter++;
      if (fetchImpl) return fetchImpl(body.text ?? "", idx);
      return new Response(new Blob(["wav"], { type: "audio/wav" }), { status: 200 });
    });
  }

  const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

  afterEach(() => {
    stopReadAloud();
    fetchSpy?.mockRestore();
    if (origAudio) globalThis.Audio = origAudio;
    if (origCreate) URL.createObjectURL = origCreate;
    if (origRevoke) URL.revokeObjectURL = origRevoke;
  });

  it("pauses and resumes the exact same Audio instance across multiple stretches without restarting", async () => {
    const sent: string[] = [];
    installAudioHarness(async (text) => {
      sent.push(text);
      return new Response(new Blob(["wav"], { type: "audio/wav" }), { status: 200 });
    });
    // Two stretches (> FIRST_STRETCH = 220 chars).
    const longText = "First sentence with enough words to fill stretch one completely. ".repeat(5)
      + "Second stretch continues from here.";

    const run = toggleReadAloud("turn-1", longText);
    await flush();
    expect(readAloudPhase("turn-1")).toBe("playing");
    expect(audios).toHaveLength(1);
    expect(audios[0].playCalls).toBe(1);
    expect(sent).toHaveLength(2); // stretch 0 playing + stretch 1 prefetched

    // Pause mid-stretch 0: same Audio element pauses, nothing restarts or revokes.
    await toggleReadAloud("turn-1", longText);
    expect(readAloudPhase("turn-1")).toBe("paused");
    expect(audios[0].pauseCalls).toBe(1);
    expect(revoked).toEqual([]);

    // Resume: calls play() on the SAME Audio element, does NOT re-fetch stretch 0.
    await toggleReadAloud("turn-1", longText);
    expect(readAloudPhase("turn-1")).toBe("playing");
    expect(audios).toHaveLength(1);
    expect(audios[0].playCalls).toBe(2);
    expect(sent).toHaveLength(2);

    // Pause and resume a second time on stretch 0.
    await toggleReadAloud("turn-1", longText);
    expect(readAloudPhase("turn-1")).toBe("paused");
    await toggleReadAloud("turn-1", longText);
    expect(readAloudPhase("turn-1")).toBe("playing");
    expect(audios[0].playCalls).toBe(3);

    // Finish stretch 0 -> automatically advances to stretch 1.
    audios[0].finish();
    await flush();
    expect(audios).toHaveLength(2);
    expect(readAloudPhase("turn-1")).toBe("playing");

    // Pause and resume mid-stretch 1.
    await toggleReadAloud("turn-1", longText);
    expect(readAloudPhase("turn-1")).toBe("paused");
    expect(audios[1].pauseCalls).toBe(1);
    await toggleReadAloud("turn-1", longText);
    expect(readAloudPhase("turn-1")).toBe("playing");
    expect(audios[1].playCalls).toBe(2);

    // Finish stretch 1 -> returns to idle and revokes all URLs.
    audios[1].finish();
    await run;
    expect(readAloudPhase("turn-1")).toBeNull();
    expect(revoked).toEqual(["blob:stretch-1", "blob:stretch-2"]);
  });

  it("holds between stretches when paused while the next stretch is still fetching", async () => {
    let resolveSecond!: (res: Response) => void;
    installAudioHarness((_text, index) => {
      if (index === 0) return Promise.resolve(new Response(new Blob(["wav"]), { status: 200 }));
      return new Promise<Response>((resolve) => { resolveSecond = resolve; });
    });
    const longText = "Sentence one filling the first stretch nicely. ".repeat(6) + "Tail sentence.";

    const run = toggleReadAloud("turn-gap", longText);
    await flush();
    expect(audios).toHaveLength(1);
    // Stretch 0 finishes while stretch 1 is still synthesizing.
    audios[0].finish();
    await flush();
    // User pauses while stretch 1 is in flight.
    await toggleReadAloud("turn-gap", longText);
    expect(readAloudPhase("turn-gap")).toBe("paused");

    // Stretch 1 arrives while paused -> must NOT start playing yet.
    resolveSecond(new Response(new Blob(["wav"]), { status: 200 }));
    await flush();
    expect(audios).toHaveLength(1);
    expect(readAloudPhase("turn-gap")).toBe("paused");

    // Resume -> immediately begins stretch 1 (not stretch 0).
    await toggleReadAloud("turn-gap", longText);
    await flush();
    expect(readAloudPhase("turn-gap")).toBe("playing");
    expect(audios).toHaveLength(2);
    audios[1].finish();
    await run;
    expect(readAloudPhase("turn-gap")).toBeNull();
  });

  it("stops a paused answer and revokes its audio when starting a different answer", async () => {
    installAudioHarness();
    const first = toggleReadAloud("turn-a", "Answer A.");
    await flush();
    await toggleReadAloud("turn-a", "Answer A.");
    expect(readAloudPhase("turn-a")).toBe("paused");

    const second = toggleReadAloud("turn-b", "Answer B.");
    await flush();
    await first;
    expect(readAloudPhase("turn-a")).toBeNull();
    expect(readAloudPhase("turn-b")).toBe("playing");
    expect(revoked).toContain("blob:stretch-1");

    audios[1].finish();
    await second;
    expect(readAloudPhase("turn-b")).toBeNull();
  });

  it("releases a failed clip, cancels prefetch and plays again from the start", async () => {
    installAudioHarness();
    const longText = "There is another sentence. ".repeat(20);
    const first = toggleReadAloud("retry", longText);
    await flush();
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    audios[0].onerror?.();
    await first;
    expect(readAloudPhase("retry")).toBe("error");
    expect(fetchSpy.mock.calls[1][1]?.signal?.aborted).toBe(true);
    expect(revoked).toEqual(["blob:stretch-1"]);

    const replay = toggleReadAloud("retry", longText);
    await flush();
    expect(fetchSpy.mock.calls[2][1]?.body).toBe(fetchSpy.mock.calls[0][1]?.body);
    expect(readAloudPhase("retry")).toBe("playing");
    stopReadAloud();
    await replay;
    expect(audios[1].pauseCalls).toBe(1);
    expect(revoked).toEqual(["blob:stretch-1", "blob:stretch-2"]);
  });

  it("cancels cleanly when clicked while the initial stretch is still loading", async () => {
    let resolveFirst!: (res: Response) => void;
    installAudioHarness(() => new Promise<Response>((resolve) => { resolveFirst = resolve; }));
    const run = toggleReadAloud("turn-load", "Loading answer.");
    await flush();
    expect(readAloudPhase("turn-load")).toBe("loading");

    await toggleReadAloud("turn-load", "Loading answer.");
    expect(readAloudPhase("turn-load")).toBeNull();
    resolveFirst(new Response(new Blob(["wav"]), { status: 200 }));
    await run;
    expect(audios).toHaveLength(0);
  });
});
