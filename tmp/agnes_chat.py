"""在 PyCharm 中运行本文件，使用 Agnes Messages API 连续对话。"""

import json
import os
import sys
import urllib.error
import urllib.request

MESSAGES_URL = "https://api.agnes-ai.cn/v1/messages"
DEFAULT_MODEL = "agnes-3.0-flash"
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_env(path: str) -> None:
    """读取项目根目录的 .env；已存在的环境变量优先，不覆盖"""
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))


def request_text(api_key: str, model: str, messages: list[dict[str, str]]) -> str:
    payload = {"model": model, "max_tokens": 1024, "messages": messages}
    request = urllib.request.Request(
        MESSAGES_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    request.add_unredirected_header("x-api-key", api_key)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        error = f"Agnes 返回 HTTP {exc.code}"
        try:
            with exc:
                message = json.loads(exc.read(4096))["error"]["message"]
        except (OSError, ValueError, KeyError, TypeError):
            message = ""
        if isinstance(message, str) and message:
            detail = "".join(char for char in message.replace(api_key, "[已隐藏]") if char.isprintable())
            error = f"{error}：{detail[:200]}"
        raise RuntimeError(error) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"连接 Agnes 失败：{exc}") from exc
    except ValueError as exc:
        raise RuntimeError("Agnes 返回了无效 JSON") from exc

    blocks = result.get("content") if isinstance(result, dict) else None
    if not isinstance(blocks, list):
        raise RuntimeError("Agnes 响应缺少 content")
    reply = "".join(
        block["text"]
        for block in blocks
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    )
    if not reply.strip():
        raise RuntimeError("Agnes 没有返回文本回复")
    return reply


def main() -> None:
    load_env(os.path.join(PROJECT_ROOT, ".env"))
    api_key = os.environ.get("AGNES_API_KEY", "").strip()
    if not api_key:
        sys.exit("请在项目的 .env 中设置 AGNES_API_KEY")

    model = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_MODEL
    history: list[dict[str, str]] = []
    print(f"Agnes 对话（{model}），输入 /exit 退出。")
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

        messages = [*history, {"role": "user", "content": text}]
        try:
            reply = request_text(api_key, model, messages)
        except RuntimeError as exc:
            print(f"请求失败：{exc}")
            continue
        history = [*messages, {"role": "assistant", "content": reply}]
        print(f"Agnes：{reply}")


if __name__ == "__main__":
    main()
