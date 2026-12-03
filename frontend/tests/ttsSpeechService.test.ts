import { describe, it, mock } from "node:test";
import assert from "node:assert";
import { CurioSpeechService, sanitizeTextForSpeech } from "../services/speechService";

describe("CurioSpeechService & ElevenLabs TTS Client", () => {
  it("sanitizes markdown syntax cleanly for natural speech", () => {
    const raw = "## Recursion\nA **base case** stops `fn()` from calling itself.\n```python\ndef f(): pass\n```";
    const clean = sanitizeTextForSpeech(raw);
    assert.ok(clean.includes("Recursion"));
    assert.ok(clean.includes("base case"));
    assert.ok(!clean.includes("**"));
    assert.ok(!clean.includes("```"));
  });

  it("ignores duplicate speak calls for the exact same active utterance", async () => {
    let fetchCount = 0;
    const origFetch = globalThis.fetch;
    const origWindow = (globalThis as any).window;
    const origLocalStorage = (globalThis as any).localStorage;
    const origAudio = (globalThis as any).Audio;

    (globalThis as any).window = {};
    (globalThis as any).localStorage = { getItem: () => "fake_jwt_token" };
    (globalThis as any).Audio = class MockAudio {
      onplay: any;
      onended: any;
      onerror: any;
      ontimeupdate: any;
      volume = 1;
      duration = 2;
      currentTime = 0;
      pause() {}
      play() {
        this.onplay?.();
        return Promise.resolve();
      }
    };
    (globalThis as any).URL.createObjectURL = () => "blob:mock";
    (globalThis as any).URL.revokeObjectURL = () => {};
    (globalThis as any).fetch = async () => {
      fetchCount += 1;
      return new Response(new Blob(["fake-audio"], { type: "audio/mpeg" }), { status: 200 });
    };

    try {
      const svc = new CurioSpeechService();
      await svc.speak("msg-1", "What is a base case?", {
        character: "STUDENT",
        language: "en-IN",
        allowBrowserFallback: false,
      });
      // Duplicate call with identical messageId and text while playing
      await svc.speak("msg-1", "What is a base case?", {
        character: "STUDENT",
        language: "en-IN",
        allowBrowserFallback: false,
      });

      assert.strictEqual(fetchCount, 1);
      svc.stop();
    } finally {
      globalThis.fetch = origFetch;
      (globalThis as any).window = origWindow;
      (globalThis as any).localStorage = origLocalStorage;
      (globalThis as any).Audio = origAudio;
    }
  });

  it("propagates loading state and triggers onStart only when playback begins", async () => {
    const events: string[] = [];
    const origFetch = globalThis.fetch;
    const origWindow = (globalThis as any).window;
    const origLocalStorage = (globalThis as any).localStorage;
    const origAudio = (globalThis as any).Audio;

    (globalThis as any).window = {};
    (globalThis as any).localStorage = { getItem: () => "fake_jwt_token" };
    (globalThis as any).Audio = class MockAudio {
      onplay: any;
      onended: any;
      onerror: any;
      ontimeupdate: any;
      volume = 1;
      pause() {}
      play() {
        this.onplay?.();
        this.onended?.();
        return Promise.resolve();
      }
    };
    (globalThis as any).URL.createObjectURL = () => "blob:mock";
    (globalThis as any).URL.revokeObjectURL = () => {};
    (globalThis as any).fetch = async () => {
      events.push("fetch_resolved");
      return new Response(new Blob(["fake-audio"], { type: "audio/mpeg" }), { status: 200 });
    };

    try {
      const svc = new CurioSpeechService();
      await svc.speak("msg-2", "Explain QuickSort.", {
        character: "TEACHER",
        language: "hi",
        allowBrowserFallback: false,
        onLoadingStart: () => events.push("loading"),
        onStart: () => events.push("start"),
        onEnd: () => events.push("end"),
      });

      assert.deepStrictEqual(events, ["loading", "fetch_resolved", "start", "end"]);
    } finally {
      globalThis.fetch = origFetch;
      (globalThis as any).window = origWindow;
      (globalThis as any).localStorage = origLocalStorage;
      (globalThis as any).Audio = origAudio;
    }
  });
});
