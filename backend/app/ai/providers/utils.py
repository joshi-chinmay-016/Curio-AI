"""
Shared helpers for LLM providers (JSON cleaning, thinking tag removal, system prompt routing).
"""
import json
import re
from typing import Type
from pydantic import BaseModel


def strip_thinking_tags(text: str) -> str:
    """Remove <think>...</think> reasoning blocks emitted by thinking models (e.g. Qwen3)."""
    if not text:
        return ""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()


def clean_json_text(raw: str, strip_thinking: bool = True) -> str:
    """
    Strip <think> blocks, markdown code fences, and surrounding commentary
    to isolate the outermost JSON object.
    """
    text = (raw or "").strip()
    if strip_thinking:
        text = strip_thinking_tags(text)

    if text.startswith("```json"):
        text = text[7:]
    elif text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    if not (text.startswith("{") and text.endswith("}")):
        match = re.search(r"(\{.*\})", text, re.DOTALL)
        if match:
            text = match.group(1).strip()
    return text


def _compact_schema(obj):
    """Strip Pydantic 'title' and verbose prose 'description' boilerplate while keeping validation rules."""
    if isinstance(obj, dict):
        compacted = {}
        for k, v in obj.items():
            if k == "title" and not isinstance(v, dict):
                continue
            if k == "description" and isinstance(v, str) and len(v) > 45:
                continue
            if k == "properties" and isinstance(v, dict):
                compacted[k] = {pk: _compact_schema(pv) for pk, pv in v.items()}
            else:
                compacted[k] = _compact_schema(v)
        return compacted
    if isinstance(obj, list):
        return [_compact_schema(item) for item in obj]
    return obj


def build_structured_system_prompt(response_model: Type[BaseModel]) -> str:
    """Construct compact strict JSON schema system instructions shared across providers."""
    raw_schema = _compact_schema(response_model.model_json_schema())
    schema_json = json.dumps(raw_schema, separators=(",", ":"))
    return (
        "You are a pedagogical AI system that strictly outputs valid JSON.\n"
        f"You MUST conform to the following JSON schema:\n{schema_json}\n"
        "Output ONLY the JSON object. Do not include markdown code block formatting or explanations."
    )


def resolve_text_system_prompt(prompt: str) -> str:
    """Determine the appropriate role system prompt from the prompt context."""
    prompt_lower = (prompt or "").lower()
    if "mode: teacher" in prompt_lower or "expert, empathetic, and concise teacher" in prompt_lower:
        return (
            "You are Curio acting as an expert, empathetic, and concise Teacher. "
            "Teach ONLY the identified knowledge gap, keep it concise, and end with exactly ONE verification question testing the gap."
        )
    return (
        "You are Curio, an inquisitive student learning from the user. "
        "Output exactly ONE primary learning question. Do not lecture."
    )


def sanitize_provider_error(err: Exception, secret: str = "") -> str:
    """Redact credentials/tokens from error messages before logging or surfacing."""
    msg = str(err)
    if secret and secret in msg:
        msg = msg.replace(secret, "[REDACTED]")
    # Redact Bearer tokens or gsk_/sk_ patterns defensively
    msg = re.sub(r"(gsk_[A-Za-z0-9_]+|sk_[A-Za-z0-9_]+)", "[REDACTED]", msg)
    return msg
