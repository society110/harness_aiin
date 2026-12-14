"""在内存中保存会话的消息历史和推理轮数。

调用方可以在同一会话中复用 SessionState。引擎按顺序记录用户输入、
助手回复和工具消息，后续推理从这里读取上下文。
"""

import uuid
from dataclasses import dataclass, field
from core.message import Message


@dataclass
class SessionState:
    """记录会话 ID、消息历史和累计推理轮数。"""

    # 创建会话时生成 ID，用于关联该会话的运行事件。
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    # 每个会话有自己的消息列表，按消息产生的顺序保存。
    messages: list[Message] = field(default_factory=list)
    # 从 0 开始，引擎在每次推理前加 1。
    current_turn: int = 0

    def add_message(self, message: Message) -> None:
        """把一条消息追加到历史末尾，供后续推理读取。"""
        self.messages.append(message)
