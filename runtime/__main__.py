"""运行 echo 演示、单次问答或交互对话。"""

import argparse
import asyncio
import logging

from runtime.engine import RuntimeEngine
from runtime.state import SessionState
from tools.echo import EchoTool
from tools.registry import ToolRegistry


async def chat(engine: RuntimeEngine) -> None:
    state = SessionState()
    print("Inai 对话已启动，输入 /exit 退出。")
    while True:
        try:
            text = input("你：")
        except EOFError:
            return
        if text.strip() == "/exit":
            return
        if not text.strip():
            continue

        history_length = len(state.messages)
        try:
            response = await engine.run(text, state=state)
        except RuntimeError as exc:
            del state.messages[history_length:]
            print(f"请求失败：{exc}")
            continue
        print(f"助手：{response.content}")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Agent 运行时演示")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--model", action="store_true", help="使用已配置的真实模型")
    mode.add_argument("--chat", action="store_true", help="与已配置的真实模型连续对话")
    parser.add_argument("text", nargs="?", default="你好")
    args = parser.parse_args()

    registry = ToolRegistry()
    if args.model or args.chat:
        from runtime.llm import request_text

        logging.basicConfig(level=logging.INFO, format="%(message)s")
        engine = RuntimeEngine(registry, request_text=request_text)
    else:
        registry.register(EchoTool())
        engine = RuntimeEngine(registry)

    if args.chat:
        await chat(engine)
        return

    try:
        response = await engine.run(args.text)
    except RuntimeError as exc:
        parser.exit(1, f"{exc}\n")
    print(response.content)


if __name__ == "__main__":
    asyncio.run(main())
