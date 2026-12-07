import { SpeechOptions, SpeechPlaybackState, SpeechProvider, TTSProviderType } from "@/types/speech";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";

/**
 * Sanitizes markdown content, code blocks, and formatting into clean,
 * natural text suitable for text-to-speech pronunciation.
 * Avoids reading raw syntax, internal tags, or code verbatim.
 */
export function sanitizeTextForSpeech(markdown: string): string {
  if (!markdown) return "";

  let text = markdown;

  // 1. Remove fenced code blocks (e.g. ```python ... ```)
  text = text.replace(/```[\s\S]*?```/g, " [Code block omitted] ");

  // 2. Remove inline code formatting `code`
  text = text.replace(/`([^`]+)`/g, "$1");

  // 3. Remove horizontal rules and ornamental line breaks
  text = text.replace(/^[─\-=*_]{3,}$/gm, " ");
  text = text.replace(/──[^─]+──/g, " ");

  // 4. Remove Markdown images ![alt](url)
  text = text.replace(/!\[([^\]]*)\]\([^)]*\)/g, " ");

  // 5. Replace Markdown links [title](url) with just title
  text = text.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1");

  // 6. Remove headings syntax (# Heading)
  text = text.replace(/^#{1,6}\s+/gm, "");

  // 7. Remove blockquote markers (> Quote)
  text = text.replace(/^>\s+/gm, "");

  // 8. Remove bullet lists and numbered list markers
  text = text.replace(/^\s*[-*+]\s+/gm, "");
  text = text.replace(/^\s*\d+\.\s+/gm, "");

  // 9. Remove bold and italics (*text*, **text**, _text_, __text__)
  text = text.replace(/(\*\*|__)(.*?)\1/g, "$2");
  text = text.replace(/(\*|_)(.*?)\1/g, "$2");

  // 10. Remove citation brackets like [1], [2]
  text = text.replace(/\[\d+\]/g, "");

  // 11. Collapse multiple whitespaces and trim
  text = text.replace(/\s+/g, " ").trim();

  return text;
}

/**
 * Browser fallback implementation of SpeechProvider using the Web Speech API (speechSynthesis).
 */
export class BrowserSpeechService implements SpeechProvider {
  private activeMessageId: string | null = null;
  private isCurrentlyLoading: boolean = false;
  private isCurrentlyPlaying: boolean = false;
  private isCurrentlyPaused: boolean = false;
  private listeners: Set<(state: SpeechPlaybackState) => void> = new Set();
  private voices: SpeechSynthesisVoice[] = [];
  private currentUtterance: any = null;

  constructor() {
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      this.initVoices();
      if (window.speechSynthesis.onvoiceschanged !== undefined) {
        window.speechSynthesis.onvoiceschanged = () => this.initVoices();
      }
    }
  }

  private initVoices() {
    try {
      this.voices = window.speechSynthesis.getVoices();
    } catch {
      this.voices = [];
    }
  }

  public isSupported(): boolean {
    return typeof window !== "undefined" && "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;
  }

  public getActiveMessageId(): string | null {
    return this.activeMessageId;
  }

  public isPlaying(messageId?: string): boolean {
    if (messageId) {
      return this.isCurrentlyPlaying && this.activeMessageId === messageId;
    }
    return this.isCurrentlyPlaying;
  }

  public subscribe(listener: (state: SpeechPlaybackState) => void): () => void {
    this.listeners.add(listener);
    listener({
      activeMessageId: this.activeMessageId,
      isLoading: this.isCurrentlyLoading,
      isPlaying: this.isCurrentlyPlaying,
      isPaused: this.isCurrentlyPaused,
      provider: this.isCurrentlyPlaying ? "browser" : null,
      error: null,
    });

    return () => {
      this.listeners.delete(listener);
    };
  }

  private notify(error: string | null = null) {
    const state: SpeechPlaybackState = {
      activeMessageId: this.activeMessageId,
      isLoading: this.isCurrentlyLoading,
      isPlaying: this.isCurrentlyPlaying,
      isPaused: this.isCurrentlyPaused,
      provider: this.isCurrentlyPlaying || this.isCurrentlyLoading ? "browser" : null,
      error,
    };
    this.listeners.forEach((l) => {
      try {
        l(state);
      } catch {}
    });
  }

  private selectVoice(language?: string): SpeechSynthesisVoice | null {
    if (!this.voices || this.voices.length === 0) {
      this.initVoices();
    }
    if (!this.voices || this.voices.length === 0) return null;

    const targetLang = (language || "en-IN").toLowerCase();
    const baseLang = targetLang.split("-")[0];

    // Prefer exact regional match (e.g. en-IN, hi-IN)
    const exactMatch = this.voices.find((v) => v.lang.toLowerCase() === targetLang);
    if (exactMatch) return exactMatch;

    const langVoices = this.voices.filter((v) => v.lang.toLowerCase().startsWith(baseLang));
    const preferredNames = ["natural", "google", "ravi", "heera", "neerja", "samantha", "daniel"];
    for (const pref of preferredNames) {
      const match = langVoices.find((v) => v.name.toLowerCase().includes(pref));
      if (match) return match;
    }
    if (langVoices.length > 0) return langVoices[0];

    const englishVoices = this.voices.filter((v) => v.lang.startsWith("en"));
    return englishVoices[0] || this.voices[0] || null;
  }

  public async speak(messageId: string, text: string, options: SpeechOptions = {}): Promise<void> {
    if (!this.isSupported()) {
      const err = new Error("Browser text-to-speech is not supported.");
      options.onError?.(err);
      return;
    }

    const cleanText = sanitizeTextForSpeech(text);
    if (!cleanText) {
      return;
    }

    this.stop();

    const UtteranceClass =
      (typeof window !== "undefined" && (window as any).SpeechSynthesisUtterance) ||
      (typeof SpeechSynthesisUtterance !== "undefined" ? SpeechSynthesisUtterance : null);
    if (!UtteranceClass) {
      options.onError?.(new Error("SpeechSynthesisUtterance not supported."));
      return;
    }

    const utterance = new UtteranceClass(cleanText);
    utterance.rate = options.rate ?? 1.0;
    utterance.pitch = options.pitch ?? 1.0;
    utterance.volume = options.volume ?? 1.0;

    const voice = this.selectVoice(options.language);
    if (voice) {
      utterance.voice = voice;
      utterance.lang = voice.lang;
    } else {
      utterance.lang = options.language || "en-IN";
    }

    utterance.onstart = () => {
      this.activeMessageId = messageId;
      this.isCurrentlyLoading = false;
      this.isCurrentlyPlaying = true;
      this.isCurrentlyPaused = false;
      this.notify();
      options.onStart?.();
    };

    utterance.onend = () => {
      this.activeMessageId = null;
      this.isCurrentlyLoading = false;
      this.isCurrentlyPlaying = false;
      this.isCurrentlyPaused = false;
      this.notify();
      options.onEnd?.();
    };

    utterance.onboundary = (event: any) => {
      if (event.name === "word" || event.charIndex !== undefined) {
        options.onBoundary?.(event.charIndex, event.charLength || 0);
      }
    };

    utterance.onerror = (event: SpeechSynthesisErrorEvent) => {
      if (event.error === "canceled" || event.error === "interrupted") {
        this.activeMessageId = null;
        this.isCurrentlyLoading = false;
        this.isCurrentlyPlaying = false;
        this.isCurrentlyPaused = false;
        this.notify();
        return;
      }

      this.activeMessageId = null;
      this.isCurrentlyLoading = false;
      this.isCurrentlyPlaying = false;
      this.isCurrentlyPaused = false;
      const err = new Error(`Speech synthesis error: ${event.error}`);
      this.notify(err.message);
      options.onError?.(err);
    };

    this.currentUtterance = utterance;

    if (typeof window !== "undefined" && window.speechSynthesis && window.speechSynthesis.paused) {
      window.speechSynthesis.resume();
    }

    setTimeout(() => {
      try {
        if (typeof window !== "undefined" && window.speechSynthesis) {
          window.speechSynthesis.resume();
          window.speechSynthesis.speak(utterance);
        }
      } catch (err) {
        console.error("Speech speak failed:", err);
        options.onError?.(err as Error);
      }
    }, 60);
  }

  public stop(): void {
    if (!this.isSupported()) return;

    try {
      window.speechSynthesis.cancel();
    } catch {}

    this.activeMessageId = null;
    this.isCurrentlyLoading = false;
    this.isCurrentlyPlaying = false;
    this.isCurrentlyPaused = false;
    this.notify();
  }

  public pause(): void {
    if (!this.isSupported()) return;
    try {
      window.speechSynthesis.pause();
      this.isCurrentlyPaused = true;
      this.notify();
    } catch {}
  }

  public resume(): void {
    if (!this.isSupported()) return;
    try {
      window.speechSynthesis.resume();
      this.isCurrentlyPaused = false;
      this.notify();
    } catch {}
  }
}

/**
 * Primary Curio Speech Provider backed by ElevenLabs streaming (/voice/tts/stream),
 * with duplicate suppression, AbortController cancellation for instant interruption,
 * loading/error state broadcasting, and clean BrowserSpeechService fallback.
 */
export class CurioSpeechService implements SpeechProvider {
  private browserFallback = new BrowserSpeechService();
  private activeMessageId: string | null = null;
  private activeText: string | null = null;
  private isCurrentlyLoading: boolean = false;
  private isCurrentlyPlaying: boolean = false;
  private isCurrentlyPaused: boolean = false;
  private activeProvider: TTSProviderType | null = null;
  private lastError: string | null = null;
  private listeners: Set<(state: SpeechPlaybackState) => void> = new Set();

  private abortController: AbortController | null = null;
  private currentAudio: HTMLAudioElement | null = null;
  private currentObjectUrl: string | null = null;
  private currentMediaSource: MediaSource | null = null;
  private currentStreamReader: ReadableStreamDefaultReader<Uint8Array> | null = null;
  private playbackGeneration: number = 0;

  constructor() {
    // Mirror browser fallback updates only when browser provider owns playback
    this.browserFallback.subscribe((fbState) => {
      if (this.activeProvider === "browser") {
        this.activeMessageId = fbState.activeMessageId;
        this.isCurrentlyLoading = fbState.isLoading;
        this.isCurrentlyPlaying = fbState.isPlaying;
        this.isCurrentlyPaused = fbState.isPaused;
        this.lastError = fbState.error || null;
        if (!fbState.isPlaying && !fbState.isLoading) {
          this.activeProvider = null;
          this.activeText = null;
        }
        this.notify();
      }
    });
  }

  public isSupported(): boolean {
    if (typeof window === "undefined") return false;
    return typeof Audio !== "undefined" || this.browserFallback.isSupported();
  }

  public getActiveMessageId(): string | null {
    return this.activeMessageId;
  }

  public isPlaying(messageId?: string): boolean {
    if (messageId) {
      return this.isCurrentlyPlaying && this.activeMessageId === messageId;
    }
    return this.isCurrentlyPlaying;
  }

  public subscribe(listener: (state: SpeechPlaybackState) => void): () => void {
    this.listeners.add(listener);
    listener({
      activeMessageId: this.activeMessageId,
      isLoading: this.isCurrentlyLoading,
      isPlaying: this.isCurrentlyPlaying,
      isPaused: this.isCurrentlyPaused,
      provider: this.activeProvider,
      error: this.lastError,
    });

    return () => {
      this.listeners.delete(listener);
    };
  }

  private notify() {
    const state: SpeechPlaybackState = {
      activeMessageId: this.activeMessageId,
      isLoading: this.isCurrentlyLoading,
      isPlaying: this.isCurrentlyPlaying,
      isPaused: this.isCurrentlyPaused,
      provider: this.activeProvider,
      error: this.lastError,
    };
    this.listeners.forEach((l) => {
      try {
        l(state);
      } catch {}
    });
  }

  private cleanupAudioElement() {
    if (this.currentStreamReader) {
      try {
        this.currentStreamReader.cancel().catch(() => {});
      } catch {}
      this.currentStreamReader = null;
    }
    if (this.currentMediaSource) {
      try {
        if (this.currentMediaSource.readyState === "open") {
          this.currentMediaSource.endOfStream();
        }
      } catch {}
      this.currentMediaSource = null;
    }
    if (this.currentAudio) {
      try {
        this.currentAudio.pause();
        this.currentAudio.onplay = null;
        this.currentAudio.onended = null;
        this.currentAudio.onerror = null;
        this.currentAudio.ontimeupdate = null;
        this.currentAudio.src = "";
      } catch {}
      this.currentAudio = null;
    }
    if (this.currentObjectUrl) {
      try {
        URL.revokeObjectURL(this.currentObjectUrl);
      } catch {}
      this.currentObjectUrl = null;
    }
  }

  public stop(): void {
    this.playbackGeneration += 1;

    if (this.abortController) {
      try {
        this.abortController.abort();
      } catch {}
      this.abortController = null;
    }

    this.cleanupAudioElement();
    this.browserFallback.stop();

    this.activeMessageId = null;
    this.activeText = null;
    this.isCurrentlyLoading = false;
    this.isCurrentlyPlaying = false;
    this.isCurrentlyPaused = false;
    this.activeProvider = null;
    this.notify();
  }

  public pause(): void {
    if (this.activeProvider && this.activeProvider !== "browser" && this.currentAudio) {
      this.currentAudio.pause();
      this.isCurrentlyPaused = true;
      this.notify();
    } else if (this.activeProvider === "browser") {
      this.browserFallback.pause();
    }
  }

  public resume(): void {
    if (this.activeProvider && this.activeProvider !== "browser" && this.currentAudio) {
      this.currentAudio.play().catch(() => {});
      this.isCurrentlyPaused = false;
      this.notify();
    } else if (this.activeProvider === "browser") {
      this.browserFallback.resume();
    }
  }

  public async speak(messageId: string, text: string, options: SpeechOptions = {}): Promise<void> {
    const cleanText = sanitizeTextForSpeech(text);
    if (!cleanText) {
      return;
    }

    // Prevent duplicate concurrent requests for the exact same active utterance
    if (
      (this.isCurrentlyLoading || this.isCurrentlyPlaying) &&
      this.activeMessageId === messageId &&
      this.activeText === cleanText
    ) {
      return;
    }

    // Cancel any existing stream or audio playback immediately
    this.stop();
    const myGeneration = this.playbackGeneration;

    const token =
      typeof window !== "undefined" ? localStorage.getItem("curio_access_token") : null;
    const shouldTryBackend =
      options.preferBackendTTS !== false &&
      Boolean(token) &&
      typeof fetch === "function" &&
      typeof Audio !== "undefined";

    if (!shouldTryBackend) {
      this.activeProvider = "browser";
      this.activeMessageId = messageId;
      this.activeText = cleanText;
      return this.browserFallback.speak(messageId, cleanText, options);
    }

    const controller = new AbortController();
    this.abortController = controller;
    this.activeMessageId = messageId;
    this.activeText = cleanText;
    this.activeProvider = "elevenlabs";
    this.isCurrentlyLoading = true;
    this.isCurrentlyPlaying = false;
    this.isCurrentlyPaused = false;
    this.lastError = null;
    this.notify();
    options.onLoadingStart?.();

    try {
      const response = await fetch(`${API_BASE}/voice/tts/stream`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          text: cleanText,
          character: options.character || "STUDENT",
          language: options.language || "en-IN",
          speed: options.rate,
        }),
        signal: controller.signal,
      });

      if (myGeneration !== this.playbackGeneration || controller.signal.aborted) {
        return;
      }

      if (!response.ok) {
        const errPayload = await response.json().catch(() => ({}));
        throw new Error(errPayload.detail || `TTS HTTP ${response.status}`);
      }

      const serverProvider = response.headers?.get?.("X-TTS-Provider")?.toLowerCase();
      if (
        serverProvider === "groq-orpheus" ||
        serverProvider === "edge-tts" ||
        serverProvider === "sarvam" ||
        serverProvider === "elevenlabs"
      ) {
        this.activeProvider = serverProvider;
        this.notify();
      }

      const ttsWarning = response.headers?.get?.("X-TTS-Warning");
      if (ttsWarning) {
        console.warn("[speechService]", ttsWarning);
      }

      const contentType = (response.headers?.get?.("content-type") || "audio/mpeg").toLowerCase();
      const canStreamMediaSource =
        contentType.includes("mpeg") &&
        typeof MediaSource !== "undefined" &&
        typeof MediaSource.isTypeSupported === "function" &&
        MediaSource.isTypeSupported("audio/mpeg") &&
        Boolean(response.body) &&
        typeof response.body?.getReader === "function";

      const attachAudioHandlers = (audio: HTMLAudioElement) => {
        audio.onplay = () => {
          if (myGeneration !== this.playbackGeneration) return;
          this.isCurrentlyLoading = false;
          this.isCurrentlyPlaying = true;
          this.isCurrentlyPaused = false;
          this.notify();
          options.onStart?.();
        };

        audio.ontimeupdate = () => {
          if (myGeneration !== this.playbackGeneration) {
            return;
          }
          // While MSE is streaming, duration may briefly be Infinity; fall back to ~14 chars/sec spoken pace
          const ratio =
            audio.duration && isFinite(audio.duration)
              ? Math.max(0, Math.min(1, audio.currentTime / audio.duration))
              : Math.max(0, Math.min(0.95, audio.currentTime / Math.max(2, cleanText.length / 14)));
          const approxCharIndex = Math.floor(ratio * cleanText.length);
          options.onBoundary?.(approxCharIndex, 1);
        };

        audio.onended = () => {
          if (myGeneration !== this.playbackGeneration) return;
          this.cleanupAudioElement();
          this.activeMessageId = null;
          this.activeText = null;
          this.isCurrentlyLoading = false;
          this.isCurrentlyPlaying = false;
          this.isCurrentlyPaused = false;
          this.activeProvider = null;
          this.notify();
          options.onEnd?.();
        };

        audio.onerror = () => {
          if (myGeneration !== this.playbackGeneration) return;
          this.cleanupAudioElement();
          const err = new Error("Audio element playback error.");
          this.lastError = err.message;
          this.activeMessageId = null;
          this.activeText = null;
          this.isCurrentlyLoading = false;
          this.isCurrentlyPlaying = false;
          this.activeProvider = null;
          this.notify();
          options.onError?.(err);
        };
      };

      if (canStreamMediaSource && response.body) {
        await this.playStreamingMediaSource(
          response.body,
          myGeneration,
          controller.signal,
          options.volume ?? 1.0,
          attachAudioHandlers
        );
      } else {
        const audioBlob = await response.blob();
        if (myGeneration !== this.playbackGeneration || controller.signal.aborted) {
          return;
        }

        if (!audioBlob || audioBlob.size === 0) {
          throw new Error("Received empty audio stream from ElevenLabs.");
        }

        const objectUrl = URL.createObjectURL(audioBlob);
        this.currentObjectUrl = objectUrl;
        const audio = new Audio(objectUrl);
        this.currentAudio = audio;
        audio.volume = options.volume ?? 1.0;
        attachAudioHandlers(audio);
        await audio.play();
      }
    } catch (err: any) {
      if (myGeneration !== this.playbackGeneration || err?.name === "AbortError") {
        // Intentional cancellation / interruption
        return;
      }

      this.cleanupAudioElement();
      this.isCurrentlyLoading = false;
      this.isCurrentlyPlaying = false;
      const errMsg = err?.message || "ElevenLabs TTS playback failed.";
      this.lastError = errMsg;

      if (options.allowBrowserFallback !== false && this.browserFallback.isSupported()) {
        console.warn("[speechService] ElevenLabs TTS unavailable, using browser SpeechSynthesis fallback:", errMsg);
        this.activeProvider = "browser";
        this.notify();
        await this.browserFallback.speak(messageId, cleanText, options);
        return;
      }

      this.activeMessageId = null;
      this.activeText = null;
      this.activeProvider = null;
      this.notify();
      options.onError?.(err instanceof Error ? err : new Error(errMsg));
    }
  }

  private async playStreamingMediaSource(
    body: ReadableStream<Uint8Array>,
    myGeneration: number,
    signal: AbortSignal,
    volume: number,
    attachAudioHandlers: (audio: HTMLAudioElement) => void
  ): Promise<void> {
    const mediaSource = new MediaSource();
    this.currentMediaSource = mediaSource;
    const objectUrl = URL.createObjectURL(mediaSource);
    this.currentObjectUrl = objectUrl;

    const audio = new Audio(objectUrl);
    this.currentAudio = audio;
    audio.volume = volume;
    attachAudioHandlers(audio);

    const reader = body.getReader();
    this.currentStreamReader = reader;

    await new Promise<void>((resolvePlayStarted, rejectPlayStarted) => {
      let playStarted = false;
      let settled = false;

      const failStart = (err: unknown) => {
        if (!settled) {
          settled = true;
          rejectPlayStarted(err instanceof Error ? err : new Error(String(err)));
        }
      };

      const finishStart = () => {
        if (!settled) {
          settled = true;
          resolvePlayStarted();
        }
      };

      const onSourceOpen = async () => {
        try {
          if (myGeneration !== this.playbackGeneration || signal.aborted) {
            finishStart();
            return;
          }

          const sourceBuffer = mediaSource.addSourceBuffer("audio/mpeg");
          let totalBytes = 0;

          const appendChunk = (chunk: Uint8Array) =>
            new Promise<void>((resolveAppend, rejectAppend) => {
              if (mediaSource.readyState !== "open" || signal.aborted || myGeneration !== this.playbackGeneration) {
                resolveAppend();
                return;
              }
              const handleEnd = () => {
                sourceBuffer.removeEventListener("updateend", handleEnd);
                sourceBuffer.removeEventListener("error", handleErr);
                resolveAppend();
              };
              const handleErr = (ev: Event) => {
                sourceBuffer.removeEventListener("updateend", handleEnd);
                sourceBuffer.removeEventListener("error", handleErr);
                rejectAppend(new Error(`SourceBuffer error: ${ev.type}`));
              };
              sourceBuffer.addEventListener("updateend", handleEnd);
              sourceBuffer.addEventListener("error", handleErr);
              const copy = new Uint8Array(chunk.byteLength);
              copy.set(chunk);
              sourceBuffer.appendBuffer(copy.buffer);
            });

          while (true) {
            if (myGeneration !== this.playbackGeneration || signal.aborted) {
              break;
            }
            const { value, done } = await reader.read();
            if (done) {
              break;
            }
            if (!value || value.byteLength === 0) {
              continue;
            }
            totalBytes += value.byteLength;
            await appendChunk(value);

            // Start playback immediately on the very first buffered audio chunk
            if (!playStarted && myGeneration === this.playbackGeneration && !signal.aborted) {
              playStarted = true;
              try {
                await audio.play();
                finishStart();
              } catch (playErr) {
                failStart(playErr);
                return;
              }
            }
          }

          if (this.currentStreamReader === reader) {
            this.currentStreamReader = null;
          }

          if (myGeneration !== this.playbackGeneration || signal.aborted) {
            finishStart();
            return;
          }

          if (totalBytes === 0) {
            failStart(new Error("Received empty audio stream from ElevenLabs."));
            return;
          }

          if (mediaSource.readyState === "open" && !sourceBuffer.updating) {
            try {
              mediaSource.endOfStream();
            } catch {}
          }
          finishStart();
        } catch (streamErr) {
          if (playStarted) {
            // Stream cut mid-playback: close out gracefully rather than double-playing fallback
            try {
              if (mediaSource.readyState === "open") {
                mediaSource.endOfStream();
              }
            } catch {}
            finishStart();
          } else {
            failStart(streamErr);
          }
        }
      };

      mediaSource.addEventListener("sourceopen", onSourceOpen, { once: true });
    });
  }
}

// Global singleton instance for the browser session
export const speechService: SpeechProvider = new CurioSpeechService();
