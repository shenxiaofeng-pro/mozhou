from json import JSONDecodeError

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    PermissionDeniedError,
)
from pydantic import ValidationError

from app.providers.base import ProviderCallError, ProviderUsage
from app.providers.models import AiErrorCategory


class TruncatedProviderResponseError(ValueError):
    pass


def normalize_provider_error(
    error: Exception,
    *,
    duration_ms: int | None = None,
    usage: ProviderUsage | None = None,
) -> ProviderCallError:
    if isinstance(error, AuthenticationError):
        return _error(AiErrorCategory.AUTHENTICATION, "密钥无效，请从服务商控制台重新复制密钥", False, duration_ms)
    if isinstance(error, PermissionDeniedError):
        return _error(AiErrorCategory.PERMISSION, "当前密钥没有使用此模型的权限", False, duration_ms)
    if isinstance(error, (APITimeoutError, TimeoutError)):
        return _error(AiErrorCategory.TIMEOUT, "模型服务超时，可安全重试", True, duration_ms)
    if isinstance(error, APIConnectionError):
        return _error(AiErrorCategory.UNAVAILABLE, "无法连接模型服务，请检查网络或地址", True, duration_ms)
    if isinstance(error, APIStatusError):
        if error.status_code == 401:
            return _error(AiErrorCategory.AUTHENTICATION, "密钥无效，请从服务商控制台重新复制密钥", False, duration_ms)
        if error.status_code == 403:
            return _error(AiErrorCategory.PERMISSION, "当前密钥没有使用此模型的权限", False, duration_ms)
        if error.status_code == 429:
            detail = str(error.body).casefold()
            if any(marker in detail for marker in (
                "insufficient_quota", "insufficient_balance", "billing_hard_limit",
                "insufficient balance", "exceeded your current quota", "余额不足", "额度不足",
            )):
                return _error(AiErrorCategory.RATE_LIMIT, "额度不足，请检查服务商账户余额", False, duration_ms)
            return _error(AiErrorCategory.RATE_LIMIT, "额度不足或请求过于频繁，请检查余额或稍后重试", True, duration_ms)
        if error.status_code == 402:
            return _error(AiErrorCategory.RATE_LIMIT, "额度不足，请检查服务商账户余额", False, duration_ms)
        if error.status_code in (400, 404, 422):
            # Never include the upstream response in a user-facing message.
            detail = str(error.body).casefold()
            if any(field in detail for field in (
                "response_format", "json_schema", "json_object", "structured output", "text.format",
            )):
                return _error(
                    AiErrorCategory.UNSUPPORTED_CAPABILITY,
                    "该模型不支持结构化输出，请换用能返回指定格式的模型",
                    False,
                    duration_ms,
                )
            if error.status_code == 404 or "model" in detail or "模型" in detail:
                return _error(
                    AiErrorCategory.INVALID_RESPONSE,
                    "模型名不存在或不可用，请核对模型名和服务地址",
                    False,
                    duration_ms,
                )
        if 500 <= error.status_code < 600:
            return ProviderCallError(
                AiErrorCategory.UNAVAILABLE, "模型服务暂时不可用，可安全重试",
                retryable=True, duration_ms=duration_ms, status_code=error.status_code,
            )
    if isinstance(error, TruncatedProviderResponseError):
        return _error(
            AiErrorCategory.INVALID_RESPONSE,
            "模型输出达到长度上限而被截断，可重试当前阶段",
            True,
            duration_ms,
            usage,
        )
    if isinstance(error, (JSONDecodeError, ValidationError, TypeError, ValueError)):
        return _error(
            AiErrorCategory.INVALID_RESPONSE,
            "模型返回内容不符合要求，请重试或换模型",
            True,
            duration_ms,
            usage,
        )
    return _error(AiErrorCategory.UNAVAILABLE, "模型服务未完成本次请求", True, duration_ms)


def _error(
    category: AiErrorCategory,
    safe_message: str,
    retryable: bool,
    duration_ms: int | None,
    usage: ProviderUsage | None = None,
) -> ProviderCallError:
    return ProviderCallError(
        category,
        safe_message,
        retryable=retryable,
        duration_ms=duration_ms,
        usage=usage,
    )
