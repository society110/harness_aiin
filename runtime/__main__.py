"""运行 echo 演示或向已配置的模型发送一次文本请求。"""

import argparse
import asyncio
import logging

from runtime.engine import RuntimeEngine
from tools.echo import EchoTool
from tools.registry import ToolRegistry


async def main() -> None:
    parser = argparse.ArgumentParser(description="Agent 运行时演示")
    parser.add_argument("--model", action="store_true", help="使用已配置的真实模型")
    parser.add_argument("text", nargs="?", default="你好")
    args = parser.parse_args()

    registry = ToolRegistry()
    if args.model:
        from runtime.llm import request_text

        logging.basicConfig(level=logging.INFO, format="%(message)s")
        engine = RuntimeEngine(registry, request_text=request_text)
    else:
        registry.register(EchoTool())
        engine = RuntimeEngine(registry)

    try:
        response = await engine.run(args.text)
    except RuntimeError as exc:
        parser.exit(1, f"{exc}\n")
    print(response.content)


if __name__ == "__main__":
    asyncio.run(main())
