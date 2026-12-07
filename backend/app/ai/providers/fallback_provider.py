"""
Controlled Fallback LLM Provider wrapper for Curio AI.
Orchestrates primary -> fallback switching ONLY on retryable provider failures,
records observability metadata, and fails cleanly when both providers are unavailable.
"""
import logging
import time
from typing import Optional, Type
from pydantic import BaseModel

from backend.app.ai.providers.base import BaseAIProvider
from backend.app.ai.providers.errors import (
    AllLLMProvidersFailedError,
    NonRetryableLLMError,
    RetryableLLMError,
)
from backend.app.ai.providers.utils import sanitize_provider_error

logger = logging.getLogger("curio.ai.providers.fallback")


class FallbackLLMProvider(BaseAIProvider):
    """
    Wraps a primary BaseAIProvider and an optional secondary fallback BaseAIProvider.

    Fallback Policy:
    - Try primary provider first.
    - On RetryableLLMError (429 rate limit, timeout, network/connection outage, 5xx):
      switch to fallback provider cleanly and log observability info.
    - On NonRetryableLLMError (401/403 auth failure, 400 invalid input, caller bug):
      do NOT fall back; surface immediately.
    - If primary fails retryably AND fallback fails or is unavailable:
      raise AllLLMProvidersFailedError (clear graceful service error, no silent crash).
    """

    def __init__(
        self,
        primary: BaseAIProvider,
        fallback: Optional[BaseAIProvider] = None,
        rate_limit_cooldown_seconds: float = 0.0,
    ):
        self.primary = primary
        self.fallback = fallback
        self.rate_limit_cooldown_seconds = max(0.0, float(rate_limit_cooldown_seconds))
        self._rate_limit_cooldown_until: float = 0.0
        self.provider_name = getattr(primary, "provider_name", "primary")
        self.last_provider_used: Optional[str] = self.provider_name
        self.last_fallback_used: bool = False
        self.last_fallback_reason: Optional[str] = None
        self.primary_success_count: int = 0
        self.fallback_success_count: int = 0

    def _in_rate_limit_cooldown(self) -> bool:
        return (
            self.fallback is not None
            and self.rate_limit_cooldown_seconds > 0.0
            and time.monotonic() < self._rate_limit_cooldown_until
        )

    def _handle_retryable_fallback(
        self,
        err: RetryableLLMError,
        op_name: str,
        fn_call,
    ):
        primary_label = getattr(self.primary, "provider_name", "primary")
        reason = f"{err.category}: {err}"

        if self.fallback is not None and err.category == "rate_limit" and self.rate_limit_cooldown_seconds > 0.0:
            self._rate_limit_cooldown_until = time.monotonic() + self.rate_limit_cooldown_seconds

        if self.fallback is None:
            logger.error(
                "Primary LLM provider '%s' failed during %s (%s) and no fallback provider is configured.",
                primary_label,
                op_name,
                reason,
            )
            raise AllLLMProvidersFailedError(
                message=(
                    f"AI service unavailable: primary provider '{primary_label}' failed ({err.category}) "
                    "and no fallback provider is configured."
                ),
                primary_error=str(err),
                fallback_error="No fallback configured",
            ) from err

        fallback_label = getattr(self.fallback, "provider_name", "fallback")
        logger.warning(
            "Primary LLM provider '%s' encountered retryable error during %s (%s). Switching to fallback '%s'.",
            primary_label,
            op_name,
            err.category,
            fallback_label,
        )

        try:
            result = fn_call(self.fallback)
            used_name = getattr(self.fallback, "last_provider_used", None) or fallback_label
            self.last_provider_used = used_name
            self.last_fallback_used = True
            self.last_fallback_reason = reason
            self.fallback_success_count += 1
            logger.info(
                "LLM fallback succeeded for %s using provider '%s'.",
                op_name,
                used_name,
            )
            return result
        except Exception as fb_err:
            fb_msg = sanitize_provider_error(fb_err)
            logger.error(
                "Fallback LLM provider '%s' also failed during %s: %s",
                fallback_label,
                op_name,
                fb_msg,
            )
            raise AllLLMProvidersFailedError(
                message=(
                    f"Both primary AI provider ('{primary_label}') and local fallback ('{fallback_label}') "
                    f"are unavailable. Primary error: {err.category}. Fallback error: {fb_msg}"
                ),
                primary_error=str(err),
                fallback_error=fb_msg,
            ) from fb_err

    def _call_during_cooldown(self, op_name: str, fn_call):
        fallback_label = getattr(self.fallback, "provider_name", "fallback")
        primary_label = getattr(self.primary, "provider_name", "primary")
        try:
            result = fn_call(self.fallback)
            used_name = getattr(self.fallback, "last_provider_used", None) or fallback_label
            self.last_provider_used = used_name
            self.last_fallback_used = True
            self.last_fallback_reason = "rate_limit_cooldown: Skipping primary briefly after recent 429."
            self.fallback_success_count += 1
            return result
        except Exception as fb_err:
            fb_msg = sanitize_provider_error(fb_err)
            raise AllLLMProvidersFailedError(
                message=(
                    f"Both primary AI provider ('{primary_label}') and local fallback ('{fallback_label}') "
                    f"are unavailable. Primary error: rate_limit_cooldown. Fallback error: {fb_msg}"
                ),
                primary_error="rate_limit_cooldown",
                fallback_error=fb_msg,
            ) from fb_err

    def generate_structured(self, prompt: str, response_model: Type[BaseModel]) -> BaseModel:
        if self._in_rate_limit_cooldown():
            return self._call_during_cooldown(
                "generate_structured",
                lambda p: p.generate_structured(prompt, response_model),
            )
        try:
            result = self.primary.generate_structured(prompt, response_model)
            self.last_provider_used = (
                getattr(self.primary, "last_provider_used", None)
                or getattr(self.primary, "provider_name", "primary")
            )
            self.last_fallback_used = False
            self.last_fallback_reason = None
            self.primary_success_count += 1
            return result
        except NonRetryableLLMError:
            raise
        except RetryableLLMError as err:
            return self._handle_retryable_fallback(
                err,
                "generate_structured",
                lambda p: p.generate_structured(prompt, response_model),
            )

    def generate_text(self, prompt: str) -> str:
        if self._in_rate_limit_cooldown():
            return self._call_during_cooldown(
                "generate_text",
                lambda p: p.generate_text(prompt),
            )
        try:
            result = self.primary.generate_text(prompt)
            self.last_provider_used = (
                getattr(self.primary, "last_provider_used", None)
                or getattr(self.primary, "provider_name", "primary")
            )
            self.last_fallback_used = False
            self.last_fallback_reason = None
            self.primary_success_count += 1
            return result
        except NonRetryableLLMError:
            raise
        except RetryableLLMError as err:
            return self._handle_retryable_fallback(
                err,
                "generate_text",
                lambda p: p.generate_text(prompt),
            )
