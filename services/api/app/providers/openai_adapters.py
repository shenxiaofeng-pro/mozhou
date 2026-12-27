import json
from collections.abc import Callable
from time import perf_counter
from typing import Any

from openai import OpenAI
from openai.types.chat import ChatCompletionMessageParam

from app.providers.base import (
    ProviderAdapterConfig,
    ProviderCallError,
    ProviderResult,
    ProviderUsage,
    StructuredOutput,
)
from app.providers.errors import TruncatedProviderResponseError, normalize_provider_error
from app.providers.models import ModelCapabilities, ProviderKind
from app.providers.validation import (
    OPENAI_BASE_URL,
    is_official_deepseek_endpoint,
    resolved_capabilities,
)


class OpenAiResponsesAdapter:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        client: OpenAI | None = None,
    ) -> None:
        self._config = ProviderAdapterConfig(
            provider=ProviderKind.OPENAI,
            base_url=OPENAI_BASE_URL,
            model=model,
            capabilities=ModelCapabilities(
                structured_output=True,
                streaming=True,
                server_cancellation=False,
                usage=True,
            ),
        )
        self.client = client or OpenAI(
            api_key=api_key,
            base_url=OPENAI_BASE_URL,
            timeout=120.0,
            max_retries=0,
        )

    @property
    def config(self) -> ProviderAdapterConfig:
        return self._config

    def generate_text(
        self,
        *,
        instructions: str,
        input_text: str,
        max_output_tokens: int | None = None,
    ) -> ProviderResult[str]:
        started = perf_counter()
        try:
            response = self.client.responses.create(
                model=self.config.model,
                instructions=instructions,
                input=input_text,
                max_output_tokens=max_output_tokens,
                store=False,
            )
            output = response.output_text.strip()
            if not output:
                raise ValueError("empty provider response")
            return ProviderResult(
                output=output,
                usage=_responses_usage(response.usage),
                duration_ms=_duration_ms(started),
            )
        except Exception as error:
            raise normalize_provider_error(error, duration_ms=_duration_ms(started)) from error

    def generate_structured(
        self,
        *,
        instructions: str,
        input_text: str,
        output_model: type[StructuredOutput],
        max_output_tokens: int | None = None,
    ) -> ProviderResult[StructuredOutput]:
        started = perf_counter()
        usage: ProviderUsage | None = None
        try:
            raw_response = self.client.responses.with_raw_response.parse(
                model=self.config.model,
                instructions=instructions,
                input=input_text,
                text_format=output_model,
                max_output_tokens=max_output_tokens,
                store=False,
            )
            # The SDK validates even partial JSON during parse(), which would
            # otherwise hide the provider's explicit reason for stopping.
            body = raw_response.http_response.json()
            if isinstance(body, dict) and isinstance(body.get("usage"), dict):
                usage = ProviderUsage(
                    input_tokens=_nonnegative_int(body["usage"].get("input_tokens")),
                    output_tokens=_nonnegative_int(body["usage"].get("output_tokens")),
                )
            match body:
                case {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}:
                    raise TruncatedProviderResponseError("structured response was truncated")
            response = raw_response.parse()
            output = response.output_parsed
            if not isinstance(output, output_model):
                raise TypeError("missing structured provider response")
            return ProviderResult(
                output=output,
                usage=_responses_usage(response.usage),
                duration_ms=_duration_ms(started),
            )
        except Exception as error:
            raise normalize_provider_error(
                error, duration_ms=_duration_ms(started), usage=usage,
            ) from error

    def generate_text_stream(
        self,
        *,
        instructions: str,
        input_text: str,
        on_delta: Callable[[str], None],
        max_output_tokens: int | None = None,
    ) -> ProviderResult[str]:
        started = perf_counter()
        try:
            with self.client.responses.stream(
                model=self.config.model,
                instructions=instructions,
                input=input_text,
                max_output_tokens=max_output_tokens,
                store=False,
            ) as stream:
                for event in stream:
                    if event.type == "response.output_text.delta" and event.delta:
                        on_delta(event.delta)
                response = stream.get_final_response()
            output = response.output_text.strip()
            if not output:
                raise ValueError("empty provider response")
            return ProviderResult(
                output=output,
                usage=_responses_usage(response.usage),
                duration_ms=_duration_ms(started),
            )
        except ProviderCallError:
            raise
        except Exception as error:
            raise normalize_provider_error(error, duration_ms=_duration_ms(started)) from error


class OpenAiCompatibleChatAdapter:
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str,
        capabilities: ModelCapabilities,
        *,
        client: OpenAI | None = None,
    ) -> None:
        effective_capabilities = ModelCapabilities.model_validate(
            resolved_capabilities(
                ProviderKind.OPENAI_COMPATIBLE,
                base_url,
                capabilities.model_dump(),
            )
        )
        self._config = ProviderAdapterConfig(
            provider=ProviderKind.OPENAI_COMPATIBLE,
            base_url=base_url,
            model=model,
            capabilities=effective_capabilities,
        )
        self._official_deepseek = is_official_deepseek_endpoint(
            ProviderKind.OPENAI_COMPATIBLE,
            base_url,
        )
        self.client = client or OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=120.0,
            max_retries=0,
        )

    @property
    def config(self) -> ProviderAdapterConfig:
        return self._config

    def generate_text(
        self,
        *,
        instructions: str,
        input_text: str,
        max_output_tokens: int | None = None,
    ) -> ProviderResult[str]:
        started = perf_counter()
        request: dict[str, Any] = {
            "model": self.config.model,
            "messages": _messages(instructions, input_text),
        }
        _set_chat_output_limit(
            request,
            max_output_tokens,
            official_deepseek=self._official_deepseek,
        )
        try:
            completion = self.client.chat.completions.create(**request)
            output = completion.choices[0].message.content
            if not isinstance(output, str) or not output.strip():
                raise ValueError("empty provider response")
            return ProviderResult(
                output=output.strip(),
                usage=_chat_usage(completion.usage),
                duration_ms=_duration_ms(started),
            )
        except Exception as error:
            raise normalize_provider_error(error, duration_ms=_duration_ms(started)) from error

    def generate_structured(
        self,
        *,
        instructions: str,
        input_text: str,
        output_model: type[StructuredOutput],
        max_output_tokens: int | None = None,
    ) -> ProviderResult[StructuredOutput]:
        started = perf_counter()
        usage: ProviderUsage | None = None
        schema_instruction = (
            f"\n只返回一个 JSON 对象，必须通过以下 JSON Schema："
            f"{json.dumps(output_model.model_json_schema(), ensure_ascii=False, separators=(',', ':'))}"
        )
        request: dict[str, Any] = {
            "model": self.config.model,
            "messages": _messages(instructions + schema_instruction, input_text),
        }
        _set_chat_output_limit(
            request,
            max_output_tokens,
            official_deepseek=self._official_deepseek,
        )
        if self.config.capabilities.structured_output:
            request["response_format"] = {"type": "json_object"}
        if self._official_deepseek:
            # DeepSeek V4 enables thinking by default. Structured extraction needs
            # the output budget for the JSON object rather than hidden reasoning.
            request["extra_body"] = {"thinking": {"type": "disabled"}}
        try:
            completion = self.client.chat.completions.create(**request)
            usage = _chat_usage(completion.usage)
            choice = completion.choices[0]
            if choice.finish_reason == "length":
                raise TruncatedProviderResponseError("structured response was truncated")
            raw = choice.message.content
            if not isinstance(raw, str):
                raise TypeError("missing structured provider response")
            output = output_model.model_validate(_load_json_object(raw))
            return ProviderResult(
                output=output,
                usage=usage,
                duration_ms=_duration_ms(started),
            )
        except Exception as error:
            raise normalize_provider_error(
                error,
                duration_ms=_duration_ms(started),
                usage=usage,
            ) from error

    def generate_text_stream(
        self,
        *,
        instructions: str,
        input_text: str,
        on_delta: Callable[[str], None],
        max_output_tokens: int | None = None,
    ) -> ProviderResult[str]:
        if not self.config.capabilities.streaming:
            result = self.generate_text(
                instructions=instructions,
                input_text=input_text,
                max_output_tokens=max_output_tokens,
            )
            on_delta(result.output)
            return result
        started = perf_counter()
        chunks: list[str] = []
        usage = ProviderUsage()
        try:
            request: dict[str, Any] = {
                "model": self.config.model,
                "messages": _messages(instructions, input_text),
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            _set_chat_output_limit(
                request,
                max_output_tokens,
                official_deepseek=self._official_deepseek,
            )
            stream = self.client.chat.completions.create(**request)
            try:
                for chunk in stream:
                    if chunk.usage is not None:
                        usage = _chat_usage(chunk.usage)
                    for choice in chunk.choices:
                        delta = choice.delta.content
                        if isinstance(delta, str) and delta:
                            chunks.append(delta)
                            on_delta(delta)
            finally:
                stream.close()
            output = "".join(chunks).strip()
            if not output:
                raise ValueError("empty provider response")
            return ProviderResult(
                output=output,
                usage=usage,
                duration_ms=_duration_ms(started),
            )
        except ProviderCallError:
            raise
        except Exception as error:
            raise normalize_provider_error(error, duration_ms=_duration_ms(started)) from error


def _set_chat_output_limit(
    request: dict[str, Any],
    max_output_tokens: int | None,
    *,
    official_deepseek: bool,
) -> None:
    if max_output_tokens is None:
        return
    request["max_tokens" if official_deepseek else "max_completion_tokens"] = (
        max_output_tokens
    )


def _load_json_object(raw: str) -> object:
    stripped = raw.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        lines = stripped.splitlines()
        if (
            len(lines) < 3
            or lines[0].strip().casefold() not in {"```", "```json"}
            or lines[-1].strip() != "```"
        ):
            raise
        # Some compatible endpoints wrap an otherwise valid JSON object in one
        # Markdown fence despite explicit JSON-only instructions. Accept only a
        # single fence with no surrounding prose; ambiguous extra output remains
        # an invalid response.
        return json.loads("\n".join(lines[1:-1]).strip())


def _messages(instructions: str, input_text: str) -> list[ChatCompletionMessageParam]:
    return [
        {"role": "system", "content": instructions},
        {"role": "user", "content": input_text},
    ]


def _responses_usage(usage: object | None) -> ProviderUsage:
    return ProviderUsage(
        input_tokens=_nonnegative_int(getattr(usage, "input_tokens", None)),
        output_tokens=_nonnegative_int(getattr(usage, "output_tokens", None)),
    )


def _chat_usage(usage: object | None) -> ProviderUsage:
    return ProviderUsage(
        input_tokens=_nonnegative_int(getattr(usage, "prompt_tokens", None)),
        output_tokens=_nonnegative_int(getattr(usage, "completion_tokens", None)),
    )


def _nonnegative_int(value: object) -> int | None:
    return value if isinstance(value, int) and value >= 0 else None


def _duration_ms(started: float) -> int:
    return max(0, round((perf_counter() - started) * 1000))
