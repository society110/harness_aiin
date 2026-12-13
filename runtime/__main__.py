"""运行 echo 演示或使用已配置的模型进行对话。"""

import argparse
import asyncio
import logging
import sys

from runtime.engine import RuntimeEngine
from runtime.state import SessionState
from tools.echo import EchoTool
from tools.registry import ToolRegistry


async def main() -> None:
    parser = argparse.ArgumentParser(description="Agent 运行时演示")
    parser.add_argument("--model", action="store_true", help="使用已配置的真实模型")
    parser.add_argument("--chat", action="store_true", help="开启多轮对话，输入 /exit 退出")
    parser.add_argument("text", nargs="?", help="单次运行的输入，默认是你好")
    args = parser.parse_args()
    if args.chat and args.text is not None:
        parser.error("--chat 模式请在启动后输入消息")

    registry = ToolRegistry()
    if args.model:
        from runtime.llm import request_text

        logging.basicConfig(level=logging.INFO, format="%(message)s")
        engine = RuntimeEngine(registry, request_text=request_text)
    else:
        registry.register(EchoTool())
        engine = RuntimeEngine(registry)

    if args.chat:
        state = SessionState()
        while True:
            try:
                text = input("你：").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return
            if text == "/exit":
                return
            if not text:
                continue

            try:
                response = await engine.run(text, state=state)
            except RuntimeError as exc:
                print(f"本轮失败：{exc}", file=sys.stderr)
                continue
            print(f"AI：{response.content}")

    try:
        response = await engine.run("你好" if args.text is None else args.text)
    except RuntimeError as exc:
        parser.exit(1, f"{exc}\n")
    print(response.content)


if __name__ == "__main__":
    asyncio.run(main())
