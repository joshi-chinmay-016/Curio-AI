"use client";

import React, { useState, useEffect, useRef, useCallback } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  Volume2,
  Mic,
  Sparkles,
  BookOpen,
  GraduationCap,
  Layers,
  RotateCcw,
  Menu,
  X,
  ExternalLink,
  Clock,
  Loader2,
  Pause,
  Play,
} from "lucide-react";
import { ProtectedRoute } from "@/components/curio/auth/ProtectedRoute";
import { DiagonalSweepTransition } from "@/components/curio/DiagonalSweepTransition";
import { KeycapButton } from "@/components/curio/KeycapButton";
import { CharacterStage } from "@/components/curio/audio/CharacterStage";
import { AudioControls } from "@/components/curio/audio/AudioControls";
import { AudioSessionSetup } from "@/components/curio/audio/AudioSessionSetup";
import { AudioSessionSummary } from "@/components/curio/audio/AudioSessionSummary";
import { SessionSidebar } from "@/components/curio/session/SessionSidebar";
import {
  AudioLearningMode,
  AudioSessionConfig,
  AudioSessionLanguage,
  CharacterAnimationState,
  CharacterType,
} from "@/types/audioLearning";
import { CharacterId } from "@/types/performanceEngine";

function detectClientTextLanguage(text: string): string | undefined {
  if (!text) return undefined;
  if (/[\u0900-\u097F]/.test(text)) return "hi";
  if (/[\u0C80-\u0CFF]/.test(text)) return "kn";
  if (/[\u0B80-\u0BFF]/.test(text)) return "ta";
  if (/[\u0C00-\u0C7F]/.test(text)) return "te";
  if (/[\u0D00-\u0D7F]/.test(text)) return "ml";
  if (/[\u0980-\u09FF]/.test(text)) return "bn";
  if (/[\u0A80-\u0AFF]/.test(text)) return "gu";
  if (/[\u0A00-\u0A7F]/.test(text)) return "pa";
  return undefined;
}
import { SessionSummary } from "@/types/history";
import { speechService, sanitizeTextForSpeech } from "@/services/speechService";
import { TTSProviderType } from "@/types/speech";
import { AudioTurnCoordinator, AudioCoordinatorSnapshot } from "@/services/audioStateManager";
import { isRepeatRequestPhrase } from "@/services/voiceTurnEngine";
import { getSessionRepository, StoredSession } from "@/services/sessionRepository";
import { curioToast } from "@/components/curio/CurioToast";

import { useAudioCharacterSync } from "@/hooks/useAudioCharacterSync";

export default function AudioLearningPage() {
  return (
    <ProtectedRoute>
      <AudioLearningStage />
    </ProtectedRoute>
  );
}

function AudioLearningStage() {
  const router = useRouter();

  // Session lifecycle states: "setup" | "conversation" | "summary"
  const [sessionPhase, setSessionPhase] = useState<"setup" | "conversation" | "summary">("setup");
  const [sessionId, setSessionId] = useState<string>("");
  const [mode, setMode] = useState<AudioLearningMode>("STUDENT");
  const [topic, setTopic] = useState<string>("");
  const [activeConcept, setActiveConcept] = useState<string>("");
  const [documentId, setDocumentId] = useState<string | undefined>();
  const [documentName, setDocumentName] = useState<string | undefined>();
  const [language, setLanguage] = useState<AudioSessionLanguage>("auto");
  const [detectedLanguage, setDetectedLanguage] = useState<string>("auto");
  const [codeSwitching, setCodeSwitching] = useState<boolean>(true);

  // Collapsible sidebar & mobile drawer state
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(false);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState<boolean>(false);

  // Selected previous session modal/detail view state
  const [viewingSession, setViewingSession] = useState<SessionSummary | null>(null);
  const [sessionDetail, setSessionDetail] = useState<StoredSession | null>(null);
  const [isLoadingDetail, setIsLoadingDetail] = useState<boolean>(false);

  // Synchronized Character Animation & Audio Lifecycle Controller
  const {
    character,
    characterId,
    animationState,
    isTeacherActive,
    isGeneratingSpeech,
    isPlayingSpeech,
    currentSpeechText,
    spokenCharIndex,
    setSessionId: syncSetSessionId,
    setMode: syncSetMode,
    setAnimationState,
    handleRecordingStart,
    handleRecordingStop,
    handleTranscriptionStart,
    handleAnswerSubmit,
    handleEvaluationReceived,
    handleProfessorSkip,
    handleSpeechLoading,
    handleSpeechStart,
    handleSpeechBoundary,
    handleSpeechEnd,
    handleSpeechInterrupt,
    resetController,
  } = useAudioCharacterSync({
    initialMode: "STUDENT",
    onInterventionStart: () => {
      curioToast.error(
        "TEACHER INTERVENTION",
        "Ms. Clara has stepped in to clarify a fundamental concept."
      );
    },
    onInterventionEnd: () => {
      curioToast.success("CONCEPT VERIFIED", "Great job! Returning to Leo for inquiry.");
    },
  });

  const [isBusyProcessing, setIsBusyProcessing] = useState<boolean>(false);
  const [isStartingSession, setIsStartingSession] = useState<boolean>(false);
  const [isSessionPaused, setIsSessionPaused] = useState<boolean>(false);
  const [liveMicVolume, setLiveMicVolume] = useState<number>(0);

  // Performance Stats
  const [turnIndex, setTurnIndex] = useState<number>(1);
  const [confidence, setConfidence] = useState<number>(65);
  const [consecutiveUnanswered, setConsecutiveUnanswered] = useState<number>(0);
  const [totalQuestions, setTotalQuestions] = useState<number>(0);
  const [totalAnswered, setTotalAnswered] = useState<number>(0);
  const [totalSkipped, setTotalSkipped] = useState<number>(0);
  const [hasEndedByProfessor, setHasEndedByProfessor] = useState<boolean>(false);
  const [strengths, setStrengths] = useState<string[]>([]);
  const [gaps, setGaps] = useState<string[]>([]);

  const isMountedRef = useRef<boolean>(true);
  const lastSpokenQuestionRef = useRef<string>("");
  const lastSpokenLangRef = useRef<AudioSessionLanguage>("en-IN");
  const lastSpokenCharacterRef = useRef<CharacterId>("STUDENT");
  const coordinatorRef = useRef<AudioTurnCoordinator>(new AudioTurnCoordinator());
  const [pipelineSnapshot, setPipelineSnapshot] = useState<AudioCoordinatorSnapshot>(
    () => coordinatorRef.current.getSnapshot()
  );
  const [ttsProvider, setTtsProvider] = useState<TTSProviderType | null>(null);

  useEffect(() => {
    isMountedRef.current = true;
    const unsubCoordinator = coordinatorRef.current.subscribe(setPipelineSnapshot);
    const unsubSpeech = speechService.subscribe((speechState) => {
      if (isMountedRef.current) {
        setTtsProvider(speechState.provider ?? null);
      }
    });
    return () => {
      isMountedRef.current = false;
      unsubCoordinator();
      unsubSpeech();
      speechService.stop();
      coordinatorRef.current.reset();
    };
  }, []);

  // Immediate interruption / barge-in handler: cancels pending requests, stops TTS, updates epoch
  const handleInterruptSpeech = useCallback(() => {
    speechService.stop();
    coordinatorRef.current.interrupt();
    handleSpeechInterrupt();
    setIsBusyProcessing(false);
  }, [handleSpeechInterrupt]);

  // Temporarily pause or resume the active audio session without losing state
  const handleToggleSessionPause = useCallback(() => {
    setIsSessionPaused((prev) => {
      const nextPaused = !prev;
      if (nextPaused) {
        speechService.stop();
        coordinatorRef.current.interrupt();
        handleSpeechInterrupt();
        setIsBusyProcessing(false);
        curioToast.info("SESSION PAUSED", "Microphone and AI speech are paused.");
      } else {
        coordinatorRef.current.clearToIdle();
        curioToast.success("SESSION RESUMED", "You can continue speaking whenever ready.");
      }
      return nextPaused;
    });
  }, [handleSpeechInterrupt]);

  const buildOpeningGreeting = useCallback(
    (selectedMode: AudioLearningMode, sessionTopic: string, lang: AudioSessionLanguage): string => {
      if (selectedMode === "STUDENT") {
        switch (lang) {
          case "hi":
            return `नमस्ते! मैं लियो हूँ। क्या आप मुझे ${sessionTopic} के बारे में सरल शब्दों में समझा सकते हैं, और यह क्यों महत्वपूर्ण है?`;
          case "kn":
            return `ನಮಸ್ಕಾರ! ನಾನು ಲಿಯೋ. ದಯವಿಟ್ಟು ನನಗೆ ${sessionTopic} ಬಗ್ಗೆ ಸರಳವಾಗಿ ವಿವರಿಸುತ್ತೀರಾ, ಮತ್ತು ಅದು ಏಕೆ ಮುಖ್ಯ?`;
          case "ta":
            return `வணக்கம்! நான் லியோ. ${sessionTopic} பற்றி எனக்கு எளிமையாக விளக்க முடியுமா, மேலும் இது ஏன் முக்கியம்?`;
          case "te":
            return `నమస్కారం! నేను లియోను. ${sessionTopic} గురించి నాకు సులభంగా వివరించగలరా, మరియు ఇది ఎందుకు ముఖ్యం?`;
          default:
            return `Yo, ${sessionTopic}! Hit me with the quick version, how does this actually work and why's it even a big deal?`;
        }
      }
      switch (lang) {
        case "hi":
          return `${sessionTopic} पर आपकी परीक्षा में स्वागत है। कृपया ${sessionTopic} का मूल सिद्धांत स्पष्ट रूप से समझाएं और एक ठोस उदाहरण दें।`;
        case "kn":
          return `${sessionTopic} ಕುರಿತ ಪರೀಕ್ಷೆಗೆ ಸ್ವಾಗತ. ದಯವಿಟ್ಟು ${sessionTopic} ನ ಮೂಲ ತತ್ವವನ್ನು ಸ್ಪಷ್ಟವಾಗಿ ವಿವರಿಸಿ ಮತ್ತು ಒಂದು ಉದಾಹರಣೆ ನೀಡಿ.`;
        case "ta":
          return `${sessionTopic} பற்றிய தேர்விற்கு வரவேற்கிறோம். ${sessionTopic}-இன் அடிப்படை செயல்முறையைத் தெளிவாக விளக்கி ஒரு உதாரணம் தருகிறீர்களா?`;
        case "te":
          return `${sessionTopic} పరీక్షకు స్వాగతం. దయచేసి ${sessionTopic} యొక్క ప్రాథమిక సూత్రాన్ని స్పష్టంగా వివరించి ఒక ఉదాహరణ ఇవ్వండి.`;
        default:
          return `Let's get right into ${sessionTopic}. Skip textbook definitions, walk me through the core mechanism cleanly and give one concrete edge case.`;
      }
    },
    []
  );

  // Speak AI response aloud through ElevenLabs/speechService and synchronize character animation and live captions
  const speakAloud = useCallback(
    (
      text: string,
      onDone?: () => void,
      epoch?: number,
      overrideLanguage?: AudioSessionLanguage,
      overrideCharacter?: CharacterId,
      recordAsLastQuestion: boolean = true
    ) => {
      const activeEpoch = epoch ?? coordinatorRef.current.getTurnEpoch();
      if (!coordinatorRef.current.isEpochCurrent(activeEpoch)) {
        return;
      }

      const cleanSpeech = sanitizeTextForSpeech(text);
      if (!cleanSpeech) {
        coordinatorRef.current.clearToIdle(activeEpoch);
        onDone?.();
        return;
      }

      coordinatorRef.current.beginGenerating(activeEpoch);
      const msgId = "audio_msg_" + Date.now();
      const targetCharacter = overrideCharacter || characterId;
      const inferredScriptLang = detectClientTextLanguage(cleanSpeech);
      const rawSpeakLang =
        overrideLanguage && overrideLanguage !== "auto"
          ? overrideLanguage
          : inferredScriptLang ||
            (detectedLanguage && detectedLanguage !== "auto"
              ? detectedLanguage
              : language !== "auto"
              ? language
              : "en-IN");

      if (recordAsLastQuestion) {
        lastSpokenQuestionRef.current = cleanSpeech;
        lastSpokenLangRef.current = rawSpeakLang as AudioSessionLanguage;
        lastSpokenCharacterRef.current = targetCharacter;
      }

      speechService.speak(msgId, cleanSpeech, {
        character: targetCharacter,
        language: rawSpeakLang,
        onLoadingStart: () => {
          if (isMountedRef.current && coordinatorRef.current.isEpochCurrent(activeEpoch)) {
            coordinatorRef.current.beginGenerating(activeEpoch);
            handleSpeechLoading(cleanSpeech);
          }
        },
        onStart: () => {
          if (isMountedRef.current && coordinatorRef.current.isEpochCurrent(activeEpoch)) {
            coordinatorRef.current.beginSpeaking(activeEpoch);
            handleSpeechStart(cleanSpeech);
          } else {
            speechService.stop();
          }
        },
        onBoundary: (charIndex) => {
          if (isMountedRef.current && coordinatorRef.current.isEpochCurrent(activeEpoch)) {
            handleSpeechBoundary(charIndex);
          }
        },
        onEnd: () => {
          if (isMountedRef.current && coordinatorRef.current.isEpochCurrent(activeEpoch)) {
            coordinatorRef.current.finishSpeaking(activeEpoch);
            handleSpeechEnd();
            onDone?.();
          }
        },
        onError: (err) => {
          if (isMountedRef.current && coordinatorRef.current.isEpochCurrent(activeEpoch)) {
            coordinatorRef.current.setError(
              err.message || "Could not play audio response.",
              activeEpoch
            );
            handleSpeechInterrupt();
            curioToast.error("VOICE PLAYBACK ERROR", err.message || "Could not play audio response.");
            onDone?.();
          }
        },
      });
    },
    [
      characterId,
      detectedLanguage,
      language,
      handleSpeechLoading,
      handleSpeechStart,
      handleSpeechBoundary,
      handleSpeechEnd,
      handleSpeechInterrupt,
    ]
  );

  // 1. Session Setup and Start
  const handleStartSession = async (config: AudioSessionConfig) => {
    setIsStartingSession(true);
    try {
      const selectedLang: AudioSessionLanguage = config.language || "auto";
      const selectedCS = config.codeSwitching !== undefined ? Boolean(config.codeSwitching) : true;
      const repo = getSessionRepository();
      const newSession = await repo.createSession(
        config.topic,
        config.sourceType,
        config.documentId,
        { language: selectedLang, codeSwitching: selectedCS }
      );

      coordinatorRef.current.reset();
      const startEpoch = coordinatorRef.current.getTurnEpoch();

      const createdId = newSession.sessionId;
      syncSetSessionId(createdId);
      syncSetMode(config.mode);
      setSessionId(createdId);
      setMode(config.mode);
      setTopic(config.topic);
      setDocumentId(config.documentId);
      setDocumentName(config.documentName);
      setLanguage(selectedLang);
      setDetectedLanguage("auto");
      setCodeSwitching(selectedCS);
      setConsecutiveUnanswered(0);
      setTotalQuestions(1);
      setTotalAnswered(0);
      setTotalSkipped(0);
      setHasEndedByProfessor(false);
      setIsSessionPaused(false);
      lastSpokenQuestionRef.current = "";
      setTurnIndex(1);

      const initialLine = buildOpeningGreeting(config.mode, config.topic, "en-IN");
      setActiveConcept(config.topic);
      setSessionPhase("conversation");
      speakAloud(
        initialLine,
        undefined,
        startEpoch,
        "en-IN",
        config.mode === "PROFESSOR" ? "PROFESSOR" : "STUDENT"
      );
    } catch (err: any) {
      console.error("Failed to start audio session:", err);
      curioToast.error("INITIALIZATION FAILED", err.message || "Could not start audio session.");
    } finally {
      setIsStartingSession(false);
    }
  };

  // 2. User Speaks Answer (Audio is captured and auto-submitted directly to API)
  const handleSendAnswer = async (spokenText: string, sttDetectedLanguage?: string) => {
    const cleanInput = spokenText.trim();
    if (!cleanInput || !sessionId) return;

    if (isSessionPaused) {
      setIsSessionPaused(false);
    }

    // Intercept explicit "repeat that / say again" requests and replay the previous AI utterance cleanly
    if (isRepeatRequestPhrase(cleanInput) && lastSpokenQuestionRef.current) {
      speechService.stop();
      const repeatEpoch = coordinatorRef.current.interrupt();
      setIsBusyProcessing(false);
      const lastLang = lastSpokenLangRef.current || detectedLanguage || "en-IN";
      const isEnglish = !lastLang || lastLang === "auto" || lastLang.toLowerCase().startsWith("en");
      const repeatText = isEnglish
        ? `Sure, let me repeat that. ${lastSpokenQuestionRef.current}`
        : lastSpokenQuestionRef.current;
      speakAloud(
        repeatText,
        undefined,
        repeatEpoch,
        lastSpokenLangRef.current,
        lastSpokenCharacterRef.current || characterId,
        false
      );
      return;
    }

    speechService.stop();
    const { epoch, signal } = coordinatorRef.current.beginProcessing();
    setIsBusyProcessing(true);
    handleAnswerSubmit(mode);

    const sttNorm = (sttDetectedLanguage || "").trim().toLowerCase();
    const scriptLang = detectClientTextLanguage(spokenText);
    const turnLang =
      scriptLang ||
      (sttNorm && !["auto", "en", "en-in"].includes(sttNorm)
        ? sttDetectedLanguage!.trim()
        : "auto");

    if (turnLang !== "auto") {
      setDetectedLanguage(turnLang);
    } else if (sttNorm === "en" || sttNorm === "en-in") {
      setDetectedLanguage("en-IN");
    }

    try {
      const repo = getSessionRepository();
      const turnResult = await repo.sendMessage(
        sessionId,
        spokenText.trim(),
        "VOICE",
        { signal, language: turnLang, codeSwitching }
      );

      if (!isMountedRef.current || !coordinatorRef.current.isEpochCurrent(epoch)) {
        return;
      }

      setIsBusyProcessing(false);

      if (turnResult.evaluation) {
        setConfidence(Math.round(turnResult.decision.confidence));
        if (turnResult.evaluation.mastered_concepts?.length) {
          setStrengths((prev) => Array.from(new Set([...prev, ...turnResult.evaluation.mastered_concepts])));
        }
        if (turnResult.evaluation.misconceptions?.length) {
          setGaps((prev) => Array.from(new Set([...prev, ...turnResult.evaluation.misconceptions])));
        }
      }

      if (turnResult.decision?.active_concept) {
        setActiveConcept(turnResult.decision.active_concept);
      }

      const nextMode = turnResult.decision.next_mode;
      const aiContent = turnResult.ai_message.content;
      const correctness = turnResult.evaluation?.correctness ?? 0.7;
      setTotalQuestions((prev) => prev + 1);
      setTotalAnswered((prev) => prev + 1);
      setTurnIndex((prev) => prev + 1);

      if (mode === "PROFESSOR") {
        setConsecutiveUnanswered(0);
      }

      const targetCharacterId = handleEvaluationReceived(
        mode,
        nextMode,
        turnResult.decision.should_restore_interrupted_question,
        correctness
      );

      const responseLang =
        turnResult.decision?.detected_language ||
        detectClientTextLanguage(aiContent) ||
        (turnLang !== "auto" ? turnLang : detectedLanguage);
      if (responseLang && responseLang !== "auto") {
        setDetectedLanguage(responseLang);
      }

      speakAloud(aiContent, undefined, epoch, responseLang, targetCharacterId);
    } catch (err: any) {
      if (err?.name === "AbortError" || !coordinatorRef.current.isEpochCurrent(epoch)) {
        return;
      }
      console.error("Message submission error:", err);
      setIsBusyProcessing(false);
      setAnimationState("error");
      coordinatorRef.current.setError("Network error. Please tap the mic to try again.", epoch);
      curioToast.error("SUBMISSION ERROR", "Network error. Please tap the mic to try again.");
    }
  };

  // Explicit "I'm Stuck" override to switch smoothly into Teacher Ms. Clara mode
  const handleRequestTeacherHelp = () => {
    if (isBusyProcessing || mode !== "STUDENT") return;
    handleSendAnswer("I'm stuck, can you explain this?", detectedLanguage);
  };

  // 3. Skip Question (Professor Mode specific)
  const handleSkipQuestion = async () => {
    if (isBusyProcessing) return;
    speechService.stop();

    const nextUnanswered = consecutiveUnanswered + 1;
    setConsecutiveUnanswered(nextUnanswered);
    setTotalSkipped((prev) => prev + 1);
    setTotalQuestions((prev) => prev + 1);
    setTurnIndex((prev) => prev + 1);

    handleProfessorSkip(nextUnanswered);

    // Check 3 strikes consecutive unanswered policy
    if (nextUnanswered >= 3) {
      setHasEndedByProfessor(true);

      const closingRemarks =
        "Three consecutive unanswered questions demonstrate that we have reached the limit of current preparation. I am concluding this examination now. Review your core concepts before testing again.";

      const skipEpoch = coordinatorRef.current.getTurnEpoch();
      speakAloud(
        closingRemarks,
        () => {
          // After speech finishes, animate professor leaving and show summary
          setAnimationState("leaving");
          setTimeout(() => {
            setSessionPhase("summary");
          }, 1200);
        },
        skipEpoch
      );
      return;
    }

    // Professor moves on to next question
    const { epoch, signal } = coordinatorRef.current.beginProcessing();
    setIsBusyProcessing(true);

    try {
      const repo = getSessionRepository();
      const turnResult = await repo.sendMessage(
        sessionId,
        "I do not know the answer to this question. Please move on to the next question.",
        "VOICE",
        { signal, language, codeSwitching }
      );

      if (!isMountedRef.current || !coordinatorRef.current.isEpochCurrent(epoch)) {
        return;
      }

      setIsBusyProcessing(false);
      const aiContent = turnResult.ai_message.content;

      // Speak next question aloud automatically
      speakAloud(aiContent, undefined, epoch);
    } catch (err: any) {
      if (err?.name === "AbortError" || !coordinatorRef.current.isEpochCurrent(epoch)) {
        return;
      }
      setIsBusyProcessing(false);
      coordinatorRef.current.setError("Could not advance to next question.", epoch);
      curioToast.error("ERROR", "Could not advance to next question.");
    }
  };

  // Explicit End Session
  const handleEndSession = async () => {
    speechService.stop();
    coordinatorRef.current.reset();
    resetController(mode);
    try {
      const repo = getSessionRepository();
      await repo.endSession(sessionId);
    } catch (err) {
      console.warn("End session call completed with notice:", err);
    }
    setSessionPhase("summary");
  };

  // Start a fresh Audio Session configuration
  const handleNewAudioSession = () => {
    if (sessionPhase === "conversation") {
      const confirmLeave = window.confirm(
        "You have an ongoing audio session. Are you sure you want to start a new session configuration?"
      );
      if (!confirmLeave) return;
    }
    speechService.stop();
    coordinatorRef.current.reset();
    resetController("STUDENT");
    setSessionPhase("setup");
    setSessionId("");
    setTopic("");
    setConfidence(65);
    setTurnIndex(1);
    setTotalQuestions(0);
    setTotalAnswered(0);
    setTotalSkipped(0);
    setHasEndedByProfessor(false);
  };

  // Select a previous session to review in modal
  const handleSelectPreviousSession = async (session: SessionSummary) => {
    setViewingSession(session);
    setSessionDetail(null);
    setIsLoadingDetail(true);
    try {
      const repo = getSessionRepository();
      const detailed = await repo.getSession(session.sessionId);
      setSessionDetail(detailed);
    } catch (err) {
      console.warn("Could not load session detail:", err);
    } finally {
      setIsLoadingDetail(false);
    }
  };

  // Preload selected previous topic into Audio Session setup
  const handlePracticeTopicFromPreviousSession = (topicName: string) => {
    if (sessionPhase === "conversation") {
      const confirmLeave = window.confirm(
        "You have an ongoing audio session. Are you sure you want to configure a new session for this topic?"
      );
      if (!confirmLeave) return;
    }
    speechService.stop();
    resetController("STUDENT");
    setSessionPhase("setup");
    setSessionId("");
    setTopic(topicName);
    setConfidence(65);
    setTurnIndex(1);
    setTotalQuestions(0);
    setTotalAnswered(0);
    setTotalSkipped(0);
    setHasEndedByProfessor(false);
    setViewingSession(null);
    curioToast.success("TOPIC LOADED", `Ready to practice "${topicName}" with voice!`);
  };

  const isCinemaActive = sessionPhase === "conversation";
  const ambientOrbPrimary =
    isPlayingSpeech
      ? "bg-emerald-500/18"
      : animationState === "recording" || animationState === "listening"
      ? "bg-rose-500/18"
      : isTeacherActive || character === "teacher"
      ? "bg-[#FF6B1A]/18"
      : character === "professor"
      ? "bg-amber-400/12"
      : "bg-[#3A63FF]/20";

  const ambientOrbSecondary =
    isTeacherActive || character === "teacher"
      ? "bg-amber-500/12"
      : character === "professor"
      ? "bg-slate-400/14"
      : "bg-cyan-500/14";

  return (
    <div className="h-screen flex bg-ice dark:bg-[#070D18] text-navy dark:text-[#F0F4F8] overflow-hidden selection:bg-cobalt selection:text-white">
      <DiagonalSweepTransition />

      {/* Collapsible Session History Sidebar */}
      <SessionSidebar
        activeSessionId={sessionId}
        isCollapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((prev) => !prev)}
        mobileOpen={mobileSidebarOpen}
        onMobileClose={() => setMobileSidebarOpen(false)}
        onNewSession={handleNewAudioSession}
        newSessionLabel="NEW AUDIO SESSION"
        onSelectSession={handleSelectPreviousSession}
      />

      {/* Central Audio Learning Workspace */}
      <div
        className={`flex-1 flex flex-col min-w-0 h-full overflow-hidden relative transition-colors duration-700 ${
          isCinemaActive
            ? "bg-[#050C18] text-slate-100"
            : "bg-ice dark:bg-[#070D18]"
        }`}
      >
        {/* Ambient Cinema Radial Spotlight & Corner Glow Orbs (Conversation Phase) */}
        {isCinemaActive && (
          <div className="absolute inset-0 pointer-events-none overflow-hidden z-0" aria-hidden="true">
            <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_top,rgba(11,28,52,0.85),#050C18_70%)]" />
            <div
              className={`absolute -top-32 -left-24 w-[440px] h-[440px] rounded-full blur-[120px] transition-colors duration-1000 ${ambientOrbPrimary}`}
            />
            <div
              className={`absolute -bottom-36 -right-24 w-[460px] h-[460px] rounded-full blur-[130px] transition-colors duration-1000 ${ambientOrbSecondary}`}
            />
          </div>
        )}

        {/* Header Bar */}
        <header
          className={`w-full border-b px-4 md:px-6 py-3 sticky top-0 z-30 shrink-0 transition-colors duration-500 ${
            isCinemaActive
              ? "bg-[#060E1C]/85 border-white/10 backdrop-blur-xl shadow-[0_8px_30px_rgba(0,0,0,0.45)]"
              : "bg-white dark:bg-[#080F1A] border-fog dark:border-[#1E3652] shadow-xs"
          }`}
        >
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              {/* Mobile menu trigger */}
              <button
                onClick={() => setMobileSidebarOpen(true)}
                className={`p-1.5 rounded-[4px] md:hidden cursor-pointer ${
                  isCinemaActive
                    ? "text-slate-300 hover:text-white hover:bg-white/10"
                    : "text-navy/70 dark:text-[#F0F4F8]/70 hover:text-navy dark:hover:text-white hover:bg-ice dark:hover:bg-[#101F33]"
                }`}
                aria-label="Open sessions sidebar"
                title="Open previous sessions"
              >
                <Menu className="w-5 h-5" />
              </button>

              <Link
                href="/dashboard"
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 border rounded-[6px] font-mono text-xs font-bold transition-colors cursor-pointer ${
                  isCinemaActive
                    ? "bg-white/[0.06] hover:bg-white/12 border-white/12 text-slate-300 hover:text-white"
                    : "bg-ice dark:bg-[#101F33] hover:bg-ice/80 dark:hover:bg-[#162B47] border-fog dark:border-[#1E3652] text-navy/70 dark:text-[#F0F4F8]/70 hover:text-navy dark:hover:text-white"
                }`}
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                <span className="hidden sm:inline">DASHBOARD</span>
              </Link>

              <Link
                href="/"
                className={`font-mono text-xl font-bold tracking-wider transition-colors ${
                  isCinemaActive
                    ? "text-white hover:text-sky-300"
                    : "text-navy dark:text-[#F0F4F8] hover:text-cobalt"
                }`}
              >
                CURIO<span className="text-gap-orange">.</span>
              </Link>

              {sessionPhase === "conversation" ? (
                <div className="hidden md:flex items-center gap-2 pl-3 border-l border-white/15">
                  <span className="font-mono text-[10px] uppercase font-bold text-slate-400">
                    TOPIC:
                  </span>
                  <span className="font-heading text-xs font-bold text-white truncate max-w-[200px]">
                    {topic}
                  </span>
                </div>
              ) : (
                <nav className="hidden lg:flex items-center gap-4 text-xs font-mono font-semibold uppercase text-navy/70 dark:text-[#F0F4F8]/70 pl-2">
                  <Link href="/dashboard" className="hover:text-navy dark:hover:text-white transition-colors">
                    DASHBOARD
                  </Link>
                  <Link href="/topics" className="hover:text-navy dark:hover:text-white transition-colors">
                    TOPICS
                  </Link>
                  <Link href="/documents" className="hover:text-navy dark:hover:text-white transition-colors">
                    DOCUMENTS
                  </Link>
                  <Link href="/history" className="hover:text-navy dark:hover:text-white transition-colors">
                    HISTORY
                  </Link>
                  <Link href="/characters" className="hover:text-navy dark:hover:text-white transition-colors">
                    CHARACTERS
                  </Link>
                </nav>
              )}
            </div>

            {/* Mode Pill & End Session */}
            <div className="flex items-center gap-3">
              {sessionPhase === "conversation" && (
                <>
                  <div className="inline-flex items-center gap-1.5 px-3 py-1 bg-white/[0.06] border border-white/12 rounded-full backdrop-blur-md">
                    <span
                      className={`w-2 h-2 rounded-full ${
                        isTeacherActive
                          ? "bg-[#FF6B1A] animate-pulse"
                          : mode === "PROFESSOR"
                          ? "bg-amber-300"
                          : "bg-[#3A63FF]"
                      }`}
                    />
                    <span className="font-mono text-[11px] font-bold text-white uppercase">
                      {isTeacherActive
                        ? "TEACHER INTERVENTION"
                        : mode === "PROFESSOR"
                        ? "PROFESSOR MODE"
                        : "STUDENT MODE"}
                    </span>
                    <span className="font-mono text-[10px] text-white/30">·</span>
                    <span className="font-mono text-[10px] uppercase font-semibold text-slate-300">
                      Turn {turnIndex}
                    </span>
                    <span className="font-mono text-[10px] text-white/30">·</span>
                    <span
                      className="font-mono text-[10px] font-bold text-sky-300 uppercase"
                      title="Automatic Spoken Language Detection"
                    >
                      {detectedLanguage && detectedLanguage !== "auto"
                        ? `AUTO · ${detectedLanguage}`
                        : "AUTO LANG"}
                    </span>
                  </div>

                  <button
                    onClick={handleToggleSessionPause}
                    data-testid="header-pause-toggle"
                    className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-mono font-bold uppercase border rounded-[6px] transition-colors cursor-pointer ${
                      isSessionPaused
                        ? "bg-emerald-600 text-white border-emerald-500 hover:bg-emerald-500"
                        : "text-amber-200 border-amber-400/35 bg-amber-500/15 hover:bg-amber-500/25"
                    }`}
                    title={isSessionPaused ? "Resume audio session" : "Temporarily pause audio session"}
                  >
                    {isSessionPaused ? (
                      <>
                        <Play className="w-3.5 h-3.5 fill-current" />
                        <span>RESUME</span>
                      </>
                    ) : (
                      <>
                        <Pause className="w-3.5 h-3.5" />
                        <span>PAUSE</span>
                      </>
                    )}
                  </button>

                  <button
                    onClick={handleEndSession}
                    className="px-3 py-1.5 text-xs font-mono font-bold uppercase text-slate-300 hover:text-rose-300 border border-white/15 hover:border-rose-400/40 hover:bg-rose-500/15 rounded-[6px] transition-colors cursor-pointer"
                  >
                    FINISH SESSION
                  </button>
                </>
              )}
            </div>
          </div>
        </header>

        {/* Main Page Area */}
        <main className="relative z-10 flex-1 overflow-y-auto px-4 py-4 md:py-6 flex flex-col items-center justify-center">
          <div className={`${sessionPhase === "conversation" ? "max-w-6xl" : "max-w-4xl"} w-full mx-auto my-auto`}>
            {sessionPhase === "setup" && (
              <AudioSessionSetup
                onStartSession={handleStartSession}
                isStarting={isStartingSession}
              />
            )}

            {sessionPhase === "conversation" && (
              <div className="w-full flex flex-col gap-4">
                {isSessionPaused && (
                  <div className="w-full px-4 py-2.5 rounded-[12px] border border-amber-400/40 bg-amber-500/10 backdrop-blur-md flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-2 text-xs font-mono font-bold text-amber-200 uppercase tracking-wide">
                      <Pause className="w-3.5 h-3.5" />
                      <span>
                        Session Temporarily Paused · Microphone is off and your progress is saved
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={handleToggleSessionPause}
                      className="inline-flex items-center gap-1.5 px-3 py-1 bg-emerald-600 hover:bg-emerald-500 text-white rounded-[6px] font-mono text-[11px] font-bold uppercase cursor-pointer"
                    >
                      <Play className="w-3 h-3 fill-current" />
                      Resume Session
                    </button>
                  </div>
                )}
                {isTeacherActive && (
                  <div className="w-full px-4 py-2 rounded-[12px] border border-[#FF6B1A]/40 bg-[#FF6B1A]/15 backdrop-blur-md flex items-center justify-between gap-3">
                    <div className="flex items-center gap-2 text-xs font-mono font-bold text-amber-200 uppercase tracking-wide">
                      <span className="w-2 h-2 rounded-full bg-[#FF6B1A] animate-ping" />
                      <span>
                        Role Handoff · Ms. Clara stepped in to guide this concept before returning to Leo
                      </span>
                    </div>
                  </div>
                )}
                <div className="w-full grid grid-cols-1 lg:grid-cols-12 gap-6 items-center">
                {/* Left Column: Animated Character Stage & Spoken Captions */}
                <div className="lg:col-span-6 flex flex-col items-center justify-center w-full">
                  <CharacterStage
                    character={character}
                    animationState={animationState}
                    activeConcept={activeConcept}
                    isTeacherIntervention={isTeacherActive}
                    isPlayingSpeech={isPlayingSpeech}
                    captionText={isPlayingSpeech ? currentSpeechText : ""}
                    spokenCharIndex={spokenCharIndex}
                    audioLevel={liveMicVolume}
                    isSessionPaused={isSessionPaused}
                    onReplaySpeech={() => {
                      const replayTarget = lastSpokenQuestionRef.current || currentSpeechText;
                      if (replayTarget) {
                        speakAloud(
                          replayTarget,
                          undefined,
                          undefined,
                          lastSpokenLangRef.current,
                          lastSpokenCharacterRef.current || characterId,
                          false
                        );
                      }
                    }}
                    onStopSpeech={() => handleInterruptSpeech()}
                  />
                </div>

                {/* Right Column: User Speaking Controls & Live Transcript */}
                <div className="lg:col-span-6 flex flex-col items-center justify-center w-full">
                  <AudioControls
                    onSendAnswer={handleSendAnswer}
                    onSkipQuestion={mode === "PROFESSOR" ? handleSkipQuestion : undefined}
                    onRequestTeacherHelp={
                      mode === "STUDENT" && !isTeacherActive ? handleRequestTeacherHelp : undefined
                    }
                    onInterruptSpeech={handleInterruptSpeech}
                    pipelineState={pipelineSnapshot.state}
                    ttsProvider={ttsProvider}
                    audioError={pipelineSnapshot.errorMessage}
                    isBusyProcessing={isBusyProcessing}
                    isGeneratingSpeech={isGeneratingSpeech}
                    isPlayingSpeech={isPlayingSpeech}
                    isProfessorMode={mode === "PROFESSOR"}
                    activeCharacter={character.toUpperCase() as "STUDENT" | "TEACHER" | "PROFESSOR"}
                    isSessionPaused={isSessionPaused}
                    onTogglePause={handleToggleSessionPause}
                    language={language}
                    detectedLanguage={detectedLanguage}
                    studioTheme="cinema"
                    onVolumeLevelChange={setLiveMicVolume}
                    onRecordingStateChange={(rec) => {
                      if (rec) {
                        coordinatorRef.current.beginListening();
                        handleRecordingStart();
                      } else {
                        setLiveMicVolume(0);
                        handleRecordingStop();
                      }
                    }}
                    onTranscribingStateChange={(trans) => {
                      if (trans) {
                        coordinatorRef.current.beginProcessing();
                        handleTranscriptionStart();
                      }
                    }}
                    onErrorStateChange={(errMsg) => {
                      if (errMsg) {
                        coordinatorRef.current.setError(errMsg);
                      } else if (coordinatorRef.current.getState() === "ERROR") {
                        coordinatorRef.current.clearToIdle();
                      }
                    }}
                  />
                </div>
              </div>
              </div>
            )}

            {sessionPhase === "summary" && (
              <AudioSessionSummary
                sessionId={sessionId}
                topic={topic}
                mode={mode}
                understandingScore={confidence}
                totalQuestions={totalQuestions}
                totalAnswered={totalAnswered}
                totalSkipped={totalSkipped}
                consecutiveUnanswered={consecutiveUnanswered}
                hasEndedByProfessor={hasEndedByProfessor}
                strengths={strengths}
                gaps={gaps}
                onRestartSession={() => {
                  resetController("STUDENT");
                  setSessionPhase("setup");
                }}
              />
            )}
          </div>
        </main>
      </div>

      {/* Previous Session Detail & Review Modal */}
      {viewingSession && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-navy/60 dark:bg-black/75 backdrop-blur-xs animate-fade-in"
          onClick={() => setViewingSession(null)}
        >
          <div
            className="bg-white dark:bg-[#0B1524] border-2 border-navy dark:border-[#2F4D73] rounded-[10px] shadow-[8px_8px_0_0_#0F2B4A] dark:shadow-[8px_8px_0_0_#040910] w-full max-w-xl max-h-[90vh] flex flex-col overflow-hidden text-navy dark:text-[#F0F4F8]"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Modal Header */}
            <div className="p-4 md:p-5 border-b border-fog dark:border-[#1E3652] flex items-center justify-between bg-ice/40 dark:bg-[#101F33] shrink-0">
              <div className="flex items-center gap-2">
                <span className="w-2.5 h-2.5 rounded-full bg-gap-orange" />
                <span className="font-mono text-[11px] font-bold uppercase tracking-wider text-navy/60 dark:text-[#829AB1]">
                  PREVIOUS SESSION OVERVIEW
                </span>
              </div>
              <button
                onClick={() => setViewingSession(null)}
                className="p-1.5 text-navy/50 dark:text-[#829AB1] hover:text-navy dark:hover:text-white hover:bg-fog/30 dark:hover:bg-[#1E3652] rounded-[4px] transition-colors cursor-pointer"
                title="Close modal"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* Modal Content */}
            <div className="p-5 md:p-6 overflow-y-auto space-y-5">
              <div>
                <h3 className="font-heading text-xl md:text-2xl font-extrabold text-navy dark:text-[#F0F4F8] leading-tight">
                  {viewingSession.topicName}
                </h3>
                <div className="flex items-center gap-2 mt-1.5 text-xs font-mono text-navy/60 dark:text-[#829AB1]">
                  <Clock className="w-3.5 h-3.5 text-navy/40 dark:text-[#829AB1]" />
                  <span>
                    {new Date(viewingSession.createdAt).toLocaleDateString([], {
                      month: "short",
                      day: "numeric",
                      year: "numeric",
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </span>
                  <span>·</span>
                  <span
                    className={`px-2 py-0.5 rounded-[3px] text-[10px] font-bold uppercase ${
                      viewingSession.status === "COMPLETED"
                        ? "bg-emerald-50 dark:bg-emerald-950/40 text-emerald-800 dark:text-emerald-300 border border-emerald-300 dark:border-emerald-800/60"
                        : "bg-amber-50 dark:bg-amber-950/40 text-amber-800 dark:text-amber-300 border border-amber-300 dark:border-amber-800/60"
                    }`}
                  >
                    {viewingSession.status}
                  </span>
                </div>
              </div>

              {/* Stats Bar */}
              <div className="grid grid-cols-3 gap-2.5">
                <div className="bg-ice/50 dark:bg-[#101F33] border border-fog dark:border-[#1E3652] rounded-[6px] p-2.5 text-center">
                  <span className="font-mono text-[10px] uppercase font-bold text-navy/40 dark:text-[#829AB1] block">Score</span>
                  <span className="font-mono text-lg font-extrabold text-navy dark:text-[#F0F4F8]">
                    {viewingSession.understandingScore}%
                  </span>
                </div>
                <div className="bg-ice/50 dark:bg-[#101F33] border border-fog dark:border-[#1E3652] rounded-[6px] p-2.5 text-center">
                  <span className="font-mono text-[10px] uppercase font-bold text-navy/40 dark:text-[#829AB1] block">Turns</span>
                  <span className="font-mono text-lg font-extrabold text-navy dark:text-[#F0F4F8]">
                    {viewingSession.turnCount}
                  </span>
                </div>
                <div className="bg-ice/50 dark:bg-[#101F33] border border-fog dark:border-[#1E3652] rounded-[6px] p-2.5 text-center">
                  <span className="font-mono text-[10px] uppercase font-bold text-navy/40 dark:text-[#829AB1] block">Mastery</span>
                  <span className="font-mono text-xs font-bold text-cobalt dark:text-blue-400 block mt-1">
                    {viewingSession.masteryLevel || "Developing"}
                  </span>
                </div>
              </div>

              {/* Dialogue History / Messages Preview */}
              <div>
                <label className="font-mono text-xs uppercase font-bold text-navy/60 dark:text-[#829AB1] block mb-2 tracking-wider">
                  SESSION DIALOGUE EXCERPT
                </label>
                {isLoadingDetail ? (
                  <div className="flex items-center justify-center p-8 bg-ice/30 dark:bg-[#101F33] border border-fog dark:border-[#1E3652] rounded-[6px] text-xs font-mono text-navy/50 dark:text-[#829AB1] gap-2">
                    <Loader2 className="w-4 h-4 animate-spin text-cobalt dark:text-blue-400" />
                    <span>Loading dialogue transcript...</span>
                  </div>
                ) : sessionDetail?.messages && sessionDetail.messages.length > 0 ? (
                  <div className="max-h-56 overflow-y-auto space-y-2 p-3 bg-ice/40 dark:bg-[#101F33] border border-fog dark:border-[#1E3652] rounded-[6px]">
                    {sessionDetail.messages.map((m, idx) => (
                      <div
                        key={idx}
                        className={`p-2.5 rounded-[4px] text-xs leading-relaxed ${
                          m.sender === "USER"
                            ? "bg-white dark:bg-[#0E1A2B] border border-fog/80 dark:border-[#1E3652] text-navy dark:text-[#F0F4F8]"
                            : "bg-navy dark:bg-[#152E4D] text-white border dark:border-[#2F4D73]"
                        }`}
                      >
                        <div className="flex items-center justify-between mb-1 text-[10px] font-mono font-bold uppercase opacity-70">
                          <span>{m.sender === "USER" ? "Your Spoken Answer" : "AI Companion"}</span>
                          {m.inputType && <span>{m.inputType}</span>}
                        </div>
                        <p className="font-sans line-clamp-3">{m.content}</p>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="p-4 bg-ice/30 dark:bg-[#101F33] border border-fog dark:border-[#1E3652] rounded-[6px] text-center font-mono text-xs text-navy/50 dark:text-[#829AB1]">
                    No transcript messages recorded for this session.
                  </div>
                )}
              </div>
            </div>

            {/* Modal Actions */}
            <div className="p-4 border-t border-fog dark:border-[#1E3652] bg-ice/30 dark:bg-[#0E1A2B] flex flex-wrap items-center justify-between gap-2.5 shrink-0">
              <button
                type="button"
                onClick={() => handlePracticeTopicFromPreviousSession(viewingSession.topicName)}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 bg-gap-orange hover:bg-gap-orange/90 text-white font-mono text-xs font-bold uppercase rounded-[4px] shadow-[0_2px_0_0_#C24E05] hover:shadow-none transition-all cursor-pointer"
              >
                <Mic className="w-3.5 h-3.5" />
                PRACTICE THIS TOPIC IN AUDIO
              </button>

              <div className="flex items-center gap-2">
                <Link
                  href={`/session/${viewingSession.sessionId}?topic=${encodeURIComponent(viewingSession.topicName)}`}
                  className="inline-flex items-center gap-1 px-3 py-2 bg-white dark:bg-[#101F33] hover:bg-ice dark:hover:bg-[#162B47] border border-fog dark:border-[#1E3652] rounded-[4px] font-mono text-xs font-bold text-navy dark:text-[#F0F4F8] transition-colors cursor-pointer"
                >
                  <ExternalLink className="w-3.5 h-3.5 text-cobalt dark:text-blue-400" />
                  FULL CHAT
                </Link>

                <Link
                  href={`/session/${viewingSession.sessionId}/report`}
                  className="inline-flex items-center gap-1 px-3 py-2 bg-navy dark:bg-[#152E4D] hover:bg-[#183d66] dark:hover:bg-[#1E3652] text-white rounded-[4px] font-mono text-xs font-bold transition-colors cursor-pointer"
                >
                  <BookOpen className="w-3.5 h-3.5 text-gap-orange" />
                  GAP REPORT
                </Link>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
