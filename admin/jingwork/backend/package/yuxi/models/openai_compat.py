"""配置与桌面入口共用的 OpenAI Chat Completions 生成参数。"""

import json
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictBool


class OpenAIRequestParameters(BaseModel):
    """仅允许生成参数，消息、工具、模型身份与凭据由调用入口持有。"""

    model_config = ConfigDict(extra="forbid")
    temperature: float | None = Field(default=None, strict=True, ge=0, le=2)
    top_p: float | None = Field(default=None, strict=True, gt=0, le=1)
    max_tokens: int | None = Field(default=None, strict=True, gt=0)
    max_completion_tokens: int | None = Field(default=None, strict=True, gt=0)
    stop: str | list[str] | None = None
    presence_penalty: float | None = Field(default=None, strict=True, ge=-2, le=2)
    frequency_penalty: float | None = Field(default=None, strict=True, ge=-2, le=2)
    seed: int | None = Field(default=None, strict=True)
    reasoning_effort: str | None = Field(default=None, min_length=1, max_length=128)
    parallel_tool_calls: StrictBool | None = None
    response_format: dict | None = None
    prompt_cache_key: str | None = Field(default=None, max_length=512)
    prompt_cache_retention: Literal["in-memory", "24h"] | None = None


def normalize_openai_parameters(value: dict) -> dict:
    """校验标准参数，拒绝重复的输出上限；只返回显式配置的非空字段。"""
    parameters = OpenAIRequestParameters.model_validate(value).model_dump(exclude_none=True)
    if "max_tokens" in parameters and "max_completion_tokens" in parameters:
        raise ValueError("max_tokens 与 max_completion_tokens 只能设置一个")
    json.dumps(parameters, allow_nan=False)
    return parameters
