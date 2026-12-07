"""
Groq LLM Provider implementation for Curio AI.
Provides real LLM inference using the official Groq SDK with classified errors
or optional mock fallback when used standalone.
"""
import logging
import os
from typing import Optional, Type
from pydantic import BaseModel, ValidationError

from backend.app.ai.providers.base import BaseLLMProvider
from backend.app.ai.providers.errors import (
    LLMProviderError,
    NonRetryableLLMError,
    RetryableLLMError,
)
from backend.app.ai.providers.mock_provider import MockLLMProvider
from backend.app.ai.providers.utils import (
    build_structured_system_prompt,
    clean_json_text,
    resolve_text_system_prompt,
    sanitize_provider_error,
)
from backend.app.core.config import settings

logger = logging.getLogger("curio.ai.providers.groq")


class GroqLLMProvider(BaseLLMProvider):
    """
    Production LLM provider using Groq's high-speed inference API.
    Supports structured Pydantic outputs and open-ended text generation.
    """

    provider_name = "groq"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
        raise_on_error: bool = False,
    ):
        self.api_key = (
            api_key
            or os.getenv("GROQ_API_KEY")
            or getattr(settings, "GROQ_API_KEY", "")
        )
        self.model = (
            model
            or os.getenv("GROQ_MODEL")
            or getattr(settings, "GROQ_MODEL", "llama-3.3-70b-versatile")
        )
        self.timeout = (
            timeout
            if timeout is not None
            else float(os.getenv("GROQ_TIMEOUT_SECONDS") or getattr(settings, "GROQ_TIMEOUT_SECONDS", 30.0))
        )
        self.max_retries = (
            max_retries
            if max_retries is not None
            else int(os.getenv("GROQ_MAX_RETRIES") or getattr(settings, "GROQ_MAX_RETRIES", 2))
        )
        self.max_tokens = int(
            os.getenv("GROQ_MAX_TOKENS")
            or getattr(settings, "GROQ_MAX_TOKENS", 900)
        )
        self.raise_on_error = raise_on_error
        self.mock_fallback = MockLLMProvider()
        self.client = None
        self.last_provider_used = self.provider_name
        self.last_fallback_used = False
        self.last_fallback_reason = None

        if self.api_key:
            try:
                from groq import Groq
                self.client = Groq(
                    api_key=self.api_key,
                    timeout=self.timeout,
                    max_retries=self.max_retries,
                )
                logger.info(
                    "GroqLLMProvider successfully initialized with client (model=%s, max_tokens=%d).",
                    self.model,
                    self.max_tokens,
                )
            except ImportError:
                logger.warning("Groq package not installed; falling back to MockLLMProvider.")
            except Exception as e:
                logger.warning(
                    "Failed to initialize Groq client (%s); falling back to MockLLMProvider.",
                    type(e).__name__,
                )
        else:
            logger.info("No GROQ_API_KEY found; operating without live Groq client.")

    def _sanitize_error(self, e: Exception) -> str:
        """Sanitize error message to avoid leaking any credentials or tokens in logs."""
        return sanitize_provider_error(e, self.api_key or "")

    def _classify_exception(self, e: Exception) -> LLMProviderError:
        """
        Classify provider exceptions into RetryableLLMError vs NonRetryableLLMError.
        Authentication errors (401/403) and invalid inputs (400/422) never trigger fallback.
        Rate limits (429), timeouts, connection errors, and 5xx outages trigger fallback.
        """
        if isinstance(e, LLMProviderError):
            return e

        err_type = type(e).__name__
        err_msg = self._sanitize_error(e)
        err_lower = err_msg.lower()
        status_code = getattr(e, "status_code", None)

        # Auth & permission failures -> Non-Retryable
        if (
            status_code in (401, 403)
            or "AuthenticationError" in err_type
            or "PermissionDeniedError" in err_type
            or "invalid_api_key" in err_lower
            or "unauthorized" in err_lower
        ):
            return NonRetryableLLMError(
                f"Groq authentication failed ({err_type}): check API credentials.",
                provider_name=self.provider_name,
                category="auth_error",
            )

        # Invalid request / input / model not found -> Non-Retryable
        if (
            status_code in (400, 422)
            or "BadRequestError" in err_type
            or "UnprocessableEntityError" in err_type
        ):
            return NonRetryableLLMError(
                f"Groq rejected request ({err_type}): {err_msg}",
                provider_name=self.provider_name,
                category="invalid_input",
            )

        # Rate limits -> Retryable
        if (
            status_code == 429
            or "RateLimitError" in err_type
            or "rate_limit" in err_lower
            or "rate limit" in err_lower
            or "too many requests" in err_lower
        ):
            return RetryableLLMError(
                f"Groq rate limit exceeded ({err_type}): {err_msg}",
                provider_name=self.provider_name,
                category="rate_limit",
            )

        # Timeouts -> Retryable
        if (
            "Timeout" in err_type
            or isinstance(e, TimeoutError)
            or "timed out" in err_lower
            or "timeout" in err_lower
        ):
            return RetryableLLMError(
                f"Groq request timed out ({err_type}): {err_msg}",
                provider_name=self.provider_name,
                category="timeout",
            )

        # Connection / DNS / Transport errors -> Retryable
        if (
            "Connection" in err_type
            or "Connect" in err_type
            or isinstance(e, ConnectionError)
            or "connection" in err_lower
            or "network" in err_lower
        ):
            return RetryableLLMError(
                f"Groq connection failed ({err_type}): {err_msg}",
                provider_name=self.provider_name,
                category="connection_error",
            )

        # Temporary 5xx server / service errors -> Retryable
        if (
            (isinstance(status_code, int) and status_code >= 500)
            or "InternalServerError" in err_type
            or "ServiceUnavailable" in err_type
            or "APIStatusError" in err_type
            or "APIConnectionError" in err_type
            or "overloaded" in err_lower
            or "service unavailable" in err_lower
        ):
            return RetryableLLMError(
                f"Groq service error ({err_type}): {err_msg}",
                provider_name=self.provider_name,
                category="service_error",
            )

        # Structured output parse / validation errors -> Retryable (fallback model can try)
        if isinstance(e, ValidationError) or "json" in err_lower or "validation" in err_lower:
            return RetryableLLMError(
                f"Groq returned invalid structured output ({err_type}): {err_msg}",
                provider_name=self.provider_name,
                category="invalid_output",
            )

        # Anything else (e.g. TypeError, KeyError, application bug) is Non-Retryable
        return NonRetryableLLMError(
            f"Groq unexpected error ({err_type}): {err_msg}",
            provider_name=self.provider_name,
            category="application_error",
        )

    def _create_chat_completion(self, **kwargs):
        """
        Invoke Groq chat.completions.create, disabling hidden <think> reasoning tokens
        on Qwen3 models so structured JSON and concise replies stay fast and avoid OTP limits.
        """
        model_lower = (self.model or "").lower()
        use_no_reasoning = "qwen3" in model_lower
        call_kwargs = dict(kwargs)
        if use_no_reasoning:
            call_kwargs["reasoning_effort"] = "none"
        try:
            return self.client.chat.completions.create(**call_kwargs)
        except Exception as e:
            if use_no_reasoning and "reasoning_effort" in str(e).lower():
                call_kwargs.pop("reasoning_effort", None)
                return self.client.chat.completions.create(**call_kwargs)
            raise

    def generate_structured(self, prompt: str, response_model: Type[BaseModel]) -> BaseModel:
        if not prompt or not str(prompt).strip():
            if self.raise_on_error:
                raise NonRetryableLLMError(
                    "Prompt cannot be empty.",
                    provider_name=self.provider_name,
                    category="invalid_input",
                )
            return self.mock_fallback.generate_structured(prompt, response_model)

        if not self.client:
            if self.raise_on_error:
                raise RetryableLLMError(
                    "Groq client is unavailable (missing GROQ_API_KEY or SDK).",
                    provider_name=self.provider_name,
                    category="client_unavailable",
                )
            return self.mock_fallback.generate_structured(prompt, response_model)

        system_prompt = build_structured_system_prompt(response_model)

        try:
            try:
                response = self._create_chat_completion(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.0,
                    max_tokens=self.max_tokens,
                    timeout=self.timeout,
                )
            except Exception as e_rf:
                # If json_object response_format specifically failed validation, retry without it
                err_str = str(e_rf).lower()
                is_json_format_issue = (
                    "json_validate_failed" in err_str
                    or ("response_format" in err_str and "supported" in err_str)
                )
                if is_json_format_issue:
                    logger.info("Retrying structured generation without response_format constraint...")
                    response = self._create_chat_completion(
                        model=self.model,
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": prompt},
                        ],
                        temperature=0.0,
                        max_tokens=self.max_tokens,
                        timeout=self.timeout,
                    )
                else:
                    raise e_rf

            raw_content = response.choices[0].message.content or "{}"
            cleaned_content = self._clean_json_text(raw_content)
            result = response_model.model_validate_json(cleaned_content)
            self.last_provider_used = self.provider_name
            return result
        except Exception as e:
            if self.raise_on_error:
                raise self._classify_exception(e) from e
            logger.warning(
                "Groq structured generation failed (%s: %s); falling back to mock.",
                type(e).__name__,
                self._sanitize_error(e),
            )
            return self.mock_fallback.generate_structured(prompt, response_model)

    def generate_text(self, prompt: str) -> str:
        if not prompt or not str(prompt).strip():
            if self.raise_on_error:
                raise NonRetryableLLMError(
                    "Prompt cannot be empty.",
                    provider_name=self.provider_name,
                    category="invalid_input",
                )
            return self.mock_fallback.generate_text(prompt)

        if not self.client:
            if self.raise_on_error:
                raise RetryableLLMError(
                    "Groq client is unavailable (missing GROQ_API_KEY or SDK).",
                    provider_name=self.provider_name,
                    category="client_unavailable",
                )
            return self.mock_fallback.generate_text(prompt)

        system_prompt = resolve_text_system_prompt(prompt)

        try:
            response = self._create_chat_completion(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.7,
                max_tokens=min(self.max_tokens, 600),
                timeout=self.timeout,
            )
            content = response.choices[0].message.content or ""
            self.last_provider_used = self.provider_name
            return content.strip()
        except Exception as e:
            if self.raise_on_error:
                raise self._classify_exception(e) from e
            logger.warning(
                "Groq text generation failed (%s: %s); falling back to mock.",
                type(e).__name__,
                self._sanitize_error(e),
            )
            return self.mock_fallback.generate_text(prompt)

    @staticmethod
    def _clean_json_text(raw: str) -> str:
        """Strip markdown fences if model outputs ```json ... ``` or wraps JSON in text."""
        return clean_json_text(raw, strip_thinking=True)
