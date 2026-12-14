"""在 Inai 消息与 Chat Completions 请求之间转换。"""

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from core.message import Message, MessageRole, MessageType, ToolCallMessage, ToolResultMessage
from utils.config import get_config


def _request_chat(payload: dict[str, Any]) -> dict[str, Any]:
    """同步请求模型，返回首个候选回复的消息对象。"""
    # get_config() 从环境变量和 .env 读取配置。接口地址对应 LLM_BASE_URL，
    # 文本模型对应 AGENS_MODEL_TEXT，密钥对应 AGNES_API_KEY。
    config = get_config()
    if not config.LLM_API_KEY:
        raise RuntimeError("请先配置 AGNES_API_KEY")

    # payload 包含已经转换好的会话消息和可选的工具定义。
    # 把对话和模型名作为 JSON 发送到 OpenAI 兼容的聊天补全接口。
    payload = {"model": config.AGENS_MODEL_TEXT, **payload}
    #  Request 是 urllib.request 里的HTTP 请求对象
    #  ，用来描述"要发到哪个 URL、带什么请求体、带什么请求头"。它本身不发请求，只是把请求参数打包好，
    #  然后交给 urlopen(request, ...) 去真正发送。可以理解成"一封写好的信"，urlopen 才是"寄信"。"""
    request = Request(
        config.LLM_BASE_URL.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.LLM_API_KEY}",
        },
    )
    try:
        with urlopen(request, timeout=config.EXECUTION_TIMEOUT_SECONDS) as response:
            data = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"模型接口返回 HTTP {exc.code}") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f"模型请求失败：{exc}") from exc
    except ValueError as exc:
        raise RuntimeError("模型接口未返回有效 JSON") from exc

    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("模型接口响应缺少回复内容") from exc
    if not isinstance(message, dict):
        raise RuntimeError("模型接口响应缺少回复内容")
    return message


def _text_content(message: dict[str, Any]) -> str:
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("模型未返回文本回复")
    return content


def request_text(messages: list[dict[str, str]]) -> str:
    """向模型发送 role/content 消息，获取文本回复。"""
    return _text_content(_request_chat({"messages": messages}))


def _chat_messages(messages: list[Message]) -> list[dict[str, Any]]:
    history = []
    call_ids: dict[str, str] = {}
    for message in messages:
        if isinstance(message, ToolCallMessage):
            call_id = message.metadata.get("tool_call_id", message.message_id)
            call_ids[message.message_id] = call_id
            history.append({
                "role": "assistant",
                "content": message.content or None,
                "tool_calls": [{
                    "id": call_id,
                    "type": "function",
                    "function": {
                        "name": message.tool_name,
                        "arguments": json.dumps(message.tool_params, ensure_ascii=False),
                    },
                }],
            })
        elif isinstance(message, ToolResultMessage):
            call_id = call_ids.get(message.parent_id or "")
            if call_id is None:
                raise RuntimeError("工具结果缺少匹配的调用")
            history.append({"role": "tool", "tool_call_id": call_id, "content": message.content})
        elif message.type == MessageType.TEXT:
            history.append({"role": message.role.value, "content": message.content})
    return history


def request_message(messages: list[Message], tools: list[dict[str, Any]]) -> Message:
    """发送完整会话和工具定义，返回一条文本回复或工具调用。"""
    payload: dict[str, Any] = {"messages": _chat_messages(messages)}
    if tools:
        payload["tools"] = [{
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["input_schema"],
            },
        } for tool in tools]

    response = _request_chat(payload)
    calls = response.get("tool_calls")
    if calls is None or calls == []:
        return Message(MessageRole.ASSISTANT, MessageType.TEXT, _text_content(response))

    # shortcut: 单轮只处理一个工具调用, 需要批量调用时再接入整组回传。
    if not isinstance(calls, list) or len(calls) != 1:
        raise RuntimeError("每轮模型回复只支持一个工具调用")
    call = calls[0]
    if not isinstance(call, dict) or call.get("type", "function") != "function":
        raise RuntimeError("模型返回了无效的工具调用")
    call_id = call.get("id")
    function = call.get("function")
    if not isinstance(call_id, str) or not call_id.strip() or not isinstance(function, dict):
        raise RuntimeError("模型工具调用缺少调用 ID 或函数定义")
    name = function.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RuntimeError("模型工具调用缺少工具名")
    try:
        params = json.loads(function.get("arguments"))
    except (TypeError, ValueError) as exc:
        raise RuntimeError("模型工具参数不是有效 JSON") from exc
    if not isinstance(params, dict):
        raise RuntimeError("模型工具参数必须是 JSON 对象")
    content = response.get("content")
    if content is not None and not isinstance(content, str):
        raise RuntimeError("模型工具调用正文格式无效")
    return ToolCallMessage(
        role=MessageRole.ASSISTANT,
        type=MessageType.TOOL_CALL,
        content=content or "",
        tool_name=name,
        tool_params=params,
        metadata={"tool_call_id": call_id},
    )
