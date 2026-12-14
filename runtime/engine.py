"""处理会话中的一次用户输入，协调推理、工具执行和最终回复。"""
import asyncio
import json
import logging
from collections.abc import Callable
from functools import partial
from time import perf_counter
from typing import Any

from core.event import Event, EventType
from core.message import Message, MessageRole, MessageType, ToolCallMessage, ToolResultMessage
from runtime.state import SessionState
from tools.registry import ToolRegistry


logger = logging.getLogger(__name__)


def _log_event(event_type: EventType, state: SessionState, **data: Any) -> None:
    """把运行事件以一行 JSON 写入 INFO 日志。

    用 state 提供会话 ID 和累计推理轮数，方便把同一段对话的事件串起来。
    调用方通过 data 补充本次事件的详情，例如工具调用 ID、耗时或失败原因。
    """
    if logger.isEnabledFor(logging.INFO):
        event = Event(event_type, __name__, {
            "session_id": state.session_id,
            "turn": state.current_turn,
            **data,
        })
        logger.info("%s", json.dumps(event.to_dict()))


class RuntimeEngine:
    """运行引擎，负责组织会话消息并决定何时推理、调用工具和结束运行。"""

    def __init__(
        self,
        tool_registry: ToolRegistry,
        max_turns: int = 10,
        *,
        request_text: Callable[[list[dict[str, str]]], str] | None = None,
        request_message: Callable[[list[Message], list[dict[str, Any]]], Message] | None = None,
    ):
        """初始化运行引擎，保存后续运行需要的配置。

        tool_registry：已注册工具的集合，执行工具时按名称查找。
        max_turns：每次 run() 最多允许的推理轮数。
        request_text：可选的模型请求函数，接收消息列表并返回文本。
        request_message：接收完整会话和工具定义，返回文本或工具调用。
        """
        if max_turns < 1:
            raise ValueError("max_turns 必须大于 0")

        self.tool_registry = tool_registry
        self.max_turns = max_turns
        self.request_text = request_text
        self.request_message = request_message

    async def _execute_tool(
        self, tool_call: ToolCallMessage, state: SessionState, *, run_id: str | None = None,
    ) -> ToolResultMessage:
        """按 tool_call 中的名称找到工具，传入参数并执行。

        state 用于关联运行事件。结果消息的 parent_id 指向原始工具调用。
        工具缺失或执行失败时也返回一条 status 为 error 的结果消息。
        run() 把这条结果写入历史，再触发下一次推理。
        """
        tool_data = {"tool_name": tool_call.tool_name, "call_id": tool_call.message_id}
        if run_id is not None:
            tool_data["run_id"] = run_id
        _log_event(EventType.TOOL_CALL_REQUESTED, state, **tool_data)
        started = perf_counter()
        tool = self.tool_registry.get(tool_call.tool_name)
        failure = {}
        if not tool:
            content = f"工具不存在:{tool_call.tool_name}"
            failure = {"reason": "tool_not_found"}
        else:
            try:
                if tool.check_permissions({"session_id": state.session_id}):
                    _log_event(EventType.TOOL_EXECUTION_STARTED, state, **tool_data)
                    result = await tool.call(tool_call.tool_params)
                    content = result.content
                    if not result.success:
                        failure = {"reason": "tool_returned_error", "error_type": result.error_type}
                else:
                    content = "工具调用未获授权"
                    failure = {"reason": "permission_denied"}
            except Exception as exc:
                content = f"{type(exc).__name__}: {exc}"
                failure = {"reason": "tool_exception", "error_type": type(exc).__name__}

        message = ToolResultMessage(
            role=MessageRole.TOOL,
            type=MessageType.TOOL_RESULT,
            parent_id=tool_call.message_id,
            content=content,
            status="error" if failure else "success",
        )
        _log_event(
            EventType.TOOL_EXECUTION_FAILED if failure else EventType.TOOL_EXECUTION_COMPLETED,
            state, **tool_data, **failure, status=message.status,
            result_message_id=message.message_id, elapsed_seconds=perf_counter() - started,
        )
        return message

    async def _infer(self, state: SessionState) -> Message:
        """读取 state.messages，生成本次推理的下一条助手消息。

        真实模型模式发送会话和工具定义，接收文字或工具调用。
        本地演示根据末条消息决定返回 echo 调用请求还是总结工具结果。
        run() 根据返回的消息类型决定继续执行工具还是结束本次运行。
        """
        if not state.messages:
            raise ValueError("推理前需要先添加消息")
        if self.request_message is not None:
            return await asyncio.to_thread(
                self.request_message, state.messages.copy(), self.tool_registry.list_tools(),
            )
        if self.request_text is not None:
            # 纯文本调用方仍使用 role 和 content 字段。
            messages = [
                {"role": message.role.value, "content": message.content}
                for message in state.messages
                if message.type == MessageType.TEXT
            ]
            # HTTP 请求是同步的，放到工作线程执行以免阻塞事件循环。
            content = await asyncio.to_thread(self.request_text, messages)
            return Message(role=MessageRole.ASSISTANT, type=MessageType.TEXT, content=content)

        # 本地演示根据最后一条消息决定下一步，有工具结果就生成最终回复。
        last_message = state.messages[-1]
        if last_message.type == MessageType.TOOL_RESULT:
            return Message(
                role=MessageRole.ASSISTANT,
                type=MessageType.TEXT,
                content=f"收到工具结果：{last_message.content}",
            )
        # 收到用户输入后先生成 echo 调用消息，实际执行由 run() 负责。
        return ToolCallMessage(
            role=MessageRole.ASSISTANT,
            type=MessageType.TOOL_CALL,
            content="调用 echo 工具",
            tool_name="echo",
            tool_params={"text": last_message.content},
        )

    async def run(self, user_input: str, *, state: SessionState | None = None) -> Message:
        """运行一次完整的 Agent 流程，接收用户输入并返回最终回复。

        调用方可在连续调用中复用 state，省略时创建独立会话。
        同一会话中的调用应依次执行。失败时丢弃本次追加的消息。
        收到工具调用消息时执行工具、记录结果，并进入下一轮推理。
        收到最终回复时立即返回；超过 max_turns 且仍未得到回复时抛出异常。
        """
        if state is None:
            state = SessionState()
        # 记录本次输入前的历史长度，失败时从这里清理未完成的消息。
        history_start = len(state.messages)

        user_message = Message(
            role=MessageRole.USER,
            type=MessageType.TEXT,
            content=user_input,
        )
        run_id = user_message.message_id
        log_event = partial(_log_event, state=state, run_id=run_id)

        completed = False
        try:
            state.add_message(user_message)
            log_event(EventType.TASK_STARTED)
            for _ in range(self.max_turns):
                state.current_turn += 1
                log_event(EventType.STEP_STARTED)
                started = perf_counter()
                try:
                    response = await self._infer(state)
                except (Exception, asyncio.CancelledError) as exc:
                    log_event(
                        EventType.STEP_FAILED, error_type=type(exc.__cause__ or exc).__name__,
                        elapsed_seconds=perf_counter() - started,
                    )
                    raise
                state.add_message(response)
                log_event(
                    EventType.STEP_COMPLETED, message_id=response.message_id,
                    message_type=response.type.value, elapsed_seconds=perf_counter() - started,
                )

                if not isinstance(response, ToolCallMessage):
                    log_event(EventType.TASK_COMPLETED, reason="final_reply")
                    completed = True
                    return response
                state.add_message(await self._execute_tool(response, state, run_id=run_id))
        except asyncio.CancelledError:
            log_event(EventType.TASK_FAILED, reason="cancelled")
            raise
        except Exception as exc:
            log_event(EventType.TASK_FAILED, reason="run_error", error_type=type(exc).__name__)
            raise
        finally:
            if not completed:
                del state.messages[history_start:]

        log_event(EventType.TASK_FAILED, reason="max_turns")
        raise RuntimeError("超过最大推理轮数")
