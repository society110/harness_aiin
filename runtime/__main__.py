"""运行 echo 演示或使用已配置的模型进行对话。"""

# 从项目根目录运行 `python -m runtime "你好"` 即可体验本地演示。
# 加上 `--model` 会请求配置中的模型，需要设置 AGNES_API_KEY。

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from runtime.engine import RuntimeEngine
from runtime.state import SessionState
from tools.echo import EchoTool
from tools.registry import ToolRegistry


async def main() -> None:
    """根据命令行参数创建引擎，执行一次输入或启动交互式对话。"""
    parser = argparse.ArgumentParser(description="Agent 运行时演示")
    parser.add_argument("--model", action="store_true", help="使用已配置的真实模型")
    parser.add_argument("--chat", action="store_true", help="开启多轮对话，输入 /exit 退出")
    parser.add_argument("--events", action="store_true", help="向标准错误输出运行事件")
    parser.add_argument("--workspace", type=Path, default=Path("."), help="文件工具的工作区，默认当前目录")
    parser.add_argument("--read-file", metavar="PATH", help="授权读取一个工作区相对路径，需要 --model")
    parser.add_argument("text", nargs="?", help="单次运行的输入，默认是你好")
    args = parser.parse_args()
    if args.chat and args.text is not None:
        parser.error("--chat 模式请在启动后输入消息")
    if args.read_file is not None and not args.model:
        parser.error("--read-file 需要配合 --model 使用")

    if args.events or args.model:
        logging.basicConfig(level=logging.INFO, format="%(message)s")

    registry = ToolRegistry()
    registry.register(EchoTool())
    if args.read_file is not None:
        from tools.file_read import FileReadTool

        try:
            registry.register(FileReadTool(args.workspace, args.read_file))
        except (OSError, ValueError, RuntimeError) as exc:
            parser.error(f"无法启用 file_read：{exc}")

    if args.model:
        from runtime.llm import request_message

        engine = RuntimeEngine(registry, request_message=request_message)
    else:
        # 默认走本地演示，引擎会调用 echo，再把回传的工具结果转成回复。
        engine = RuntimeEngine(registry)

    if args.chat:
        # 一段对话共用一个状态，让后续提问带上之前的问答。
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
        # 运行失败时把错误写到标准错误，并用退出码 1 告知调用方。
        parser.exit(1, f"{exc}\n")
    print(response.content)


if __name__ == "__main__":
    # 命令行入口负责创建事件循环，等异步的 main() 执行完再关闭它。
    asyncio.run(main())
