export type SpeechCharacterPersona = "STUDENT" | "TEACHER" | "PROFESSOR";

export interface SpeechOptions {
  voice?: string;
  rate?: number;
  pitch?: number;
  volume?: number;
  character?: SpeechCharacterPersona;
  language?: string;
  preferBackendTTS?: boolean;
  allowBrowserFallback?: boolean;
  onLoadingStart?: () => void;
  onStart?: () => void;
  onEnd?: () => void;
  onError?: (error: Error) => void;
  onBoundary?: (charIndex: number, charLength: number) => void;
}

export interface SpeechPlaybackState {
  activeMessageId: string | null;
  isLoading: boolean;
  isPlaying: boolean;
  isPaused: boolean;
  provider?: "elevenlabs" | "browser" | null;
  error?: string | null;
}

export interface SpeechProvider {
  speak(messageId: string, text: string, options?: SpeechOptions): Promise<void>;
  stop(): void;
  pause(): void;
  resume(): void;
  isPlaying(messageId?: string): boolean;
  isSupported(): boolean;
  getActiveMessageId(): string | null;
  subscribe(listener: (state: SpeechPlaybackState) => void): () => void;
}
