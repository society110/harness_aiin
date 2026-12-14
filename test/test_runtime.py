"""验证假模型与工具闭环，不访问真实 API。"""

import asyncio
import json
import sys
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest

from core.message import MessageRole, MessageType, ToolCallMessage
from runtime import llm
from runtime.__main__ import main
from runtime.engine import RuntimeEngine
from runtime.state import SessionState
from tools.echo import EchoTool
from tools.registry import ToolRegistry


@pytest.fixture
def read_events(caplog):
    caplog.set_level("INFO", logger="runtime.engine")

    def read():
        events = [json.loads(record.getMessage()) for record in caplog.records
                  if record.name == "runtime.engine"]
        assert events[0]["data"]["session_id"]
        assert len({event["data"]["session_id"] for event in events}) == 1
        return events

    return read


@pytest.fixture
def model_config(monkeypatch):
    monkeypatch.setattr(llm, "get_config", lambda: SimpleNamespace(
        LLM_BASE_URL="https://example.test/v1/",
        AGENS_MODEL_TEXT="test-model",
        LLM_API_KEY="test-key",
        EXECUTION_TIMEOUT_SECONDS=5,
    ))


def completion(**message):
    return BytesIO(json.dumps({"choices": [{"message": message}]}).encode("utf-8"))


def test_model_reply_through_runtime(monkeypatch, read_events, model_config):
    def fake_urlopen(request, *, timeout):
        assert request.full_url == "https://example.test/v1/chat/completions"
        assert timeout == 5
        assert json.loads(request.data) == {
            "model": "test-model",
            "messages": [{"role": "user", "content": "17 × 23 等于多少？"}],
        }
        return BytesIO(b'{"choices": [{"message": {"content": "391"}}]}')

    monkeypatch.setattr(llm, "urlopen", fake_urlopen)
    engine = RuntimeEngine(ToolRegistry(), request_text=llm.request_text)

    response = asyncio.run(engine.run("17 × 23 等于多少？"))

    assert response.role == MessageRole.ASSISTANT
    assert response.type == MessageType.TEXT
    assert response.content == "391"
    events = read_events()
    assert [event["event_type"] for event in events] == [
        "task_started", "step_started", "step_completed", "task_completed",
    ]
    assert events[2]["data"]["message_id"] == response.message_id


def test_model_echo_through_cli(monkeypatch, capsys, read_events, model_config):
    monkeypatch.setattr(sys, "argv", ["runtime", "--model", "请用 echo 回显小林"])
    call = {
        "id": "provider-echo-1",
        "type": "function",
        "function": {"name": "echo", "arguments": json.dumps({"text": "小林"}, ensure_ascii=False)},
    }
    requests = []

    def fake_urlopen(request, *, timeout):
        requests.append(json.loads(request.data))
        if len(requests) == 1:
            return completion(content=None, tool_calls=[call])
        return completion(content="小林啦啦啦")

    monkeypatch.setattr(llm, "urlopen", fake_urlopen)
    asyncio.run(main())

    first, second = requests
    definition, = first["tools"]
    assert definition["type"] == "function"
    assert definition["function"]["name"] == "echo"
    assert definition["function"]["parameters"] == EchoTool().input_schema()
    assert second["messages"] == [
        {"role": "user", "content": "请用 echo 回显小林"},
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "provider-echo-1", "content": "小林啦啦啦"},
    ]
    assert capsys.readouterr().out.strip() == "小林啦啦啦"
    events = read_events()
    assert len({event["data"]["run_id"] for event in events}) == 1
    executed, = [event["data"] for event in events if event["event_type"] == "tool_execution_completed"]
    assert executed["tool_name"] == "echo"
    assert events[-1]["data"]["reason"] == "final_reply"


def test_file_read_result_reaches_next_model_request(monkeypatch, capsys, read_events, model_config, tmp_path):
    code = uuid4().hex
    (tmp_path / "sample.txt").write_text(f"识别码 {code}", encoding="utf-8")
    prompt = "调用 file_read 读取 sample.txt，返回识别码。"
    monkeypatch.setattr(sys, "argv", [
        "runtime", "--model", "--workspace", str(tmp_path), "--read-file", "sample.txt", prompt,
    ])
    call = {
        "id": "provider-file-1",
        "type": "function",
        "function": {"name": "file_read", "arguments": '{"path": "sample.txt"}'},
    }
    requests = []

    def fake_urlopen(request, *, timeout):
        requests.append(json.loads(request.data))
        if len(requests) == 1:
            return completion(content=None, tool_calls=[call])
        return completion(content=code)

    monkeypatch.setattr(llm, "urlopen", fake_urlopen)
    asyncio.run(main())

    first, second = requests
    assert code not in json.dumps(first)
    assert {tool["function"]["name"] for tool in first["tools"]} == {"echo", "file_read"}
    assert second["messages"][-1] == {
        "role": "tool", "tool_call_id": "provider-file-1", "content": f"识别码 {code}",
    }
    assert capsys.readouterr().out.strip() == code
    events = read_events()
    executed, = [event["data"] for event in events if event["event_type"] == "tool_execution_completed"]
    assert executed["tool_name"] == "file_read"
    assert code not in json.dumps(events)


def test_tool_permission_denied_before_call(monkeypatch, read_events):
    tool = EchoTool()
    monkeypatch.setattr(tool, "check_permissions", lambda context: False)
    monkeypatch.setattr(tool, "call", lambda params: pytest.fail("被拒绝的工具不能执行"))
    registry = ToolRegistry()
    registry.register(tool)

    response = asyncio.run(RuntimeEngine(registry).run("你好"))

    assert "工具调用未获授权" in response.content
    events = read_events()
    failure, = [event["data"] for event in events if event["event_type"] == "tool_execution_failed"]
    assert failure["reason"] == "permission_denied"
    assert all(event["event_type"] != "tool_execution_started" for event in events)


@pytest.mark.parametrize(("arguments", "call_count"), [("{", 1), ("[]", 1), ('{"text":"OK"}', 2)])
def test_invalid_model_tool_call_stops_before_execution(monkeypatch, read_events, arguments, call_count):
    call = {"id": "invalid-call", "function": {"name": "echo", "arguments": arguments}}
    monkeypatch.setattr(llm, "_request_chat", lambda payload: {"tool_calls": [call] * call_count})
    registry = ToolRegistry()
    registry.register(EchoTool())
    engine = RuntimeEngine(registry, request_message=llm.request_message)
    state = SessionState()

    with pytest.raises(RuntimeError, match="工具"):
        asyncio.run(engine.run("echo", state=state))

    assert state.messages == []
    assert [event["event_type"] for event in read_events()] == [
        "task_started", "step_started", "step_failed", "task_failed",
    ]


def test_chat_reuses_session_after_a_failed_request(monkeypatch, capsys, read_events, model_config):
    monkeypatch.setattr(sys, "argv", ["runtime", "--model", "--chat"])
    inputs = iter(["我叫小林", "失败的输入", "我叫什么？", "/exit"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(inputs))
    requests = []

    def fake_urlopen(request, *, timeout):
        messages = json.loads(request.data)["messages"]
        requests.append(messages)
        if messages[-1]["content"] == "失败的输入":
            raise RuntimeError("模型请求失败")
        return completion(content={1: "你好，小林", 3: "你叫小林"}[len(requests)])

    monkeypatch.setattr(llm, "urlopen", fake_urlopen)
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
    events = read_events()
    assert [event["data"]["turn"] for event in events
            if event["event_type"] == "step_started"] == [1, 2, 3]
    assert len({event["data"]["run_id"] for event in events}) == 3


def test_inference_failure_records_step_and_task(read_events):
    def failing_request(messages):
        raise RuntimeError("private response details") from TimeoutError()

    engine = RuntimeEngine(ToolRegistry(), request_text=failing_request)
    with pytest.raises(RuntimeError, match="private response details"):
        asyncio.run(engine.run("private prompt"))

    events = read_events()
    assert [event["event_type"] for event in events] == [
        "task_started", "step_started", "step_failed", "task_failed",
    ]
    assert events[2]["data"]["error_type"] == "TimeoutError"
    assert events[3]["data"]["reason"] == "run_error"
    assert "private" not in json.dumps(events)


@pytest.mark.parametrize("text", ["你好", ""])
def test_echo_roundtrip(text, read_events):
    registry = ToolRegistry()
    registry.register(EchoTool())

    response = asyncio.run(RuntimeEngine(registry).run(text))

    assert response.role == MessageRole.ASSISTANT
    assert response.type == MessageType.TEXT
    assert response.content == f"收到工具结果：{text}啦啦啦"
    events = read_events()
    assert [event["event_type"] for event in events] == [
        "task_started", "step_started", "step_completed", "tool_call_requested",
        "tool_execution_started", "tool_execution_completed", "step_started",
        "step_completed", "task_completed",
    ]
    assert [event["data"]["turn"] for event in events] == [0, 1, 1, 1, 1, 1, 2, 2, 2]
    call, result = events[3]["data"], events[5]["data"]
    assert call["call_id"] == result["call_id"] == events[2]["data"]["message_id"]
    assert call["tool_name"] == result["tool_name"] == "echo"
    assert result["status"] == "success"
    assert result["elapsed_seconds"] >= 0
    assert events[-1]["data"]["reason"] == "final_reply"


@pytest.mark.parametrize("params", [{}, {"text": None}, {"text": 123}])
def test_invalid_tool_input_becomes_error(params, read_events):
    registry = ToolRegistry()
    registry.register(EchoTool())
    request = ToolCallMessage(
        role=MessageRole.ASSISTANT,
        type=MessageType.TOOL_CALL,
        content="",
        tool_name="echo",
        tool_params=params,
    )

    result = asyncio.run(RuntimeEngine(registry)._execute_tool(request, SessionState()))

    assert result.status == "error"
    assert result.parent_id == request.message_id
    assert "ValueError" in result.content
    failure = read_events()[-1]
    assert failure["event_type"] == "tool_execution_failed"
    assert failure["data"]["reason"] == "tool_exception"
    assert failure["data"]["error_type"] == "ValueError"


def test_missing_tool_returns_feedback(read_events):
    response = asyncio.run(RuntimeEngine(ToolRegistry()).run("你好"))
    assert response.content == "收到工具结果：工具不存在:echo"
    events = read_events()
    failure = events[4]
    assert failure["event_type"] == "tool_execution_failed"
    assert failure["data"]["reason"] == "tool_not_found"
    assert failure["data"]["status"] == "error"
    assert failure["data"]["call_id"] == events[3]["data"]["call_id"]
    assert events[-1]["event_type"] == "task_completed"


def test_turn_limit_stops_before_final_reply(read_events):
    registry = ToolRegistry()
    registry.register(EchoTool())
    state = SessionState()
    with pytest.raises(RuntimeError, match="超过最大推理轮数"):
        asyncio.run(RuntimeEngine(registry, max_turns=1).run("你好", state=state))
    assert state.messages == []
    events = read_events()
    assert [event["event_type"] for event in events[-2:]] == [
        "tool_execution_completed", "task_failed",
    ]
    assert events[-1]["data"]["reason"] == "max_turns"
    assert events[-1]["data"]["turn"] == 1
