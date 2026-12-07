"""
Local Ollama LLM Provider implementation for Curio AI.
Supports structured Pydantic JSON outputs and conversational text generation
via Ollama's /api/chat endpoint using httpx (no extra heavy SDK required).
"""
import logging
import os
from typing import Any, Dict, List, Optional, Type
import httpx
from pydantic import BaseModel, ValidationError

from backend.app.ai.providers.base import BaseLLMProvider
from backend.app.ai.providers.errors import (
    LLMProviderError,
    NonRetryableLLMError,
    RetryableLLMError,
)
from backend.app.ai.providers.utils import (
    build_structured_system_prompt,
    clean_json_text,
    resolve_text_system_prompt,
    sanitize_provider_error,
    strip_thinking_tags,
)
from backend.app.core.config import settings

logger = logging.getLogger("curio.ai.providers.ollama")


class OllamaLLMProvider(BaseLLMProvider):
    """
    Local LLM provider communicating with an Ollama instance over HTTP (/api/chat).
    Designed as a reliable fallback (or primary) for Curio's Socratic learning engine.
    """

    provider_name = "ollama"

    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
        max_tokens: Optional[int] = None,
        disable_thinking: Optional[bool] = None,
    ):
        self.base_url = (
            base_url
            or os.getenv("OLLAMA_BASE_URL")
            or getattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434")
        ).rstrip("/")
        self.model = (
            model
            or os.getenv("OLLAMA_MODEL")
            or getattr(settings, "OLLAMA_MODEL", "qwen3:4b")
        )
        self.timeout = (
            timeout
            if timeout is not None
            else float(os.getenv("OLLAMA_TIMEOUT_SECONDS") or getattr(settings, "OLLAMA_TIMEOUT_SECONDS", 60.0))
        )
        self.max_retries = (
            max_retries
            if max_retries is not None
            else int(os.getenv("OLLAMA_MAX_RETRIES") or getattr(settings, "OLLAMA_MAX_RETRIES", 1))
        )
        self.max_tokens = (
            max_tokens
            if max_tokens is not None
            else int(os.getenv("OLLAMA_MAX_TOKENS") or getattr(settings, "OLLAMA_MAX_TOKENS", 900))
        )
        if disable_thinking is not None:
            self.disable_thinking = disable_thinking
        else:
            env_think = os.getenv("OLLAMA_DISABLE_THINKING")
            if env_think is not None:
                self.disable_thinking = env_think.strip().lower() in ("1", "true", "yes")
            else:
                self.disable_thinking = bool(getattr(settings, "OLLAMA_DISABLE_THINKING", True))

        self.last_provider_used = self.provider_name
        self.last_fallback_used = False
        self.last_fallback_reason = None

    def _supports_think_param(self) -> bool:
        return self.disable_thinking and "qwen3" in self.model.lower()

    def _build_payload(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        num_predict: int,
        format_spec: Optional[Any] = None,
        include_think_flag: bool = True,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "keep_alive": "15m",
            "options": {
                "temperature": temperature,
                "num_predict": num_predict,
            },
        }
        if format_spec is not None:
            payload["format"] = format_spec
        if include_think_flag and self._supports_think_param():
            payload["think"] = False
        return payload

    def _post_chat(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Execute POST /api/chat with bounded timeout and controlled retry handling."""
        url = f"{self.base_url}/api/chat"
        attempts = max(1, 1 + self.max_retries)
        last_exc: Optional[Exception] = None

        for attempt in range(attempts):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    resp = client.post(url, json=payload)

                if resp.status_code == 404:
                    detail = resp.text[:300]
                    raise NonRetryableLLMError(
                        f"Ollama model '{self.model}' not found at {self.base_url}. Pull it with: ollama pull {self.model} ({detail})",
                        provider_name=self.provider_name,
                        category="model_not_found",
                    )

                if resp.status_code in (400, 422):
                    # If Ollama version rejects 'think' flag, strip it and retry immediately once
                    if "think" in payload and "think" in resp.text.lower():
                        payload = dict(payload)
                        payload.pop("think", None)
                        with httpx.Client(timeout=self.timeout) as client:
                            resp = client.post(url, json=payload)
                    if resp.status_code in (400, 422):
                        raise NonRetryableLLMError(
                            f"Ollama rejected request ({resp.status_code}): {resp.text[:250]}",
                            provider_name=self.provider_name,
                            category="invalid_input",
                        )

                if resp.status_code >= 500:
                    raise RetryableLLMError(
                        f"Ollama server error ({resp.status_code}): {resp.text[:250]}",
                        provider_name=self.provider_name,
                        category="service_error",
                    )

                resp.raise_for_status()
                return resp.json()
            except NonRetryableLLMError:
                raise
            except httpx.ConnectError as e:
                # Server is not running / unreachable; fail fast without useless retry loop
                raise RetryableLLMError(
                    f"Ollama server is not running or unreachable at {self.base_url}: {sanitize_provider_error(e)}",
                    provider_name=self.provider_name,
                    category="connection_error",
                ) from e
            except httpx.TimeoutException as e:
                last_exc = RetryableLLMError(
                    f"Ollama request timed out after {self.timeout}s: {sanitize_provider_error(e)}",
                    provider_name=self.provider_name,
                    category="timeout",
                )
            except RetryableLLMError as e:
                last_exc = e
            except Exception as e:
                last_exc = RetryableLLMError(
                    f"Ollama HTTP error ({type(e).__name__}): {sanitize_provider_error(e)}",
                    provider_name=self.provider_name,
                    category="service_error",
                )

            if attempt < attempts - 1:
                logger.warning("Retrying Ollama /api/chat after transient failure (attempt %d/%d)...", attempt + 1, attempts)

        assert last_exc is not None
        raise last_exc

    def check_health(self, timeout_seconds: float = 2.5) -> Dict[str, Any]:
        """Inspect whether Ollama is reachable and whether the configured model is installed."""
        url = f"{self.base_url}/api/tags"
        try:
            with httpx.Client(timeout=timeout_seconds) as client:
                resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()
            models: List[str] = [
                m.get("name", "") for m in data.get("models", []) if isinstance(m, dict) and m.get("name")
            ]
            target_lower = self.model.lower()
            model_installed = any(
                m.lower() == target_lower or m.lower().startswith(f"{target_lower}:")
                for m in models
            )
            return {
                "available": True,
                "base_url": self.base_url,
                "model": self.model,
                "model_installed": model_installed,
                "installed_models": models,
                "error": None,
            }
        except Exception as e:
            return {
                "available": False,
                "base_url": self.base_url,
                "model": self.model,
                "model_installed": False,
                "installed_models": [],
                "error": sanitize_provider_error(e),
            }

    def generate_structured(self, prompt: str, response_model: Type[BaseModel]) -> BaseModel:
        if not prompt or not str(prompt).strip():
            raise NonRetryableLLMError(
                "Prompt cannot be empty.",
                provider_name=self.provider_name,
                category="invalid_input",
            )

        system_prompt = build_structured_system_prompt(response_model)
        schema_dict = response_model.model_json_schema()

        try:
            payload = self._build_payload(
                system_prompt=system_prompt,
                user_prompt=prompt,
                temperature=0.0,
                num_predict=self.max_tokens,
                format_spec=schema_dict,
            )
            try:
                data = self._post_chat(payload)
            except NonRetryableLLMError as schema_err:
                if schema_err.category == "invalid_input":
                    # Retry once with generic "json" format in case Ollama rejects complex JSON schema features
                    logger.info("Retrying Ollama structured output with generic 'json' format...")
                    fallback_payload = self._build_payload(
                        system_prompt=system_prompt,
                        user_prompt=prompt,
                        temperature=0.0,
                        num_predict=self.max_tokens,
                        format_spec="json",
                    )
                    data = self._post_chat(fallback_payload)
                else:
                    raise

            raw_content = (data.get("message") or {}).get("content") or "{}"
            cleaned_content = clean_json_text(raw_content, strip_thinking=True)
            result = response_model.model_validate_json(cleaned_content)
            self.last_provider_used = f"{self.provider_name}:{self.model}"
            return result
        except LLMProviderError:
            raise
        except ValidationError as e:
            raise RetryableLLMError(
                f"Ollama returned JSON failing {response_model.__name__} validation: {sanitize_provider_error(e)}",
                provider_name=self.provider_name,
                category="invalid_output",
            ) from e
        except Exception as e:
            raise RetryableLLMError(
                f"Ollama structured generation failed ({type(e).__name__}): {sanitize_provider_error(e)}",
                provider_name=self.provider_name,
                category="service_error",
            ) from e

    def generate_text(self, prompt: str) -> str:
        if not prompt or not str(prompt).strip():
            raise NonRetryableLLMError(
                "Prompt cannot be empty.",
                provider_name=self.provider_name,
                category="invalid_input",
            )

        system_prompt = resolve_text_system_prompt(prompt)
        payload = self._build_payload(
            system_prompt=system_prompt,
            user_prompt=prompt,
            temperature=0.65,
            num_predict=min(self.max_tokens, 600),
            format_spec=None,
        )

        data = self._post_chat(payload)
        raw_content = (data.get("message") or {}).get("content") or ""
        cleaned = strip_thinking_tags(raw_content)
        self.last_provider_used = f"{self.provider_name}:{self.model}"
        return cleaned
