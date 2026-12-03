import { describe, it } from "node:test";
import assert from "node:assert";
import {
  AdaptiveVoiceActivityEngine,
  DuplicateTurnGuard,
  SILENCE_PRESETS,
  hasIncompleteTrailingClause,
} from "../services/voiceTurnEngine";

describe("AdaptiveVoiceActivityEngine & Turn Endpointer", () => {
  it("calibrates ambient background noise floor and ignores steady noise", () => {
    const vad = new AdaptiveVoiceActivityEngine({
      baseSpeechThreshold: 11,
      noiseMargin: 7,
      calibrationSamplesCount: 4,
      minSpeechConsecutiveFrames: 2,
    });

    // Room fan / steady background hum around avg=12
    for (let i = 0; i < 6; i++) {
      const tick = vad.processFrame(12, i * 100);
      assert.strictEqual(tick.hasSpoken, false);
      assert.strictEqual(tick.shouldFinalizeTurn, false);
    }

    // Threshold should now sit around 12 + 7 = 19, so a 15 burst stays ignored
    const minorNoise = vad.processFrame(15, 700);
    assert.strictEqual(minorNoise.hasSpoken, false);

    // Single transient click frame (>= 25) does not trigger speech onset yet
    const singleClick = vad.processFrame(28, 800);
    assert.strictEqual(singleClick.hasSpoken, false);

    // Second consecutive active speech frame confirms real speech
    const realSpeech = vad.processFrame(28, 870);
    assert.strictEqual(realSpeech.hasSpoken, true);
  });

  it("ignores short pauses (< shortPauseGraceMs) without starting countdown", () => {
    const vad = new AdaptiveVoiceActivityEngine(SILENCE_PRESETS.balanced);
    // Calibrate quiet room (avg=3)
    for (let i = 0; i < 5; i++) vad.processFrame(3, i * 50);

    // Speak for 2 frames
    vad.processFrame(25, 300);
    vad.processFrame(25, 370);
    assert.strictEqual(vad.getHasSpoken(), true);

    // Pause for 600ms (less than 950ms shortPauseGraceMs)
    const shortPauseTick = vad.processFrame(3, 970, "Binary search splits the array");
    assert.strictEqual(shortPauseTick.remainingCountdownSec, null);
    assert.strictEqual(shortPauseTick.shouldFinalizeTurn, false);

    // Resume speaking -> silence timer resets completely
    const resumeTick = vad.processFrame(26, 1050, "Binary search splits the array in half");
    assert.strictEqual(resumeTick.isSpeechFrame, true);
    assert.strictEqual(resumeTick.shouldFinalizeTurn, false);
  });

  it("extends thinking pause automatically when live transcript ends mid-clause", () => {
    const vad = new AdaptiveVoiceActivityEngine(SILENCE_PRESETS.balanced);
    for (let i = 0; i < 5; i++) vad.processFrame(3, i * 50);

    vad.processFrame(25, 300);
    vad.processFrame(25, 370);

    // Incomplete clause: "Binary search requires sorting because"
    assert.strictEqual(hasIncompleteTrailingClause("Binary search requires sorting because"), true);

    // At 3000ms (> 2800ms base, < 2800 + 1200 = 4000ms), must NOT finalize yet!
    vad.processFrame(3, 400, "Binary search requires sorting because");
    const midThinking = vad.processFrame(3, 3400, "Binary search requires sorting because");
    assert.strictEqual(midThinking.shouldFinalizeTurn, false);
    assert.ok((midThinking.remainingCountdownSec ?? 0) > 0);

    // At 4500ms (> 4000ms), finalizes cleanly
    const finished = vad.processFrame(3, 4500, "Binary search requires sorting because");
    assert.strictEqual(finished.shouldFinalizeTurn, true);
  });

  it("supports long explanations with +3s thinking pause extension", () => {
    const vad = new AdaptiveVoiceActivityEngine(SILENCE_PRESETS.quick);
    for (let i = 0; i < 5; i++) vad.processFrame(3, i * 50);
    vad.processFrame(24, 300);
    vad.processFrame(24, 370);

    vad.processFrame(3, 400, "First we compute mid.");
    vad.extendThinkingTime(3000);

    // 2.0s after original pause would normally finalize Quick (1.8s), but extension prevents cutoff
    const stillThinking = vad.processFrame(3, 2400, "First we compute mid.");
    assert.strictEqual(stillThinking.shouldFinalizeTurn, false);
  });
});

describe("DuplicateTurnGuard", () => {
  it("prevents duplicate submissions for identical transcripts within dedup window", () => {
    const guard = new DuplicateTurnGuard(3000);
    const text = "  A base case stops recursion. ";

    assert.strictEqual(guard.canSubmit(text, 1000), true);
    guard.markSubmitting(text, 1000);
    // In-flight blocks everything
    assert.strictEqual(guard.canSubmit("Another answer", 1100), false);

    guard.markFinished();
    // Same text immediately after completion is still blocked inside dedup window
    assert.strictEqual(guard.canSubmit("a base case stops recursion.", 1500), false);
    // Different answer is allowed immediately
    assert.strictEqual(guard.canSubmit("Stack frames unwind at the base case.", 1500), true);
    // Same text after dedup window expires is allowed
    assert.strictEqual(guard.canSubmit(text, 5000), true);
  });
});
