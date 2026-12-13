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

    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))#会话id
    messages: list[Message] = field(default_factory=list)#消息列表 用来存历史
    current_turn: int = 0

    #加消息到消息列表 给模型读
    def add_message(self, message: Message) -> None:
        self.messages.append(message)