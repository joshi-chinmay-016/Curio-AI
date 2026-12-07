import { describe, it } from "node:test";
import assert from "node:assert";
import { AudioTurnCoordinator } from "../services/audioStateManager";

describe("AudioTurnCoordinator — 7-State Lifecycle & Interruption Race Guards", () => {
  it("transitions cleanly across IDLE -> LISTENING -> PROCESSING -> GENERATING -> SPEAKING -> IDLE", () => {
    const coord = new AudioTurnCoordinator();
    const observed: string[] = [];
    const unsub = coord.subscribe((snap) => observed.push(snap.state));

    assert.strictEqual(coord.getState(), "IDLE");
    assert.strictEqual(coord.getTurnEpoch(), 0);

    coord.beginListening();
    assert.strictEqual(coord.getState(), "LISTENING");

    const { epoch, signal } = coord.beginProcessing();
    assert.strictEqual(epoch, 1);
    assert.strictEqual(signal.aborted, false);
    assert.strictEqual(coord.getState(), "PROCESSING");

    assert.strictEqual(coord.beginGenerating(epoch), true);
    assert.strictEqual(coord.getState(), "GENERATING");

    assert.strictEqual(coord.beginSpeaking(epoch), true);
    assert.strictEqual(coord.getState(), "SPEAKING");

    assert.strictEqual(coord.finishSpeaking(epoch), true);
    assert.strictEqual(coord.getState(), "IDLE");

    unsub();
    assert.deepStrictEqual(observed, [
      "IDLE",
      "LISTENING",
      "PROCESSING",
      "GENERATING",
      "SPEAKING",
      "IDLE",
    ]);
  });

  it("aborts in-flight requests and rejects stale epoch TTS transitions upon interrupt", () => {
    const coord = new AudioTurnCoordinator();
    const turn1 = coord.beginProcessing();
    assert.strictEqual(coord.isEpochCurrent(turn1.epoch), true);
    assert.strictEqual(turn1.signal.aborted, false);

    // User interrupts before turn 1 AI response arrives
    const interruptedEpoch = coord.interrupt();
    assert.strictEqual(coord.getState(), "INTERRUPTED");
    assert.strictEqual(turn1.signal.aborted, true);
    assert.strictEqual(coord.isEpochCurrent(turn1.epoch), false);
    assert.ok(interruptedEpoch > turn1.epoch);

    // Late arrival of turn 1 AI response must NOT trigger speech generation or playback
    assert.strictEqual(coord.beginGenerating(turn1.epoch), false);
    assert.strictEqual(coord.beginSpeaking(turn1.epoch), false);
    assert.strictEqual(coord.finishSpeaking(turn1.epoch), false);
    assert.strictEqual(coord.getState(), "INTERRUPTED");

    // Next user turn starts cleanly and completes normally
    coord.beginListening();
    assert.strictEqual(coord.getState(), "LISTENING");
    const turn2 = coord.beginProcessing();
    assert.ok(turn2.epoch > interruptedEpoch);
    assert.strictEqual(coord.beginGenerating(turn2.epoch), true);
    assert.strictEqual(coord.beginSpeaking(turn2.epoch), true);
    assert.strictEqual(coord.finishSpeaking(turn2.epoch), true);
    assert.strictEqual(coord.getState(), "IDLE");
  });

  it("automatically interrupts SPEAKING state if user begins listening (barge-in)", () => {
    const coord = new AudioTurnCoordinator();
    const { epoch } = coord.beginProcessing();
    coord.beginGenerating(epoch);
    coord.beginSpeaking(epoch);
    assert.strictEqual(coord.getState(), "SPEAKING");

    // Barge-in starts listening directly
    const nextEpoch = coord.beginListening();
    assert.strictEqual(coord.getState(), "LISTENING");
    assert.ok(nextEpoch > epoch);
    assert.strictEqual(coord.isEpochCurrent(epoch), false);
    assert.strictEqual(coord.beginSpeaking(epoch), false);
  });

  it("tracks ERROR state and ignores stale errors from cancelled turns", () => {
    const coord = new AudioTurnCoordinator();
    const stale = coord.beginProcessing();
    coord.interrupt();

    // Stale network error must not overwrite INTERRUPTED/LISTENING state
    coord.setError("Stale timeout", stale.epoch);
    assert.strictEqual(coord.getState(), "INTERRUPTED");

    // Current turn error surfaces in ERROR state and clears cleanly
    const current = coord.beginProcessing();
    coord.setError("Microphone lost", current.epoch);
    assert.strictEqual(coord.getState(), "ERROR");
    assert.strictEqual(coord.getSnapshot().errorMessage, "Microphone lost");

    coord.clearToIdle(current.epoch);
    assert.strictEqual(coord.getState(), "IDLE");
    assert.strictEqual(coord.getSnapshot().errorMessage, null);
  });
});
