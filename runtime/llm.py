"""调用已配置的模型接口，返回一条文本回复。"""

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from utils.config import get_config


def request_text(messages: list[dict[str, str]]) -> str:
    config = get_config()
    if not config.LLM_API_KEY:
        raise RuntimeError("请先配置 AGNES_API_KEY")

    payload = {"model": config.AGENS_MODEL_TEXT, "messages": messages}
    request = Request(
        config.LLM_BASE_URL.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.LLM_API_KEY}",
        },
    )
    try:
        with urlopen(request, timeout=config.EXECUTION_TIMEOUT_SECONDS) as response:
            data = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"模型接口返回 HTTP {exc.code}") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f"模型请求失败：{exc}") from exc
    except ValueError as exc:
        raise RuntimeError("模型接口未返回有效 JSON") from exc

    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("模型接口响应缺少回复内容") from exc
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("模型未返回文本回复")
    return content
