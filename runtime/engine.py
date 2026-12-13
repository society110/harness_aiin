"""处理会话中的一次用户输入，协调推理、工具执行和最终回复。"""
import asyncio
import logging
from collections.abc import Callable
from time import perf_counter

from runtime.state import SessionState
from core.message import Message, MessageType, ToolCallMessage, MessageRole,ToolResultMessage
from tools.registry import ToolRegistry


logger = logging.getLogger(__name__)


class RuntimeEngine:
    def __init__(
        self,
        tool_registry: ToolRegistry,
        max_turns: int = 10,
        *,
        request_text: Callable[[list[dict[str, str]]], str] | None = None,
    ):
        if max_turns < 1:
            raise ValueError("max_turns 必须大于 0")

        self.tool_registry = tool_registry
        self.max_turns = max_turns
        self.request_text = request_text


    async def _execute_tool(self, tool_call: ToolCallMessage) -> ToolResultMessage:
        tool = self.tool_registry.get(tool_call.tool_name)
        """如果没工具 显示工具为空"""
        if not tool:
            return ToolResultMessage(
                role=MessageRole.TOOL,
                type=MessageType.TOOL_RESULT,
                parent_id=tool_call.message_id,
                content=f"工具不存在:{tool_call.tool_name}",
                status="error",
            )
        """尝试调用工具 报错连着错误返回给模型 让模型返回给用户"""
        try:
            result = await tool.call(tool_call.tool_params)

            return ToolResultMessage(
                role=MessageRole.TOOL,
                type=MessageType.TOOL_RESULT,
                parent_id=tool_call.message_id,
                content=result.content,
                status="success" if result.success else "error",
            )
        except Exception as exc:
            return ToolResultMessage(
                role=MessageRole.TOOL,
                type=MessageType.TOOL_RESULT,
                parent_id=tool_call.message_id,
                content=f"{type(exc).__name__}: {exc}",
                status="error",
            )
    async def _infer(self, state: SessionState) -> Message:
        if not state.messages:
            raise ValueError("推理前需要先添加消息")
        if self.request_text is not None:
            messages = [
                {"role": message.role.value, "content": message.content}
                for message in state.messages
                if message.type == MessageType.TEXT
            ]
            started = perf_counter()
            logger.info("模型请求开始 session=%s turn=%d", state.session_id, state.current_turn)
            try:
                content = await asyncio.to_thread(self.request_text, messages)
            except Exception:
                logger.warning("模型请求失败 session=%s turn=%d", state.session_id, state.current_turn)
                raise
            logger.info(
                "模型请求成功 session=%s turn=%d elapsed=%.2fs chars=%d",
                state.session_id, state.current_turn, perf_counter() - started, len(content),
            )
            return Message(role=MessageRole.ASSISTANT, type=MessageType.TEXT, content=content)

        #取最后一条消息
        last_message = state.messages[-1]
        if last_message.type == MessageType.TOOL_RESULT:
            return Message(
                role=MessageRole.ASSISTANT,
                type=MessageType.TEXT,
                content=f"收到工具结果：{last_message.content}",
            )
        #只是提出工具调用请求，这里不会执行工具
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
        history_start = len(state.messages)

        user_message = Message(
            role=MessageRole.USER,
            type=MessageType.TEXT,
            content=user_input,
        )

        completed = False
        try:
            state.add_message(user_message)
            for _ in range(self.max_turns):
                state.current_turn += 1

                response = await self._infer(state)
                state.add_message(response)

                if isinstance(response, ToolCallMessage):
                    tool_result = await self._execute_tool(response)
                    state.add_message(tool_result)
                else:
                    completed = True
                    return response

            raise RuntimeError("超过最大推理轮数")
        finally:
            if not completed:
                del state.messages[history_start:]
