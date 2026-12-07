"use client";

import React, { useState, useEffect, useRef, useCallback } from "react";
import {
  Mic,
  Square,
  X,
  Loader2,
  FastForward,
  AlertTriangle,
  Clock,
  RefreshCw,
  Hand,
  Volume2,
  Radio,
  Pause,
  Play,
} from "lucide-react";
import { AudioPipelineState } from "@/types/audioLearning";
import {
  transcribeAudio,
  isVoiceRecordingSupported,
  getSupportedAudioMimeType,
} from "@/services/voiceService";
import {
  AdaptiveVoiceActivityEngine,
  DuplicateTurnGuard,
  SILENCE_PRESETS,
  SilencePresetId,
  shouldUseInstantTranscript,
} from "@/services/voiceTurnEngine";
import { curioToast } from "@/components/curio/CurioToast";

export interface AudioControlsProps {
  onSendAnswer: (text: string, detectedLanguage?: string) => Promise<void>;
  onSkipQuestion?: () => void;
  onRequestTeacherHelp?: () => void;
  onInterruptSpeech?: () => void;
  pipelineState?: AudioPipelineState;
  ttsProvider?: "elevenlabs" | "browser" | null;
  audioError?: string | null;
  isBusyProcessing?: boolean;
  isGeneratingSpeech?: boolean;
  isPlayingSpeech?: boolean;
  isProfessorMode?: boolean;
  activeCharacter?: "STUDENT" | "TEACHER" | "PROFESSOR";
  isSessionPaused?: boolean;
  onTogglePause?: () => void;
  disabled?: boolean;
  language?: string;
  detectedLanguage?: string;
  onRecordingStateChange?: (isRecording: boolean) => void;
  onTranscribingStateChange?: (isTranscribing: boolean) => void;
  onLiveTranscriptChange?: (transcript: string) => void;
  onErrorStateChange?: (errorMsg: string | null) => void;
}

const STATE_BADGE_MAP: Record<
  AudioPipelineState,
  { label: string; dotClass: string; badgeClass: string }
> = {
  IDLE: {
    label: "IDLE · READY",
    dotClass: "bg-slate-400",
    badgeClass: "bg-ice dark:bg-[#101F33] text-navy/70 dark:text-[#C5D0DE] border-fog dark:border-[#1E3652]",
  },
  LISTENING: {
    label: "LISTENING",
    dotClass: "bg-emerald-500 animate-ping",
    badgeClass: "bg-emerald-50 dark:bg-emerald-950/40 text-emerald-800 dark:text-emerald-300 border-emerald-300 dark:border-emerald-800",
  },
  PROCESSING: {
    label: "PROCESSING ANSWER",
    dotClass: "bg-cobalt animate-pulse",
    badgeClass: "bg-cobalt/10 text-cobalt dark:text-blue-300 border-cobalt/30",
  },
  GENERATING: {
    label: "GENERATING VOICE",
    dotClass: "bg-indigo-500 animate-pulse",
    badgeClass: "bg-indigo-50 dark:bg-indigo-950/40 text-indigo-700 dark:text-indigo-300 border-indigo-300 dark:border-indigo-800",
  },
  SPEAKING: {
    label: "SPEAKING",
    dotClass: "bg-emerald-500 animate-pulse",
    badgeClass: "bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 border-emerald-400",
  },
  INTERRUPTED: {
    label: "INTERRUPTED",
    dotClass: "bg-gap-orange animate-ping",
    badgeClass: "bg-gap-orange/15 text-gap-orange border-gap-orange/40",
  },
  ERROR: {
    label: "ERROR",
    dotClass: "bg-rose-600",
    badgeClass: "bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 border-rose-300 dark:border-rose-800",
  },
};

const ROLE_CONTEXT_META: Record<
  "STUDENT" | "TEACHER" | "PROFESSOR",
  { label: string; dotClass: string; badgeClass: string }
> = {
  STUDENT: {
    label: "Leo · Curious Peer",
    dotClass: "bg-cobalt",
    badgeClass:
      "bg-cobalt/10 dark:bg-cobalt/20 text-cobalt dark:text-sky-300 border-cobalt/30",
  },
  TEACHER: {
    label: "Ms. Clara · Teacher Mentor",
    dotClass: "bg-gap-orange animate-pulse",
    badgeClass:
      "bg-gap-orange/15 text-gap-orange border-gap-orange/35",
  },
  PROFESSOR: {
    label: "Prof. Sterling · AI Interviewer",
    dotClass: "bg-navy dark:bg-sky-400",
    badgeClass:
      "bg-navy/10 dark:bg-slate-800/80 text-navy dark:text-sky-200 border-navy/25 dark:border-slate-700",
  },
};

export function AudioControls({
  onSendAnswer,
  onSkipQuestion,
  onRequestTeacherHelp,
  onInterruptSpeech,
  pipelineState,
  ttsProvider,
  audioError,
  isBusyProcessing = false,
  isGeneratingSpeech = false,
  isPlayingSpeech = false,
  isProfessorMode = false,
  activeCharacter,
  isSessionPaused = false,
  onTogglePause,
  disabled = false,
  language = "auto",
  detectedLanguage,
  onRecordingStateChange,
  onTranscribingStateChange,
  onLiveTranscriptChange,
  onErrorStateChange,
}: AudioControlsProps) {
  const [isRecording, setIsRecording] = useState(false);
  const [isTranscribing, setIsTranscribing] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);
  const [isSupported, setIsSupported] = useState(true);
  const [permissionError, setPermissionError] = useState<string | null>(null);
  const [recognitionError, setRecognitionError] = useState<string | null>(null);
  const [autoBargeIn, setAutoBargeIn] = useState(true);

  // Configurable VAD & End-of-Turn State
  const [silencePreset, setSilencePreset] = useState<SilencePresetId>("balanced");
  const [speechDetected, setSpeechDetected] = useState(false);
  const [silenceCountdown, setSilenceCountdown] = useState<number | null>(null);
  const [volumeLevel, setVolumeLevel] = useState(0);
  const [liveTranscript, setLiveTranscript] = useState<string>("");

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const speechRecRef = useRef<any>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<NodeJS.Timeout | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const audioContextRef = useRef<AudioContext | null>(null);
  const vadIntervalRef = useRef<NodeJS.Timeout | null>(null);
  const bargeInIntervalRef = useRef<NodeJS.Timeout | null>(null);
  const bargeInStreamRef = useRef<MediaStream | null>(null);
  const bargeInCtxRef = useRef<AudioContext | null>(null);
  const isStoppingRef = useRef<boolean>(false);
  const isRecordingRef = useRef<boolean>(false);
  const isSessionPausedRef = useRef<boolean>(isSessionPaused);
  const manualSubmitRef = useRef<boolean>(false);
  const stopSafetyTimerRef = useRef<NodeJS.Timeout | null>(null);
  const accumulatedSpeechRef = useRef<string>("");
  const prevIsPlayingSpeechRef = useRef<boolean>(false);
  const liveTranscriptRef = useRef<string>("");
  const hasFinalSpeechChunkRef = useRef<boolean>(false);
  const lastSpeechActivityLenRef = useRef<number>(0);
  const hasMicPermissionRef = useRef<boolean>(false);

  useEffect(() => {
    isRecordingRef.current = isRecording;
  }, [isRecording]);

  useEffect(() => {
    isSessionPausedRef.current = isSessionPaused;
  }, [isSessionPaused]);

  const vadEngineRef = useRef<AdaptiveVoiceActivityEngine>(
    new AdaptiveVoiceActivityEngine(SILENCE_PRESETS.balanced)
  );
  const duplicateGuardRef = useRef<DuplicateTurnGuard>(new DuplicateTurnGuard(3500));

  useEffect(() => {
    const presetCfg = SILENCE_PRESETS[silencePreset];
    vadEngineRef.current.updateConfig({
      shortPauseGraceMs: presetCfg.shortPauseGraceMs,
      silenceThresholdMs: presetCfg.silenceThresholdMs,
      thinkingExtensionMs: presetCfg.thinkingExtensionMs,
    });
  }, [silencePreset]);

  const stopSpeechRecognition = useCallback(() => {
    if (speechRecRef.current) {
      try {
        speechRecRef.current.onresult = null;
        speechRecRef.current.onerror = null;
        speechRecRef.current.onend = null;
        speechRecRef.current.stop();
      } catch {}
      speechRecRef.current = null;
    }
  }, []);

  const stopBargeInMonitor = useCallback(() => {
    if (bargeInIntervalRef.current) {
      clearInterval(bargeInIntervalRef.current);
      bargeInIntervalRef.current = null;
    }
    if (bargeInStreamRef.current) {
      bargeInStreamRef.current.getTracks().forEach((t) => {
        try {
          t.stop();
        } catch {}
      });
      bargeInStreamRef.current = null;
    }
    if (bargeInCtxRef.current && bargeInCtxRef.current.state !== "closed") {
      bargeInCtxRef.current.close().catch(() => {});
      bargeInCtxRef.current = null;
    }
  }, []);

  const cleanupResources = useCallback(() => {
    stopSpeechRecognition();
    stopBargeInMonitor();
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    if (audioContextRef.current && audioContextRef.current.state !== "closed") {
      audioContextRef.current.close().catch(() => {});
      audioContextRef.current = null;
    }
    if (vadIntervalRef.current) {
      clearInterval(vadIntervalRef.current);
      vadIntervalRef.current = null;
    }
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (stopSafetyTimerRef.current) {
      clearTimeout(stopSafetyTimerRef.current);
      stopSafetyTimerRef.current = null;
    }
  }, [stopBargeInMonitor, stopSpeechRecognition]);

  useEffect(() => {
    setIsSupported(isVoiceRecordingSupported());
    return () => {
      cleanupResources();
    };
  }, [cleanupResources]);

  const updateLiveTranscript = useCallback(
    (txt: string) => {
      liveTranscriptRef.current = txt;
      setLiveTranscript(txt);
      onLiveTranscriptChange?.(txt);
    },
    [onLiveTranscriptChange]
  );

  const submitCapturedTranscript = useCallback(
    async (text: string, sttLang?: string) => {
      const clean = (text || "").trim();
      if (!clean) return;
      if (duplicateGuardRef.current.canSubmit(clean)) {
        duplicateGuardRef.current.markSubmitting(clean);
        updateLiveTranscript(clean);
        try {
          await onSendAnswer(clean, sttLang);
        } finally {
          duplicateGuardRef.current.markFinished();
        }
      }
    },
    [onSendAnswer, updateLiveTranscript]
  );

  const stopRecording = useCallback(
    (forceSubmit: boolean = false) => {
      if (isStoppingRef.current) return;
      isStoppingRef.current = true;
      manualSubmitRef.current = forceSubmit;

      if (vadIntervalRef.current) {
        clearInterval(vadIntervalRef.current);
        vadIntervalRef.current = null;
      }
      stopSpeechRecognition();

      setIsRecording(false);
      isRecordingRef.current = false;
      onRecordingStateChange?.(false);
      setSpeechDetected(false);
      setSilenceCountdown(null);

      const recorder = mediaRecorderRef.current;
      if (recorder && recorder.state === "recording") {
        try {
          if (stopSafetyTimerRef.current) {
            clearTimeout(stopSafetyTimerRef.current);
          }
          // Safety net: if a browser fails to dispatch MediaRecorder.onstop, release lock cleanly
          stopSafetyTimerRef.current = setTimeout(() => {
            if (isStoppingRef.current) {
              const buffered = liveTranscriptRef.current.trim();
              cleanupResources();
              isStoppingRef.current = false;
              manualSubmitRef.current = false;
              if (buffered) {
                const hint = language && language !== "auto" ? language : undefined;
                void submitCapturedTranscript(buffered, hint);
              }
            }
          }, 900);
          recorder.stop();
        } catch (err) {
          console.warn("Error stopping media recorder:", err);
          const buffered = liveTranscriptRef.current.trim();
          cleanupResources();
          isStoppingRef.current = false;
          manualSubmitRef.current = false;
          if (buffered) {
            const hint = language && language !== "auto" ? language : undefined;
            void submitCapturedTranscript(buffered, hint);
          }
        }
      } else {
        const buffered = liveTranscriptRef.current.trim();
        cleanupResources();
        isStoppingRef.current = false;
        manualSubmitRef.current = false;
        if (buffered) {
          const hint = language && language !== "auto" ? language : undefined;
          void submitCapturedTranscript(buffered, hint);
        }
      }
    },
    [
      cleanupResources,
      language,
      onRecordingStateChange,
      stopSpeechRecognition,
      submitCapturedTranscript,
    ]
  );

  const startLivePartialRecognition = useCallback(
    (langCode: string) => {
      if (typeof window === "undefined") return;
      const SpeechRec =
        (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
      if (!SpeechRec) return;

      const launchRecognizer = () => {
        if (!isRecordingRef.current || isStoppingRef.current || isSessionPausedRef.current) {
          return;
        }
        try {
          const recognition = new SpeechRec();
          recognition.continuous = true;
          recognition.interimResults = true;
          const localeMap: Record<string, string> = {
            "en-IN": "en-IN",
            hi: "hi-IN",
            kn: "kn-IN",
            ta: "ta-IN",
            te: "te-IN",
          };
          recognition.lang = localeMap[langCode] || langCode || "en-IN";

          let sessionFinals = "";
          recognition.onresult = (event: any) => {
            let interim = "";
            let newFinals = "";
            for (let i = 0; i < event.results.length; i++) {
              const res = event.results[i];
              if (res.isFinal) {
                newFinals += (newFinals ? " " : "") + res[0].transcript.trim();
              } else {
                interim += res[0].transcript;
              }
            }
            sessionFinals = newFinals;
            if (sessionFinals.trim().length > 0) {
              hasFinalSpeechChunkRef.current = true;
            }
            const combined = [accumulatedSpeechRef.current, sessionFinals, interim.trim()]
              .filter(Boolean)
              .join(" ")
              .trim();
            if (combined) {
              updateLiveTranscript(combined);
              if (combined.length > lastSpeechActivityLenRef.current + 1) {
                lastSpeechActivityLenRef.current = combined.length;
                vadEngineRef.current.notifySpeechActivity(Date.now());
              }
            }
          };

          recognition.onerror = () => {};
          recognition.onend = () => {
            if (sessionFinals.trim()) {
              accumulatedSpeechRef.current = [accumulatedSpeechRef.current, sessionFinals]
                .filter(Boolean)
                .join(" ")
                .trim();
            }
            // Chrome automatically stops Web Speech API on longer thinking pauses; restart cleanly while still recording
            if (isRecordingRef.current && !isStoppingRef.current && !isSessionPausedRef.current) {
              setTimeout(launchRecognizer, 120);
            }
          };
          recognition.start();
          speechRecRef.current = recognition;
        } catch {}
      };

      launchRecognizer();
    },
    [updateLiveTranscript]
  );

  const startRecording = useCallback(async () => {
    if (disabled || isTranscribing || isSessionPausedRef.current) return;
    if (isRecording) return;

    // Interruption! Stop any AI speech or generation immediately and start capturing new user input
    stopBargeInMonitor();
    if (isPlayingSpeech || isGeneratingSpeech || isBusyProcessing) {
      onInterruptSpeech?.();
    }

    setPermissionError(null);
    setRecognitionError(null);
    onErrorStateChange?.(null);
    hasFinalSpeechChunkRef.current = false;
    accumulatedSpeechRef.current = "";
    manualSubmitRef.current = false;
    lastSpeechActivityLenRef.current = 0;
    updateLiveTranscript("");
    vadEngineRef.current.reset();
    isStoppingRef.current = false;
    setSpeechDetected(false);
    setSilenceCountdown(null);

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      hasMicPermissionRef.current = true;
      streamRef.current = stream;
      isRecordingRef.current = true;
      setIsRecording(true);
      onRecordingStateChange?.(true);

      const speechHintLang =
        language && language !== "auto"
          ? language
          : detectedLanguage && detectedLanguage !== "auto"
          ? detectedLanguage
          : "en-IN";
      startLivePartialRecognition(speechHintLang);

      try {
        const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
        if (AudioCtx) {
          const audioCtx = new AudioCtx();
          if (audioCtx.state === "suspended") {
            audioCtx.resume().catch(() => {});
          }
          audioContextRef.current = audioCtx;
          const sourceNode = audioCtx.createMediaStreamSource(stream);
          const analyser = audioCtx.createAnalyser();
          analyser.fftSize = 256;
          sourceNode.connect(analyser);

          const bufferLength = analyser.frequencyBinCount;
          const dataArray = new Uint8Array(bufferLength);
          // Focus on the vocal frequency band (~bins 1..54) so high-frequency ultrasonic bins don't dilute quiet mics
          const vocalBinEnd = Math.min(bufferLength, Math.max(12, Math.floor(bufferLength * 0.42)));

          vadIntervalRef.current = setInterval(() => {
            if (!analyser || isStoppingRef.current) return;
            analyser.getByteFrequencyData(dataArray);
            let sum = 0;
            for (let i = 1; i < vocalBinEnd; i++) {
              sum += dataArray[i];
            }
            const avg = sum / Math.max(1, vocalBinEnd - 1);
            setVolumeLevel(Math.min(100, Math.round(avg * 2.6)));

            const tick = vadEngineRef.current.processFrame(
              avg,
              Date.now(),
              liveTranscriptRef.current
            );

            setSpeechDetected(tick.isSpeechFrame);
            setSilenceCountdown(tick.remainingCountdownSec);

            if (tick.shouldFinalizeTurn) {
              if (vadIntervalRef.current) {
                clearInterval(vadIntervalRef.current);
                vadIntervalRef.current = null;
              }
              stopRecording(false);
            }
          }, 70);
        }
      } catch (audioErr) {
        console.warn("Web Audio Analyser not available:", audioErr);
      }

      const mimeType = getSupportedAudioMimeType();
      const options = mimeType ? { mimeType } : undefined;
      const mediaRecorder = new MediaRecorder(stream, options);

      audioChunksRef.current = [];
      mediaRecorder.ondataavailable = (event) => {
        if (event.data && event.data.size > 0) {
          audioChunksRef.current.push(event.data);
        }
      };

      mediaRecorder.onstop = async () => {
        if (stopSafetyTimerRef.current) {
          clearTimeout(stopSafetyTimerRef.current);
          stopSafetyTimerRef.current = null;
        }
        const wasManualSubmit = manualSubmitRef.current;
        manualSubmitRef.current = false;

        const hadSpoken = vadEngineRef.current.getHasSpoken();
        const fallbackBrowserTranscript = liveTranscriptRef.current.trim();
        const hasFinalBrowserChunk = hasFinalSpeechChunkRef.current;
        cleanupResources();

        const audioBlob = new Blob(audioChunksRef.current, {
          type: mimeType || "audio/webm",
        });

        const hasSubstantiveAudio =
          fallbackBrowserTranscript.length > 0 ||
          (hadSpoken && audioBlob.size > 0) ||
          (wasManualSubmit && audioBlob.size > 400);

        if (!hasSubstantiveAudio) {
          setIsTranscribing(false);
          onTranscribingStateChange?.(false);
          isStoppingRef.current = false;
          return;
        }

        try {
          let finalizedText = "";
          let detectedSttLang: string | undefined =
            language && language !== "auto" ? language : undefined;

          if (shouldUseInstantTranscript(fallbackBrowserTranscript, hasFinalBrowserChunk, language)) {
            finalizedText = fallbackBrowserTranscript;
          } else if (audioBlob.size > 0) {
            setIsTranscribing(true);
            onTranscribingStateChange?.(true);

            let ext = ".webm";
            if ((mimeType || "").includes("ogg")) ext = ".ogg";
            else if ((mimeType || "").includes("wav")) ext = ".wav";
            else if ((mimeType || "").includes("mp4")) ext = ".mp4";

            try {
              const res = await transcribeAudio(audioBlob, `recording${ext}`, language);
              finalizedText = (res.text || fallbackBrowserTranscript || "").trim();
              if (res.language && res.language.trim()) {
                detectedSttLang = res.language.trim();
              }
            } catch (sttErr) {
              // If server STT timed out or failed transiently, never discard the user's live captured speech
              if (fallbackBrowserTranscript) {
                console.warn("Server STT failed; submitting live captured transcript:", sttErr);
                finalizedText = fallbackBrowserTranscript;
              } else {
                throw sttErr;
              }
            } finally {
              setIsTranscribing(false);
              onTranscribingStateChange?.(false);
            }
          } else {
            finalizedText = fallbackBrowserTranscript;
          }

          if (finalizedText.length > 0) {
            await submitCapturedTranscript(finalizedText, detectedSttLang);
          } else {
            const msg = "Could not catch that clearly. Please speak again.";
            setRecognitionError(msg);
            onErrorStateChange?.(msg);
            curioToast.info("UNHEARD", msg);
          }
        } catch (err: any) {
          console.error("Audio submission error:", err);
          const errMsg = err?.message || "Failed to transcribe or submit audio.";
          setRecognitionError(errMsg);
          onErrorStateChange?.(errMsg);
          curioToast.error("VOICE ERROR", "Failed to process audio. Tap Retry or speak again.");
        } finally {
          setIsTranscribing(false);
          onTranscribingStateChange?.(false);
          isStoppingRef.current = false;
        }
      };

      mediaRecorder.start(250);
      mediaRecorderRef.current = mediaRecorder;

      setRecordingSeconds(0);
      timerRef.current = setInterval(() => {
        setRecordingSeconds((prev) => {
          const next = prev + 1;
          if (next >= 295) {
            stopRecording(true);
          }
          return next;
        });
      }, 1000);
    } catch (err: any) {
      console.error("Microphone access error:", err);
      isRecordingRef.current = false;
      setIsRecording(false);
      onRecordingStateChange?.(false);
      const errMsg =
        err.name === "NotAllowedError" || err.name === "PermissionDeniedError"
          ? "Microphone access was denied. Please allow microphone permission in your browser settings."
          : err.name === "NotFoundError"
          ? "No microphone device detected."
          : "Could not access microphone.";
      setPermissionError(errMsg);
      onErrorStateChange?.(errMsg);
      curioToast.error("MIC PERMISSION REQUIRED", errMsg);
      cleanupResources();
      isStoppingRef.current = false;
    }
  }, [
    disabled,
    isTranscribing,
    isRecording,
    isPlayingSpeech,
    isGeneratingSpeech,
    isBusyProcessing,
    language,
    detectedLanguage,
    cleanupResources,
    stopBargeInMonitor,
    onInterruptSpeech,
    onErrorStateChange,
    onRecordingStateChange,
    onTranscribingStateChange,
    submitCapturedTranscript,
    startLivePartialRecognition,
    stopRecording,
    updateLiveTranscript,
  ]);

  // Hands-free Voice Barge-In Detector while AI is speaking (only if mic permission was already granted)
  useEffect(() => {
    if (
      isSessionPaused ||
      !autoBargeIn ||
      !hasMicPermissionRef.current ||
      !isPlayingSpeech ||
      isRecording ||
      isTranscribing ||
      disabled
    ) {
      stopBargeInMonitor();
      return;
    }

    let cancelled = false;
    (async () => {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
        if (cancelled) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        bargeInStreamRef.current = stream;

        const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
        if (!AudioCtx) return;
        const ctx = new AudioCtx();
        if (ctx.state === "suspended") {
          ctx.resume().catch(() => {});
        }
        bargeInCtxRef.current = ctx;
        const src = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        src.connect(analyser);

        const buf = new Uint8Array(analyser.frequencyBinCount);
        let sustainedFrames = 0;

        bargeInIntervalRef.current = setInterval(() => {
          if (cancelled) return;
          analyser.getByteFrequencyData(buf);
          let sum = 0;
          for (let i = 0; i < buf.length; i++) sum += buf[i];
          const avg = sum / buf.length;

          // Higher threshold (26) & 3 consecutive frames (~210ms) avoids echo bleed triggering false barge-in
          if (avg >= 26) {
            sustainedFrames += 1;
            if (sustainedFrames >= 3) {
              stopBargeInMonitor();
              startRecording();
            }
          } else {
            sustainedFrames = 0;
          }
        }, 70);
      } catch {
        // Ignore if mic busy
      }
    })();

    return () => {
      cancelled = true;
      stopBargeInMonitor();
    };
  }, [
    autoBargeIn,
    isPlayingSpeech,
    isRecording,
    isTranscribing,
    disabled,
    stopBargeInMonitor,
    startRecording,
  ]);

  // Hands-free continuous auto-listen when AI speech completes normally (NOT when paused or interrupted manually)
  useEffect(() => {
    const wasPlaying = prevIsPlayingSpeechRef.current;
    prevIsPlayingSpeechRef.current = isPlayingSpeech;

    if (wasPlaying && !isPlayingSpeech && !isSessionPaused) {
      if (!isBusyProcessing && !isTranscribing && !isGeneratingSpeech && !isRecording && !disabled) {
        const autoTimer = setTimeout(() => {
          if (
            !isSessionPausedRef.current &&
            !isBusyProcessing &&
            !isTranscribing &&
            !isPlayingSpeech &&
            !isGeneratingSpeech &&
            !isRecording
          ) {
            startRecording();
          }
        }, 180);
        return () => clearTimeout(autoTimer);
      }
    }
  }, [
    isSessionPaused,
    isPlayingSpeech,
    isBusyProcessing,
    isTranscribing,
    isGeneratingSpeech,
    isRecording,
    disabled,
    startRecording,
  ]);

  const cancelRecording = useCallback(() => {
    audioChunksRef.current = [];
    vadEngineRef.current.reset();
    accumulatedSpeechRef.current = "";
    manualSubmitRef.current = false;
    updateLiveTranscript("");
    cleanupResources();
    isRecordingRef.current = false;
    setIsRecording(false);
    onRecordingStateChange?.(false);
    setSpeechDetected(false);
    setSilenceCountdown(null);
    isStoppingRef.current = false;
  }, [cleanupResources, onRecordingStateChange, updateLiveTranscript]);

  // Immediately halt active mic capture & barge-in when session is temporarily paused
  useEffect(() => {
    if (isSessionPaused) {
      if (isRecordingRef.current || mediaRecorderRef.current) {
        cancelRecording();
      } else {
        stopBargeInMonitor();
      }
    }
  }, [isSessionPaused, cancelRecording, stopBargeInMonitor]);

  const handleMoreThinkingTime = () => {
    vadEngineRef.current.extendThinkingTime(3000);
    setSilenceCountdown(null);
  };

  const formatTime = (secs: number) => {
    const m = Math.floor(secs / 60);
    const s = secs % 60;
    return `${m}:${s < 10 ? "0" : ""}${s}`;
  };

  if (!isSupported) {
    return (
      <div className="w-full max-w-xl p-4 bg-amber-50 border border-amber-300 rounded-[12px] text-amber-900 text-sm font-mono text-center">
        Your browser does not support audio recording. Please use Google Chrome, Microsoft Edge, or Firefox.
      </div>
    );
  }

  const derivedState: AudioPipelineState =
    pipelineState ||
    (permissionError || recognitionError || audioError
      ? "ERROR"
      : isRecording
      ? "LISTENING"
      : isTranscribing || isBusyProcessing
      ? "PROCESSING"
      : isGeneratingSpeech
      ? "GENERATING"
      : isPlayingSpeech
      ? "SPEAKING"
      : "IDLE");

  const badgeInfo = STATE_BADGE_MAP[derivedState] || STATE_BADGE_MAP.IDLE;
  const resolvedRole = activeCharacter || (isProfessorMode ? "PROFESSOR" : "STUDENT");
  const roleMeta = ROLE_CONTEXT_META[resolvedRole];
  const displayedError = permissionError || recognitionError || audioError;
  const isLocked = disabled || isTranscribing;

  return (
    <div className="w-full max-w-xl flex flex-col items-center gap-3 px-4 select-none">
      {/* Unified Error Banner with Retry */}
      {displayedError && (
        <div className="w-full p-3 bg-rose-50 dark:bg-rose-950/40 border border-rose-300 dark:border-rose-800 rounded-[8px] text-rose-800 dark:text-rose-200 text-xs font-mono flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>{displayedError}</span>
          </div>
          <button
            type="button"
            onClick={() => {
              setPermissionError(null);
              setRecognitionError(null);
              onErrorStateChange?.(null);
              startRecording();
            }}
            className="inline-flex items-center gap-1 px-2 py-1 bg-white dark:bg-[#0E1A2B] border border-rose-300 dark:border-rose-700 rounded text-[10px] font-bold uppercase hover:bg-rose-100 cursor-pointer shrink-0"
          >
            <RefreshCw className="w-3 h-3" />
            Retry
          </button>
        </div>
      )}

      {/* Explicit State & Telemetry Strip */}
      <div className="w-full flex flex-wrap items-center justify-between gap-2 px-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <div
            data-testid="audio-pipeline-state"
            className={`inline-flex items-center gap-2 px-3 py-1 rounded-full border font-mono text-[11px] font-bold uppercase tracking-wider ${badgeInfo.badgeClass}`}
          >
            <span className={`w-2 h-2 rounded-full ${badgeInfo.dotClass}`} />
            <span>{badgeInfo.label}</span>
          </div>

          <div
            data-testid="audio-role-context"
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border font-mono text-[10px] font-bold uppercase tracking-wide transition-colors ${roleMeta.badgeClass}`}
          >
            <span className={`w-1.5 h-1.5 rounded-full ${roleMeta.dotClass}`} />
            <span>{roleMeta.label}</span>
          </div>
        </div>

        <div className="flex items-center gap-2 text-[10px] font-mono text-navy/60 dark:text-[#829AB1]">
          <span className="inline-flex items-center gap-1 px-2 py-0.5 bg-white dark:bg-[#0B1524] border border-fog dark:border-[#1E3652] rounded">
            <Radio className={`w-3 h-3 ${isRecording ? "text-emerald-500" : "text-slate-400"}`} />
            MIC: {isRecording ? "ACTIVE" : permissionError ? "BLOCKED" : "STANDBY"}
          </span>

          {ttsProvider && (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 bg-white dark:bg-[#0B1524] border border-fog dark:border-[#1E3652] rounded">
              <Volume2 className="w-3 h-3 text-cobalt" />
              VOICE: {ttsProvider === "elevenlabs" ? "ELEVENLABS" : "BROWSER"}
            </span>
          )}
        </div>
      </div>

      {/* Main Hands-Free Voice Pod */}
      <div className="w-full bg-white dark:bg-[#0B1524] border-2 border-navy dark:border-[#2F4D73] rounded-[16px] p-5 shadow-[4px_6px_0_0_#0F2B4A] dark:shadow-[4px_6px_0_0_#040910] flex flex-col items-center gap-4">
        {/* Top Controls: Pause Sensitivity + Barge-In Toggle */}
        <div className="w-full flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="uppercase font-bold text-navy/50 dark:text-[#829AB1] flex items-center gap-1">
              <Clock className="w-3 h-3" />
              Pause:
            </span>
            {(Object.keys(SILENCE_PRESETS) as SilencePresetId[]).map((presetKey) => {
              const p = SILENCE_PRESETS[presetKey];
              const active = silencePreset === presetKey;
              return (
                <button
                  key={presetKey}
                  type="button"
                  onClick={() => setSilencePreset(presetKey)}
                  className={`px-2 py-0.5 rounded-[4px] border transition-colors cursor-pointer ${
                    active
                      ? "bg-navy dark:bg-cobalt text-white border-navy dark:border-cobalt font-bold"
                      : "bg-ice/60 dark:bg-[#101F33] text-navy/60 dark:text-[#829AB1] border-fog dark:border-[#1E3652] hover:text-navy"
                  }`}
                >
                  {p.label}
                </button>
              );
            })}
          </div>

          <button
            type="button"
            onClick={() => setAutoBargeIn((v) => !v)}
            className={`px-2 py-0.5 rounded-[4px] border transition-colors cursor-pointer ${
              autoBargeIn
                ? "bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 border-emerald-300 dark:border-emerald-700 font-bold"
                : "bg-ice/60 dark:bg-[#101F33] text-navy/50 border-fog dark:border-[#1E3652]"
            }`}
            title="Automatically interrupt Curio if you start speaking"
          >
            Barge-In: {autoBargeIn ? "ON" : "OFF"}
          </button>
        </div>

        {/* Central Voice Action Button + Session Pause/Resume Button */}
        <div className="relative flex items-center justify-center gap-4">
          {isRecording && !isSessionPaused && (
            <div
              className={`absolute -inset-3 rounded-full border-2 transition-all pointer-events-none ${
                speechDetected
                  ? "border-emerald-500/80 animate-ping"
                  : "border-rose-500/60 animate-pulse"
              }`}
            />
          )}

          <button
            type="button"
            onClick={() => {
              if (isSessionPaused) {
                onTogglePause?.();
                return;
              }
              if (isRecording) {
                stopRecording(true);
              } else {
                startRecording();
              }
            }}
            disabled={isLocked && !isSessionPaused}
            className={`h-20 w-20 rounded-full flex items-center justify-center transition-all cursor-pointer shadow-[0_4px_0_0_#0F2B4A] dark:shadow-[0_4px_0_0_#040910] active:translate-y-[2px] active:shadow-none ${
              isSessionPaused
                ? "bg-amber-100 dark:bg-amber-950/50 text-amber-800 dark:text-amber-200 border-3 border-amber-500 hover:bg-emerald-50 dark:hover:bg-emerald-950/40"
                : isRecording
                ? speechDetected
                  ? "bg-emerald-600 text-white shadow-[0_0_30px_rgba(16,185,129,0.7)] border-3 border-emerald-700 animate-pulse"
                  : "bg-rose-600 text-white shadow-[0_0_24px_rgba(225,29,72,0.6)] border-3 border-rose-700"
                : isTranscribing
                ? "bg-amber-100 text-amber-700 border-3 border-amber-400"
                : isPlayingSpeech || isGeneratingSpeech
                ? "bg-gap-orange/15 text-gap-orange border-3 border-gap-orange hover:bg-gap-orange hover:text-white"
                : isBusyProcessing
                ? "bg-cobalt/10 dark:bg-cobalt/20 text-cobalt border-3 border-cobalt/40 hover:bg-cobalt/20"
                : "bg-white dark:bg-[#101F33] text-navy dark:text-[#F0F4F8] hover:text-cobalt dark:hover:text-cobalt hover:border-cobalt border-3 border-navy dark:border-[#2F4D73] hover:bg-ice/50 dark:hover:bg-[#162B47]"
            }`}
            title={
              isSessionPaused
                ? "Resume audio session"
                : isRecording
                ? "Finish speaking & submit answer now"
                : isPlayingSpeech || isGeneratingSpeech || isBusyProcessing
                ? "Interrupt Curio & speak now"
                : "Tap to speak your answer"
            }
            aria-label={
              isSessionPaused
                ? "Resume session"
                : isRecording
                ? "Finish speaking and send"
                : "Start speaking"
            }
          >
            {isSessionPaused ? (
              <Play className="w-8 h-8 fill-current ml-0.5" />
            ) : isTranscribing ? (
              <Loader2 className="w-8 h-8 animate-spin" />
            ) : isRecording ? (
              <Square className="w-8 h-8 fill-current" />
            ) : (
              <Mic className="w-9 h-9" />
            )}
          </button>

          {onTogglePause && (
            <button
              type="button"
              onClick={onTogglePause}
              data-testid="audio-pause-toggle"
              className={`h-11 px-3.5 rounded-full border-2 font-mono text-[11px] font-bold uppercase inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                isSessionPaused
                  ? "bg-emerald-600 text-white border-emerald-700 hover:bg-emerald-700"
                  : "bg-ice dark:bg-[#101F33] text-navy/75 dark:text-[#C5D0DE] border-fog dark:border-[#2F4D73] hover:border-amber-500 hover:text-amber-700 dark:hover:text-amber-300"
              }`}
              title={
                isSessionPaused
                  ? "Resume microphone & continue session"
                  : "Temporarily pause listening and AI speech"
              }
            >
              {isSessionPaused ? (
                <>
                  <Play className="w-3.5 h-3.5 fill-current" />
                  <span>Resume</span>
                </>
              ) : (
                <>
                  <Pause className="w-3.5 h-3.5" />
                  <span>Pause</span>
                </>
              )}
            </button>
          )}
        </div>

        {/* Dynamic Voice State Label + Prominent Interrupt Button */}
        <div className="text-center w-full">
          {isSessionPaused ? (
            <div className="flex flex-col items-center gap-1">
              <span className="font-mono text-xs font-bold uppercase tracking-wider text-amber-700 dark:text-amber-300">
                Session Paused · Mic Stopped
              </span>
              <span className="font-mono text-[11px] text-navy/60 dark:text-[#829AB1]">
                Tap Resume whenever you&apos;re ready to continue
              </span>
            </div>
          ) : isRecording ? (
            <div className="flex flex-col items-center gap-1.5">
              <div className="flex items-center gap-2">
                <span
                  className={`w-2.5 h-2.5 rounded-full ${
                    speechDetected
                      ? "bg-emerald-500 animate-ping"
                      : "bg-rose-600 animate-pulse"
                  }`}
                />
                <span className="font-mono text-sm font-bold text-navy dark:text-[#F0F4F8] tracking-wider">
                  {speechDetected ? "CAPTURING VOICE" : "LISTENING TO YOU..."} ({formatTime(recordingSeconds)})
                </span>
              </div>

              {silenceCountdown !== null && silenceCountdown > 0 ? (
                <div className="flex items-center gap-2">
                  <div className="inline-flex items-center gap-1.5 px-3 py-1 bg-amber-50 dark:bg-amber-950/40 border border-amber-300 dark:border-amber-800/60 rounded-full text-amber-900 dark:text-amber-200 font-mono text-xs font-semibold">
                    <span>Auto-sending in {silenceCountdown}s...</span>
                  </div>
                  <button
                    type="button"
                    onClick={handleMoreThinkingTime}
                    className="px-2.5 py-1 bg-white dark:bg-[#101F33] border border-fog dark:border-[#2F4D73] rounded-full text-[11px] font-mono font-bold text-cobalt hover:bg-ice cursor-pointer"
                  >
                    +3s pause
                  </button>
                </div>
              ) : (
                <span className="font-mono text-[11px] text-navy/60 dark:text-[#829AB1]">
                  Short pauses are ignored automatically · Tap ■ to submit manually
                </span>
              )}
            </div>
          ) : isTranscribing ? (
            <div className="flex items-center justify-center gap-2 text-amber-800 dark:text-amber-300">
              <Loader2 className="w-4 h-4 animate-spin text-amber-600 dark:text-amber-400" />
              <span className="font-mono text-xs font-bold uppercase tracking-wider">
                Finalizing speech transcript...
              </span>
            </div>
          ) : isPlayingSpeech || isGeneratingSpeech || isBusyProcessing ? (
            <div className="flex flex-col items-center gap-2">
              <div className="flex items-center justify-center gap-2 text-cobalt dark:text-blue-300 font-mono text-xs font-bold uppercase tracking-wider">
                {isGeneratingSpeech || isBusyProcessing ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
                )}
                <span>
                  {isGeneratingSpeech
                    ? "Synthesizing ElevenLabs voice..."
                    : isPlayingSpeech
                    ? "Curio is speaking..."
                    : "Evaluating explanation..."}
                </span>
              </div>
              <button
                type="button"
                onClick={startRecording}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-gap-orange text-white hover:bg-gap-orange/90 rounded-[6px] font-mono text-xs font-bold uppercase shadow-[0_2px_0_0_#C24E05] active:translate-y-[1px] active:shadow-none transition-all cursor-pointer"
              >
                <Hand className="w-3.5 h-3.5" />
                Interrupt & Speak
              </button>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-0.5">
              <span className="font-heading text-sm font-bold text-navy dark:text-[#F0F4F8]">
                {derivedState === "INTERRUPTED"
                  ? "Interrupted · Ready for your thought"
                  : "Hands-Free Voice Active"}
              </span>
              <span className="font-mono text-[11px] text-navy/50 dark:text-[#829AB1]">
                Speak naturally — auto-submits when you finish explaining
              </span>
            </div>
          )}
        </div>

        {/* Live Partial Transcript Preview (visual only; NEVER sent per chunk!) */}
        {(isRecording || isTranscribing) && liveTranscript && (
          <div className="w-full px-3.5 py-2.5 bg-ice/70 dark:bg-[#101F33] border border-fog dark:border-[#1E3652] rounded-[8px] text-left">
            <span className="font-mono text-[10px] uppercase font-bold text-cobalt block mb-1">
              LIVE TRANSCRIPT PREVIEW
            </span>
            <p className="font-sans text-xs md:text-sm text-navy dark:text-[#F0F4F8] leading-relaxed">
              &ldquo;{liveTranscript}&rdquo;
            </p>
          </div>
        )}

        {/* Live Audio Volume Visualizer + Manual Submit Button */}
        {isRecording && (
          <div className="w-full flex items-center justify-between gap-3 px-3 py-2 bg-ice/70 dark:bg-[#101F33] border border-fog dark:border-[#1E3652] rounded-[8px]">
            <div className="flex items-center gap-1">
              {[0.35, 0.6, 0.85, 0.5, 0.95, 0.7, 0.9, 0.55, 0.4].map((factor, idx) => (
                <span
                  key={idx}
                  className={`w-1 rounded-full transition-all duration-75 ${
                    speechDetected
                      ? "bg-emerald-500 shadow-[0_0_6px_rgba(16,185,129,0.5)]"
                      : "bg-cobalt/60 dark:bg-sky-400/60"
                  }`}
                  style={{ height: `${Math.max(5, volumeLevel * factor)}px` }}
                />
              ))}
              <span className="font-mono text-[11px] uppercase text-navy dark:text-[#F0F4F8] font-bold ml-1.5">
                {speechDetected ? "Speaking" : "Listening"}
              </span>
            </div>

            <button
              type="button"
              onClick={() => stopRecording(true)}
              className="px-3 py-1 bg-navy dark:bg-cobalt hover:bg-cobalt text-white font-mono text-[11px] font-bold uppercase rounded-[4px] transition-colors cursor-pointer"
            >
              Submit Answer →
            </button>
          </div>
        )}

        {/* Bottom Helper Controls */}
        <div className="flex items-center justify-between w-full pt-1">
          {isRecording ? (
            <button
              type="button"
              onClick={cancelRecording}
              className="inline-flex items-center gap-1 text-xs font-mono font-bold text-navy/50 dark:text-[#829AB1] hover:text-rose-600 dark:hover:text-rose-400 transition-colors cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
              Cancel recording
            </button>
          ) : (
            <div className="text-[11px] font-mono text-navy/40 dark:text-[#829AB1]/70">
              Hands-Free VAD · Safe Pause &amp; Barge-In
            </div>
          )}

          {isProfessorMode && onSkipQuestion && !isRecording && (
            <button
              type="button"
              onClick={onSkipQuestion}
              disabled={isLocked || isPlayingSpeech || isGeneratingSpeech || isBusyProcessing}
              className="inline-flex items-center gap-1.5 px-3 py-1 bg-ice dark:bg-[#101F33] hover:bg-fog/30 dark:hover:bg-[#162B47] text-navy/70 dark:text-[#F0F4F8]/70 hover:text-navy dark:hover:text-white text-xs font-mono font-bold rounded-[6px] border border-fog dark:border-[#1E3652] transition-colors disabled:opacity-40 cursor-pointer"
              title="Skip this question (counts as unanswered strike)"
            >
              <FastForward className="w-3 h-3 text-gap-orange" />
              Skip question
            </button>
          )}

          {!isProfessorMode && onRequestTeacherHelp && !isRecording && (
            <button
              type="button"
              onClick={onRequestTeacherHelp}
              disabled={isLocked || isBusyProcessing}
              className="inline-flex items-center gap-1.5 px-3 py-1 bg-gap-orange/10 hover:bg-gap-orange/20 text-gap-orange text-xs font-mono font-bold rounded-[6px] border border-gap-orange/30 transition-colors disabled:opacity-40 cursor-pointer"
              title="Switch to Ms. Clara (Teacher) to clarify the current concept"
            >
              <Hand className="w-3 h-3" />
              I&apos;m Stuck · Ask Teacher
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
