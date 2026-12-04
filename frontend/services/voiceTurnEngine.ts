/**
 * Adaptive Voice Activity Detection (VAD), End-of-Turn Detection, and
 * Duplicate Submission Guard for Curio AI Audio Learning Mode.
 *
 * Key design invariants:
 * 1. Short natural pauses (< shortPauseGraceMs) NEVER trigger end-of-turn or countdown flicker.
 * 2. Dynamic noise-floor estimation adapts to ambient room background noise without starving quiet speech.
 * 3. Incomplete syntactic tails (e.g., ending with "because", "and", "so", "if", ",") automatically extend
 *    the thinking-pause grace window so technical explanations aren't cut off mid-thought.
 * 4. Duplicate turn guard guarantees partial transcripts or rapid stop clicks never submit the same turn twice.
 */

export type SilencePresetId = "quick" | "balanced" | "thinking";

export interface SilencePresetConfig {
  id: SilencePresetId;
  label: string;
  shortPauseGraceMs: number;
  silenceThresholdMs: number;
  thinkingExtensionMs: number;
}

export const SILENCE_PRESETS: Record<SilencePresetId, SilencePresetConfig> = {
  quick: {
    id: "quick",
    label: "Quick (1.8s)",
    shortPauseGraceMs: 700,
    silenceThresholdMs: 1800,
    thinkingExtensionMs: 800,
  },
  balanced: {
    id: "balanced",
    label: "Balanced (2.8s)",
    shortPauseGraceMs: 950,
    silenceThresholdMs: 2800,
    thinkingExtensionMs: 1200,
  },
  thinking: {
    id: "thinking",
    label: "Thinking Pause (4.2s)",
    shortPauseGraceMs: 1200,
    silenceThresholdMs: 4200,
    thinkingExtensionMs: 1500,
  },
};

export interface VADConfig {
  baseSpeechThreshold: number; // Minimum frequency energy threshold
  noiseMargin: number; // Margin above calibrated ambient noise floor
  minSpeechConsecutiveFrames: number; // Frames (~70ms each) required to confirm speech onset
  shortPauseGraceMs: number; // Short pause grace window before countdown appears
  silenceThresholdMs: number; // Silence duration after speech to auto-submit turn
  thinkingExtensionMs: number; // Extra grace when live transcript ends mid-clause
  calibrationSamplesCount: number; // Initial frames used to sample baseline room noise
}

export const DEFAULT_VAD_CONFIG: VADConfig = {
  baseSpeechThreshold: 8,
  noiseMargin: 5,
  minSpeechConsecutiveFrames: 2,
  shortPauseGraceMs: SILENCE_PRESETS.balanced.shortPauseGraceMs,
  silenceThresholdMs: SILENCE_PRESETS.balanced.silenceThresholdMs,
  thinkingExtensionMs: SILENCE_PRESETS.balanced.thinkingExtensionMs,
  calibrationSamplesCount: 5,
};

export interface VADTickResult {
  isSpeechFrame: boolean;
  hasSpoken: boolean;
  effectiveThreshold: number;
  noiseFloor: number;
  silenceElapsedMs: number;
  remainingCountdownSec: number | null; // Null during short pause grace period!
  shouldFinalizeTurn: boolean;
}

const INCOMPLETE_CLAUSE_ENDINGS = new Set([
  "and",
  "or",
  "but",
  "because",
  "so",
  "since",
  "if",
  "when",
  "while",
  "where",
  "that",
  "which",
  "the",
  "a",
  "an",
  "to",
  "of",
  "in",
  "on",
  "for",
  "with",
  "like",
  "means",
  "is",
  "are",
]);

/**
 * Heuristic check for whether live partial text ends mid-clause, indicating the learner
 * is pausing to recall a word or finish a technical explanation.
 */
export function hasIncompleteTrailingClause(liveTranscript: string): boolean {
  const trimmed = (liveTranscript || "").trim();
  if (!trimmed) return false;
  if (trimmed.endsWith(",") || trimmed.endsWith("...") || trimmed.endsWith("-")) {
    return true;
  }
  if (/[.!?।]$/.test(trimmed)) {
    return false;
  }
  const words = trimmed.toLowerCase().split(/\s+/);
  const lastWord = (words[words.length - 1] || "").replace(/[^a-z\u0900-\u0d7f]/g, "");
  return INCOMPLETE_CLAUSE_ENDINGS.has(lastWord);
}

export class AdaptiveVoiceActivityEngine {
  private config: VADConfig;
  private noiseSamples: number[] = [];
  private noiseFloor: number = 0;
  private consecutiveSpeechFrames: number = 0;
  private hasSpoken: boolean = false;
  private silenceStartTimestamp: number | null = null;
  private manualExtraGraceMs: number = 0;

  constructor(config: Partial<VADConfig> = {}) {
    this.config = { ...DEFAULT_VAD_CONFIG, ...config };
  }

  public updateConfig(partial: Partial<VADConfig>): void {
    this.config = { ...this.config, ...partial };
  }

  public reset(): void {
    this.noiseSamples = [];
    this.noiseFloor = 0;
    this.consecutiveSpeechFrames = 0;
    this.hasSpoken = false;
    this.silenceStartTimestamp = null;
    this.manualExtraGraceMs = 0;
  }

  /** Allow the learner to extend pause tolerance on demand ("+3s thinking time"). */
  public extendThinkingTime(extraMs: number = 3000): void {
    this.manualExtraGraceMs += Math.max(0, extraMs);
    if (this.silenceStartTimestamp !== null) {
      // Shift silence window forward by resetting to current moment safely
      this.silenceStartTimestamp = null;
    }
  }

  /**
   * Notify VAD that browser SpeechRecognition delivered new spoken words.
   * Ensures long silence gaps still auto-submit even on low-gain microphones
   * or when Web Audio FFT hasn't crossed threshold yet.
   */
  public notifySpeechActivity(nowMs?: number): void {
    this.hasSpoken = true;
    this.silenceStartTimestamp = null;
    void nowMs;
  }

  public getHasSpoken(): boolean {
    return this.hasSpoken;
  }

  public getEffectiveThreshold(): number {
    return Math.max(
      this.config.baseSpeechThreshold,
      Math.min(26, this.noiseFloor + this.config.noiseMargin)
    );
  }

  /**
   * Process one audio energy sample (`avgLevel` in 0..255 frequency mean scale).
   */
  public processFrame(
    avgLevel: number,
    nowMs: number,
    liveTranscript: string = ""
  ): VADTickResult {
    // 1. Ambient room noise calibration on initial silent frames (ignore loud onset speech spikes)
    if (
      !this.hasSpoken &&
      this.noiseSamples.length < this.config.calibrationSamplesCount &&
      avgLevel < 22
    ) {
      this.noiseSamples.push(avgLevel);
      const sum = this.noiseSamples.reduce((a, b) => a + b, 0);
      // Cap baseline calibration at 18 so quiet mics never get deafened
      this.noiseFloor = Math.min(18, sum / this.noiseSamples.length);
    }

    const effectiveThreshold = this.getEffectiveThreshold();
    const isAboveThreshold = avgLevel >= effectiveThreshold;

    if (isAboveThreshold) {
      this.consecutiveSpeechFrames += 1;
      if (this.consecutiveSpeechFrames >= this.config.minSpeechConsecutiveFrames) {
        this.hasSpoken = true;
        // Require sustained speech (not an isolated 70ms click) to reset silence countdown
        this.silenceStartTimestamp = null;
      }

      return {
        isSpeechFrame: true,
        hasSpoken: this.hasSpoken,
        effectiveThreshold,
        noiseFloor: this.noiseFloor,
        silenceElapsedMs: 0,
        remainingCountdownSec: null,
        shouldFinalizeTurn: false,
      };
    }

    // Sub-threshold frame: slowly update ambient noise floor when learner hasn't spoken yet
    this.consecutiveSpeechFrames = 0;
    if (!this.hasSpoken && this.noiseSamples.length >= this.config.calibrationSamplesCount) {
      this.noiseFloor = this.noiseFloor * 0.92 + Math.min(18, avgLevel) * 0.08;
    }

    if (!this.hasSpoken) {
      return {
        isSpeechFrame: false,
        hasSpoken: false,
        effectiveThreshold,
        noiseFloor: this.noiseFloor,
        silenceElapsedMs: 0,
        remainingCountdownSec: null,
        shouldFinalizeTurn: false,
      };
    }

    // Learner has spoken previously and is now silent
    if (this.silenceStartTimestamp === null) {
      this.silenceStartTimestamp = nowMs;
    }

    const silenceElapsedMs = Math.max(0, nowMs - this.silenceStartTimestamp);
    const clauseBonusMs = hasIncompleteTrailingClause(liveTranscript)
      ? this.config.thinkingExtensionMs
      : 0;
    const totalSilenceBudgetMs =
      this.config.silenceThresholdMs + clauseBonusMs + this.manualExtraGraceMs;

    // During shortPauseGraceMs, hide countdown to avoid cutting off brief natural breaths
    const remainingCountdownSec =
      silenceElapsedMs >= this.config.shortPauseGraceMs
        ? Math.max(0, parseFloat(((totalSilenceBudgetMs - silenceElapsedMs) / 1000).toFixed(1)))
        : null;

    return {
      isSpeechFrame: false,
      hasSpoken: true,
      effectiveThreshold,
      noiseFloor: this.noiseFloor,
      silenceElapsedMs,
      remainingCountdownSec,
      shouldFinalizeTurn: silenceElapsedMs >= totalSilenceBudgetMs,
    };
  }
}

/**
 * Prevents duplicate transcript submissions when VAD auto-submit and manual submit
 * or double-events fire on the exact same utterance.
 */
export class DuplicateTurnGuard {
  private inFlight: boolean = false;
  private lastSubmittedNormalized: string = "";
  private lastSubmittedAtMs: number = 0;
  private dedupWindowMs: number;

  constructor(dedupWindowMs: number = 3000) {
    this.dedupWindowMs = dedupWindowMs;
  }

  public normalize(text: string): string {
    return (text || "").trim().replace(/\s+/g, " ").toLowerCase();
  }

  public canSubmit(text: string, nowMs: number = Date.now()): boolean {
    if (this.inFlight) return false;
    const norm = this.normalize(text);
    if (!norm) return false;
    if (
      norm === this.lastSubmittedNormalized &&
      nowMs - this.lastSubmittedAtMs < this.dedupWindowMs
    ) {
      return false;
    }
    return true;
  }

  public markSubmitting(text: string, nowMs: number = Date.now()): void {
    this.inFlight = true;
    this.lastSubmittedNormalized = this.normalize(text);
    this.lastSubmittedAtMs = nowMs;
  }

  public markFinished(): void {
    this.inFlight = false;
  }

  public reset(): void {
    this.inFlight = false;
    this.lastSubmittedNormalized = "";
    this.lastSubmittedAtMs = 0;
  }
}

/**
 * Determine whether browser SpeechRecognition already captured a complete enough
 * spoken utterance to submit immediately without waiting 2-5s on server Whisper.
 * Falls back to server STT when unavailable, too short, or empty.
 */
export function shouldUseInstantTranscript(
  liveTranscript: string,
  hasFinalChunk: boolean,
  language: string = "auto"
): boolean {
  // In auto-detect mode, always run server Whisper STT (~0.5s warm) so mid-conversation
  // switches between English, Hindi, Kannada, Tamil, Telugu, etc. are detected accurately.
  if (!language || language === "auto") {
    return false;
  }
  const clean = (liveTranscript || "").trim();
  if (!clean) return false;
  const words = clean.split(/\s+/).filter(Boolean);
  if (language === "en-IN") {
    return words.length >= 3 || (hasFinalChunk && words.length >= 2);
  }
  return hasFinalChunk && words.length >= 3;
}

const REPEAT_PREFIX =
  "(?:(?:hi|hey|hello|sorry|excuse me|please|uh|um|leo|clara|ms clara|professor|sir|ma'?am)[\\s,]*)*";

const REPEAT_PHRASE_PATTERNS: RegExp[] = [
  new RegExp(
    `^${REPEAT_PREFIX}(?:can|could|would|will)\\s+you\\s+(?:please\\s+)?(?:repeat|say)\\s*(?:that last question|the last question|that question|the question|that|it|one more time|again)?(?:\\s+again|\\s+please|\\s+one more time)*$`,
    "i"
  ),
  new RegExp(
    `^${REPEAT_PREFIX}repeat(?:\\s+(?:that question|the question|the last question|that|it|again|one more time|please))+$`,
    "i"
  ),
  new RegExp(
    `^${REPEAT_PREFIX}(?:say\\s+(?:that|it)\\s+again|come again|one more time|pardon(?:\\s+me)?|what did you (?:say|ask)|i\\s+(?:didn'?t|did not)\\s+(?:catch|hear|get|understand)(?:\\s+(?:that|you|the question))?|(?:didn'?t|did not)\\s+(?:catch|hear|get|understand)(?:\\s+(?:that|you|the question))?|could you rephrase|say again)(?:\\s+please)?$`,
    "i"
  ),
  /(?:फिर\s*से|दोबारा|एक\s*बार\s*फिर|phir\s*se|dobara\s*(?:bol|bata|puch)|ek\s*baar\s*phir)/i,
  /(?:ಮತ್ತೊಮ್ಮೆ|ಇನ್ನೊಮ್ಮೆ|மீண்டும்|மறுபடியும்|మళ్ళీ)/,
];

/**
 * Detect explicit user requests asking Curio to repeat its previous question or explanation.
 * Strictly capped to short utterances (<= 14 words) so genuine conceptual answers mentioning
 * "repeat" inside a longer explanation are never intercepted.
 */
export function isRepeatRequestPhrase(transcript: string): boolean {
  const cleaned = (transcript || "")
    .trim()
    .replace(/[.!?।,]+$/g, "")
    .replace(/\s+/g, " ");
  if (!cleaned) return false;
  const wordCount = cleaned.split(/\s+/).filter(Boolean).length;
  if (wordCount > 14) return false;
  return REPEAT_PHRASE_PATTERNS.some((pattern) => pattern.test(cleaned));
}
