"""
Typed LLM provider error taxonomy for controlled fallback and graceful degradation.
"""
from typing import Optional
from backend.app.core.exceptions import AIServiceError


class LLMProviderError(Exception):
    """Base error raised by LLM providers during inference."""

    def __init__(
        self,
        message: str,
        provider_name: str = "unknown",
        retryable: bool = False,
        category: str = "provider_error",
    ):
        self.provider_name = provider_name
        self.retryable = retryable
        self.category = category
        super().__init__(message)


class RetryableLLMError(LLMProviderError):
    """
    Transient/infrastructure failure where falling back to an alternate LLM provider
    is appropriate (e.g., 429 rate limit, timeout, network failure, 5xx service error).
    """

    def __init__(
        self,
        message: str,
        provider_name: str = "unknown",
        category: str = "retryable_error",
    ):
        super().__init__(
            message=message,
            provider_name=provider_name,
            retryable=True,
            category=category,
        )


class NonRetryableLLMError(LLMProviderError):
    """
    Deterministic or configuration failure where switching to fallback is NOT allowed
    (e.g., 401/403 authentication failure, 400 invalid input, missing local model).
    """

    def __init__(
        self,
        message: str,
        provider_name: str = "unknown",
        category: str = "non_retryable_error",
    ):
        super().__init__(
            message=message,
            provider_name=provider_name,
            retryable=False,
            category=category,
        )


class AllLLMProvidersFailedError(AIServiceError):
    """
    Raised when the primary provider encountered a retryable error AND the configured
    fallback provider (e.g., Ollama) is unavailable or also failed.
    Maps cleanly to HTTP 502/503 via CurioException handlers without crashing.
    """

    def __init__(
        self,
        message: str,
        primary_error: Optional[str] = None,
        fallback_error: Optional[str] = None,
    ):
        self.primary_error = primary_error
        self.fallback_error = fallback_error
        super().__init__(message=message)
