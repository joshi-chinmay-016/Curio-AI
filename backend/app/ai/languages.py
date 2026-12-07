"""
Adaptive session-level and turn-level language detection & pedagogical prompt directives for Curio AI.
Supports automatic detection and seamless switching across ANY language the learner speaks or writes
(including en-IN, hi, kn, ta, te, mr, bn, gu, pa, ml, es, fr, de, etc., plus bilingual code-switching)
without ever forcing the learner to select a language upfront.
"""
import re
from typing import Dict, Optional, TypedDict


class LanguageSpec(TypedDict):
    code: str
    label: str
    native_label: str
    whisper_code: str
    tts_code: str
    recommended_tts_model: str


DEFAULT_SESSION_LANGUAGE = "auto"

SUPPORTED_AUDIO_LANGUAGES: Dict[str, LanguageSpec] = {
    "auto": {
        "code": "auto",
        "label": "Auto-Detect",
        "native_label": "Auto",
        "whisper_code": "",
        "tts_code": "en",
        "recommended_tts_model": "eleven_flash_v2_5",
    },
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

_EXTRA_LANGUAGE_LABELS: Dict[str, str] = {
    "mr": "Marathi",
    "bn": "Bengali",
    "gu": "Gujarati",
    "pa": "Punjabi",
    "ml": "Malayalam",
    "ur": "Urdu",
    "or": "Odia",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "it": "Italian",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "ar": "Arabic",
}

_LANGUAGE_ALIASES: Dict[str, str] = {
    "auto": "auto",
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
    "marathi": "mr",
    "bengali": "bn",
    "gujarati": "gu",
    "punjabi": "pa",
    "malayalam": "ml",
    "urdu": "ur",
    "spanish": "es",
    "french": "fr",
    "german": "de",
}

_VALID_ISO_RE = re.compile(r"^[a-z]{2,3}(?:-[a-zA-Z]{2,4})?$")

# Unicode block detectors -> canonical ISO language code
_SCRIPT_RANGES = (
    (0x0900, 0x097F, "hi"),  # Devanagari (Hindi/Marathi)
    (0x0C80, 0x0CFF, "kn"),  # Kannada
    (0x0B80, 0x0BFF, "ta"),  # Tamil
    (0x0C00, 0x0C7F, "te"),  # Telugu
    (0x0D00, 0x0D7F, "ml"),  # Malayalam
    (0x0980, 0x09FF, "bn"),  # Bengali
    (0x0A80, 0x0AFF, "gu"),  # Gujarati
    (0x0A00, 0x0A7F, "pa"),  # Gurmukhi (Punjabi)
    (0x0600, 0x06FF, "ar"),  # Arabic / Urdu script
    (0x3040, 0x30FF, "ja"),  # Hiragana / Katakana
    (0xAC00, 0xD7AF, "ko"),  # Hangul
    (0x4E00, 0x9FFF, "zh"),  # CJK
)

# High-confidence Romanized conversational markers for code-switched Indian speech
_ROMANIZED_MARKERS: Dict[str, set] = {
    "hi": {
        "kya", "hai", "hain", "nahi", "nhi", "matlab", "kaise", "kyunki", "kyonki",
        "samjho", "samjha", "samjhao", "batao", "bata", "toh", "phir", "haan",
        "acha", "accha", "bilkul", "iska", "iske", "liye", "mein", "hum", "tum",
        "yeh", "woh", "karna", "karke", "hota", "hoti", "chalo", "dekho",
    },
    "kn": {
        "andre", "yake", "hegide", "nanage", "nange", "gothilla", "madodu",
        "madbeku", "illi", "astu", "hage", "idhe", "ide", "helu", "heli",
        "nodona", "adhu", "idu", "sari", "illa",
    },
    "ta": {
        "epdi", "eppadi", "yenna", "enna", "sollunga", "sollu", "puriyala",
        "puriyuthu", "naan", "athu", "idhu", "pannu", "panrom", "kitta",
        "romba", "nalla", "illa",
    },
    "te": {
        "ela", "enti", "cheppu", "cheppandi", "ardham", "kadu", "nenu",
        "adi", "idi", "ante", "bagundi", "avunu", "lekapothe", "chestham",
        "kosam", "gurunchi",
    },
}


def detect_text_language(text: Optional[str]) -> Optional[str]:
    """
    Detect non-Latin script OR clear multi-word Romanized Indian language markers cleanly.
    Returns canonical code (e.g. 'hi', 'kn', 'ta', 'te') when confident,
    or None for standard English/neutral Latin text so Whisper / LLM auto-adaptation decides naturally.
    """
    if not text:
        return None
    counts: Dict[str, int] = {}
    for ch in text:
        cp = ord(ch)
        for lo, hi, code in _SCRIPT_RANGES:
            if lo <= cp <= hi:
                counts[code] = counts.get(code, 0) + 1
                break
    if counts:
        return max(counts, key=counts.get)

    # Check Romanized conversational tokens (require >= 2 distinct language-specific words
    # so isolated loanwords in normal English never trigger false switches)
    tokens = set(re.findall(r"[a-z]{2,}", text.lower()))
    if len(tokens) >= 2:
        roman_scores: Dict[str, int] = {}
        for code, markers in _ROMANIZED_MARKERS.items():
            # Require overlap strictly in markers specific enough not to collide with casual English
            hits = len(tokens & markers)
            if hits >= 2:
                roman_scores[code] = hits
        if roman_scores:
            return max(roman_scores, key=roman_scores.get)

    return None


def normalize_session_language(language: Optional[str], *, strict: bool = False) -> str:
    """
    Normalize a language code or alias into 'auto', 'en-IN', 'hi', 'kn', 'ta', 'te',
    or any valid ISO-639/BCP-47 language code.
    """
    if language is None or not str(language).strip():
        return DEFAULT_SESSION_LANGUAGE

    raw = str(language).strip()
    if raw in SUPPORTED_AUDIO_LANGUAGES:
        return raw

    normalized_key = raw.lower().replace("_", "-").replace(" ", "")
    canonical = _LANGUAGE_ALIASES.get(normalized_key)
    if canonical:
        return canonical

    if _VALID_ISO_RE.match(normalized_key):
        # Return two-letter lowercase ISO-639-1 (or preserved region like fr-FR -> fr)
        base = normalized_key.split("-")[0]
        return _LANGUAGE_ALIASES.get(base, normalized_key if len(normalized_key) <= 16 else base)

    if strict:
        raise ValueError(
            f"Invalid language identifier '{raw}'. Use 'auto' or a valid ISO-639/BCP-47 code (e.g., en-IN, hi, kn, ta, te)."
        )
    return DEFAULT_SESSION_LANGUAGE


def get_language_spec(language: Optional[str]) -> LanguageSpec:
    code = normalize_session_language(language)
    if code in SUPPORTED_AUDIO_LANGUAGES:
        return SUPPORTED_AUDIO_LANGUAGES[code]
    base = code.split("-")[0].lower()
    label = _EXTRA_LANGUAGE_LABELS.get(base, code.upper())
    return {
        "code": code,
        "label": label,
        "native_label": label,
        "whisper_code": base,
        "tts_code": base,
        "recommended_tts_model": "eleven_v3" if base in ("ml", "mr", "bn", "gu", "pa", "ur", "or") else "eleven_flash_v2_5",
    }


def build_evaluator_language_instruction(
    language: Optional[str], code_switching: bool = True
) -> str:
    """
    Pedagogical evaluation guidance ensuring grammar mistakes, regional accents,
    transliteration, or mid-conversation language switches are NEVER penalized as conceptual misconceptions.
    """
    spec = get_language_spec(language)
    lang_desc = (
        "Auto-Detect (Any language or bilingual mix)"
        if spec["code"] == "auto"
        else f"{spec['label']} [{spec['code']}]"
    )
    return (
        f"LANGUAGE & GRAMMAR FAIRNESS POLICY ({lang_desc}):\n"
        "- The learner may explain in English, Hindi, Kannada, Tamil, Telugu, any other language, "
        "Romanized transliteration, or bilingual code-switching.\n"
        "- Evaluate strictly the learner's CONCEPTUAL UNDERSTANDING and logical reasoning.\n"
        "- CRITICAL: NEVER treat grammatical errors, awkward phrasing, speech-to-text transcription quirks, "
        "language switches, or Romanized spelling as conceptual misconceptions in `misconceptions`."
    )


def build_response_language_instruction(
    language: Optional[str], code_switching: bool = False
) -> str:
    """
    Builds adaptive language generation instructions for Student, QuestionGenerator,
    and Teacher responses. Kept free of evaluator/mode trigger keywords so deterministic tests remain clean.
    """
    spec = get_language_spec(language)
    code = spec["code"]

    if code == "auto":
        return (
            "\nADAPTIVE SPOKEN LANGUAGE POLICY:\n"
            "- Understand the learner's latest explanation in whatever language or Indian bilingual mix they used "
            "(English, Hindi/Hinglish, Kannada, Tamil, Telugu, Marathi, Bengali, etc.).\n"
            "- ALWAYS reply naturally in THAT EXACT SAME language and conversational style used in the learner's latest message.\n"
            "- If the learner speaks in English, reply in warm conversational Indian English. If they switch to Hindi, Kannada, Tamil, Telugu, or Hinglish, switch seamlessly to THAT language right away.\n"
            "- When replying in Hindi, Kannada, Tamil, or Telugu, prefer natural spoken script (with standard English tech nouns where natural) so text-to-speech pronounces every word cleanly.\n"
            "- Keep phrasing calm, conversational for audio playback, and end a question with a single ASCII question mark '?'.\n"
        )

    if code == "en-IN":
        if not code_switching:
            return ""
        return (
            "\nLANGUAGE PREFERENCE (English (India) with Light Code-Switching):\n"
            "- Speak naturally in clear, friendly Indian English suitable for spoken audio learning.\n"
            "- Lightly mirror the learner's bilingual conversational style if helpful, keeping core technical terms crisp.\n"
        )

    if code_switching:
        return (
            f"\nLANGUAGE PREFERENCE ({spec['label']} [{code}] + Code-Switching):\n"
            f"- Reply naturally in conversational {spec['label']} ({spec['native_label']}), "
            f"mirroring the learner's language and blending technical terms naturally.\n"
            f"- Keep phrasing comfortable for spoken voice audio and end a question with a single ASCII question mark '?'.\n"
        )

    return (
        f"\nLANGUAGE PREFERENCE ({spec['label']} [{code}]):\n"
        f"- Reply naturally in clear, conversational {spec['label']} ({spec['native_label']}) suitable for spoken audio playback.\n"
        f"- Keep sentences direct without robotic literal translation, and end a question with a single ASCII question mark '?'.\n"
    )


def is_voice_context(context: object) -> bool:
    """Return True when the active session turn uses spoken voice input."""
    if not context:
        return False
    conv = getattr(context, "conversation", None)
    msgs = getattr(conv, "recent_messages", None) if conv else None
    if not msgs:
        return False
    for m in msgs[-2:]:
        in_type = getattr(m, "input_type", None)
        val = getattr(in_type, "value", in_type)
        if str(val).upper() == "VOICE":
            return True
    return False


def build_voice_persona_style(role: str = "STUDENT") -> str:
    """
    Real-time human-like conversational delivery guidelines for Voice Learning Mode:
    prevents stiff line-reading cadence by enforcing short spoken syntax, contractions,
    natural interjections, and concrete BAD-vs-GOOD spoken examples per role.
    Applied strictly on VOICE turns; Text Chat prompts remain untouched.
    """
    role_upper = (role or "STUDENT").strip().upper()
    if role_upper == "TEACHER":
        return (
            "\nLIVE VOICE DELIVERY STYLE (LADY TEACHER ROLE — MS. CLARA):\n"
            "- Talk like a real, warm, calm Indian lady teacher sitting next to the student, NEVER like reading notes aloud.\n"
            "- BANNED SCRIPT WORDS/PUNCTUATION: NEVER use em-dashes (—), colons (:), bullets, or stiff phrases like 'Let us clarify', 'This illustrates', or 'Could you verify'.\n"
            "- Talk naturally: 'Hold on, pause right there for a sec', 'Think about it like this', 'Good catch, now...'. Slip in a warm gentle laugh/joke when easing nerves.\n"
            "- BAD (sounds scripted): 'The core precondition is sorting because elimination requires order. Could you confirm how midpoint selection works?'\n"
            "- GOOD (sounds human): 'Hold on, wait a second. If a shelf of books isn't sorted at all, checking the middle book tells you nothing right? So if we sort it first, how do we safely toss half the books?'\n"
            "- Keep it to 2–3 natural spoken sentences (under 48 words), ending with 1 clear check question.\n"
        )
    if role_upper == "PROFESSOR":
        return (
            "\nLIVE VOICE DELIVERY STYLE (STRICT INTERVIEWER ROLE — PROF. STERLING):\n"
            "- Talk like a real, strict senior tech interviewer in a tough live engineering round — brisk, direct, unimpressed by vague hand-waving.\n"
            "- BANNED SCRIPT WORDS/PUNCTUATION: NEVER use polite fluff ('Great answer!', 'Thank you for explaining'), em-dashes, or academic filler.\n"
            "- Give a crisp 2–5 word reality check ('Too vague.', 'That skips the edge case.', 'Okay, closer.') plus dry wit if deserved, then ask ONE cutting follow-up question.\n"
            "- BAD (sounds scripted): 'Thank you for outlining the concept. Could you now elaborate on the boundary constraints of the algorithm?'\n"
            "- GOOD (sounds human): 'Too high-level. If the target isn't in the array at all, what actually stops your loop from spinning forever?'\n"
            "- Keep total spoken output tight (14–32 words), sharp, and natural to say aloud.\n"
        )
    return (
        "\nLIVE VOICE DELIVERY STYLE (REAL INDIAN GENZ STUDENT ROLE — LEO):\n"
        "- Talk like a real, calm, slightly sigma Indian college friend hanging out on a live voice call — NEVER like an AI narrator reading a line!\n"
        "- BANNED SCRIPT PHRASING: NEVER say 'Could you explain', 'Walk me through the mechanism', 'precondition', 'illustrate', 'In other words', or use em-dashes (—) or colons (:).\n"
        "- Speak in natural spoken reactions with light GenZ/sigma vibe ('yo wait hold on', 'lowkey makes sense', 'fair enough', 'not gonna lie that's clean', 'bro wait') and contractions ('what's', 'gonna', 'doesn't'). Drop a quick casual joke when it fits.\n"
        "- BAD (reading a line): 'I understand that checking the middle splits choices in half. Could you explain why that avoids checking every item?'\n"
        "- GOOD (real person): 'Okay lowkey splitting it in half sounds clean, wait hold on though, why doesn't that miss stuff sitting next to the middle?'\n"
        "- GOOD (real person): 'Bro wait, if you jump straight to the center, what happens when the list is totally messy and unsorted?'\n"
        "- Keep it snappy (12–28 words total, 1–2 casual spoken clauses), grounded strictly in what the user just said, ending in 1 genuine question.\n"
    )
