"""验证假模型与工具闭环，不访问真实 API。"""

import asyncio
import json
import sys
from io import BytesIO
from types import SimpleNamespace

import pytest

from core.message import MessageRole, MessageType, ToolCallMessage
from runtime import llm
from runtime.__main__ import main
from runtime.engine import RuntimeEngine
from runtime.state import SessionState
from tools.echo import EchoTool
from tools.registry import ToolRegistry


def test_model_reply_through_runtime(monkeypatch, caplog):
    monkeypatch.setattr(llm, "get_config", lambda: SimpleNamespace(
        LLM_BASE_URL="https://example.test/v1/",
        AGENS_MODEL_TEXT="test-model",
        LLM_API_KEY="test-key",
        EXECUTION_TIMEOUT_SECONDS=5,
    ))

    def fake_urlopen(request, *, timeout):
        assert request.full_url == "https://example.test/v1/chat/completions"
        assert timeout == 5
        assert json.loads(request.data) == {
            "model": "test-model",
            "messages": [{"role": "user", "content": "17 × 23 等于多少？"}],
        }
        return BytesIO(b'{"choices": [{"message": {"content": "391"}}]}')

    monkeypatch.setattr(llm, "urlopen", fake_urlopen)
    caplog.set_level("INFO", logger="runtime.engine")
    engine = RuntimeEngine(ToolRegistry(), request_text=llm.request_text)

    response = asyncio.run(engine.run("17 × 23 等于多少？"))

    assert response.role == MessageRole.ASSISTANT
    assert response.type == MessageType.TEXT
    assert response.content == "391"
    start, end = caplog.records
    assert start.args[:2] == end.args[:2]


def test_chat_reuses_session_after_a_failed_request(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["runtime", "--model", "--chat"])
    inputs = iter(["我叫小林", "失败的输入", "我叫什么？", "/exit"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(inputs))
    requests = []

    def fake_request(messages):
        requests.append(messages)
        if messages[-1]["content"] == "失败的输入":
            raise RuntimeError("模型请求失败")
        return {1: "你好，小林", 3: "你叫小林"}[len(requests)]

    monkeypatch.setattr(llm, "request_text", fake_request)
    asyncio.run(main())

    assert len(requests) == 3
    assert requests[0] == [{"role": "user", "content": "我叫小林"}]
    assert requests[2] == [
        {"role": "user", "content": "我叫小林"},
        {"role": "assistant", "content": "你好，小林"},
        {"role": "user", "content": "我叫什么？"},
    ]
    captured = capsys.readouterr()
    assert captured.out.splitlines() == ["AI：你好，小林", "AI：你叫小林"]
    assert "本轮失败：模型请求失败" in captured.err


@pytest.mark.parametrize("text", ["你好", ""])
def test_echo_roundtrip(text):
    registry = ToolRegistry()
    registry.register(EchoTool())

    response = asyncio.run(RuntimeEngine(registry).run(text))

    assert response.role == MessageRole.ASSISTANT
    assert response.type == MessageType.TEXT
    assert response.content == f"收到工具结果：{text}"


@pytest.mark.parametrize("params", [{}, {"text": None}, {"text": 123}])
def test_invalid_tool_input_becomes_error(params):
    registry = ToolRegistry()
    registry.register(EchoTool())
    request = ToolCallMessage(
        role=MessageRole.ASSISTANT,
        type=MessageType.TOOL_CALL,
        content="",
        tool_name="echo",
        tool_params=params,
    )

    result = asyncio.run(RuntimeEngine(registry)._execute_tool(request))

    assert result.status == "error"
    assert result.parent_id == request.message_id
    assert "ValueError" in result.content


def test_missing_tool_returns_feedback():
    response = asyncio.run(RuntimeEngine(ToolRegistry()).run("你好"))
    assert response.content == "收到工具结果：工具不存在:echo"


def test_turn_limit_stops_before_final_reply():
    registry = ToolRegistry()
    registry.register(EchoTool())
    state = SessionState()
    with pytest.raises(RuntimeError, match="超过最大推理轮数"):
        asyncio.run(RuntimeEngine(registry, max_turns=1).run("你好", state=state))
    assert state.messages == []
