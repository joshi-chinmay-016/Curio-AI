"use client";

import React, { memo, useMemo, useState } from "react";
import {
  CharacterId,
  PerformanceState,
} from "@/types/performanceEngine";
import { CharacterTransition } from "./CharacterTransition";
import {
  CinematicVoiceOrb,
  VoiceOrbState,
} from "@/components/curio/audio/CinematicVoiceOrb";
import { Volume2, VolumeX, RotateCcw, Sparkles, Eye } from "lucide-react";

export interface CharacterStageProps {
  character: CharacterId;
  performanceState: PerformanceState;
  prefersReducedMotion?: boolean;
  isPlayingSpeech?: boolean;
  captionText?: string;
  spokenCharIndex?: number;
  statusLabel?: string;
  clipboardMark?: "none" | "check" | "cross" | "in-progress";
  onStopSpeech?: () => void;
  onReplaySpeech?: () => void;
  audioLevel?: number;
  isSessionPaused?: boolean;
  activeConcept?: string;
}

interface PersonaTheme {
  name: string;
  rolePill: string;
  badgeClass: string;
  rimGradient: string;
  stageGlow: string;
  spotlightClass: string;
  dotColor: string;
}

const PERSONA_THEMES: Record<CharacterId, PersonaTheme> = {
  STUDENT: {
    name: "Leo",
    rolePill: "Leo · GenZ Peer",
    badgeClass:
      "bg-[#3A63FF]/15 text-sky-200 border-[#3A63FF]/40 shadow-[0_0_18px_rgba(58,99,255,0.22)]",
    rimGradient:
      "from-[#3A63FF]/50 via-cyan-400/25 to-indigo-500/40",
    stageGlow:
      "shadow-[0_24px_70px_-15px_rgba(4,10,20,0.95),0_0_55px_-12px_rgba(58,99,255,0.35)]",
    spotlightClass: "bg-[radial-gradient(circle_at_50%_42%,rgba(58,99,255,0.22),transparent_68%)]",
    dotColor: "bg-[#3A63FF]",
  },
  TEACHER: {
    name: "Ms. Clara",
    rolePill: "Ms. Clara · Lady Teacher",
    badgeClass:
      "bg-[#FF6B1A]/15 text-amber-200 border-[#FF6B1A]/40 shadow-[0_0_18px_rgba(255,107,26,0.24)]",
    rimGradient:
      "from-[#FF6B1A]/55 via-amber-400/25 to-orange-500/40",
    stageGlow:
      "shadow-[0_24px_70px_-15px_rgba(4,10,20,0.95),0_0_55px_-12px_rgba(255,107,26,0.32)]",
    spotlightClass: "bg-[radial-gradient(circle_at_50%_42%,rgba(255,107,26,0.2),transparent_68%)]",
    dotColor: "bg-[#FF6B1A]",
  },
  PROFESSOR: {
    name: "Prof. Sterling",
    rolePill: "Prof. Sterling · Strict Interviewer",
    badgeClass:
      "bg-slate-400/15 text-amber-100 border-amber-300/30 shadow-[0_0_18px_rgba(148,163,184,0.2)]",
    rimGradient:
      "from-slate-300/40 via-amber-300/25 to-slate-500/40",
    stageGlow:
      "shadow-[0_24px_70px_-15px_rgba(4,10,20,0.95),0_0_55px_-12px_rgba(148,163,184,0.28)]",
    spotlightClass: "bg-[radial-gradient(circle_at_50%_42%,rgba(245,185,66,0.14),transparent_68%)]",
    dotColor: "bg-amber-300",
  },
};

function resolveOrbState(
  performanceState: PerformanceState,
  isPlayingSpeech: boolean,
  isSessionPaused: boolean
): VoiceOrbState {
  if (isSessionPaused) return "paused";
  if (isPlayingSpeech || performanceState === "SPEAKING" || performanceState === "EXPLAINING" || performanceState === "ASKING") {
    return "speaking";
  }
  if (performanceState === "LISTENING_ACTIVE" || performanceState === "LISTENING_IDLE") {
    return "listening";
  }
  if (
    performanceState === "THINKING" ||
    performanceState === "EVALUATING" ||
    performanceState === "TAKING_NOTES" ||
    performanceState === "MARKING" ||
    performanceState === "ENTERING"
  ) {
    return "thinking";
  }
  return "idle";
}

function renderKaraokeCaptions(captionText: string, spokenCharIndex: number) {
  if (!spokenCharIndex || spokenCharIndex <= 0) {
    return <span className="text-white/95">{captionText}</span>;
  }

  const tokens = captionText.split(/(\s+)/);
  let cursor = 0;

  return tokens.map((token, idx) => {
    const start = cursor;
    const end = cursor + token.length;
    cursor = end;

    if (/^\s+$/.test(token)) {
      return <span key={idx}>{token}</span>;
    }

    const isActiveWord = spokenCharIndex >= start && spokenCharIndex <= end + 1;
    const isSpoken = spokenCharIndex > end + 1;

    return (
      <span
        key={idx}
        className={`transition-colors duration-150 ${
          isActiveWord
            ? "text-emerald-200 font-semibold drop-shadow-[0_0_10px_rgba(52,211,153,0.75)]"
            : isSpoken
            ? "text-white/95"
            : "text-white/55"
        }`}
      >
        {token}
      </span>
    );
  });
}

export const CharacterStage = memo(function CharacterStage({
  character,
  performanceState,
  prefersReducedMotion = false,
  isPlayingSpeech = false,
  captionText,
  spokenCharIndex = 0,
  statusLabel,
  clipboardMark = "none",
  onStopSpeech,
  onReplaySpeech,
  audioLevel = 0,
  isSessionPaused = false,
  activeConcept,
}: CharacterStageProps) {
  const [orbFocusMode, setOrbFocusMode] = useState(false);

  const persona = PERSONA_THEMES[character] || PERSONA_THEMES.STUDENT;
  const orbState = resolveOrbState(performanceState, isPlayingSpeech, isSessionPaused);

  // State-driven aura overrides on top of persona theme
  const stateRimOverride =
    isSessionPaused
      ? "from-amber-400/30 via-slate-600/20 to-slate-700/30"
      : isPlayingSpeech
      ? "from-emerald-400/60 via-teal-300/30 to-cyan-400/50"
      : performanceState === "LISTENING_ACTIVE"
      ? "from-rose-500/60 via-pink-400/25 to-rose-400/45"
      : persona.rimGradient;

  const stateSpotlightOverride =
    isPlayingSpeech
      ? "bg-[radial-gradient(circle_at_50%_42%,rgba(16,185,129,0.22),transparent_68%)]"
      : performanceState === "LISTENING_ACTIVE"
      ? "bg-[radial-gradient(circle_at_50%_42%,rgba(244,63,94,0.22),transparent_68%)]"
      : persona.spotlightClass;

  // Derive human-readable status badge text
  let displayStatus = statusLabel;
  if (!displayStatus) {
    if (isSessionPaused) {
      displayStatus = "Session paused";
    } else {
      switch (performanceState) {
        case "ENTERING":
          displayStatus = "Entering stage...";
          break;
        case "LISTENING_ACTIVE":
        case "LISTENING_IDLE":
          displayStatus = "Listening attentively...";
          break;
        case "THINKING":
          displayStatus = "Reflecting...";
          break;
        case "EVALUATING":
          displayStatus = "Evaluating rigor...";
          break;
        case "TAKING_NOTES":
          displayStatus = "Taking notes...";
          break;
        case "MARKING":
          displayStatus = "Marking clipboard...";
          break;
        case "EXPLAINING":
          displayStatus = "Clarifying concept...";
          break;
        case "ASKING":
          displayStatus = "Inquiring...";
          break;
        case "SPEAKING":
          displayStatus = "Speaking...";
          break;
        case "REACTING_POSITIVE":
          displayStatus = "Impressed!";
          break;
        case "REACTING_CONFUSED":
          displayStatus = "Pondering gap...";
          break;
        case "REACTING_STRICT":
          displayStatus = "Questioning premise...";
          break;
        case "REACTING_GRUMPY":
          displayStatus = "Departing session...";
          break;
        case "EXITING":
          displayStatus = "Exiting...";
          break;
        default:
          displayStatus = "Ready";
      }
    }
  }

  const karaokeNodes = useMemo(
    () => (captionText ? renderKaraokeCaptions(captionText, spokenCharIndex) : null),
    [captionText, spokenCharIndex]
  );

  const equalizerHeights = [0.45, 0.85, 0.6, 1.0, 0.72, 0.9, 0.5];

  return (
    <div
      className="relative w-full max-w-[440px] mx-auto flex flex-col items-center select-none"
      data-testid="character-stage-container"
    >
      {/* Sweeping Rim-Light Gradient Outer Frame */}
      <div
        className={`relative w-full p-[1.5px] rounded-[28px] bg-gradient-to-br ${stateRimOverride} ${persona.stageGlow} transition-all duration-700`}
      >
        {/* Inner Deep Obsidian Cinema Stage */}
        <div className="relative w-full h-[380px] md:h-[420px] rounded-[27px] bg-gradient-to-b from-[#040A14] via-[#081427] to-[#0B1C34] flex flex-col items-center justify-between p-4 overflow-hidden">
          {/* Volumetric Radial Aurora Backdrop */}
          <div
            className={`absolute inset-0 pointer-events-none transition-all duration-700 ${stateSpotlightOverride}`}
          />
          <div className="absolute -top-24 -left-24 w-64 h-64 rounded-full bg-[#3A63FF]/10 blur-3xl pointer-events-none" />
          <div className="absolute -bottom-24 -right-24 w-64 h-64 rounded-full bg-emerald-500/10 blur-3xl pointer-events-none" />

          {/* Subtle Cinema Floor Horizon & Spotlight */}
          <div className="absolute bottom-10 w-[290px] h-[42px] rounded-full bg-black/55 blur-xl pointer-events-none" />
          <div className="absolute bottom-11 w-[210px] h-[1px] bg-gradient-to-r from-transparent via-white/15 to-transparent pointer-events-none" />

          {/* Top Studio Header Strip: Role Pill + Live State Pill */}
          <div className="w-full flex items-center justify-between gap-2 z-20">
            <div className="flex items-center gap-2 min-w-0">
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-white/[0.06] border border-white/10 backdrop-blur-md">
                <span className={`w-2 h-2 rounded-full ${persona.dotColor} shadow-[0_0_8px_currentColor]`} />
                <span className="text-xs font-semibold tracking-wide text-white/95 truncate">
                  {persona.rolePill}
                </span>
              </div>
            </div>

            <div
              className={`px-3 py-1 rounded-full border text-[11px] font-mono font-medium tracking-wide flex items-center gap-1.5 backdrop-blur-md shrink-0 transition-colors duration-300 ${
                isSessionPaused
                  ? "bg-amber-500/15 text-amber-200 border-amber-400/35"
                  : isPlayingSpeech
                  ? "bg-emerald-500/15 text-emerald-200 border-emerald-400/40"
                  : performanceState === "LISTENING_ACTIVE"
                  ? "bg-rose-500/15 text-rose-200 border-rose-400/40"
                  : persona.badgeClass
              }`}
            >
              {isPlayingSpeech && !isSessionPaused && (
                <span className="relative flex h-2 w-2">
                  <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
                  <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-400" />
                </span>
              )}
              {performanceState === "LISTENING_ACTIVE" && !isPlayingSpeech && !isSessionPaused && (
                <span className="relative flex h-2 w-2">
                  <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-rose-400 opacity-75" />
                  <span className="relative inline-flex rounded-full h-2 w-2 bg-rose-500" />
                </span>
              )}
              {displayStatus}
            </div>
          </div>

          {/* Center Hero Stage: Reactive Fluid Orb Halo + Animated Character */}
          <div className="relative w-full flex-1 flex items-center justify-center">
            {/* Interactive 60fps Iridescent Fluid Voice Orb behind character */}
            <div
              className={`absolute inset-0 flex items-center justify-center pointer-events-none transition-all duration-700 ${
                orbFocusMode ? "scale-105 opacity-100" : "scale-100 opacity-90"
              }`}
            >
              <CinematicVoiceOrb
                state={orbState}
                character={character}
                audioLevel={audioLevel}
                prefersReducedMotion={prefersReducedMotion}
                variant={orbFocusMode ? "focus" : "halo"}
              />
            </div>

            {/* Hero Character Layer (Always mounted; gracefully dims if Pure Orb focus toggled) */}
            <div
              className={`relative z-10 w-full h-full flex items-center justify-center transition-all duration-500 ${
                orbFocusMode
                  ? "scale-75 opacity-15 blur-[2px] pointer-events-none"
                  : "scale-100 opacity-100"
              }`}
            >
              <CharacterTransition
                activeCharacter={character}
                performanceState={performanceState}
                prefersReducedMotion={prefersReducedMotion}
                clipboardMark={clipboardMark}
              />
            </div>

            {/* Live Frosted-Glass Cinema Subtitles with Karaoke Active Word Emphasis */}
            {isPlayingSpeech && captionText ? (
              <div
                className="absolute bottom-2 left-1.5 right-1.5 z-30 p-[1px] rounded-2xl bg-gradient-to-r from-emerald-400/50 via-cyan-300/30 to-emerald-400/50 shadow-[0_14px_40px_rgba(0,0,0,0.78)] transition-all duration-300 select-text"
                data-testid="character-spoken-captions"
              >
                <div className="rounded-[15px] bg-[#050E1C]/85 backdrop-blur-xl px-3.5 py-2.5 flex flex-col gap-1.5">
                  {/* Caption Header with Harmonic Equalizer & Speaker Pill */}
                  <div className="flex items-center justify-between border-b border-white/10 pb-1.5">
                    <div className="flex items-center gap-2">
                      <div className="flex items-end gap-[3px] h-4" aria-hidden="true">
                        {equalizerHeights.map((h, i) => (
                          <span
                            key={i}
                            className={`w-[3px] rounded-full bg-gradient-to-t from-emerald-400 to-cyan-300 ${
                              prefersReducedMotion ? "" : "animate-pulse"
                            }`}
                            style={{
                              height: `${Math.round(h * 15)}px`,
                              animationDelay: `${i * 90}ms`,
                              animationDuration: `${520 + (i % 3) * 140}ms`,
                            }}
                          />
                        ))}
                      </div>
                      <span className="font-mono text-[10px] text-emerald-300 font-bold tracking-wider uppercase">
                        {persona.name} · Live Voice
                      </span>
                    </div>

                    <span className="px-2 py-0.5 rounded-full bg-emerald-500/15 border border-emerald-400/30 text-[9px] font-mono text-emerald-200 font-bold uppercase tracking-wider">
                      Captions
                    </span>
                  </div>

                  {/* Karaoke Subtitle Text with Soft Edge Mask */}
                  <div className="max-h-[76px] md:max-h-[86px] overflow-y-auto pr-1 text-xs sm:text-[13.5px] font-sans leading-relaxed tracking-normal">
                    &ldquo;{karaokeNodes}&rdquo;
                  </div>
                </div>
              </div>
            ) : isPlayingSpeech ? (
              <div className="absolute bottom-4 z-20 flex items-center justify-center gap-2 px-4 py-2 rounded-full bg-[#061121]/85 border border-emerald-400/45 backdrop-blur-xl shadow-[0_0_28px_rgba(16,185,129,0.35)]">
                <div className="flex items-end gap-[3px] h-4" aria-hidden="true">
                  {equalizerHeights.map((h, i) => (
                    <span
                      key={i}
                      className={`w-[3px] rounded-full bg-emerald-400 ${
                        prefersReducedMotion ? "" : "animate-pulse"
                      }`}
                      style={{
                        height: `${Math.round(h * 16)}px`,
                        animationDelay: `${i * 80}ms`,
                      }}
                    />
                  ))}
                </div>
                <span className="font-mono text-xs text-emerald-200 font-bold ml-1 tracking-wider">
                  SPEAKING...
                </span>
              </div>
            ) : null}

            {/* Listening Active Pulse Pill */}
            {performanceState === "LISTENING_ACTIVE" && !isPlayingSpeech && !isSessionPaused && (
              <div className="absolute bottom-4 z-20 flex items-center justify-center gap-2 px-4 py-2 rounded-full bg-[#061121]/85 border border-rose-400/50 backdrop-blur-xl shadow-[0_0_28px_rgba(244,63,94,0.38)]">
                <span className="w-2.5 h-2.5 rounded-full bg-rose-500 animate-ping" />
                <span className="font-mono text-xs text-rose-200 font-bold tracking-wider">
                  LISTENING TO YOU...
                </span>
              </div>
            )}

            {/* Taking Notes Pill */}
            {performanceState === "TAKING_NOTES" && !isPlayingSpeech && !isSessionPaused && (
              <div className="absolute bottom-4 z-20 flex items-center justify-center gap-2 px-4 py-2 rounded-full bg-[#061121]/85 border border-[#3A63FF]/50 backdrop-blur-xl shadow-[0_0_28px_rgba(58,99,255,0.38)]">
                <span className="w-2.5 h-2.5 rounded-full bg-[#3A63FF] animate-ping" />
                <span className="font-mono text-xs text-sky-200 font-bold tracking-wider">
                  TAKING NOTES ON YOUR EXPLANATION...
                </span>
              </div>
            )}

            {/* Marking Clipboard Pill */}
            {performanceState === "MARKING" && !isPlayingSpeech && !isSessionPaused && (
              <div className="absolute bottom-4 z-20 flex items-center justify-center gap-2 px-4 py-2 rounded-full bg-[#061121]/85 border border-amber-400/50 backdrop-blur-xl shadow-[0_0_28px_rgba(245,158,11,0.35)]">
                <span className="w-2.5 h-2.5 rounded-full bg-amber-400 animate-ping" />
                <span className="font-mono text-xs text-amber-200 font-bold tracking-wider">
                  MARKING RUBRIC ON CLIPBOARD...
                </span>
              </div>
            )}

            {/* Thinking Pulse Pill */}
            {performanceState === "THINKING" && !isPlayingSpeech && !isSessionPaused && (
              <div className="absolute bottom-4 z-20 flex items-center justify-center gap-2 px-4 py-2 rounded-full bg-[#061121]/85 border border-purple-400/45 backdrop-blur-xl shadow-[0_0_28px_rgba(168,85,247,0.32)]">
                <span className="w-2.5 h-2.5 rounded-full bg-purple-400 animate-pulse" />
                <span className="font-mono text-xs text-purple-200 font-bold tracking-wider">
                  PROCESSING THOUGHTS...
                </span>
              </div>
            )}
          </div>

          {/* Bottom Studio Telemetry & Action Bar */}
          <div className="w-full flex items-center justify-between gap-2 z-20 px-2 pt-2 text-xs text-slate-400 border-t border-white/10">
            <div className="flex items-center gap-2 min-w-0">
              <Volume2 className="w-3.5 h-3.5 text-slate-400 shrink-0" />
              <span className="font-mono text-[10px] tracking-wider uppercase text-slate-300/80">
                Audio First
              </span>
              {activeConcept && (
                <span
                  className="hidden sm:inline-block px-2 py-0.5 rounded-full bg-white/[0.05] border border-white/10 text-[10px] font-mono text-slate-300 truncate max-w-[130px]"
                  title={activeConcept}
                >
                  {activeConcept}
                </span>
              )}
            </div>

            <div className="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                onClick={() => setOrbFocusMode((v) => !v)}
                className={`px-2 py-1 rounded-md border text-[10px] font-mono transition-colors flex items-center gap-1 cursor-pointer ${
                  orbFocusMode
                    ? "bg-white/15 border-white/25 text-white"
                    : "bg-white/[0.04] hover:bg-white/10 border-white/10 text-slate-300"
                }`}
                title={orbFocusMode ? "Show character stage" : "Focus on ambient voice orb"}
              >
                {orbFocusMode ? (
                  <>
                    <Eye className="w-3 h-3 text-sky-300" />
                    Stage
                  </>
                ) : (
                  <>
                    <Sparkles className="w-3 h-3 text-sky-300" />
                    Orb
                  </>
                )}
              </button>

              {isPlayingSpeech && onStopSpeech && (
                <button
                  type="button"
                  onClick={onStopSpeech}
                  className="px-2 py-1 rounded-md bg-rose-500/15 hover:bg-rose-500/25 border border-rose-400/30 text-rose-200 transition-colors flex items-center gap-1 text-[11px] font-mono cursor-pointer"
                  title="Stop Audio Playback"
                >
                  <VolumeX className="w-3 h-3 text-rose-400" />
                  Stop
                </button>
              )}
              {onReplaySpeech && !isPlayingSpeech && (
                <button
                  type="button"
                  onClick={onReplaySpeech}
                  className="px-2 py-1 rounded-md bg-white/[0.06] hover:bg-white/15 border border-white/10 text-slate-200 transition-colors flex items-center gap-1 text-[11px] font-mono cursor-pointer"
                  title="Replay Audio"
                >
                  <RotateCcw className="w-3 h-3 text-slate-300" />
                  Replay
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
});
