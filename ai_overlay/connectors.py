from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import httpx

logger = logging.getLogger(__name__)


def _append_prompt_log(
    *,
    log_file: Path,
    provider: str,
    model: str,
    system: str,
    user_text: str,
    has_image: bool,
    metadata: dict[str, Any] | None = None,
) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().isoformat(timespec="seconds")
    lines = [
        "=" * 80,
        f"timestamp: {timestamp}",
        f"provider: {provider}",
        f"model: {model}",
        f"has_image: {has_image}",
    ]
    if metadata:
        for key, value in metadata.items():
            lines.append(f"{key}: {value}")
    lines.extend(
        [
            "--- system prompt ---",
            system,
            "--- user prompt ---",
            user_text,
            "",
        ]
    )
    with log_file.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines))


class _MissingModule:
    def __getattr__(self, _name: str) -> Any:
        return self

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return None

    def __bool__(self) -> bool:
        return False


try:  # pragma: no cover - optional dependency
    import anthropic  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    anthropic = _MissingModule()


@runtime_checkable
class LLMConnector(Protocol):
    async def complete(self, system: str, user_text: str, image_b64: str) -> str:
        ...


class AnthropicConnector:
    def __init__(
        self,
        api_key: str,
        model: str,
        max_tokens: int = 4096,
        log_payload: bool = False,
        prompt_log_file: str = "model_prompts.log",
    ):
        self.model = model
        self.max_tokens = max_tokens
        self.log_payload = log_payload
        self.prompt_log_file = Path(prompt_log_file)
        self._available = bool(anthropic)
        self.client = anthropic.AsyncAnthropic(api_key=api_key) if self._available else None

    async def complete(self, system: str, user_text: str, image_b64: str) -> str:
        if not self._available or self.client is None:
            raise RuntimeError("anthropic package is not installed")

        logger.info(
            "API call: provider=anthropic model=%s, system=%s chars, prompt=%r",
            self.model,
            len(system),
            user_text[:80],
        )

        message_content: list[dict[str, Any]] = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": image_b64,
                },
            },
            {
                "type": "text",
                "text": user_text,
            },
        ]

        if self.log_payload:
            logger.info(
                "Payload preview (anthropic): system_preview=%r user_preview=%r has_image=%s",
                system[:200],
                user_text[:200],
                bool(image_b64),
            )
            _append_prompt_log(
                log_file=self.prompt_log_file,
                provider="anthropic",
                model=self.model,
                system=system,
                user_text=user_text,
                has_image=bool(image_b64),
                metadata={"max_tokens": self.max_tokens},
            )

        full_text = ""
        async with self.client.messages.stream(  # type: ignore[union-attr]
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": message_content}],  # type: ignore[arg-type]
        ) as stream:
            async for chunk in stream.text_stream:
                full_text += chunk

        logger.info("API response: %s chars", len(full_text))
        return full_text


class OllamaConnector:
    def __init__(
        self,
        base_url: str,
        model: str,
        timeout_seconds: float = 180.0,
        log_payload: bool = False,
        prompt_log_file: str = "model_prompts.log",
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.log_payload = log_payload
        self.prompt_log_file = Path(prompt_log_file)

    async def complete(self, system: str, user_text: str, image_b64: str) -> str:
        logger.info(
            "API call: provider=ollama model=%s, base_url=%s, system=%s chars, prompt=%r",
            self.model,
            self.base_url,
            len(system),
            user_text[:80],
        )

        async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout_seconds) as client:
            try:
                return await self._chat(client, system, user_text, image_b64)
            except Exception as exc:
                if image_b64 and self._should_retry_without_image(exc):
                    logger.info("Retrying Ollama request without image attachment")
                    return await self._chat(client, system, user_text, None)
                raise

    async def _chat(
        self,
        client: httpx.AsyncClient,
        system: str,
        user_text: str,
        image_b64: str | None,
    ) -> str:
        messages: list[dict[str, Any]] = []
        if system.strip():
            messages.append({"role": "system", "content": system})

        user_message: dict[str, Any] = {"role": "user", "content": user_text}
        if image_b64:
            user_message["images"] = [image_b64]
        messages.append(user_message)

        payload = {
            "model": self.model,
            "stream": False,
            "messages": messages,
        }

        if self.log_payload:
            logger.info(
                "Payload preview (ollama): system_preview=%r user_preview=%r has_image=%s message_count=%s",
                (system[:200] if system else ""),
                user_text[:200],
                bool(image_b64),
                len(messages),
            )
            _append_prompt_log(
                log_file=self.prompt_log_file,
                provider="ollama",
                model=self.model,
                system=system,
                user_text=user_text,
                has_image=bool(image_b64),
                metadata={"base_url": self.base_url, "timeout_seconds": self.timeout_seconds},
            )

        response = await client.post("/api/chat", json=payload)
        if response.is_error:
            detail = self._extract_error_message(response)
            raise RuntimeError(f"Ollama request failed ({response.status_code}): {detail}")

        data = response.json()
        message = data.get("message") or {}
        text = message.get("content") or ""
        logger.info("API response: %s chars", len(text))
        return text

    def _extract_error_message(self, response: httpx.Response) -> str:
        try:
            data = response.json()
        except Exception:
            return response.text[:200]
        return str(data.get("error") or data.get("message") or response.text[:200])

    def _should_retry_without_image(self, exc: Exception) -> bool:
        message = str(exc).lower()
        return any(token in message for token in ("image", "images", "vision", "multimodal"))


def create_connector(config: Any) -> LLMConnector:
    provider = str(getattr(config, "provider", "anthropic") or "anthropic").strip().lower()
    if provider == "ollama":
        return OllamaConnector(
            base_url=getattr(config, "ollama_base_url", "http://localhost:11434"),
            model=getattr(config, "ollama_model", getattr(config, "model", "llama3.1")),
            log_payload=bool(getattr(config, "log_model_payload", False)),
            prompt_log_file=str(getattr(config, "prompt_log_file", "model_prompts.log")),
        )

    api_key = getattr(config, "api_key", "")
    if not api_key:
        raise RuntimeError("No ANTHROPIC_API_KEY found. Set env var or add api_key to config.toml.")
    return AnthropicConnector(
        api_key=api_key,
        model=getattr(config, "model", "claude-opus-4-5"),
        max_tokens=getattr(config, "max_tokens", 4096),
        log_payload=bool(getattr(config, "log_model_payload", False)),
        prompt_log_file=str(getattr(config, "prompt_log_file", "model_prompts.log")),
    )


