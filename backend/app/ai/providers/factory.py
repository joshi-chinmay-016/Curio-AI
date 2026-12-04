"""
Factory for constructing the configured primary + fallback LLM provider stack.
Reads environment/Settings configuration without hardcoding secrets.
"""
import logging
import os
from typing import Optional

from backend.app.ai.providers.base import BaseAIProvider
from backend.app.ai.providers.fallback_provider import FallbackLLMProvider
from backend.app.ai.providers.groq_provider import GroqLLMProvider
from backend.app.ai.providers.mock_provider import MockLLMProvider
from backend.app.ai.providers.ollama_provider import OllamaLLMProvider
from backend.app.core.config import settings

logger = logging.getLogger("curio.ai.providers.factory")


def _build_single_provider(
    name: str,
    raise_on_error: bool = True,
    fast_failover: bool = False,
) -> Optional[BaseAIProvider]:
    normalized = (name or "").strip().lower()
    if not normalized or normalized in ("none", "off", "disabled"):
        return None
    if normalized == "groq":
        if fast_failover:
            return GroqLLMProvider(
                raise_on_error=raise_on_error,
                max_retries=0,
                timeout=min(float(getattr(settings, "GROQ_TIMEOUT_SECONDS", 30.0)), 15.0),
            )
        return GroqLLMProvider(raise_on_error=raise_on_error)
    if normalized == "ollama":
        return OllamaLLMProvider()
    if normalized == "mock":
        return MockLLMProvider()

    logger.warning("Unknown LLM provider '%s'; skipping.", name)
    return None


def create_llm_provider(
    primary_name: Optional[str] = None,
    fallback_name: Optional[str] = None,
    fallback_enabled: Optional[bool] = None,
) -> BaseAIProvider:
    """
    Create the configured LLM provider wrapped in FallbackLLMProvider when enabled.

    Environment Variables:
    - PRIMARY_LLM_PROVIDER (default: 'groq')
    - FALLBACK_LLM_PROVIDER (default: 'ollama')
    - LLM_FALLBACK_ENABLED (default: true)
    """
    resolved_primary = (
        primary_name
        or os.getenv("PRIMARY_LLM_PROVIDER")
        or getattr(settings, "PRIMARY_LLM_PROVIDER", "groq")
    )
    resolved_fallback = (
        fallback_name
        if fallback_name is not None
        else (os.getenv("FALLBACK_LLM_PROVIDER") or getattr(settings, "FALLBACK_LLM_PROVIDER", "ollama"))
    )

    if fallback_enabled is None:
        env_fb = os.getenv("LLM_FALLBACK_ENABLED")
        if env_fb is not None:
            fallback_enabled = env_fb.strip().lower() in ("1", "true", "yes")
        else:
            fallback_enabled = bool(getattr(settings, "LLM_FALLBACK_ENABLED", True))

    primary = _build_single_provider(
        resolved_primary,
        raise_on_error=True,
        fast_failover=bool(fallback_enabled),
    )
    if primary is None:
        logger.warning("Primary provider '%s' invalid; defaulting to GroqLLMProvider.", resolved_primary)
        primary = GroqLLMProvider(
            raise_on_error=True,
            max_retries=0 if fallback_enabled else None,
            timeout=15.0 if fallback_enabled else None,
        )

    if not fallback_enabled:
        return primary

    fallback = _build_single_provider(resolved_fallback, raise_on_error=True)
    if fallback is None or getattr(fallback, "provider_name", None) == getattr(primary, "provider_name", None):
        return primary

    logger.info(
        "Initialized FallbackLLMProvider (primary=%s, fallback=%s).",
        getattr(primary, "provider_name", resolved_primary),
        getattr(fallback, "provider_name", resolved_fallback),
    )
    return FallbackLLMProvider(
        primary=primary,
        fallback=fallback,
        rate_limit_cooldown_seconds=15.0,
    )
