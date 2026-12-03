"""
Session-level language configuration and pedagogical prompt directives for Curio AI.
Supports:
- en-IN (English - India)
- hi (Hindi)
- kn (Kannada)
- ta (Tamil)
- te (Telugu)
With optional bilingual code-switching awareness and strict grammar-vs-concept separation.
"""
from typing import Dict, Optional, TypedDict


class LanguageSpec(TypedDict):
    code: str
    label: str
    native_label: str
    whisper_code: str
    tts_code: str
    recommended_tts_model: str


DEFAULT_SESSION_LANGUAGE = "en-IN"

SUPPORTED_AUDIO_LANGUAGES: Dict[str, LanguageSpec] = {
    "en-IN": {
        "code": "en-IN",
        "label": "English (India)",
        "native_label": "English (India)",
        "whisper_code": "en",
        "tts_code": "en",
        "recommended_tts_model": "eleven_flash_v2_5",
    },
    "hi": {
        "code": "hi",
        "label": "Hindi",
        "native_label": "हिन्दी",
        "whisper_code": "hi",
        "tts_code": "hi",
        "recommended_tts_model": "eleven_flash_v2_5",
    },
    "kn": {
        "code": "kn",
        "label": "Kannada",
        "native_label": "ಕನ್ನಡ",
        "whisper_code": "kn",
        "tts_code": "kn",
        "recommended_tts_model": "eleven_v3",
    },
    "ta": {
        "code": "ta",
        "label": "Tamil",
        "native_label": "தமிழ்",
        "whisper_code": "ta",
        "tts_code": "ta",
        "recommended_tts_model": "eleven_flash_v2_5",
    },
    "te": {
        "code": "te",
        "label": "Telugu",
        "native_label": "తెలుగు",
        "whisper_code": "te",
        "tts_code": "te",
        "recommended_tts_model": "eleven_v3",
    },
}

_LANGUAGE_ALIASES: Dict[str, str] = {
    "en": "en-IN",
    "en-in": "en-IN",
    "en_in": "en-IN",
    "english": "en-IN",
    "hi": "hi",
    "hi-in": "hi",
    "hi_in": "hi",
    "hindi": "hi",
    "kn": "kn",
    "kn-in": "kn",
    "kn_in": "kn",
    "kannada": "kn",
    "ta": "ta",
    "ta-in": "ta",
    "ta_in": "ta",
    "tamil": "ta",
    "te": "te",
    "te-in": "te",
    "te_in": "te",
    "telugu": "te",
}


def normalize_session_language(language: Optional[str], *, strict: bool = False) -> str:
    """
    Normalize a language code or alias into one of the canonical session languages:
    'en-IN', 'hi', 'kn', 'ta', 'te'.
    """
    if language is None or not str(language).strip():
        return DEFAULT_SESSION_LANGUAGE

    raw = str(language).strip()
    if raw in SUPPORTED_AUDIO_LANGUAGES:
        return raw

    canonical = _LANGUAGE_ALIASES.get(raw.lower().replace(" ", ""))
    if canonical:
        return canonical

    if strict:
        allowed = ", ".join(SUPPORTED_AUDIO_LANGUAGES.keys())
        raise ValueError(f"Unsupported session language '{raw}'. Supported languages: {allowed}")
    return DEFAULT_SESSION_LANGUAGE


def get_language_spec(language: Optional[str]) -> LanguageSpec:
    code = normalize_session_language(language)
    return SUPPORTED_AUDIO_LANGUAGES[code]


def build_evaluator_language_instruction(
    language: Optional[str], code_switching: bool = False
) -> str:
    """
    Pedagogical evaluation guidance ensuring grammar mistakes, regional accents,
    transliteration, or code-switching are NEVER penalized as conceptual misconceptions.
    """
    spec = get_language_spec(language)
    cs_note = (
        "Bilingual code-switching (mixing English technical terms with native phrasing) is ENABLED and expected."
        if code_switching
        else "The learner may speak in native phrasing or use English technical terms."
    )
    return (
        f"LANGUAGE & GRAMMAR FAIRNESS POLICY ({spec['label']} [{spec['code']}]):\n"
        f"- Evaluate strictly the learner's CONCEPTUAL UNDERSTANDING and logical reasoning.\n"
        f"- {cs_note}\n"
        f"- CRITICAL: NEVER treat grammatical errors, awkward phrasing, speech-to-text transcription quirks, "
        f"or Romanized transliteration as conceptual misconceptions in `misconceptions`."
    )


def build_response_language_instruction(
    language: Optional[str], code_switching: bool = False
) -> str:
    """
    Builds concise language generation instructions for Student, QuestionGenerator,
    and Teacher responses. Kept minimal/empty for standard en-IN without code-switching
    so baseline prompts remain clean and unchanged.
    """
    spec = get_language_spec(language)
    code = spec["code"]

    if code == "en-IN":
        if not code_switching:
            return ""
        return (
            "\nLANGUAGE PREFERENCE (English (India) with Light Code-Switching):\n"
            "- Speak naturally in clear, friendly Indian English suitable for spoken audio learning.\n"
            "- Lightly mirror common bilingual conversational phrases if helpful, while keeping core technical concepts crisp in English.\n"
        )

    if code_switching:
        return (
            f"\nLANGUAGE PREFERENCE ({spec['label']} [{code}] + English Code-Switching):\n"
            f"- Respond naturally in conversational {spec['label']} ({spec['native_label']}), "
            f"blending essential English domain/technical terms naturally just as fluent bilingual Indian speakers talk.\n"
            f"- Keep phrasing clear, natural, and comfortable for voice text-to-speech playback.\n"
            f"- Always end a question with a single ASCII question mark '?'.\n"
        )

    return (
        f"\nLANGUAGE PREFERENCE ({spec['label']} [{code}]):\n"
        f"- Respond naturally in clear, conversational {spec['label']} ({spec['native_label']}) script suitable for spoken audio playback.\n"
        f"- Keep sentences direct and natural without robotic literal translation.\n"
        f"- Keep essential standard technical identifiers clear if needed, and always end a question with a single ASCII question mark '?'.\n"
    )
