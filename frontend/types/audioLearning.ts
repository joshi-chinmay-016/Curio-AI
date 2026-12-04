import { ChatMessage, SourceCitation } from "@/types/session";

export type AudioLearningMode = "STUDENT" | "PROFESSOR";

export type AudioPipelineState =
  | "IDLE"
  | "LISTENING"
  | "PROCESSING"
  | "GENERATING"
  | "SPEAKING"
  | "INTERRUPTED"
  | "ERROR";

export type CharacterType = "student" | "teacher" | "professor";

export type CharacterAnimationState =
  | "idle"
  | "listening"
  | "recording"
  | "transcribing"
  | "thinking"
  | "taking_notes"
  | "marking"
  | "speaking"
  | "explaining"
  | "asking"
  | "curious"
  | "confused"
  | "impressed"
  | "skeptical"
  | "disappointed"
  | "teacher_transition"
  | "moving_on"
  | "grumpy"
  | "leaving"
  | "session_complete"
  | "error";

export type DifficultyOrdering = "EASY_TO_HARD" | "HARD_TO_EASY" | "MIXED";

export type AudioSessionLanguage = "auto" | "en-IN" | "hi" | "kn" | "ta" | "te" | (string & {});

export interface AudioLanguageOption {
  code: AudioSessionLanguage;
  label: string;
  nativeLabel: string;
  speechLocale: string;
}

export const SUPPORTED_AUDIO_LANGUAGES: AudioLanguageOption[] = [
  { code: "en-IN", label: "English (India)", nativeLabel: "English", speechLocale: "en-IN" },
  { code: "hi", label: "Hindi", nativeLabel: "हिन्दी", speechLocale: "hi-IN" },
  { code: "kn", label: "Kannada", nativeLabel: "ಕನ್ನಡ", speechLocale: "kn-IN" },
  { code: "ta", label: "Tamil", nativeLabel: "தமிழ்", speechLocale: "ta-IN" },
  { code: "te", label: "Telugu", nativeLabel: "తెలుగు", speechLocale: "te-IN" },
];

export interface AudioSessionConfig {
  mode: AudioLearningMode;
  topic: string;
  sourceType: "GENERAL" | "DOCUMENT";
  documentId?: string;
  documentName?: string;
  difficultyOrder?: DifficultyOrdering;
  maxConsecutiveUnanswered?: number; // default: 3
  language?: AudioSessionLanguage;
  codeSwitching?: boolean;
}

export interface AudioTurnState {
  currentQuestion?: string;
  currentQuestionId?: string;
  currentObjective?: string;
  activeConcept?: string;
  transcript: string;
  isRecording: boolean;
  isTranscribing: boolean;
  isPlayingSpeech: boolean;
  speakingText?: string;
  consecutiveUnanswered: number;
  totalQuestionsAsked: number;
  totalAnswered: number;
  totalSkipped: number;
  hasEndedByProfessor: boolean;
  latestCitations?: SourceCitation[];
}
