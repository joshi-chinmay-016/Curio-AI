import { AudioPipelineState } from "@/types/audioLearning";

export interface AudioCoordinatorSnapshot {
  state: AudioPipelineState;
  turnEpoch: number;
  errorMessage: string | null;
  lastInterruptedEpoch: number | null;
}

/**
 * Race-condition-safe state coordinator for Audio Learning Mode.
 * Enforces monotonic turn epochs so stale network responses, delayed TTS audio blobs,
 * or canceled speech events from an interrupted turn can NEVER play or corrupt state.
 */
export class AudioTurnCoordinator {
  private state: AudioPipelineState = "IDLE";
  private turnEpoch: number = 0;
  private errorMessage: string | null = null;
  private lastInterruptedEpoch: number | null = null;
  private activeAbortController: AbortController | null = null;
  private listeners: Set<(snap: AudioCoordinatorSnapshot) => void> = new Set();

  public getSnapshot(): AudioCoordinatorSnapshot {
    return {
      state: this.state,
      turnEpoch: this.turnEpoch,
      errorMessage: this.errorMessage,
      lastInterruptedEpoch: this.lastInterruptedEpoch,
    };
  }

  public getState(): AudioPipelineState {
    return this.state;
  }

  public getTurnEpoch(): number {
    return this.turnEpoch;
  }

  public isEpochCurrent(epoch: number): boolean {
    return epoch === this.turnEpoch;
  }

  public subscribe(listener: (snap: AudioCoordinatorSnapshot) => void): () => void {
    this.listeners.add(listener);
    listener(this.getSnapshot());
    return () => {
      this.listeners.delete(listener);
    };
  }

  private notify(): void {
    const snap = this.getSnapshot();
    this.listeners.forEach((cb) => {
      try {
        cb(snap);
      } catch {}
    });
  }

  private abortActiveRequest(): void {
    if (this.activeAbortController) {
      try {
        this.activeAbortController.abort();
      } catch {}
      this.activeAbortController = null;
    }
  }

  public beginListening(): number {
    if (
      this.state === "SPEAKING" ||
      this.state === "GENERATING" ||
      this.state === "PROCESSING"
    ) {
      this.interrupt();
    }
    this.errorMessage = null;
    this.state = "LISTENING";
    this.notify();
    return this.turnEpoch;
  }

  public beginProcessing(): { epoch: number; signal: AbortSignal } {
    this.abortActiveRequest();
    this.turnEpoch += 1;
    const epoch = this.turnEpoch;
    const controller = new AbortController();
    this.activeAbortController = controller;
    this.errorMessage = null;
    this.state = "PROCESSING";
    this.notify();
    return { epoch, signal: controller.signal };
  }

  public beginGenerating(epoch?: number): boolean {
    const targetEpoch = epoch ?? this.turnEpoch;
    if (!this.isEpochCurrent(targetEpoch)) {
      return false;
    }
    this.errorMessage = null;
    this.state = "GENERATING";
    this.notify();
    return true;
  }

  public beginSpeaking(epoch?: number): boolean {
    const targetEpoch = epoch ?? this.turnEpoch;
    if (!this.isEpochCurrent(targetEpoch)) {
      return false;
    }
    this.errorMessage = null;
    this.state = "SPEAKING";
    this.notify();
    return true;
  }

  public finishSpeaking(epoch?: number): boolean {
    const targetEpoch = epoch ?? this.turnEpoch;
    if (!this.isEpochCurrent(targetEpoch)) {
      return false;
    }
    if (this.state === "SPEAKING" || this.state === "GENERATING") {
      this.state = "IDLE";
      this.notify();
    }
    return true;
  }

  /**
   * Immediately interrupts active speech generation/playback or processing.
   * Advances turnEpoch so any pending older promises ignore their results.
   */
  public interrupt(): number {
    this.lastInterruptedEpoch = this.turnEpoch;
    this.turnEpoch += 1;
    this.abortActiveRequest();
    this.errorMessage = null;
    this.state = "INTERRUPTED";
    this.notify();
    return this.turnEpoch;
  }

  public setError(message: string, epoch?: number): void {
    if (epoch !== undefined && !this.isEpochCurrent(epoch)) {
      return;
    }
    this.errorMessage = message;
    this.state = "ERROR";
    this.notify();
  }

  public clearToIdle(epoch?: number): void {
    if (epoch !== undefined && !this.isEpochCurrent(epoch)) {
      return;
    }
    this.errorMessage = null;
    this.state = "IDLE";
    this.notify();
  }

  public reset(): void {
    this.abortActiveRequest();
    this.turnEpoch += 1;
    this.lastInterruptedEpoch = null;
    this.errorMessage = null;
    this.state = "IDLE";
    this.notify();
  }
}
