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
} from "lucide-react";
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
} from "@/services/voiceTurnEngine";
import { curioToast } from "@/components/curio/CurioToast";

export interface AudioControlsProps {
  onSendAnswer: (text: string) => Promise<void>;
  onSkipQuestion?: () => void;
  onInterruptSpeech?: () => void;
  isBusyProcessing?: boolean;
  isGeneratingSpeech?: boolean;
  isPlayingSpeech?: boolean;
  isProfessorMode?: boolean;
  disabled?: boolean;
  language?: string;
  onRecordingStateChange?: (isRecording: boolean) => void;
  onTranscribingStateChange?: (isTranscribing: boolean) => void;
  onLiveTranscriptChange?: (transcript: string) => void;
  onErrorStateChange?: (errorMsg: string | null) => void;
}

export function AudioControls({
  onSendAnswer,
  onSkipQuestion,
  onInterruptSpeech,
  isBusyProcessing = false,
  isGeneratingSpeech = false,
  isPlayingSpeech = false,
  isProfessorMode = false,
  disabled = false,
  language = "en-IN",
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
  const isStoppingRef = useRef<boolean>(false);
  const prevIsPlayingSpeechRef = useRef<boolean>(false);
  const liveTranscriptRef = useRef<string>("");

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

  const cleanupResources = useCallback(() => {
    stopSpeechRecognition();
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
  }, [stopSpeechRecognition]);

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

  const stopRecording = useCallback(() => {
    if (isStoppingRef.current) return;
    isStoppingRef.current = true;

    if (vadIntervalRef.current) {
      clearInterval(vadIntervalRef.current);
      vadIntervalRef.current = null;
    }
    stopSpeechRecognition();

    if (mediaRecorderRef.current && mediaRecorderRef.current.state === "recording") {
      try {
        mediaRecorderRef.current.stop();
      } catch (err) {
        console.warn("Error stopping media recorder:", err);
      }
    }
    setIsRecording(false);
    onRecordingStateChange?.(false);
    setSpeechDetected(false);
    setSilenceCountdown(null);
  }, [onRecordingStateChange, stopSpeechRecognition]);

  // Optional parallel Web Speech API interim captions for real-time visual feedback ONLY.
  // Never sends partial transcripts to the evaluator!
  const startLivePartialRecognition = useCallback(
    (langCode: string) => {
      if (typeof window === "undefined") return;
      const SpeechRec =
        (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
      if (!SpeechRec) return;

      try {
        const recognition = new SpeechRec();
        recognition.continuous = true;
        recognition.interimResults = true;
        recognition.lang = langCode || "en-IN";

        let finalizedChunks = "";
        recognition.onresult = (event: any) => {
          let interim = "";
          for (let i = event.resultIndex; i < event.results.length; i++) {
            const res = event.results[i];
            if (res.isFinal) {
              finalizedChunks += (finalizedChunks ? " " : "") + res[0].transcript.trim();
            } else {
              interim += res[0].transcript;
            }
          }
          const combined = [finalizedChunks, interim.trim()].filter(Boolean).join(" ").trim();
          if (combined) {
            updateLiveTranscript(combined);
          }
        };

        recognition.onerror = () => {
          // Silently degrade; backend Whisper/Scribe still transcribes MediaRecorder audio reliably.
        };

        recognition.start();
        speechRecRef.current = recognition;
      } catch {
        // Ignore if browser SpeechRecognition fails to initialize
      }
    },
    [updateLiveTranscript]
  );

  const startRecording = useCallback(async () => {
    if (disabled || isBusyProcessing || isTranscribing || isGeneratingSpeech) return;
    if (isRecording) return;

    // Support direct interruption if student clicks Speak while AI is playing
    if (isPlayingSpeech) {
      onInterruptSpeech?.();
    }

    setPermissionError(null);
    setRecognitionError(null);
    onErrorStateChange?.(null);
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
      streamRef.current = stream;

      // Start progressive visual captions in parallel when browser supports it
      startLivePartialRecognition(language);

      // Initialize Web Audio API Analyser + Adaptive VAD Engine
      try {
        const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
        if (AudioCtx) {
          const audioCtx = new AudioCtx();
          audioContextRef.current = audioCtx;
          const sourceNode = audioCtx.createMediaStreamSource(stream);
          const analyser = audioCtx.createAnalyser();
          analyser.fftSize = 256;
          sourceNode.connect(analyser);

          const bufferLength = analyser.frequencyBinCount;
          const dataArray = new Uint8Array(bufferLength);

          vadIntervalRef.current = setInterval(() => {
            if (!analyser || isStoppingRef.current) return;
            analyser.getByteFrequencyData(dataArray);
            let sum = 0;
            for (let i = 0; i < bufferLength; i++) {
              sum += dataArray[i];
            }
            const avg = sum / bufferLength;
            setVolumeLevel(Math.min(100, Math.round(avg * 2.8)));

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
              stopRecording();
            }
          }, 70);
        }
      } catch (audioErr) {
        console.warn("Web Audio Analyser not available:", audioErr);
      }

      // MediaRecorder captures full-fidelity audio for reliable finalized STT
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
        const hadSpoken = vadEngineRef.current.getHasSpoken();
        const fallbackBrowserTranscript = liveTranscriptRef.current.trim();
        cleanupResources();

        const audioBlob = new Blob(audioChunksRef.current, {
          type: mimeType || "audio/webm",
        });

        // If user never spoke and audio is trivial, dismiss cleanly without spurious STT call
        if (audioBlob.size === 0 || (!hadSpoken && !fallbackBrowserTranscript)) {
          setIsTranscribing(false);
          onTranscribingStateChange?.(false);
          isStoppingRef.current = false;
          return;
        }

        setIsTranscribing(true);
        onTranscribingStateChange?.(true);

        try {
          let ext = ".webm";
          if ((mimeType || "").includes("ogg")) ext = ".ogg";
          else if ((mimeType || "").includes("wav")) ext = ".wav";
          else if ((mimeType || "").includes("mp4")) ext = ".mp4";

          const res = await transcribeAudio(audioBlob, `recording${ext}`, language);
          const finalizedText = (res.text || fallbackBrowserTranscript || "").trim();

          if (finalizedText.length > 0) {
            if (duplicateGuardRef.current.canSubmit(finalizedText)) {
              duplicateGuardRef.current.markSubmitting(finalizedText);
              updateLiveTranscript(finalizedText);
              try {
                await onSendAnswer(finalizedText);
              } finally {
                duplicateGuardRef.current.markFinished();
              }
            }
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
      setIsRecording(true);
      onRecordingStateChange?.(true);

      setRecordingSeconds(0);
      timerRef.current = setInterval(() => {
        setRecordingSeconds((prev) => {
          const next = prev + 1;
          // Auto-finalize cleanly near 5-minute ceiling
          if (next >= 295) {
            stopRecording();
          }
          return next;
        });
      }, 1000);
    } catch (err: any) {
      console.error("Microphone access error:", err);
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
    isBusyProcessing,
    isTranscribing,
    isGeneratingSpeech,
    isPlayingSpeech,
    isRecording,
    language,
    cleanupResources,
    onErrorStateChange,
    onInterruptSpeech,
    onRecordingStateChange,
    onTranscribingStateChange,
    onSendAnswer,
    startLivePartialRecognition,
    stopRecording,
    updateLiveTranscript,
  ]);

  // Hands-free continuous auto-listen: When AI finishes speaking, automatically open mic
  useEffect(() => {
    if (prevIsPlayingSpeechRef.current && !isPlayingSpeech) {
      if (!isBusyProcessing && !isTranscribing && !isGeneratingSpeech && !disabled) {
        const autoTimer = setTimeout(() => {
          if (!isBusyProcessing && !isTranscribing && !isPlayingSpeech && !isGeneratingSpeech) {
            startRecording();
          }
        }, 450);
        return () => clearTimeout(autoTimer);
      }
    }
    prevIsPlayingSpeechRef.current = isPlayingSpeech;
  }, [
    isPlayingSpeech,
    isBusyProcessing,
    isTranscribing,
    isGeneratingSpeech,
    disabled,
    startRecording,
  ]);

  const cancelRecording = () => {
    audioChunksRef.current = [];
    vadEngineRef.current.reset();
    updateLiveTranscript("");
    cleanupResources();
    setIsRecording(false);
    onRecordingStateChange?.(false);
    setSpeechDetected(false);
    setSilenceCountdown(null);
    isStoppingRef.current = false;
  };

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

  const isLocked = disabled || isBusyProcessing || isTranscribing || isGeneratingSpeech;

  return (
    <div className="w-full max-w-xl flex flex-col items-center gap-3 px-4 select-none">
      {/* Microphone Permission or Recognition Error */}
      {(permissionError || recognitionError) && (
        <div className="w-full p-3 bg-rose-50 dark:bg-rose-950/40 border border-rose-300 dark:border-rose-800 rounded-[8px] text-rose-800 dark:text-rose-200 text-xs font-mono flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>{permissionError || recognitionError}</span>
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

      {/* Main Hands-Free Voice Pod */}
      <div className="w-full bg-white dark:bg-[#0B1524] border-2 border-navy dark:border-[#2F4D73] rounded-[16px] p-5 shadow-[4px_6px_0_0_#0F2B4A] dark:shadow-[4px_6px_0_0_#040910] flex flex-col items-center gap-4">
        {/* Top Row: Pause Sensitivity Selector */}
        <div className="w-full flex items-center justify-between gap-2 text-[10px] font-mono">
          <span className="uppercase font-bold text-navy/50 dark:text-[#829AB1] flex items-center gap-1">
            <Clock className="w-3 h-3" />
            End-of-Turn Pause:
          </span>
          <div className="flex items-center gap-1">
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
        </div>

        {/* Central Giant Voice Action Button */}
        <div className="relative">
          {isRecording && (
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
            onClick={isRecording ? stopRecording : startRecording}
            disabled={isLocked && !isRecording}
            className={`h-20 w-20 rounded-full flex items-center justify-center transition-all cursor-pointer shadow-[0_4px_0_0_#0F2B4A] dark:shadow-[0_4px_0_0_#040910] active:translate-y-[2px] active:shadow-none ${
              isRecording
                ? speechDetected
                  ? "bg-emerald-600 text-white shadow-[0_0_30px_rgba(16,185,129,0.7)] border-3 border-emerald-700 animate-pulse"
                  : "bg-rose-600 text-white shadow-[0_0_24px_rgba(225,29,72,0.6)] border-3 border-rose-700"
                : isTranscribing
                ? "bg-amber-100 text-amber-700 border-3 border-amber-400"
                : isGeneratingSpeech
                ? "bg-cobalt/15 text-cobalt border-3 border-cobalt/40 opacity-80 cursor-not-allowed"
                : isPlayingSpeech
                ? "bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 border-3 border-emerald-400 hover:bg-emerald-100"
                : isBusyProcessing
                ? "bg-cobalt/10 dark:bg-cobalt/20 text-cobalt border-3 border-cobalt/30 opacity-60 cursor-not-allowed"
                : "bg-white dark:bg-[#101F33] text-navy dark:text-[#F0F4F8] hover:text-cobalt dark:hover:text-cobalt hover:border-cobalt border-3 border-navy dark:border-[#2F4D73] hover:bg-ice/50 dark:hover:bg-[#162B47]"
            }`}
            title={
              isRecording
                ? "Finish speaking & submit answer now"
                : isPlayingSpeech
                ? "Interrupt AI & start speaking"
                : isGeneratingSpeech
                ? "Generating spoken response..."
                : isBusyProcessing
                ? "Evaluating your explanation..."
                : "Tap to speak your answer"
            }
            aria-label={isRecording ? "Finish speaking and send" : "Start speaking"}
          >
            {isTranscribing || isGeneratingSpeech ? (
              <Loader2 className="w-8 h-8 animate-spin" />
            ) : isRecording ? (
              <Square className="w-8 h-8 fill-current" />
            ) : (
              <Mic className="w-9 h-9" />
            )}
          </button>
        </div>

        {/* Dynamic Voice State Label */}
        <div className="text-center w-full">
          {isRecording ? (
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
          ) : isGeneratingSpeech ? (
            <div className="flex items-center justify-center gap-2 text-cobalt dark:text-blue-400">
              <Loader2 className="w-4 h-4 animate-spin" />
              <span className="font-mono text-xs font-bold uppercase tracking-wider">
                Generating ElevenLabs voice...
              </span>
            </div>
          ) : isPlayingSpeech ? (
            <div className="flex items-center justify-center gap-2 text-emerald-700 dark:text-emerald-300 font-mono text-xs font-bold uppercase tracking-wider">
              <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
              Speaking (Tap Mic anytime to interrupt)
            </div>
          ) : isBusyProcessing ? (
            <div className="flex items-center justify-center gap-2 text-cobalt dark:text-blue-400 font-mono text-xs font-bold uppercase tracking-wider">
              <Loader2 className="w-3.5 h-3.5 animate-spin text-cobalt dark:text-blue-400" />
              Evaluating explanation & pedagogical state...
            </div>
          ) : (
            <div className="flex flex-col items-center gap-0.5">
              <span className="font-heading text-sm font-bold text-navy dark:text-[#F0F4F8]">
                Hands-Free Voice Active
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

        {/* Live Audio Volume Visualizer + Manual Submit Button during active recording */}
        {isRecording && (
          <div className="w-full flex items-center justify-between gap-3 px-3 py-2 bg-ice/70 dark:bg-[#101F33] border border-fog dark:border-[#1E3652] rounded-[8px]">
            <div className="flex items-center gap-1.5">
              {[0.4, 0.7, 0.5, 0.9, 0.6, 0.4].map((factor, idx) => (
                <span
                  key={idx}
                  className="w-1.5 bg-emerald-500 rounded-full transition-all duration-75"
                  style={{ height: `${Math.max(6, volumeLevel * factor)}px` }}
                />
              ))}
              <span className="font-mono text-[11px] uppercase text-navy dark:text-[#F0F4F8] font-bold ml-1.5">
                {speechDetected ? "Speaking" : "Listening"}
              </span>
            </div>

            <button
              type="button"
              onClick={stopRecording}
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
              Hands-Free VAD · Safe Pause Tolerance
            </div>
          )}

          {isProfessorMode && onSkipQuestion && !isRecording && (
            <button
              type="button"
              onClick={onSkipQuestion}
              disabled={isLocked || isPlayingSpeech}
              className="inline-flex items-center gap-1.5 px-3 py-1 bg-ice dark:bg-[#101F33] hover:bg-fog/30 dark:hover:bg-[#162B47] text-navy/70 dark:text-[#F0F4F8]/70 hover:text-navy dark:hover:text-white text-xs font-mono font-bold rounded-[6px] border border-fog dark:border-[#1E3652] transition-colors disabled:opacity-40 cursor-pointer"
              title="Skip this question (counts as unanswered strike)"
            >
              <FastForward className="w-3 h-3 text-gap-orange" />
              Skip question
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
