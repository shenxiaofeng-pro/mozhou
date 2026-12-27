from time import perf_counter
from typing import Literal

from openai import DefaultHttpxClient, OpenAI, OpenAIError
from pydantic import BaseModel

from app.providers.base import ProviderAdapter, ProviderCallError
from app.providers.errors import TruncatedProviderResponseError
from app.providers.models import (
    AiErrorCategory,
    CheckConnectionRequest,
    ConnectionResult,
    ModelCapabilities,
    ProviderKind,
)
from app.providers.openai_adapters import OpenAiCompatibleChatAdapter, OpenAiResponsesAdapter


class _Reply(BaseModel):
    ok: Literal[True]


def check_connection(
    request: CheckConnectionRequest,
    saved: ProviderAdapter | None = None,
) -> ConnectionResult:
    started = perf_counter()
    key = request.api_key.get_secret_value() if request.api_key is not None else ""
    if (
        request.api_key is None
        and isinstance(saved, (OpenAiResponsesAdapter, OpenAiCompatibleChatAdapter))
        and saved.config.provider == request.provider
        and saved.config.base_url == request.base_url
    ):
        key = saved.client.api_key
    if not key or len(key) > 2000 or not key.isascii() or not key.isprintable():
        return ConnectionResult(success=False, duration_ms=0, message="请重新输入有效的模型密钥")

    try:
        with OpenAI(
            api_key=key,
            base_url=request.base_url,
            max_retries=0,
            timeout=45.0,
            http_client=DefaultHttpxClient(follow_redirects=False),
        ) as client:
            adapter: ProviderAdapter
            if request.provider == ProviderKind.OPENAI:
                adapter = OpenAiResponsesAdapter(key, request.model, client=client)
            else:
                adapter = OpenAiCompatibleChatAdapter(
                    key, request.model, request.base_url, ModelCapabilities(), client=client,
                )
            adapter.generate_structured(
                instructions="仅返回指定的 JSON 对象。",
                input_text='返回 {"ok":true}',
                output_model=_Reply,
                # Reasoning shares the output budget. Leave room for ~800 reasoning
                # tokens and the tiny reply, without asking for a longer answer.
                max_output_tokens=1024,
            )
        success, message = True, "连接成功"
    except ProviderCallError as error:
        success, message = False, error.safe_message
        if isinstance(error.__cause__, TruncatedProviderResponseError):
            success, message = True, "连接成功，该模型思考较长，本次试连未等到完整回答"
        elif error.category == AiErrorCategory.TIMEOUT:
            message = "模型服务响应超时，请稍后重试或检查网络"
        elif isinstance(error.__cause__, (TypeError, ValueError, IndexError, AttributeError)):
            message = "模型未按要求返回结构化输出，请核对地址或换用支持结构化输出的模型"
    except (OpenAIError, ValueError, OSError):
        success, message = False, "无法连接模型服务，请检查网络或地址"
    return ConnectionResult(
        success=success,
        message=message,
        duration_ms=round((perf_counter() - started) * 1000),
    )
