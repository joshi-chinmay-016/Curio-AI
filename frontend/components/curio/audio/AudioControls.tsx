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
import { TTSProviderType } from "@/types/speech";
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
  ttsProvider?: TTSProviderType | null;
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
  onVolumeLevelChange?: (volumeLevel: number) => void;
  studioTheme?: "default" | "cinema";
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
    label: "Leo · GenZ Peer",
    dotClass: "bg-cobalt",
    badgeClass:
      "bg-cobalt/10 dark:bg-cobalt/20 text-cobalt dark:text-sky-300 border-cobalt/30",
  },
  TEACHER: {
    label: "Ms. Clara · Lady Teacher",
    dotClass: "bg-gap-orange animate-pulse",
    badgeClass:
      "bg-gap-orange/15 text-gap-orange border-gap-orange/35",
  },
  PROFESSOR: {
    label: "Prof. Sterling · Strict Interviewer",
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
  onVolumeLevelChange,
  studioTheme = "default",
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
  const onVolumeLevelChangeRef = useRef(onVolumeLevelChange);
  onVolumeLevelChangeRef.current = onVolumeLevelChange;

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
      setVolumeLevel(0);
      onVolumeLevelChangeRef.current?.(0);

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
            const nextVol = Math.min(100, Math.round(avg * 2.6));
            setVolumeLevel(nextVol);
            onVolumeLevelChangeRef.current?.(nextVol);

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
    setVolumeLevel(0);
    onVolumeLevelChangeRef.current?.(0);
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
  const isCinema = studioTheme === "cinema";

  const cinemaStateBadgeClass: Record<AudioPipelineState, string> = {
    IDLE: "bg-white/[0.06] text-slate-200 border-white/15 backdrop-blur-md",
    LISTENING: "bg-emerald-500/15 text-emerald-200 border-emerald-400/40 backdrop-blur-md",
    PROCESSING: "bg-[#3A63FF]/20 text-sky-200 border-[#3A63FF]/45 backdrop-blur-md",
    GENERATING: "bg-indigo-500/20 text-indigo-200 border-indigo-400/40 backdrop-blur-md",
    SPEAKING: "bg-emerald-500/15 text-emerald-200 border-emerald-400/45 backdrop-blur-md",
    INTERRUPTED: "bg-[#FF6B1A]/20 text-amber-200 border-[#FF6B1A]/45 backdrop-blur-md",
    ERROR: "bg-rose-500/20 text-rose-200 border-rose-400/45 backdrop-blur-md",
  };

  const cinemaRoleBadgeClass: Record<"STUDENT" | "TEACHER" | "PROFESSOR", string> = {
    STUDENT: "bg-[#3A63FF]/15 text-sky-200 border-[#3A63FF]/40 backdrop-blur-md",
    TEACHER: "bg-[#FF6B1A]/15 text-amber-200 border-[#FF6B1A]/40 backdrop-blur-md",
    PROFESSOR: "bg-slate-400/15 text-amber-100 border-amber-300/30 backdrop-blur-md",
  };

  return (
    <div className="w-full max-w-xl flex flex-col items-center gap-3 px-4 select-none">
      {/* Unified Error Banner with Retry */}
      {displayedError && (
        <div
          className={`w-full p-3 rounded-[10px] text-xs font-mono flex items-center justify-between gap-2 ${
            isCinema
              ? "bg-rose-950/60 border border-rose-500/40 text-rose-200 backdrop-blur-md"
              : "bg-rose-50 dark:bg-rose-950/40 border border-rose-300 dark:border-rose-800 text-rose-800 dark:text-rose-200"
          }`}
        >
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
            className={`inline-flex items-center gap-1 px-2 py-1 rounded text-[10px] font-bold uppercase cursor-pointer shrink-0 ${
              isCinema
                ? "bg-white/10 border border-rose-400/40 text-rose-100 hover:bg-white/20"
                : "bg-white dark:bg-[#0E1A2B] border border-rose-300 dark:border-rose-700 hover:bg-rose-100"
            }`}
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
            className={`inline-flex items-center gap-2 px-3 py-1 rounded-full border font-mono text-[11px] font-bold uppercase tracking-wider ${
              isCinema ? cinemaStateBadgeClass[derivedState] : badgeInfo.badgeClass
            }`}
          >
            <span className={`w-2 h-2 rounded-full ${badgeInfo.dotClass}`} />
            <span>{badgeInfo.label}</span>
          </div>

          <div
            data-testid="audio-role-context"
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border font-mono text-[10px] font-bold uppercase tracking-wide transition-colors ${
              isCinema ? cinemaRoleBadgeClass[resolvedRole] : roleMeta.badgeClass
            }`}
          >
            <span className={`w-1.5 h-1.5 rounded-full ${roleMeta.dotClass}`} />
            <span>{roleMeta.label}</span>
          </div>
        </div>

        <div
          className={`flex items-center gap-2 text-[10px] font-mono ${
            isCinema ? "text-slate-300" : "text-navy/60 dark:text-[#829AB1]"
          }`}
        >
          <span
            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded border ${
              isCinema
                ? "bg-white/[0.05] border-white/10 text-slate-300 backdrop-blur-md"
                : "bg-white dark:bg-[#0B1524] border-fog dark:border-[#1E3652]"
            }`}
          >
            <Radio className={`w-3 h-3 ${isRecording ? "text-emerald-400" : "text-slate-400"}`} />
            MIC: {isRecording ? "ACTIVE" : permissionError ? "BLOCKED" : "STANDBY"}
          </span>

          {ttsProvider && (
            <span
              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded border ${
                isCinema
                  ? "bg-white/[0.05] border-white/10 text-slate-300 backdrop-blur-md"
                  : "bg-white dark:bg-[#0B1524] border-fog dark:border-[#1E3652]"
              }`}
            >
              <Volume2 className="w-3 h-3 text-[#3A63FF]" />
              VOICE:{" "}
              {ttsProvider === "groq-orpheus"
                ? "ORPHEUS"
                : ttsProvider === "edge-tts"
                ? "INDIAN NEURAL"
                : ttsProvider === "sarvam"
                ? "SARVAM"
                : ttsProvider === "elevenlabs"
                ? "ELEVENLABS"
                : "BROWSER"}
            </span>
          )}
        </div>
      </div>

      {/* Main Hands-Free Voice Pod */}
      <div
        className={`w-full flex flex-col items-center gap-4 transition-all duration-500 ${
          isCinema
            ? "bg-gradient-to-b from-[#071222]/90 via-[#081529]/90 to-[#06101E]/95 border border-white/15 rounded-[24px] p-5 shadow-[0_24px_65px_-16px_rgba(0,0,0,0.9),0_0_45px_-18px_rgba(58,99,255,0.28)] backdrop-blur-xl text-slate-100"
            : "bg-white dark:bg-[#0B1524] border-2 border-navy dark:border-[#2F4D73] rounded-[16px] p-5 shadow-[4px_6px_0_0_#0F2B4A] dark:shadow-[4px_6px_0_0_#040910]"
        }`}
      >
        {/* Top Controls: Pause Sensitivity + Barge-In Toggle */}
        <div className="w-full flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span
              className={`uppercase font-bold flex items-center gap-1 ${
                isCinema ? "text-slate-400" : "text-navy/50 dark:text-[#829AB1]"
              }`}
            >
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
                    isCinema
                      ? active
                        ? "bg-[#3A63FF] text-white border-[#3A63FF] font-bold shadow-[0_0_12px_rgba(58,99,255,0.4)]"
                        : "bg-white/[0.05] text-slate-300 border-white/10 hover:text-white hover:bg-white/10"
                      : active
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
              isCinema
                ? autoBargeIn
                  ? "bg-emerald-500/15 text-emerald-200 border-emerald-400/40 font-bold"
                  : "bg-white/[0.05] text-slate-400 border-white/10"
                : autoBargeIn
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
            className={`h-20 w-20 rounded-full flex items-center justify-center transition-all cursor-pointer active:translate-y-[2px] ${
              isCinema
                ? isSessionPaused
                  ? "bg-amber-500/20 text-amber-200 border-2 border-amber-400/60 shadow-[0_0_25px_rgba(245,158,11,0.3)] hover:bg-emerald-500/25 hover:border-emerald-400"
                  : isRecording
                  ? speechDetected
                    ? "bg-emerald-500 text-white shadow-[0_0_34px_rgba(16,185,129,0.75)] border-2 border-emerald-300 animate-pulse"
                    : "bg-rose-600 text-white shadow-[0_0_30px_rgba(244,63,94,0.65)] border-2 border-rose-400"
                  : isTranscribing
                  ? "bg-amber-500/20 text-amber-200 border-2 border-amber-400/60"
                  : isPlayingSpeech || isGeneratingSpeech
                  ? "bg-[#FF6B1A]/20 text-amber-200 border-2 border-[#FF6B1A]/70 shadow-[0_0_24px_rgba(255,107,26,0.35)] hover:bg-[#FF6B1A] hover:text-white"
                  : isBusyProcessing
                  ? "bg-[#3A63FF]/25 text-sky-200 border-2 border-[#3A63FF]/60 shadow-[0_0_22px_rgba(58,99,255,0.35)]"
                  : "bg-[#0D1E38] text-white border-2 border-white/25 shadow-[0_8px_28px_rgba(0,0,0,0.6),0_0_24px_rgba(58,99,255,0.28)] hover:border-sky-400 hover:shadow-[0_0_32px_rgba(58,99,255,0.5)]"
                : `shadow-[0_4px_0_0_#0F2B4A] dark:shadow-[0_4px_0_0_#040910] active:shadow-none ${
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
                  }`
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
              className={`h-11 px-3.5 rounded-full border font-mono text-[11px] font-bold uppercase inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                isCinema
                  ? isSessionPaused
                    ? "bg-emerald-500 text-white border-emerald-400 hover:bg-emerald-600 shadow-[0_0_18px_rgba(16,185,129,0.4)]"
                    : "bg-white/[0.06] text-slate-200 border-white/15 hover:border-amber-400/60 hover:text-amber-200"
                  : isSessionPaused
                  ? "bg-emerald-600 text-white border-emerald-700 border-2 hover:bg-emerald-700"
                  : "bg-ice dark:bg-[#101F33] text-navy/75 dark:text-[#C5D0DE] border-2 border-fog dark:border-[#2F4D73] hover:border-amber-500 hover:text-amber-700 dark:hover:text-amber-300"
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
              <span
                className={`font-mono text-xs font-bold uppercase tracking-wider ${
                  isCinema ? "text-amber-300" : "text-amber-700 dark:text-amber-300"
                }`}
              >
                Session Paused · Mic Stopped
              </span>
              <span
                className={`font-mono text-[11px] ${
                  isCinema ? "text-slate-400" : "text-navy/60 dark:text-[#829AB1]"
                }`}
              >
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
                <span
                  className={`font-mono text-sm font-bold tracking-wider ${
                    isCinema ? "text-white" : "text-navy dark:text-[#F0F4F8]"
                  }`}
                >
                  {speechDetected ? "CAPTURING VOICE" : "LISTENING TO YOU..."} ({formatTime(recordingSeconds)})
                </span>
              </div>

              {silenceCountdown !== null && silenceCountdown > 0 ? (
                <div className="flex items-center gap-2">
                  <div
                    className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full border font-mono text-xs font-semibold ${
                      isCinema
                        ? "bg-amber-500/15 border-amber-400/40 text-amber-200"
                        : "bg-amber-50 dark:bg-amber-950/40 border-amber-300 dark:border-amber-800/60 text-amber-900 dark:text-amber-200"
                    }`}
                  >
                    <span>Auto-sending in {silenceCountdown}s...</span>
                  </div>
                  <button
                    type="button"
                    onClick={handleMoreThinkingTime}
                    className={`px-2.5 py-1 rounded-full border text-[11px] font-mono font-bold cursor-pointer ${
                      isCinema
                        ? "bg-white/10 border-white/15 text-sky-300 hover:bg-white/15"
                        : "bg-white dark:bg-[#101F33] border-fog dark:border-[#2F4D73] text-cobalt hover:bg-ice"
                    }`}
                  >
                    +3s pause
                  </button>
                </div>
              ) : (
                <span
                  className={`font-mono text-[11px] ${
                    isCinema ? "text-slate-400" : "text-navy/60 dark:text-[#829AB1]"
                  }`}
                >
                  Short pauses are ignored automatically · Tap ■ to submit manually
                </span>
              )}
            </div>
          ) : isTranscribing ? (
            <div
              className={`flex items-center justify-center gap-2 ${
                isCinema ? "text-amber-200" : "text-amber-800 dark:text-amber-300"
              }`}
            >
              <Loader2 className="w-4 h-4 animate-spin text-amber-400" />
              <span className="font-mono text-xs font-bold uppercase tracking-wider">
                Finalizing speech transcript...
              </span>
            </div>
          ) : isPlayingSpeech || isGeneratingSpeech || isBusyProcessing ? (
            <div className="flex flex-col items-center gap-2">
              <div
                className={`flex items-center justify-center gap-2 font-mono text-xs font-bold uppercase tracking-wider ${
                  isCinema ? "text-sky-300" : "text-cobalt dark:text-blue-300"
                }`}
              >
                {isGeneratingSpeech || isBusyProcessing ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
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
                className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-[#FF6B1A] text-white hover:bg-[#FF6B1A]/90 rounded-[6px] font-mono text-xs font-bold uppercase shadow-[0_2px_0_0_#C24E05] active:translate-y-[1px] active:shadow-none transition-all cursor-pointer"
              >
                <Hand className="w-3.5 h-3.5" />
                Interrupt & Speak
              </button>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-0.5">
              <span
                className={`font-heading text-sm font-bold ${
                  isCinema ? "text-white" : "text-navy dark:text-[#F0F4F8]"
                }`}
              >
                {derivedState === "INTERRUPTED"
                  ? "Interrupted · Ready for your thought"
                  : "Hands-Free Voice Active"}
              </span>
              <span
                className={`font-mono text-[11px] ${
                  isCinema ? "text-slate-400" : "text-navy/50 dark:text-[#829AB1]"
                }`}
              >
                Speak naturally — auto-submits when you finish explaining
              </span>
            </div>
          )}
        </div>

        {/* Live Partial Transcript Preview (visual only; NEVER sent per chunk!) */}
        {(isRecording || isTranscribing) && liveTranscript && (
          <div
            className={`w-full px-3.5 py-2.5 rounded-[10px] border text-left ${
              isCinema
                ? "bg-white/[0.05] border-white/12 text-slate-100 backdrop-blur-md"
                : "bg-ice/70 dark:bg-[#101F33] border-fog dark:border-[#1E3652]"
            }`}
          >
            <span className="font-mono text-[10px] uppercase font-bold text-sky-400 block mb-1">
              LIVE TRANSCRIPT PREVIEW
            </span>
            <p
              className={`font-sans text-xs md:text-sm leading-relaxed ${
                isCinema ? "text-slate-100" : "text-navy dark:text-[#F0F4F8]"
              }`}
            >
              &ldquo;{liveTranscript}&rdquo;
            </p>
          </div>
        )}

        {/* Live Audio Volume Visualizer + Manual Submit Button */}
        {isRecording && (
          <div
            className={`w-full flex items-center justify-between gap-3 px-3 py-2 rounded-[10px] border ${
              isCinema
                ? "bg-white/[0.05] border-white/12"
                : "bg-ice/70 dark:bg-[#101F33] border-fog dark:border-[#1E3652]"
            }`}
          >
            <div className="flex items-center gap-1">
              {[0.35, 0.6, 0.85, 0.5, 0.95, 0.7, 0.9, 0.55, 0.4].map((factor, idx) => (
                <span
                  key={idx}
                  className={`w-1 rounded-full transition-all duration-75 ${
                    speechDetected
                      ? "bg-emerald-400 shadow-[0_0_8px_rgba(16,185,129,0.65)]"
                      : "bg-sky-400/70"
                  }`}
                  style={{ height: `${Math.max(5, volumeLevel * factor)}px` }}
                />
              ))}
              <span
                className={`font-mono text-[11px] uppercase font-bold ml-1.5 ${
                  isCinema ? "text-slate-100" : "text-navy dark:text-[#F0F4F8]"
                }`}
              >
                {speechDetected ? "Speaking" : "Listening"}
              </span>
            </div>

            <button
              type="button"
              onClick={() => stopRecording(true)}
              className="px-3 py-1 bg-[#3A63FF] hover:bg-[#3A63FF]/90 text-white font-mono text-[11px] font-bold uppercase rounded-[6px] transition-colors cursor-pointer"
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
              className={`inline-flex items-center gap-1 text-xs font-mono font-bold transition-colors cursor-pointer ${
                isCinema
                  ? "text-slate-400 hover:text-rose-400"
                  : "text-navy/50 dark:text-[#829AB1] hover:text-rose-600 dark:hover:text-rose-400"
              }`}
            >
              <X className="w-3.5 h-3.5" />
              Cancel recording
            </button>
          ) : (
            <div
              className={`text-[11px] font-mono ${
                isCinema ? "text-slate-400" : "text-navy/40 dark:text-[#829AB1]/70"
              }`}
            >
              Hands-Free VAD · Safe Pause &amp; Barge-In
            </div>
          )}

          {isProfessorMode && onSkipQuestion && !isRecording && (
            <button
              type="button"
              onClick={onSkipQuestion}
              disabled={isLocked || isPlayingSpeech || isGeneratingSpeech || isBusyProcessing}
              className={`inline-flex items-center gap-1.5 px-3 py-1 text-xs font-mono font-bold rounded-[6px] border transition-colors disabled:opacity-40 cursor-pointer ${
                isCinema
                  ? "bg-white/[0.06] hover:bg-white/12 text-slate-200 border-white/15"
                  : "bg-ice dark:bg-[#101F33] hover:bg-fog/30 dark:hover:bg-[#162B47] text-navy/70 dark:text-[#F0F4F8]/70 hover:text-navy dark:hover:text-white border-fog dark:border-[#1E3652]"
              }`}
              title="Skip this question (counts as unanswered strike)"
            >
              <FastForward className="w-3 h-3 text-[#FF6B1A]" />
              Skip question
            </button>
          )}

          {!isProfessorMode && onRequestTeacherHelp && !isRecording && (
            <button
              type="button"
              onClick={onRequestTeacherHelp}
              disabled={isLocked || isBusyProcessing}
              className="inline-flex items-center gap-1.5 px-3 py-1 bg-[#FF6B1A]/15 hover:bg-[#FF6B1A]/25 text-[#FF8A47] text-xs font-mono font-bold rounded-[6px] border border-[#FF6B1A]/35 transition-colors disabled:opacity-40 cursor-pointer"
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
