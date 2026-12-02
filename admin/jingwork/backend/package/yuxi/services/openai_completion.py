"""桌面 Chat Completions 入口的参数校验与标准响应投影。"""

import json

from fastapi import HTTPException

from yuxi.models.openai_compat import OpenAIRequestParameters, normalize_openai_parameters
from yuxi.models.utils import parse_assistant_message_body


def completion_parameters(body: dict) -> dict:
    """显式拒绝未实现字段，生成选项不覆盖身份、消息或后台连接配置。"""
    fields = set(OpenAIRequestParameters.model_fields)
    unsupported = (
        set(body) - fields - {"model", "messages", "stream", "stream_options", "tools", "tool_choice", "n", "store"}
    )
    if unsupported:
        raise HTTPException(422, "暂不支持的请求字段：" + ", ".join(sorted(unsupported)))
    if "store" in body and body["store"] is not False:
        raise HTTPException(422, "当前入口仅支持 store=false，不提供模型响应存储 API")
    if "model" in body and (not isinstance(body["model"], str) or not body["model"].strip()):
        raise HTTPException(422, "model 必须为非空字符串")
    if type(body.get("stream", False)) is not bool or type(body.get("n", 1)) is not int or body.get("n", 1) != 1:
        raise HTTPException(422, "stream 必须为布尔值，当前仅支持 n=1")
    stream_options = body.get("stream_options") or {}
    if (
        not isinstance(stream_options, dict)
        or set(stream_options) - {"include_usage"}
        or type(stream_options.get("include_usage", False)) is not bool
    ):
        raise HTTPException(422, "stream_options 仅支持布尔值 include_usage")
    if not isinstance(body.get("messages"), list) or not body["messages"]:
        raise HTTPException(422, "messages 必须为非空消息列表")
    try:
        return normalize_openai_parameters({key: value for key, value in body.items() if key in fields})
    except ValueError:
        raise HTTPException(422, "标准生成参数无效，请检查温度、采样和输出上限等字段") from None


def completion_message(message, *, stream: bool = False) -> dict:
    """正文始终为文本；推理与工具调用分开输出，流式续片不重复空名称与 ID。"""
    parsed = parse_assistant_message_body(message.content)
    value = {"content": parsed["content"]}
    if parsed["reasoning_content"]:
        field = (
            "reasoning"
            if message.additional_kwargs.get("reasoning") and not message.additional_kwargs.get("reasoning_content")
            else "reasoning_content"
        )
        value[field] = parsed["reasoning_content"]
    if stream:
        if message.tool_call_chunks:
            value["tool_calls"] = [
                {
                    "index": call.get("index", 0),
                    "type": "function",
                    **({"id": call["id"]} if call.get("id") else {}),
                    "function": {
                        **({"name": call["name"]} if call.get("name") else {}),
                        "arguments": call.get("args") or "",
                    },
                }
                for call in message.tool_call_chunks
            ]
    else:
        value["role"] = "assistant"
        if message.tool_calls:
            value["tool_calls"] = [
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {"name": call["name"], "arguments": json.dumps(call["args"], ensure_ascii=False)},
                }
                for call in message.tool_calls
            ]
            if not value["content"]:
                value["content"] = None
    return value


def completion_usage(usage: dict | None) -> dict | None:
    """只投影真实用量，保留缓存和推理 Token 计量。"""
    if not usage:
        return None
    value = {
        "prompt_tokens": usage["input_tokens"],
        "completion_tokens": usage["output_tokens"],
        "total_tokens": usage["total_tokens"],
    }
    inputs, outputs = usage.get("input_token_details") or {}, usage.get("output_token_details") or {}
    if "cache_read" in inputs:
        value["prompt_tokens_details"] = {"cached_tokens": inputs["cache_read"]}
    if "reasoning" in outputs:
        value["completion_tokens_details"] = {"reasoning_tokens": outputs["reasoning"]}
    return value
